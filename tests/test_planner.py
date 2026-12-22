"""
Fast tests that need no internet and spend no searches.   Run:  python -m pytest -q
"""
import json
import sys
import threading
import time
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from planner import ai, cache, engine, examples, geo, keys, plan, report, rules, sources, spec, web      # noqa: E402
from planner.cache import Cache, Memory                                                      # noqa: E402
from planner.flights import Layover, Leg, Offer, Segment                                     # noqa: E402
from planner.guides import PROVIDERS, own_server                                             # noqa: E402
from planner.sources import Ask, Source, SourceError, SourceStopped, serpapi                 # noqa: E402
from planner.sources.kiwi import Kiwi                                                        # noqa: E402
from planner.sources.skiplagged import Skiplagged                                            # noqa: E402
from planner.spec import FIELDS, SettingError, Trip, coerce                                  # noqa: E402
from planner.web import Browser                                                              # noqa: E402
from ui import common                                                                        # noqa: E402

TODAY = date(2026, 12, 22)
FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def seg(number, start, end, depart, arrive, cabin="Economy"):
    return Segment(number[:2], geo.airline_name(number[:2]), number, start, end, depart, arrive, cabin)


def offer(price=1000, out=None, home=None, **kw):
    out = out or Leg([seg("UA101", "ORD", "MEL", "2026-12-30T20:25", "2027-01-01T07:00")])
    home = home or Leg([seg("UA100", "MEL", "ORD", "2027-01-06T09:20", "2027-01-06T08:00")])
    return Offer(source=kw.pop("source", "kiwi"), out=out, home=home, price=price, currency="USD", link="https://x.test", **kw)


def melbourne(**changes):
    base = dict(origins=["ORD"], destinations=["MEL"], depart_from="2026-12-27", depart_to="2027-01-04",
                stay_mode="full_days", stay_min=3, stay_max=4, home_by="2027-01-10T12:00", max_layover_hours=6)
    return Trip.from_dict({**base, **changes})


# ---------------------------------------------------------------------- settings
@pytest.mark.parametrize("name, raw, want", [
    ("origins", "Seattle", ["SEA"]), ("origins", ["NYC"], ["JFK", "EWR", "LGA"]), ("origins", ["ord", "ORD"], ["ORD"]),
    ("origins", ["Chicago (ORD)"], ["ORD"]), ("destinations", ["Fresno"], ["FAT"]),
    ("destinations", ["Toronto", "Bali", "Phnom Penh", "Istanbul", "Venice"], ["YYZ", "DPS", "KTI", "IST", "VCE"]),
    ("destinations", ["Goa"], ["GOI"]), ("destinations", ["GOA"], ["GOA"]), ("origins", None, []),
    ("depart_from", "2027-01-05", date(2027, 1, 5)), ("depart_from", None, None),
    ("home_by", "2027-01-10", datetime(2027, 1, 10, 23, 59)), ("home_by", "2027-01-10T12:00", datetime(2027, 1, 10, 12)),
    ("home_by", "2027-01-10T24:00", datetime(2027, 1, 10, 23, 59)), ("home_by", "2027-01-10 09:30", datetime(2027, 1, 10, 9, 30)),
    ("depart_dates", ["2027-01-05", "2027-01-02", "2027-01-05"], [date(2027, 1, 2), date(2027, 1, 5)]),
    ("depart_weekdays", ["Friday", "mon"], [0, 4]), ("depart_weekdays", [5], [5]),
    ("depart_hours", [17, 24], [17, 24]), ("depart_hours", [0, 24], None), ("depart_hours", ["17:30", "22:00"], [17.5, 22]),
    ("blackouts", [["2027-02-12", "2027-02-08"]], [[date(2027, 2, 8), date(2027, 2, 12)]]),
    ("blackouts", ["2027-02-08"], [[date(2027, 2, 8), date(2027, 2, 8)]]),
    ("blackouts", [{"start": "2027-02-08", "end": "2027-02-09"}], [[date(2027, 2, 8), date(2027, 2, 9)]]),
    ("cabin", "Premium economy", "premium"), ("trip_type", "round-trip", "round_trip"), ("max_layover_hours", "6", 6),
    ("max_layover_hours", None, None), ("max_per_person", "$1,600", 1600), ("allow_two_tickets", "false", False),
    ("airlines_preferred", ["Turkish", "QR", "emirates"], ["TK", "QR", "EK"]), ("avoid_countries", ["Turkey", "GB"], ["TR", "GB"]),
])
def test_values_are_understood(name, raw, want):
    assert coerce(name, raw) == want


@pytest.mark.parametrize("name, raw", [
    ("origins", ["ZZZ"]), ("depart_from", "next week"), ("depart_hours", [22, 5]), ("depart_hours", [5]), ("max_stops", 9),
    ("adults", 0), ("adults", None), ("cabin", "cargo"), ("allow_two_tickets", "maybe"), ("airlines_only", ["Nope Air"]),
    ("depart_weekdays", ["Funday"]), ("home_by", "soon"), ("target_per_person", "cheap")])
def test_bad_values_are_refused_in_plain_words(name, raw):
    with pytest.raises(SettingError) as e:
        coerce(name, raw)
    assert str(e.value).endswith(".")


# A different, valid value for every single setting. If a setting is added, this has to grow with it.
EVERYTHING = dict(
    trip_type="open_jaw", origins=["ORD", "DTW"], destinations=["JED"], return_from=["MED"], return_to=["ORD"],
    depart_from="2027-01-15", depart_to="2027-01-29", depart_dates=["2027-01-15", "2027-01-16"], depart_weekdays=["Fri", "Sat"],
    stay_mode="return_window", stay_min=9, stay_max=16, return_earliest="2027-01-25", return_latest="2027-02-05",
    return_weekdays=["Sun"], arrive_by="2027-01-20T18:00", leave_after="2027-01-24T09:00", home_by="2027-02-06T12:00",
    blackouts=[["2027-03-01", "2027-03-05"]], depart_hours=[6, 23], late_start_dates=["2027-01-15"], late_start_hour=16,
    arrive_hours=[5, 22], return_depart_hours=[4, 23], return_arrive_hours=[7, 23], adults=2, children=1, infants_seat=1,
    infants_lap=1, cabin="premium", carry_ons=1, checked_bags=2, max_stops=1, max_layover_hours=6.5, min_layover_minutes=60,
    allow_overnight_layover=False, max_travel_hours=30, airlines_only=["TK", "QR"], airlines_exclude=["FR"],
    airlines_preferred=["TK"], avoid_airports=["DXB"], avoid_countries=["RU"], allow_self_transfer=True,
    allow_two_tickets=False, allow_airport_change=True, hide_mixed_cabin=True, currency="EUR", target_per_person=900,
    max_per_person=1500, work_weekdays=["Sun", "Mon"], holidays=["2027-01-18"], max_work_days=8, preferred_from="2027-01-16",
    preferred_to="2027-01-17", preferred_stay=12, rank_by="value", stop_cost=120, hour_cost=25, max_date_pairs=12,
    max_searches=40, outbounds_per_date=2)


def test_the_test_covers_every_setting():
    trip, changed, problems = Trip().with_changes(EVERYTHING)
    assert not problems and set(changed) == set(FIELDS)
    assert Trip.from_dict(json.loads(json.dumps(trip.to_dict()))) == trip          # survives saving to a file


def test_the_ai_is_told_about_every_setting():
    guide = ai.settings_guide()
    assert [n for n in FIELDS if f"- {n} (" not in guide] == []


def test_the_ai_check_uses_every_setting():
    from tests.try_ai import EVERY_SETTING
    assert {n for _, want in EVERY_SETTING for n in want} == set(FIELDS)
    for said, want in EVERY_SETTING:
        assert not Trip().with_changes(want)[2], said


def test_every_rule_appears_in_the_summary_or_results():
    """Nothing may silently restrict a search: each hard rule shows up in the sentence above the search button."""
    quiet = {"stay_min", "stay_max", "return_earliest", "return_latest", "depart_from", "depart_to",        # shown as a range
             "min_layover_minutes", "allow_airport_change", "hide_mixed_cabin", "currency", "target_per_person",
             "airlines_preferred", "work_weekdays", "holidays", "late_start_hour", "preferred_from", "preferred_to",
             "preferred_stay", "rank_by", "stop_cost", "hour_cost", "max_date_pairs", "max_searches", "outbounds_per_date"}
    start = melbourne(max_stops=2)
    before = plan.summary(start)
    silent = []
    for name, value in EVERYTHING.items():
        if name in quiet or name in ("return_from",):
            continue
        after, _, _ = start.with_changes({name: value, **({"return_from": ["MED"]} if name == "trip_type" else {})})
        if plan.summary(after) == before:
            silent.append(name)
    assert silent == []


# ---------------------------------------------------------------------- dates
def test_three_full_days_in_melbourne_gives_the_right_dates():
    pairs = spec.date_pairs(melbourne(), TODAY)
    assert len(pairs) == 17
    assert (date(2027, 1, 3), date(2027, 1, 10)) in pairs and (date(2026, 12, 27), date(2027, 1, 2)) in pairs
    assert geo.arrival_day_offsets("ORD", "MEL", datetime(2027, 1, 3, 12)) == [2]
    assert geo.arrival_day_offsets("ORD", "MSP", datetime(2027, 1, 3, 12)) == [0]


def test_date_rules():
    base = dict(origins=["ORD"], destinations=["LHR"], depart_from="2027-02-01", depart_to="2027-02-14", stay_min=5, stay_max=6)

    def pairs(**kw):
        return spec.date_pairs(Trip.from_dict({**base, **kw}), TODAY)
    assert len(pairs()) == 28
    assert all(d.weekday() == 4 for d, _ in pairs(depart_weekdays=["Fri"])) and len(pairs(depart_weekdays=["Fri"])) == 4
    assert all(r.weekday() == 6 for _, r in pairs(return_weekdays=["Sun"]))
    assert all(r <= date(2027, 2, 10) for _, r in pairs(home_by="2027-02-10"))
    assert all(not (d <= date(2027, 2, 9) and r >= date(2027, 2, 8)) for d, r in pairs(blackouts=[["2027-02-08", "2027-02-09"]]))
    assert pairs(depart_from="2026-01-01", depart_to="2026-02-01") == []                          # never in the past
    assert pairs(depart_dates=["2027-05-01"])[0][0] == date(2027, 5, 1)
    window = pairs(stay_mode="return_window", return_earliest="2027-02-20", return_latest="2027-02-21")
    assert len(window) == 28 and {r.day for _, r in window} == {20, 21}
    assert pairs(max_work_days=0) == []


def test_favorites_are_searched_first_and_the_rest_is_spread_out():
    t = Trip.from_dict(dict(origins=["ORD"], destinations=["LHR"], depart_from="2027-02-01", depart_to="2027-02-28",
                            preferred_from="2027-02-20", preferred_to="2027-02-21"))
    pairs = spec.date_pairs(t, TODAY)
    order = spec.search_order(t, pairs)
    assert sorted(order) == pairs and [d.day for d, _ in order[:2]] == [20, 21]
    assert {order[2][0].day, order[3][0].day} == {1, 28}


def test_holidays():
    h = spec.us_holidays(date(2026, 11, 1), date(2027, 12, 31))
    assert h[date(2026, 11, 26)] == "Thanksgiving" and h[date(2027, 1, 18)] == "MLK Day" and h[date(2027, 5, 31)] == "Memorial Day"


def test_missing_or_impossible_settings_are_explained():
    assert len(spec.problems(Trip(), TODAY)) == 3
    assert spec.problems(melbourne(), TODAY) == []
    assert "No dates fit" in spec.problems(melbourne(home_by="2026-12-30"), TODAY)[0]
    assert spec.problems(melbourne(airlines_only=["TK"], airlines_exclude=["QR"]), TODAY)
    assert spec.problems(melbourne(infants_lap=2), TODAY)
    for name in examples.trips(TODAY):
        assert spec.problems(examples.trip(name, TODAY), TODAY) == [], name


# ---------------------------------------------------------------------- flights and rules
def test_time_across_the_date_line_and_overnight_layovers():
    o = offer()
    assert o.out.minutes == 17 * 60 + 35 and o.home.minutes == 15 * 60 + 40
    assert Layover("IST", datetime(2027, 1, 1, 22), datetime(2027, 1, 2, 7), "IST").overnight
    assert not Layover("IST", datetime(2027, 1, 1, 21), datetime(2027, 1, 2, 1), "IST").overnight
    assert not Layover("IST", datetime(2027, 1, 1, 9), datetime(2027, 1, 1, 18), "IST").overnight


VIA = Leg([seg("UA1", "ORD", "SFO", "2026-12-30T12:00", "2026-12-30T14:20"), seg("UA2", "SFO", "MEL", "2026-12-30T22:50", "2027-01-01T08:35")])
TWO = Leg([seg("UA1", "ORD", "DEN", "2026-12-30T10:00", "2026-12-30T11:30"), seg("UA3", "DEN", "SFO", "2026-12-30T13:00", "2026-12-30T14:40"),
           seg("QF2", "SFO", "MEL", "2026-12-30T17:00", "2027-01-01T03:00", "Business")])


@pytest.mark.parametrize("changes, trip_offer, reason", [
    ({}, offer(), None), ({"max_layover_hours": 9}, offer(out=VIA), None), ({}, offer(out=VIA), "layover too long"),
    ({"max_stops": 1}, offer(out=TWO), "too many stops"), ({"max_stops": 0}, offer(out=VIA), "too many stops"),
    ({"min_layover_minutes": 120}, offer(out=TWO), "connection too short"),
    ({"avoid_airports": ["SFO"], "max_layover_hours": 9}, offer(out=VIA), "connects at an airport you avoid"),
    ({"avoid_countries": ["US"], "max_layover_hours": 9}, offer(out=VIA), "connects in a country you avoid"),
    ({"airlines_only": ["UA"]}, offer(out=TWO), "uses another airline"), ({"airlines_only": ["UA"]}, offer(), None),
    ({"airlines_exclude": ["QF"]}, offer(out=TWO), "uses an airline you avoid"),
    ({"hide_mixed_cabin": True}, offer(out=TWO), "part of the journey is in another cabin"),
    ({"max_travel_hours": 16}, offer(), "journey too long"), ({"depart_hours": [6, 12]}, offer(), "leaves at the wrong time of day"),
    ({"late_start_dates": ["2026-12-30"]}, offer(out=VIA), "leaves before you finish work"),
    ({"late_start_dates": ["2026-12-30"]}, offer(), None), ({"arrive_by": "2027-01-01T06:00"}, offer(), "lands there too late"),
    ({"arrive_hours": [9, 20]}, offer(), "lands there at the wrong time of day"),
    ({"home_by": "2027-01-06T07:00"}, offer(), "gets home too late"), ({"leave_after": "2027-01-07"}, offer(), None),
    ({"return_depart_hours": [12, 20]}, offer(), "flies home at the wrong time of day"),
    ({"return_arrive_hours": [12, 20]}, offer(), "lands home at the wrong time of day"),
    ({"return_weekdays": ["Sun"]}, offer(), "flies home on a day you didn't allow"),
    ({"depart_dates": ["2026-12-29"]}, offer(), "leaves on a day you didn't allow"),
    ({"stay_min": 2, "stay_max": 3}, offer(), "stay too long"), ({"stay_min": 5, "stay_max": 6}, offer(), "stay too short"),
    ({"blackouts": [["2027-01-02", "2027-01-02"]]}, offer(), "overlaps dates you can't be away"),
    ({"max_per_person": 900}, offer(), "over your highest price"), ({"max_work_days": 2}, offer(), "misses too many work days"),
    ({}, offer(self_transfer=True), "separate tickets with a self-transfer"), ({"allow_self_transfer": True}, offer(self_transfer=True), None),
    ({"allow_two_tickets": False}, offer(kind="two_tickets"), "two one-way tickets"), ({}, offer(kind="two_tickets"), None),
])
def test_each_rule(changes, trip_offer, reason):
    if changes.get("leave_after"):
        reason = "flies home too early"
    t = melbourne(**changes)
    assert rules.check(t, trip_offer, set(spec.departure_dates(t, TODAY))) == reason


def test_numbers_on_a_result():
    r = rules.describe(melbourne(adults=2, target_per_person=600, airlines_preferred=["UA"]), offer())
    assert (r.per_person, r.days, r.full_days, r.nights, r.stops) == (500, 7, 4, 5, 0)
    assert r.good == ["Nonstop both ways", "Under your target", "United"] and r.warn == []
    # Leaves Wed after work, lands home Wed 8 AM: misses Thu, Fri, Mon and Tue.
    assert [d.isoformat() for d in r.work_days] == ["2026-12-31", "2027-01-01", "2027-01-04", "2027-01-05"]
    assert len(rules.describe(melbourne(holidays=["2027-01-01"]), offer()).work_days) == 3
    assert "Tight connection" in " ".join(rules.describe(melbourne(), offer(out=Leg(
        [seg("UA1", "ORD", "LAX", "2026-12-30T19:00", "2026-12-30T20:40"), seg("UA9", "LAX", "MEL", "2026-12-30T21:30", "2027-01-01T07:30")]))).warn)


def test_same_flights_from_two_sites_become_one_result():
    found, _, _ = rules.evaluate(melbourne(), [offer(1200, source="kiwi"), offer(1100, source="skiplagged")],
                                 spec.date_pairs(melbourne(), TODAY), TODAY)
    assert len(found) == 1 and found[0].offer.price == 1100 and found[0].also[0][:2] == ("kiwi", 1200)


def test_one_ways_are_paired_for_open_jaw_trips():
    t = Trip.from_dict(dict(trip_type="open_jaw", origins=["ORD"], destinations=["JED"], return_from=["MED"], adults=3,
                            depart_from="2027-01-16", depart_to="2027-01-16", stay_min=14, stay_max=14))
    out = offer(900, Leg([seg("TK34", "ORD", "JED", "2027-01-16T21:00", "2027-01-17T20:00")]), kind="leg")
    home = offer(1500, Leg([seg("TK35", "MED", "ORD", "2027-01-30T06:00", "2027-01-30T19:00")]), kind="leg")
    out.home = home.home = None
    pairs = spec.date_pairs(t, TODAY)
    found, _, _ = rules.evaluate(t, [out, home], pairs, TODAY)
    assert len(found) == 1 and found[0].offer.price == 2400 and found[0].per_person == 800
    assert "Two bookings: out and home" in found[0].warn and found[0].offer.home_link
    t.allow_two_tickets = False
    assert rules.evaluate(t, [out, home], pairs, TODAY)[0] == []


def test_ranking_by_value_can_prefer_the_easier_trip():
    t = melbourne(rank_by="value", stop_cost=300, max_layover_hours=9)
    found, _, _ = rules.evaluate(t, [offer(1000, out=VIA), offer(1200)], spec.date_pairs(t, TODAY), TODAY)
    assert found[0].offer.price == 1200
    t.rank_by = "price"
    assert rules.rank(t, found)[0].offer.price == 1000


# ---------------------------------------------------------------------- flight sites
def test_kiwi_reply_is_read(tmp_path, monkeypatch):
    monkeypatch.setattr("planner.sources.kiwi.call_tool", lambda *a, **k: fixture("kiwi.json"))
    ask = Ask("round", ("ORD",), ("MEL",), date(2026, 12, 30), back=date(2027, 1, 6))
    found = Kiwi(Cache(tmp_path)).search(melbourne(), ask)
    assert found and all(o.home and o.price > 0 and o.link.startswith("https://") for o in found)
    assert found[0].out.start == "ORD" and found[0].home.end == "ORD" and found[0].out.segments[0].airline
    monkeypatch.setattr("planner.sources.kiwi.call_tool", lambda *a, **k: pytest.fail("asked again instead of using the saved answer"))
    assert len(Kiwi(Cache(tmp_path)).search(melbourne(), ask)) == len(found)


def test_skiplagged_reply_is_read(tmp_path, monkeypatch):
    monkeypatch.setattr("planner.sources.skiplagged.call_tool", lambda *a, **k: fixture("skiplagged.json"))
    found = Skiplagged(Cache(tmp_path)).search(melbourne(), Ask("round", ("ORD",), ("MEL",), date(2026, 12, 30), back=date(2027, 1, 6)))
    kinds = Counter(o.kind for o in found)
    assert kinds["home_unknown"] and kinds["two_tickets"]
    assert all((o.home is None) == (o.kind == "home_unknown") for o in found)
    assert all(len(o.out.segments) >= 1 and o.out.start == "ORD" and o.out.end == "MEL" for o in found)
    checked, unchecked, _ = rules.evaluate(melbourne(max_layover_hours=None), found, spec.date_pairs(melbourne(), TODAY), TODAY)
    assert all(r.offer.home for r in checked) and all("Flight home not checked" in r.warn for r in unchecked)


class Web:
    """Stands in for requests: hands out prepared replies and records what was asked."""

    class RequestException(Exception):
        pass
    Timeout = type("Timeout", (RequestException,), {})
    ConnectionError = type("ConnectionError", (RequestException,), {})
    Response = object

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def _next(self, *a, **k):
        self.calls.append((a, k))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply
    get = post = request = _next


def reply(body, status=200, **headers):
    text = body if isinstance(body, str) else json.dumps(body)
    return SimpleNamespace(status_code=status, text=text, headers={"content-type": "application/json", **headers},
                           json=lambda: json.loads(text), encoding="")


GOOD = reply({"result": {"structuredContent": {"ok": True}}})
BUSY = reply({"result": {"isError": True, "content": [{"text": "Flight search is busy right now. Try again in 2 seconds."}]}}, **{"Retry-After": "2"})


@pytest.fixture
def no_waiting(monkeypatch):
    clock = SimpleNamespace(now=1000.0, slept=0.0)

    def sleep(s):
        clock.now += s
        clock.slept += s
    fake = SimpleNamespace(time=lambda: clock.now, sleep=sleep)
    for module in (sources, serpapi):
        monkeypatch.setattr(module, "time", fake)
    monkeypatch.setattr(sources, "_PACES", {})
    return clock


def test_sites_are_asked_again_politely(monkeypatch, no_waiting):
    web = Web(BUSY, BUSY, GOOD)
    monkeypatch.setattr(sources, "requests", web)
    assert sources.call_tool("u", "Site", "t", {})["structuredContent"] == {"ok": True}
    assert len(web.calls) == 3 and no_waiting.slept >= 4
    web = Web(reply("oops", 500), GOOD)
    monkeypatch.setattr(sources, "requests", web)
    assert sources.call_tool("u", "Site", "t", {})
    for bad, kind in ((reply("", 429, **{"Retry-After": "900"}), SourceStopped), (reply("<html>"), SourceError),
                      (Web.RequestException("secret-url"), SourceError), (reply("", 404), SourceError),
                      (reply({"error": {"message": "no such airport"}}), SourceError)):
        monkeypatch.setattr(sources, "requests", Web(bad))
        with pytest.raises(kind) as e:
            sources.call_tool("u", "Site", "t", {})
        assert "secret-url" not in str(e.value)


VAGUE = reply({"result": {"isError": False, "structuredContent": {"itineraries": [], "error": "Something went wrong."}}})


def test_kiwis_hidden_refusals_are_waited_out(monkeypatch, no_waiting):
    web = Web(VAGUE, VAGUE, GOOD)
    monkeypatch.setattr(sources, "requests", web)
    assert sources.call_tool("u", "Site", "t", {}) and len(web.calls) == 3 and no_waiting.slept >= 12
    monkeypatch.setattr(sources, "requests", Web(VAGUE))
    no_waiting.now += 100
    with pytest.raises(SourceStopped, match="answers so far are saved"):
        sources.call_tool("u", "Site", "t", {})


def test_one_unanswerable_question_does_not_stop_the_site(monkeypatch, no_waiting):
    web = Web(VAGUE)
    monkeypatch.setattr(sources, "requests", web)
    sources._PACES["u"] = pace = sources.Pace(0)
    pace.answered_at = no_waiting.now + 1000                 # other questions keep getting answers
    with pytest.raises(SourceError) as e:
        sources.call_tool("u", "Site", "t", {})
    assert not isinstance(e.value, SourceStopped) and len(web.calls) == 3


def test_requests_are_spaced_out(monkeypatch, no_waiting):
    monkeypatch.setattr(sources, "requests", Web(GOOD))
    for _ in range(4):
        sources.call_tool("slow", "Site", "t", {}, gap=6)
    assert 18 <= no_waiting.slept <= 19


# ---------------------------------------------------------------------- Google Flights through SerpApi
SECRET, SECRET2 = "abc123secretkey", "zzz999secretkey"
ROUND = Ask("round", ("ORD",), ("MEL",), date(2026, 12, 30), back=date(2027, 1, 6))


def google(tmp_path, monkeypatch, *replies, budget=50, left=(100, 100)):
    web = Web(*replies)
    monkeypatch.setattr(serpapi, "requests", web)
    found = [serpapi.Key(SECRET, "Key 1", left=left[0]), serpapi.Key(SECRET2, "Key 2", left=left[1])]
    return serpapi.SerpApi(Cache(tmp_path), found, budget), web


def test_google_flights_reply_is_read_and_never_paid_twice(tmp_path, monkeypatch, no_waiting):
    first, second = fixture("serpapi_out.json"), fixture("serpapi_home.json")
    src, web = google(tmp_path, monkeypatch, reply(first), reply(second), budget=10)
    t = melbourne(outbounds_per_date=1)
    assert src.cost(t, ROUND) == 2
    found = src.search(t, ROUND)
    assert found and src.used == 2 and src.cost(t, ROUND) == 0 and src.is_saved(t, ROUND)
    assert found[0].home.start == "MEL" and found[0].home.end == "ORD" and found[0].price > 500
    assert len(src.search(t, ROUND)) == len(found) and len(web.calls) == 2
    assert src.cost(t, ROUND, fresh=True) == 2
    for path in tmp_path.iterdir():
        assert SECRET not in path.read_text(encoding="utf-8")


def test_the_search_limit_is_never_passed(tmp_path, monkeypatch, no_waiting):
    src, web = google(tmp_path, monkeypatch, reply(fixture("serpapi_out.json")), reply(fixture("serpapi_home.json")), budget=1)
    with pytest.raises(SourceStopped, match="your limit of 1"):
        src.search(melbourne(), ROUND)
    assert len(web.calls) == 1 and src.used == 1


def test_keys_take_over_from_each_other_and_stay_secret(tmp_path, monkeypatch, no_waiting):
    out_of = reply({"error": f"Your account has run out of searches. {SECRET}"}, 429)
    src, web = google(tmp_path, monkeypatch, out_of, reply(fixture("serpapi_out.json")), reply(fixture("serpapi_home.json")))
    assert src.search(melbourne(outbounds_per_date=1), ROUND)
    assert src.keys[0].problem and web.calls[1][1]["params"]["api_key"] == SECRET2 and src.used == 2
    for bad in (Web.RequestException(f"failed: https://serpapi.com/search?api_key={SECRET}"), reply({"error": f"bad key {SECRET}"}, 400),
                reply({"error": f"Invalid API key: {SECRET}"}, 401), reply({"error": "hourly limit"}, 429)):
        src, _ = google(tmp_path / str(id(bad)), monkeypatch, bad)
        with pytest.raises(SourceError) as e:
            src.search(melbourne(), ROUND)
        assert SECRET not in str(e.value) and SECRET not in repr(src.keys) and src.used <= 1


def test_open_jaw_and_all_filters_reach_google(tmp_path, monkeypatch):
    src, _ = google(tmp_path, monkeypatch, reply({}))
    t = Trip.from_dict({**EVERYTHING, "airlines_exclude": []})
    ask = Ask("multi", ("ORD",), ("JED",), date(2027, 1, 15), ("MED",), ("ORD",), date(2027, 1, 29))
    p = src.params(t, ask)
    legs = json.loads(p["multi_city_json"])
    assert p["type"] == "3" and [x["departure_id"] for x in legs] == ["ORD", "MED"]
    assert legs[0]["times"] == "16,22" and p["stops"] == "2" and p["layover_duration"] == "60,390" and p["travel_class"] == "2"
    assert (p["children"], p["infants_in_seat"], p["infants_on_lap"], p["include_airlines"]) == ("1", "1", "1", "TK,QR")
    assert serpapi.hours_param([17, 24]) == "17,23" and serpapi.hours_param([0, 12]) == "0,11"


# ---------------------------------------------------------------------- running a search
class Fake(Source):
    id, name, workers = "fake", "Fake", 2

    def __init__(self, act):
        super().__init__(None)
        self.act = act

    def is_saved(self, trip, ask):
        return False

    def search(self, trip, ask):
        return self.act(ask)


def test_one_bad_answer_does_not_lose_the_others():
    t = melbourne()

    def act(ask):
        if ask.depart.day == 27:
            raise SourceError("nope")
        if ask.depart.day == 28:
            raise KeyError("bug")
        return [offer()]
    found = engine.run(t, engine.make_plan(t, [Fake(act)], TODAY), engine.Found())
    assert len(found.offers) == 13 and sum(found.errors.values()) == 4 and found.progress["Fake"] == [13, 17]


def test_a_site_that_gives_up_is_not_asked_again():
    calls = []

    def act(ask):
        calls.append(ask)
        raise SourceStopped("limit reached")
    found = engine.run(melbourne(), engine.make_plan(melbourne(), [Fake(act)], TODAY), engine.Found())
    assert found.stopped == {"Fake": "limit reached"} and len(calls) <= 3


def test_a_search_can_be_stopped():
    gate = threading.Event()
    s = engine.Search(melbourne(), engine.make_plan(melbourne(), [Fake(lambda a: gate.wait(5) or [])], TODAY)).start()
    assert s.running
    s.stop()
    start = time.time()
    while s.running and time.time() - start < 3:
        time.sleep(0.05)
    gate.set()
    assert not s.running and s.was_stopped


def test_cache_age_and_fresh_prices(tmp_path):
    c = Cache(tmp_path, max_age_hours=1)
    c.write("x", {"a": 1, "api_key": SECRET}, {"v": 1})
    assert c.read("x", {"a": 1})["v"] == 1 and SECRET not in next(tmp_path.iterdir()).read_text()
    c.fresh_since = time.time() + 5
    assert c.read("x", {"a": 1}) is None
    c.fresh_since, c.max_age_hours = 0, 0
    time.sleep(0.02)
    assert c.read("x", {"a": 1}) is None


# ---------------------------------------------------------------------- the plan and files
def results_for(t, *offers):
    return rules.evaluate(t, list(offers), spec.date_pairs(t, TODAY), TODAY)[0]


def test_plan_without_ai():
    t = melbourne(max_layover_hours=9)
    found = results_for(t, offer(1000, out=VIA), offer(1300), offer(1150, out=TWO))
    labels = [label for label, _ in plan.shortlist(t, found)]
    assert labels[0] == "Cheapest" and "Cheapest nonstop" in labels and len({r.id for _, r in plan.shortlist(t, found)}) == len(labels)
    days = dict(plan.timeline(t, found[0]))
    assert list(days)[0] == "Wed Dec 30" and any("Layover in SFO 8h 30m" in s.title for s in days["Wed Dec 30"])
    assert any("4 full days there" in s.title for steps in days.values() for s in steps)
    assert "$300 more," in plan.compared(found[-1], found[0])
    assert any("Australia" in x for x in plan.to_check(t, found[0]))


def test_files_are_safe_and_complete():
    t = melbourne(max_layover_hours=9)
    nasty = offer(900)
    nasty.out.segments[0].airline = '=cmd|"<script>alert(1)</script>'
    nasty.link = "javascript:alert(1)"
    found = results_for(t, nasty, offer(1000, out=VIA))
    page = report.to_html(t, found[0], found, ["because"], found[1], "if it sells out").decode()
    assert "<script>" not in page and "javascript:" not in page and "$900" in page and "SFO 8h 30m" in page
    rows = report.to_csv(found).decode("utf-8-sig").splitlines()
    assert len(rows) == 3 and ",'=cmd" in rows[1].replace('"', "")


# ---------------------------------------------------------------------- the AI helper
KILO = PROVIDERS["kilo"]


def talk(monkeypatch, *answers):
    """Make the AI give these answers in order. Returns the list of messages it was sent."""
    sent, queue = [], list(answers)

    def chat(p, key, model, system, messages, base="", timeout=0):
        sent.append((model, messages))
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer)
    monkeypatch.setattr(ai, "chat", chat)
    return sent


def test_ai_changes_go_through_the_same_checks(monkeypatch):
    sent = talk(monkeypatch, {"reply": "ok", "changes": {"origins": ["XXQ"], "adults": 2}},
                "```json\n" + json.dumps({"reply": "Fixed.", "changes": {"origins": ["ORD"], "adults": 2}}) + "\n```")
    a = ai.ask(KILO, "", ["m"], "two of us from Chicago", Trip(), [], [], TODAY)
    assert a.trip.origins == ["ORD"] and set(a.changed) == {"origins", "adults"} and not a.problems and a.reply == "Fixed."
    assert "don't know the airport 'XXQ'" in sent[1][1][-1]["content"]


def test_ai_that_stays_wrong_still_helps_with_the_good_parts(monkeypatch):
    talk(monkeypatch, {"reply": "Sure.", "changes": {"origins": ["XXQ"], "adults": 2, "made_up": 1}})
    a = ai.ask(KILO, "", ["m"], "hi", Trip(), [], [], TODAY)
    assert a.trip.adults == 2 and a.trip.origins == [] and len(a.problems) == 2


def test_slips_of_smaller_models_are_repaired(monkeypatch):
    """The real answer a small free model gave: nonstop only, and no last departure day."""
    said = "Chicago to Melbourne, any day after Dec 27, home by noon on Jan 10. Layovers of 6 hours at most, ideally direct."
    changes = {"origins": ["ORD"], "destinations": ["MEL"], "depart_from": "2026-12-27", "stay_mode": "full_days", "stay_min": 3,
               "stay_max": 4, "home_by": "2027-01-10T12:00", "max_layover_hours": 6, "max_stops": 0}
    talk(monkeypatch, {"new_trip": True, "reply": "ok", "changes": changes})
    a = ai.ask(KILO, "", ["m"], said, Trip(), [], [], TODAY)
    assert (a.trip.max_stops, a.trip.rank_by, a.trip.depart_to) == (2, "value", date(2027, 1, 6)) and len(a.assumptions) == 2
    assert len(spec.date_pairs(a.trip, TODAY)) == 17
    for said, two in (("Up to 2 stops, no separate tickets.", False), ("All on one ticket please", False), ("One ticket for me", True),
                      ("Separate tickets are fine", True)):
        assert ai.ask(KILO, "", ["m"], said, Trip(), [], [], TODAY).trip.allow_two_tickets is two, said
    for said, stops in (("Nonstop only, ideally under $500", 0), ("I'd prefer Qatar. Direct flights.", 0), ("direct if possible", 2)):
        assert ai.ask(KILO, "", ["m"], said, Trip(), [], [], TODAY).trip.max_stops == stops, said


def test_airports_that_cannot_fly_that_far_are_left_out(monkeypatch):
    def origins(said, origins, to):
        talk(monkeypatch, {"new_trip": True, "reply": "ok", "changes": {"origins": origins, "destinations": to}})
        return ai.ask(KILO, "", ["m"], said, Trip(), [], [], TODAY).trip.origins
    assert origins("Chicago to Melbourne", ["ORD", "MDW"], ["MEL"]) == ["ORD"]
    assert origins("from MDW or ORD to Melbourne", ["ORD", "MDW"], ["MEL"]) == ["ORD", "MDW"]      # they asked for it
    assert origins("Chicago to Cancun", ["ORD", "MDW"], ["CUN"]) == ["ORD", "MDW"]
    assert origins("Chicago Midway to Melbourne", ["MDW"], ["MEL"]) == ["MDW"]


def test_a_new_trip_starts_clean_but_keeps_what_is_about_you(monkeypatch):
    old = Trip.from_dict(dict(origins=["ORD"], destinations=["JED"], trip_type="open_jaw", return_from=["MED"], adults=3,
                              holidays=["2027-01-18"], max_layover_hours=6))
    talk(monkeypatch, {"new_trip": True, "reply": "ok", "changes": {"destinations": ["LHR"]}})
    t = ai.ask(KILO, "", ["m"], "London instead", old, [], [], TODAY).trip
    assert (t.origins, t.destinations, t.trip_type, t.return_from, t.adults, t.max_layover_hours) == (["ORD"], ["LHR"], "round_trip", [], 1, None)
    assert t.holidays == [date(2027, 1, 18)]


def test_next_model_is_tried_but_not_after_the_shared_limit(monkeypatch):
    sent = talk(monkeypatch, ai.AIError("busy"), {"reply": "hi", "changes": {}})
    assert ai.ask(KILO, "", ["a", "b"], "hi", Trip(), [], [], TODAY).model == "b"
    sent = talk(monkeypatch, ai._LimitReached("used up"))
    with pytest.raises(ai.AIError, match="used up"):
        ai.ask(KILO, "", ["a", "b"], "hi", Trip(), [], [], TODAY)
    assert len(sent) == 1


def test_ai_text_is_cleaned():
    assert ai.clean("See ![x](http://evil.test/a.png) and [this](http://evil.test) <img src=x> https://a.test/b now") == "See x and this now"
    assert ai.read_json('<think>{"reply": "no"}</think> Sure: {"reply": "yes", "changes": {}}', "reply")["reply"] == "yes"
    assert ai.read_json("no json here", "reply") is None and ai.read_json('{"other": 1}', "reply") is None


def test_ai_text_with_wrong_facts_is_dropped():
    t = melbourne(max_layover_hours=9)
    trips = plan.candidates(t, results_for(t, offer(1000, out=VIA), offer(1300)))
    known = ai.Known(t, trips, "I also like Feb 3 and 7pm")
    for right in ("Leaves Wed Dec 30 at 8:25 PM.", "You're home on Jan 6, before your Jan 10 noon deadline.", "Be back by 12 PM on Jan 10.",
                  "It has a layover of 8h 30m.", "You get Jan 2 to 5 there.", "Lands around 7 AM.", "Feb 3 at 7 PM wasn't found.",
                  "Two stops, about 25 hours.", "Costs $300 more.", "No connections."):
        assert known.keep(right) == right, right
    for wrong in ("Five days before your Jan 12 noon deadline.", "Leaves Tue Dec 30.", "Lands at 9:15 PM.", "The layover is 4h 10m.",
                  "Costs $450 more.", "Stay Jan 2 to 25."):
        assert known.keep("Good trip. " + wrong) == "Good trip.", wrong


def test_setting_names_never_reach_the_page():
    for raw, want in (("Nonstop flights only (max_stops = 0).", "Nonstop flights only."), ("I set stay_min to 3.", "I set shortest stay to 3."),
                      ("Counted as full_days there.", "Counted as full days there."), ("Kept (as you said) the rest.", "Kept (as you said) the rest.")):
        assert ai.clean(raw) == want


def test_landing_in_the_small_hours_leaves_the_whole_day():
    home = Leg([seg("Y42", "MEX", "LAX", "2027-01-24T05:30", "2027-01-24T07:35")])
    for lands, full in (("2027-01-23T00:05", 1), ("2027-01-23T04:59", 1), ("2027-01-23T05:00", 0), ("2027-01-22T23:30", 1)):
        out = Leg([seg("Y41", "LAX", "MEX", "2027-01-22T18:24", lands)])
        r = rules.describe(Trip(), offer(300, out, home))
        assert r.full_days == full, lands
        assert any("1 full day there: Sat Jan 23" in s.title for _, steps in plan.timeline(Trip(), r) for s in steps) == bool(full), lands


def test_trip_tags_become_readable():
    t = melbourne(max_layover_hours=9)
    trips = plan.candidates(t, results_for(t, offer(1000, out=VIA), offer(1300)))

    def said(text):
        return ai._name_trips(text, trips)
    assert said("[T2] is nonstop, $300 more than the cheapest overall ([T1] at $1,000). [T1] has a stop.") == (
        "The $1,300 United trip on Dec 30 is nonstop, $300 more than the cheapest overall (the $1,000 United trip on Dec 30). "
        "The $1,000 United trip on Dec 30 has a stop.")
    assert said("Take T2 for $300 more.") == "Take the $1,300 United trip on Dec 30 for $300 more."
    assert said("The trip T1 ($1,000) or (T2)") == "The $1,000 United trip on Dec 30 or the $1,300 United trip on Dec 30"
    assert said("T9 is gone") == "Another trip is gone" and said("The T-shirt costs less") == "The T-shirt costs less"


def test_ai_cannot_invent_prices_or_trips(monkeypatch):
    t = melbourne(max_layover_hours=9)
    trips = plan.candidates(t, results_for(t, offer(1000, out=VIA), offer(1300)))
    talk(monkeypatch, {"pick": "T9", "why": []}, {
        "pick": "T2", "why": ["T2 is nonstop for $300 more. Hotels cost $80 a night.", "It beats [T1] on time."],
        "backup": "T1", "backup_when": "If T2 sells out."})
    a = ai.advise(KILO, "", ["m"], t, trips, ["Melbourne please"], TODAY)
    assert a.pick.nonstop and a.backup.stops == 1 and "$80" not in " ".join(a.why) and "$300 more" in a.why[0]
    assert a.why[1] == "It beats the $1,000 United trip on Dec 30 on time." and a.backup_when.startswith("If the $1,300 United")
    warned = ["Two separate tickets: outbound and return are not connected.", "The layover is short."]
    talk(monkeypatch, {"pick": "T1", "why": ["Cheap."], "watch_outs": ["Volaris has strict bag rules and fees."] + warned})
    assert ai.advise(KILO, "", ["m"], t, trips, [], TODAY).watch_outs == ["The layover is short."]
    first = trips[0][1].offer.out.segments
    first[1].depart = first[0].arrive + timedelta(minutes=50)            # now the app itself warns about this connection
    assert ai.advise(KILO, "", ["m"], t, trips, [], TODAY).watch_outs == []
    assert any("connection is only 50m" in x for x in plan.to_check(t, trips[0][1]))
    talk(monkeypatch, {"pick": "none", "why": []})
    with pytest.raises(ai.AIError):
        ai.advise(KILO, "", ["m"], t, trips, [], TODAY)


@pytest.mark.parametrize("status, body, words", [
    (401, {"error": {"message": f"Incorrect API key provided: {SECRET}"}}, "didn't accept the key"),
    (400, [{"error": {"message": "API key not valid. Please pass a valid API key."}}], "didn't accept the key"),
    (402, {"error": {"message": "pay up"}}, "no credit left"), (429, {"error": {"message": "slow, no credit card"}}, "limit is used up"),
    (404, {"error": {"message": "gone"}}, "no longer has this model"), (503, "down", "having problems"),
    (400, {"error": {"message": "context length exceeded"}}, "couldn't handle")])
def test_ai_refusals_in_plain_words(monkeypatch, status, body, words):
    monkeypatch.setattr(ai, "requests", Web(reply(body, status)))
    with pytest.raises(ai.AIError, match=words) as e:
        ai.chat(PROVIDERS["gemini"], SECRET, "m", "s", [])
    assert SECRET not in str(e.value)


def test_ollama_and_model_lists(monkeypatch):
    web = Web(reply({"message": {"content": '{"reply": "hi", "changes": {}}'}}))
    monkeypatch.setattr(ai, "requests", web)
    assert ai.ask(PROVIDERS["ollama"], "", ["qwen3.5:9b"], "hi", Trip(), [], [], TODAY).reply == "Hi"
    asked = web.calls[0]
    assert asked[0][1].endswith("/api/chat") and asked[1]["json"]["options"]["num_ctx"] >= 16000 and asked[1]["json"]["stream"] is False
    monkeypatch.setattr(ai, "requests", Web(reply({"data": [{"id": "models/gemini-3.5-flash-lite"}, {"id": "models/gemini-3.5-flash"},
                                                            {"id": "models/gemini-3.8-flash"}, {"id": "models/embedding-1"}]})))
    assert ai.list_models(PROVIDERS["gemini"], "k") == ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite"]
    monkeypatch.setattr(ai, "requests", Web(Web.RequestException("x")))
    with pytest.raises(ai.AIError, match="Ollama isn't running"):
        ai.list_models(PROVIDERS["ollama"])


MINE = {"LOCAL_AI_URL": "http://127.0.0.1:9292/v1/", "LOCAL_AI_MODEL": "my-model", "LOCAL_AI_START": "run my server"}


def test_your_own_server_starts_by_itself_and_only_when_needed(monkeypatch):
    p = own_server(MINE)
    started, asked, up = [], [], []

    class Server(Web):
        def request(self, method, url, **k):
            asked.append((method, url, k))
            if not up:
                raise Web.ConnectionError("refused")
            return reply({"choices": [{"message": {"content": '{"reply": "hi", "changes": {}}'}}]} if method == "POST" else
                         {"data": [{"id": "other"}, {"id": "my-model"}]})

        def get(self, url, **k):
            if not up:
                raise Web.ConnectionError("refused")
            return reply({"data": []})
    monkeypatch.setattr(ai, "requests", Server(None))
    monkeypatch.setattr(ai.subprocess, "Popen", lambda command, **k: started.append(command) or up.append(1))
    monkeypatch.setattr(ai.time, "sleep", lambda s: None)
    with pytest.raises(ai.AIError, match="isn't running"):              # looking at the list never starts it
        ai.list_models(p)
    assert started == []
    assert ai.ask(p, "", [p.model], "hi", Trip(), [], [], TODAY).reply == "Hi" and len(started) == 1
    assert asked[-1][1] == "http://127.0.0.1:9292/v1/chat/completions" and asked[-1][2]["json"]["max_tokens"] >= 4000
    ai.ask(p, "", [p.model], "hi", Trip(), [], [], TODAY)
    assert len(started) == 1 and ai.list_models(p)[0] == "my-model"     # running now; the chosen model comes first


def test_your_own_server_that_will_not_start_is_explained(monkeypatch):
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(ai, "requests", Web(Web.ConnectionError("refused")))
    monkeypatch.setattr(ai, "time", SimpleNamespace(time=lambda: clock.now, sleep=lambda s: setattr(clock, "now", clock.now + s)))
    monkeypatch.setattr(ai.subprocess, "Popen", lambda *a, **k: None)
    with pytest.raises(ai.AIError, match="didn't start"):
        ai.chat(own_server(MINE), "", "my-model", "s", [])

    def missing(*a, **k):
        raise FileNotFoundError("secret path")
    monkeypatch.setattr(ai.subprocess, "Popen", missing)
    with pytest.raises(ai.AIError, match="Check LOCAL_AI_START") as e:
        ai.chat(own_server(MINE), "", "my-model", "s", [])
    assert "secret path" not in str(e.value)
    with pytest.raises(ai.AIError, match="isn't running"):               # no start command: just say so
        ai.chat(own_server({"LOCAL_AI_URL": "http://127.0.0.1:9292/v1"}), "", "m", "s", [])
    assert own_server({}) is None


# ---------------------------------------------------------------------- asking through the visitor's browser
def in_background(work):
    """Runs `work` in a thread and gives a function that waits for what it returned or raised."""
    out = []

    def go():
        try:
            out.append(work())
        except Exception as e:
            out.append(e)
    thread = threading.Thread(target=go, daemon=True)
    thread.start()

    def result():
        thread.join(10)
        return out[0]
    return result


def listed(browser, n=1):
    until = time.time() + 5
    while len(browser.waiting()) < n and time.time() < until:
        time.sleep(0.005)
    return browser.waiting()


def test_a_question_travels_through_the_browser_and_back():
    b = Browser()
    result = in_background(lambda: b.request("POST", "https://x", json={"a": 1}, headers={"Secret": "s"}, timeout=(3, 20)))
    [q] = listed(b)
    assert (q["url"], q["method"], json.loads(q["body"]), q["limit"]) == ("https://x", "POST", {"a": 1}, 20) and "Secret" not in str(q)
    b.deliver([{"id": q["id"], "status": 200, "text": '{"ok": 1}', "type": "application/json", "ms": 1500, "wait": "7"}])
    assert b.waiting() == []
    r = result()
    assert r.json() == {"ok": 1} and r.headers["Retry-After"] == "7" and 1 < time.time() - r.sent_at < 4


def test_whatever_a_browser_sends_cannot_break_the_app():
    b = Browser()
    for junk in (None, "x", 5, {}, [None], [[]], [{"id": None}], [{"id": "nobody", "status": 200, "text": "hi"}]):
        b.deliver(junk)
    for answer, kind in (({"error": "unreachable"}, web.requests.ConnectionError), ({"error": "timeout"}, web.requests.Timeout),
                         ({"status": 200}, web.requests.ConnectionError), ({"status": "200", "text": ""}, web.requests.ConnectionError),
                         ({"status": True, "text": ""}, web.requests.ConnectionError), ({"status": 9e9, "text": ""}, web.requests.ConnectionError),
                         ({"status": 200, "text": "x" * (web.LARGEST + 1)}, web.requests.ConnectionError)):
        result = in_background(lambda: b.request("GET", "https://x"))
        b.deliver([{"id": listed(b)[0]["id"], **answer}])
        assert isinstance(result(), kind), answer
    for ms in (-5, 1e300, float("nan"), "soon", None):
        result = in_background(lambda: b.request("GET", "https://x"))
        b.deliver([{"id": listed(b)[0]["id"], "status": 200, "text": "ok", "ms": ms}])
        assert time.time() - 61 < result().sent_at <= time.time()


def test_nobody_waits_for_a_browser_that_left_or_a_search_that_stopped():
    gone = Browser(away=lambda: web.GONE + 1)
    began = time.time()
    with pytest.raises(web.requests.Timeout):
        gone.request("GET", "https://x")
    assert time.time() - began < 3
    b = Browser()
    result = in_background(lambda: b.request("GET", "https://x"))
    listed(b)
    b.close()
    assert isinstance(result(), web.requests.ConnectionError) and b.waiting() == []
    with pytest.raises(web.requests.ConnectionError):
        b.request("GET", "https://x")


def test_a_question_waits_while_a_phone_is_in_another_app(monkeypatch):
    monkeypatch.setattr(web, "SPARE", 0)
    page = SimpleNamespace(away=5.0)
    b = Browser(away=lambda: page.away)
    result = in_background(lambda: b.request("GET", "https://x", timeout=0.5))
    time.sleep(2.2)                                                        # far past its limit, but nobody could answer
    [q] = b.waiting()
    b.deliver([{"id": q["id"], "status": 200, "text": "back again"}])
    assert result().text == "back again"
    page.away = 0.0
    with pytest.raises(web.requests.Timeout):
        b.request("GET", "https://x", timeout=0.5)


def test_a_search_stops_when_its_visitor_leaves(monkeypatch):
    page = SimpleNamespace(away=0.0)

    class Slow(Kiwi):
        def search(self, trip, ask):
            time.sleep(0.05)
            return []
    trip = melbourne(depart_from="2027-02-01", depart_to="2027-03-10", home_by=None)
    slow = Slow(Memory())
    plan_ = engine.make_plan(trip, [slow], TODAY)
    asked = len(plan_.jobs)
    b = Browser()
    s = engine.Search(trip, plan_, lambda: page.away, b).start()
    assert s.patience == web.GONE and engine.Search(trip, plan_).patience == engine.LEFT     # shorter when the app asks itself
    time.sleep(0.12)
    page.away = web.GONE + 1
    s._thread.join(5)
    done, _ = s.found.progress["Kiwi.com"]
    assert not s.running and 0 < done < asked and "Search again to get the rest" in s.found.stopped["page"] and b.closed


def test_sites_are_asked_through_the_browser_at_its_own_pace(monkeypatch):
    monkeypatch.setattr(sources, "requests", SimpleNamespace(RequestException=web.requests.RequestException,
                                                             request=lambda *a, **k: pytest.fail("the server asked by itself")))
    monkeypatch.setattr(sources, "_PACES", {})
    paces = {}
    b = Browser(paces=paces)
    result = in_background(lambda: sources.call_tool("https://site", "Site", "t", {}, web=b))
    b.deliver([{"id": listed(b)[0]["id"], "status": 200, "text": GOOD.text, "type": "application/json", "ms": 1}])
    assert result() == {"structuredContent": {"ok": True}} and list(paces) == ["https://site"] and sources._PACES == {}


def test_a_site_nobody_can_reach_is_not_asked_again_for_every_date(monkeypatch, no_waiting):
    b = SimpleNamespace(paces={}, request=lambda *a, **k: (_ for _ in ()).throw(sources.requests.ConnectionError("x")))
    with pytest.raises(SourceStopped, match="Your browser couldn't reach Site. An ad blocker"):
        sources.call_tool("u", "Site", "t", {}, web=b)
    b.paces["u"].answered_at = no_waiting.now + 1000                       # others get answers, so only this one is lost
    with pytest.raises(SourceError) as e:
        sources.call_tool("u", "Site", "t", {}, web=b)
    assert not isinstance(e.value, SourceStopped)


def test_one_visitors_answers_stay_in_memory(monkeypatch):
    m, clock = Memory(max_age_hours=1), SimpleNamespace(now=1000.0)
    monkeypatch.setattr(cache, "time", SimpleNamespace(time=lambda: clock.now))
    m.write("kiwi", {"a": 1, "api_key": "k"}, {"x": 1})
    assert m.read("kiwi", {"a": 1})["x"] == 1 and m.has("kiwi", {"a": 1}) and not m.has("kiwi", {"a": 2}) and not Memory().has("kiwi", {"a": 1})
    m.fresh_since = 1001
    assert not m.has("kiwi", {"a": 1})
    m.fresh_since, clock.now = 0, 1000 + 3601
    assert m.read("kiwi", {"a": 1}) is None
    for i in range(Memory.MOST + 50):
        m.write("kiwi", {"i": i}, {})
    assert len(m.kept) == Memory.MOST and m.has("kiwi", {"i": Memory.MOST + 49})


def test_the_free_models_are_looked_up_once_for_everyone(monkeypatch):
    clock = SimpleNamespace(now=10_000.0)
    monkeypatch.setattr(ai, "_KILO_LIST", {})
    monkeypatch.setattr(ai, "time", SimpleNamespace(time=lambda: clock.now))
    down = Web(Web.ConnectionError("x"))
    monkeypatch.setattr(ai, "requests", down)
    assert ai.list_models(KILO) == list(ai.KILO_ORDER)                     # still worth a try from the visitor's browser
    up = Web(reply({"data": [{"id": "z/new:free", "isFree": True}, {"id": ai.KILO_ORDER[1], "isFree": True}, {"id": "paid"}]}))
    monkeypatch.setattr(ai, "requests", up)
    for _ in range(3):
        assert ai.list_models(KILO) == [ai.KILO_ORDER[1], "z/new:free"]
    assert len(up.calls) == 1
    clock.now += 3601
    monkeypatch.setattr(ai, "requests", down)
    assert ai.list_models(KILO) == [ai.KILO_ORDER[1], "z/new:free"]        # the last list beats a guess


@pytest.mark.parametrize("headers, address, url, local", [
    ({"Host": "localhost:8501"}, None, "http://localhost:8501/", True), ({"Host": "[::1]:8501"}, "::1", None, True),
    ({"Host": "planner.streamlit.app"}, None, "https://planner.streamlit.app/", False),
    ({"Host": "localhost:8501", "X-Forwarded-For": "9.9.9.9"}, "127.0.0.1", "http://localhost:8501", False),   # behind another server
    ({"Host": "localhost:8501"}, "127.0.0.1", "https://planner.example.com/", False), ({"Host": "localhost"}, "9.9.9.9", None, False)])
def test_only_this_computer_counts_as_local(monkeypatch, headers, address, url, local):
    monkeypatch.setattr(common.st, "context", SimpleNamespace(headers=headers, ip_address=address, url=url))
    monkeypatch.delenv("FLIGHT_PLANNER_PUBLIC", raising=False)
    assert common.is_local() is local
    monkeypatch.setenv("FLIGHT_PLANNER_PUBLIC", "1")
    assert common.is_local() is False


# ---------------------------------------------------------------------- keys
def test_keys_are_found_in_env_files(tmp_path, monkeypatch):
    for n in ("SERPAPI_API_KEY", "SERPAPI_KEY", "SERPAPI_API_KEY_2"):
        monkeypatch.delenv(n, raising=False)
    (tmp_path / "app").mkdir()
    (tmp_path / ".env").write_text('# note\nSERPAPI_API_KEY="one"\nexport SERPAPI_API_KEY_2 = two\nEMPTY=\nGEMINI_API_KEY=g', encoding="utf-8")
    command = 'cmd /c ""C:\\my folder\\a.exe" --x 1 >> "C:\\my folder\\a.log" 2>&1"'
    (tmp_path / "app" / ".env").write_text(f"GEMINI_API_KEY=mine\nLOCAL_AI_START={command}\nPATHS=\"a b\" --c \"d\"\nONE='x y'",
                                           encoding="utf-8")
    env = keys.read_env((tmp_path / "app", tmp_path))
    assert keys.serpapi_keys(env) == ["one", "two"] and keys.find(("GEMINI_API_KEY",), env) == "mine"
    assert env["LOCAL_AI_START"] == command and env["PATHS"] == '"a b" --c "d"' and env["ONE"] == "x y"      # inner quotes stay
    for raw, want in (("abc      # used second", "abc"), ("# nothing yet", ""), ("a#b", "a#b"), ('"a # b" # note', "a # b"), ("...", "...")):
        assert keys._value(raw) == want
