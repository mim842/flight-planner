"""
Flight sites the app can search. Each one turns an Ask into a list of Offers.

  kiwi        Kiwi.com's public search server. No key.
  skiplagged  Skiplagged's public search server. No key.
  serpapi     Google Flights through SerpApi. Needs a key (free plan available).
"""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass
from datetime import date

import requests

from ..cache import Cache
from ..flights import Offer
from ..spec import Trip

AGENT = "flight-planner/1.0"


class SourceError(Exception):
    """This one question failed. Others may still work."""


class SourceStopped(SourceError):
    """This site can't answer any more questions right now (limit reached, key refused, budget spent)."""


@dataclass(frozen=True)
class Ask:
    """One question for a flight site."""
    kind: str                            # round | one_way | multi (land in one city, fly home from another)
    start: tuple
    end: tuple
    depart: date
    back_start: tuple = ()
    back_end: tuple = ()
    back: date | None = None
    piece: bool = False                  # a one-way fare that will be paired with another

    @property
    def label(self) -> str:
        text = f"{'/'.join(self.start)} to {'/'.join(self.end)}, {self.depart:%b} {self.depart.day}"
        return text + (f" to {self.back:%b} {self.back.day}" if self.back else "")


class Source:
    id = ""
    name = ""
    needs_key = False
    workers = 3                          # questions asked at the same time
    prices_open_jaw = False              # can price "home from a different city" as one ticket
    web = None                           # the visitor's browser (planner/web.py) if it does the asking, else None

    def __init__(self, cache: Cache):
        self.cache = cache
        self.lock = threading.Lock()

    def blocked(self, trip: Trip) -> str | None:
        """Why this site can't be used for this trip, or None."""
        return None

    def cost(self, trip: Trip, ask: Ask, fresh: bool = False) -> int:
        """Most paid searches this question could use. 0 for free sites, and for saved answers unless `fresh`."""
        return 0

    def seconds(self, questions: int) -> float:
        """Rough time for this many new questions, for the estimate on screen."""
        return 2.0 * questions

    def is_saved(self, trip: Trip, ask: Ask) -> bool:
        raise NotImplementedError

    def search(self, trip: Trip, ask: Ask) -> list[Offer]:
        raise NotImplementedError


# ---------------------------------------------------------------------- shared by Kiwi and Skiplagged
class Pace:
    """One per site, shared by all of its workers: spaces requests out and makes everyone respect "slow down"."""

    def __init__(self, gap: float):
        self.gap = gap                       # least seconds between two requests
        self.lock = threading.Lock()
        self.next_at = 0.0
        self.answered_at = 0.0               # when the site last gave anyone a real answer

    def hold(self, seconds: float) -> None:
        with self.lock:
            self.next_at = max(self.next_at, time.time() + seconds)

    def wait(self) -> None:
        while True:
            with self.lock:
                left = self.next_at - time.time()
                if left <= 0:
                    self.next_at = time.time() + self.gap
                    return
            time.sleep(min(left, 0.5))


_PACES: dict[str, Pace] = {}
LONGEST_WAIT = 65            # seconds to sit out one "slow down" before giving up on the site for this search
BUSY = re.compile(r"busy|rate.?limit|too many|slow down|try again in|quota", re.I)
VAGUE = re.compile(r"something went wrong|internal (server )?error|timed? ?out|temporar", re.I)


def _wait_hint(response: requests.Response, text: str) -> int:
    header = response.headers.get("Retry-After", "")
    if header.isdigit():
        return int(header)
    m = re.search(r"(\d+)\s*(second|minute|hour)", text)
    return int(m.group(1)) * {"second": 1, "minute": 60, "hour": 3600}[m.group(2)] if m else 10


def call_tool(url: str, site: str, tool: str, args: dict, timeout: int = 60, gap: float = 0, web=None) -> dict:
    """
    Ask a public MCP server to run one search. This is the same official endpoint the site offers to AI assistants;
    it needs no account. Waits politely when asked to slow down. With `web`, the visitor's browser does the asking.
    """
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "User-Agent": AGENT}
    pace = (_PACES if web is None else web.paces).setdefault(url, Pace(gap))
    failures = slowdowns = refusals = unreachable = 0
    began = time.time()
    while True:
        pace.wait()
        asked_at, problem = time.time(), ""
        try:
            r = (web or requests).request("POST", url, json=body, headers=headers, timeout=timeout)
            r.encoding = "utf-8"
            asked_at = getattr(r, "sent_at", asked_at)
        except requests.RequestException:
            unreachable += 1
            problem = (f"{site} couldn't be reached. Check your internet connection." if web is None else
                       f"Your browser couldn't reach {site}. An ad blocker or a work network may be blocking it.")
        else:
            result = _read_reply(r)
            said = _complaint(result)
            if r.status_code == 429 or BUSY.search(said):
                slowdowns += 1
                wait = _wait_hint(r, said or r.text[:300])
                if slowdowns > 5 or wait > LONGEST_WAIT:
                    minutes = max(1, round(wait / 60))
                    raise SourceStopped(f"{site} asked us to slow down. Try again in about {minutes} min; "
                                        "the answers so far are saved.")
                pace.hold(wait + slowdowns)
                continue
            if r.status_code >= 500:
                problem = f"{site} is having problems right now."
            elif r.status_code >= 400:
                raise SourceError(f"{site} answered with an error ({r.status_code}).")
            elif result is None:
                problem = f"{site} sent a reply the app couldn't read."
            elif VAGUE.search(said) and pace.answered_at < asked_at:
                # Nobody is getting answers: this is how Kiwi refuses once its quota for the minute is used. Wait together.
                refusals += 1
                if refusals > 5:
                    raise SourceStopped(f"{site} isn't answering right now. The answers so far are saved, so search again "
                                        "in a few minutes to get the rest.")
                pace.hold(4 * refusals)
                continue
            elif VAGUE.search(said):                                 # others got answers, so it's this question
                problem = f"{site} couldn't answer for some dates."
            elif said:
                raise SourceError(f"{site}: {said}")
            else:
                pace.answered_at = time.time()
                return result
        failures += 1
        if failures >= 3:
            if unreachable == failures and pace.answered_at < began:      # nobody gets through, so the rest won't either
                raise SourceStopped(problem)
            raise SourceError(problem)
        time.sleep(2 * failures)


def _complaint(result: dict | None) -> str:
    """What the site says went wrong, or "" when it answered. Kiwi reports problems inside an ordinary answer."""
    if not result:
        return ""
    if result.get("isError"):
        return " ".join(str(c.get("text", "")) for c in result.get("content") or [])[:300] or "unknown error"
    inside = result.get("structuredContent")
    return str(inside.get("error") or "")[:300] if isinstance(inside, dict) else ""


def _read_reply(r: requests.Response) -> dict | None:
    try:
        if "event-stream" in r.headers.get("content-type", ""):
            events = [json.loads(line[5:]) for line in r.text.splitlines() if line.startswith("data:")]
            message = next((e for e in reversed(events) if "result" in e or "error" in e), {})
        else:
            message = r.json()
    except ValueError:
        return None
    if not isinstance(message, dict):
        return None
    if "error" in message:
        error = message["error"]
        text = error.get("message", "unknown error") if isinstance(error, dict) else str(error)
        return {"isError": True, "content": [{"text": text}]}
    return message.get("result")
