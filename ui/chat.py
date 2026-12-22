"""The AI helper's side of the page: describe a trip, see what it changed, undo it, search."""
from __future__ import annotations

from dataclasses import replace

import streamlit as st

from planner import ai, examples
from planner.spec import FIELDS, problems

from .common import S, Task, ai_answered, finished, forget, md, reload_form, waiting
from .courier import hire
from .form import show_value


def render(setup: dict, trips: list) -> None:
    """`setup` comes from the sidebar: provider, key, models, base, problem. `trips` are the ones the AI may discuss."""
    title, more = st.columns([3, 1], vertical_alignment="center")
    title.subheader("Describe it", anchor=False)
    if S.chat and more.button("Clear chat", type="tertiary", key="clear_chat"):
        S.chat = []
        forget("asking")
        st.rerun()

    box = st.container(height=640, border=True, key="chat_box", autoscroll=True) if S.chat else st.container(border=True)
    typed = st.chat_input("Where, when, how long, and what matters to you", max_chars=2000, key="say",
                          disabled=bool(setup["problem"] or S.asking))
    st.caption(setup["provider"].privacy)
    with box:
        if not S.chat:
            st.markdown("Write it the way you'd tell a friend. The AI fills in the form, and you check it before "
                        "searching. For example:")
            for i, text in enumerate(examples.messages(S.today)):
                if st.button(md(text), key=f"try_{i}", disabled=bool(setup["problem"]), width="stretch"):
                    typed = text
            st.caption("The form works without AI, too.")
        for i, m in enumerate(S.chat):
            _message(i, m, last=i == len(S.chat) - 1)
        if S.asking:
            _thinking(setup["provider"].wait)
        elif setup["problem"]:
            st.info(setup["problem"], icon=":material/key:")
        if typed and not S.asking:
            _send(typed, setup, trips)


def _message(i: int, m: dict, last: bool) -> None:
    with st.chat_message(m["role"], avatar=":material/person:" if m["role"] == "user" else ":material/travel_explore:"):
        if m.get("error"):
            st.warning(md(m["text"]), icon=":material/cloud_off:")
            return
        st.markdown(md(m["text"]))
        if m["role"] == "user":
            return
        if m.get("changed"):
            with st.expander(f"Changed {len(m['changed'])} setting{'s' if len(m['changed']) > 1 else ''}", expanded=last):
                st.markdown("\n".join(f"- {md(label)}: **{md(value)}**" for label, value in m["changed"]))
        if m.get("assumptions"):
            st.markdown("Check these guesses:\n" + "\n".join(f"- {md(x)}" for x in m["assumptions"]))
        for x in m.get("problems") or []:
            st.caption(f":orange[Not used. {md(x)}]")
        for q in m.get("questions") or []:
            st.markdown(f"**{md(q)}**")
        if last and m.get("changed") and not S.asking:
            with st.container(horizontal=True):
                ready = not problems(S.trip, S.today) and not (S.search and S.search.running)
                if st.button("Search and write my plan", type="primary", key=f"go_{i}", disabled=not ready):
                    S.start_search = S.want_plan = True
                    st.rerun()
                if st.button("Undo", key=f"undo_{i}"):
                    S.trip = m["before"].copy()
                    S.chat.append({"role": "assistant", "text": "I put your earlier settings back."})
                    reload_form()
                    st.rerun()
        if last and S.search and S.search.running:
            st.caption(":material/hourglass_top: Searching. The progress is below the form.")
        if m.get("model"):
            st.caption(f"Answered by {md(m['model'])}")


@st.fragment(run_every=1.0)
def _thinking(wait: str) -> None:
    waiting("asking", f"Reading your message ({wait})")


def _send(text: str, setup: dict, trips: list) -> None:
    history = [{"role": m["role"], "content": m.get("raw") or m["text"]} for m in S.chat if not m.get("error")]
    S.chat.append({"role": "user", "text": text})
    trip, today, web = S.trip.copy(), S.today, hire() if setup["provider"].id == "kilo" else None
    S.asking = Task(lambda: ai.ask(replace(setup["provider"], web=web), setup["key"], setup["models"], text, trip, history, trips,
                                   today, setup["base"]), web, trip=trip)
    st.rerun()


def collect() -> None:
    """Take in the AI's answer when it's ready. Called before the form is drawn, so the form shows the new settings."""
    task = finished("asking")
    if not task:
        return
    if task.error:
        S.chat.append({"role": "assistant", "text": task.error, "error": True})
        return
    ai_answered()
    a, before = task.result, S.trip.copy()
    after = S.trip.copy()                              # with anything you changed in the form while the AI was thinking
    for name in a.changed:
        setattr(after, name, getattr(a.trip, name))
    S.trip = after
    S.chat.append({
        "role": "assistant", "text": a.reply, "raw": a.raw, "before": before, "model": a.model,
        "changed": [(FIELDS[n].metadata["label"], show_value(n, getattr(a.trip, n))) for n in a.changed],
        "assumptions": a.assumptions, "questions": a.questions, "problems": a.problems})
    reload_form()
