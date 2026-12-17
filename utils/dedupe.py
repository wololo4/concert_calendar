import re
import unicodedata


def _fold(text):
  text = unicodedata.normalize("NFKD", str(text).lower().replace("’", "'"))
  return "".join(c for c in text if not unicodedata.combining(c))


def _names(ev):
  """The act names of the 'Artists:' line, folded; None when there is none."""
  m = re.search(r"Artists: (.*)", str(ev.get("DESCRIPTION", "")))
  if not m:
    return None
  names = {
      " ".join(re.sub(r"[^a-z0-9]+", " ", _fold(n)).split())
      for n in m.group(1).split(",")
  }
  return {n for n in names if len(n) >= 3} or None


def _same_act(a, b):
  """True when a name of one side is a whole-word part of a name of the other."""
  return any(f" {x} " in f" {y} " or f" {y} " in f" {x} " for x in a for y in b)


def _rank(ev):
  # Prefer richer/direct sources and then the shortest description.
  source_priority = {
      "ticketmaster": 0,
      "ticketweb": 1,
      "eventbrite": 2,
      "tuxedobillet": 3,
  }
  source = str(ev.get("X-SOURCE", "")).strip().lower()
  desc = str(ev.get("DESCRIPTION", ""))
  plain_ticketmaster = "//www.ticketmaster." not in desc
  return (source_priority.get(source, 50), plain_ticketmaster, len(desc))


def dedupe_same_show(events, city_of, start_of):
  """One show listed by several sources becomes one event.

  Two events are the same show when they start at the same moment, are in the
  same city and share an act name: "Steve Hackett" (Ticketmaster) and
  "Steve Hackett avec l'OSQ" (the venue's own site), or "TesseracT" and
  "TesseracT, Entheos, Sunborn". Events without an 'Artists:' line are kept.
  """
  kept = []  # [key, names, event]
  for ev in events:
    names = _names(ev)
    if names is None:
      kept.append([None, None, ev])
      continue
    key = (start_of(ev), city_of(ev) or "")
    for entry in kept:
      if entry[0] == key and _same_act(names, entry[1]):
        if _rank(ev) < _rank(entry[2]):
          entry[2] = ev
        entry[1] |= names
        break
    else:
      kept.append([key, names, ev])
  return [entry[2] for entry in kept]
