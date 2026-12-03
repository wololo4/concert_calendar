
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

FIREBASE_HOST = "firebaseio.com/.ws"

SHOWS_PATH_RE = re.compile(
    r"^application-end-user/([^/]+)/shows(?:/(.*))?$"
)

UTC_TZ = timezone.utc


def _strip_accents(value):
    value = unicodedata.normalize("NFKD", str(value))
    return "".join(
        char for char in value
        if not unicodedata.combining(char)
    )


def _normalize(value):
    return _strip_accents(str(value).lower()).strip()


def _build_artist_pattern(artists):
    names = sorted(
        {
            _normalize(artist)
            for artist in artists
            if artist and len(_normalize(artist)) > 2
        },
        key=len,
        reverse=True,
    )

    if not names:
        return None

    alternatives = "|".join(re.escape(name) for name in names)

    return re.compile(
        rf"(?<!\w)(?:{alternatives})(?!\w)"
    )


def _merge_path(target, path, data):
    """
    Merge a Firebase update into the local shows dictionary.

    Firebase can send the complete shows node or updates to
    individual paths underneath it.
    """
    parts = [part for part in path.split("/") if part]

    if not parts:
        if isinstance(data, dict):
            target.update(data)
        return

    node = target

    for part in parts[:-1]:
        child = node.setdefault(part, {})

        if not isinstance(child, dict):
            return

        node = child

    key = parts[-1]

    if data is None:
        node.pop(key, None)
    elif isinstance(data, dict) and isinstance(node.get(key), dict):
        node[key].update(data)
    else:
        node[key] = data


async def _fetch_tuxedobillet_data_async(url):
    shows_data = {}
    found = asyncio.Event()

    channel_id = None
    websocket_seen = False
    matching_path_seen = False

    def handle_websocket(ws):
        nonlocal websocket_seen

        if FIREBASE_HOST not in ws.url:
            return

        websocket_seen = True
        print(f"Tuxedo WebSocket opened: {ws.url}")

        def handle_frame(payload):
            nonlocal channel_id, matching_path_seen

            if isinstance(payload, bytes):
                try:
                    payload = payload.decode("utf-8")
                except UnicodeDecodeError:
                    return

            try:
                message = json.loads(payload)
            except (TypeError, json.JSONDecodeError):
                return

            if not isinstance(message, dict):
                return

            if message.get("t") != "d":
                return

            body = message.get("d")

            if not isinstance(body, dict):
                return

            update = body.get("b")

            if not isinstance(update, dict):
                return

            path = update.get("p", "")
            data = update.get("d")

            if not isinstance(path, str):
                return

            path = path.strip("/")

            match = SHOWS_PATH_RE.match(path)

            if not match:
                return

            current_channel, relative_path = match.groups()

            if channel_id is None:
                channel_id = current_channel
            elif current_channel != channel_id:
                return

            matching_path_seen = True

            print(
                f"Tuxedo Firebase data: "
                f"path={path!r}, action={body.get('a')!r}"
            )

            if data is None:
                return

            _merge_path(
                shows_data,
                relative_path or "",
                data,
            )

            if shows_data:
                found.set()

        def debug_frame(payload):
            if isinstance(payload, bytes):
                payload = payload.decode("utf-8", errors="replace")
        
            print(f"TUXEDO RAW FRAME: {str(payload)[:3000]}")
            handle_frame(payload)
        
        ws.on("framereceived", debug_frame)

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            headless=True
        )

        page = await browser.new_page()

        page.on("websocket", handle_websocket)

        try:
            print(f"Tuxedo Billet: opening {url}")

            await page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=45000,
            )
            print(f"Tuxedo page URL: {page.url}")

            try:
                await asyncio.wait_for(
                    found.wait(),
                    timeout=60,
                )
            except asyncio.TimeoutError as exc:
                if not websocket_seen:
                    reason = "No Firebase WebSocket was opened."
                elif not matching_path_seen:
                    reason = (
                        "Firebase WebSocket opened, but no matching "
                        "application-end-user/.../shows path was received."
                    )
                else:
                    reason = (
                        "Firebase shows path was detected, but no "
                        "show data was received."
                    )

                raise RuntimeError(
                    f"Timed out waiting for Tuxedo Billet shows. "
                    f"{reason} Channel: {channel_id or 'unknown'}"
                ) from exc

            # Allow additional Firebase updates to arrive.
            await asyncio.sleep(3)

        finally:
            await browser.close()

    if not shows_data:
        raise RuntimeError(
            "Firebase connection completed without returning shows."
        )

    print(
        f"Tuxedo Billet: received {len(shows_data)} shows "
        f"from channel {channel_id}"
    )

    return shows_data


def fetch_tuxedobillet_data(url):
    return asyncio.run(
        _fetch_tuxedobillet_data_async(url)
    )


def parse_tuxedobillet_data(
    shows_data,
    artists,
    venue,
    base_url,
):
    pattern = _build_artist_pattern(artists)

    parsed_events = []

    for firebase_id, show in shows_data.items():
        if not isinstance(show, dict):
            continue

        title = str(show.get("title") or "").strip()

        if not title:
            continue

        subtitles = show.get("subTitles", "")

        if isinstance(subtitles, dict):
            subtitles = " ".join(
                str(value)
                for value in subtitles.values()
            )
        elif isinstance(subtitles, list):
            subtitles = " ".join(
                str(value)
                for value in subtitles
            )

        searchable_text = _normalize(
            f"{title} {subtitles}"
        )

        if pattern and not pattern.search(searchable_text):
            continue

        performances = show.get("events", {})

        if not isinstance(performances, dict):
            continue

        show_id = str(
            show.get("id") or firebase_id
        )

        show_url = show.get("url")

        ticket_url = (
            urljoin(base_url, str(show_url))
            if show_url
            else base_url
        )

        for event_id, timestamp in performances.items():
            try:
                start = datetime.fromtimestamp(
                    int(timestamp) / 1000,
                    tz=UTC_TZ,
                )
            except (TypeError, ValueError, OverflowError):
                print(
                    f"Tuxedo Billet: invalid timestamp "
                    f"for {title}: {timestamp!r}"
                )
                continue

            parsed_events.append({
                "title": title,
                "start": start,
                "show_id": show_id,
                "event_id": str(event_id),
                "producer": str(
                    show.get("producerName") or ""
                ),
                "url": ticket_url,
                "venue": venue,
            })

    print(
        f"Tuxedo Billet: matched "
        f"{len(parsed_events)} performances"
    )

    return parsed_events


def build_event_tuxedobillet(events):
    cal = Calendar()

    for event in events:
        start = event["start"].astimezone(UTC_TZ)
        end = start + timedelta(hours=3)

        description = f"Tickets: {event['url']}"

        if event.get("producer"):
            description += (
                f"\nProducer: {event['producer']}"
            )

        vevent = (
            ICSEventBuilder()
            .uid(
                f"tuxedobillet-{event['show_id']}-"
                f"{event['event_id']}"
            )
            .start(start)
            .end(end)
            .summary(f"🎵 | {event['title']}")
            .location(event["venue"])
            .description(description)
            .build()
        )

        cal.add_component(vevent)

    return cal
