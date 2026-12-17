"""Every source in one place: how its feeds are built and how a feed is run.

To add a source: one entry at the bottom of this file, its parser module, and
a block in concerts.yaml. merge.py and feeds.py do not change.

Parser modules are imported only when their source runs, so this file's own
imports stay short.
"""
from dataclasses import dataclass
from importlib import import_module
from urllib.parse import urljoin, urlparse
import os

from utils.fetch import BROWSER_HEADERS, fetch_eventbrite_html, fetch_ticketweb_html

DEFAULT_HEADERS = {"User-Agent": "Mozilla/5.0"}


@dataclass(frozen=True)
class Source:
  make_feeds: object  # (feeds, src, artists) -> None: yaml block -> feed tuples
  run: object  # (feed, session) -> events, or (events, error message)


@dataclass(frozen=True)
class Feed:
  parser_name: str
  label: str
  url: str
  params: dict
  parser_key: str


SOURCES = {}


def _add(key, make_feeds, run):
  SOURCES[key] = Source(make_feeds, run)


# --- running a feed -----------------------------------------------------------
# A feed is a Feed with parser_name, label, url, params and parser_key.

def _get(session, url, headers):
  resp = session.get(url, headers=headers, timeout=15)
  resp.raise_for_status()
  return resp.content.decode("utf-8")


def _html_run(module, parse, build, fetch=None, headers=None, args=None, note=None):
  """The common case: download a page, parse it, build the events.

  fetch: custom download, (url, session, headers) -> text.
  args: what the parse function gets, (raw, url, params, artists) -> tuple.
  note: optional (events) -> text to print.
  """

  def run(feed, session):
    url, params = feed.url, feed.params
    use = headers or DEFAULT_HEADERS
    raw = fetch(url, session, use) if fetch else _get(session, url, use)
    artists = [a.lower() for a in params.get("artists", [])]
    call = args(raw, url, params, artists) if args else (raw, artists)
    mod = import_module(module)
    events = list(getattr(mod, build)(getattr(mod, parse)(*call)).walk("VEVENT"))
    if note:
      print(note(events))
    return events

  return run


def _run_ticketmaster(feed, session):
  import tm_search

  parser_name, url, params = feed.parser_name, feed.url, feed.params
  events, errors = tm_search.fetch_events(session, url, params)
  err = None
  if errors:
    err = f"{parser_name}: {len(errors)} request(s) failed, first: {errors[0]}"
    print(f"⚠️ {err}")
  return events, err


def _run_tuxedobillet(feed, session):
  # read from a Firebase WebSocket: there is no HTML page to download
  url, params = feed.url, feed.params
  mod = import_module("parser.tuxedobillet")
  shows = mod.fetch_tuxedobillet_data(url)
  parsed = mod.parse_tuxedobillet_data(
      shows, params.get("artists", []), base_url=url
  )
  return list(mod.build_event_tuxedobillet(parsed).walk("VEVENT"))


def _run_manual(feed, session):
  from parser.manual import build_event_manual

  return list(build_event_manual(feed.params["events"]).walk("VEVENT"))


def _run_festival_reminder(feed, session):
  from parser.festivals import check_festival_reminders

  check_festival_reminders(feed.params["festivals"])
  return []


# --- building feeds from concerts.yaml ----------------------------------------

def _single(key, field, missing, label=None, with_artists=True):
  """One feed from one url field of the yaml block."""

  def make(feeds, src, artists):
    if url := src.get(field):
      params = {"artists": artists} if with_artists else {}
      feeds.append(Feed(key, label or key, url, params, key))
    else:
      print(missing)

  return make


def _feeds_ticketmaster(feeds, src, artists):
  # One feed for everything: tm_search batches artists and cities itself.
  feeds.append(Feed(
      "ticketmaster",
      "ticketmaster",
      src["url"],
      {
          "apikey": os.environ["TICKETMASTER_API_KEY"],
          "cities": src.get("city", []),
          "country": src.get("country", ""),
          "artists": artists,
      },
      "ticketmaster",
  ))


def _feeds_eventbrite(feeds, src, artists):
  for org in src.get("organizer", []):
    feeds.append(Feed(
        "eventbrite",
        "eventbrite",
        src["base_url"] + org,
        {"artists": artists},
        "eventbrite",
    ))


def _feeds_lepointdevente(feeds, src, artists):
  base = src["base_url"]
  pages = [urljoin(base, slug) for slug in src.get("venues", [])]
  pages += [urljoin(base, f"../tickets/{slug}") for slug in src.get("tickets", [])]
  for url in pages:
    feeds.append(Feed(
        "lepointdevente",
        url.rstrip("/").split("/")[-1],
        url,
        {"artists": artists},
        "lepointdevente",
    ))


def _feeds_progstorm(feeds, src, artists):
  from parser.progstorm import determine_festival_year

  year = determine_festival_year()
  for day in ["friday", "saturday", "sunday"]:
    feeds.append(Feed(
        "progstorm",
        day,
        f"{src.get('url')}/lineup{year}-{day}",
        {"times": src.get("times", {})},
        "progstorm",
    ))


def _feeds_ticketweb(feeds, src, artists):
  for venue in src.get("venues", []):
    feeds.append(Feed(
        "ticketweb",
        venue.split("/")[0],
        urljoin(src["base_url"], venue),
        {"artists": artists},
        "ticketweb",
    ))


def _feeds_ticketpro(feeds, src, artists):
  # one listing page per region: ww1 Quebec, ww2 Ontario/West, ww3 Atlantic
  for url in src.get("base_urls", []):
    feeds.append(Feed(
        "ticketpro",
        urlparse(url).hostname.split(".")[0],
        url,
        {"artists": artists},
        "ticketpro",
    ))


def _feeds_tuxedobillet(feeds, src, artists):
  # base_url is either a pattern with {} for the venue key, or a folder url
  base = src["base_url"]
  for slug in src.get("venues", []):
    url = base.format(slug) if "{}" in base else urljoin(base, slug)
    feeds.append(Feed(
        "tuxedobillet",
        slug,
        url,
        {"artists": artists},
        "tuxedobillet",
    ))


def _feeds_manual(feeds, src, artists):
  # No fetching: the events are listed right in concerts.yaml.
  feeds.append(Feed("manual", "manual", "", {"events": src.get("events", [])}, "manual"))


def _feeds_festival_reminder(feeds, src, artists):
  # No events: keeps the 'Festival checks' issue up to date.
  feeds.append(Feed(
      "festival_reminder",
      "reminder",
      "",
      {"festivals": src.get("festivals", [])},
      "festival_reminder",
  ))


# --- the sources ----------------------------------------------------------------

_add("ticketmaster", _feeds_ticketmaster, _run_ticketmaster)

_add("eventbrite", _feeds_eventbrite, _html_run(
    "parser.eventbrite", "parse_eventbrite_html", "build_eventbrite_calendar",
    fetch=lambda url, session, headers: fetch_eventbrite_html(url),
))

_add("imperialbell",
     _single("imperialbell", "base_url", "Missing url for Imperial Bell"),
     _html_run("parser.imperialbell", "parse_imperialbell_html", "build_event_imperialbell"))

_add("lepointdevente", _feeds_lepointdevente, _html_run(
    "parser.lepointdevente", "parse_lpdv_html", "build_event_lpdv",
))

_add("morsefest",
     _single("morsefest", "url", "Missing url for Morsefest", label="montreal",
             with_artists=False),
     _html_run("parser.morsefest", "parse_morsefest_html", "build_event_morsefest",
               args=lambda raw, url, params, artists: (raw, url),
               note=lambda ev: f"Found {len(ev)} Morsefest events"))

_add("ovation",
     _single("ovation", "base_url", "Missing url for Ovation"),
     _html_run("parser.ovation", "parse_ovation_html", "build_event_ovation"))

_add("progstorm", _feeds_progstorm, _html_run(
    "parser.progstorm", "parse_progstorm_html", "build_progstorm_calendar",
    args=lambda raw, url, params, artists: (raw, params["times"]),
    note=lambda ev: "Found Progstorm events",
))

_add("theexchangelive",
     _single("theexchangelive", "url", "Missing url for The Exchange"),
     _html_run("parser.theexchangelive",
               "parse_theexchangelive_html",
               "build_event_theexchangelive"))

_add("ticketweb", _feeds_ticketweb, _html_run(
    "parser.ticketweb", "parse_ticketweb_html", "build_event_ticketweb",
    fetch=lambda url, session, headers: fetch_ticketweb_html(session, url, headers),
    headers=BROWSER_HEADERS,
))

_add("ticketpro", _feeds_ticketpro, _html_run(
    "parser.ticketpro", "parse_ticketpro_html", "build_event_ticketpro",
    headers=BROWSER_HEADERS,
    args=lambda raw, url, params, artists: (raw, artists, url),
))

_add("tuxedobillet", _feeds_tuxedobillet, _run_tuxedobillet)

_add("manual", _feeds_manual, _run_manual)
_add("festival_reminder", _feeds_festival_reminder, _run_festival_reminder)
