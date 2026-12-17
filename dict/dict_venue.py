import re
import unicodedata
from .venue_aliases import VENUE_ALIASES
from .venue_cities import VENUE_CITIES

# Backward-compatible name used by older parser code.
VENUE_ALIASE = VENUE_ALIASES
VENUE_CITY = VENUE_CITIES

# ---------------------------------------------------------------------------
# Fallback lookup that ignores case, accents and punctuation. It is only used
# when the exact name is not found, so names that match today behave the same.
# ---------------------------------------------------------------------------
def _norm(name):
    s = unicodedata.normalize("NFKD", str(name or ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


_NORM_INDEX = {}
for _venue, _city in VENUE_CITY.items():
    _NORM_INDEX[_norm(_venue)] = _city
for _canonical, _aliases in VENUE_ALIASE.items():
    if _canonical in VENUE_CITY:
        for _alias in _aliases:
            _NORM_INDEX.setdefault(_norm(_alias), VENUE_CITY[_canonical])

# Longest names first, so "History Ottawa" wins over "History",
# and "Salle Montaigne - Cégep Limoilou" over "Salle Montaigne".
_NORM_BY_LENGTH = sorted(_NORM_INDEX.items(), key=lambda kv: len(kv[0]), reverse=True)


def _lookup(key):
    n = _norm(key)
    if not n:
        return None
    # 1. exact match on normalized name
    if n in _NORM_INDEX:
        return _NORM_INDEX[n]
    # 2. venue appears inside a longer string (event title, "venue, address", etc.)
    #    Padded with spaces so we match whole words only.
    padded = f" {n} "
    for name, city in _NORM_BY_LENGTH:
        if f" {name} " in padded:
            return city
    return None


class _VenueCity(dict):
    def get(self, key, default=None):
        if dict.__contains__(self, key):
            return dict.__getitem__(self, key)
        found = _lookup(key)
        return default if found is None else found

    def __missing__(self, key):
        found = _lookup(key)
        if found is None:
            raise KeyError(key)
        return found


VENUE_CITY = _VenueCity(VENUE_CITY)
