
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
from icalendar import Calendar
from utils.ics import ICSEventBuilder
from utils.match import build_pattern, matches
from zoneinfo import ZoneInfo
from urllib.parse import urljoin
import json
import re
import html


REGINA_TZ = ZoneInfo("America/Regina")
UTC_TZ = ZoneInfo("UTC")

BASE_URL = "https://theexchangelive.ca"
DEFAULT_DURATION = 3

EXCLUDED_ARTISTS = [
    "elder colossus",
]


def parse_event_date(date_str):
    """
    Handles website format:
    2027-02-09CST19:00
    2027-02-11CST18:30
    """

    match = re.fullmatch(
        r"(\d{4}-\d{2}-\d{2})(?:T)?(?:CST|CDT)(\d{1,2}:\d{2})",
        date_str.strip(),
        re.I,
    )

    if match:
        date_part, time_part = match.groups()

        dt = datetime.strptime(
            f"{date_part} {time_part}",
            "%Y-%m-%d %H:%M",
        )

        return dt.replace(tzinfo=REGINA_TZ)

    # Also accept standard ISO 8601 dates
    dt = datetime.fromisoformat(
        date_str.replace("Z", "+00:00")
    )

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=REGINA_TZ)

    return dt


def clean_title(title):
    return (
        html.unescape(str(title))
        .replace("\\", "")
        .strip()
        .rstrip(",")
    )


def extract_events(data):
    """Extract Event objects from JSON-LD."""

    if isinstance(data, list):
        for item in data:
            yield from extract_events(item)

    elif isinstance(data, dict):
        event_type = data.get("@type", [])

        if isinstance(event_type, str):
            event_type = [event_type]

        if "Event" in event_type:
            yield data

        if "@graph" in data:
            yield from extract_events(data["@graph"])


def parse_theexchangelive_html(html_content, artists):
    soup = BeautifulSoup(html_content, "html.parser")
    pattern = build_pattern(artists)

    events = []
    seen_urls = set()

    for script in soup.find_all(
        "script", type="application/ld+json"
    ):
        raw_json = script.string or script.get_text()

        try:
            data = json.loads(raw_json)
        except (json.JSONDecodeError, TypeError):
            continue

        for event in extract_events(data):
            title = clean_title(event.get("name", ""))

            if not title or not matches(pattern, title):
                continue

            # Exclude unwanted band-name matches
            if any(
                re.search(
                    rf"\b{re.escape(band)}\b",
                    title,
                    re.I,
                )
                for band in EXCLUDED_ARTISTS
            ):
                continue

            start_date = event.get("startDate")
            url = event.get("url")

            if not start_date or not url:
                print(
                    f"⚠️ The Exchange: skipped '{title}' "
                    "(date or URL missing)"
                )
                continue

            url = urljoin(BASE_URL, url)

            if url in seen_urls:
                continue

            location = event.get("location") or {}

            if isinstance(location, list):
                location = location[0] if location else {}

            venue_name = (
                location.get("name", "The Exchange")
                if isinstance(location, dict)
                else "The Exchange"
            )

            events.append({
                "title": title,
                "date_str": start_date,
                "url": url,
                "venue": f"{venue_name}, Regina, SK",
            })

            seen_urls.add(url)

    return events


def build_event_theexchangelive(events):
    cal = Calendar()

    for ev in events:
        try:
            local_dt = parse_event_date(ev["date_str"])

            if local_dt.tzinfo is None:
                local_dt = local_dt.replace(tzinfo=REGINA_TZ)

            utc_dt = local_dt.astimezone(UTC_TZ)

        except Exception as e:
            print(
                f"⚠️ The Exchange: skipped "
                f"'{ev['title']}' ({e})"
            )
            continue

        title_uni = clean_title(ev["title"])

        desc = (
            f"Tickets: {ev['url']}\n"
            f"Artists: {title_uni}"
        )

        slug = ev["url"].rstrip("/").split("/")[-1]

        vevent = (
            ICSEventBuilder()
            .uid(f"theexchangelive{slug}")
            .start(utc_dt)
            .end(utc_dt + timedelta(hours=DEFAULT_DURATION))
            .summary(f"🎵 | {title_uni}")
            .location(ev["venue"])
            .description(desc)
            .build()
        )

        cal.add_component(vevent)

    return cal
