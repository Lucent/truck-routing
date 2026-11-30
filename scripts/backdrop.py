"""Extract the printed map's backdrop (major roads and town names) from the OpenStreetMap extract.

usage: backdrop.py          writes data/backdrop.json from data/tennessee-latest.osm.pbf
needs: pip install osmium

Run again only after downloading a newer extract. The web map does not use this; it
draws from the vector tiles fetched by fetch_tiles.mjs.
"""
import json
from pathlib import Path

import osmium

ROOT = Path(__file__).resolve().parent.parent
BOX = (-85.0, 35.3, -82.9, 36.6)   # East Tennessee: west, south, east, north
RANK = {"motorway": 0, "trunk": 1, "primary": 2}


def inside(lon, lat):
    return BOX[0] <= lon <= BOX[2] and BOX[1] <= lat <= BOX[3]


def main():
    roads, towns = [], []
    src = osmium.FileProcessor(str(ROOT / "data" / "tennessee-latest.osm.pbf")) \
        .with_locations() \
        .with_filter(osmium.filter.KeyFilter("highway", "place"))
    for o in src:
        if o.is_node():
            if o.tags.get("place") in ("city", "town") and o.tags.get("name") and inside(o.lon, o.lat):
                towns.append({"name": o.tags["name"], "kind": o.tags["place"],
                              "lon": round(o.lon, 5), "lat": round(o.lat, 5)})
        elif o.is_way() and o.tags.get("highway") in RANK:
            pts = [(round(n.lon, 5), round(n.lat, 5)) for n in o.nodes if n.location.valid()]
            if len(pts) > 1 and any(inside(*p) for p in pts):
                roads.append({"rank": RANK[o.tags["highway"]], "ref": o.tags.get("ref", ""), "pts": pts})
    (ROOT / "data" / "backdrop.json").write_text(json.dumps({"roads": roads, "towns": towns}))
    print(len(roads), "road pieces,", len(towns), "towns")


if __name__ == "__main__":
    main()
