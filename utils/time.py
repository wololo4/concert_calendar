from datetime import date, datetime, time
from zoneinfo import ZoneInfo

UTC = ZoneInfo("UTC")
TORONTO = ZoneInfo("America/Toronto")

CANADA_TIMEZONES = {
    "BC": ZoneInfo("America/Vancouver"),
    "AB": ZoneInfo("America/Edmonton"),
    "SK": ZoneInfo("America/Regina"),
    "MB": ZoneInfo("America/Winnipeg"),
    "ON": TORONTO,
    "QC": TORONTO,
    "NB": ZoneInfo("America/Halifax"),
    "NS": ZoneInfo("America/Halifax"),
    "PE": ZoneInfo("America/Halifax"),
    "NL": ZoneInfo("America/St_Johns"),
}


def local_datetime(day, hour=19, minute=0, timezone=TORONTO):
    if isinstance(day, str):
        day = date.fromisoformat(day[:10])
    if isinstance(day, datetime):
        day = day.date()
    return datetime.combine(day, time(hour, minute), tzinfo=timezone)


def to_utc(value):
    if value.tzinfo is None:
        value = value.replace(tzinfo=TORONTO)
    return value.astimezone(UTC)
