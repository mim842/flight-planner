"""One shape for flights, whichever site they came from. All times are local to the airport."""
from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta

from . import geo


def _dt(v) -> datetime:
    return v if isinstance(v, datetime) else datetime.fromisoformat(v)


@dataclass
class Segment:
    """One flight: one takeoff and one landing."""
    code: str                 # airline code, e.g. "UA"
    airline: str
    number: str               # flight number, e.g. "UA101"
    start: str                # airport codes
    end: str
    depart: datetime
    arrive: datetime
    cabin: str = ""           # "Economy", "Business"... empty if the site didn't say
    often_late: bool = False

    def __post_init__(self):
        self.depart, self.arrive = _dt(self.depart), _dt(self.arrive)


@dataclass
class Layover:
    airport: str
    land: datetime
    leave: datetime
    next_airport: str

    @property
    def minutes(self) -> int:
        if self.changes_airport:
            return geo.elapsed_minutes(self.land, self.airport, self.leave, self.next_airport) or \
                round((self.leave - self.land).total_seconds() / 60)
        return round((self.leave - self.land).total_seconds() / 60)

    @property
    def changes_airport(self) -> bool:
        return self.airport != self.next_airport

    @property
    def overnight(self) -> bool:
        """Takes up at least 4 hours between 10 PM and 6 AM."""
        night = timedelta()
        day = self.land.replace(hour=0, minute=0) - timedelta(days=1)
        while day <= self.leave:
            a, b = day + timedelta(hours=22), day + timedelta(hours=30)
            night += max(timedelta(), min(b, self.leave) - max(a, self.land))
            day += timedelta(days=1)
        return night >= timedelta(hours=4)


@dataclass
class Leg:
    """One direction: out, or home."""
    segments: list[Segment]

    def __post_init__(self):
        self.segments = [s if isinstance(s, Segment) else Segment(**s) for s in self.segments]

    @property
    def first_full_day(self) -> date:
        """The first day you have there from morning to night. Landing in the small hours still leaves you that whole day."""
        return self.arrive.date() + timedelta(days=0 if self.arrive.hour < 5 else 1)

    @property
    def start(self) -> str:
        return self.segments[0].start

    @property
    def end(self) -> str:
        return self.segments[-1].end

    @property
    def depart(self) -> datetime:
        return self.segments[0].depart

    @property
    def arrive(self) -> datetime:
        return self.segments[-1].arrive

    @property
    def stops(self) -> int:
        return len(self.segments) - 1

    @property
    def layovers(self) -> list[Layover]:
        return [Layover(a.end, a.arrive, b.depart, b.start) for a, b in zip(self.segments, self.segments[1:])]

    @property
    def minutes(self) -> int:
        real = geo.elapsed_minutes(self.depart, self.start, self.arrive, self.end)
        return real if real is not None else round((self.arrive - self.depart).total_seconds() / 60)

    @property
    def codes(self) -> list[str]:
        return list(dict.fromkeys(s.code for s in self.segments))

    @property
    def airlines(self) -> list[str]:
        return list(dict.fromkeys(s.airline for s in self.segments))

    @property
    def route(self) -> str:
        return " → ".join([self.start] + [s.end for s in self.segments])

    @property
    def signature(self) -> tuple:
        return tuple((s.number, s.start, s.depart.isoformat()) for s in self.segments)


@dataclass
class Offer:
    """A price for one journey, as a site quoted it, before any of your rules are applied."""
    source: str                       # "serpapi", "kiwi", "skiplagged"
    out: Leg
    home: Leg | None                  # None for one-way fares and when the site didn't say
    price: float                      # total for everyone
    currency: str
    link: str
    kind: str = "ticket"              # ticket | two_tickets | home_unknown | leg (one-way piece to pair up)
    self_transfer: bool = False
    home_date: str = ""               # set when kind is home_unknown
    seen_at: str = ""                 # when the price was fetched
    typical: list = field(default_factory=list)   # [low, high] usual total, if Google said
    home_link: str = ""               # second booking link when it's two tickets
    home_source: str = ""

    def __post_init__(self):
        self.out = self.out if isinstance(self.out, Leg) else Leg(**self.out)
        if self.home is not None and not isinstance(self.home, Leg):
            self.home = Leg(**self.home)

    @property
    def signature(self) -> tuple:
        return (self.kind == "two_tickets", self.out.signature,
                self.home.signature if self.home else self.home_date)

    @property
    def id(self) -> str:
        return hashlib.sha1(repr((self.source, self.signature)).encode()).hexdigest()[:10]

    def to_dict(self) -> dict:
        d = asdict(self)
        for leg in (d["out"], d["home"]):
            for s in (leg or {}).get("segments", []):
                s["depart"], s["arrive"] = s["depart"].isoformat(), s["arrive"].isoformat()
        return d


# ------------------------------------------------------------------ formatting
def hm(minutes: int) -> str:
    h, m = divmod(max(0, int(minutes)), 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def clock(t: datetime) -> str:
    return t.strftime("%I:%M %p").lstrip("0")


def day(t) -> str:
    return f"{t:%a %b} {t.day}"


def stops_text(leg: Leg) -> str:
    return "nonstop" if leg.stops == 0 else f"{leg.stops} stop{'s' if leg.stops > 1 else ''}"


def layover_text(lay: Layover) -> str:
    change = f", then leave from {lay.next_airport}" if lay.changes_airport else ""
    return f"{lay.airport} {hm(lay.minutes)} ({clock(lay.land)} to {clock(lay.leave)}{change})"


SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£", "CAD": "CA$", "AUD": "A$", "INR": "₹", "JPY": "¥", "NZD": "NZ$",
           "SGD": "S$", "HKD": "HK$", "TRY": "₺", "KRW": "₩"}


def money(amount: float, currency: str) -> str:
    sym = SYMBOLS.get(currency)
    return f"{sym}{amount:,.0f}" if sym else f"{amount:,.0f} {currency}"


def when(leg: Leg) -> str:
    """'Wed Dec 30, 4:00 PM to Fri Jan 1, 8:30 AM', or 'Fri Jan 29, 8:05 PM to 10:45 PM' within one day"""
    lands = "" if leg.arrive.date() == leg.depart.date() else f"{day(leg.arrive)}, "
    return f"{day(leg.depart)}, {clock(leg.depart)} to {lands}{clock(leg.arrive)}"
