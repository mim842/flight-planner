"""
The trip form. S.trip always holds the current settings. Each widget starts from it and writes back to it through the
same checks the AI's answers go through (planner/spec.py).
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

import streamlit as st

from planner import examples, geo
from planner.flights import day
from planner.spec import FIELDS, WEEKDAYS, SettingError, Trip, coerce, us_holidays

from .common import S, md, reload_form

EASY_CURRENCIES = FIELDS["currency"].metadata["options"]


# ---------------------------------------------------------------------- keeping widgets and S.trip in step
def _start(name: str, value, part: str = "") -> str:
    """The widget's key. The first time it's drawn, it takes its value from the trip."""
    key = f"w_{name}{part}"
    if key not in S:
        S[key] = value
    return key


def _put(name: str, raw) -> None:
    try:
        setattr(S.trip, name, coerce(name, raw))
    except SettingError as e:
        st.caption(f":orange[:material/error: {md(e)}]")


def _label(name: str) -> str:
    return FIELDS[name].metadata["label"]


def _number(name: str, label: str = "", help: str | None = None, step=None, empty: str = "No limit") -> None:
    meta, value = FIELDS[name].metadata, getattr(S.trip, name)
    whole = meta["kind"] == "int"
    kind = int if whole else float
    _put(name, st.number_input(label or meta["label"], min_value=kind(meta["lo"]), max_value=kind(meta["hi"]),
                               step=step or (1 if whole else 0.5), format=None if whole else "%g", help=help,
                               placeholder=empty, key=_start(name, value if value is None else kind(value))))


def _toggle(name: str, label: str = "", help: str | None = None) -> None:
    _put(name, st.toggle(label or _label(name), help=help, key=_start(name, getattr(S.trip, name))))


def _choice(name: str, label: str = "", help: str | None = None, show: str = "visible") -> None:
    options = FIELDS[name].metadata["options"]
    picked = st.segmented_control(label or _label(name), list(options), format_func=options.get, help=help, required=True,
                                  label_visibility=show, key=_start(name, getattr(S.trip, name)))
    _put(name, picked or getattr(S.trip, name))


def _codes(name: str, label: str, options: list, show, find, help: str | None = None, hint: str = "") -> None:
    """Pick from a list, or type anything the lookup understands ("Fresno", "NYC", "Turkish")."""
    now = list(getattr(S.trip, name))
    extra = [c for c in now if c not in options]
    picked = st.multiselect(label, extra + options, format_func=show, accept_new_options=True, help=help,
                            placeholder=hint, key=_start(name, now), wrap=True)
    codes, unknown = [], []
    for item in picked:
        found = find(item)
        found = [found] if isinstance(found, str) else list(found or [])
        codes += found
        if not found:
            unknown.append(item)
    codes = list(dict.fromkeys(codes))
    setattr(S.trip, name, codes)
    if unknown:
        st.caption(f":orange[:material/error: I don't know {md(', '.join(unknown))}. Try the code instead.]")
    elif codes != picked:                                    # show "Fresno" as its airport from now on
        reload_form()
        st.rerun()


def _airports(name: str, label: str, help: str | None = None, hint: str = "City or airport code") -> None:
    _codes(name, label, geo.BUSY, geo.airport_label, geo.lookup_airports, help, hint)


def _airlines(name: str, label: str = "", help: str | None = None) -> None:
    order = sorted(geo.AIRLINES, key=geo.airline_name)
    _codes(name, label or _label(name), order, lambda c: f"{geo.airline_name(c)} ({c})" if c in geo.AIRLINES else c,
           geo.lookup_airline, help, "Any airline")


def _date_range(label: str, first: str, last: str, help: str | None = None) -> None:
    """Two settings shown as one calendar range."""
    a, b = getattr(S.trip, first), getattr(S.trip, last)
    today = S.today
    value = tuple(d for d in (a, b) if d)
    low = min([today, *value])
    picked = st.date_input(label, min_value=low, max_value=today + timedelta(days=700), format="MM/DD/YYYY", help=help,
                           key=_start(first, value))
    picked = picked if isinstance(picked, tuple) else (picked,) if picked else ()
    setattr(S.trip, first, picked[0] if picked else None)
    setattr(S.trip, last, picked[-1] if picked else None)


def _hours(name: str, label: str) -> None:
    now = getattr(S.trip, name) or [0, 24]
    picked = st.slider(label, 0, 24, step=1, format="%d:00", key=_start(name, (int(now[0]), int(-(-now[1] // 1)))))
    _put(name, list(picked) if picked[0] < picked[1] else None)


def _weekdays(name: str, label: str, help: str | None = None) -> None:
    _put(name, st.pills(label, range(7), selection_mode="multi", format_func=WEEKDAYS.__getitem__, help=help,
                        key=_start(name, getattr(S.trip, name))))


def _days(name: str, label: str, options: list[date], help: str | None = None, hint: str = "", names: dict = {}) -> None:
    now = list(getattr(S.trip, name))
    options = sorted(set(options) | set(now))
    picked = st.multiselect(label, options, help=help, placeholder=hint, key=_start(name, now), select_all=False, wrap=True,
                            format_func=lambda d: f"{day(d)}, {d.year}" + (f" ({names[d]})" if d in names else ""))
    _put(name, picked)


_TIMES = [time(h) for h in range(1, 24)]


def _moment(name: str, label: str, end_of_day: bool, help: str | None = None) -> None:
    """A date with an optional time. No time means the whole day counts."""
    now: datetime | None = getattr(S.trip, name)
    whole = time(23, 59) if end_of_day else time(0)
    options = [whole] + _TIMES
    if now and now.time() not in options:
        options = sorted(options + [now.time()], key=lambda t: (t != whole, t))
    left, right = st.columns([3, 2], vertical_alignment="bottom")
    d = left.date_input(label, value=None, format="MM/DD/YYYY", help=help, key=_start(name, now.date() if now else None))
    t = right.selectbox("Time", options, format_func=lambda x: "Any time" if x == whole else x.strftime("%I:%M %p").lstrip("0"),
                        disabled=d is None, label_visibility="collapsed",
                        key=_start(name, now.time() if now else whole, "_time"))
    setattr(S.trip, name, datetime.combine(d, t or whole) if d else None)


def _blackouts() -> None:
    now = [tuple(r) for r in S.trip.blackouts]
    left, right = st.columns([4, 1], vertical_alignment="bottom")
    picked = left.date_input("Dates you can't be away", value=(), format="MM/DD/YYYY", key="new_blackout",
                             help="The trip won't touch any of these days. Pick a first and last day, then Add.")
    if right.button("Add", width="stretch", disabled=not picked, key="add_blackout"):
        S.trip.blackouts = sorted([list(r) for r in now] + [[picked[0], picked[-1]]])
        S.pop("new_blackout", None)
        reload_form()
        st.rerun()
    if now:
        kept = st.multiselect("Can't be away", now, format_func=lambda r: f"{day(r[0])} to {day(r[1])}, {r[1].year}",
                              label_visibility="collapsed", key=_start("blackouts", now), wrap=True)
        S.trip.blackouts = [list(r) for r in kept]


# ---------------------------------------------------------------------- the form
def render() -> None:
    t: Trip = S.trip
    title, more = st.columns([2, 3], vertical_alignment="center")
    title.subheader("Your trip", anchor=False)
    with more.container(horizontal=True, horizontal_alignment="right"):
        if name := st.menu_button("Examples", list(examples.trips(S.today)), icon=":material/lightbulb:", type="tertiary",
                                  key="example"):
            S.trip = examples.trip(name, S.today)
            reload_form()
            st.rerun()
        if st.button("Clear", icon=":material/restart_alt:", type="tertiary", help="Put every setting back to its default"):
            S.trip = Trip()
            reload_form()
            st.rerun()

    _choice("trip_type", show="collapsed")
    left, right = st.columns(2)
    with left:
        _airports("origins", "From", "Add more than one to compare them. The first is your main one.")
    with right:
        _airports("destinations", "To", "Add more than one if any of them would do.")
    if t.trip_type == "open_jaw":
        _airports("return_from", "Fly home from", "The city you fly home from, such as Madinah after landing in Jeddah.")

    left, right = st.columns(2)
    with left:
        if t.depart_dates:
            st.text_input("Leave between", ", ".join(f"{d:%b} {d.day}" for d in t.depart_dates), disabled=True,
                          help="You picked exact dates under More date rules. Clear them there to use a range.")
        else:
            _date_range("Leave between", "depart_from", "depart_to", "The first and last day you could leave home.")
    if not t.one_way:
        with right:
            if t.stay_mode == "return_window":
                _date_range("Fly home between", "return_earliest", "return_latest")
            else:
                a, b = st.columns(2)
                unit = "full days there" if t.stay_mode == "full_days" else "days away"
                with a:
                    _number("stay_min", f"Min {unit}")
                with b:
                    _number("stay_max", f"Max {unit}")
        _choice("stay_mode", "Trip length", "Days away counts from the day you leave to the day you fly home. Full days "
                "there leaves out the day you land and the day you fly home.")

    a, b, c = st.columns([1, 1, 2])
    with a:
        _number("adults")
    with b:
        _number("children")
    with c:
        options = FIELDS["cabin"].metadata["options"]
        _put("cabin", st.selectbox("Cabin", list(options), format_func=options.get, key=_start("cabin", t.cabin)))

    ahead = [S.today + timedelta(days=i) for i in range(365)]
    window = [d for d in ahead if t.depart_from and t.depart_to and t.depart_from <= d <= t.depart_to] or t.depart_dates
    holiday_names = us_holidays(S.today, S.today + timedelta(days=364))

    with st.expander("More date rules", icon=":material/calendar_month:"):
        if not t.one_way:
            _moment("home_by", "Be home by", True, "Trips that land home later are left out.")
        _moment("arrive_by", "Land there by", True, "For an event or a check-in you can't miss.")
        if not t.one_way:
            _moment("leave_after", "Don't fly home before", False, "For an event at the end of the trip.")
        _blackouts()
        left, right = st.columns(2)
        with left:
            _weekdays("depart_weekdays", "Leave only on")
        if not t.one_way:
            with right:
                _weekdays("return_weekdays", "Fly home only on")
        _days("depart_dates", "Leave only on these exact dates", ahead, hint="Type a date, like Jan 15",
              help="Use this instead of a range. It replaces Leave between.")
        _airports("return_to", "Land back at a different airport", hint="Same airport you left from",
                  help="For example, leave from New York but land back in Boston.") if not t.one_way else None

    with st.expander("Times of day", icon=":material/schedule:"):
        left, right = st.columns(2, gap="medium")
        with left:
            _hours("depart_hours", "Leave home between")
            _hours("arrive_hours", "Land there between")
        if not t.one_way:
            with right:
                _hours("return_depart_hours", "Take off for home between")
                _hours("return_arrive_hours", "Land at home between")
        left, right = st.columns([3, 1], vertical_alignment="bottom")
        with left:
            _days("late_start_dates", "Days you can only leave after work", window, hint="Pick from your departure dates",
                  help="Other departure days keep the hours above.")
        with right:
            _number("late_start_hour", "Work ends at (hour)", help="24-hour clock: 17 is 5 PM. Leaving after this doesn't "
                                                                   "count as a missed work day.")

    with st.expander("Stops, layovers and airlines", icon=":material/connecting_airports:"):
        stops = {0: "Nonstop only", 1: "Up to 1", 2: "Up to 2", 3: "Any"}
        picked = st.segmented_control("Stops each way", list(stops), format_func=stops.get, required=True,
                                      key=_start("max_stops", t.max_stops))
        _put("max_stops", t.max_stops if picked is None else picked)
        a, b, c = st.columns(3, vertical_alignment="bottom")
        with a:
            _number("max_layover_hours")
        with b:
            _number("min_layover_minutes", step=5, help="Connections under 75 minutes are marked as tight either way.")
        with c:
            _number("max_travel_hours")
        left, right = st.columns(2)
        with left:
            _toggle("allow_overnight_layover", help="A layover that takes up at least 4 hours between 10 PM and 6 AM.")
            _toggle("allow_airport_change", "Allow changing airports mid-trip")
        with right:
            _toggle("allow_two_tickets", help="One ticket out and another home. Often cheaper, with no missed-connection "
                                              "risk, but changes and refunds are handled separately.")
            _toggle("allow_self_transfer", help="Connections on separate tickets. If you miss one, nobody rebooks you.")
            _toggle("hide_mixed_cabin")
        _airlines("airlines_preferred", help="Marked in the results. Never hides other trips.")
        left, right = st.columns(2)
        with left:
            _airlines("airlines_only")
            _airports("avoid_airports", "No layovers at", hint="Any airport is fine")
        with right:
            _airlines("airlines_exclude")
            _codes("avoid_countries", "No layovers in", sorted(geo.COUNTRIES, key=geo.COUNTRIES.get),
                   lambda c: geo.COUNTRIES.get(c, c), geo.lookup_country, hint="Any country is fine")

    with st.expander("Price, bags and infants", icon=":material/payments:"):
        a, b, c = st.columns(3)
        with a:
            _number("target_per_person", "Target per person", "Marked in the results. Never hides other trips.", 50.0, "None")
        with b:
            _number("max_per_person", "Highest per person", "Trips above this are left out.", 50.0)
        with c:
            _put("currency", st.selectbox("Currency", list(EASY_CURRENCIES), key=_start("currency", t.currency)))
        a, b, c, d = st.columns(4, vertical_alignment="bottom")
        with a:
            _number("carry_ons", "Carry-ons each", "Kiwi.com and Google Flights can include these in the price.")
        with b:
            _number("checked_bags", "Checked bags each", "Only Kiwi.com can include these in the price.")
        with c:
            _number("infants_lap")
        with d:
            _number("infants_seat")

    with st.expander("Work days and favorite dates", icon=":material/work:"):
        left, right = st.columns([3, 1])
        with left:
            _weekdays("work_weekdays", "Days you work")
        with right:
            _number("max_work_days", "Most missed", "Trips that use more work days than this are left out.")
        _days("holidays", "Days you already have off", ahead, hint="Type a date, like Jan 18", names=holiday_names,
              help="These don't count as missed work days.")
        left, right = st.columns([3, 1])
        with left:
            _date_range("Favorite departure dates", "preferred_from", "preferred_to",
                        "Searched first and marked in the results.")
        with right:
            _number("preferred_stay", "Favorite length", "In the same unit as your trip length.", empty="Any")

    with st.expander("Search size", icon=":material/tune:"):
        a, b, c = st.columns(3, vertical_alignment="bottom")
        with a:
            _number("max_date_pairs", "Date combinations", "The most to check in one search. If more fit, an even spread "
                                                           "is checked first and you can continue afterwards.")
        with b:
            _number("max_searches", "Google Flights limit", "The most SerpApi searches one run may use.")
        with c:
            _number("outbounds_per_date", "Flights to follow up", "Google Flights only: how many outbound flights per date "
                                                                  "to look up flights home for. Each uses a search.")


def show_value(name: str, value) -> str:
    """A setting's value in plain words, for "what changed" lists."""
    kind = FIELDS[name].metadata["kind"]
    if value is None or value == []:
        return "none" if kind not in ("weekdays", "hours") else "any"
    if kind == "bool":
        return "yes" if value else "no"
    if kind == "choice":
        return FIELDS[name].metadata["options"][value].lower() if name != "currency" else value
    if kind == "airlines":
        return ", ".join(geo.airline_name(c) for c in value)
    if kind == "countries":
        return ", ".join(geo.COUNTRIES.get(c, c) for c in value)
    if kind == "airports":
        return ", ".join(f"{geo.city(c)} ({c})" for c in value)
    if kind == "weekdays":
        return ", ".join(WEEKDAYS[d] for d in value)
    if kind == "dates":
        return ", ".join(day(d) for d in value)
    if kind == "date_ranges":
        return ", ".join(f"{day(a)} to {day(b)}" for a, b in value)
    if kind == "hours":
        return f"{value[0]:g}:00 to {value[1]:g}:00"
    if kind == "datetime":
        return day(value) + ("" if (value.hour, value.minute) == (23, 59) else f", {value:%I:%M %p}".replace(", 0", ", "))
    if kind == "date":
        return day(value)
    return f"{value:g}" if isinstance(value, (int, float)) else str(value)
