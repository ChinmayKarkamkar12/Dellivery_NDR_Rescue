"""Re-attempt date rules: today to 3 days ahead in IST, never a Sunday."""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.tms.errors import InvalidReattemptDate

IST = ZoneInfo("Asia/Kolkata")
MAX_DAYS_AHEAD = 3
_SUNDAY = 6


def allowed_reattempt_dates(now: datetime) -> list[date]:
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    today = now.astimezone(IST).date()
    days = (today + timedelta(days=offset) for offset in range(MAX_DAYS_AHEAD + 1))
    return [day for day in days if day.weekday() != _SUNDAY]


def check_reattempt_date(day: date, now: datetime) -> None:
    if day not in allowed_reattempt_dates(now):
        raise InvalidReattemptDate(f"{day} is not an allowed re-attempt date")
