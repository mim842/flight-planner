"""
Carries questions from the app to the visitor's browser and the answers back (see planner/web.py). Online only.

It's an invisible part of the page that runs every second while something is waiting for an answer.
"""
from __future__ import annotations

import time

import streamlit as st
from streamlit.runtime.scriptrunner import get_script_run_ctx

from planner.web import Browser

from .common import S

# Messages that reach the app together can replace each other, so an answer is sent again until the app stops listing its
# question. The jobs are kept on `window` because Streamlit may rebuild this part of the page at any time.
JS = """
const AT_ONCE = 5;          // questions to one service at the same time
const AGAIN = 4000;         // send an answer again if the app hasn't taken it after this many milliseconds

// Kiwi.com sends every flight twice, as text and as data. Only the data is used.
const slim = (text, type) => {
  const line = text.split("\\n").filter((l) => l.startsWith("data:")).pop();
  try {
    const message = JSON.parse(line ? line.slice(5) : text);
    if (message.result?.structuredContent && !message.result.isError) delete message.result.content;
    return [JSON.stringify(message), "application/json"];
  } catch {
    return [text, type];
  }
};

const ask = async (job) => {
  const started = performance.now();
  const timer = setTimeout(() => job.stop.abort(), job.limit * 1000);
  const answer = { id: job.id };
  try {
    const reply = await fetch(job.url, {
      method: job.method, body: job.body || undefined, signal: job.stop.signal, credentials: "omit",
      headers: job.body ? { "Content-Type": "application/json", Accept: "application/json, text/event-stream" } : {},
    });
    [answer.text, answer.type] = slim(await reply.text(), reply.headers.get("content-type") || "");
    answer.status = reply.status;
    answer.wait = reply.headers.get("retry-after") || "";
  } catch {
    answer.error = job.stop.signal.aborted ? "timeout" : "unreachable";
  }
  clearTimeout(timer);
  answer.ms = Math.round(performance.now() - started);
  job.answer = answer;
};

const hand_over = (desk) => {
  if (!desk.send) return;
  const now = performance.now();
  const done = [...desk.jobs.values()].filter((j) => j.answer);
  if (!done.some((j) => !j.sent || now - j.sent > AGAIN)) return;
  done.forEach((j) => (j.sent = now));
  desk.send(done.map((j) => j.answer));
};

const work = (desk) => {
  const busy = {};
  for (const j of desk.jobs.values()) if (j.running && !j.answer) busy[j.host] = (busy[j.host] || 0) + 1;
  for (const j of desk.jobs.values()) {
    if (j.running || (busy[j.host] || 0) >= AT_ONCE) continue;
    busy[j.host] = (busy[j.host] || 0) + 1;
    j.running = true;
    ask(j).then(() => { hand_over(desk); work(desk); });
  }
};

export default function ({ data, setTriggerValue }) {
  const desk = (window.flightPlannerDesk ??= { jobs: new Map() });
  const me = {};
  desk.owner = me;
  desk.send = (answers) => setTriggerValue("answers", answers);
  const listed = new Set(data.questions.map((q) => q.id));
  for (const [id, job] of desk.jobs) {
    if (!listed.has(id)) { desk.jobs.delete(id); job.stop.abort(); }
  }
  for (const q of data.questions) {
    if (!desk.jobs.has(q.id)) desk.jobs.set(q.id, { ...q, host: new URL(q.url).host, stop: new AbortController() });
  }
  work(desk);
  hand_over(desk);
  return () => { if (desk.owner === me) desk.owner = desk.send = null; };
}
"""
_browser_side = st.components.v2.component("visitor_browser", js=JS)


def visitor():
    """A question any thread may ask: how many seconds ago was this visitor's page last there? 0 while it's open."""
    try:
        runtime, me = st.runtime.get_instance(), get_script_run_ctx().session_id
        runtime.is_active_session(me)
    except Exception:                                    # not running under a Streamlit server, as in the tests
        return lambda: 0.0
    seen = [time.monotonic()]

    def away() -> float:
        if runtime.is_active_session(me):
            seen[0] = time.monotonic()
        return time.monotonic() - seen[0]
    return away


def hire() -> Browser | None:
    """The visitor's browser, for one search or one AI answer. None on your own computer, where the app asks directly."""
    if S.local:
        return None
    web = Browser(visitor(), S.setdefault("paces", {}))
    S.webs = [w for w in S.get("webs", []) if not w.closed] + [web]
    return web


def carry() -> None:
    """Call once per run, at the end of the page."""
    if any(not w.closed for w in S.get("webs", [])):
        with st.container(key="courier"):
            st.html("<style>.st-key-courier{display:none}</style>")
            _round()


@st.fragment(run_every=1.0)
def _round() -> None:
    questions = [q for w in S.get("webs", []) if not w.closed for q in w.waiting()]
    _browser_side(data={"questions": questions, "round": time.time()}, key="visitor_browser", on_answers_change=_arrived)


def _arrived() -> None:
    """Runs before the fragment, so the next list already leaves out what has been answered."""
    answers = S.visitor_browser.answers
    for web in S.get("webs", []):
        web.deliver(answers)
