from datetime import date
import os
import requests
import unicodedata

API = "https://api.github.com"
TITLE = "Festival checks"
LEAD_MONTHS = 4  # every festival is checked this many months before its month

HEADER = (
    "All festivals. A tick box appears 4 months before each one: look at the "
    "lineup, add the bands you like, then tick it.\n\n"
)

MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]
MONTHS = {
    name: number
    for number, names in enumerate(
        [
            "january janvier jan",
            "february fevrier feb fev",
            "march mars mar",
            "april avril apr avr",
            "may mai",
            "june juin jun",
            "july juillet jul",
            "august aout aug",
            "september septembre sep sept",
            "october octobre oct",
            "november novembre nov",
            "december decembre dec",
        ],
        1,
    )
    for name in names.split()
}


def _month_number(value):
  """1-12 from a month name (English or French) or a number."""
  text = unicodedata.normalize("NFKD", str(value).strip().lower().rstrip("."))
  text = "".join(c for c in text if not unicodedata.combining(c))
  if text.isdigit() and 1 <= int(text) <= 12:
    return int(text)
  if text in MONTHS:
    return MONTHS[text]
  raise ValueError(f"unreadable festival month: {value!r}")


def _next_edition(festival, today):
  """First day of the festival's month, this year or next; the year is computed."""
  month = _month_number(festival["month"])
  year = today.year if today.month <= month else today.year + 1
  return date(year, month, 1)


def _reminder_start(edition):
  # first day of the month, LEAD_MONTHS before the festival's month
  y, m = divmod(edition.year * 12 + (edition.month - 1) - LEAD_MONTHS, 12)
  return date(y, m + 1, 1)


def _key(festival, year):
  return f"**{festival['name']} {year}**"


def _line(festival, edition, due, ticked):
  key = _key(festival, edition.year)
  link = f" - lineup: {festival['url']}" if festival.get("url") else ""
  if due:  # only festivals inside the 4 months get a tick box
    return f"- [{'x' if ticked else ' '}] {key}{link}"
  start = _reminder_start(edition)
  return f"- {key} - check from {MONTH_NAMES[start.month - 1]} {start.year}{link}"


def _find_issue(repo, headers):
  """Newest issue titled TITLE, open or closed."""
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
      if "pull_request" not in i and i["title"] == TITLE:
        return i
    if len(items) < 100:
      break
  return None


def _warn(festival, year):
  # shows as a yellow warning on the workflow run's summary page
  print(
      f"::warning title=Festival check needed::{festival['name']} {year}: "
      "lineup not checked yet (tick it in the 'Festival checks' issue)"
  )


def check_festival_reminders(festivals, today=None):
  """Keep one 'Festival checks' issue listing every festival.

  festivals: dicts with name, month (just the name, e.g. June; the year is
  worked out) and optionally url (where to look at the lineup).
  Festivals inside the 4-month window get a tick box and a warning in the log
  until ticked; the others are listed without a box.
  """
  today = today or date.today()
  rows = []
  for f in festivals:
    edition = _next_edition(f, today)
    rows.append((edition, f, today >= _reminder_start(edition)))
  rows.sort(key=lambda r: r[0])
  if not rows:
    return

  repo = os.environ.get("GITHUB_REPOSITORY")
  token = os.environ.get("GITHUB_TOKEN")
  issue = None
  if repo and token:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
    }
    issue = _find_issue(repo, headers)
  old = ((issue or {}).get("body") or "").replace("\r\n", "\n")

  lines, newly_due = [], False
  for edition, f, due in rows:
    key = _key(f, edition.year)
    ticked = due and f"- [x] {key}".lower() in old.lower()
    if due and not ticked:
      _warn(f, edition.year)
      newly_due = newly_due or f"] {key}" not in old  # no box before
    lines.append(_line(f, edition, due, ticked))

  if not (repo and token):
    print("⚠️ GITHUB_TOKEN/GITHUB_REPOSITORY not set: the issue was not updated")
    return
  body = HEADER + "\n".join(lines) + "\n"

  if issue is None:
    resp = requests.post(
        f"{API}/repos/{repo}/issues",
        headers=headers,
        json={"title": TITLE, "body": body},
        timeout=15,
    )
    resp.raise_for_status()
    return
  if body.strip() == old.strip():
    return

  patch = {"body": body}
  if newly_due:
    patch["state"] = "open"  # a festival just became due: do not let it hide
  resp = requests.patch(
      f"{API}/repos/{repo}/issues/{issue['number']}",
      headers=headers,
      json=patch,
      timeout=15,
  )
  resp.raise_for_status()
