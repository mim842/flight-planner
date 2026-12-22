"""
Google Flights, through SerpApi (https://serpapi.com/google-flights-api). Needs a key; the free plan has 250 searches a
month. The only source here that can price "land in one city, fly home from another" as a single ticket.

A date pair costs 1 search for the outbound flights, plus 1 for each outbound flight whose return options are looked up.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime

import requests

from ..cache import Cache
from ..flights import Leg, Offer, Segment
from ..geo import airline_name, lookup_airline
from ..rules import out_problem
from ..spec import Trip
from . import AGENT, Ask, Source, SourceError, SourceStopped

SEARCH_URL = "https://serpapi.com/search.json"
ACCOUNT_URL = "https://serpapi.com/account.json"
CABINS = {"economy": "1", "premium": "2", "business": "3", "first": "4"}
SEPARATE = re.compile(r"separate\s+tickets?|self[\s-]?transfer", re.I)


@dataclass
class Key:
    value: str
    label: str
    left: int | None = None        # searches left this month; None = not known
    per_hour: int | None = None
    plan: str = ""
    problem: str = ""              # why it can't be used
    rest_until: float = 0.0

    def __repr__(self) -> str:     # never let the key itself end up in a log or on a page
        return f"Key({self.label}, left={self.left})"

    @property
    def status(self) -> str:
        return self.problem or ("ready" if self.left is None else f"{self.left:,} searches left this month")


def check_key(key: Key) -> Key:
    """Look up the plan and searches left. SerpApi doesn't charge for this."""
    try:
        r = requests.get(ACCOUNT_URL, params={"api_key": key.value}, headers={"User-Agent": AGENT}, timeout=20)
        info = r.json()
    except (requests.RequestException, ValueError):
        key.problem = "SerpApi couldn't be reached"
        return key
    if r.status_code == 401 or "error" in info:
        key.problem = "SerpApi didn't accept this key"
        return key
    key.left = info.get("total_searches_left")
    key.per_hour = info.get("account_rate_limit_per_hour")
    key.plan = info.get("plan_name") or ""
    key.problem = "no searches left this month" if key.left == 0 else ""
    return key


def hours_param(hours: list | None) -> str | None:
    """[17, 24] -> '17,23'. Google's numbers mark the start of each hour."""
    if not hours:
        return None
    a, b = int(hours[0]), hours[1]
    last = int(b) - 1 if b == int(b) else int(b)
    return f"{a},{max(a, min(23, last))}"


class SerpApi(Source):
    id = "serpapi"
    name = "Google Flights"
    needs_key = True
    workers = 4
    prices_open_jaw = True

    def __init__(self, cache: Cache, keys: list[Key], budget: int = 0):
        super().__init__(cache)
        self.keys = keys               # used in this order
        self.budget = budget           # most searches to spend in this run
        self.used = 0

    def blocked(self, trip: Trip) -> str | None:
        if not self.keys:
            return "needs a SerpApi key"
        usable = [k for k in self.keys if not k.problem]
        return None if usable else f"can't be used: {self.keys[0].problem}"

    # ------------------------------------------------------------------ building the question
    def params(self, trip: Trip, ask: Ask) -> dict:
        p = {"engine": "google_flights", "travel_class": CABINS[trip.cabin], "adults": str(trip.adults),
             "currency": trip.currency, "hl": "en", "gl": "us", "sort_by": "2", "show_hidden": "true"}
        out_hours = trip.depart_hours
        if ask.depart in trip.late_start_dates:
            a, b = trip.depart_hours or [0, 24]
            out_hours = [max(a, trip.late_start_hour), b]
        out_times, home_times = hours_param(out_hours), hours_param(trip.return_depart_hours)
        if ask.kind == "multi":
            first = {"departure_id": ",".join(ask.start), "arrival_id": ",".join(ask.end), "date": ask.depart.isoformat()}
            second = {"departure_id": ",".join(ask.back_start), "arrival_id": ",".join(ask.back_end),
                      "date": ask.back.isoformat()}
            if out_times:
                first["times"] = out_times
            if home_times:
                second["times"] = home_times
            p |= {"type": "3", "multi_city_json": json.dumps([first, second], separators=(",", ":"))}
        else:
            p |= {"type": "1" if ask.back else "2", "departure_id": ",".join(ask.start),
                  "arrival_id": ",".join(ask.end), "outbound_date": ask.depart.isoformat()}
            if ask.back:
                p["return_date"] = ask.back.isoformat()
            if out_times:
                p["outbound_times"] = out_times
            if home_times and ask.back:
                p["return_times"] = home_times
        for ours, theirs in (("children", "children"), ("infants_seat", "infants_in_seat"),
                             ("infants_lap", "infants_on_lap")):
            if getattr(trip, ours):
                p[theirs] = str(getattr(trip, ours))
        if trip.max_stops < 3:
            p["stops"] = str(trip.max_stops + 1)
        if trip.max_layover_hours:
            p["layover_duration"] = f"{trip.min_layover_minutes},{int(trip.max_layover_hours * 60)}"
        if trip.max_travel_hours:
            p["max_duration"] = str(int(trip.max_travel_hours * 60))
        if trip.airlines_only:
            p["include_airlines"] = ",".join(trip.airlines_only)
        elif trip.airlines_exclude:
            p["exclude_airlines"] = ",".join(trip.airlines_exclude)
        if trip.avoid_airports:
            p["exclude_conns"] = ",".join(trip.avoid_airports)
        if trip.carry_ons:
            p["bags"] = str(trip.carry_ons * trip.seats)
        return p

    # ------------------------------------------------------------------ cost
    def is_saved(self, trip: Trip, ask: Ask) -> bool:
        return self.cost(trip, ask) == 0

    def cost(self, trip: Trip, ask: Ask, fresh: bool = False) -> int:
        params = self.params(trip, ask)
        first = None if fresh else self.cache.read(self.id, params)
        if first is None:
            return 1 + (trip.outbounds_per_date if ask.back else 0)
        if not ask.back:
            return 0
        return sum(not self.cache.has(self.id, {**params, "departure_token": it["departure_token"]})
                   for it, _ in self._to_follow_up(trip, ask, first))

    # ------------------------------------------------------------------ searching
    def search(self, trip: Trip, ask: Ask) -> list[Offer]:
        params = self.params(trip, ask)
        first = self._fetch(params)
        if not ask.back:
            return [self._offer(trip, it, leg, None, first, "leg" if ask.piece else "ticket")
                    for it, leg in self._priced(first)]
        offers = []
        for it, out in self._to_follow_up(trip, ask, first):
            reply = self._fetch({**params, "departure_token": it["departure_token"]})
            for back, leg in self._priced(reply):
                if leg.start == out.start and len(leg.segments) > len(out.segments):     # reply repeats the outbound
                    leg = Leg(leg.segments[len(out.segments):])
                offers.append(self._offer(trip, back, out, leg, reply, "ticket", typical=first.get("typical")))
        return offers

    def _to_follow_up(self, trip: Trip, ask: Ask, reply: dict) -> list[tuple[dict, Leg]]:
        """
        Which outbound flights to look up flights home for: the cheapest, then the cheapest on other airlines at a
        similar price, always including the cheapest nonstop. Departures on one airline tend to share the same flights
        home, so spreading across airlines finds more for the same number of searches.
        """
        good = [(it, leg) for it, leg in self._priced(reply)
                if it.get("departure_token") and not out_problem(trip, leg, {ask.depart})]
        good.sort(key=lambda p: (p[0]["price"], p[1].stops, p[1].minutes))
        first, rest, seen = [], [], set()
        for p in good:
            airlines = frozenset(p[1].codes)
            new = airlines not in seen and p[0]["price"] <= good[0][0]["price"] * 1.5
            seen.add(airlines)
            (first if new else rest).append(p)
        n = trip.outbounds_per_date
        picks = (first + rest)[:n]
        nonstop = next((p for p in good if p[1].stops == 0), None)
        if nonstop and n > 1 and all(p is not nonstop for p in picks):
            picks[-1] = nonstop
        return picks

    @staticmethod
    def _priced(reply: dict) -> list[tuple[dict, Leg]]:
        out = []
        for it in reply.get("flights") or []:
            if not isinstance(it.get("price"), (int, float)):
                continue
            try:
                out.append((it, _leg(it["flights"])))
            except (KeyError, ValueError, IndexError, TypeError):
                continue
        return out

    def _offer(self, trip, it, out, home, reply, kind, typical=None) -> Offer:
        return Offer(source=self.id, out=out, home=home, price=float(it["price"]), currency=trip.currency,
                     link=reply.get("link") or "https://www.google.com/travel/flights", kind=kind,
                     self_transfer=bool(it.get("separate")), seen_at=reply.get("seen_at", ""),
                     typical=typical or reply.get("typical") or [])

    # ------------------------------------------------------------------ talking to SerpApi
    def _pick_key(self) -> Key:
        now = time.time()
        with self.lock:
            if self.used >= self.budget:
                raise SourceStopped(f"Reached your limit of {self.budget} Google Flights searches for this run.")
            usable = [k for k in self.keys if not k.problem and (k.left is None or k.left > 0)]
            if not usable:
                raise SourceStopped("Your SerpApi searches are used up for this month.")
            ready = [k for k in usable if k.rest_until <= now]
            if not ready:
                raise SourceStopped("SerpApi's hourly limit is reached. Everything found so far is saved, so search "
                                    "again in an hour and only the missing dates will be used.")
            key = ready[0]
            self.used += 1
            if key.left is not None:
                key.left -= 1
            return key

    def _refund(self, key: Key) -> None:
        with self.lock:
            self.used -= 1
            if key.left is not None:
                key.left += 1

    def _fetch(self, params: dict) -> dict:
        saved = self.cache.read(self.id, params)
        if saved is not None:
            return saved
        tries = 0
        while True:
            key = self._pick_key()
            try:
                r = requests.get(SEARCH_URL, params={**params, "api_key": key.value}, headers={"User-Agent": AGENT},
                                 timeout=120)
                body = r.json()
            except (requests.RequestException, ValueError):        # the error text contains the key: drop it
                self._refund(key)
                tries += 1
                if tries >= 3:
                    raise SourceError("SerpApi didn't answer.") from None
                time.sleep(3 * tries)
                continue
            error = str(body.get("error") or "")
            if r.status_code == 429:
                self._refund(key)
                if "run out" in error.lower() or "out of searches" in error.lower():
                    key.problem = "no searches left this month"
                else:
                    key.rest_until = time.time() + 600
                continue
            if r.status_code in (401, 403):
                self._refund(key)
                key.problem = "SerpApi didn't accept this key"
                continue
            if r.status_code >= 500:
                self._refund(key)
                tries += 1
                if tries >= 3:
                    raise SourceError("SerpApi is having problems right now.")
                time.sleep(3 * tries)
                continue
            if error and "any results" not in error.lower() and "no results" not in error.lower():
                raise SourceError(f"SerpApi: {self._hide_keys(error)[:200]}")
            return self.cache.write(self.id, params, slim(body))

    def _hide_keys(self, text: str) -> str:
        for k in self.keys:
            text = text.replace(k.value, "***") if k.value else text
        return text


def slim(body: dict) -> dict:
    """Keep only what the app uses from a SerpApi reply."""
    flights = []
    for it in (body.get("best_flights") or []) + (body.get("other_flights") or []):
        segments = [{"number": s.get("flight_number", ""), "airline": s.get("airline", ""),
                     "start": s["departure_airport"].get("id"), "depart": s["departure_airport"].get("time"),
                     "end": s["arrival_airport"].get("id"), "arrive": s["arrival_airport"].get("time"),
                     "cabin": s.get("travel_class", ""), "late": bool(s.get("often_delayed_by_over_30_min"))}
                    for s in it.get("flights") or [] if s.get("departure_airport") and s.get("arrival_airport")]
        flights.append({"price": it.get("price"), "departure_token": it.get("departure_token"), "flights": segments,
                        "separate": bool(SEPARATE.search(json.dumps(it)))})
    prices = [f["price"] for f in flights if isinstance(f["price"], (int, float))]
    insight = body.get("price_insights") or {}
    usual = insight.get("typical_price_range") or []
    # Only trust Google's "usual price" when it is on the same scale as the prices shown (everyone, not per person).
    same_scale = prices and insight.get("lowest_price") and 0.5 < insight["lowest_price"] / min(prices) < 2
    return {"flights": flights, "link": (body.get("search_metadata") or {}).get("google_flights_url", ""),
            "typical": usual if same_scale and len(usual) == 2 else []}


def _leg(segments: list[dict]) -> Leg:
    out = []
    for s in segments:
        number = s["number"].replace(" ", "")
        code = s["number"].split(" ")[0] if " " in s["number"] else number[:2]
        if len(code) != 2:
            code = lookup_airline(s["airline"]) or code
        name = airline_name(code)
        out.append(Segment(code=code, airline=s["airline"] or name, number=number, start=s["start"], end=s["end"],
                           depart=datetime.strptime(s["depart"], "%Y-%m-%d %H:%M"),
                           arrive=datetime.strptime(s["arrive"], "%Y-%m-%d %H:%M"), cabin=s["cabin"],
                           often_late=s["late"]))
    return Leg(out)
