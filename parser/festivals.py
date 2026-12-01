from datetime import date
import os
import requests
import unicodedata

API = "https://api.github.com"
TITLE = "Festival checks"
END = "<!-- items-end -->"
LEAD_MONTHS = 4  # every festival is checked this many months before its month

HEADER = (
    "Festival lineups to look at. Tick the box when you have checked it.\n\n"
)


def _reminder_start(edition):
  # first day of the month, LEAD_MONTHS before the festival's month
  y, m = divmod(edition.year * 12 + (edition.month - 1) - LEAD_MONTHS, 12)
  return date(y, m + 1, 1)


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


def _key(festival, year):
  return f"**{festival['name']} {year}**"


def _item(festival, year):
  line = f"- [ ] {_key(festival, year)}"
  if festival.get("url"):
    line += f" - lineup: {festival['url']}"
  return line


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


def check_festival_reminders(festivals, today=None):
  """Keep one 'Festival checks' issue with a tick box per festival and year.

  festivals: dicts with name, month (just the name, e.g. June; the year is
  worked out) and optionally url (where to look at the lineup). Prints a line
  only for festivals that still need a look: due, not ticked.
  """
  today = today or date.today()

  due = []
  for f in festivals:
    edition = _next_edition(f, today)
    if today >= _reminder_start(edition):
      due.append((f, edition.year))
  if not due:
    return

  repo = os.environ.get("GITHUB_REPOSITORY")
  token = os.environ.get("GITHUB_TOKEN")
  if not (repo and token):
    for f, y in due:
      print(f"Festival check needed: {f['name']} {y}")
    print("⚠️ GITHUB_TOKEN/GITHUB_REPOSITORY not set: the issue was not updated")
    return
  headers = {
      "Authorization": f"Bearer {token}",
      "Accept": "application/vnd.github+json",
  }

  issue = _find_issue(repo, headers)
  body = (issue or {}).get("body") or ""
  lower = body.lower()

  new = []
  for f, y in due:
    key = _key(f, y)
    if f"- [x] {key}".lower() in lower:
      continue  # ticked: done
    print(f"Festival check needed: {f['name']} {y}")
    if key not in body:
      new.append((f, y))
  if not new:
    return

  lines = "\n".join(_item(f, y) for f, y in new)
  if issue is None:
    resp = requests.post(
        f"{API}/repos/{repo}/issues",
        headers=headers,
        json={"title": TITLE, "body": HEADER + lines + "\n" + END + "\n"},
        timeout=15,
    )
    resp.raise_for_status()
    return

  if END in body:
    body = body.replace(END, lines + "\n" + END, 1)
  else:
    body = body.rstrip() + "\n" + lines + "\n"
  # reopen it if it was closed, so the new festival is not missed
  resp = requests.patch(
      f"{API}/repos/{repo}/issues/{issue['number']}",
      headers=headers,
      json={"body": body, "state": "open"},
      timeout=15,
  )
  resp.raise_for_status()
