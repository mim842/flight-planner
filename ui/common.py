"""Small helpers shared by the screens."""
from __future__ import annotations

import os
import re
import threading
import time
from urllib.parse import urlsplit

import streamlit as st

from planner.ai import AIError
from planner.flights import hm, layover_text, stops_text

S = st.session_state
HERE = ("localhost", "127.0.0.1", "::1")


def md(text) -> str:
    """Show text exactly as written. Without this, Markdown would read "$5 to $10" as math."""
    return re.sub(r"([\\`*_{}\[\]<>#$|~])", r"\\\1", str(text))


def is_local() -> bool:
    """True when the page is opened on the computer the app runs on. Only then are keys from .env used."""
    if os.environ.get("FLIGHT_PLANNER_PUBLIC"):                  # for trying out the online version, or on your own server
        return False
    try:
        headers = st.context.headers
        host = (headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        address, page = st.context.ip_address, urlsplit(st.context.url or "").hostname
        passed_on = any(headers.get(h) for h in ("X-Forwarded-For", "X-Forwarded-Host", "X-Real-Ip", "Forwarded"))
    except Exception:
        return False
    return host in HERE and address in (None, *HERE) and page in (None, *HERE) and not passed_on


class Task:
    """Something slow, done in the background so the page stays usable. `web` is the visitor's browser, if it's needed."""

    def __init__(self, work, web=None, **notes):
        self.result, self.error, self.web, self.notes, self.began = None, "", web, notes, time.time()
        self._thread = threading.Thread(target=self._go, args=(work,), daemon=True)
        self._thread.start()

    def _go(self, work) -> None:
        try:
            self.result = work()
        except AIError as e:
            self.error = str(e)
        except Exception as e:                                   # shown on the page instead of a wait that never ends
            self.error = f"Something went wrong ({type(e).__name__}). Try again."
        finally:
            self.drop()

    def drop(self) -> None:
        if self.web:
            self.web.close()

    @property
    def running(self) -> bool:
        return self._thread.is_alive()


def finished(name: str) -> Task | None:
    """The task kept under this name, once, when it's done."""
    task = S.get(name)
    if not task or task.running:
        return None
    S[name] = None
    return task


def forget(name: str) -> None:
    """Stop waiting for a task. Whatever it still brings is ignored."""
    if S.get(name):
        S[name].drop()
    S[name] = None


def waiting(name: str, text: str) -> None:
    """A line with a spinner that counts the seconds, and draws the page again when the task is done."""
    task = S.get(name)
    if not task or not task.running:
        st.rerun()
    st.status(f"{text} · {time.time() - task.began:.0f} s", state="running")


def ai_answered() -> None:
    """After an answer, look again at any AI that wasn't reachable before: it may have been started just now."""
    S.models = {k: v for k, v in S.models.items() if not isinstance(v[1], str)}


def reload_form() -> None:
    """Make the form show the trip's values again, after something other than the form changed them."""
    S.reload_form = True


def how(leg) -> str:
    return " · ".join([stops_text(leg), hm(leg.minutes), " + ".join(leg.airlines)])


def layovers(leg) -> str:
    return "Layover: " + "; ".join(layover_text(x) for x in leg.layovers) if leg.layovers else ""
