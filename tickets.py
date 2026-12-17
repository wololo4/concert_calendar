import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from utils.http import GitHubClient

TZ = ZoneInfo("America/Toronto")
ISSUE_TITLE = "Concert tickets"
ISSUE_LABEL = "tickets"
BOUGHT = "TICKET BOUGHT"

LINE_RE = re.compile(
    r"^- \[(?P<box>[ xX])\] .*<!-- (?P<date>\d{4}-\d{2}-\d{2})\|(?P<key>.+?) -->\s*$"
)


def local_date(ev):
  dt = ev.decoded("dtstart")
  if isinstance(dt, datetime):
    return (dt.astimezone(TZ) if dt.tzinfo else dt).date()
  return dt


def key(ev):
  return str(ev.get("UID")).replace("--", "-").strip()


def _api():
  client = GitHubClient()
  return client if client.configured else None


def _find_issue(base, headers):
  issues = base.get_json(
      "/issues",
      params={"labels": ISSUE_LABEL, "state": "open", "per_page": 1},
  )
  return issues[0] if issues else None


def load_state():
  """{key: (date, original_line)} for every ticked box."""
  client = _api()
  if not client:
    return {}
  issue = _find_issue(client, None)
  state = {}
  for line in ((issue or {}).get("body") or "").splitlines():
    m = LINE_RE.match(line)
    if m and m["box"] in "xX":
      state[m["key"]] = (datetime.strptime(m["date"], "%Y-%m-%d").date(), line)
  return state


def mark_events(events, state):
  """Prepend the BOUGHT marker to the DESCRIPTION of ticked events."""
  for ev in events:
    if key(ev) not in state:
      continue
    desc = str(ev.get("DESCRIPTION", ""))
    if not desc.startswith(BOUGHT):
      ev["DESCRIPTION"] = f"{BOUGHT}\n\n{desc}".strip()


def sync_issue(entries, state):
  """entries: list of (event, city). Rebuilds the checklist, keeping ticks."""
  client = _api()
  if not client:
    return
  today = datetime.now(TZ).date()
  upcoming = sorted(
      ((local_date(ev), ev, city) for ev, city in entries if local_date(ev) >= today),
      key=lambda x: (x[0], str(x[1].get("SUMMARY"))),
  )
  seen = set()
  rows = []
  month = None
  for d, ev, city in upcoming:
    k = key(ev)
    seen.add(k)
    box = "x" if k in state else " "
    venue = str(ev.get("LOCATION", "")).split(",")[0].strip()
    heading = f"### {d:%B %Y}" if (d.year, d.month) != month else None
    if heading:
      month = (d.year, d.month)
    line = (
        f"- [{box}] **{d:%a %b %d}** · {ev.get('SUMMARY')} · {venue} ({city})"
        f" <!-- {d.isoformat()}|{k} -->"
    )
    rows.append((k in state, heading, line))

  # Keep ticks for upcoming events that vanished from the feeds (e.g. a failed scrape)
  carried = [line for k, (d, line) in state.items() if k not in seen and d >= today]

  # GitHub issue bodies are limited. Keep every ticked row and carried ticket
  # state, then fit as many unticked future rows as possible.
  body_lines = [
      "Tick a box when you buy a ticket. The calendar updates on the next run.",
      "",
  ]
  omitted = 0
  for ticked, heading, line in rows:
    parts = ([] if heading is None else ["", heading]) + [line]
    if len("\n".join(body_lines + parts)) > 64800 and not ticked:
      omitted += 1
      continue
    body_lines.extend(parts)

  if carried:
    parts = ["", "### Not in the feeds right now (kept)", *carried]
    if len("\n".join(body_lines + parts)) <= 65000:
      body_lines.extend(parts)
    else:
      body_lines += ["", "### Not in the feeds right now (kept)"]
      for line in carried:
        if len("\n".join(body_lines + [line])) <= 65000:
          body_lines.append(line)
  if omitted:
    body_lines += ["", f"_Omitted {omitted} unticked future event(s) because the issue body limit was reached._"]
  body = "\n".join(body_lines)

  issue = _find_issue(client, None)
  if issue:
    if issue["body"] != body:
      client.patch_json(f"/issues/{issue['number']}", {"body": body})
  else:
    client.post_json(
        "/issues",
        {"title": ISSUE_TITLE, "body": body, "labels": [ISSUE_LABEL]},
    )
