"""Finds keys and settings in a .env file next to the app, or in the folder above it. Never shown, logged or saved."""
from __future__ import annotations

import os
import re
from pathlib import Path

APP = Path(__file__).resolve().parent.parent


def _value(raw: str) -> str:
    """The value without a "# note" after it, and without quotes around the whole of it. Quotes inside a command stay."""
    quote = ""
    for i, c in enumerate(raw):
        if quote:
            quote = "" if c == quote else quote
        elif c in "'\"":
            quote = c
        elif c == "#" and (i == 0 or raw[i - 1].isspace()):
            raw = raw[:i]
            break
    raw = raw.strip()
    if len(raw) > 1 and raw[0] in "'\"" and raw.find(raw[0], 1) == len(raw) - 1:
        raw = raw[1:-1].strip()
    return raw


def read_env(folders: tuple = (APP, APP.parent)) -> dict[str, str]:
    found: dict[str, str] = {}
    for folder in folders:
        path = Path(folder) / ".env"
        try:
            lines = path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            m = re.match(r"\s*(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=\s*(.*)$", line)
            value = _value(m.group(2)) if m else ""
            if value:
                found.setdefault(m.group(1), value)          # the app's own folder wins
    return found


def find(names: tuple, env: dict[str, str]) -> str:
    return next((v for n in names if (v := env.get(n) or os.environ.get(n, ""))), "")


def serpapi_keys(env: dict[str, str]) -> list[str]:
    names = ["SERPAPI_API_KEY", "SERPAPI_KEY"] + [f"SERPAPI_API_KEY_{i}" for i in range(2, 10)]
    return list(dict.fromkeys(v for n in names if (v := env.get(n) or os.environ.get(n, ""))))
