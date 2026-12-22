"""Files to keep: a web page with the plan and trips, and a spreadsheet of every trip."""
from __future__ import annotations

import csv
import io
from datetime import datetime
from html import escape as e

from . import plan as p
from .flights import hm, layover_text, stops_text, when
from .rules import Result
from .spec import Trip


def to_csv(results: list[Result]) -> bytes:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["total", "per_person", "currency", "leave", "arrive", "out_route", "out_stops", "out_airlines",
                "out_layovers", "fly_home", "home_arrive", "home_route", "home_stops", "home_airlines", "home_layovers",
                "days_away", "full_days_there", "work_days_missed", "travel_hours", "notes", "sold_by", "link"])
    for r in results:
        o, h = r.offer.out, r.offer.home
        row = [round(r.offer.price, 2), round(r.per_person, 2), r.offer.currency, f"{o.depart:%Y-%m-%d %H:%M}",
               f"{o.arrive:%Y-%m-%d %H:%M}", o.route, o.stops, " + ".join(o.airlines),
               "; ".join(layover_text(x) for x in o.layovers)]
        row += [f"{h.depart:%Y-%m-%d %H:%M}", f"{h.arrive:%Y-%m-%d %H:%M}", h.route, h.stops, " + ".join(h.airlines),
                "; ".join(layover_text(x) for x in h.layovers)] if h else [r.offer.home_date, "", "", "", "", ""]
        row += [r.days, r.full_days, len(r.work_days), round(r.travel_minutes / 60, 1), "; ".join(r.good + r.warn),
                p.SOURCES.get(r.offer.source, r.offer.source), r.offer.link]
        w.writerow([_safe(x) for x in row])
    return out.getvalue().encode("utf-8-sig")


def _safe(x):
    """Stop a spreadsheet from running text that starts like a formula."""
    return "'" + x if isinstance(x, str) and x[:1] in "=+-@" else x


STYLE = """
:root{color-scheme:light dark;--ink:#191919;--soft:#5b6167;--line:#dfe3e8;--back:#fff;--card:#f5f7fa;--link:#1757ac;--warn:#8a4b00}
@media(prefers-color-scheme:dark){:root{--ink:#efefef;--soft:#a5a9ae;--line:#3a3c3f;--back:#191919;--card:#242526;--link:#6aabf1;--warn:#f0b35e}}
*{box-sizing:border-box}body{margin:0;background:var(--back);color:var(--ink);font:16px/1.5 system-ui,"Segoe UI",sans-serif}
main{max-width:940px;margin:0 auto;padding:32px 16px 64px}h1{font-size:28px;margin:0 0 4px}h2{font-size:20px;margin:36px 0 10px}
p{margin:6px 0}.soft{color:var(--soft)}a{color:var(--link)}.card{border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin:10px 0}
.price{font-size:22px;font-weight:700}.pp{color:var(--soft);font-size:14px;font-weight:400}.warn{color:var(--warn)}
.day{display:grid;grid-template-columns:110px 1fr;gap:12px;border-top:1px solid var(--line);padding:10px 0}.day b{white-space:nowrap}
.step{display:grid;grid-template-columns:84px 1fr;gap:10px}.leg{margin-top:8px}ul{margin:6px 0;padding-left:20px}
@media(max-width:560px){.day{grid-template-columns:1fr;gap:4px}}@media print{.card,.day{break-inside:avoid}}
"""


def _leg(name: str, leg) -> str:
    lay = f'<br><span class="soft">Layover: {e("; ".join(layover_text(x) for x in leg.layovers))}</span>' if leg.layovers else ""
    return (f'<div class="leg"><b>{name}</b> {e(when(leg))}<br>{e(leg.route)} · {stops_text(leg)} · {hm(leg.minutes)} · '
            f'{e(" + ".join(leg.airlines))}{lay}</div>')


def _link(url: str, text: str) -> str:
    return f'<a href="{e(url, quote=True)}" rel="noopener noreferrer">{e(text)}</a>' if url.startswith("https://") else ""


def card(trip: Trip, r: Result) -> str:
    o = r.offer
    pp = f' <span class="pp">{e(p.each(r))}/pp</span>' if trip.seats > 1 else ""
    bits = []
    if r.days is not None:
        bits.append(p.length(r))
    bits.append(f"sold by {p.SOURCES.get(o.source, o.source)}")
    notes = "".join(f'<p class="warn">⚠ {e(w)}</p>' for w in r.warn)
    links = " · ".join(x for x in (_link(o.link, "Booking page"), _link(o.home_link, "Booking page, flight home")) if x)
    return (f'<div class="card"><span class="price">{e(p.total(r))}</span>{pp}'
            + (f' <span class="soft">{e(" · ".join(r.good))}</span>' if r.good else "")
            + _leg("Out", o.out) + (_leg("Home", o.home) if o.home else "")
            + f'<p class="soft">{e(" · ".join(bits))}</p>{notes}<p>{links}</p></div>')


def to_html(trip: Trip, chosen: Result, results: list[Result], why: list[str], backup: Result | None = None,
            backup_when: str = "", watch: list[str] | None = None) -> bytes:
    o = chosen.offer
    title = f"{p.geo.city(o.out.start)} to {p.geo.city(o.out.end)}, {o.out.depart:%b} {o.out.depart.day}"
    steps = "".join(
        f'<div class="day"><b>{e(d)}</b><div>' + "".join(
            f'<div class="step"><span class="soft">{e(s.when)}</span><span>{e(s.title)}'
            + (f'<br><span class="soft">{e(s.detail)}</span>' if s.detail else "") + "</span></div>" for s in items)
        + "</div></div>" for d, items in p.timeline(trip, chosen))
    checks = "".join(f"<li>{e(x)}</li>" for x in [*(watch or []), *p.to_check(trip, chosen)])
    others = [r for r in results if r.id != chosen.id][:25]
    html = f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)}</title><style>{STYLE}</style><main>
<h1>{e(title)}</h1><p class="soft">{e(" · ".join(p.summary(trip)))}</p>
<h2>The trip</h2>{card(trip, chosen)}<ul>{"".join(f"<li>{e(x)}</li>" for x in why)}</ul>
<h2>Day by day</h2>{steps}
<h2>Before you book</h2><ul>{checks}</ul>
{f"<h2>Backup</h2><p>{e(backup_when)}</p>{card(trip, backup)}" if backup else ""}
{f"<h2>Other trips that fit</h2>{''.join(card(trip, r) for r in others)}" if others else ""}
<p class="soft">Made {datetime.now():%b} {datetime.now().day}, {datetime.now():%Y}. Times are local to each airport. Prices were
correct when searched and can change at any time.</p></main></html>"""
    return html.encode("utf-8")
