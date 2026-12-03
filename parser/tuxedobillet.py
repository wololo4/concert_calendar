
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
UTC_TZ = timezone.utc


def _normalize(value):
    value = unicodedata.normalize("NFKD", str(value).lower())
    return "".join(
        char for char in value
        if not unicodedata.combining(char)
    ).strip()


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

    alternatives = "|".join(
        re.escape(name) for name in names
    )

    return re.compile(
        rf"(?<!\w)(?:{alternatives})(?!\w)"
    )


def _get_shows_path(path):
    """
    Extract the channel ID and relative path from a Firebase path.

    Expected:
    application-end-user/{channel_id}/shows
    application-end-user/{channel_id}/shows/{show_id}
    """
    if not isinstance(path, str):
        return None

    parts = [part for part in path.strip("/").split("/") if part]

    try:
        index = parts.index("application-end-user")
    except ValueError:
        return None

    if len(parts) < index + 3:
        return None

    channel_id = parts[index + 1]

    if parts[index + 2] != "shows":
        return None

    relative_path = "/".join(parts[index + 3:])

    return channel_id, relative_path


def _merge_path(target, path, data, patch=False):
    """Apply a Firebase put or patch update to the local dictionary."""
    parts = [part for part in path.split("/") if part]

    if not parts:
        if isinstance(data, dict):
            if patch:
                target.update(data)
            else:
                target.clear()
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
    elif patch and isinstance(data, dict):
        existing = node.setdefault(key, {})

        if isinstance(existing, dict):
            existing.update(data)
        else:
            node[key] = data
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

        def handle_frame(payload):
            nonlocal channel_id, matching_path_seen

            if isinstance(payload, bytes):
                try:
                    payload = payload.decode("utf-8")
                except UnicodeDecodeError:
                    return

            if not isinstance(payload, str):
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

            path_info = _get_shows_path(update.get("p"))

            if path_info is None:
                return

            current_channel, relative_path = path_info

            if channel_id is None:
                channel_id = current_channel
            elif current_channel != channel_id:
                return

            matching_path_seen = True

            action = body.get("a", "d")

            _merge_path(
                shows_data,
                relative_path,
                update.get("d"),
                patch=(action == "m"),
            )

            if shows_data:
                found.set()

        ws.on("framereceived", handle_frame)

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            headless=True
        )

        page = await browser.new_page()
        page.on("websocket", handle_websocket)

        try:
            await page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=45000,
            )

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
                        "shows data path was received."
                    )
                else:
                    reason = (
                        "Firebase shows path was detected, "
                        "but no show data was received."
                    )

                raise RuntimeError(
                    f"Timed out waiting for Tuxedo Billet shows. "
                    f"{reason} Channel: {channel_id or 'unknown'}"
                ) from exc

            # Let any remaining Firebase updates arrive.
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
    # Uses the artists list loaded from concerts.yaml.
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
            subtitle_values = [
                value.get("title", "")
                if isinstance(value, dict)
                else str(value)
                for value in subtitles.values()
            ]
            subtitles = " ".join(subtitle_values)

        elif isinstance(subtitles, list):
            subtitle_values = [
                value.get("title", "")
                if isinstance(value, dict)
                else str(value)
                for value in subtitles
            ]
            subtitles = " ".join(subtitle_values)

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
