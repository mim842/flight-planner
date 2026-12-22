"""
Scores AI models on real trip requests. Not part of the normal tests, because it needs the internet.

    python tests/try_ai.py                     the two free models the app relies on (about 20 requests of your allowance)
    python tests/try_ai.py gemini YOUR_KEY     another AI from planner/guides.py
    python tests/try_ai.py local               your own AI server from the .env file
    python tests/try_ai.py local --all         the same, plus sentences that use every single setting
"""
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from planner import ai, keys                              # noqa: E402
from planner.guides import PROVIDERS, own_server          # noqa: E402
from planner.spec import Trip                             # noqa: E402

TODAY = date(2026, 12, 22)
UMRAH = Trip.from_dict(dict(
    trip_type="open_jaw", origins=["ORD"], destinations=["JED"], return_from=["MED"], adults=4, stay_min=9, stay_max=12,
    depart_from="2027-02-08", depart_to="2027-02-14", max_layover_hours=5, target_per_person=1400))
NEW_YORK = Trip.from_dict(dict(origins=["JFK"]))


def d(month, day, year=2027):
    return date(year, month, day)


# (name, what the person says, settings before, checks on the settings after)
CASES = [
    ("full days", "Looking for a trip from Denver to New Zealand, leaving any time after Feb 5. I have to be home by the morning of "
     "Feb 21, because work starts the next day. About 3 days there, 4 at the very most, and I mean 3 full days in the country. "
     "Cheapest tickets from the 5th onwards please, layovers of 6 hours at most, ideally direct. To Auckland.",
     Trip(), {
         "origins": lambda t: t.origins == ["DEN"], "destinations": lambda t: t.destinations == ["AKL"],
         "from Feb 5": lambda t: t.depart_from == d(2, 5), "to": lambda t: d(2, 13) <= t.depart_to <= d(2, 20),
         "full days": lambda t: t.stay_mode == "full_days" and (t.stay_min, t.stay_max) == (3, 4),
         "home by": lambda t: t.home_by and t.home_by.date() == d(2, 21) and 9 <= t.home_by.hour <= 12,
         "layover": lambda t: t.max_layover_hours == 6, "direct is a wish": lambda t: t.max_stops >= 1,
         "adults": lambda t: t.adults == 1}),
    ("umrah", "Umrah for 4 adults from Chicago, economy. Leave between Feb 8 and Feb 14 for 10-11 days. Layovers 5 hours max, up to "
     "2 stops, no separate tickets. Target $1400 per person, hoping for Saudia, Etihad or Royal Jordanian. I have Presidents' Day "
     "off (Feb 15).", Trip(), {
         "open jaw": lambda t: t.trip_type == "open_jaw" and t.destinations == ["JED"] and t.return_from == ["MED"],
         "origin": lambda t: "ORD" in t.origins, "adults": lambda t: t.adults == 4,
         "window": lambda t: (t.depart_from, t.depart_to) == (d(2, 8), d(2, 14)),
         "stay": lambda t: t.stay_mode == "days" and (t.stay_min, t.stay_max) == (10, 11),
         "layover and stops": lambda t: t.max_layover_hours == 5 and t.max_stops == 2,
         "one ticket": lambda t: not t.allow_self_transfer and not t.allow_two_tickets,
         "target": lambda t: t.target_per_person == 1400 and not t.max_per_person,
         "airlines": lambda t: set(t.airlines_preferred) == {"SV", "EY", "RJ"} and not t.airlines_only,
         "holiday": lambda t: d(2, 15) in t.holidays}),
    ("follow-up", "I can't be away March 1 to 5. And what about 12-14 days instead?", UMRAH, {
         "blackout": lambda t: t.blackouts == [[d(3, 1), d(3, 5)]], "stay": lambda t: (t.stay_min, t.stay_max) == (12, 14),
         "kept": lambda t: t.trip_type == "open_jaw" and t.adults == 4 and t.max_layover_hours == 5 and
         t.depart_from == d(2, 8)}),
    ("after work", "Nonstop only please, and I work on Friday the 12th so I can only leave after 5pm that day.", UMRAH, {
         "nonstop": lambda t: t.max_stops == 0, "late start": lambda t: t.late_start_dates == [d(2, 12)],
         "hour": lambda t: t.late_start_hour == 17, "other days free": lambda t: not t.depart_hours,
         "kept": lambda t: t.adults == 4}),
    ("new trip", "Never mind, let's do London from Boston instead. 2 adults and 2 kids (6 and 9), spring break March 13 to "
     "21, premium economy, 6000 dollars total at most.", UMRAH, {
         "reset": lambda t: t.trip_type == "round_trip" and not t.return_from and not t.max_layover_hours,
         "origin": lambda t: t.origins == ["BOS"], "London": lambda t: "LHR" in t.destinations,
         "people": lambda t: (t.adults, t.children) == (2, 2), "cabin": lambda t: t.cabin == "premium",
         "limit": lambda t: t.max_per_person == 1500,
         "dates": lambda t: (t.depart_dates or [t.depart_from])[0] in (d(3, 12), d(3, 13)) and
         ((t.home_by and t.home_by.date() in (d(3, 21), d(3, 22))) or t.return_latest in (d(3, 21), d(3, 22)) or
          t.stay_max in (7, 8, 9))}),
    ("date list", "What do 9 or 10 day trips cost if we leave on Feb 25, 26, 27 or 28, or on March 1, 2 or 3?", UMRAH, {
         "dates": lambda t: (t.depart_dates or [None])[0] == d(2, 25) and t.depart_dates[-1] == d(3, 3) or
         (not t.depart_dates and (t.depart_from, t.depart_to) == (d(2, 25), d(3, 3))),
         "stay": lambda t: (t.stay_min, t.stay_max) == (9, 10), "kept": lambda t: t.adults == 4}),
    ("one way", "One way to Nairobi on March 3rd, business class. Don't connect in Dubai, and land before noon.", NEW_YORK, {
         "one way": lambda t: t.one_way, "to": lambda t: t.destinations == ["NBO"], "from": lambda t: t.origins == ["JFK"],
         "date": lambda t: (t.depart_dates or [t.depart_from])[0] == d(3, 3), "cabin": lambda t: t.cabin == "business",
         "Dubai": lambda t: "DXB" in t.avoid_airports, "noon": lambda t: t.arrive_hours and t.arrive_hours[1] == 12 or
         t.arrive_by and (t.arrive_by.date(), t.arrive_by.hour) == (d(3, 3), 12)}),
    ("chat", "hey, what can you do?", UMRAH, {"nothing changed": lambda t: t == UMRAH}),
    ("vague", "I want to go somewhere warm for a week", NEW_YORK, {
         "didn't invent": lambda t: not t.depart_from or not t.destinations, "a week": lambda t: t.stay_max == 7,
         "asked": lambda t: t.asked}),
    ("no dates", "cheapest flight to Tokyo", NEW_YORK, {
         "Tokyo": lambda t: "HND" in t.destinations or "NRT" in t.destinations, "from": lambda t: t.origins == ["JFK"],
         "asked when": lambda t: t.asked}),
]


# Everyday sentences that together use every single setting: (what the person says, the settings that must come out).
LONDON = Trip.from_dict(dict(origins=["ORD"], destinations=["LHR"], depart_from="2027-03-01", depart_to="2027-03-10", stay_min=7,
                             stay_max=8))
EVERY_SETTING = [
    ("One way from Detroit or Atlanta to Rome, leaving between March 3 and March 12, first class, for 2 adults.",
     dict(trip_type="one_way", origins=["DTW", "ATL"], destinations=["FCO"], depart_from="2027-03-03", depart_to="2027-03-12",
          cabin="first", adults=2)),
    ("We fly into Jeddah and home from Madinah. I leave from Atlanta but want to land back in Detroit.",
     dict(trip_type="open_jaw", destinations=["JED"], return_from=["MED"], origins=["ATL"], return_to=["DTW"])),
    ("I can only leave on Fridays or Saturdays and must fly home on a Sunday.",
     dict(depart_weekdays=["Fri", "Sat"], return_weekdays=["Sun"])),
    ("I don't care how long the trip is, as long as I fly home any day from March 15 to March 22.",
     dict(stay_mode="return_window", return_earliest="2027-03-15", return_latest="2027-03-22")),
    ("There's a wedding there, so I must land by 10am on March 6. I can't fly home before March 8, and I have to be home by 8pm on "
     "March 14.", dict(arrive_by="2027-03-06T10:00", leave_after="2027-03-08T00:00", home_by="2027-03-14T20:00")),
    ("I can't be away April 2 to 5. On March 5 I can only leave after 6pm because of work.",
     dict(blackouts=[["2027-04-02", "2027-04-05"]], late_start_dates=["2027-03-05"], late_start_hour=18)),
    ("Leave home between 8am and 2pm and land there before 10pm. On the way back, take off after 9am and land at home before 11pm.",
     dict(depart_hours=[8, 14], arrive_hours=[0, 22], return_depart_hours=[9, 24], return_arrive_hours=[0, 23])),
    ("2 adults, 2 kids aged 5 and 8, a baby on my lap, and a one-year-old who needs a seat. One carry-on and two checked bags each.",
     dict(adults=2, children=2, infants_lap=1, infants_seat=1, carry_ons=1, checked_bags=2)),
    ("One stop at most, layovers between 1 and 4 hours, nothing overnight, and no journey longer than 16 hours each way.",
     dict(max_stops=1, min_layover_minutes=60, max_layover_hours=4, allow_overnight_layover=False, max_travel_hours=16)),
    ("Only show British Airways or Virgin Atlantic, and mark Virgin as the one I like.",
     dict(airlines_only=["BA", "VS"], airlines_preferred=["VS"])),
    ("Never Ryanair or Spirit, don't connect in Frankfurt, and no layovers in Russia.",
     dict(airlines_exclude=["FR", "NK"], avoid_airports=["FRA"], avoid_countries=["RU"])),
    ("Self-transfers and changing airports mid-trip are fine, but no pair of one-way tickets, and hide trips where part is in "
     "another cabin.", dict(allow_self_transfer=True, allow_airport_change=True, allow_two_tickets=False, hide_mixed_cabin=True)),
    ("Show prices in euros. I'm hoping for 600 each and won't pay more than 850 each.",
     dict(currency="EUR", target_per_person=600, max_per_person=850)),
    ("I work Sunday to Thursday, March 8 is already a day off for me, and I don't want to miss more than 4 work days.",
     dict(work_weekdays=["Sun", "Mon", "Tue", "Wed", "Thu"], holidays=["2027-03-08"], max_work_days=4)),
    ("I'd love to leave March 4 to 6, and 8 days away would be perfect, but other dates are OK too. Rank by best value: avoiding a "
     "stop is worth $120 to me and saving an hour $25.",
     dict(preferred_from="2027-03-04", preferred_to="2027-03-06", preferred_stay=8, rank_by="value", stop_cost=120, hour_cost=25)),
    ("Check at most 12 date combinations, use no more than 40 Google Flights searches, and follow up 2 flights per date.",
     dict(max_date_pairs=12, max_searches=40, outbounds_per_date=2)),
    ("9 to 16 days away, leaving only on March 2, 5 or 9.",
     dict(stay_mode="days", stay_min=9, stay_max=16, depart_dates=["2027-03-02", "2027-03-05", "2027-03-09"])),
]


def every_setting(provider, key, model):
    """One line per request, printed as soon as it's answered. Returns how many settings came out right."""
    good = most = 0
    for said, want in EVERY_SETTING:
        start, wanted = time.time(), Trip.from_dict(want)
        try:
            got = ai.ask(provider, key, [model], said, LONDON.copy(), [], [], TODAY).trip
        except ai.AIError as e:
            print(f"   ERROR {e}", flush=True)
            most += len(want)
            continue

        def same(name):
            a, b = getattr(got, name), getattr(wanted, name)
            return sorted(a) == sorted(b) if isinstance(a, list) and name not in ("depart_hours", "arrive_hours") else a == b
        wrong = {n: getattr(got, n) for n in want if not same(n)}
        good, most = good + len(want) - len(wrong), most + len(want)
        print(f"   {len(want) - len(wrong)}/{len(want)} in {time.time() - start:.0f}s  {said[:70]}" + (f"  WRONG {wrong}" if wrong else ""),
              flush=True)
    print(f"{good}/{most} settings right, {len({n for _, w in EVERY_SETTING for n in w})} different ones used", flush=True)


def one(provider, key, model, case):
    name, said, before, checks = case
    start = time.time()
    try:
        a = ai.ask(provider, key, [model], said, before.copy(), [], [], TODAY)
    except ai.AIError as e:
        return name, 0, len(checks), time.time() - start, [f"ERROR {e}"]
    a.trip.asked = bool(a.questions) or "?" in a.reply
    wrong = []
    for label, check in checks.items():
        try:
            good = check(a.trip)
        except (AttributeError, TypeError, IndexError):
            good = False
        if not good:
            wrong.append(label)
    if wrong:
        wrong.append(str({k: v for k, v in a.trip.to_dict(only_changed=True).items()})[:330])
    return name, len(checks) - len([w for w in wrong if not w.startswith("{")]), len(checks), time.time() - start, \
        wrong + a.problems


def score(provider, key, model):
    with ThreadPoolExecutor(1 if provider.local_only else 2) as pool:             # a home computer answers one at a time
        rows = list(pool.map(lambda c: one(provider, key, model, c), CASES))
    good, most = sum(r[1] for r in rows), sum(r[2] for r in rows)
    lines = [f"{good}/{most}  {model}  (average {sum(r[3] for r in rows) / len(rows):.1f}s, slowest "
             f"{max(r[3] for r in rows):.0f}s)"]
    lines += [f"      {name}: wrong {wrong}" for name, _, _, _, wrong in rows if wrong]
    return good, "\n".join(lines)


if __name__ == "__main__":
    everything = "--all" in sys.argv
    sys.argv = [a for a in sys.argv if a != "--all"]
    which = sys.argv[1] if len(sys.argv) > 1 else "kilo"
    provider = own_server(keys.read_env()) if which == "local" else PROVIDERS[which]
    if not provider:
        sys.exit("Set LOCAL_AI_URL in the .env file first (see README.md).")
    key = sys.argv[2] if len(sys.argv) > 2 else ""
    models = sys.argv[3:] or [provider.model] * bool(provider.model) or ai.list_models(provider, key)[:2 if provider.id == "kilo" else 1]
    with ThreadPoolExecutor(1 if provider.local_only else 4) as pool:
        for _, text in sorted(pool.map(lambda m: score(provider, key, m), models), reverse=True):
            print(text, flush=True)
    if everything:
        every_setting(provider, key, models[0])
