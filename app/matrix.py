"""Drive-time matrix between geocoded stops, computed locally from OpenStreetMap.

usage: matrix.py GEOCODED.csv OUT.json

Rows without lat/lon are skipped. OUT.json holds the row indexes used and
seconds / miles between every pair. Unreachable pairs are null.
"""
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TILES = ROOT / "data" / "valhalla"
# bump when drive times are computed differently, so cached matrices are rebuilt
VERSION = 2


def actor():
    # imported here so that reading VERSION costs nothing: Valhalla is large and only tasks in work.py route
    import valhalla
    # one per call: an Actor is not safe to share between threads
    # config is built here so the folder works wherever it is copied
    config = valhalla.get_config(tile_extract="", tile_dir=str(TILES), verbose=False)
    config["service_limits"]["auto"]["max_matrix_location_pairs"] = 250000
    config["service_limits"]["auto"]["max_matrix_distance"] = 2000000
    config["service_limits"]["max_exclude_locations"] = 0
    return valhalla.Actor(config)


def matrix(points):
    """points: list of (lat, lon). Returns (seconds, miles) square lists."""
    locs = [{"lat": lat, "lon": lon} for lat, lon in points]
    a = actor()
    out = a.matrix({"sources": locs, "targets": locs, "costing": "auto", "units": "miles"})
    secs = [[c["time"] for c in row] for row in out["sources_to_targets"]]
    miles = [[c["distance"] for c in row] for row in out["sources_to_targets"]]
    # the matrix search gives up on some points that snap onto service roads, which point-to-point
    # routing still reaches; ask it for those pairs, leaving only truly unreachable ones empty
    for i, j in [(i, j) for i in range(len(locs)) for j in range(len(locs)) if i != j and secs[i][j] is None]:
        try:
            summary = a.route({"locations": [locs[i], locs[j]], "costing": "auto", "units": "miles"})["trip"]["summary"]
        except RuntimeError:
            continue
        secs[i][j], miles[i][j] = summary["time"], summary["length"]
    return secs, miles


def main(src, dst):
    rows = list(csv.DictReader(open(src, newline="")))
    idx = [i for i, r in enumerate(rows) if r.get("lat") and r.get("lon")]
    secs, miles = matrix([(float(rows[i]["lat"]), float(rows[i]["lon"])) for i in idx])
    json.dump({"rows": idx, "seconds": secs, "miles": miles}, open(dst, "w"))
    flat = [s for row in secs for s in row]
    bad = sum(1 for s in flat if s is None)
    good = [s for s in flat if s]
    print(f"{len(idx)} points, {len(flat)} pairs, unreachable={bad}, longest leg={max(good) / 60:.0f} min")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
