from bs4 import BeautifulSoup
from datetime import date, datetime, time, timedelta
from icalendar import Calendar
from utils.ics import ICSEventBuilder
from urllib.parse import urljoin, urlparse
import re
import unicodedata
from zoneinfo import ZoneInfo

UTC_TZ = ZoneInfo("UTC")
DEFAULT_TZ = ZoneInfo("America/Toronto")
DEFAULT_TIME = time(19, 0)  # the listing gives a day, never a time
MIN_NAME_LEN = 2  # so that a band like IQ can match

# "Hommage à Rush", "Tribute to ...": judged on the title only
SKIP_TRIBUTES = True
TRIBUTE = re.compile(r"\b(?:hommage|tribut|tribute)\b")

# the venue line only ends with a province code: "Théâtre St-Denis, Montréal, QC"
PROVINCE_TZ = {
    "BC": ZoneInfo("America/Vancouver"),
    "AB": ZoneInfo("America/Edmonton"),
    "SK": ZoneInfo("America/Regina"),
    "MB": ZoneInfo("America/Winnipeg"),
    "ON": ZoneInfo("America/Toronto"),
    "QC": ZoneInfo("America/Toronto"),
    "NB": ZoneInfo("America/Halifax"),
    "NS": ZoneInfo("America/Halifax"),
    "PE": ZoneInfo("America/Halifax"),
    "NL": ZoneInfo("America/St_Johns"),
}

# French and English, accents stripped
MONTHS = {
    name: number
    for number, names in enumerate(
        [
            "january janvier jan janv",
            "february fevrier feb fevr fev",
            "march mars mar",
            "april avril apr avr",
            "may mai",
            "june juin jun",
            "july juillet jul juil",
            "august aout aug",
            "september septembre sep sept",
            "october octobre oct",
            "november novembre nov",
            "december decembre dec",
        ],
        1,
    )
    for name in names.split()
}


def _norm(s):
  s = unicodedata.normalize("NFKD", str(s).lower().replace("’", "'"))
  return "".join(c for c in s if not unicodedata.combining(c)).strip()


def parse_date_any(text):
  """First day of a listing date, or None when it has no day, month and year.

  Reads "4 mars 2027", "Samedi, 27 Février 2027", "1er octobre 2027",
  "5 et 6 juin 2027", "7-9 mai 2027", "27 février au 14 mars, 2027" and the
  English "March 4, 2027". "Novembre et décembre 2026" or "2026-2027" have no
  day, so they give None.
  """
  text = str(text)
  years = re.findall(r"\b(20\d{2})\b", text)
  day = re.search(r"\b(\d{1,2})(?:er|st|nd|rd|th)?\b", text)
  month = next(
      (
          MONTHS[_norm(w)]
          for w in re.findall(r"[^\W\d_]+", text)
          if _norm(w) in MONTHS
      ),
      None,
  )
  if not (years and day and month):
    return None
  try:
    return date(int(years[-1]), month, int(day.group(1)))
  except ValueError:
    return None


def parse_ticketpro_html(html, artists, base_url="https://ww1.ticketpro.ca/"):
  soup = BeautifulSoup(html, "html.parser")
  titles = soup.select("h2.CTitle")
  if not titles:
    return []  # empty page, nothing to add

  names = sorted(
      {_norm(a) for a in artists if a and len(_norm(a)) >= MIN_NAME_LEN},
      key=len,
      reverse=True,
  )
  if not names:
    return []
  pattern = re.compile(
      r"(?<!\w)(?:" + "|".join(re.escape(n) for n in names) + r")(?!\w)"
  )

  events, seen = [], set()
  for h2 in titles:
    link = h2.find("a", href=True)
    found = re.search(r"event_id=(\d+)", link["href"]) if link else None
    if not found or found[1] in seen:
      continue
    seen.add(found[1])

    # "Title<br>4 mars 2027", with a subtitle in italics for some shows
    pieces = list(link.stripped_strings)
    if len(pieces) < 2:
      continue  # no date line: gift cards, passes, season tickets
    title = ", ".join(pieces[:-1])
    if SKIP_TRIBUTES and TRIBUTE.search(_norm(title)):
      continue
    if not pattern.search(_norm(title)):
      continue

    day = parse_date_any(pieces[-1])
    if day is None:
      print(
          f"⚠️ ticketpro: skipped '{title}' (unreadable date '{pieces[-1]}')"
      )
      continue

    place = h2.find_next("h3", class_="CEndroit")
    venue = place.get_text(" ", strip=True) if place else ""
    province = venue.rsplit(",", 1)[-1].strip() if "," in venue else ""

    events.append({
        "title": title,
        "date": day,
        "date_text": pieces[-1],
        "url": urljoin(base_url, f"event.php?event_id={found[1]}"),
        "venue": venue or "Unknown Venue",
        "province": province,
        "uid": f"ticketpro-{urlparse(base_url).hostname.split('.')[0]}-{found[1]}",
    })
  return events


def build_event_ticketpro(events):
  cal = Calendar()
  for ev in events:
    tz = PROVINCE_TZ.get(ev["province"], DEFAULT_TZ)
    utc_dt = datetime.combine(ev["date"], DEFAULT_TIME, tzinfo=tz).astimezone(
        UTC_TZ
    )

    vevent = (
        ICSEventBuilder()
        .uid(ev["uid"])
        .start(utc_dt)
        .end(utc_dt + timedelta(hours=3))
        .summary(f"🎵 | {ev['title']}")
        .location(ev["venue"])
        .description(
            f"Tickets: {ev['url']}\nArtists: {ev['title']}\n"
            f"Date on the site: {ev['date_text']}\n"
            f"Start time assumed {DEFAULT_TIME:%H:%M} (not listed on the page)."
        )
        .build()
    )
    cal.add_component(vevent)
  return cal
