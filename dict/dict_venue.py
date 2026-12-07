import re
import unicodedata

VENUE_ALIASE = {
    "The 27 Club": [
        "27 Club",
        "The 27 Club"
    ],
    "L'Anti Bar": [
        "L'Anti Bar",
        "L'Anti Bar & Spectacles"
    ],
    "Club Soda": [
        "Club Soda",
        "CLUB SODA"
    ],
    "HISTORY": [
        "History",
        "HISTORY",
        "History Toronto"
    ],
    "Palais Montcalm": [
        "Palais Montcalm",
        "Palais Montcalm - Maison de la musique, 995 place D'Youville",
        "Palais Montcalm - Maison de la musique",
    ],
    "Pawn Shop Live": [
        "Pawn Shop Live",
        "Pawn Shop Live (formally known as Union Hall)",
        "Union Hall",
    ],
    "Salle Montaigne": [
        "Salle Montaigne",
        "Salle Montaigne - Cégep Limoilou"
    ],
    "Salle Wilfrid-Pelletier": [
        "Salle Wilfrid-Pelletier",
        "Salle Wilfrid-Pelletier - PN",
        "Salle Wilfrid- Pelletier/Place Des Arts",
        "Wilfrid-Pelletier"
    ],
    "The Theatre at Great Canadian": [
        "The Theatre at Great Canadian",
        "The Theatre at Great Canadian Toronto"
    ],
    "Théâtre St-Denis": [
        "Théâtre St-Denis",
        "Théâtre St-Denis, Montréal, QC",
    ],
}

VENUE_CITY = {
    "The Arrowhead": "Calgary",
    "Blox": "Calgary",
    "Dickens Pub": "Calgary",
    "Grey Eagle Event Centre": "Calgary",
    "The Palace Theatre": "Calgary",

    "Midway Music Hall": "Edmonton", 
    "Pawn Shop Live": "Edmonton",
    "Rendezvous": "Edmonton", 
    "Rogers Place": "Edmonton",
    "The Starlite Room": "Edmonton", 

    "Gus' Pub": "Halifax",
    "The Marquee Ballroom": "Halifax",

    "Xerox": "Moncton",
    
    "Centre Bell": "Montreal",
    "Club Soda": "Montreal",
    "Fairmount Theatre": "Montreal",
    "Le Ministère": "Montreal",
    "MTELUS": "Montreal",
    "L'Olympia": "Montreal", 
    "Petit Campus": "Montreal",
    "Piranha Bar": "Montreal",
    "Place Bell": "Montreal", 
    "Salle Jean-Michel Bergot": "Montreal",
    "Salle Wilfrid-Pelletier": "Montreal",
    "Le Studio TD": "Montreal",
    "Théâtre Beanfield": "Montreal",
    "Théâtre Paradoxe": "Montreal",
    "Théâtre St-Denis": "Montreal",

    "The 27 Club": "Ottawa",
    "The Bronson": "Ottawa",
    "Dominion Tavern": "Ottawa",
    "Hard Rock Hotel & Casino Ottawa": "Ottawa",
    "History Ottawa": "Ottawa",
    "Overflow Brewery": "Ottawa",
    "Rainbow Bistro": "Ottawa",
    "Salle Odyssée": "Ottawa",

    "L'Anti Bar": "Quebec",
    "L'Impérial": "Quebec",
    "Palais Montcalm": "Quebec",
    "Salle Dina Bélanger": "Quebec",
    "Salle Montaigne" : "Quebec", 
    "La Source de la Martinière": "Quebec",
    "Studio Sonum": "Quebec",
    "Théâtre Capitole": "Quebec",

    "The Exchange": "Regina",

    "The Cave": "Toronto",
    "Coca-Cola Coliseum": "Toronto",
    "The Concert Hall": "Toronto",
    "The Danforth Music Hall": "Toronto",
    "The Garrison": "Toronto",
    "Hard Luck Bar": "Toronto",
    "HISTORY": "Toronto",
    "Lee's Palace": "Toronto",
    "Living Arts Centre Auditorium": "Toronto",
    "Massey Hall": "Toronto",
    "The Opera House": "Toronto",
    "RBC Amphitheatre": "Toronto",
    "REBEL": "Toronto",
    "Sneaky Dee's": "Toronto",
    "The Phoenix Concert Theatre": "Toronto",
    "The Theatre at Great Canadian": "Toronto",

    "Astoria Pub": "Vancouver",
    "Commodore Ballroom": "Vancouver",
    "Hollywood Theatre": "Vancouver",
    "The Pearl": "Vancouver",
    "PNE Forum": "Vancouver",
    "Rickshaw Theatre": "Vancouver",
    "Rogers Arena": "Vancouver",

    "Burton Cummings Theatre": "Winnipeg",
    "Pyramid Cabaret": "Winnipeg",
    "Sidestage": "Winnipeg",
}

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
