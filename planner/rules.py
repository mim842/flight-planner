"""
Checks every flight against your settings and works out the numbers shown in results.

Flight sites filter too, but their filters miss things, so nothing is shown until it passes here.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from . import geo
from .flights import Leg, Offer, hm
from .spec import Trip, departure_dates, is_favorite, is_work_day, touches_blackout

TIGHT_MINUTES = 75        # connections shorter than this get a warning


@dataclass
class Result:
    """An offer that passed your rules, with everything the screens need."""
    offer: Offer
    per_person: float
    days: int | None                 # departure date to flight-home date
    full_days: int | None            # whole days there, not counting the day you land or leave
    nights: int | None
    work_days: list = field(default_factory=list)      # work days you'd miss
    travel_minutes: int = 0
    stops: int = 0
    good: list = field(default_factory=list)           # short positive tags
    warn: list = field(default_factory=list)           # short warning tags
    favorite: bool = False
    liked_airline: bool = False
    value: float = 0.0
    also: list = field(default_factory=list)           # same flights, pricier elsewhere: (source, price, link)

    @property
    def id(self) -> str:
        return self.offer.id

    @property
    def nonstop(self) -> bool:
        return self.stops == 0


def _hours_ok(when: datetime, window: list | None) -> bool:
    if not window:
        return True
    h = when.hour + when.minute / 60
    return window[0] <= h <= window[1]


def leg_problem(trip: Trip, leg: Leg) -> str | None:
    """The first rule this direction breaks, or None."""
    if trip.max_stops < 3 and leg.stops > trip.max_stops:
        return "too many stops"
    for lay in leg.layovers:
        if lay.changes_airport and not trip.allow_airport_change:
            return "changes airport during a layover"
        if trip.max_layover_hours and lay.minutes > trip.max_layover_hours * 60:
            return "layover too long"
        if lay.minutes < trip.min_layover_minutes:
            return "connection too short"
        if lay.overnight and not trip.allow_overnight_layover:
            return "overnight layover"
        if lay.airport in trip.avoid_airports or lay.next_airport in trip.avoid_airports:
            return "connects at an airport you avoid"
        if geo.country_of(lay.airport) in trip.avoid_countries:
            return "connects in a country you avoid"
    if trip.max_travel_hours and leg.minutes > trip.max_travel_hours * 60:
        return "journey too long"
    if trip.airlines_only and any(s.code not in trip.airlines_only for s in leg.segments):
        return "uses another airline"
    if any(s.code in trip.airlines_exclude for s in leg.segments):
        return "uses an airline you avoid"
    if trip.hide_mixed_cabin and other_cabins(trip, leg):
        return "part of the journey is in another cabin"
    return None


def other_cabins(trip: Trip, leg: Leg) -> list[str]:
    word = {"economy": "economy", "premium": "premium", "business": "business", "first": "first"}[trip.cabin]
    return sorted({s.cabin for s in leg.segments if s.cabin and not s.cabin.lower().startswith(word)})


def out_problem(trip: Trip, leg: Leg, allowed_days: set[date]) -> str | None:
    if not any(leg.start == a for a in trip.origins):
        return "leaves from a different airport"
    if leg.end not in trip.destinations:
        return "lands at a different airport"
    if leg.depart.date() not in allowed_days:
        return "leaves on a day you didn't allow"
    if not _hours_ok(leg.depart, trip.depart_hours):
        return "leaves at the wrong time of day"
    if leg.depart.date() in trip.late_start_dates and leg.depart.hour < trip.late_start_hour:
        return "leaves before you finish work"
    if not _hours_ok(leg.arrive, trip.arrive_hours):
        return "lands there at the wrong time of day"
    if trip.arrive_by and leg.arrive > trip.arrive_by:
        return "lands there too late"
    return leg_problem(trip, leg)


def home_problem(trip: Trip, leg: Leg, origin: str) -> str | None:
    if leg.start not in trip.home_airports:
        return "flies home from a different airport"
    if leg.end not in trip.lands_back_at(origin):
        return "lands back at a different airport"
    if trip.return_weekdays and leg.depart.weekday() not in trip.return_weekdays:
        return "flies home on a day you didn't allow"
    if not _hours_ok(leg.depart, trip.return_depart_hours):
        return "flies home at the wrong time of day"
    if not _hours_ok(leg.arrive, trip.return_arrive_hours):
        return "lands home at the wrong time of day"
    if trip.leave_after and leg.depart < trip.leave_after:
        return "flies home too early"
    if trip.home_by and leg.arrive > trip.home_by:
        return "gets home too late"
    return leg_problem(trip, leg)


def stay_problem(trip: Trip, out: Leg, home_day: date) -> str | None:
    if trip.stay_mode == "return_window":
        if trip.return_earliest and home_day < trip.return_earliest or trip.return_latest and home_day > trip.return_latest:
            return "flies home outside your dates"
        return None
    length = (home_day - out.arrive.date()).days - 1 if trip.stay_mode == "full_days" else \
        (home_day - out.depart.date()).days
    if length < trip.stay_min:
        return "stay too short"
    if length > trip.stay_max:
        return "stay too long"
    return None


def missed_work(trip: Trip, out: Leg, home: Leg | None, home_day: date | None = None) -> list[date]:
    """Work days you'd miss. Leaving after work, or landing home before 9 AM, doesn't use that day."""
    first = out.depart.date()
    last = home.arrive.date() if home else (home_day or first)
    days = []
    for i in range((last - first).days + 1):
        d = first + timedelta(days=i)
        if not is_work_day(trip, d):
            continue
        if d == first and out.depart.hour >= trip.late_start_hour:
            continue
        if home and d == last and d != first and home.arrive.hour < 9:
            continue
        days.append(d)
    return days


def check(trip: Trip, offer: Offer, allowed_days: set[date]) -> str | None:
    """The first rule this offer breaks, or None if it's fine. Fares with an unknown flight home are only part-checked."""
    if offer.self_transfer and not trip.allow_self_transfer:
        return "separate tickets with a self-transfer"
    if offer.kind == "two_tickets" and not trip.allow_two_tickets:
        return "two one-way tickets"
    bad = out_problem(trip, offer.out, allowed_days)
    if bad:
        return bad
    if trip.max_per_person and offer.price / trip.seats > trip.max_per_person:
        return "over your highest price"
    if trip.one_way:
        return None
    if offer.home is None:
        if not offer.home_date:
            return "no flight home"
        home_day = date.fromisoformat(offer.home_date)
        first, last = offer.out.depart.date(), home_day
    else:
        bad = home_problem(trip, offer.home, offer.out.start)
        if bad:
            return bad
        home_day = offer.home.depart.date()
        first, last = offer.out.depart.date(), offer.home.arrive.date()
        if offer.home.depart <= offer.out.arrive:
            return "flies home before you land"
        if trip.trip_type == "round_trip" and not geo.same_place(offer.out.end, offer.home.start):
            return "flies home from a different city"
    bad = stay_problem(trip, offer.out, home_day)
    if bad:
        return bad
    if touches_blackout(trip, first, last):
        return "overlaps dates you can't be away"
    if trip.max_work_days is not None and len(missed_work(trip, offer.out, offer.home, home_day)) > trip.max_work_days:
        return "misses too many work days"
    return None


def describe(trip: Trip, offer: Offer) -> Result:
    """Numbers and tags for one accepted offer."""
    out, home = offer.out, offer.home
    home_day = home.depart.date() if home else (date.fromisoformat(offer.home_date) if offer.home_date else None)
    legs = [leg for leg in (out, home) if leg]
    r = Result(
        offer=offer,
        per_person=offer.price / trip.seats,
        days=(home_day - out.depart.date()).days if home_day else None,
        full_days=max(0, (home_day - out.arrive.date()).days - 1) if home_day else None,
        nights=(home_day - out.arrive.date()).days if home_day else None,
        work_days=missed_work(trip, out, home, home_day),
        travel_minutes=sum(leg.minutes for leg in legs),
        stops=sum(leg.stops for leg in legs),
    )
    codes = {s.code for leg in legs for s in leg.segments}
    liked = [geo.airline_name(c) for c in trip.airlines_preferred if c in codes]
    stay = r.full_days if trip.stay_mode == "full_days" else r.days
    r.favorite = is_favorite(trip, out.depart.date(), None) and (not trip.preferred_stay or stay == trip.preferred_stay)
    r.liked_airline = bool(liked)

    if r.nonstop and home:
        r.good.append("Nonstop both ways")
    elif r.nonstop:
        r.good.append("Nonstop" if trip.one_way else "Nonstop out")
    if trip.target_per_person and r.per_person <= trip.target_per_person:
        r.good.append("Under your target")
    if r.favorite:
        r.good.append("Favorite dates")
    r.good += liked
    if offer.typical and offer.price < offer.typical[0]:
        r.good.append("Lower than usual")

    if offer.kind == "two_tickets":
        r.warn.append("Two bookings: out and home")
    if offer.kind == "home_unknown":
        r.warn.append("Flight home not checked")
    if offer.self_transfer:
        r.warn.append("Self-transfer: a missed connection is your problem")
    for lay in (lay for leg in legs for lay in leg.layovers):
        if lay.minutes < TIGHT_MINUTES:
            r.warn.append(f"Tight connection: {hm(lay.minutes)} in {lay.airport}")
        if lay.overnight:
            r.warn.append(f"Overnight layover in {lay.airport}")
        if lay.changes_airport:
            r.warn.append(f"Change airport: {lay.airport} to {lay.next_airport}")
    cabins = sorted({c for leg in legs for c in other_cabins(trip, leg)})
    if cabins:
        r.warn.append(f"Part of the journey is in {' and '.join(cabins)}")
    late = [s.number for leg in legs for s in leg.segments if s.often_late]
    if late:
        r.warn.append(f"Often late: {', '.join(late)}")
    if offer.typical and offer.price > offer.typical[1]:
        r.warn.append("Pricier than usual for these dates")

    r.good, r.warn = list(dict.fromkeys(r.good)), list(dict.fromkeys(r.warn))
    r.value = r.per_person + trip.stop_cost * r.stops + trip.hour_cost * r.travel_minutes / 60
    return r


def pair_one_ways(trip: Trip, offers: list[Offer], allowed: set[tuple], keep: int = 6) -> list[Offer]:
    """
    Turn one-way fares into two-ticket trips, for journeys the no-key sites can't price as one ticket.
    Only the cheapest few flights per date and airport that already pass your rules are combined.
    """
    outs, homes = {}, {}
    days = {d for d, _ in allowed}
    for o in sorted(offers, key=lambda o: o.price):
        leg = o.out
        if leg.start in trip.origins and leg.end in trip.destinations and not out_problem(trip, leg, days):
            outs.setdefault((leg.depart.date(), leg.start), []).append(o)
        elif leg.start in trip.home_airports and not leg_problem(trip, leg):
            homes.setdefault(leg.depart.date(), []).append(o)
    pairs = []
    for dep, ret in allowed:
        for a in (a for origin in trip.origins for a in outs.get((dep, origin), [])[:keep]):
            fits = [b for b in homes.get(ret, []) if not home_problem(trip, b.out, a.out.start)]
            for b in fits[:keep]:
                pairs.append(Offer(source=a.source, out=a.out, home=b.out, price=a.price + b.price,
                                   currency=a.currency, link=a.link, kind="two_tickets",
                                   self_transfer=a.self_transfer or b.self_transfer,
                                   seen_at=min(a.seen_at, b.seen_at), home_link=b.link, home_source=b.source))
    return pairs


def evaluate(trip: Trip, offers: list[Offer], pairs: list[tuple], today: date):
    """Raw offers in, ranked results out: (checked results, fares to finish checking by hand, reasons for removal)."""
    allowed_days = set(departure_dates(trip, today))
    singles = [o for o in offers if o.kind == "leg"]
    offers = [o for o in offers if o.kind != "leg"]
    if singles:
        if trip.one_way:
            offers += singles
        else:
            offers += pair_one_ways(trip, singles, set(pairs))

    removed: Counter = Counter()
    best: dict[tuple, Offer] = {}
    pricier: dict[tuple, list] = {}
    for o in sorted(offers, key=lambda o: o.price):
        why = check(trip, o, allowed_days)
        if why:
            removed[why] += 1
            continue
        if o.signature in best:
            if o.source not in [best[o.signature].source] + [s for s, _, _ in pricier.get(o.signature, [])]:
                pricier.setdefault(o.signature, []).append((o.source, o.price, o.link))
            continue
        best[o.signature] = o
    results, unchecked = [], []
    for sig, o in best.items():
        r = describe(trip, o)
        r.also = pricier.get(sig, [])
        (unchecked if o.kind == "home_unknown" else results).append(r)
    return rank(trip, results), rank(trip, unchecked), removed


def rank(trip: Trip, results: list[Result]) -> list[Result]:
    keys = {"price": lambda r: (r.per_person, r.stops, r.travel_minutes),
            "value": lambda r: (r.value, r.per_person),
            "fastest": lambda r: (r.travel_minutes, r.per_person)}
    return sorted(results, key=keys[trip.rank_by])
