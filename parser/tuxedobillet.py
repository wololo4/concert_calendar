import html
import json
import os
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

from icalendar import Calendar

from utils.fetch import _new_page
from utils.ics import ICSEventBuilder

# Optional per-site override of the venue text, only if the site's own data is
# wrong. Normally empty: the venue is read from the site (see _venue_from_meta).
TUXEDOBILLET_VENUES = {}

FIREBASE_WS = "firebaseio.com/.ws"
UTC_TZ = timezone.utc
MIN_NAME_LEN = 2  # so that a band like IQ can match
# tribute shows ("Hommage à Rush à Québec"): judged on the title only, because
# subtitles of real shows can mention the word (The Musical Box, for example)
TRIBUTE = re.compile(r"\b(?:hommage|tribut|tribute)\b")
# "L'événement aura lieu à la Salle Jean-Michel Bergot." -> the hall
AURA_LIEU = re.compile(
    r"aura lieu\s+(?:à|au|aux|dans)\s+(?:la\s+|le\s+|les\s+|l['’]\s*)?(.+?)\s*(?:[.!]|$)",
    re.I,
)
SALLE = re.compile(r"\b(Salle\s+[^.!]+?)\s*(?:[.!]|$)")
TIMEOUT = 30  # seconds to wait for the shows to arrive
SETTLE = 1.0  # stop once no new frame came in for this long


def _normalize(value):
    value = unicodedata.normalize("NFKD", str(value).lower().replace("’", "'"))
    return "".join(c for c in value if not unicodedata.combining(c)).strip()


def _build_artist_pattern(artists):
    names = sorted(
        {_normalize(a) for a in artists if a and len(_normalize(a)) >= MIN_NAME_LEN},
        key=len,
        reverse=True,
    )
    if not names:
        return None
    return re.compile(
        r"(?<!\w)(?:" + "|".join(re.escape(n) for n in names) + r")(?!\w)"
    )


class _Frames:
    """Firebase sends big messages in pieces.

    A frame holding only a number N announces that the next N frames, put
    end to end, are one JSON message. Every other frame is a whole message.
    """

    def __init__(self):
        self.expected = 0
        self.parts = []

    def feed(self, payload):
        """The complete message text once it is available, else None."""
        if isinstance(payload, bytes):
            payload = payload.decode("utf-8", "replace")
        if self.expected:
            self.parts.append(payload)
            if len(self.parts) < self.expected:
                return None
            text = "".join(self.parts)
            self.parts, self.expected = [], 0
            return text
        if len(payload) <= 6 and payload.isdigit():
            self.expected = int(payload)  # 0 is a keepalive: nothing follows
            return None
        return payload


def _shows_path(path):
    """Part of a Firebase path after application-end-user/<channel>/shows."""
    if not isinstance(path, str):
        return None
    parts = [p for p in path.strip("/").split("/") if p]
    try:
        i = parts.index("application-end-user")
    except ValueError:
        return None
    if len(parts) < i + 3 or parts[i + 2] != "shows":
        return None
    return "/".join(parts[i + 3:])


def _merge_path(target, path, data, patch=False):
    """Apply a Firebase put (patch=False) or merge (patch=True) update."""
    parts = [p for p in path.split("/") if p]
    if not parts:
        if isinstance(data, dict):
            if not patch:
                target.clear()
            target.update(data)
        return

    node = target
    for part in parts[:-1]:
        node = node.setdefault(part, {})
        if not isinstance(node, dict):
            return

    key = parts[-1]
    if data is None:
        node.pop(key, None)
    elif patch and isinstance(data, dict) and isinstance(node.get(key), dict):
        node[key].update(data)
    else:
        node[key] = data


def _apply(message, shows, meta):
    """Apply one Firebase data message: shows, or the organizer's own details."""
    if not isinstance(message, dict) or message.get("t") != "d":
        return
    body = message.get("d")
    update = body.get("b") if isinstance(body, dict) else None
    if not isinstance(update, dict):
        return

    path, data = update.get("p"), update.get("d")
    relative = _shows_path(path)
    if relative is not None:
        _merge_path(shows, relative, data, patch=body.get("a") == "m")
    elif isinstance(path, str) and isinstance(data, dict):
        if path.startswith("application/cms/") and "cie" in data:
            meta["cie"] = data["cie"]  # box office name and address
        elif path.startswith("application-end-user/") and path.endswith(
            "/configurations"
        ):
            meta["company"] = data.get("companyName")


def _street(cie):
    address = cie.get("address") if isinstance(cie.get("address"), dict) else {}
    return " ".join(
        str(address.get(k) or "").strip() for k in ("number", "street")
    ).strip()


def _venue_from_meta(meta):
    """'Name, street address' from what the site itself publishes."""
    cie = meta.get("cie") if isinstance(meta.get("cie"), dict) else {}
    name = str(meta.get("company") or cie.get("name") or "").strip()
    return ", ".join(p for p in (name, _street(cie)) if p)


class _Shows(dict):
    """The shows, plus what the site publishes about the organizer."""

    venue = ""  # "Name, street address"
    company = ""
    address = ""


def _skip_heavy(route):
    if route.request.resource_type in ("image", "media", "font"):
        route.abort()
    else:
        route.continue_()


def fetch_tuxedobillet_data(url):
    """The shows of a Tuxedo Billet site, read from its Firebase WebSocket."""
    from playwright.sync_api import sync_playwright

    shows, meta, paths = {}, {}, []
    state = {"ws": False, "frames": 0, "last": time.monotonic()}
    debug = bool(os.environ.get("TUXEDO_DEBUG"))

    def on_websocket(ws):
        if FIREBASE_WS not in ws.url:
            return
        state["ws"] = True
        frames = _Frames()

        def on_frame(payload):
            state["frames"] += 1
            state["last"] = time.monotonic()
            text = frames.feed(payload)
            if text is None:
                return
            try:
                message = json.loads(text)
            except ValueError:
                return
            if debug and isinstance(message, dict):
                body = message.get("d")
                update = body.get("b") if isinstance(body, dict) else None
                if isinstance(update, dict) and isinstance(update.get("p"), str):
                    paths.append(update["p"])
            _apply(message, shows, meta)

        ws.on("framereceived", on_frame)

    with sync_playwright() as p:
        browser, page = _new_page(p)
        try:
            page.route("**/*", _skip_heavy)
            page.on("websocket", on_websocket)
            page.goto(url, wait_until="domcontentloaded", timeout=45000)

            deadline = time.monotonic() + TIMEOUT
            while time.monotonic() < deadline:
                page.wait_for_timeout(200)  # lets the frame handlers run
                if shows and time.monotonic() - state["last"] >= SETTLE:
                    break
        finally:
            browser.close()

    if debug:  # TUXEDO_DEBUG=1: what a new organizer publishes, for new fields
        print("Tuxedo paths:", sorted(set(paths)))
        first = next(iter(shows.values()), {})
        print("Tuxedo show keys:", sorted(first) if isinstance(first, dict) else first)

    if not shows:
        reason = (
            f"Firebase opened, {state['frames']} frames, none with shows"
            if state["ws"]
            else "no Firebase WebSocket was opened"
        )
        raise RuntimeError(f"Tuxedo Billet: no shows received ({reason})")

    result = _Shows(shows)
    result.venue = _venue_from_meta(meta)
    cie = meta.get("cie") if isinstance(meta.get("cie"), dict) else {}
    result.company = str(meta.get("company") or cie.get("name") or "").strip()
    result.address = _street(cie)
    return result


def _subtitle_list(show):
    subtitles = show.get("subTitles") or []
    if isinstance(subtitles, dict):
        # keys are "0", "1", ... in display order
        subtitles = [
            v for _, v in sorted(
                subtitles.items(),
                key=lambda kv: (0, int(kv[0])) if str(kv[0]).isdigit() else (1, 0),
            )
        ]
    if not isinstance(subtitles, list):
        subtitles = [subtitles]
    return [
        str(s.get("title", "")) if isinstance(s, dict) else str(s)
        for s in subtitles
    ]


def _subtitles(show):
    return " ".join(_subtitle_list(show))


def _plain(description):
    text = re.sub(r"<[^>]+>", " ", str(description or ""))
    return " ".join(html.unescape(text).split())


def _show_venue(show, company, address):
    """Where this show plays, as the show itself says it; '' if it doesn't."""
    # 1. the presenter line names the hall: "Palais Montcalm - Maison de la
    #    musique" (first subtitle), when it carries the organizer's name
    first = next((t.strip() for t in _subtitle_list(show) if t.strip()), "")
    if company and first and _normalize(company) in _normalize(first):
        return ", ".join(p for p in (first, address) if p)

    # 2. the end of the description names it: "aura lieu à la Salle ..."
    text = _plain(show.get("description"))
    found = list(AURA_LIEU.finditer(text)) or list(SALLE.finditer(text))
    return found[-1].group(1).strip(" ,;:") if found else ""


def parse_tuxedobillet_data(shows_data, artists, venue=None, base_url=""):
    """venue: only to force one venue for every show (normally None)."""
    default = venue or getattr(shows_data, "venue", "") or "Unknown Venue"
    company = getattr(shows_data, "company", "")
    address = getattr(shows_data, "address", "")
    pattern = _build_artist_pattern(artists)
    if pattern is None:
        return []

    events = []
    for firebase_id, show in shows_data.items():
        if not isinstance(show, dict):
            continue
        title = str(show.get("title") or "").strip()
        if not title:
            continue
        if TRIBUTE.search(_normalize(title)):
            continue
        if not pattern.search(_normalize(f"{title} {_subtitles(show)}")):
            continue

        performances = show.get("events")
        if not isinstance(performances, dict):
            continue

        show_id = str(show.get("id") or firebase_id)
        url = urljoin(base_url, str(show["url"])) if show.get("url") else base_url

        for event_id, timestamp in performances.items():
            try:  # milliseconds since the epoch, so already UTC
                start = datetime.fromtimestamp(int(timestamp) / 1000, tz=UTC_TZ)
            except (TypeError, ValueError, OverflowError, OSError):
                continue
            events.append({
                "title": title,
                "start": start,
                "show_id": show_id,
                "event_id": str(event_id),
                "producer": str(show.get("producerName") or ""),
                "url": url,
                "venue": venue or _show_venue(show, company, address) or default,
            })

    print(
        f"Tuxedo Billet {default}: {len(shows_data)} shows, "
        f"{len(events)} performances matched"
    )
    return events


def build_event_tuxedobillet(events):
    cal = Calendar()
    for event in events:
        start = event["start"].astimezone(UTC_TZ)

        description = f"Tickets: {event['url']}\nArtists: {event['title']}"
        if event.get("producer"):
            description += f"\nProducer: {event['producer']}"

        vevent = (
            ICSEventBuilder()
            .uid(f"tuxedobillet-{event['show_id']}-{event['event_id']}")
            .start(start)
            .end(start + timedelta(hours=3))
            .summary(f"🎵 | {event['title']}")
            .location(event["venue"])
            .description(description)
            .build()
        )
        cal.add_component(vevent)
    return cal
