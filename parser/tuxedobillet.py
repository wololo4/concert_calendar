
import asyncio
import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

from playwright.async_api import async_playwright

from icalendar import Calendar
from utils.ics import ICSEventBuilder

TUXEDOBILLET_VENUES = {
    "palaismontcalm-pmmm": "Palais Montcalm",
}

UTC_TZ = timezone.utc

SHOWS_PATH_RE = re.compile(
    r"^application-end-user/([^/]+)/shows(?:/(.*))?$"
)


def _strip_accents(s):
    s = unicodedata.normalize("NFKD", str(s))
    return "".join(c for c in s if not unicodedata.combining(c))


def _norm(s):
    return _strip_accents(str(s).lower())


def _build_artist_pattern(artists):
    names = sorted(
        {_norm(a.strip()) for a in artists if len(a.strip()) > 2},
        key=len,
        reverse=True,
    )

    if not names:
        return None

    return re.compile(
        r"\b(?:" + "|".join(re.escape(a) for a in names) + r")\b"
    )


def _merge_path(target, path, data):
    """Merge a Firebase put into the shows dictionary."""
    parts = [p for p in path.split("/") if p]

    if not parts:
        if isinstance(data, dict):
            target.update(data)
        return

    node = target

    for part in parts[:-1]:
        node = node.setdefault(part, {})
        if not isinstance(node, dict):
            return

    key = parts[-1]

    if isinstance(data, dict) and isinstance(node.get(key), dict):
        node[key].update(data)
    else:
        node[key] = data


async def _fetch_tuxedobillet_data_async(url):
    shows_data = {}
    found = asyncio.Event()
    channel_id = None

    def handle_websocket(ws):
        if "firebaseio.com/.ws" not in ws.url:
            return

        def handle_frame(payload):
            nonlocal channel_id

            if isinstance(payload, bytes):
                try:
                    payload = payload.decode("utf-8")
                except UnicodeDecodeError:
                    return

            try:
                message = json.loads(payload)
            except (TypeError, json.JSONDecodeError):
                return

            if not isinstance(message, dict) or message.get("t") != "d":
                return

            body = message.get("d", {})
            if not isinstance(body, dict):
                return

            update = body.get("b", {})
            if not isinstance(update, dict):
                return

            path = update.get("p", "")
            data = update.get("d")

            if not isinstance(path, str):
                return

            match = SHOWS_PATH_RE.match(path.strip("/"))
            if not match:
                return

            current_channel, relative_path = match.groups()

            # Ignore any unexpected second channel.
            if channel_id is None:
                channel_id = current_channel
            elif current_channel != channel_id:
                return

            if data is None:
                return

            _merge_path(shows_data, relative_path or "", data)

            if shows_data:
                found.set()

        ws.on("framereceived", handle_frame)

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()
        page.on("websocket", handle_websocket)

        try:
            await page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=30000,
            )

            await asyncio.wait_for(found.wait(), timeout=60)

            # Allow additional Firebase updates to arrive.
            await asyncio.sleep(2)

        finally:
            await browser.close()

    if not shows_data:
        raise RuntimeError("No Tuxedo Billet shows received from Firebase")

    print(
        f"Tuxedo Billet: received {len(shows_data)} shows "
        f"from channel {channel_id}"
    )

    return shows_data


def fetch_tuxedobillet_data(url):
    """Synchronous wrapper for the existing threaded feed architecture."""
    return asyncio.run(_fetch_tuxedobillet_data_async(url))


def parse_tuxedobillet_data(shows_data, artists, venue, base_url):
    pattern = _build_artist_pattern(artists)
    events = []

    for firebase_id, show in shows_data.items():
        if not isinstance(show, dict):
            continue

        title = str(show.get("title") or "").strip()
        if not title:
            continue

        # Include subtitles in the matching text where available.
        subtitles = show.get("subTitles", "")
        if isinstance(subtitles, dict):
            subtitles = " ".join(str(v) for v in subtitles.values())
        elif isinstance(subtitles, list):
            subtitles = " ".join(str(v) for v in subtitles)

        searchable_title = f"{title} {subtitles}"

        if pattern and not pattern.search(_norm(searchable_title)):
            continue

        performances = show.get("events", {})
        if not isinstance(performances, dict):
            continue

        show_id = str(show.get("id") or firebase_id)

        show_url = show.get("url")
        if show_url:
            ticket_url = urljoin(base_url, str(show_url))
        else:
            ticket_url = base_url

        for event_id, timestamp in performances.items():
            try:
                start = datetime.fromtimestamp(
                    int(timestamp) / 1000,
                    tz=UTC_TZ,
                )
            except (TypeError, ValueError, OverflowError, OSError):
                print(
                    f"⚠️ Tuxedo Billet: skipped '{title}' "
                    f"(invalid timestamp for {event_id})"
                )
                continue

            events.append({
                "title": title,
                "start": start,
                "show_id": show_id,
                "event_id": str(event_id),
                "producer": show.get("producerName", ""),
                "url": ticket_url,
                "venue": venue,
            })

    print(f"Tuxedo Billet: matched {len(events)} performances")
    return events


def build_event_tuxedobillet(events):
    cal = Calendar()

    for ev in events:
        start = ev["start"].astimezone(UTC_TZ)

        desc = f"Tickets: {ev['url']}"

        if ev.get("producer"):
            desc += f"\nProducer: {ev['producer']}"

        vevent = (
            ICSEventBuilder()
            .uid(
                f"tuxedobillet-{ev['show_id']}-{ev['event_id']}"
            )
            .start(start)
            .end(start + timedelta(hours=3))
            .summary(f"🎵 | {ev['title']}")
            .location(ev["venue"])
            .description(desc)
            .build()
        )

        cal.add_component(vevent)

    return cal
