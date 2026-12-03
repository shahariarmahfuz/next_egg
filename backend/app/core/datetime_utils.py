from datetime import date, datetime, time, timedelta, timezone
from typing import Dict, Optional, Tuple
import zoneinfo

from app.exceptions.custom import BadRequestException

FALLBACK_TZ = "Asia/Dhaka"


def get_business_tz(tz_str: Optional[str] = None) -> zoneinfo.ZoneInfo:
    """
    Returns ZoneInfo for the given timezone string.
    If tz_str is None, empty, 'UTC' (unconfigured default), or invalid,
    falls back to 'Asia/Dhaka'.
    """
    if tz_str and tz_str != "UTC":
        try:
            return zoneinfo.ZoneInfo(tz_str)
        except Exception:
            pass
    return zoneinfo.ZoneInfo(FALLBACK_TZ)


def normalize_date_range(
    start_date: Optional[datetime],
    end_date: Optional[datetime],
    tz_str: str = FALLBACK_TZ,
    default_to_today: bool = False,
) -> Tuple[Optional[datetime], Optional[datetime]]:
    """
    Normalizes start_date and end_date based on the business timezone:
    - If both are None and default_to_today is True (e.g., Dashboard metrics):
      Computes [today 00:00:00.000000, today 23:59:59.999999] in business timezone,
      and converts the range to UTC.
    - If both are None and default_to_today is False:
      Returns (None, None) (unfiltered).
    - If start_date is provided:
      Localizes to business timezone (if naive) and converts to UTC.
    - If end_date is provided:
      If time is midnight 00:00:00 (i.e. date-only parameter like '2026-09-20'),
      expands to 23:59:59.999999 in business timezone so the entire end date is inclusive,
      then converts to UTC.
    """
    tz = get_business_tz(tz_str)

    now_tz = datetime.now(tz)

    if start_date is None and end_date is None:
        if default_to_today:
            start_tz = datetime(now_tz.year, now_tz.month, now_tz.day, 0, 0, 0, 0, tzinfo=tz)
            end_tz = datetime(now_tz.year, now_tz.month, now_tz.day, 23, 59, 59, 999999, tzinfo=tz)
            return start_tz.astimezone(timezone.utc), end_tz.astimezone(timezone.utc)
        return None, None

    start_utc = None
    if start_date is not None:
        if start_date.tzinfo is None:
            start_tz = start_date.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=tz)
        else:
            start_in_tz = start_date.astimezone(tz)
            if start_date.hour == 0 and start_date.minute == 0 and start_date.second == 0 and start_date.microsecond == 0:
                start_tz = datetime(start_date.year, start_date.month, start_date.day, 0, 0, 0, 0, tzinfo=tz)
            elif start_in_tz.hour == 0 and start_in_tz.minute == 0 and start_in_tz.second == 0 and start_in_tz.microsecond == 0:
                start_tz = start_in_tz
            else:
                start_tz = start_in_tz
        start_utc = start_tz.astimezone(timezone.utc)

    end_utc = None
    if end_date is not None:
        if end_date.tzinfo is None:
            end_tz = end_date.replace(hour=23, minute=59, second=59, microsecond=999999, tzinfo=tz)
        else:
            end_in_tz = end_date.astimezone(tz)
            if end_in_tz.hour == 0 and end_in_tz.minute == 0 and end_in_tz.second == 0 and end_in_tz.microsecond == 0:
                end_tz = end_in_tz.replace(hour=23, minute=59, second=59, microsecond=999999)
            elif end_date.hour == 0 and end_date.minute == 0 and end_date.second == 0 and end_date.microsecond == 0:
                end_tz = datetime(end_date.year, end_date.month, end_date.day, 23, 59, 59, 999999, tzinfo=tz)
            else:
                end_tz = end_in_tz
        end_utc = end_tz.astimezone(timezone.utc)

    return start_utc, end_utc


def get_preset_date_ranges(tz_str: Optional[str] = None) -> Dict[str, Tuple[datetime, datetime]]:
    """
    Returns UTC start and end bounds for standard presets ('today', 'yesterday',
    'this_week', 'this_month', 'this_year') computed strictly in the business timezone.
    """
    tz = get_business_tz(tz_str)
    now_tz = datetime.now(tz)
    today_d = now_tz.date()

    today_start_tz = datetime(today_d.year, today_d.month, today_d.day, 0, 0, 0, 0, tzinfo=tz)
    today_end_tz = datetime(today_d.year, today_d.month, today_d.day, 23, 59, 59, 999999, tzinfo=tz)

    yesterday_d = today_d - timedelta(days=1)
    yesterday_start_tz = datetime(yesterday_d.year, yesterday_d.month, yesterday_d.day, 0, 0, 0, 0, tzinfo=tz)
    yesterday_end_tz = datetime(yesterday_d.year, yesterday_d.month, yesterday_d.day, 23, 59, 59, 999999, tzinfo=tz)

    week_start_d = today_d - timedelta(days=now_tz.weekday())
    week_start_tz = datetime(week_start_d.year, week_start_d.month, week_start_d.day, 0, 0, 0, 0, tzinfo=tz)

    month_start_tz = datetime(today_d.year, today_d.month, 1, 0, 0, 0, 0, tzinfo=tz)
    year_start_tz = datetime(today_d.year, 1, 1, 0, 0, 0, 0, tzinfo=tz)

    return {
        "today": (today_start_tz.astimezone(timezone.utc), today_end_tz.astimezone(timezone.utc)),
        "yesterday": (yesterday_start_tz.astimezone(timezone.utc), yesterday_end_tz.astimezone(timezone.utc)),
        "this_week": (week_start_tz.astimezone(timezone.utc), today_end_tz.astimezone(timezone.utc)),
        "this_month": (month_start_tz.astimezone(timezone.utc), today_end_tz.astimezone(timezone.utc)),
        "this_year": (year_start_tz.astimezone(timezone.utc), today_end_tz.astimezone(timezone.utc)),
    }


def resolve_calendar_date_bounds(
    tz_str: Optional[str],
    date_str: Optional[str] = None,
) -> Tuple[str, datetime, datetime, datetime]:
    """
    Resolve a single business calendar day ('today', 'yesterday', 'YYYY-MM-DD', or ISO timestamp)
    into `(target_date_str, day_start_utc, day_end_utc, tx_dt_utc)`.
    """
    tz = get_business_tz(tz_str)
    now_tz = datetime.now(tz)
    today_d = now_tz.date()

    raw = (date_str or "").strip()
    if not raw or raw.lower() == "today":
        target_d = today_d
    elif raw.lower() == "yesterday":
        target_d = today_d - timedelta(days=1)
    elif len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
        try:
            target_d = date.fromisoformat(raw)
        except ValueError as exc:
            raise BadRequestException(f"Invalid date '{date_str}'. Expected YYYY-MM-DD.") from exc
    else:
        try:
            parsed_dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            target_d = parsed_dt.astimezone(tz).date() if parsed_dt.tzinfo is not None else parsed_dt.date()
        except ValueError as exc:
            raise BadRequestException(f"Invalid date '{date_str}'. Expected YYYY-MM-DD.") from exc

    day_start_utc = datetime.combine(target_d, time.min, tzinfo=tz).astimezone(timezone.utc)
    day_end_utc = datetime.combine(target_d, time.max, tzinfo=tz).astimezone(timezone.utc)
    if target_d == today_d:
        tx_dt = now_tz.astimezone(timezone.utc)
    else:
        tx_dt = datetime(target_d.year, target_d.month, target_d.day, 12, 0, 0, tzinfo=tz).astimezone(timezone.utc)

    return target_d.strftime("%Y-%m-%d"), day_start_utc, day_end_utc, tx_dt
