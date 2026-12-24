"""Delivery calendar: today to 3 days ahead (IST), no Sundays, three slots."""

from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
SLOTS = ("morning", "afternoon", "evening")
WINDOW_DAYS = 3
SUNDAY = 6

# The brief does not define slot hours. These only decide when a same-day slot is
# already over and which slot a clock time like "6 baje" falls in.
SLOT_ENDS = {"morning": 12, "afternoon": 16, "evening": 20}


def slot_for_hour(hour: int) -> str:
    return next((slot for slot, end in SLOT_ENDS.items() if hour < end), "evening")


def is_open(day: date, slot: str, now: datetime) -> bool:
    today = now.astimezone(IST).date()
    if not today <= day <= today + timedelta(days=WINDOW_DAYS) or day.weekday() == SUNDAY:
        return False
    return day != today or now.astimezone(IST).hour < SLOT_ENDS[slot]


def open_slots(day: date, now: datetime) -> list[str]:
    return [slot for slot in SLOTS if is_open(day, slot, now)]


def open_days(slot: str, now: datetime) -> list[date]:
    today = now.astimezone(IST).date()
    days = (today + timedelta(days=n) for n in range(WINDOW_DAYS + 1))
    return [d for d in days if is_open(d, slot, now)]


def problem(day: date, slot: str, now: datetime) -> str | None:
    """Why this day cannot be booked, or None if it can."""
    if is_open(day, slot, now):
        return None
    today = now.astimezone(IST).date()
    if day > today + timedelta(days=WINDOW_DAYS):
        return "too_far"
    return "sunday" if day.weekday() == SUNDAY and day >= today else "past"


def nearest(day: date, slot: str, now: datetime, avoid: set[date] = frozenset()) -> date:
    """Closest bookable day for the slot. On a tie the later day wins."""
    days = open_days(slot, now)
    days = [d for d in days if d not in avoid] or days
    return min(days, key=lambda d: (abs((d - day).days), -d.toordinal()))


def suggest(
    now: datetime,
    failed_at: datetime | None = None,
    slot: str | None = None,
    avoid: set[date] = frozenset(),
) -> tuple[date, str]:
    """Default offer: the next bookable day, avoiding the time of day that just failed."""
    if not slot:
        failed = slot_for_hour(failed_at.astimezone(IST).hour) if failed_at else None
        slot = "evening" if failed == "morning" else "morning"
    today = now.astimezone(IST).date()
    days = [d for d in open_days(slot, now) if d != today]
    return next((d for d in days if d not in avoid), days[0]), slot
