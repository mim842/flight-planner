"""Drives the real page without a browser or the internet.   Run:  python -m pytest -q"""
import json
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from planner import ai, keys                                           # noqa: E402
from planner.flights import Leg, Offer, Segment                        # noqa: E402
from planner import sources                                            # noqa: E402
from planner.sources import kiwi, serpapi, skiplagged                  # noqa: E402
from planner.cache import Cache, Memory                                # noqa: E402
from planner.spec import FIELDS, Trip                                  # noqa: E402
from tests.test_planner import EVERYTHING                              # noqa: E402
import ui.common                                                       # noqa: E402
import ui.courier                                                      # noqa: E402

SECRET = "f00dsecretkeyf00d"
SOON = date.today() + timedelta(days=30)


def fake_offers(trip, ask):
    """Two trips per date pair: a cheap one with a stop and a pricier nonstop."""
    def leg(a, b, d, stop):
        noon = f"{d}T12:00"
        if not stop:
            return Leg([Segment("BA", "British Airways", "BA1", a, b, noon, f"{d}T22:00", "Economy")])
        return Leg([Segment("TK", "Turkish Airlines", "TK1", a, "IST", noon, f"{d + timedelta(1)}T06:00", "Economy"),
                    Segment("TK", "Turkish Airlines", "TK2", "IST", b, f"{d + timedelta(1)}T07:00", f"{d + timedelta(1)}T09:00", "Economy")])
    price = 700 + ask.depart.day
    return [Offer("kiwi", leg(ask.start[0], ask.end[0], ask.depart, s), leg(ask.end[0], ask.start[0], ask.back, s) if ask.back else None,
                  price + (0 if s else 150), trip.currency, "https://www.kiwi.com/x", seen_at="2026-12-22T10:00") for s in (True, False)]


@pytest.fixture
def page(tmp_path, monkeypatch):
    monkeypatch.setenv("FLIGHT_PLANNER_CACHE", str(tmp_path / "cache"))
    monkeypatch.setattr(ai, "list_models", lambda *a, **k: ["model-a", "model-b"])
    monkeypatch.setattr(kiwi.Kiwi, "search", lambda self, trip, ask: fake_offers(trip, ask))
    monkeypatch.setattr(skiplagged.Skiplagged, "search", lambda self, trip, ask: [])
    monkeypatch.setattr(serpapi.requests, "get", lambda *a, **k: pytest.fail("a paid search was about to be sent"))

    def open_page(trip=None, local=False, env=None):
        monkeypatch.setattr(ui.common, "is_local", lambda: local)
        monkeypatch.setattr(keys, "read_env", lambda *a: env or {})
        monkeypatch.setattr(Path, "is_file", lambda self, real=Path.is_file: False if self.name == "last_trip.json" else real(self))
        monkeypatch.setattr(Path, "write_text", lambda self, *a, real=Path.write_text, **k: None if self.name == "last_trip.json" else real(self, *a, **k))
        at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=20).run()
        if trip is not None:
            at.session_state.trip = Trip.from_dict(trip)
            at.session_state.reload_form = True
            at.run()
        assert not at.exception, at.exception[0].message
        return at
    return open_page


LONDON = dict(origins=["ORD"], destinations=["LHR"], depart_from=SOON.isoformat(), depart_to=(SOON + timedelta(3)).isoformat(),
              stay_min=7, stay_max=8)


def press(at, label):
    button = next(b for b in at.button if b.label.startswith(label))
    button.click()
    at.run()
    assert not at.exception, at.exception[0].message
    return at


def settle(at):
    """Draw the page again until nothing is running in the background, as a browser would."""
    def busy():
        s = at.session_state
        return bool(s.search and s.search.running or s.asking or s.advising)
    until, was_busy = time.time() + 20, True
    while was_busy:                                     # one more time after the last one ends, to see the result
        assert time.time() < until, "still busy after 20 seconds"
        was_busy = busy()
        at.run()
        assert not at.exception, at.exception[0].message
        was_busy = was_busy or busy()
        time.sleep(0.03)
    return at


def search(at):
    return settle(press(at, "Search flights"))


def say(at, text):
    at.chat_input[0].set_value(text).run()
    return settle(at)


def words(at):
    return "\n".join(str(x.value) for x in [*at.markdown, *at.caption, *at.warning, *at.info, *at.subheader])


def test_the_form_keeps_every_setting_exactly(page):
    at = page(EVERYTHING)
    assert at.session_state.trip == Trip.from_dict(EVERYTHING)
    at.run()
    assert at.session_state.trip == Trip.from_dict(EVERYTHING)
    plain = {**LONDON, "stay_mode": "full_days"}
    assert page(plain).session_state.trip == Trip.from_dict(plain)
    assert page({}).session_state.trip == Trip()


def test_every_setting_has_a_control(page):
    seen = set()
    for trip in ({}, {**EVERYTHING, "depart_dates": []}, {**LONDON, "rank_by": "value"}):
        at = page(trip)
        if trip.get("rank_by") == "value" and "destinations" in trip and trip["destinations"] == ["LHR"]:
            search(at)
        seen |= {n for n in FIELDS if f"w_{n}" in at.session_state}
    ranges = {"depart_to": "depart_from", "return_latest": "return_earliest", "preferred_to": "preferred_from"}
    assert [n for n in FIELDS if ranges.get(n, n) not in seen] == []


@pytest.mark.parametrize("local", [True, False])
def test_search_results_dates_and_plan(page, local):
    at = search(page(LONDON, local=local))
    assert len(at.session_state.search.found.offers) == 16
    text = words(at)
    assert "16 trips fit your rules" in text and "Layover: IST 1h 00m (6:00 AM to 7:00 AM)" in text
    for view in ("dates", "plan", "trips"):
        at.session_state.next_view = view
        at.run()
        assert not at.exception, at.exception[0].message
        if view == "plan":
            assert "Day by day" in words(at) and "Before you book" in words(at)
    press(at, "Plan this trip")
    assert at.session_state.view == "plan"


def test_changing_a_rule_filters_at_once(page):
    at = search(page(LONDON))
    at.session_state.trip.max_stops = 0
    at.session_state.reload_form = True
    at.run()
    assert "8 trips fit your rules" in words(at) and "Nonstop both ways" in str([b for b in at.main]) + words(at)
    at.session_state.trip.max_per_person = 100.0
    at.session_state.reload_form = True
    at.run()
    assert "16 were left out, mainly because" in words(at) and "Remove the price limit" in words(at)


def test_when_only_half_known_fares_fit(page, monkeypatch):
    """Skiplagged often leaves out the flight home. Those fares are shown apart, with a rule to loosen for the rest."""
    def half(self, trip, ask):
        o = fake_offers(trip, ask)[1]
        o.home, o.home_date, o.kind, o.source = None, str(ask.back), "home_unknown", "skiplagged"
        return [o]
    at = page({**LONDON, "max_stops": 0}, local=True)
    monkeypatch.setattr(kiwi.Kiwi, "search", lambda self, trip, ask: fake_offers(trip, ask)[:1])
    monkeypatch.setattr(skiplagged.Skiplagged, "search", half)
    search(at)
    assert "8 were left out, mainly because" in words(at) and "Allow more stops" in words(at)
    assert any(e.label.startswith("8 fares to check yourself") for e in at.expander)
    press(at, "Allow this")
    assert at.session_state.trip.max_stops == 3 and "8 trips fit your rules" in words(at)


def test_one_way_and_several_airports(page):
    at = search(page({**LONDON, "trip_type": "one_way", "origins": ["ORD", "DTW"], "rank_by": "value"}))
    assert "Cheapest from ORD" in words(at)
    for view in ("dates", "plan"):
        at.session_state.next_view = view
        at.run()
        assert not at.exception, at.exception[0].message


@pytest.mark.parametrize("local", [True, False])
def test_ai_fills_in_the_form_and_undo_works(page, monkeypatch, local):
    answers = [{"new_trip": True, "reply": "Set up for $5 to $9.", "changes": {**LONDON, "adults": 2}, "assumptions": ["You meant Heathrow."], "questions": []}]
    monkeypatch.setattr(ai, "chat", lambda *a, **k: json.dumps(answers[-1]))
    at = say(page(local=local), "London for two")
    assert at.session_state.trip.destinations == ["LHR"] and at.session_state.trip.adults == 2
    assert next(n for n in at.number_input if n.label == "Adults").value == 2 and "You meant Heathrow" in words(at)
    press(at, "Undo")
    assert at.session_state.trip == Trip()

    say(at, "London for two")
    answers.append({"pick": "T2", "why": ["No stops."], "backup": "T1", "backup_when": "To save money.", "watch_outs": []})
    settle(press(at, "Search and write my plan"))
    assert "Your plan is ready below. No stops." in words(at)
    assert at.session_state.view == "plan" and "in the AI's words" in words(at) and "No stops." in words(at) and "Backup" in words(at)


def test_your_own_ai_is_the_first_choice_and_wakes_up_on_the_first_message(page, monkeypatch):
    mine = {"LOCAL_AI_URL": "http://127.0.0.1:9292/v1", "LOCAL_AI_MODEL": "my-model", "LOCAL_AI_START": "run my server"}
    running = []

    def models(p, *a, **k):
        if p.id == "local" and not running:
            raise ai.AIError("Your local AI isn't running.")
        return ["my-model", "another"] if p.id == "local" else ["model-a"]

    def chat(p, key, model, *a, **k):
        assert (p.id, model, p.start) == ("local", "my-model", "run my server")
        running.append(1)
        return json.dumps({"reply": "Hello", "changes": {"adults": 2}})
    monkeypatch.setattr(ai, "list_models", models)
    monkeypatch.setattr(ai, "chat", chat)
    at = page(LONDON, local=True, env=mine)
    assert at.selectbox(key="ai").value.id == "local" and "starts by itself with your first message" in words(at)
    say(at, "two of us")
    assert at.session_state.trip.adults == 2
    assert "starts by itself" not in words(at) and next(s for s in at.selectbox if s.label == "Model").options == ["my-model", "another"]
    at = page(LONDON, local=False, env=mine)                      # someone else's computer never sees it
    assert at.selectbox(key="ai").value.id == "kilo" and len(at.selectbox(key="ai").options) == 6


def test_check_connection_appears_only_when_something_is_wrong(page, monkeypatch):
    up = []

    def models(p, *a, **k):
        if p.id == "ollama" and not up:
            raise ai.AIError("Ollama isn't running on this computer.")
        return ["model-a"]
    monkeypatch.setattr(ai, "list_models", models)
    at = page(LONDON, local=True)
    assert not [b for b in at.button if b.label == "Check connection"]
    box = at.selectbox(key="ai")
    box.select_index(next(i for i, name in enumerate(box.options) if name.startswith("Ollama"))).run()
    assert "Ollama isn't running" in words(at) and not at.exception
    up.append(1)
    press(at, "Check connection")
    assert "Ollama isn't running" not in words(at) and not [b for b in at.button if b.label == "Check connection"]


def test_ai_trouble_is_shown_and_loses_nothing(page, monkeypatch):
    def down(*a, **k):
        raise ai.AIError("The free AI has reached its limit.")
    monkeypatch.setattr(ai, "chat", down)
    at = say(page(LONDON), "hello")
    assert "reached its limit" in words(at) and at.session_state.trip == Trip.from_dict(LONDON)


def test_keys_from_env_never_reach_the_page_and_paid_searches_need_a_click(page, monkeypatch):
    monkeypatch.setattr(serpapi, "check_key", lambda k: setattr(k, "left", 40) or k)
    env = {"SERPAPI_API_KEY": SECRET, "SERPAPI_API_KEY_2": SECRET + "2", "GEMINI_API_KEY": SECRET + "3"}
    at = page(LONDON, local=True, env=env)
    next(t for t in at.toggle if t.label == "Google Flights").set_value(True).run()
    assert not at.exception, at.exception[0].message
    assert "40 searches left" in words(at) and "uses up to 32 of your 80 Google Flights searches" in words(at)
    assert any("up to 32 SerpApi searches" in b.label for b in at.button)
    next(s for s in at.selectbox if s.label == "AI").select_index(1).run()
    assert SECRET not in repr(at._tree)
    at.session_state.start_search = True                          # what the chat's search button does
    at.run()
    assert at.session_state.search is None and "press this button to confirm" in words(at)
    # Someone opening the page from another computer gets none of the owner's keys.
    at = page(LONDON, local=False, env=env)
    next(t for t in at.toggle if t.label == "Google Flights").set_value(True).run()
    assert at.session_state.env == {} and "How to get a free key" in str([e.label for e in at.expander])


def test_google_flights_link_carries_the_whole_search():
    from urllib.parse import unquote

    from ui.results import google_link
    from planner.rules import describe
    trip = Trip.from_dict({**LONDON, "adults": 2, "children": 1, "cabin": "business"})
    ask = type("Ask", (), dict(start=("ORD",), end=("LHR",), depart=SOON, back=SOON + timedelta(7)))
    r = describe(trip, fake_offers(trip, ask)[0])
    assert unquote(google_link(trip, r)).endswith(
        f"Flights to LHR from ORD on {SOON} through {SOON + timedelta(7)} for 2 adults and 1 child business class")
    trip.cabin = "premium"
    assert google_link(trip, r) == ""
    alone = Trip.from_dict({**LONDON, "trip_type": "one_way"})
    ask.back = None
    assert unquote(google_link(alone, describe(alone, fake_offers(alone, ask)[0]))).endswith(
        f"One way flights to LHR from ORD on {SOON} for 1 adult")


# ---------------------------------------------------------------------- the online version
def kiwi_says(question):
    """What Kiwi.com would answer: one nonstop trip on the dates asked for."""
    a = json.loads(question["body"])["params"]["arguments"]

    def leg(start, end, when):
        d = "-".join(reversed(when.split("/")))
        return {"segments": [{"carrier": "BA", "flightNumber": "1", "from": start, "to": end, "departureTime": f"{d}T09:00:00",
                              "arrivalTime": f"{d}T21:00:00", "cabinClass": "Economy"}]}
    trip = {"outbound": leg(a["flyFrom"], a["flyTo"], a["departureDate"]), "inbound": leg(a["flyTo"], a["flyFrom"], a["returnDate"]),
            "price": 640, "bookingUrl": "javascript:alert(1)"}
    return {"result": {"structuredContent": {"itineraries": [trip], "currency": "USD"}}}


@pytest.fixture
def online(page, monkeypatch):
    """The page as a visitor sees it, with a stand-in for their browser. `asked` holds every address it was sent to."""
    monkeypatch.undo()
    asked, answer = [], {"ai": [json.dumps({"reply": "Two adults.", "changes": {"adults": 2}})]}
    monkeypatch.setattr(ui.common, "is_local", lambda: False)
    monkeypatch.setattr(ai, "list_models", lambda *a, **k: ["model-a"])
    for module in (ai, kiwi, serpapi):
        if hasattr(module, "requests"):
            monkeypatch.setattr(module.requests, "request", lambda *a, **k: pytest.fail("the server asked by itself"))

    def browser(data, key, on_answers_change):
        answers = []
        for q in data["questions"]:
            asked.append(q["url"])
            body = kiwi_says(q) if "kiwi" in q["url"] else {"choices": [{"message": {"content": answer["ai"][0]}}]}
            answers.append({"id": q["id"], "status": 200, "type": "application/json", "ms": 5, "text": json.dumps(body), **answer.get("extra", {})})
        for web in ui.common.S.webs:
            web.deliver(answers)
    monkeypatch.setattr(ui.courier, "_browser_side", browser)
    monkeypatch.setattr(kiwi, "GAP", 0)

    def visit(trip=None):
        at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=20).run()
        if trip is not None:
            at.session_state.trip = Trip.from_dict(trip)
            at.session_state.reload_form = True
            at.run()
        assert not at.exception, at.exception[0].message
        return at
    return visit, asked, answer


def test_online_the_visitors_browser_asks_for_prices_and_ai(online):
    visit, asked, _ = online
    at = search(visit(LONDON))
    assert "8 trips fit your rules" in words(at) and set(asked) == {"https://mcp.kiwi.com"} and len(asked) == 8
    assert all(o.link == "https://www.kiwi.com" for o in at.session_state.search.found.offers)          # not the odd one it was sent
    say(at, "two of us")
    assert at.session_state.trip.adults == 2 and asked[-1] == "https://api.kilo.ai/api/gateway/chat/completions"
    assert all(w.closed for w in at.session_state.webs)


def test_online_visitors_are_kept_apart(online):
    visit, asked, _ = online
    one, two = search(visit(LONDON)), visit(LONDON)
    assert "8 of 8 answers already saved" in words(one) and "already saved" not in words(two)      # answers aren't shared
    before = len(asked)
    search(two)
    assert len(asked) == before + 8 and isinstance(two.session_state.saved, Memory)
    assert one.session_state.saved is not two.session_state.saved and one.session_state.paces is not two.session_state.paces
    # "Get fresh prices" is one visitor's own choice.
    next(t for t in one.toggle if t.label == "Get fresh prices").set_value(True).run()
    search(one)
    assert len(asked) == before + 16
    two.run()
    assert "8 of 8 answers already saved" in words(two)


def test_online_hides_what_belongs_to_the_local_version(online):
    visit, _, _ = online
    at = visit(LONDON)
    assert [t.label for t in at.toggle if t.label in ("Kiwi.com", "Skiplagged", "Google Flights")] == ["Kiwi.com", "Google Flights"]
    assert "kilo.ai/terms" in words(at) and any(e.label == "Privacy" for e in at.expander) and at.session_state.env == {}


def test_online_a_blocked_browser_is_explained(online):
    visit, _, answer = online
    answer["extra"] = {"error": "unreachable", "text": None}
    at = say(visit(LONDON), "hello")
    assert "couldn't be reached from your browser" in words(at) and "ad blocker" in words(at)


def test_online_a_failed_refresh_keeps_the_earlier_answers(online, monkeypatch):
    visit, asked, answer = online
    monkeypatch.setattr(sources, "time", SimpleNamespace(time=time.time, sleep=lambda s: None))
    at = search(visit(LONDON))
    answer["extra"] = {"error": "unreachable", "text": None}
    next(t for t in at.toggle if t.label == "Get fresh prices").set_value(True).run()
    search(at)
    assert "Your browser couldn't reach Kiwi.com" in words(at) and "No answers came back" in words(at)
    before = len(asked)
    assert "8 of 8 answers already saved" in words(at) and "8 trips fit" in words(search(at)) and len(asked) == before


def test_form_changes_made_while_the_ai_thinks_are_kept(page, monkeypatch):
    hold = []

    def slow(*a, **k):
        while not hold:
            time.sleep(0.02)
        return json.dumps({"reply": "ok", "changes": {"adults": 3}})
    monkeypatch.setattr(ai, "chat", slow)
    at = page(LONDON)
    at.chat_input[0].set_value("three of us").run()
    assert at.session_state.asking and at.chat_input[0].disabled
    next(n for n in at.number_input if n.label == "Children (2-11)").set_value(1).run()
    hold.append(1)
    settle(at)
    assert (at.session_state.trip.adults, at.session_state.trip.children) == (3, 1)
    press(at, "Undo")
    assert (at.session_state.trip.adults, at.session_state.trip.children) == (1, 1)


def test_local_answers_are_saved_on_disk(page):
    assert type(page(LONDON, local=True).session_state.saved) is Cache
