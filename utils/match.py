"""Matching band names against titles, shared by every parser.

normalize(): the text form used for matching (lowercase, no accents, straight
apostrophes, "&" read as "and", single spaces).
build_pattern(): one regex for the whole artist list.
name_key(): for comparing two names exactly, ignoring punctuation as well.
"""
import re
import unicodedata

MIN_NAME_LEN = 2  # so that a band like IQ can match


def normalize(text):
  s = str(text).lower().replace("’", "'").replace("&", " and ")
  s = unicodedata.normalize("NFKD", s)
  s = "".join(c for c in s if not unicodedata.combining(c))
  return " ".join(s.split())


def name_key(text):
  """'Emerson, Lake & Palmer' and 'Emerson Lake and Palmer' give the same key."""
  return " ".join(re.sub(r"[^a-z0-9]+", " ", normalize(text)).split())


def build_pattern(artists, min_len=MIN_NAME_LEN):
  """A regex that finds any artist as whole words in normalized text, or None.

  Lookarounds instead of \\b, so names ending in a symbol (Frost*) match too.
  """
  names = sorted(
      {normalize(a) for a in artists if a and len(normalize(a)) >= min_len},
      key=len,
      reverse=True,
  )
  if not names:
    return None
  return re.compile(
      r"(?<!\w)(?:" + "|".join(re.escape(n) for n in names) + r")(?!\w)"
  )


def matches(pattern, text):
  """True when the text names one of the artists of the pattern."""
  return bool(pattern and pattern.search(normalize(text)))
