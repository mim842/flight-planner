"""Saves every answer, so the same question is never paid for twice. Keys are never saved."""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path


class Cache:
    """On disk, for the app on your own computer."""

    def __init__(self, folder: Path, max_age_hours: float | None = 24):
        self.folder = Path(folder)
        self.max_age_hours = max_age_hours        # None = any age is fine
        self.fresh_since = 0.0                    # answers older than this are ignored (used by "get fresh prices")
        self.folder.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def name(source: str, params: dict) -> str:
        clean = {k: v for k, v in params.items() if k not in ("api_key", "no_cache")}
        blob = json.dumps([source, clean], sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(blob.encode()).hexdigest()[:40]

    def _path(self, source: str, params: dict) -> Path:
        return self.folder / f"{source}-{self.name(source, params)}.json"

    def _usable(self, path: Path) -> bool:
        try:
            saved = path.stat().st_mtime
        except OSError:
            return False
        if saved < self.fresh_since:
            return False
        return self.max_age_hours is None or time.time() - saved <= self.max_age_hours * 3600

    def has(self, source: str, params: dict) -> bool:
        return self._usable(self._path(source, params))

    def read(self, source: str, params: dict) -> dict | None:
        path = self._path(source, params)
        if not self._usable(path):
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))["data"]
        except (OSError, ValueError, KeyError):
            return None

    def write(self, source: str, params: dict, data: dict) -> dict:
        data = {**data, "seen_at": datetime.now().isoformat(timespec="minutes")}
        path = self._path(source, params)
        temp = path.with_suffix(f".{os.getpid()}-{threading.get_ident()}.tmp")
        temp.write_text(json.dumps({"params": {k: v for k, v in params.items() if k != "api_key"}, "data": data},
                                   default=str), encoding="utf-8")
        for attempt in range(5):                  # Windows can briefly lock a file another thread is reading
            try:
                temp.replace(path)
                break
            except PermissionError:
                time.sleep(0.05 * (attempt + 1))
        else:
            temp.unlink(missing_ok=True)
        return data


class Memory(Cache):
    """
    For one visitor of a hosted copy, gone when they leave. Never shared: these answers can come from the visitor's own
    browser, so a shared one would let anybody show made-up prices and links to everyone else.
    """
    MOST = 400                                    # answers kept, so a page left open can't fill the server's memory

    def __init__(self, max_age_hours: float | None = 24):
        self.max_age_hours, self.fresh_since = max_age_hours, 0.0
        self.kept: dict[str, tuple[float, dict]] = {}

    def read(self, source: str, params: dict) -> dict | None:
        saved, data = self.kept.get(source + self.name(source, params), (0.0, None))
        too_old = self.max_age_hours is not None and time.time() - saved > self.max_age_hours * 3600
        return None if too_old or saved < self.fresh_since else data

    def has(self, source: str, params: dict) -> bool:
        return self.read(source, params) is not None

    def write(self, source: str, params: dict, data: dict) -> dict:
        data = {**data, "seen_at": datetime.now().isoformat(timespec="minutes")}
        self.kept[source + self.name(source, params)] = (time.time(), data)
        while len(self.kept) > self.MOST:
            self.kept.pop(next(iter(self.kept)), None)
        return data
