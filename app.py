"""
Flight planner. Start it with start.bat, or:  streamlit run app.py --server.address localhost

  planner/   the settings, flight sites, rules, plan and AI (no screen code)
  ui/        the screens
"""
from __future__ import annotations

import json
import os
import time
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import streamlit as st

from planner import ai, keys, plan
from planner.cache import Cache, Memory
from planner.engine import Search, make_plan, one_ticket_possible
from planner.guides import PROVIDERS, SERPAPI_STEPS, own_server
from planner.sources.kiwi import Kiwi
from planner.sources.serpapi import Key, SerpApi, check_key
from planner.sources.skiplagged import Skiplagged
from planner.spec import Trip, problems
from ui import chat, courier, form, results
from ui.common import S, forget, is_local, md, reload_form

HERE = Path(__file__).resolve().parent
LAST_TRIP = HERE / "saved" / "last_trip.json"
PRIVACY = """
- Your own browser asks Kiwi.com and the free AI, so they see your internet address, like any site you visit.
- Your trip, messages and keys stay in this app's memory, for up to 10 minutes after you leave. They aren't saved or shared.
- A key you paste passes through this app's server and goes only to the service it belongs to.
- The company hosting this page may count visits.
"""

st.set_page_config("Flight planner", ":material/flight_takeoff:", layout="wide")


def _today() -> date:
    try:
        return datetime.now(ZoneInfo(st.context.timezone)).date()
    except Exception:
        return date.today()


def _begin() -> None:
    """First visit: set up what the page remembers, and bring back the last trip on your own computer."""
    if "trip" in S:
        return
    S.update(trip=Trip(), chat=[], search=None, view="trips", planned=None, advice=None, advice_error="", want_plan=False,
             start_search=False, asking=None, advising=None, local=is_local(), typed_keys={}, models={}, serp_keys={})
    S.env = keys.read_env() if S.local else {}
    hours = float(os.environ.get("FLIGHT_PLANNER_CACHE_HOURS") or 24)
    S.saved = Cache(Path(os.environ.get("FLIGHT_PLANNER_CACHE") or HERE / "cache"), hours) if S.local else Memory(hours)
    if S.local and LAST_TRIP.is_file():
        try:
            S.trip = Trip.from_dict(json.loads(LAST_TRIP.read_text(encoding="utf-8")))
        except (ValueError, OSError):
            pass


# ---------------------------------------------------------------------- sidebar: flight sites
def _serp_keys() -> list[Key]:
    """Every SerpApi key we have, checked once (that's free), in the order they'll be used."""
    values = [(v, f"Key {i} from .env") for i, v in enumerate(keys.serpapi_keys(S.env), 1)]
    typed = S.typed_keys.get("serpapi", "")
    if typed and all(typed != v for v, _ in values):
        values.insert(0, (typed, "The key you typed"))
    for v, label in values:
        if v not in S.serp_keys:
            S.serp_keys[v] = check_key(Key(v, label))
    return [S.serp_keys[v] for v, _ in values]


def _key_box(name: str, label: str) -> str:
    """A password box whose value stays in this browser session only."""
    typed = st.text_input(label, type="password", key=f"key_{name}", value=S.typed_keys.get(name, ""), autocomplete="off",
                          placeholder="Paste your key", help="Kept only while this page is open. Never saved or shown.").strip()
    S.typed_keys[name] = typed
    return typed


def _flight_sites() -> list:
    st.subheader("Where to look", anchor=False)
    sources = []
    if st.toggle("Kiwi.com", True, key="use_kiwi"):
        sources.append(Kiwi(S.saved))
    st.caption("Free, no key. Fast, but often misses Delta and United.")
    if S.local:                                       # its terms allow personal use only, and it refuses calls from web pages
        if st.toggle("Skiplagged", True, key="use_skiplagged"):
            sources.append(Skiplagged(S.saved))
        st.caption("Free, no key. Often cheaper, but limited to about 10 dates a minute.")
    google = st.toggle("Google Flights", False, key="use_google")
    st.caption("The most complete prices. Uses SerpApi searches, which are limited.")
    if google:
        found = _serp_keys()
        good = [k for k in found if not k.problem]
        for k in found:
            st.markdown(f":{'orange' if k.problem else 'green'}[:material/{'error' if k.problem else 'check'}:] {md(k.label)}: "
                        + md(k.status))
        if len(good) > 1:
            # Choose by name: Streamlit hands back a copy of the option, and a copied key would be counted twice.
            names = [k.label for k in good]
            most = max(range(len(good)), key=lambda i: good[i].left or 0)
            first = st.selectbox("Use first", names, index=most, key="first_key")
            good.sort(key=lambda k: k.label != first)
        if not S.env or not found or not good:
            _key_box("serpapi", "SerpApi key")
        with st.expander("How to get a free key", icon=":material/key:", expanded=not found):
            st.markdown("\n".join(f"{i}. {s}" for i, s in enumerate(SERPAPI_STEPS, 1)))
            if S.local:
                st.caption("To keep a key for next time, put `SERPAPI_API_KEY=your-key` in a file called `.env` next to app.py.")
        sources.append(SerpApi(S.saved, good or found))
    return sources


# ---------------------------------------------------------------------- sidebar: AI
def _ai_setup() -> dict:
    st.subheader("AI helper", anchor=False)
    mine = own_server(S.env) if S.local else None                 # first choice when the .env file names one
    offered = ([mine] if mine else []) + [p for p in PROVIDERS.values() if (S.local or not p.local_only) and p.id != "local"]
    provider = st.selectbox("AI", offered, format_func=lambda p: p.name, key="ai", label_visibility="collapsed")
    st.caption(provider.about)
    base = provider.base if provider.id == "local" else ""
    if provider.id == "custom":
        base = st.text_input("Address", placeholder="http://localhost:1234/v1", key="custom_base").strip()
    key, setup = "", {"provider": provider, "key": "", "models": [], "base": base, "problem": ""}
    if provider.needs_key or provider.id == "custom":
        key = keys.find(provider.env, S.env) if S.local else ""
        if key and not S.typed_keys.get(provider.id):
            st.caption(":green[:material/check:] Using the key from your .env file.")
        key = _key_box(provider.id, "Key" if provider.needs_key else "Key (if it needs one)") or key
        signed_in = not key and provider.id == "claude" and S.local and ai.claude_signed_in()
        if signed_in:
            st.caption(":green[:material/check:] Using this computer's Claude Console sign-in.")
        if provider.steps:
            with st.expander("How to get a key", icon=":material/key:", expanded=not (key or signed_in)):
                st.markdown("\n".join(f"{i}. {s}" for i, s in enumerate(provider.steps, 1)))
                if S.local and provider.local_tip:
                    st.caption(provider.local_tip)
                if S.local and provider.env:
                    st.caption(f"To keep it for next time, put `{provider.env[0]}=your-key` in a file called `.env` next to app.py.")
        if provider.needs_key and not key and not signed_in:
            return {**setup, "problem": f"Add a key for {provider.short} in the sidebar, or pick the free AI."}
    elif provider.id == "ollama":
        with st.expander("How to set it up", icon=":material/computer:"):
            st.markdown("\n".join(f"{i}. {s}" for i, s in enumerate(provider.steps, 1)))
    if provider.id == "custom" and not base:
        return {**setup, "problem": "Enter the address of your AI service in the sidebar."}

    memory = (provider.id, key, base)
    if memory not in S.models or (isinstance(S.models[memory][1], str) and time.time() - S.models[memory][0] > 60):
        try:
            with st.spinner("Checking"):
                S.models[memory] = (time.time(), ai.list_models(provider, key, base))
        except ai.AIError as e:
            S.models[memory] = (time.time(), str(e))
    models = S.models[memory][1]
    if isinstance(models, str) and provider.start and provider.model:
        st.caption(":material/bedtime: Not running yet. It starts by itself with your first message.")
        return {**setup, "key": key, "models": [provider.model]}
    if isinstance(models, str):
        st.warning(md(models), icon=":material/error:")
        if provider.local_only and st.button("Check connection", key="check_ai"):
            S.models.pop(memory)
            st.rerun()
        return {**setup, "problem": models}
    if provider.id == "kilo":
        picked = st.selectbox("Model", ["Automatic", *models], key="model_kilo",
                              help="Automatic tries the most reliable free model first, then the others if it's busy.")
        chain = models[:4] if picked == "Automatic" else [picked] + [m for m in models[:3] if m != picked]
    else:
        chain = [st.selectbox("Model", models, key=f"model_{provider.id}")]
    return {**setup, "key": key, "models": chain}


def _files() -> None:
    st.download_button("Save this trip's settings", json.dumps(S.trip.to_dict(only_changed=True), indent=2), "trip.json",
                       "application/json", on_click="ignore", width="stretch")
    up = st.file_uploader("Open saved settings", type="json", key="settings_file", max_upload_size=1)
    if up and S.get("opened") != up.file_id:
        S.opened = up.file_id
        try:
            data = json.loads(up.getvalue().decode("utf-8"))
            S.trip, _, bad = Trip().with_changes(data if isinstance(data, dict) else {})
            for x in bad:
                st.toast(md(x), icon=":material/error:")
            reload_form()
            st.rerun()
        except (ValueError, UnicodeDecodeError):
            st.warning("That file doesn't hold trip settings.")


# ---------------------------------------------------------------------- the search button and what it will cost
def _time(seconds: float) -> str:
    return "a few seconds" if seconds < 15 else f"about {round(seconds / 10) * 10:.0f} seconds" if seconds < 75 else \
        f"about {round(seconds / 60)} minute{'s' if round(seconds / 60) > 1 else ''}"


def _search_bar(sources: list) -> None:
    trip: Trip = S.trip
    wrong = problems(trip, S.today) or ([] if sources else ["Turn on at least one flight site in the sidebar."])
    with st.container(border=True, key="search_bar"):
        words = plan.summary(trip)
        st.markdown(f"**{md(words[0])}** · {md(' · '.join(words[1:]))}" if trip.origins and trip.destinations else
                    "**Fill in the form or describe your trip, then search.**")
        if wrong:
            if trip.origins or trip.destinations or trip.depart_from:
                st.markdown("\n".join(f"- :orange[{md(x)}]" for x in wrong))
            st.button("Search flights", type="primary", disabled=True)
            S.start_search = False
            return
        fresh = bool(S.get("fresh"))
        plans = make_plan(trip, sources, S.today, fresh)      # the cost shown is always for what the button will do
        paid = next((s for s in sources if s.needs_key), None)
        for name, why in plans.skipped.items():
            st.markdown(f":orange[:material/error: {md(name)} {md(why)}, so it will be left out.]")
        if not one_ticket_possible(trip, sources):
            st.markdown(":material/info: Landing in one city and flying home from another as **one ticket** needs Google "
                        "Flights. " + ("Without it, the trip is priced as two one-way tickets." if trip.allow_two_tickets
                                       else ":orange[Turn it on in the sidebar, or allow two one-way tickets.]"))
        n, more = len(plans.chosen), len(plans.pairs) - len(plans.chosen)
        facts = [f"{n} date combination{'s' if n != 1 else ''}" + (f" of {n + more}, spread evenly" if more else "")]
        new = len(plans.jobs) - plans.saved
        if plans.saved:
            facts.append(f"{plans.saved} of {len(plans.jobs)} answers already saved from the last day")
        facts.append(f"takes {_time(plans.seconds)}" if new else "instant")
        spend = min(plans.paid, trip.max_searches)
        if paid and plans.paid:
            known = [k.left for k in paid.keys if not k.problem]
            left = None if None in known else sum(known)
            spend = spend if left is None else min(spend, left)
            facts.append(f"**uses up to {spend}{'' if left is None else f' of your {left:,}'} Google Flights searches**"
                         + (f" (checking everything would take {plans.paid})" if plans.paid > spend else ""))
        elif plans.jobs:
            facts.append("free")
        go, side = st.columns([3, 2], vertical_alignment="center")
        with go:
            st.caption(" · ".join(facts))
            pressed = st.button(f"Search flights (up to {spend} SerpApi searches)" if spend else "Search flights", type="primary",
                                icon=":material/search:", disabled=not plans.jobs or bool(S.search and S.search.running))
        if plans.saved or fresh:
            side.toggle("Get fresh prices", key="fresh", help="Ignore answers saved in the last day and ask again.")
        if S.start_search and spend:                     # the chat's button never spends paid searches without this one
            S.start_search = False
            st.info("Google Flights is on, so press this button to confirm the searches it uses.")
        if (pressed or S.start_search) and plans.jobs:
            _start(trip, sources, plans, spend, fresh)


def _start(trip: Trip, sources: list, plans, spend: int, fresh: bool) -> None:
    S.saved.fresh_since = time.time() if fresh else 0.0
    for s in sources:
        if s.needs_key:
            s.budget = spend
    forget("advising")
    free = any(not s.needs_key for s, _ in plans.jobs)
    S.search = Search(trip, plans, courier.visitor(), courier.hire() if free else None).start()
    S.update(start_search=False, advice=None, advice_error="", planned=None, shown=8, next_view="trips",
             reset_fresh=True)
    if S.local:
        try:
            LAST_TRIP.parent.mkdir(exist_ok=True)
            LAST_TRIP.write_text(json.dumps(trip.to_dict(only_changed=True)), encoding="utf-8")
        except OSError:
            pass
    st.rerun()


# ---------------------------------------------------------------------- the page
_begin()
S.today = _today()
chat.collect()
results.collect()
if not (S.search and S.search.running):
    S.saved.fresh_since = 0.0                          # "Get fresh prices" is for one search; older answers count again after it
if S.pop("reset_fresh", False):
    S.fresh = False
if S.pop("reload_form", False):
    for k in [k for k in S if str(k).startswith("w_")]:
        del S[k]

with st.sidebar:
    flight_sites = _flight_sites()
    setup = _ai_setup()
    with st.expander("Save or open settings", icon=":material/save:"):
        _files()
    if not S.local:
        with st.expander("Privacy", icon=":material/shield:"):
            st.markdown(PRIVACY)

# In the dark theme the main buttons are light blue, so their letters have to be dark.
st.html("<style>[data-testid='stBaseButton-primary']:not(:disabled){color:light-dark(#ffffff,#0c2340)}</style>")
st.title("Flight planner", anchor=False)
st.markdown("Describe a trip or fill in the form. It checks every date that fits, then checks every flight against your rules.")

talk, sheet = st.columns([2, 3], gap="large")
with sheet:
    form.render()
_search_bar(flight_sites)

busy = bool(S.search and S.search.running)
fits, unchecked, removed = results.evaluate(S.trip, S.search) if S.search and not busy else ([], [], {})
if busy:
    results.progress()
elif S.search:
    if S.want_plan and fits and not setup["problem"]:
        results.ask_for_advice(setup, S.trip, fits, from_chat=True)
        S.next_view = "plan"
    S.want_plan = False
    results.render(setup, fits, unchecked, removed)

with talk:
    chat.render(setup, plan.candidates(S.trip, fits) if fits else [])
courier.carry()
