"""The flight plan: which trip to take, a backup, and what happens when. Written by code, so it needs no AI."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from . import geo
from .flights import Leg, clock, day, hm, layover_text, money, stops_text
from .rules import TIGHT_MINUTES, Result
from .spec import WEEKDAYS, Trip

SOURCES = {"serpapi": "Google Flights", "kiwi": "Kiwi.com", "skiplagged": "Skiplagged"}


def total(r: Result) -> str:
    return money(r.offer.price, r.offer.currency)


def each(r: Result) -> str:
    return money(r.per_person, r.offer.currency)


# ---------------------------------------------------------------------- the settings in plain words
def _span(a: date | None, b: date | None) -> str:
    if a and b and a != b:
        return f"{day(a)} to {day(b)}"
    return day(a or b) if a or b else ""


def _hour(h: float) -> str:
    h = 0 if h == 24 else h
    t = datetime(2000, 1, 1, int(h), round((h % 1) * 60))
    return "midnight" if h == 0 else "noon" if h == 12 else t.strftime("%I:%M %p").lstrip("0").replace(":00", "")


def _between(hours: list) -> str:
    a, b = hours
    if a == 0:
        return f"by {_hour(b)}"
    return f"after {_hour(a)}" if b == 24 else f"between {_hour(a)} and {_hour(b)}"


def _moment(t: datetime) -> str:
    return day(t) if (t.hour, t.minute) == (23, 59) else f"{day(t)}, {clock(t)}"


def length(r: Result, gap: str = ", ") -> str:
    """'14 days away, 12 full days there, 10 work days missed'"""
    return gap.join([f"{_count(r.days, 'day')} away", f"{_count(r.full_days, 'full day')} there",
                     f"{_count(len(r.work_days), 'work day')} missed"])


def _count(n, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def summary(t: Trip) -> list[str]:
    """Every rule in force, in plain words. Shown above the search button so nothing is hidden."""
    def places(codes):
        return " or ".join(f"{geo.city(c)} ({c})" for c in codes)

    out = []
    if t.origins and t.destinations:
        text = f"{places(t.origins)} to {places(t.destinations)}"
        if t.trip_type == "open_jaw" and t.return_from:
            text += f", flying home from {places(t.return_from)}"
        elif t.one_way:
            text += ", one way"
        out.append(text + (f", landing back at {places(t.return_to)}" if t.return_to and not t.one_way else ""))
    if t.depart_dates:
        out.append("leaving " + ", ".join(day(d) for d in t.depart_dates))
    elif t.depart_from and t.depart_to:
        out.append(f"leaving {_span(t.depart_from, t.depart_to)}")
    if t.depart_weekdays:
        out.append("leaving only on " + ", ".join(WEEKDAYS[d] for d in t.depart_weekdays))
    if not t.one_way:
        if t.stay_mode == "return_window":
            if t.return_earliest and t.return_latest:
                out.append(f"flying home {_span(t.return_earliest, t.return_latest)}")
        else:
            n = f"{t.stay_min} to {t.stay_max}" if t.stay_min != t.stay_max else f"{t.stay_min}"
            unit = "day" + ("" if n == "1" else "s")
            out.append(f"{n} full {unit} there" if t.stay_mode == "full_days" else f"{n} {unit} away")
        if t.return_weekdays:
            out.append("flying home only on " + ", ".join(WEEKDAYS[d] for d in t.return_weekdays))
    if t.arrive_by:
        out.append(f"there by {_moment(t.arrive_by)}")
    if t.leave_after and not t.one_way:
        out.append(f"not flying home before {_moment(t.leave_after)}")
    if t.home_by and not t.one_way:
        out.append(f"home by {_moment(t.home_by)}")
    if t.blackouts:
        out.append("not away " + ", ".join(_span(a, b) for a, b in t.blackouts))
    for hours, text in ((t.depart_hours, "leaving"), (t.arrive_hours, "landing there")):
        if hours:
            out.append(f"{text} {_between(hours)}")
    if t.late_start_dates:
        out.append(f"leaving after {_hour(t.late_start_hour)} on " + ", ".join(day(d) for d in t.late_start_dates))
    if not t.one_way:
        for hours, text in ((t.return_depart_hours, "flying home"), (t.return_arrive_hours, "landing home")):
            if hours:
                out.append(f"{text} {_between(hours)}")
    people = [_count(t.adults, "adult")]
    if t.children:
        people.append(f"{t.children} child{'ren' if t.children > 1 else ''}")
    if t.infants_seat + t.infants_lap:
        people.append(_count(t.infants_seat + t.infants_lap, "infant"))
    out.append(", ".join(people) + f", {Trip.__dataclass_fields__['cabin'].metadata['options'][t.cabin].lower()}")
    if t.carry_ons or t.checked_bags:
        bags = [_count(t.carry_ons, "carry-on")] * bool(t.carry_ons) + [_count(t.checked_bags, "checked bag")] * bool(t.checked_bags)
        out.append(" and ".join(bags) + " each")
    out.append({0: "nonstop only", 3: "any number of stops"}.get(t.max_stops, f"up to {_count(t.max_stops, 'stop')} each way"))
    if t.max_stops:
        if t.max_layover_hours:
            out.append(f"layovers up to {hm(round(t.max_layover_hours * 60)).replace(' 00m', '')}")
        if not t.allow_overnight_layover:
            out.append("no overnight layovers")
        if t.avoid_airports:
            out.append("no layovers at " + ", ".join(t.avoid_airports))
        if t.avoid_countries:
            out.append("no layovers in " + ", ".join(geo.COUNTRIES.get(c, c) for c in t.avoid_countries))
    if t.max_travel_hours:
        out.append(f"at most {t.max_travel_hours:g}h each way")
    if t.airlines_only:
        out.append("only " + ", ".join(geo.airline_name(c) for c in t.airlines_only))
    if t.airlines_exclude:
        out.append("never " + ", ".join(geo.airline_name(c) for c in t.airlines_exclude))
    if t.allow_self_transfer:
        out.append("self-transfers allowed")
    if not t.allow_two_tickets and not t.one_way:
        out.append("one ticket for the whole trip")
    if t.max_per_person:
        out.append(f"at most {money(t.max_per_person, t.currency)} per person")
    if t.max_work_days is not None:
        out.append(f"at most {_count(t.max_work_days, 'work day')} missed")
    return out


# ---------------------------------------------------------------------- choosing trips worth comparing
def shortlist(trip: Trip, results: list[Result]) -> list[tuple[str, Result]]:
    """The best trip under your ranking, then the best in other ways. No trip is listed twice."""
    if not results:
        return []
    picks: list[tuple[str, Result]] = []

    def add(label: str, r: Result | None):
        if r and all(r.id != p.id for _, p in picks):
            picks.append((label, r))

    def best(key, among=results):
        return min(among, key=key, default=None)

    top = results[0]
    add({"price": "Cheapest", "value": "Best value", "fastest": "Shortest travel time"}[trip.rank_by], top)
    add("Cheapest", best(lambda r: (r.per_person, r.stops, r.travel_minutes)))
    add("Cheapest nonstop", best(lambda r: r.per_person, [r for r in results if r.nonstop]))
    calm = [r for r in results if not r.warn]
    if top.warn:
        add("Cheapest with nothing to watch out for", best(lambda r: r.per_person, calm))
    if trip.preferred_from or trip.preferred_to:
        add("Cheapest on your favorite dates", best(lambda r: r.per_person, [r for r in results if r.favorite]))
    if trip.airlines_preferred:
        add("Cheapest on an airline you like", best(lambda r: r.per_person, [r for r in results if r.liked_airline]))
    if not trip.one_way:
        fewest = min(len(r.work_days) for r in results)
        if fewest < len(top.work_days):
            add("Fewest work days missed",
                best(lambda r: r.per_person, [r for r in results if len(r.work_days) == fewest]))
        longest = max(r.full_days or 0 for r in results)
        if longest > (top.full_days or 0):
            add("Longest stay", best(lambda r: r.per_person, [r for r in results if r.full_days == longest]))
    fast = best(lambda r: (r.travel_minutes, r.per_person))
    if top.travel_minutes - fast.travel_minutes >= 120:          # a smaller saving isn't worth a mention
        add("Shortest travel time", fast)
    return picks


def candidates(trip: Trip, results: list[Result], most: int = 10) -> list[tuple[str, Result]]:
    """The shortlist plus the next-best trips that really differ (other dates or airlines). Used by the AI."""
    picks = shortlist(trip, results)
    seen = {(r.offer.out.depart.date(), r.days, tuple(r.offer.out.codes)) for _, r in picks}
    for r in results:
        if len(picks) >= most:
            break
        kind = (r.offer.out.depart.date(), r.days, tuple(r.offer.out.codes))
        if kind not in seen:
            seen.add(kind)
            picks.append(("Also good", r))
    return picks[:most]


def compared(r: Result, top: Result) -> str:
    """How another trip differs from the top pick, in one line."""
    bits = []
    gap = r.per_person - top.per_person
    if abs(gap) >= 1:
        alone = r.per_person == r.offer.price
        bits.append(f"{money(abs(gap), r.offer.currency)} {'more' if gap > 0 else 'less'}{'' if alone else ' per person'}")
    if r.nonstop and not top.nonstop:
        bits.append("nonstop")
    saved = top.travel_minutes - r.travel_minutes
    if abs(saved) >= 60:
        bits.append(f"{hm(abs(saved))} {'less' if saved > 0 else 'more'} travel")
    if r.full_days is not None and top.full_days is not None and r.full_days != top.full_days:
        n = r.full_days - top.full_days
        bits.append(f"{_count(abs(n), 'full day')} {'more' if n > 0 else 'fewer'} there")
    n = len(r.work_days) - len(top.work_days)
    if n:
        bits.append(f"{_count(abs(n), 'work day')} {'more' if n > 0 else 'fewer'} missed")
    if top.warn and not r.warn:
        bits.append("nothing to watch out for")
    return ", ".join(bits)


# ---------------------------------------------------------------------- what happens when
@dataclass
class Step:
    when: str            # "4:00 PM", or "" for a whole-day step
    title: str
    detail: str = ""


def _leg_steps(leg: Leg, last_word: str) -> list[tuple[date, Step]]:
    steps = []
    layovers = leg.layovers
    for i, s in enumerate(leg.segments):
        lands = clock(s.arrive) + ("" if s.arrive.date() == s.depart.date() else f" on {day(s.arrive)}")
        steps.append((s.depart.date(), Step(clock(s.depart), f"Fly {geo.city(s.start)} ({s.start}) to {geo.city(s.end)} ({s.end})",
                                            f"{s.airline} {s.number}, lands {lands}")))
        if i < len(layovers):
            steps.append((s.arrive.date(), Step(clock(s.arrive), f"Layover in {layover_text(layovers[i])}")))
    steps.append((leg.arrive.date(), Step(clock(leg.arrive), last_word)))
    return steps


def timeline(trip: Trip, r: Result) -> list[tuple[str, list[Step]]]:
    """Day by day: [("Wed Dec 30", [Step, ...]), ...]. Dates and times are local to where you are."""
    out, home = r.offer.out, r.offer.home
    abroad = geo.country_of(out.start) != geo.country_of(out.end)
    early = out.depart - timedelta(hours=3 if abroad else 2)
    steps = [(early.date(), Step(clock(early), f"Be at {geo.city(out.start)} airport ({out.start})",
                                 f"{3 if abroad else 2} hours before takeoff"))]
    steps += _leg_steps(out, f"Land in {geo.city(out.end)}")
    if home:
        first, last = out.arrive.date() + timedelta(days=1), home.depart.date() - timedelta(days=1)
        early = home.depart - timedelta(hours=3 if abroad else 2)
        if last >= first:
            n = (last - first).days + 1
            steps.append((first, Step("", f"{_count(n, 'full day')} there: {_span(first, last)}")))
        if home.start != out.end:
            steps.append((first, Step("", f"Get yourself from {geo.city(out.end)} to {geo.city(home.start)}",
                                      "not included in these flights")))
        steps.append((early.date(), Step(clock(early), f"Be at {geo.city(home.start)} airport ({home.start})",
                                         f"{3 if abroad else 2} hours before takeoff")))
        steps += _leg_steps(home, f"Land in {geo.city(home.end)}")
        back = home.arrive.date()
        while back.weekday() not in trip.work_weekdays or back in trip.holidays or \
                (back == home.arrive.date() and home.arrive.hour >= 9):
            back += timedelta(days=1)
            if not trip.work_weekdays or (back - home.arrive.date()).days > 14:
                break
        else:
            steps.append((back, Step("", "First work day back")))
    days: list[tuple[str, list[Step]]] = []
    for d, step in sorted(steps, key=lambda s: s[0]):
        if not days or days[-1][0] != day(d):
            days.append((day(d), []))
        days[-1][1].append(step)
    return days


def to_check(trip: Trip, r: Result) -> list[str]:
    """What to look at before paying."""
    out, home = r.offer.out, r.offer.home
    legs = [leg for leg in (out, home) if leg]
    items = []
    if r.offer.kind == "home_unknown":
        items.append("The site gave the price but not the flight home. Check its times and layovers against your rules "
                     "before paying.")
    if r.offer.kind == "two_tickets":
        items.append("This is two bookings. If you cancel or change one, the other isn't affected, and some airlines "
                     "ask to see a ticket home at check-in.")
    if r.offer.self_transfer:
        items.append("Self-transfer: you collect and re-check bags yourself, and nobody rebooks you if you miss the "
                     "next flight.")
    for way, leg in (("out", out), ("home", home)):
        for lay in leg.layovers if leg else []:
            if lay.minutes < TIGHT_MINUTES:
                items.append(f"On the way {way}, the {lay.airport} connection is only {hm(lay.minutes)}. Ask when the next "
                             "flight is in case you miss it.")
            if lay.overnight:
                items.append(f"On the way {way}, the {lay.airport} layover is overnight ({hm(lay.minutes)}). Look for a "
                             "lounge or hotel.")
    countries = []
    for leg in legs:
        for code in [leg.end] + [lay.airport for lay in leg.layovers]:
            c = geo.country_of(code)
            if c and c != geo.country_of(out.start) and c not in countries:
                countries.append(c)
    if countries:
        names = ", ".join(geo.COUNTRIES.get(c, c) for c in countries)
        items.append(f"Entry or transit rules for: {names}. Check visas and passport validity.")
    if not trip.checked_bags:
        items.append("Bags aren't included in this search. Compare the final price with the bags you need.")
    items.append("Prices change through the day. The booking page has the final one.")
    return items


def why_top(trip: Trip, results: list[Result]) -> list[str]:
    """Plain reasons for the top pick, from the numbers."""
    top = results[0]
    n = len(results)
    first = {"price": f"The cheapest of {_count(n, 'trip')} that fit your rules.",
             "value": f"The best mix of price, stops and travel time out of {_count(n, 'trip')} that fit your rules.",
             "fastest": f"The shortest travel time of {_count(n, 'trip')} that fit your rules."}[trip.rank_by]
    why = [first]
    if trip.target_per_person:
        gap = trip.target_per_person - top.per_person
        why.append(f"{money(abs(gap), top.offer.currency)} per person {'under' if gap >= 0 else 'over'} your target.")
    if top.offer.typical:
        lo, hi = (money(x, top.offer.currency) for x in top.offer.typical)
        why.append(f"Google says {lo} to {hi} in total is usual for this route.")
    if top.nonstop:
        why.append("No stops, so no connection to miss.")
    return why


def facts(r: Result) -> str:
    """One line per trip for the AI, containing everything it may talk about."""
    o = r.offer

    def leg(name, g: Leg) -> str:
        lay = "; ".join(f"layover {layover_text(x)}" for x in g.layovers)
        return (f"{name} {day(g.depart)} {clock(g.depart)} {g.route}, lands {day(g.arrive)} {clock(g.arrive)}, "
                f"{stops_text(g)}, {hm(g.minutes)}, {' + '.join(g.airlines)}" + (f", {lay}" if lay else ""))

    bits = [f"{total(r)} total, {each(r)} each", leg("out", o.out)]
    bits.append(leg("home", o.home) if o.home else f"home {o.home_date}, details not given" if o.home_date else "one way")
    if r.days is not None:
        bits.append(length(r))
    if r.good or r.warn:
        bits.append("notes: " + "; ".join(r.good + r.warn))
    kind = {"two_tickets": "two bookings, one out and one home", "home_unknown": "one ticket, flight home not shown"}
    bits.append(f"{kind.get(o.kind, 'one ticket')}, sold by {SOURCES.get(o.source, o.source)}")
    return " | ".join(bits)
