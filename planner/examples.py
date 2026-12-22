"""Ready-made trips and messages, dated from today, so the form and the AI are easy to try."""
from __future__ import annotations

from datetime import date, timedelta

from .spec import Trip


def _month(today: date, ahead: int) -> str:
    return f"{date(today.year + (today.month - 1 + ahead) // 12, (today.month - 1 + ahead) % 12 + 1, 1):%B}"


def trips(today: date) -> dict[str, dict]:
    def day(n):
        return (today + timedelta(days=n)).isoformat()

    friday = today + timedelta(days=(4 - today.weekday()) % 7 + 28)
    return {
        "Umrah: into Jeddah, home from Madinah": dict(
            trip_type="open_jaw", origins=["ORD"], destinations=["JED"], return_from=["MED"], adults=2,
            depart_from=day(45), depart_to=day(50), stay_min=10, stay_max=11, max_stops=2, max_layover_hours=5,
            airlines_preferred=["SV", "TK"]),
        "Long weekend: leave Friday after work": dict(
            origins=["LAX"], destinations=["MEX"], depart_dates=[friday.isoformat(), (friday + timedelta(7)).isoformat()],
            late_start_dates=[friday.isoformat(), (friday + timedelta(7)).isoformat()], stay_mode="full_days", stay_min=1,
            stay_max=2, max_stops=0),
        "A week in Tokyo, home for work": dict(
            origins=["JFK", "EWR"], destinations=["HND", "NRT"], depart_from=day(60), depart_to=day(74), adults=2,
            stay_mode="full_days", stay_min=6, stay_max=7, max_stops=1, max_layover_hours=5, rank_by="value"),
    }


def trip(name: str, today: date) -> Trip:
    return Trip.from_dict(trips(today)[name])


def messages(today: date) -> list[str]:
    return [
        f"Umrah for 2 adults from Chicago in early {_month(today, 2)}, 10 to 11 days, layovers under 5 hours",
        f"Los Angeles to Mexico City for a weekend in {_month(today, 2)}, nonstop, leaving Friday after work",
        f"Cheapest week in Tokyo from New York in {_month(today, 3)} for 2, ideally direct",
    ]
