"""
Asking a service through the visitor's own browser.

Kiwi.com and the free AI limit each internet address. Everyone using a hosted copy of this app would share the server's
address, so there each visitor's browser asks for them: a worker leaves its question here and waits, the page
(ui/courier.py) hands it to the browser, and the browser brings the answer back.

On your own computer none of this is used. The app asks directly.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass, field

import requests

LARGEST = 3_000_000          # characters in one answer. A normal one has about 40,000.
SPARE = 75                   # seconds on top of a question's own limit: browsers slow down pages in the background
GONE = 600                   # seconds to wait for a page that isn't there. Phones drop it when you switch to another app.


class Reply:
    """What the browser brought back, shaped like a requests.Response."""

    def __init__(self, status: int, text: str, kind: str = "", wait: str = "", sent_at: float = 0.0):
        self.status_code, self.text, self.encoding = status, text, "utf-8"
        self.headers = {"content-type": kind, "Retry-After": wait}
        self.sent_at = sent_at                      # when the browser asked, which can be later than when we wanted to

    def json(self):
        return json.loads(self.text)


@dataclass
class _Question:
    url: str
    method: str
    body: str
    limit: float
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    done: threading.Event = field(default_factory=threading.Event)
    answer: Reply | requests.RequestException | None = None


class Browser:
    """
    Used in place of `requests` for one search or one AI answer. `away` gives the seconds since the visitor's page was last
    there, 0 while it's open. `paces` holds this visitor's own speed limits, and is passed on from search to search.
    """

    def __init__(self, away=lambda: 0.0, paces: dict | None = None):
        self.away = away
        self.paces = {} if paces is None else paces
        self.closed = False
        self._lock = threading.Lock()
        self._questions: dict[str, _Question] = {}

    # ------------------------------------------------------------------ the worker's side
    def request(self, method: str, url: str, json=None, headers=None, timeout=60) -> Reply:
        """Like requests.request. Headers aren't passed on: the browser sets its own, and none of these services need a key."""
        limit = timeout[-1] if isinstance(timeout, tuple) else timeout
        q = _Question(url, method, _dump(json), limit)
        with self._lock:
            if self.closed:
                raise requests.ConnectionError("stopped")
            self._questions[q.id] = q
        until = time.monotonic() + limit + SPARE
        while not q.done.wait(1.0):
            away = self.away()
            if away > GONE:
                break
            if away > 1.5:                            # a page that isn't there can't answer, so its time doesn't run
                until = time.monotonic() + limit + SPARE
            elif time.monotonic() > until:
                break
        with self._lock:
            self._questions.pop(q.id, None)
        if q.answer is None:
            raise requests.Timeout("no answer from the browser")
        if isinstance(q.answer, Exception):
            raise q.answer
        return q.answer

    # ------------------------------------------------------------------ the page's side
    def waiting(self) -> list[dict]:
        """The questions the browser still has to answer."""
        with self._lock:
            return [{"id": q.id, "url": q.url, "method": q.method, "body": q.body, "limit": q.limit}
                    for q in self._questions.values() if not q.done.is_set()]

    def deliver(self, answers) -> None:
        """Take what the browser sent. It comes from someone else's computer, so nothing about it is taken for granted."""
        for a in answers if isinstance(answers, list) else []:
            if not isinstance(a, dict):
                continue
            with self._lock:
                q = self._questions.get(str(a.get("id")))
            if q is None or q.done.is_set():
                continue
            q.answer = _read(a, q.limit)
            q.done.set()

    def close(self) -> None:
        """Release everyone who is still waiting, and take no more questions."""
        with self._lock:
            self.closed = True
            left = list(self._questions.values())
        for q in left:
            q.answer = q.answer or requests.ConnectionError("stopped")
            q.done.set()


def _dump(body) -> str:
    return "" if body is None else json.dumps(body)


def _read(a: dict, limit: float) -> Reply | requests.RequestException:
    text, status, ms = a.get("text"), a.get("status"), a.get("ms")
    if a.get("error") == "timeout":
        return requests.Timeout("too slow")
    if not isinstance(text, str) or len(text) > LARGEST or type(status) is not int or not 100 <= status <= 599:
        return requests.ConnectionError("unreachable")
    took = min(max(ms, 0) / 1000, limit) if isinstance(ms, (int, float)) and ms == ms else 0
    return Reply(status, text, str(a.get("type") or "")[:100], str(a.get("wait") or "")[:10], time.time() - took)
