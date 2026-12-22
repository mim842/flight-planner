"""
Skiplagged, through its public search server (https://skiplagged.github.io/mcp). No key.

Hidden-city fares are always left out: they break airline rules and don't work with checked bags or return tickets.
For its cheapest round trips Skiplagged only describes the outbound flight, so those fares are kept separate and
marked "flight home not checked".
"""
from __future__ import annotations

import re

from ..flights import Leg, Offer, Segment
from ..geo import airline_name
from ..spec import Trip
from . import Ask, Source, call_tool

URL = "https://mcp.skiplagged.com/mcp"
GAP = 6.0           # seconds between requests. It blocks anyone who sends more than about 12 a minute.
CURRENCIES = {"USD", "AUD", "BRL", "CAD", "CHF", "CNY", "CZK", "DKK", "EUR", "GBP", "HKD", "IDR", "INR", "JPY", "KRW",
              "MXN", "MYR", "PLN", "RON", "SEK", "SGD", "TRY", "TWD", "UAH", "VND"}
SEGMENT = re.compile(r"([A-Z]{3}) → ([A-Z]{3}) \((\d{4}-\d\d-\d\d \d\d:\d\d)\S* → (\d{4}-\d\d-\d\d \d\d:\d\d)\S*\)")
BOOK = re.compile(r"\[Book\]\((\S+?)\)\s*\|")


class Skiplagged(Source):
    id = "skiplagged"
    name = "Skiplagged"
    workers = 2

    def seconds(self, questions: int) -> float:
        return 6.2 * questions

    def blocked(self, trip: Trip) -> str | None:
        if trip.currency not in CURRENCIES:
            return f"doesn't show prices in {trip.currency}"
        return None

    def params(self, trip: Trip, ask: Ask) -> dict:
        p = {
            "origin": ask.start[0], "destination": ask.end[0], "departureDate": ask.depart.isoformat(),
            "adults": trip.adults, "fareClass": trip.cabin, "currency": trip.currency,
            "sort": "price", "limit": 50,
            "includeHiddenCity": False, "includeVirtualInterlining": trip.allow_self_transfer,
        }
        if len(ask.start) > 1:
            p["additionalOrigins"] = list(ask.start[1:3])
        if len(ask.end) > 1:
            p["additionalDestinations"] = list(ask.end[1:3])
        if ask.back:
            p["returnDate"] = ask.back.isoformat()
        for ours, theirs in (("children", "children"), ("infants_lap", "infantsLap"), ("infants_seat", "infantsSeat")):
            if getattr(trip, ours):
                p[theirs] = getattr(trip, ours)
        if trip.max_stops < 2:
            p["maxStops"] = ("none", "one")[trip.max_stops]
        if trip.max_layover_hours:
            p["maxLayoverDuration"] = int(trip.max_layover_hours * 60)
        if trip.airlines_only:
            p["preferredAirlines"] = list(trip.airlines_only)
        if trip.airlines_exclude:
            p["excludedAirlines"] = list(trip.airlines_exclude)
        homeward = ask.piece and ask.start[0] in trip.home_airports and ask.start[0] not in trip.origins
        hours = trip.return_depart_hours if homeward else trip.depart_hours
        if ask.depart in trip.late_start_dates and not homeward:
            a, b = trip.depart_hours or [0, 24]
            hours = [max(a, trip.late_start_hour), b]
        if hours:
            p["departureTimeEarliest"] = int(hours[0] * 60)
            p["departureTimeLatest"] = min(1439, int(hours[1] * 60))
        return p

    def is_saved(self, trip: Trip, ask: Ask) -> bool:
        return self.cache.has(self.id, self.params(trip, ask))

    def search(self, trip: Trip, ask: Ask) -> list[Offer]:
        params = self.params(trip, ask)
        data = self.cache.read(self.id, params)
        if data is None:
            result = call_tool(URL, self.name, "sk_flights_search", params, timeout=75, gap=GAP)
            flights = (result.get("structuredContent") or {}).get("flights") or []
            text = "\n".join(c.get("text", "") for c in result.get("content") or [])
            rows = {m.group(1): line for line in text.splitlines() if (m := BOOK.search(line))}
            keep = [{"id": f.get("id", ""), "price": f["price"]["amount"], "currency": f["price"].get("currency"),
                     "attributes": f.get("attributes") or [], "basis": f.get("priceBasis"), "link": f.get("deepLink", ""),
                     "row": rows.get(f.get("deepLink"), "")} for f in flights if f.get("price")]
            data = self.cache.write(self.id, params, {"flights": keep})
        offers = []
        for f in data["flights"]:
            if any("hidden" in a for a in f["attributes"]):
                continue
            out, home = _legs(f["id"], f["row"], bool(ask.back))
            if out is None:
                continue
            kind = "leg" if ask.piece else "ticket" if not ask.back else \
                "two_tickets" if home is not None and f["basis"] == "separate_tickets" else \
                "ticket" if home is not None else "home_unknown"
            offers.append(Offer(
                source=self.id, out=out, home=home, price=float(f["price"]), currency=f["currency"] or trip.currency,
                link=f["link"], kind=kind, self_transfer=any("virtual" in a for a in f["attributes"]),
                home_date=ask.back.isoformat() if ask.back and home is None else "", seen_at=data["seen_at"]))
        return offers


def _legs(card_id: str, row: str, returning: bool) -> tuple[Leg | None, Leg | None]:
    """Flight numbers come from the card, airports and times from the matching table row."""
    numbers = card_id.split("trip=", 1)[1].split(",") if "trip=" in card_id else []
    parts = row.split("Return:<br/>") if returning else [row]
    legs = []
    for i, text in enumerate(parts[:2]):
        flights = numbers[i].split("-") if i < len(numbers) else []
        found = SEGMENT.findall(text)
        if not found or len(found) != len(flights):
            return (None, None) if i == 0 else (legs[0], None)
        legs.append(Leg([Segment(code=n[:2], airline=airline_name(n[:2]), number=n, start=a, end=b,
                                 depart=t1.replace(" ", "T"), arrive=t2.replace(" ", "T"))
                         for n, (a, b, t1, t2) in zip(flights, found)]))
    return legs[0], legs[1] if len(legs) > 1 else None
