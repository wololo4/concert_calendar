
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
from icalendar import Calendar
from urllib.parse import urljoin
from utils.ics import ICSEventBuilder
from zoneinfo import ZoneInfo
import html
import json
import re

REGINA_TZ = ZoneInfo("America/Regina")
UTC_TZ = ZoneInfo("UTC")

BASE_URL = "https://theexchangelive.ca"
DURATION = timedelta(hours=3)

# The site's own date format: "2027-02-09CST19:00"
SITE_DATE_RE = re.compile(
    r"(\d{4}-\d{2}-\d{2})T?(?:CST|CDT)(\d{1,2}:\d{2})",
    re.I
)


def parse_event_date(text):
    text = text.strip()
    if m := SITE_DATE_RE.fullmatch(text):
        dt = datetime.strptime(f"{m[1]} {m[2]}", "%Y-%m-%d %H:%M")
    else:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=REGINA_TZ)


def clean_title(title):
    return html.unescape(str(title)).replace("\\", "").strip().rstrip(",")


def normalize_name(name):
    """Normalize names for exact comparison."""
    return re.sub(r"[\W_]+", "", clean_title(name).casefold())


def _events(data):
    """Every Event (or MusicEvent, ...) object of a JSON-LD document."""
    if isinstance(data, list):
        for item in data:
            yield from _events(item)
    elif isinstance(data, dict):
        kinds = data.get("@type", [])
        kinds = [kinds] if isinstance(kinds, str) else kinds
        if any(str(k).endswith("Event") for k in kinds):
            yield data
        yield from _events(data.get("@graph", []))


def _performers(event):
    people = event.get("performer") or []
    if isinstance(people, (dict, str)):
        people = [people]

    return [
        clean_title(p["name"] if isinstance(p, dict) else p)
        for p in people
        if (isinstance(p, dict) and p.get("name"))
        or isinstance(p, str)
    ]


def _headliner(title):
    """Extract the headliner from the beginning of an event title."""
    title = clean_title(title)

    # Remove album names appearing in quotation marks.
    title = re.split(r"\s+['\"“‘]", title, maxsplit=1)[0]

    # Remove common supporting-act and tour descriptors.
    title = re.split(
        r"\s+(?:w/|with)\s+|"
        r"\s+-\s+|"
        r"\s+\+\s+|"
        r",|"
        r"\s+\d+(?:st|nd|rd|th)\s+anniversary\b|"
        r"\s+tour\b",
        title,
        maxsplit=1,
        flags=re.I
    )[0]

    return title.strip()


def parse_theexchangelive_html(html_content, artists):
    soup = BeautifulSoup(html_content, "html.parser")

    followed = {
        normalize_name(artist)
        for artist in artists
        if normalize_name(artist)
    }

    events, seen = [], set()

    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or script.get_text())
        except (json.JSONDecodeError, TypeError):
            continue

        for event in _events(data):
            title = clean_title(event.get("name", ""))

            if not title:
                continue

            performers = _performers(event)
            headliner = _headliner(title)

            # Match complete performer names or the extracted headliner.
            # Never match a followed artist as a substring of another band.
            matched = (
                normalize_name(headliner) in followed
                or any(normalize_name(p) in followed for p in performers)
            )

            if not matched:
                continue

            start, url = event.get("startDate"), event.get("url")

            if not start or not url:
                print(f"⚠️ The Exchange: skipped '{title}' (date or URL missing)")
                continue

            url = urljoin(BASE_URL, url)

            if (url, start) in seen:
                continue
            seen.add((url, start))

            place = event.get("location") or {}
            if isinstance(place, list):
                place = place[0] if place else {}
            name = place.get("name") if isinstance(place, dict) else None

            events.append({
                "title": title,
                "date_str": start,
                "url": url,
                "venue": f"{name or 'The Exchange'}, Regina, SK",
            })

    return events


def build_event_theexchangelive(events):
    cal = Calendar()
    for ev in events:
        try:
            utc_dt = parse_event_date(ev["date_str"]).astimezone(UTC_TZ)
        except Exception as e:
            print(f"⚠️ The Exchange: skipped '{ev['title']}' ({e})")
            continue

        slug = ev["url"].rstrip("/").split("/")[-1]
        vevent = (
            ICSEventBuilder()
            .uid(f"theexchangelive-{slug}-{utc_dt:%Y%m%d}")
            .start(utc_dt)
            .end(utc_dt + DURATION)
            .summary(f"🎵 | {ev['title']}")
            .location(ev["venue"])
            .description(f"Tickets: {ev['url']}\nArtists: {ev['title']}")
            .build()
        )
        cal.add_component(vevent)
    return cal
