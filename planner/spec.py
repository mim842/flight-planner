"""
Every trip setting the app understands, defined once.

The form, the search engine and the AI helper all read this list, so a setting always means the same thing in all
three places. To add a setting: add a line here, use it in rules.py or a source, and put its widget in app.py.
"""
from __future__ import annotations

import copy
import dataclasses as dc
import re
from datetime import date, datetime, time, timedelta

from . import geo

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
CURRENCIES = ["USD", "EUR", "GBP", "CAD", "AUD", "INR", "TRY", "MXN", "JPY", "CHF", "SGD", "HKD", "SEK", "DKK",
              "PLN", "CZK", "BRL", "CNY", "KRW", "IDR", "MYR", "RON", "TWD", "VND", "AED", "SAR", "QAR", "PKR",
              "NZD", "ZAR", "NOK", "THB", "PHP"]


class SettingError(ValueError):
    """A value that doesn't fit its setting. The text is shown to people, so keep it plain."""


def _opt(default, kind: str, label: str, about: str, group: str, **extra):
    meta = {"kind": kind, "label": label, "about": about, "group": group, **extra}
    if isinstance(default, (list, dict)):
        return dc.field(default_factory=lambda: copy.deepcopy(default), metadata=meta)
    return dc.field(default=default, metadata=meta)


@dc.dataclass
class Trip:
    # ---- Where
    trip_type: str = _opt("round_trip", "choice", "Trip type",
                          "round_trip = fly home from the same place; open_jaw = land in one city and fly home from "
                          "another; one_way = no flight home", "Where",
                          options={"round_trip": "Round trip", "open_jaw": "Home from a different city",
                                   "one_way": "One way"})
    origins: list = _opt([], "airports", "Leave from",
                         "airports to leave from. The first is the main one; any others are compared with it", "Where")
    destinations: list = _opt([], "airports", "Fly to", "airports to land at; any of them is fine", "Where")
    return_from: list = _opt([], "airports", "Fly home from", "only for open_jaw: airports to fly home from", "Where")
    return_to: list = _opt([], "airports", "Land back at",
                           "airports to land at when coming home. Empty = the airport you left from", "Where")
    # ---- When
    depart_from: date | None = _opt(None, "date", "Earliest departure", "first day you could leave home", "When")
    depart_to: date | None = _opt(None, "date", "Latest departure", "last day you could leave home", "When")
    depart_dates: list = _opt([], "dates", "Only these departure dates",
                              "exact departure dates. If given, they replace the earliest/latest window", "When")
    depart_weekdays: list = _opt([], "weekdays", "Leave only on", "weekdays you can leave on. Empty = any", "When")
    stay_mode: str = _opt("days", "choice", "Count the trip as",
                          "days = days from the departure date to the date of the flight home; full_days = whole days at "
                          "the destination, not counting the day you land or the day you leave; return_window = fly "
                          "home between two dates", "When",
                          options={"days": "Days away", "full_days": "Full days there",
                                   "return_window": "Fly home between dates"})
    stay_min: int = _opt(7, "int", "Shortest stay", "shortest stay, in the unit set by stay_mode", "When", lo=0, hi=120)
    stay_max: int = _opt(7, "int", "Longest stay", "longest stay, in the unit set by stay_mode", "When", lo=0, hi=120)
    return_earliest: date | None = _opt(None, "date", "Earliest flight home", "only for return_window: first date to fly home",
                                        "When")
    return_latest: date | None = _opt(None, "date", "Latest flight home", "only for return_window: last date to fly home",
                                      "When")
    return_weekdays: list = _opt([], "weekdays", "Fly home only on", "weekdays you can fly home on. Empty = any", "When")
    arrive_by: datetime | None = _opt(None, "datetime", "Land there by",
                                      "latest date and time to land at the destination, e.g. for an event", "When")
    leave_after: datetime | None = _opt(None, "datetime", "Don't fly home before",
                                        "earliest date and time the flight home may take off", "When")
    home_by: datetime | None = _opt(None, "datetime", "Be home by",
                                    "latest date and time to land back home. Hard rule", "When")
    blackouts: list = _opt([], "date_ranges", "Dates you can't be away",
                           "date ranges the trip must not touch, e.g. work deadlines", "When")
    # ---- Times of day
    depart_hours: list | None = _opt(None, "hours", "Leave home between",
                                     "hours of the day for the outbound takeoff, e.g. [17, 24]", "Times of day")
    late_start_dates: list = _opt([], "dates", "Days you can only leave after work",
                                  "on these departure dates only, take off at late_start_hour or later",
                                  "Times of day")
    late_start_hour: int = _opt(17, "int", "Work ends at",
                                "hour work ends. Used by late_start_dates and to count work days missed",
                                "Times of day", lo=0, hi=23)
    arrive_hours: list | None = _opt(None, "hours", "Land there between", "hours of the day to land at the destination",
                                     "Times of day")
    return_depart_hours: list | None = _opt(None, "hours", "Take off for home between",
                                            "hours of the day for the flight home to take off", "Times of day")
    return_arrive_hours: list | None = _opt(None, "hours", "Land at home between",
                                            "hours of the day to land back home", "Times of day")
    # ---- Travelers
    adults: int = _opt(1, "int", "Adults", "travelers aged 12+", "Travelers", lo=1, hi=9)
    children: int = _opt(0, "int", "Children (2-11)", "travelers aged 2-11", "Travelers", lo=0, hi=8)
    infants_seat: int = _opt(0, "int", "Infants with a seat", "under 2, in their own seat", "Travelers", lo=0, hi=4)
    infants_lap: int = _opt(0, "int", "Infants on lap", "under 2, on an adult's lap", "Travelers", lo=0, hi=4)
    cabin: str = _opt("economy", "choice", "Cabin", "cabin class", "Travelers",
                      options={"economy": "Economy", "premium": "Premium economy", "business": "Business",
                               "first": "First"})
    carry_ons: int = _opt(0, "int", "Carry-on bags each", "carry-on bags per person to include in the price",
                          "Travelers", lo=0, hi=1)
    checked_bags: int = _opt(0, "int", "Checked bags each",
                             "checked bags per person to include in the price. Only Kiwi.com can price these",
                             "Travelers", lo=0, hi=2)
    # ---- Flights
    max_stops: int = _opt(2, "int", "Most stops each way", "0 = nonstop only, 1, 2, or 3 = any number", "Flights",
                          lo=0, hi=3)
    max_layover_hours: float | None = _opt(None, "float", "Longest layover (hours)",
                                           "no layover may be longer than this. null = no limit", "Flights", lo=1, hi=48)
    min_layover_minutes: int = _opt(30, "int", "Shortest layover (minutes)", "no connection may be shorter than this",
                                    "Flights", lo=0, hi=600)
    allow_overnight_layover: bool = _opt(True, "bool", "Allow overnight layovers",
                                         "false = reject layovers that take up most of a night", "Flights")
    max_travel_hours: float | None = _opt(None, "float", "Longest journey each way (hours)",
                                          "door-to-door flight and layover time in one direction. null = no limit",
                                          "Flights", lo=1, hi=90)
    airlines_only: list = _opt([], "airlines", "Only these airlines", "every flight must be on one of these", "Flights")
    airlines_exclude: list = _opt([], "airlines", "Never these airlines", "no flight may be on these", "Flights")
    airlines_preferred: list = _opt([], "airlines", "Airlines you like",
                                    "highlighted in results, never used to remove trips", "Flights")
    avoid_airports: list = _opt([], "airports", "No layovers at", "airports you don't want to connect through",
                                "Flights")
    avoid_countries: list = _opt([], "countries", "No layovers in", "countries you don't want to connect through",
                                 "Flights")
    allow_self_transfer: bool = _opt(False, "bool", "Allow self-transfers",
                                     "connections on separate tickets: if you miss one, nobody rebooks you", "Flights")
    allow_two_tickets: bool = _opt(True, "bool", "Allow two one-way tickets",
                                   "one ticket out and another ticket home. No missed-connection risk", "Flights")
    allow_airport_change: bool = _opt(False, "bool", "Allow changing airports in a layover",
                                      "land at one airport and leave from another in the same city", "Flights")
    hide_mixed_cabin: bool = _opt(False, "bool", "Hide mixed-cabin trips",
                                  "remove trips where part of the journey is in a different cabin", "Flights")
    # ---- Price
    currency: str = _opt("USD", "choice", "Currency", "3-letter currency code", "Price",
                         options={c: c for c in CURRENCIES})
    target_per_person: float | None = _opt(None, "float", "Target price per person",
                                           "highlighted in results, never used to remove trips", "Price", lo=1,
                                           hi=1_000_000)
    max_per_person: float | None = _opt(None, "float", "Highest price per person",
                                        "hard limit: trips above it are removed", "Price", lo=1, hi=1_000_000)
    # ---- Work days and highlights
    work_weekdays: list = _opt([0, 1, 2, 3, 4], "weekdays", "Work days", "weekdays you work", "Work and highlights")
    holidays: list = _opt([], "dates", "Days you already have off",
                          "public holidays and days off that don't count as missed work", "Work and highlights")
    max_work_days: int | None = _opt(None, "int", "Most work days missed",
                                     "hard limit on work days used. null = no limit", "Work and highlights", lo=0,
                                     hi=90)
    preferred_from: date | None = _opt(None, "date", "Favorite departure, from",
                                       "start of the departure dates to highlight and search first",
                                       "Work and highlights")
    preferred_to: date | None = _opt(None, "date", "Favorite departure, to",
                                     "end of the departure dates to highlight and search first", "Work and highlights")
    preferred_stay: int | None = _opt(None, "int", "Favorite length",
                                      "stay length to highlight, in the unit set by stay_mode", "Work and highlights",
                                      lo=0, hi=120)
    # ---- Ranking
    rank_by: str = _opt("price", "choice", "Sort by",
                        "price = cheapest first; value = price plus what your time and stops are worth; fastest = "
                        "shortest travel time first", "Ranking",
                        options={"price": "Cheapest", "value": "Best value", "fastest": "Fastest"})
    stop_cost: float = _opt(75, "float", "A stop is worth",
                            "for value ranking: how much more per person you'd pay to avoid one stop. Raise it when "
                            "someone prefers direct flights", "Ranking", lo=0, hi=5000)
    hour_cost: float = _opt(15, "float", "An hour is worth",
                            "for value ranking: how much more per person you'd pay to save one hour of travel",
                            "Ranking", lo=0, hi=1000)
    # ---- Search size
    max_date_pairs: int = _opt(30, "int", "Date combinations to check",
                               "most date combinations to check in one search. If there are more, an even spread is "
                               "checked first", "Search size", lo=1, hi=300)
    max_searches: int = _opt(100, "int", "Most Google Flights searches to spend",
                             "hard cap on paid SerpApi searches in one run", "Search size", lo=1, hi=1000)
    outbounds_per_date: int = _opt(3, "int", "Outbound flights to follow up",
                                   "Google Flights only: how many of the cheapest outbound flights to look up return "
                                   "flights for. Each one costs a search", "Search size", lo=1, hi=8)

    # ------------------------------------------------------------------ handy values
    @property
    def seats(self) -> int:
        """People the total is divided by. Lap infants are left out because they pay little or nothing."""
        return self.adults + self.children + self.infants_seat

    @property
    def one_way(self) -> bool:
        return self.trip_type == "one_way"

    @property
    def home_airports(self) -> list:
        return self.return_from if self.trip_type == "open_jaw" and self.return_from else self.destinations

    def lands_back_at(self, origin: str) -> list:
        return self.return_to or [origin]

    def plain_round_trip(self, origin: str) -> bool:
        """True when a normal round-trip fare fits: same city both ways at each end."""
        return self.trip_type == "round_trip" and self.lands_back_at(origin) == [origin]

    def copy(self) -> "Trip":
        return copy.deepcopy(self)

    # ------------------------------------------------------------------ JSON
    def to_dict(self, only_changed: bool = False) -> dict:
        base = Trip()
        return {f.name: _plain(getattr(self, f.name)) for f in dc.fields(self)
                if not only_changed or getattr(self, f.name) != getattr(base, f.name)}

    @classmethod
    def from_dict(cls, data: dict) -> "Trip":
        trip, _, _ = cls().with_changes(data)
        return trip

    def with_changes(self, changes: dict) -> tuple["Trip", list[str], list[str]]:
        """Apply {setting: value}. Returns (new trip, names that changed, plain-English problems)."""
        new, changed, problems = self.copy(), [], []
        for name, value in (changes or {}).items():
            if name not in FIELDS:
                problems.append(f"There is no setting called '{name}'.")
                continue
            try:
                value = coerce(name, value)
            except SettingError as e:
                problems.append(f"{FIELDS[name].metadata['label']}: {e}")
                continue
            if value != getattr(new, name):
                setattr(new, name, value)
                changed.append(name)
        return new, changed, problems


FIELDS: dict[str, dc.Field] = {f.name: f for f in dc.fields(Trip)}
_OPTIONAL = {n for n, f in FIELDS.items() if f.default is None}


def _plain(v):
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%dT%H:%M")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return v


# ---------------------------------------------------------------------- reading values from the form, a file or the AI
def _to_date(v) -> date:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v).strip()[:10])
    except ValueError:
        raise SettingError(f"'{v}' is not a date like 2027-01-31.") from None


def _to_datetime(v) -> datetime:
    if isinstance(v, datetime):
        return v.replace(tzinfo=None, second=0, microsecond=0)
    if isinstance(v, date):
        return datetime.combine(v, time(23, 59))
    text = str(v).strip().replace(" ", "T")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return datetime.combine(date.fromisoformat(text), time(23, 59))
    if text.endswith("T24:00") or text.endswith("T24:00:00"):
        return datetime.combine(_to_date(text), time(23, 59))
    try:
        return datetime.fromisoformat(text).replace(tzinfo=None, second=0, microsecond=0)
    except ValueError:
        raise SettingError(f"'{v}' is not a date and time like 2027-01-31T12:00.") from None


def _to_hour(v) -> float:
    if isinstance(v, str) and ":" in v:
        h, m = v.split(":")[:2]
        v = int(h) + int(m) / 60
    try:
        h = float(v)
    except (TypeError, ValueError):
        raise SettingError(f"'{v}' is not an hour between 0 and 24.") from None
    if not 0 <= h <= 24:
        raise SettingError(f"'{v}' is not an hour between 0 and 24.")
    return int(h) if h == int(h) else h


def _to_weekday(v) -> int:
    if isinstance(v, bool):
        raise SettingError("use weekday names like Mon or Fri.")
    if isinstance(v, int) or str(v).strip().isdigit():
        if 0 <= int(v) <= 6:
            return int(v)
    for i, name in enumerate(WEEKDAYS):
        if str(v).strip().lower().startswith(name.lower()):
            return i
    raise SettingError(f"'{v}' is not a weekday. Use names like Mon or Fri.")


def _as_list(v) -> list:
    if v is None or v == "":
        return []
    if isinstance(v, str):
        return [p.strip() for p in re.split(r"[,;/]", v) if p.strip()]
    return list(v) if isinstance(v, (list, tuple, set)) else [v]


def _unique(items) -> list:
    return list(dict.fromkeys(items))


def coerce(name: str, value):
    """Turn a raw value into the right type for a setting, or raise SettingError in plain words."""
    meta = FIELDS[name].metadata
    kind = meta["kind"]
    if value is None or value == "" or (value == [] and kind in ("hours",)):
        if name in _OPTIONAL:
            return None
        default = getattr(Trip(), name)
        if isinstance(default, list):
            return []
        raise SettingError("this can't be empty.")

    if kind == "choice":
        want = str(value).strip().lower().replace(" ", "_").replace("-", "_")
        for key, label in meta["options"].items():
            if want in (key.lower(), label.lower().replace(" ", "_")):
                return key
        raise SettingError(f"'{value}' is not one of: {', '.join(meta['options'])}.")
    if kind == "bool":
        if isinstance(value, bool):
            return value
        if str(value).strip().lower() in ("true", "yes", "1"):
            return True
        if str(value).strip().lower() in ("false", "no", "0"):
            return False
        raise SettingError(f"'{value}' should be true or false.")
    if kind in ("int", "float"):
        try:
            number = float(str(value).replace(",", "").replace("$", ""))
        except ValueError:
            raise SettingError(f"'{value}' is not a number.") from None
        if not meta["lo"] <= number <= meta["hi"]:
            raise SettingError(f"{value} is outside {meta['lo']:,} to {meta['hi']:,}.")
        return int(round(number)) if kind == "int" or number == int(number) else number
    if kind == "date":
        return _to_date(value)
    if kind == "datetime":
        return _to_datetime(value)
    if kind == "dates":
        return sorted(_unique(_to_date(v) for v in _as_list(value)))
    if kind == "weekdays":
        return sorted(_unique(_to_weekday(v) for v in _as_list(value)))
    if kind == "hours":
        pair = _as_list(value)
        if len(pair) != 2:
            raise SettingError("give two hours, like [17, 24].")
        a, b = _to_hour(pair[0]), _to_hour(pair[1])
        if a >= b:
            raise SettingError("the first hour must be before the second.")
        return None if (a, b) == (0, 24) else [a, b]
    if kind == "date_ranges":
        out = []
        for item in value if isinstance(value, (list, tuple)) else [value]:
            if isinstance(item, dict):
                item = [item.get("start") or item.get("from"), item.get("end") or item.get("to")]
            if not isinstance(item, (list, tuple)):          # one date on its own
                item = [item, item]
            a, b = _to_date(item[0]), _to_date(item[-1] or item[0])
            out.append([min(a, b), max(a, b)])
        return sorted(out)
    if kind == "airports":
        out = []
        for v in _as_list(value):
            codes = geo.lookup_airports(v)
            if not codes:
                raise SettingError(f"I don't know the airport '{v}'. Use a 3-letter code like JFK.")
            out += codes
        return _unique(out)
    if kind in ("airlines", "countries"):
        find = geo.lookup_airline if kind == "airlines" else geo.lookup_country
        out = []
        for v in _as_list(value):
            code = find(v)
            if not code:
                raise SettingError(f"I don't know '{v}'. Use a 2-letter code like {'TK' if kind == 'airlines' else 'TR'}.")
            out.append(code)
        return _unique(out)
    raise SettingError("unsupported setting.")


# ---------------------------------------------------------------------- checks and dates to search
def problems(trip: Trip, today: date) -> list[str]:
    """What stops this trip from being searched, in plain words. Empty = ready."""
    out = []
    if not trip.origins:
        out.append("Choose where you're leaving from.")
    if not trip.destinations:
        out.append("Choose where you're flying to.")
    if set(trip.origins) & set(trip.destinations):
        out.append("You're leaving from and flying to the same airport.")
    if trip.trip_type == "open_jaw" and not trip.return_from:
        out.append("Choose the city you're flying home from.")
    if not trip.depart_dates and not (trip.depart_from and trip.depart_to):
        out.append("Choose when you could leave.")
    if trip.depart_from and trip.depart_to and trip.depart_from > trip.depart_to:
        out.append("Your latest departure is before your earliest departure.")
    if not trip.one_way:
        if trip.stay_mode == "return_window":
            if not (trip.return_earliest and trip.return_latest):
                out.append("Choose the dates you could fly home between.")
            elif trip.return_earliest > trip.return_latest:
                out.append("The last date to fly home is before the first one.")
        elif trip.stay_min > trip.stay_max:
            out.append("Your shortest stay is longer than your longest stay.")
    if trip.seats + trip.infants_lap > 9:
        out.append("Flight sites search for 9 travelers at most.")
    if trip.infants_lap > trip.adults:
        out.append("Each infant on a lap needs their own adult.")
    if trip.airlines_only and trip.airlines_exclude:
        out.append("Use either 'only these airlines' or 'never these airlines', not both.")
    if trip.max_layover_hours and trip.min_layover_minutes > trip.max_layover_hours * 60:
        out.append("Your shortest layover is longer than your longest layover.")
    if not out and not date_pairs(trip, today):
        out.append("No dates fit all of your rules. Widen the departure dates, the trip length or the be-home-by date.")
    return out


def departure_dates(trip: Trip, today: date) -> list[date]:
    if trip.depart_dates:
        days = trip.depart_dates
    elif trip.depart_from and trip.depart_to:
        span = min((trip.depart_to - trip.depart_from).days, 330)
        days = [trip.depart_from + timedelta(days=i) for i in range(span + 1)]
    else:
        days = []
    return [d for d in days if d >= today and (not trip.depart_weekdays or d.weekday() in trip.depart_weekdays)]


def touches_blackout(trip: Trip, first: date, last: date) -> bool:
    return any(first <= b and last >= a for a, b in trip.blackouts)


def date_pairs(trip: Trip, today: date) -> list[tuple[date, date | None]]:
    """Every (leave, fly home) date combination allowed by the date rules. Flight times are checked later."""
    pairs = []
    for dep in departure_dates(trip, today):
        if trip.one_way:
            if not touches_blackout(trip, dep, dep) and not (trip.arrive_by and dep > trip.arrive_by.date()):
                pairs.append((dep, None))
            continue
        if trip.stay_mode == "return_window":
            if not (trip.return_earliest and trip.return_latest):
                continue
            first = max(dep, trip.return_earliest)
            homes = [first + timedelta(days=i) for i in range((trip.return_latest - first).days + 1)]
        else:
            stays = range(trip.stay_min, trip.stay_max + 1)
            if trip.stay_mode == "full_days":
                noon = datetime.combine(dep, time(12))
                offsets = {o for a in trip.origins for b in trip.destinations
                           for o in geo.arrival_day_offsets(a, b, noon, trip.max_stops)}
                homes = sorted({dep + timedelta(days=o + n + 1) for o in offsets for n in stays})
            else:
                homes = [dep + timedelta(days=n) for n in stays]
        for ret in homes:
            if trip.return_weekdays and ret.weekday() not in trip.return_weekdays:
                continue
            if trip.home_by and ret > trip.home_by.date():
                continue
            if trip.leave_after and ret < trip.leave_after.date():
                continue
            if trip.arrive_by and dep > trip.arrive_by.date():
                continue
            if touches_blackout(trip, dep, ret):
                continue
            if trip.max_work_days is not None:
                between = [dep + timedelta(days=i) for i in range(1, (ret - dep).days)]
                if sum(is_work_day(trip, d) for d in between) > trip.max_work_days:
                    continue
            pairs.append((dep, ret))
    return pairs


def is_work_day(trip: Trip, d: date) -> bool:
    return d.weekday() in trip.work_weekdays and d not in trip.holidays


def is_favorite(trip: Trip, dep: date, ret: date | None) -> bool:
    """Inside the favorite departure window. The favorite length is checked on real flights in rules.py."""
    if not trip.preferred_from and not trip.preferred_to:
        return False
    first, last = trip.preferred_from or trip.preferred_to, trip.preferred_to or trip.preferred_from
    if not first <= dep <= last:
        return False
    return not (trip.preferred_stay and trip.stay_mode == "days" and ret and (ret - dep).days != trip.preferred_stay)


def search_order(trip: Trip, pairs: list) -> list:
    """Favorite dates first, then an even spread, so stopping early still samples the whole window."""
    fav = [p for p in pairs if is_favorite(trip, *p)]
    rest = [p for p in pairs if p not in fav]
    spread, queue = [], [(0, len(rest) - 1)] if rest else []
    if rest:
        spread, queue = [rest[0]] + ([rest[-1]] if len(rest) > 1 else []), [(0, len(rest) - 1)]
    while queue:
        lo, hi = queue.pop(0)
        mid = (lo + hi) // 2
        if mid in (lo, hi):
            continue
        spread.append(rest[mid])
        queue += [(lo, mid), (mid, hi)]
    return fav + spread


def us_holidays(first: date, last: date) -> dict[date, str]:
    """US federal holidays in a date range (actual dates, not the observed Monday/Friday)."""
    def nth(year, month, weekday, n):
        d = date(year, month, 1)
        return d + timedelta(days=(weekday - d.weekday()) % 7 + 7 * (n - 1))

    out = {}
    for y in range(first.year, last.year + 1):
        memorial = nth(y, 5, 0, 5)
        if memorial.month != 5:
            memorial = nth(y, 5, 0, 4)
        out.update({date(y, 1, 1): "New Year's Day", nth(y, 1, 0, 3): "MLK Day", nth(y, 2, 0, 3): "Presidents' Day",
                    memorial: "Memorial Day", date(y, 6, 19): "Juneteenth", date(y, 7, 4): "Independence Day",
                    nth(y, 9, 0, 1): "Labor Day", nth(y, 10, 0, 2): "Columbus Day", date(y, 11, 11): "Veterans Day",
                    nth(y, 11, 3, 4): "Thanksgiving", date(y, 12, 25): "Christmas Day"})
    return {d: n for d, n in sorted(out.items()) if first <= d <= last}
