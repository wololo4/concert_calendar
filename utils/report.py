"""One 'Last run report' issue, rewritten at the end of every run.

It gathers the run's warnings (venues without a city, failed feeds), the
festivals still to check (read from the 'Festival checks' issue) and the
'Bands to watch' list (a plain issue you keep by hand), so none of it needs the
Actions log. Editing an issue's text sends no email.
"""
from datetime import datetime, timezone
import os
import threading
import requests

API = "https://api.github.com"
REPORT_TITLE = "Last run report"
FESTIVALS_TITLE = "Festival checks"
WATCH_TITLE = "Bands to watch"

_lock = threading.Lock()
_items = {}


def add(section, line):
  """Record one warning line for the report (safe to call from any thread)."""
  with _lock:
    lines = _items.setdefault(section, [])
    line = " ".join(str(line).split())[:300]
    if line not in lines:
      lines.append(line)


def _issues(repo, headers):
  """Newest issue for each title, open or closed (pull requests excluded)."""
  by_title = {}
  for page in range(1, 6):
    resp = requests.get(
        f"{API}/repos/{repo}/issues",
        headers=headers,
        params={"state": "all", "per_page": 100, "page": page},
        timeout=15,
    )
    resp.raise_for_status()
    items = resp.json()
    for i in items:
      if "pull_request" not in i:
        by_title.setdefault(i["title"], i)
    if len(items) < 100:
      break
  return by_title


def _lines(issue):
  body = ((issue or {}).get("body") or "").replace("\r\n", "\n")
  return [l.strip() for l in body.splitlines() if l.strip()]


def _section(title, lines, empty="none"):
  head = f"## {title} ({len(lines)})" if lines else f"## {title}"
  return head + "\n" + ("\n".join(f"- {l}" for l in lines) or empty) + "\n"


def publish():
  """Create or update the report issue. Never raises: a report must not fail a run."""
  repo = os.environ.get("GITHUB_REPOSITORY")
  token = os.environ.get("GITHUB_TOKEN")
  if not (repo and token):
    return
  headers = {
      "Authorization": f"Bearer {token}",
      "Accept": "application/vnd.github+json",
  }
  try:
    issues = _issues(repo, headers)

    # unticked boxes of the festival issue
    festivals = [
        l[len("- [ ] "):] for l in _lines(issues.get(FESTIVALS_TITLE))
        if l.startswith("- [ ] ")
    ]
    # the hand-kept list: plain lines or bullets; ticked items count as done
    watch = []
    for l in _lines(issues.get(WATCH_TITLE)):
      if l.lower().startswith(("- [x]", "* [x]")):
        continue
      for prefix in ("- [ ] ", "* [ ] ", "- ", "* "):
        if l.startswith(prefix):
          l = l[len(prefix):]
          break
      watch.append(l)

    run_id = os.environ.get("GITHUB_RUN_ID")
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    where = f"[workflow run]({server}/{repo}/actions/runs/{run_id})" if run_id else "local run"
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    with _lock:
      problems = list(_items.get("Run problems", []))
      failed = list(_items.get("Failed feeds", []))
      venues = sorted(_items.get("Venues without a city", []))

    body = (
        f"Updated {now} - {where}. Rewritten on every run: do not edit.\n\n"
        + _section("Run problems", problems)
        + "\n" + _section("Failed feeds", failed)
        + "\n" + _section("Venues without a city", venues)
        + "\n" + _section("Festivals to check", festivals)
        + "\n" + _section(
            "Bands to watch",
            watch,
            empty=f"none (keep a plain list in an issue titled '{WATCH_TITLE}')"
            if WATCH_TITLE not in issues
            else "none",
        )
    )

    existing = issues.get(REPORT_TITLE)
    if existing:
      resp = requests.patch(
          f"{API}/repos/{repo}/issues/{existing['number']}",
          headers=headers,
          json={"body": body},
          timeout=15,
      )
    else:
      resp = requests.post(
          f"{API}/repos/{repo}/issues",
          headers=headers,
          json={"title": REPORT_TITLE, "body": body},
          timeout=15,
      )
    resp.raise_for_status()
  except Exception as e:
    print(f"⚠️ Could not update the run report: {e}")
