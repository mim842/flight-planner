"""Everything below the search button: progress, trips, prices by date and the flight plan."""
from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import timedelta
from urllib.parse import quote

import altair as alt
import pandas as pd
import streamlit as st

from planner import ai, plan, report, rules
from planner.engine import Search
from planner.flights import day, money, when
from planner.rules import Result
from planner.spec import FIELDS, Trip, coerce, date_pairs

from .common import S, Task, ai_answered, finished, how, layovers, md, waiting
from .courier import hire

VIEWS = {"trips": "Trips", "dates": "Prices by date", "plan": "Flight plan"}


def evaluate(trip: Trip, search: Search) -> tuple[list[Result], list[Result], Counter]:
    """Apply the current settings to everything found so far. Remembered until something changes."""
    offers = list(search.found.offers)
    key = (id(search), len(offers), str(trip.to_dict()))
    if S.get("evaluated", (None,))[0] != key:
        S.evaluated = (key, rules.evaluate(trip, offers, date_pairs(trip, S.today), S.today))
    return S.evaluated[1]


# ---------------------------------------------------------------------- while it runs
@st.fragment(run_every=1.0)
def progress() -> None:
    search: Search = S.search
    if not search.running:
        st.rerun()
    results, unchecked, _ = evaluate(search.trip, search)
    with st.container(border=True):
        top, side = st.columns([4, 1], vertical_alignment="center")
        top.markdown("**Searching**")
        if side.button("Stop here", width="stretch", help="Keep what's been found so far"):
            search.stop()
        for name, (done, asked) in list(search.found.progress.items()):
            stopped = search.found.stopped.get(name)
            text = f"{name}: {done} of {asked}" + (" (limited to about 10 a minute)" if name == "Skiplagged" and asked > 8 and
                                                   not stopped else "")
            st.progress(min(1.0, done / asked), text=md(stopped or text))
        if results:
            st.markdown(f"Best of {len(results)} so far:")
            for r in results[:3]:
                back = f" to {day(r.offer.home.depart)}" if r.offer.home else ""
                st.markdown(f"- **{md(plan.total(r))}** {md(_pp(search.trip, r))} · {md(day(r.offer.out.depart) + back)} · "
                            f"{md(how(r.offer.out))}")


def _pp(trip: Trip, r: Result) -> str:
    return f"({plan.each(r)}/pp)" if trip.seats > 1 else ""


# ---------------------------------------------------------------------- one trip
def google_link(trip: Trip, r: Result) -> str:
    """
    Opens the same search on Google Flights. Its links don't understand premium economy or flying home from another city,
    so those get none: a link that quietly showed economy prices would mislead.
    """
    o = r.offer
    if trip.cabin == "premium":
        return ""
    if not trip.one_way and (o.home is None or (o.home.start, o.home.end) != (o.out.end, o.out.start)):
        return ""
    people = f"{trip.adults} adult{'s' if trip.adults > 1 else ''}"
    if trip.children:
        people += f" and {trip.children} child{'ren' if trip.children > 1 else ''}"
    cabin = {"business": " business class", "first": " first class"}.get(trip.cabin, "")
    back = "" if trip.one_way else f" through {o.home.depart:%Y-%m-%d}"
    text = (f"{'One way flights' if trip.one_way else 'Flights'} to {o.out.end} from {o.out.start} on "
            f"{o.out.depart:%Y-%m-%d}{back} for {people}{cabin}")
    return "https://www.google.com/travel/flights?q=" + quote(text)


def card(trip: Trip, r: Result, place: str, planned: bool = False) -> None:
    o = r.offer
    with st.container(border=True, key=f"card_{place}_{r.id}"):
        price, flights, act = st.columns([1.15, 3.4, 1.15], gap="medium")
        with price:
            st.markdown(f"### {md(plan.total(r))}", anchors=False)
            if trip.seats > 1:
                st.caption(f"{md(plan.each(r))}/pp")
            for source, cost, _ in r.also[:2]:
                st.caption(md(f"{money(cost, o.currency)} on {plan.SOURCES[source]}"))
        with flights:
            for name, leg in (("Out", o.out), ("Home", o.home)):
                if leg:
                    st.markdown(f"**{name}** · {md(when(leg))}  \n{md(leg.route)} · {md(how(leg))}"
                                + (f"  \n:small[:gray[{md(layovers(leg))}]]" if leg.layovers else ""))
            if o.home is None and o.home_date:
                st.markdown(f"**Home** · {md(day(pd.Timestamp(o.home_date)))}, flight not shown by the site")
            if r.days is not None:
                st.caption(plan.length(r, " · "))
            if r.good or r.warn:
                with st.container(horizontal=True, gap="small"):
                    for tag in r.good:
                        st.badge(md(tag), icon=":material/check:", color="green")
                    for tag in r.warn:
                        st.badge(md(tag), icon=":material/warning:", color="orange")
        with act:
            site = plan.SOURCES.get(o.source, o.source)
            if o.home_link:
                st.link_button("Book flight out", o.link, width="stretch", wrap=True, help=f"Opens {site}")
                st.link_button("Book flight home", o.home_link, width="stretch", wrap=True, help=f"Opens {plan.SOURCES[o.home_source]}")
            else:
                st.link_button(f"Open {site}", o.link, width="stretch", wrap=True)
            if not planned and st.button("Plan this trip", key=f"plan_{place}_{r.id}", width="stretch", wrap=True):
                S.planned, S.next_view, S.advice = r.id, "plan", None
                st.rerun()
            if o.source != "serpapi" and (link := google_link(trip, r)):
                st.markdown(f"[Compare on Google Flights]({link})")


# ---------------------------------------------------------------------- the results page
def render(setup: dict, results: list[Result], unchecked: list[Result], removed: Counter) -> None:
    trip, search = S.trip, S.search
    _notices(search)
    if not results and not unchecked:
        _nothing(trip, search, removed)
        return
    if S.get("next_view"):
        S.view = S.pop("next_view")
    view = st.segmented_control("Show", list(VIEWS), format_func=VIEWS.get, required=True, key="view",
                                label_visibility="collapsed") or "trips"
    if view == "trips":
        _trips(trip, results, unchecked, removed)
    elif view == "dates":
        _dates(trip, results or unchecked, checked=bool(results))
    else:
        _plan(setup, trip, results)


def _notices(search: Search) -> None:
    f = search.found
    if search.crashed:
        st.error(search.crashed)
    for name, why in f.stopped.items():
        st.warning(md(why), icon=":material/hourglass_top:")
    if f.errors:
        n = sum(f.errors.values())
        with st.expander(f"{n} question{'s' if n > 1 else ''} didn't get an answer", icon=":material/error:"):
            for text, times in f.errors.most_common(8):
                st.markdown(f"- {md(text)}" + (f" ({times} times)" if times > 1 else ""))
            st.caption("Search again to retry only these. Answers already received are saved.")


def _trips(trip: Trip, results, unchecked, removed) -> None:
    left, right = st.columns([3, 2], vertical_alignment="bottom")
    with left:
        options = FIELDS["rank_by"].metadata["options"]
        picked = st.segmented_control("Sort by", list(options), format_func=options.get, required=True, key="w_rank_by",
                                      default=None if "w_rank_by" in S else trip.rank_by,
                                      help="Best value adds a cost for each stop and hour, so a slightly pricier but much "
                                           "easier trip can win.")
        if picked and picked != trip.rank_by:
            trip.rank_by = picked
            st.rerun()
    if trip.rank_by == "value":
        with right:
            a, b = st.columns(2)
            for box, name, label in ((a, "stop_cost", "Avoiding a stop is worth"), (b, "hour_cost", "Saving an hour is worth")):
                with box:
                    if f"w_{name}" not in S:
                        S[f"w_{name}"] = float(getattr(trip, name))
                    value = coerce(name, st.number_input(label, 0.0, 5000.0 if name == "stop_cost" else 1000.0, step=5.0,
                                                         format="%g", key=f"w_{name}", help="Per person"))
                    if value != getattr(trip, name):
                        setattr(trip, name, value)
                        st.rerun()
    if len(trip.origins) > 1 and results:
        best = {}
        for r in results:
            here = best.setdefault(r.offer.out.start, r)
            best[r.offer.out.start] = min(here, r, key=lambda x: x.offer.price)
        if len(best) > 1:
            st.markdown("Cheapest from " + " · ".join(f"{md(a)}: **{md(plan.total(best[a]))}**"
                                                       for a in sorted(best, key=trip.origins.index)))
    n = S.setdefault("shown", 8)
    if results:
        cut = f" {sum(removed.values()):,} more were left out by your rules." if removed else ""
        st.caption(f"{len(results):,} trip{'s fit' if len(results) != 1 else ' fits'} your rules.{cut}",
                   help="\n".join(f"- {md(why)}: {times:,}" for why, times in removed.most_common(10)) or None)
        for r in results[:n]:
            card(trip, r, "trips")
        if len(results) > n and st.button(f"Show more ({len(results) - n:,} left)"):
            S.shown = n + 12
            st.rerun()
    else:
        _closest(trip, S.search, removed)
    if unchecked:
        lowest = min(r.offer.price for r in results) if results else None
        some = [r for r in unchecked if lowest is None or r.offer.price < lowest]
        kind = "cheaper fare" if results else "fare"
        label = (f"{len(some)} {kind}{'s' if len(some) != 1 else ''} to check yourself, from "
                 f"{plan.total(min(some, key=lambda r: r.offer.price))}") if some else \
            f"{len(unchecked)} more fares to check yourself"
        with st.expander(md(label), icon=":material/help:", expanded=not results):
            st.markdown("Skiplagged gave the price and outbound flight for these, but not the flight home. The outbound fits "
                        "your rules. **Check the flight home on its site before booking**: it may have a long layover or land "
                        "too late.")
            for r in unchecked[:6]:
                card(trip, r, "unchecked", planned=True)
    if results:
        st.download_button("Download all as a spreadsheet", report.to_csv(results), "flights.csv", "text/csv",
                           on_click="ignore", icon=":material/table:")


def _nothing(trip: Trip, search: Search, removed: Counter) -> None:
    if not search.found.offers:
        answered = any(done for done, _ in search.found.progress.values())
        st.info("No flights came back for these dates and airports. Try other dates, or a bigger airport nearby." if answered
                else "No answers came back, so there's nothing to show yet.", icon=":material/search_off:")
        return
    _closest(trip, search, removed)


def _closest(trip: Trip, search: Search, removed: Counter) -> None:
    """Why nothing fits, and what one looser rule would allow."""
    if removed:
        st.warning(f"No trip with full details fits all of your rules. {sum(removed.values()):,} were left out, mainly because:",
                   icon=":material/filter_alt_off:")
        st.markdown("\n".join(f"- {md(why)}: {n:,}" for why, n in removed.most_common(5)))
    close = near_misses(trip, search)
    if close:
        st.markdown("**The closest trips, if you loosen one rule:**")
        for i, (label, changes, r) in enumerate(close):
            a, b = st.columns([4, 1], vertical_alignment="center")
            a.markdown(f"{md(label)}: from **{md(plan.total(r))}**, {md(day(r.offer.out.depart))}, {md(how(r.offer.out))}")
            if b.button("Allow this", key=f"loosen_{i}", width="stretch", wrap=True):
                S.trip, _, _ = trip.with_changes(changes)
                S.reload_form = True
                st.rerun()


def near_misses(trip: Trip, search: Search) -> list:
    """What becomes possible if one rule is loosened, judged on the flights already found."""
    ideas = [("Allow any layover length", {"max_layover_hours": None}), ("Allow more stops", {"max_stops": 3}),
             ("Allow overnight layovers", {"allow_overnight_layover": True}),
             ("Allow two one-way tickets", {"allow_two_tickets": True}),
             ("Allow any airline", {"airlines_only": [], "airlines_exclude": []}),
             ("Allow any travel time", {"max_travel_hours": None}),
             ("Allow any time of day", {"depart_hours": None, "arrive_hours": None, "return_depart_hours": None,
                                        "return_arrive_hours": None, "late_start_dates": []}),
             ("Remove the price limit", {"max_per_person": None}), ("Allow more missed work days", {"max_work_days": None})]
    if trip.home_by:
        ideas.append(("Get home up to a day later", {"home_by": trip.home_by + timedelta(days=1)}))
    out = []
    for label, changes in ideas:
        looser, changed, _ = trip.with_changes(changes)
        if changed:
            fits, _, _ = rules.evaluate(looser, list(search.found.offers), date_pairs(looser, S.today), S.today)
            if fits:
                out.append((label, changes, min(fits, key=lambda r: r.offer.price)))
    return sorted(out, key=lambda x: x[2].offer.price)[:4]


# ---------------------------------------------------------------------- prices by date
BLUES = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]


def _dates(trip: Trip, results: list[Result], checked: bool) -> None:
    best: dict[tuple, Result] = {}
    for r in results:
        home = r.offer.home.depart.date() if r.offer.home else pd.Timestamp(r.offer.home_date).date() if r.offer.home_date else None
        key = (r.offer.out.depart.date(), home)
        if key not in best or r.offer.price < best[key].offer.price:
            best[key] = r
    dark = getattr(st.context.theme, "type", None) == "dark"
    ink, soft, ground = ("#efefef", "#9c9c9c", "#191919") if dark else ("#191919", "#666666", "#ffffff")
    rows = [{"leave": d, "Leave": day(d), "Fly home": day(h) if h else "", "back": h or d, "Total": plan.total(r),
             "Per person": plan.each(r), "price": r.per_person, "label": f"{r.per_person:,.0f}", "Days away": r.days,
             "Flights": how(r.offer.out), "Notes": "; ".join(r.warn) or "None"} for (d, h), r in sorted(best.items(), key=lambda x: str(x[0]))]
    table = pd.DataFrame(rows)
    cheapest = min(best.values(), key=lambda r: r.offer.price)
    st.markdown(f"Cheapest trip for each pair of dates, per person. The lowest is **{md(plan.each(cheapest))}**, leaving "
                f"{md(day(cheapest.offer.out.depart))}." + ("" if checked else " Flights home haven't been checked."))
    tips = [alt.Tooltip(c, type="nominal") for c in ("Leave", "Fly home", "Total", "Per person", "Days away", "Flights", "Notes")]
    leaves = [day(d) for d in sorted({d for d, _ in best})]
    x = alt.X("Leave:N", sort=leaves, title="Leave", axis=alt.Axis(labelAngle=0 if len(leaves) <= 8 else -60, ticks=False,
                                                                   domain=False, labelFlush=False))
    if trip.one_way or len({h for _, h in best}) == 1:
        chart = alt.Chart(table).mark_bar(color=BLUES[4] if not dark else BLUES[3], size=22, cornerRadiusEnd=4).encode(
            x=x, y=alt.Y("price:Q", title="Per person", axis=alt.Axis(grid=True, domain=False, ticks=False, format=",.0f")), tooltip=tips)
        height = 320
    else:
        homes = [day(h) for h in sorted({h for _, h in best}, reverse=True)]
        low, high = table["price"].min(), table["price"].max()
        row = 32 if len(homes) <= 15 else max(14, 480 // len(homes))
        base = alt.Chart(table).encode(x=x, y=alt.Y("Fly home:N", sort=homes, title="Fly home", axis=alt.Axis(
            ticks=False, domain=False, labelOverlap=False)), tooltip=tips)
        # The cheapest dates get the strongest contrast: darkest on a light page, lightest on a dark one.
        shades = BLUES if dark else BLUES[::-1]
        cells = base.mark_rect(cornerRadius=4, stroke=ground, strokeWidth=2).encode(
            color=alt.Color("price:Q", scale=alt.Scale(range=shades, domain=[low, high] if high > low else [low - 1, low]),
                            legend=alt.Legend(title="Per person", format=",.0f", orient="top", gradientLength=180)))
        middle = low + (high - low) * 0.45
        light_text = f"datum.price <= {middle}" if not dark else f"datum.price > {middle}"
        words = base.mark_text(fontSize=12).encode(text="label:N", color=alt.condition(light_text, alt.value("#ffffff"), alt.value("#191919")))
        chart = cells + words if len(leaves) <= 16 and row >= 20 else cells
        height = row * len(homes) + 150                      # the rest is the legend and the dates below
    st.altair_chart(chart.properties(height=height).configure_view(strokeWidth=0).configure_axis(
        labelColor=soft, titleColor=ink, gridColor="#3a3c3f" if dark else "#e8ebee", labelFontSize=12),
        width="stretch" if len(leaves) > 5 else 140 * len(leaves) + 160)
    with st.expander("See it as a table"):
        st.dataframe(table[["Leave", "Fly home", "Days away", "Total", "Per person", "Flights", "Notes"]], hide_index=True)


# ---------------------------------------------------------------------- the flight plan
def ask_for_advice(setup: dict, trip: Trip, results: list[Result], from_chat: bool = False) -> None:
    """Let the AI choose between the trips and explain, in the background. collect() takes in its answer."""
    trips, trip, today = plan.candidates(trip, results), trip.copy(), S.today
    wishes = [m["text"] for m in S.chat if m["role"] == "user"]
    web = hire() if setup["provider"].id == "kilo" else None
    S.advice, S.advice_error = None, ""
    S.advising = Task(lambda: ai.advise(replace(setup["provider"], web=web), setup["key"], setup["models"], trip, trips, wishes,
                                        today, setup["base"]), web, from_chat=from_chat)


def collect() -> None:
    task = finished("advising")
    if not task:
        return
    S.advice, S.advice_error = task.result, task.error
    if task.error:
        return
    S.planned = S.advice.pick.id
    ai_answered()
    if task.notes["from_chat"]:
        S.chat.append({"role": "assistant", "text": "Your plan is ready below. " + " ".join(S.advice.why[:2]),
                       "model": S.advice.model})


@st.fragment(run_every=1.0)
def _writing(wait: str) -> None:
    waiting("advising", f"The AI is comparing these trips ({wait}). Until then, this is the app's own plan")


def _plan(setup: dict, trip: Trip, results: list[Result]) -> None:
    if not results:
        st.info("No fully checked trips to plan yet. Loosen a rule, or turn on another flight site.")
        return
    by_id = {r.id: r for r in results}
    advice = S.advice if S.advice and S.advice.pick.id in by_id else None
    chosen = by_id.get(S.planned) or results[0]
    left, right = st.columns([3, 2], vertical_alignment="center")
    left.subheader("Your flight plan", anchor=False)
    if right.button("Let the AI choose and explain" if not advice else "Ask the AI again", icon=":material/auto_awesome:",
                    disabled=bool(setup["problem"] or S.advising), help=setup["problem"] or None, width="stretch"):
        ask_for_advice(setup, trip, results)
        st.rerun()
    if S.advising:
        _writing(setup["provider"].wait)
    elif S.get("advice_error"):
        st.warning(md(S.advice_error) + " The plan below was written without AI.", icon=":material/cloud_off:")

    mine = advice and chosen.id == advice.pick.id
    if mine:
        why = advice.why or plan.why_top(trip, results)
    elif chosen.id == results[0].id:
        why = plan.why_top(trip, results)
    else:
        why = [f"Your choice. Next to the top pick: {plan.compared(chosen, results[0]) or 'about the same'}."]
    card(trip, chosen, "plan", planned=True)
    st.markdown(("**Why this one, in the AI's words**\n" if mine else "**Why this one**\n") + "\n".join(f"- {md(x)}" for x in why))
    if mine:
        st.caption(f"Written by {md(advice.model)}. Prices and times always come from the flight sites.")

    days, checks = st.columns([3, 2], gap="large")
    with days:
        st.markdown("**Day by day**")
        for label, steps in plan.timeline(trip, chosen):
            a, b = st.columns([1, 4])
            a.markdown(f"**{md(label)}**")
            b.markdown("  \n".join((f"{md(s.when)}: " if s.when else "") + md(s.title)
                                   + (f", {md(s.detail)}" if s.detail else "") for s in steps))
    with checks:
        st.markdown("**Before you book**\n" + "\n".join(
            f"- {md(x)}" for x in [*(advice.watch_outs if mine else []), *plan.to_check(trip, chosen)]))

    backup = advice.backup if mine and advice.backup and advice.backup.id in by_id else None
    others = [(label, r) for label, r in plan.shortlist(trip, results) if r.id != chosen.id]
    if backup:
        st.markdown(f"**Backup.** {md(advice.backup_when)}")
        card(trip, backup, "backup")
        others = [(label, r) for label, r in others if r.id != backup.id]
    if others:
        st.markdown("**Other ways to go**")
        for label, r in others[:5]:
            a, b, c = st.columns([2.2, 5, 1.3], vertical_alignment="center")
            a.markdown(f"{md(label)}  \n**{md(plan.total(r))}** {md(_pp(trip, r))}")
            back = f" to {day(r.offer.home.depart)}" if r.offer.home else ""
            b.markdown(f"{md(day(r.offer.out.depart) + back)}, {md(', '.join(r.offer.out.airlines))}  \n"
                       f"{md(plan.compared(r, chosen)[:1].upper() + plan.compared(r, chosen)[1:])}")
            if c.button("Plan this", key=f"other_{r.id}", width="stretch", wrap=True):
                S.planned, S.advice = r.id, None
                st.rerun()
    st.download_button("Download this plan", report.to_html(
        trip, chosen, results, why, backup, advice.backup_when if backup else "", advice.watch_outs if mine else None),
        "flight-plan.html", "text/html", on_click="ignore", icon=":material/download:", type="primary",
        help="A web page you can open, print or send")
