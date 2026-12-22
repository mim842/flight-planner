"""
The optional AI helper. It does two things: turns plain English into settings, and writes about trips a search found.

It can't search, book or supply facts. Settings it suggests go through the same checks as the form, it can only pick
trips that exist, and any sentence with a price, date, time or duration that isn't in the results is removed.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import date, timedelta

import requests

from . import geo
from .flights import day
from .guides import Provider
from .plan import facts, summary, total
from .rules import TIGHT_MINUTES, Result
from .spec import FIELDS, WEEKDAYS, Trip

AGENT = "flight-planner/1.0"


class AIError(Exception):
    """Something the person should read. Never contains a key."""


# ---------------------------------------------------------------------- talking to the services
def list_models(p: Provider, key: str = "", base: str = "") -> list[str]:
    """Models this service offers right now, best guess first."""
    if p.style == "claude":
        _claude(p, key, lambda client: client.models.list(limit=1))          # free call: checks the key works
        return list(p.prefer)
    url = (base or p.base).rstrip("/")
    if p.style == "ollama":
        body = _http(p, "GET", url + "/api/tags", timeout=4)
        names = [m.get("name", "") for m in body.get("models") or []]
        if not names:
            raise AIError("Ollama is running but has no models yet. Run `ollama pull qwen3.5:9b` in a terminal.")
    else:
        if p.id == "kilo":
            return _kilo_models(p, url)
        if p.id == "openrouter":
            _http(p, "GET", url + "/key", key=key, timeout=20)               # its model list doesn't check the key
        body = _http(p, "GET", url + "/models", key=key, timeout=20, wake=False)
        models = body.get("data") or body.get("models") or []
        names = [str(m.get("id", "")).removeprefix("models/") for m in models if isinstance(m, dict)]
        names = [n for n in names if n and not re.search(r"embed|whisper|tts|audio|image|vision-|moderation|guard|"
                                                         r"dall|sora|realtime|transcribe|rerank|imagen|veo", n)]
    if not names:
        raise AIError(f"{p.short} didn't list any models.")
    return sorted(names, key=lambda n: _preference(p, n))


def _preference(p: Provider, name: str) -> tuple:
    rank = next((i for i, pattern in enumerate(p.prefer) if re.search(pattern, name)), len(p.prefer))
    version = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", name)[:1]] or [0.0]
    return (rank, -version[0], name)


# Free models that did best on real trip requests, best first (see tests/try_ai.py). Others are used only as a fallback.
# The first is the most accurate (usually 10 to 25 seconds); the second nearly as good and answers in 2 seconds.
KILO_ORDER = ("nvidia/nemotron-3-ultra-550b-a55b:free", "upstage/solar-mini-4-5-free", "nvidia/nemotron-3.5-super-vl:free",
              "kilo-auto/free", "openrouter/free")
KILO_SKIP = re.compile(r"toolcall|lyria|flint|1\.7b|nano|lightning")


_KILO_LIST: dict = {}        # shared by everyone using this server: a hosted copy looks once an hour, not once a visitor


def _kilo_models(p: Provider, url: str) -> list[str]:
    if time.time() - _KILO_LIST.get("at", 0) > 3600:
        try:
            body = _http(p, "GET", url + "/models", timeout=20)
        except AIError:                                      # can't look right now: go by the usual ones
            return list(_KILO_LIST.get("models") or KILO_ORDER)
        _KILO_LIST.update(models=_free_models(body.get("data") or []), at=time.time())
    return list(_KILO_LIST["models"])


def _free_models(models: list[dict]) -> list[str]:
    free = [m["id"] for m in models if m.get("isFree") and m.get("id") and not KILO_SKIP.search(m["id"])]
    if not free:
        raise AIError("The free AI has no models available right now. Pick another AI in the sidebar.")
    return [m for m in KILO_ORDER if m in free] + [m for m in free if m not in KILO_ORDER]


_STARTING = threading.Lock()


def _answers(p: Provider) -> bool:
    try:
        return requests.get(p.base + "/models", headers={"User-Agent": AGENT}, timeout=3).status_code < 500
    except requests.RequestException:
        return False


def _wake(p: Provider) -> None:
    """Start the person's own AI server with the command from their .env file, and wait until it answers."""
    with _STARTING:
        if _answers(p):
            return
        quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            if os.name == "nt":
                subprocess.Popen(p.start, creationflags=subprocess.CREATE_NO_WINDOW, **quiet)
            else:
                subprocess.Popen(shlex.split(p.start), start_new_session=True, **quiet)
        except (OSError, ValueError):
            raise AIError("Your local AI couldn't be started. Check LOCAL_AI_START in the .env file.") from None
        until = time.time() + 40
        while time.time() < until:
            time.sleep(0.5)
            if _answers(p):
                return
    raise AIError("Your local AI didn't start. Start it yourself, or pick another AI in the sidebar.")


def _http(p: Provider, method: str, url: str, key: str = "", timeout: int = 60, wake: bool = True, **kw) -> dict:
    if not url.startswith(("http://", "https://")):
        raise AIError("The address has to start with http:// or https://.")
    headers = {"User-Agent": AGENT, **({"Authorization": f"Bearer {key}"} if key else {})}
    try:
        r = (p.web or requests).request(method, url, headers=headers,
                                        timeout=(3 if p.id in ("local", "ollama") else 10, timeout), **kw)
    except requests.RequestException as e:
        if isinstance(e, requests.ConnectionError) and p.start and wake:
            _wake(p)
            return _http(p, method, url, key, timeout, wake=False, **kw)
        if isinstance(e, requests.Timeout) and not isinstance(e, requests.ConnectionError):
            raise AIError(f"{p.short} took too long to answer.") from None
        if p.id == "local":
            raise AIError("Your local AI isn't running. Start it, or pick another AI.") from None
        if p.style == "ollama":
            raise AIError("Ollama isn't running on this computer. Start it, or pick another AI.") from None
        raise AIError(f"{p.short} couldn't be reached" + (" from your browser. An ad blocker or a work network may be "
                                                          "blocking it." if p.web else ".")) from None
    if r.status_code == 200:
        r.encoding = "utf-8"
        try:
            body = r.json()
            if isinstance(body, dict) and not body.get("error"):
                return body
        except ValueError:
            pass
        raise AIError(f"{p.short} sent a reply the app couldn't read.")
    raise _refused(p, r.status_code, _said(r))


def _said(r: requests.Response) -> str:
    try:
        e = r.json()
        e = e[0] if isinstance(e, list) and e else e
        e = e.get("error", e)
        return str(e.get("message", "") if isinstance(e, dict) else e)[:300]
    except (ValueError, AttributeError):
        return ""


class _BadRequest(AIError):
    pass


class _LimitReached(AIError):
    """The whole service is used up, so trying its other models won't help."""


def _refused(p: Provider, status: int, said: str) -> AIError:
    """Turn a refusal into plain words. The service's own text is only used to tell cases apart, never shown."""
    low = said.lower()
    if status == 429 and p.id == "kilo" and "sign up" in low:
        return _LimitReached("The free AI has reached its limit for your internet connection. Try again later, or pick "
                             "another AI in the sidebar. The form works without AI.")
    if status == 429:
        return AIError(f"{p.short}: the limit is used up for now. Wait a bit or pick another AI in the sidebar.")
    if status in (401, 403) or "api key" in low or "api_key" in low:
        return AIError(f"{p.short} didn't accept the key. Copy it again, or create a new one." if p.needs_key
                       else f"{p.short} refused the request. Pick another AI in the sidebar.")
    if status == 402 or "credit balance" in low or "insufficient" in low:
        return AIError(f"The {p.short} account has no credit left.")
    if status == 404:
        return AIError(f"{p.short} no longer has this model. Pick another one in the sidebar.")
    if status in (400, 422):
        return _BadRequest(f"{p.short} couldn't handle this request. Try another model.")
    if status == 413:
        return AIError(f"The message is too long for this {p.short} model. Try another model.")
    return AIError(f"{p.short} is having problems right now ({status}).")


def claude_signed_in() -> bool:
    """True if the official SDK finds a Claude Console sign-in on this computer (from `ant auth login`)."""
    try:
        import anthropic
        client = anthropic.Anthropic()
        return bool(client.api_key or client.auth_token or client.credentials)
    except Exception:                      # not installed, or a broken sign-in file: ask for a key instead
        return False


def _claude(p: Provider, key: str, call):
    """Run one call with the official SDK and turn its errors into plain words."""
    import anthropic                       # only needed if Claude is chosen
    client = anthropic.Anthropic(api_key=key, timeout=120, max_retries=1) if key else \
        anthropic.Anthropic(timeout=120, max_retries=1)      # no key typed: uses an `ant auth login` sign-in if there is one
    try:
        return call(client)
    except anthropic.APITimeoutError:
        raise AIError("Claude took too long to answer.") from None
    except anthropic.APIConnectionError:
        raise AIError("Claude couldn't be reached.") from None
    except anthropic.APIStatusError as e:
        raise _refused(p, e.status_code, str(e)) from None
    except (anthropic.AnthropicError, TypeError):
        raise AIError("Add a Claude key in the sidebar first.") from None


def chat(p: Provider, key: str, model: str, system: str, messages: list[dict], base: str = "",
         timeout: int = 90) -> str:
    """One question, one text answer."""
    if p.style == "claude":
        extra = {} if "haiku" in model else {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        reply = _claude(p, key, lambda c: c.beta.messages.create(
            model=model, max_tokens=16000, system=system, messages=messages, output_config={"effort": "medium"}, **extra))
        if reply.stop_reason == "refusal":
            raise AIError("Claude declined to answer this one. Try wording it differently.")
        return "".join(b.text for b in reply.content if b.type == "text")
    everything = [{"role": "system", "content": system}, *messages]
    url = (base or p.base).rstrip("/")
    if p.style == "ollama":
        body = _http(p, "POST", url + "/api/chat", timeout=240, json={
            "model": model, "messages": everything, "stream": False, "format": "json",
            "options": {"num_ctx": 16384, "temperature": 0.1}})
        return str((body.get("message") or {}).get("content") or "")
    ask = {"model": model, "messages": everything}
    if p.id == "local":                                      # steadier answers, and a stop for endless thinking
        ask |= {"temperature": 0.2, "max_tokens": 8000}
        timeout = 240
    try:
        body = _http(p, "POST", url + "/chat/completions", key=key, timeout=timeout,
                     json={**ask, "response_format": {"type": "json_object"}})
    except _BadRequest:                                      # some models don't know response_format
        body = _http(p, "POST", url + "/chat/completions", key=key, timeout=timeout, json=ask)
    choice = (body.get("choices") or [{}])[0]
    return str((choice.get("message") or {}).get("content") or "")


def read_json(text: str, wanted: str) -> dict | None:
    """The first JSON object in the text that has the key we asked for."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    at = text.find("{")
    while at != -1:
        try:
            found, _ = json.JSONDecoder().raw_decode(text[at:])
            if isinstance(found, dict) and wanted in found:
                return found
        except ValueError:
            pass
        at = text.find("{", at + 1)
    return None


def _ask_json(p: Provider, key: str, models: list[str], system: str, messages: list[dict], wanted: str, base: str,
              check=lambda found: "") -> tuple[dict, str]:
    """
    Ask for JSON. `check` returns a complaint or "". Each model gets one chance to fix its answer, then the next model
    in the list is tried. Returns (the answer, the model that gave it).
    """
    started, error, usable = time.time(), None, None
    patience = 90 if len(models) == 1 else 32
    for model in models:
        talk = list(messages)
        for attempt in range(2):
            if time.time() - started > 75 and (error or usable):
                break
            try:
                text = chat(p, key, model, system, talk, base, timeout=patience)
            except _LimitReached:
                raise
            except AIError as e:
                error = e
                break
            found = read_json(text, wanted)
            complaint = "That wasn't the JSON object I asked for." if found is None else check(found)
            if not complaint:
                return found, model
            if found is not None and usable is None:
                usable = (found, model)
            talk = talk + [{"role": "assistant", "content": text[:4000] or "(empty)"},
                           {"role": "user", "content": f"{complaint} Send the corrected JSON object only."}]
    if usable:                                               # imperfect, but the good parts can still be used
        return usable
    raise error or AIError(f"{p.short} answered, but not in a form the app could use. Try again or pick another AI.")


# ---------------------------------------------------------------------- what the AI is told
_TYPES = {
    "airports": "list of 3-letter airport codes, or city names if unsure", "airlines": "list of airline names",
    "countries": "list of country names", "date": "YYYY-MM-DD", "datetime": "YYYY-MM-DDTHH:MM",
    "dates": "list of YYYY-MM-DD", "weekdays": "list of Mon..Sun", "hours": "[from, to], hours 0-24",
    "date_ranges": '[["YYYY-MM-DD","YYYY-MM-DD"]]', "bool": "true/false",
}


def settings_guide() -> str:
    """Every setting with its type, meaning and default, built from the same list the form uses."""
    lines, base = [], Trip().to_dict()
    for name, f in FIELDS.items():
        m = f.metadata
        if m["kind"] in ("int", "float"):
            kind = f"number {m['lo']}-{m['hi']}"
        elif m["kind"] == "choice":
            kind = "3-letter code" if name == "currency" else "/".join(m["options"])
        else:
            kind = _TYPES[m["kind"]]
        default = _for_ai(name, base[name])
        lines.append(f"- {name} ({kind}; default {json.dumps(default)}): {m['about']}")
    return "\n".join(lines)


def _for_ai(name: str, value):
    names = {"weekdays": WEEKDAYS.__getitem__, "airlines": geo.airline_name, "countries": lambda c: geo.COUNTRIES.get(c, c)}
    kind = FIELDS[name].metadata["kind"]
    return [names[kind](x) for x in value] if kind in names else value


def current_settings(trip: Trip) -> str:
    return json.dumps({k: _for_ai(k, v) for k, v in trip.to_dict(only_changed=True).items()})


def _next(today: date, month: int, d: int) -> date:
    here = date(today.year, month, d)
    return here if here > today + timedelta(days=14) else date(today.year + 1, month, d)


def _examples(today: date) -> str:
    a = _next(today, 3, 5)
    y, one = a.year, {
        "new_trip": True,
        "reply": "I've set up Chicago to Tokyo with 4 to 6 full days there, home by the evening of March 20. "
                 "I'm sorting by best value so direct flights move up without hiding cheaper ones.",
        "changes": {"trip_type": "round_trip", "origins": ["ORD"], "destinations": ["HND", "NRT"],
                    "depart_from": f"{a.year}-03-05", "depart_to": f"{a.year}-03-14", "stay_mode": "full_days",
                    "stay_min": 4, "stay_max": 6, "home_by": f"{a.year}-03-20T21:00", "adults": 2,
                    "max_layover_hours": 5, "rank_by": "value", "stop_cost": 300},
        "assumptions": ["'After March 5' includes March 5 itself.", "'Evening' means by 9 PM."], "questions": []}
    two = {"new_trip": False, "reply": "Done: no overnight layovers, and trips touching March 10 to 12 are left out.",
           "changes": {"allow_overnight_layover": False, "blackouts": [[f"{y}-03-10", f"{y}-03-12"]]},
           "assumptions": [], "questions": []}
    return ("Person: Two of us want to fly Chicago to Tokyo sometime after Mar 5, back by the evening of Mar 20. "
            "About 5 full days there, layovers under 5 hours, ideally direct.\n" + json.dumps(one) +
            "\n\nPerson: No overnight layovers please. And I can't be away Mar 10-12.\n" + json.dumps(two))


def ask_prompt(trip: Trip, trips: list[tuple[str, Result]], today: date) -> str:
    found = "\n".join(f"T{i}: {label}. {facts(r)}" for i, (label, r) in enumerate(trips, 1))
    return f"""You help a person plan flights inside an app. The app does the searching, never you. You turn what they say into the app's settings, and answer questions about trips the app has found.

Today is {today:%A} {today.isoformat()}.

Reply with one JSON object and nothing else:
{{"new_trip": true/false, "reply": "1 to 3 short, plain sentences", "changes": {{"setting": value}}, "assumptions": ["each thing you had to guess"], "questions": ["only what stops a search"]}}

Turning words into settings
- "changes" holds only what the latest message asks for. Settings you leave out keep their value. null clears a setting, [] empties a list. For lists, give the whole new list.
- new_trip is true when they describe a different trip. The app then starts from the defaults, so include everything they mention.
- A date without a year means the next time that date comes. Never use a date before today.
- "After Dec 27" and "from Dec 27" both start on Dec 27. "Before Jan 10" ends on Jan 9.
- Always give both depart_from and depart_to, or depart_dates. If they only say when they must be back, set depart_to to that day minus the shortest stay.
- "Back by the morning of Jan 10" is home_by with T12:00. "Back by Jan 10" is home_by with T23:59. "Before work starts Monday" is home_by on Sunday T23:59.
- "3 full days there" is stay_mode full_days. "10 to 14 days", "a week" is stay_mode days. "N nights" is stay_mode full_days with N-1. "About N" is N-1 to N+1. "~3, maximum 4" is 3 to 4.
- Dates or a length they'd love but don't insist on ("would be perfect", "other dates are fine too") are preferred_from, preferred_to and preferred_stay. Then leave depart_from, depart_to, stay_min and stay_max as they are.
- "Direct only" is max_stops 0. "Ideally direct" is only a wish: keep max_stops, use rank_by value and stop_cost 300.
- "Can't do / can't be away X to Y" is blackouts. "I have X off" is holidays. "Only after work on X" is late_start_dates.
- A price they hope for is target_per_person; a firm limit is max_per_person. Both are per person: divide a group total.
- "No separate tickets" is allow_self_transfer false and allow_two_tickets false. "No self-transfer" is only allow_self_transfer false.
- Umrah means trip_type open_jaw, destinations ["JED"], return_from ["MED"], unless they say otherwise.
- For a big city with several airports, list the main ones that fly that far. For a trip overseas leave out mostly domestic airports such as HOU, DAL, LGA, DCA and MDW.
- You don't search: the person presses a button for that. Never say that you are searching.
- Ask a question only if you don't know where they leave from, where they go, or roughly when. Fill in the rest anyway.
- Never ask for names, passports, payment details or other personal information.

Answering about trips
- Use only the facts under "Trips found". Call a trip [T1], [T2] and so on; the app writes its price, airline and date in that place, so don't repeat them.
- If they want something those trips don't cover, change the settings and say a new search is needed.
- Don't state visa rules, airline policies or weather: you can't check them.

Settings
{settings_guide()}

Current settings (the rest are at their defaults)
{current_settings(trip)}

Trips found
{found or "None yet."}

Examples
{_examples(today)}"""


def plan_prompt(trip: Trip, trips: list[tuple[str, Result]], today: date) -> str:
    found = "\n".join(f"T{i}: {label}. {facts(r)}" for i, (label, r) in enumerate(trips, 1))
    return f"""You write the advice in a flight plan. The app already shows the flights, times and prices next to your words.

Today is {today:%A} {today.isoformat()}. The trip: {"; ".join(summary(trip))}.

Trips to choose from
{found}

Reply with one JSON object and nothing else:
{{"pick": "T1", "why": ["2 to 4 short reasons"], "backup": "T2", "backup_when": "one sentence: when to take the backup instead", "watch_outs": ["0 to 3 things about the pick itself to be careful with"]}}

Rules
- Pick what fits this person's wishes best, which is not always the cheapest. If a small extra cost buys something big (no stops, several hours, a free day), say so.
- Compare with other trips: what does the pick gain, what does it give up?
- Use only the facts above. Don't state visa rules, airline policies, bag fees or weather: you can't check them.
- "Two bookings" means the way there and the way home are separate tickets. Connections within each are protected. Mention it only if the pick is sold that way.
- The app already warns about separate bookings, connections under 75 minutes, overnight layovers, bags and visas. Don't repeat those. "watch_outs" is [] if there is nothing else.
- Plain words, one short sentence each. No links. In the text call trips [T1], [T2]; the app writes the price, airline and date in that place, so don't repeat them."""


# ---------------------------------------------------------------------- cleaning what comes back
def _strings(value, most: int, length: int = 300) -> list[str]:
    items = value if isinstance(value, list) else [value] if value else []
    return [clean(str(x))[:length] for x in items if isinstance(x, (str, int, float)) and str(x).strip()][:most]


_SETTING = re.compile(r"\b[a-z]+(?:_[a-z]+)+\b")


def clean(text: str) -> str:
    """
    No pictures, links or HTML: AI text could otherwise be used to load or open something unexpected. Setting names such as
    max_stops are for the AI only, so they're dropped with their brackets, or written the way the form does.
    """
    text = re.sub(r"\s*\([^()]*\b[a-z]+_[a-z_]+\b[^()]*\)", "", text)
    text = _SETTING.sub(lambda m: FIELDS[m[0]].metadata["label"].lower() if m[0] in FIELDS else m[0].replace("_", " "), text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]{0,200}>", "", text)
    text = re.sub(r"\b(?:https?://|www\.)\S+", "", text)
    return re.sub(r"[ \t]+", " ", text).strip()


_TAG = re.compile(r"(?:\b[Tt]he )?(?:\b[Tt]rip )?(?:\[T(\d{1,2})\]|\(T(\d{1,2})\)|\bT(\d{1,2})\b)"
                  r"(\s+(?:at|for)\s+[$€£₹¥]\s?([\d,]*\d)(?: total| each| per person)?|\s+\([$€£₹¥]\s?([\d,]*\d)\))?")


def _name_trips(text: str, trips: list[tuple[str, Result]]) -> str:
    """[T2] -> 'the $2,053 Delta trip on Dec 29'."""
    def title(r: Result) -> str:
        o = r.offer
        return f"{total(r)} {o.out.airlines[0]} trip on {o.out.depart:%b} {o.out.depart.day}"

    titles = [title(r) for _, r in trips]

    def name(m) -> str:
        i = int(m[1] or m[2] or m[3]) - 1
        if not 0 <= i < len(trips):
            return "another trip" + (m[4] or "")
        r, words = trips[i][1], titles[i]
        if titles.count(words) > 1 and r.offer.home:
            words += f", back {r.offer.home.depart:%b} {r.offer.home.depart.day}"
        said = int((m[5] or m[6] or "0").replace(",", ""))
        extra = "" if said in (round(r.offer.price), round(r.per_person)) else m[4] or ""       # don't say the price twice
        before = text[:m.start()].rstrip()
        return ("The " if not before or before[-1] in ".!?" else "the ") + words + extra

    text = _TAG.sub(name, text)
    return text[:1].upper() + text[1:]


MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
_AMOUNT = re.compile(r"[$€£₹¥]\s?(\d[\d,]*)")
_DATE = re.compile(rf"(?:\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,?\s+)?\b({'|'.join(MONTHS)})[a-z]*\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b"
                   r"(?:\s*(?:-|–|to|through)\s*(\d{1,2})\b(?!\s*(?:[:apAP%]|h|full|day)))?")
_CLOCK = re.compile(r"\b(\d{1,2})(?::(\d\d))?\s?([AaPp])\.?[Mm]\b")
_LENGTH = re.compile(r"\b(\d{1,2})\s?h(?:(?:ou)?rs?)?\s?(\d{1,2})\s?m")


class Known:
    """Every price, date, time and duration the AI could rightly mention. Sentences with others are removed."""

    def __init__(self, trip: Trip, trips: list[tuple[str, Result]], said: str = ""):
        results = [r for _, r in trips]
        legs = [leg for r in results for leg in (r.offer.out, r.offer.home) if leg]
        totals, people = [round(r.offer.price) for r in results], [round(r.per_person) for r in results]
        self.amounts = {*totals, *people, *(round(x) for r in results for x in r.offer.typical)}
        self.amounts |= {abs(a - b) for group in (totals, people) for a in group for b in group}
        self.amounts |= {round(x) for x in (trip.target_per_person, trip.max_per_person, trip.stop_cost, trip.hour_cost) if x}
        self.amounts |= {int(x.replace(",", "")) for x in re.findall(r"\d[\d,]*", said) if x.strip(",")}

        days, clocks = set(), set()
        for r in results:
            last = (r.offer.home.arrive if r.offer.home else r.offer.out.arrive).date()
            days |= {r.offer.out.depart.date() + timedelta(days=i)
                     for i in range((last - r.offer.out.depart.date()).days + 2)}              # up to the first day back
        for t in (t for leg in legs for s in leg.segments for t in (s.depart, s.arrive)):
            clocks.add(t.hour * 60 + t.minute)
        for name, f in FIELDS.items():
            value, kind = getattr(trip, name), f.metadata["kind"]
            if not value:
                continue
            if kind == "datetime":
                days.add(value.date())
                clocks.add(value.hour * 60 + value.minute)
            elif kind == "hours":
                clocks |= {int(h * 60) % 1440 for h in value}
            elif kind in ("date", "dates", "date_ranges"):
                flat = [value] if kind == "date" else [d for x in value for d in (x if isinstance(x, list) else [x])]
                days |= set(flat)
        self.days = {(d.month, d.day): WEEKDAYS[d.weekday()] for d in days}
        self.days |= {(MONTHS.index(m) + 1, int(d)): "" for _, m, d, _ in _DATE.findall(said) if
                      (MONTHS.index(m) + 1, int(d)) not in self.days}
        self.clocks = clocks | {self._clock(*m) for m in _CLOCK.findall(said)}
        travel = [r.travel_minutes for r in results] + [leg.minutes for leg in legs]
        self.lengths = {*travel, *(abs(a - b) for a in travel for b in travel),
                        *(lay.minutes for leg in legs for lay in leg.layovers)}

    @staticmethod
    def _clock(hour: str, minute: str, half: str) -> int:
        return (int(hour) % 12 + (12 if half in "Pp" else 0)) * 60 + int(minute or 0)

    def _right(self, sentence: str) -> bool:
        for x in _AMOUNT.findall(sentence):
            amount = int(x.replace(",", ""))
            if not any(abs(amount - b) <= max(2, b * 0.01) for b in self.amounts):
                return False
        for weekday, month, first, last in _DATE.findall(sentence):
            m = MONTHS.index(month) + 1
            if (m, int(first)) not in self.days or last and (m, int(last)) not in self.days:
                return False
            if weekday and self.days[(m, int(first))] not in ("", weekday):
                return False
        for hour, minute, half in _CLOCK.findall(sentence):
            near = 1 if minute else 30                              # "around 7 AM" for 6:50 is fine
            if not any(abs(self._clock(hour, minute, half) - t) <= near for t in self.clocks):
                return False
        return all(any(abs(int(h) * 60 + int(m) - n) <= 2 for n in self.lengths) for h, m in _LENGTH.findall(sentence))

    def keep(self, text: str) -> str:
        return " ".join(s for s in re.split(r"(?<=[.!?])\s+", text) if self._right(s))


# ---------------------------------------------------------------------- the two jobs
@dataclass
class Answer:
    reply: str
    trip: Trip
    changed: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    model: str = ""
    raw: str = ""                 # kept so the AI can see its own earlier answers


def fresh_trip(old: Trip) -> Trip:
    """A new trip keeps what is about you, not about the last trip."""
    return Trip(origins=list(old.origins), currency=old.currency, cabin=old.cabin, work_weekdays=list(old.work_weekdays),
                holidays=list(old.holidays), late_start_hour=old.late_start_hour,
                airlines_preferred=list(old.airlines_preferred), max_date_pairs=old.max_date_pairs,
                max_searches=old.max_searches, outbounds_per_date=old.outbounds_per_date)


_WISH = re.compile(r"\b(ideal(ly)?|prefer\w*|if possible|hopefully|would be nice|nice to have)\b", re.I)
_DIRECT = re.compile(r"\b(direct|non-?\s?stop)", re.I)
_ONE_TICKET = re.compile(r"\bno separate (?:tickets|bookings)\b|\bon (?:one|a single|the same) (?:ticket|booking)\b", re.I)


def _repair(trip: Trip, changes: dict, message: str) -> list[str]:
    """Fix slips free models often make, in place. Returns notes for the person."""
    notes, low = [], message.lower()
    for here, there in (("origins", "destinations"), ("destinations", "origins")):
        ends = [geo.distance_km(a, b) or 0 for a in getattr(trip, here)[:1] for b in getattr(trip, there)]
        kept = [a for a in getattr(trip, here) if a not in geo.SHORT_HAUL or geo.SHORT_HAUL[a] in low
                or re.search(rf"\b{a}\b", message)]
        if ends and min(ends) > geo.LONG_HAUL_KM and kept:
            setattr(trip, here, kept)
    if changes.get("max_stops") == 0 and any(_WISH.search(s) and _DIRECT.search(s) and not re.search(r"\b(only|must)\b", s, re.I)
                                             for s in re.split(r"[.!?;\n]+", message)):
        trip.max_stops, trip.rank_by, trip.stop_cost = 2, "value", 300
        notes.append("Direct is a wish, so trips with stops are included too.")
    if _ONE_TICKET.search(message):
        trip.allow_two_tickets = trip.allow_self_transfer = False
    if trip.depart_from and not trip.depart_to and not trip.depart_dates and not trip.one_way:
        home = [d for d in (trip.home_by and trip.home_by.date(), trip.return_latest) if d]
        if home:
            shortest = {"days": trip.stay_min, "full_days": trip.stay_min + 1, "return_window": 1}[trip.stay_mode]
            last = min(home) - timedelta(days=shortest)
            if last > trip.depart_from:
                trip.depart_to = last
                notes.append(f"You could leave as late as {day(last)} and still be home in time.")
    return notes


def ask(p: Provider, key: str, models: list[str], message: str, trip: Trip, history: list[dict],
        trips: list[tuple[str, Result]], today: date, base: str = "") -> Answer:
    """Read one message. `history` is [{"role", "content"}] from earlier in the chat."""
    def apply(found: dict):
        changes = found.get("changes")
        start = fresh_trip(trip) if found.get("new_trip") is True and changes else trip
        return start.with_changes(changes if isinstance(changes, dict) else {})

    def check(found: dict) -> str:
        new, _, problems = apply(found)
        if new.depart_from and new.depart_to and not new.depart_dates and new.depart_to < today:
            problems = problems + ["The departure dates are in the past."]
        return "The app refused some values: " + " ".join(problems) if problems else ""

    system = ask_prompt(trip, trips, today)
    talk = [*history[-6:], {"role": "user", "content": message[:4000]}]
    found, model = _ask_json(p, key, models, system, talk, "reply", base, check)
    new, _, problems = apply(found)
    notes = _repair(new, found.get("changes") if isinstance(found.get("changes"), dict) else {}, message)
    changed = [n for n in FIELDS if getattr(new, n) != getattr(trip, n)]
    reply = _name_trips(Known(new, trips, message).keep(clean(str(found.get("reply") or ""))), trips)
    return Answer(reply=reply or "Done.", trip=new, changed=changed, model=model, problems=problems,
                  assumptions=(notes + _strings(found.get("assumptions"), 6))[:6], questions=_strings(found.get("questions"), 3),
                  raw=json.dumps({k: found.get(k) for k in ("new_trip", "reply", "changes")})[:2500])


_SEPARATE = re.compile(r"\b(?:separate|two)\b[^.]{0,20}\b(?:tickets|bookings)\b", re.I)
_CONNECTION = re.compile(r"\b(?:connections?|layovers?|transfers?)\b", re.I)
_CANT_KNOW = re.compile(r"\b(?:bags?|baggage|luggage|visas?|weather|polic(?:y|ies)|refund\w*)\b", re.I)    # the app covers these


@dataclass
class Advice:
    pick: Result
    why: list[str]
    backup: Result | None
    backup_when: str
    watch_outs: list[str]
    model: str


def advise(p: Provider, key: str, models: list[str], trip: Trip, trips: list[tuple[str, Result]], wishes: list[str],
           today: date, base: str = "") -> Advice:
    """Let the AI choose between trips the search found, and say why."""
    def index(value) -> int | None:
        m = re.search(r"\d+", str(value or ""))
        i = int(m.group()) - 1 if m else -1
        return i if 0 <= i < len(trips) else None

    def check(found: dict) -> str:
        return "" if index(found.get("pick")) is not None else f"pick must be one of T1 to T{len(trips)}."

    said = "\n".join(wishes)[-3000:]
    message = (f"What I asked for, in my own words:\n{said}\n\n" if said else "") + "Write my flight plan."
    found, model = _ask_json(p, key, models, plan_prompt(trip, trips, today), [{"role": "user", "content": message}],
                             "pick", base, check)
    pick = index(found.get("pick"))
    if pick is None:
        raise AIError("The AI picked a trip that isn't in the results. Try again.")
    known = Known(trip, trips, said)

    def tidy(value, most):
        lines = [_name_trips(known.keep(s), trips).strip() for s in _strings(value, most)]
        return [s if s[-1] in ".!?" else s + "." for s in lines if s]

    backup = index(found.get("backup"))
    o = trips[pick][1].offer                                 # leave out what the app warns about itself (plan.to_check)
    covered = [_CANT_KNOW, _SEPARATE]
    if any(lay.minutes < TIGHT_MINUTES for leg in (o.out, o.home) if leg for lay in leg.layovers):
        covered.append(_CONNECTION)
    cautions = [s for s in _strings(found.get("watch_outs"), 5) if not any(c.search(s) for c in covered)]
    return Advice(pick=trips[pick][1], why=tidy(found.get("why"), 4),
                  backup=trips[backup][1] if backup is not None and backup != pick else None,
                  backup_when=" ".join(tidy(found.get("backup_when"), 1)),
                  watch_outs=tidy(cautions, 3), model=model)
