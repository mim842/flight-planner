"""Kiwi.com, through its public search server (https://mcp.kiwi.com). No key. Full details for every flight."""
from __future__ import annotations

import math

from ..flights import Leg, Offer, Segment
from ..geo import airline_name
from ..spec import Trip
from . import Ask, Source, call_tool

URL = "https://mcp.kiwi.com"
GAP = 0.3            # seconds between requests. After about 30 in a minute it refuses until the next minute.
CABINS = {"economy": "M", "premium": "W", "business": "C", "first": "F"}


class Kiwi(Source):
    id = "kiwi"
    name = "Kiwi.com"

    @property
    def workers(self) -> int:
        return 5 if self.web is None else 8          # a few extra wait in the browser, so it always has a next one

    def seconds(self, questions: int) -> float:
        return 0.5 * questions if questions <= 30 else 2.0 * questions

    def params(self, trip: Trip, ask: Ask) -> dict:
        p = {
            "flyFrom": ",".join(ask.start), "flyTo": ",".join(ask.end),
            "departureDate": f"{ask.depart:%d/%m/%Y}",
            "adults": trip.adults, "currency": trip.currency, "cabinClass": CABINS[trip.cabin], "sort": "price",
            "allow_self_transfer": trip.allow_self_transfer,
            "allow_diff_airport_connection": trip.allow_airport_change,
            "allow_overnight_stopovers": trip.allow_overnight_layover,
        }
        if ask.back:
            p["returnDate"] = f"{ask.back:%d/%m/%Y}"
        if trip.children:
            p["children"] = trip.children
        if trip.infants_lap or trip.infants_seat:
            p["infants"] = trip.infants_lap + trip.infants_seat
        if trip.max_stops < 3:
            p["max_sector_stopovers"] = trip.max_stops
        if trip.max_layover_hours:
            p["stopover_to"] = math.ceil(trip.max_layover_hours)
        if trip.min_layover_minutes >= 60:
            p["stopover_from"] = trip.min_layover_minutes // 60
        for ours, theirs in (("airlines_only", "select_airlines"), ("airlines_exclude", "exclude_airlines"),
                             ("avoid_airports", "exclude_stopover_airports"),
                             ("avoid_countries", "exclude_stopover_countries")):
            if getattr(trip, ours):
                p[theirs] = ",".join(getattr(trip, ours))
        if trip.carry_ons:
            p["adults_hand_bags"] = [trip.carry_ons] * trip.adults
        if trip.checked_bags:
            p["adults_hold_bags"] = [trip.checked_bags] * trip.adults
        if trip.children and trip.carry_ons:
            p["children_hand_bags"] = [trip.carry_ons] * trip.children
        if trip.children and trip.checked_bags:
            p["children_hold_bags"] = [trip.checked_bags] * trip.children
        homeward = ask.piece and ask.start[0] in trip.home_airports and ask.start[0] not in trip.origins
        windows = [("dtime", trip.return_depart_hours), ("atime", trip.return_arrive_hours)] if homeward else \
            [("dtime", trip.depart_hours), ("atime", trip.arrive_hours)]
        if ask.depart in trip.late_start_dates and not homeward:
            a, b = trip.depart_hours or [0, 24]
            windows[0] = ("dtime", [max(a, trip.late_start_hour), b])
        if ask.back:
            windows += [("ret_dtime", trip.return_depart_hours), ("ret_atime", trip.return_arrive_hours)]
        lands_home = "atime" if homeward else "ret_atime"
        if trip.home_by and (ask.back or ask.depart if homeward else ask.back) == trip.home_by.date():
            earlier = [w for w in windows if w[0] != lands_home]           # flying home on the last allowed day
            a, b = trip.return_arrive_hours or [0, 24]
            windows = earlier + [(lands_home, [a, min(b, trip.home_by.hour + 1)])]
        for name, hours in windows:
            if hours:
                p[f"{name}_from"], p[f"{name}_to"] = math.floor(hours[0]), min(23, math.ceil(hours[1]))
        return p

    def is_saved(self, trip: Trip, ask: Ask) -> bool:
        return self.cache.has(self.id, self.params(trip, ask))

    def search(self, trip: Trip, ask: Ask) -> list[Offer]:
        params = self.params(trip, ask)
        data = self.cache.read(self.id, params)
        if data is None:
            reply = call_tool(URL, self.name, "search-flight", params, gap=GAP, web=self.web)
            found = reply.get("structuredContent") or {}
            data = self.cache.write(self.id, params, {"itineraries": found.get("itineraries") or [],
                                                      "currency": found.get("currency") or trip.currency})
        offers = []
        for it in data["itineraries"]:
            try:
                out = _leg(it["outbound"])
                home = _leg(it["inbound"]) if it.get("inbound") else None
                price = float(it["price"])
            except (KeyError, TypeError, ValueError, IndexError):
                continue
            link = str(it.get("bookingUrl") or "")
            offers.append(Offer(source=self.id, out=out, home=home, price=price, currency=data["currency"],
                                link=link if link.startswith("https://") else "https://www.kiwi.com", kind="leg" if ask.piece else "ticket",
                                self_transfer=trip.allow_self_transfer and len(set(out.codes + (home.codes if home else []))) > 1
                                and _might_be_self_transfer(out, home),
                                seen_at=data["seen_at"]))
        return offers


def _might_be_self_transfer(out: Leg, home: Leg | None) -> bool:
    """Kiwi doesn't mark self-transfers. If they're allowed, treat a leg that mixes airlines as one, to be safe."""
    return any(len(leg.codes) > 1 for leg in (out, home) if leg)


def _leg(raw: dict) -> Leg:
    segments = []
    for s in raw["segments"]:
        code = s["carrier"]
        number = str(s.get("flightNumber") or "").replace(" ", "")
        segments.append(Segment(
            code=code, airline=airline_name(code) if airline_name(code) != code else (s.get("carrierName") or code),
            number=number if number.startswith(code) else code + number,
            start=s["from"], end=s["to"], depart=s["departureTime"][:19], arrive=s["arrivalTime"][:19],
            cabin=s.get("cabinClass") or ""))
    return Leg(segments)
