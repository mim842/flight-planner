"""Works out which questions to ask, asks them side by side in the background, and collects the answers."""
from __future__ import annotations

import threading
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import date

from .flights import Offer
from .sources import Ask, Source, SourceError, SourceStopped
from .spec import Trip, date_pairs, search_order
from .web import GONE

LEFT = 30            # seconds without the page before the app stops asking on its own, so a closed page spends nothing more


@dataclass
class Plan:
    """What a search would do, worked out before anything is spent."""
    pairs: list                                    # every allowed date combination
    chosen: list                                   # the ones this run will check
    jobs: list = field(default_factory=list)       # (source, ask)
    paid: int = 0                                  # most paid searches it could use
    saved: int = 0                                 # questions already answered on disk
    seconds: float = 0                             # rough time it takes
    skipped: dict = field(default_factory=dict)    # source name -> why it can't be used


@dataclass
class Found:
    """Everything a search has brought back so far, before your rules are applied."""
    offers: list[Offer] = field(default_factory=list)
    errors: Counter = field(default_factory=Counter)        # message -> times seen
    stopped: dict = field(default_factory=dict)             # source name -> why it gave up
    progress: dict = field(default_factory=dict)            # source name -> [answered, asked]
    spent: int = 0                                          # paid searches used


def asks_for(source: Source, trip: Trip, pairs: list) -> list[Ask]:
    asks: dict[Ask, None] = {}
    to, home_from = tuple(trip.destinations), tuple(trip.home_airports)
    for dep, ret in pairs:
        for origin in trip.origins:
            back_to = tuple(trip.lands_back_at(origin))
            if trip.one_way:
                asks[Ask("one_way", (origin,), to, dep)] = None
            elif trip.plain_round_trip(origin):
                asks[Ask("round", (origin,), to, dep, back=ret)] = None
            elif source.prices_open_jaw:
                asks[Ask("multi", (origin,), to, dep, home_from, back_to, ret)] = None
            else:
                asks[Ask("one_way", (origin,), to, dep, piece=True)] = None
                asks[Ask("one_way", home_from, back_to, ret, piece=True)] = None
    return list(asks)


def make_plan(trip: Trip, sources: list[Source], today: date, fresh: bool = False) -> Plan:
    """`fresh` counts the cost of asking everything again, as if nothing were saved."""
    pairs = date_pairs(trip, today)
    plan = Plan(pairs=pairs, chosen=search_order(trip, pairs)[: trip.max_date_pairs])
    for source in sources:
        why = source.blocked(trip)
        if why:
            plan.skipped[source.name] = why
            continue
        new = 0
        for ask in asks_for(source, trip, plan.chosen):
            plan.jobs.append((source, ask))
            cost = source.cost(trip, ask, fresh)
            plan.paid += cost
            saved = not fresh and (cost == 0 if source.needs_key else source.is_saved(trip, ask))
            plan.saved += saved
            new += not saved
        plan.seconds = max(plan.seconds, source.seconds(new))
    return plan


def one_ticket_possible(trip: Trip, sources: list[Source]) -> bool:
    """Can a chosen site price this journey as a single ticket? Open-jaw trips need Google Flights for that."""
    return all(trip.one_way or trip.plain_round_trip(o) for o in trip.origins) or any(s.prices_open_jaw for s in sources)


def run(trip: Trip, plan: Plan, found: Found, stop=lambda: False) -> Found:
    """
    Ask every question in the plan. Answers are added to `found` as they arrive and saved on disk, so stopping
    part-way loses nothing.
    """
    queues: dict[Source, list[Ask]] = {}
    for source, ask in plan.jobs:
        queues.setdefault(source, []).append(ask)
        found.progress.setdefault(source.name, [0, 0])[1] += 1
    used_before = {s: getattr(s, "used", 0) for s in queues}
    pool = ThreadPoolExecutor(max_workers=sum(s.workers for s in queues) or 1)
    running: dict = {}
    try:
        while (queues or running) and not stop():
            for source, asks in list(queues.items()):
                busy = sum(s is source for s, _ in running.values())
                while asks and busy < source.workers:
                    ask = asks.pop(0)
                    running[pool.submit(source.search, trip, ask)] = (source, ask)
                    busy += 1
                if not asks:
                    del queues[source]
            finished, _ = wait(running, timeout=0.5, return_when=FIRST_COMPLETED)
            for future in finished:
                source, _ = running.pop(future)
                try:
                    found.offers += future.result()
                    found.progress[source.name][0] += 1
                except SourceStopped as e:
                    found.stopped.setdefault(source.name, str(e))
                    queues.pop(source, None)
                except SourceError as e:
                    found.errors[str(e)] += 1
                except Exception as e:                       # one odd reply shouldn't lose all the others
                    found.errors[f"{source.name}: unexpected {type(e).__name__}"] += 1
                found.spent = sum(getattr(s, "used", 0) - n for s, n in used_before.items())
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return found


class Search:
    """One search running in the background. The screen reads `found` while it fills up."""

    def __init__(self, trip: Trip, plan: Plan, away=lambda: 0.0, web=None):
        """`away` gives the seconds since the page was last there. `web` is the visitor's browser, if it does the asking."""
        self.trip, self.plan, self.found, self.away, self.web = trip.copy(), plan, Found(), away, web
        sources = {source for source, _ in plan.jobs}
        for source in sources:
            source.web = None if source.needs_key else web
        self.patience = LEFT if any(s.web is None for s in sources) else GONE        # a browser can carry on when it's back
        self.crashed = ""
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._go, daemon=True)

    def start(self) -> "Search":
        self._thread.start()
        return self

    def _go(self) -> None:
        try:
            run(self.trip, self.plan, self.found, lambda: self._stop.is_set() or self.away() > self.patience)
            if not self._stop.is_set() and self.away() > self.patience:
                self.found.stopped["page"] = ("The page was closed or lost its connection, so the search stopped early. "
                                              "Search again to get the rest; the answers so far are saved.")
        except Exception as e:                               # shown on screen instead of a silent stop
            self.crashed = f"The search stopped unexpectedly ({type(e).__name__})."
        finally:
            if self.web:
                self.web.close()

    def stop(self) -> None:
        self._stop.set()
        if self.web:
            self.web.close()

    @property
    def running(self) -> bool:
        return self._thread.is_alive()

    @property
    def was_stopped(self) -> bool:
        return self._stop.is_set()
