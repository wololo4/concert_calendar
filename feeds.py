from dotenv import load_dotenv

import yaml

from sources import SOURCES

load_dotenv()


def load_feeds():
    with open("concerts.yaml", "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    feeds = []
    artists, sources = config.get("artists", []), config.get("sources", [])

    for src in sources:
        source = SOURCES.get(src.get("parser"))
        if source:
            source.make_feeds(feeds, src, artists)
        else:
            print(f"Warning: Unknown parser '{src.get('parser')}'")

    return feeds
