from datetime import datetime, timedelta
from icalendar import Calendar
from utils.ics import concert_event
from utils.time import local_datetime
import re
from zoneinfo import ZoneInfo

UTC_TZ = ZoneInfo("UTC")
DEFAULT_TZ = "America/Toronto"
DEFAULT_TIME = "19:00"


def build_event_manual(events):
  cal = Calendar()
  now = datetime.now(UTC_TZ)
  for ev in events:
    try:
      title, day = str(ev["title"]), str(ev["date"])[:10]
      time_str = ev.get("time", DEFAULT_TIME)
      if isinstance(time_str, int):
        # YAML reads an unquoted 19:00 as minutes (1140)
        time_str = f"{time_str // 60}:{time_str % 60:02d}"
      hour, minute = map(int, str(time_str).split(":"))
      local_dt = local_datetime(
          day,
          hour,
          minute,
          ZoneInfo(ev.get("timezone", DEFAULT_TZ)),
      )
    except Exception as e:
      print(f"⚠️ manual: skipped {ev!r} ({type(e).__name__}: {e})")
      continue

    utc_dt = local_dt.astimezone(UTC_TZ)
    duration = timedelta(hours=float(ev.get("hours", 3)))
    utc_end = utc_dt + duration
    if utc_end < now:
      continue  # event is over: it leaves the calendar on its own

    slug = re.sub(r"\W+", "", title.lower())
    vevent = concert_event(
        f"manual{slug}{day.replace('-', '')}",
        utc_dt,
        title,
        str(ev.get("venue", "")),
        end=utc_end,
        ticket_url=ev.get("url"),
        artists=title,
    )
    cal.add_component(vevent)
  return cal
