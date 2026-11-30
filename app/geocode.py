"""Resolve delivery addresses to coordinates using only local data.

usage: geocode.py STOPS.csv OUT.csv

STOPS.csv needs columns street, city, state, zip. Optional lat, lon columns
override the lookup for that row (use them for a newly built house).
OUT.csv is STOPS.csv plus lat, lon, match, matched_as.

match values, best to worst:
  override  lat/lon supplied in the input
  exact     house number + street found in the address points
  nearby    street found, closest house number on it used (number differs)
  street    no house number given, or none usable; middle of the street
  none      street not found
"""
import csv
import difflib
import json
import re
import sys
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
# every spelling of a street type and its USPS abbreviation: AVENUE, AVENU and AVE are all AVE
TYPES = json.loads((Path(__file__).parent / "street_types.json").read_text())
ADDRESSES = ROOT / "data" / "addresses.parquet"

DIRS = {"N", "S", "E", "W", "NE", "NW", "SE", "SW", "NORTH", "SOUTH", "EAST", "WEST",
        "NORTHEAST", "NORTHWEST", "SOUTHEAST", "SOUTHWEST"}
WORDS = {"SAINT": "ST", "MOUNT": "MT", "FORT": "FT", "DOCTOR": "DR",
         "FIRST": "1ST", "SECOND": "2ND", "THIRD": "3RD", "FOURTH": "4TH", "FIFTH": "5TH", "SIXTH": "6TH",
         "SEVENTH": "7TH", "EIGHTH": "8TH", "NINTH": "9TH", "TENTH": "10TH", "ELEVENTH": "11TH", "TWELFTH": "12TH"}


def street_key(street):
    """'W Summit Hill Dr SW' and 'WEST SUMMIT HILL Drive' both become 'SUMMIT HILL DR'."""
    t = re.sub(r"[^A-Z0-9 ]", "", street.upper()).split()
    while len(t) > 1 and t[0] in DIRS:
        t = t[1:]
    while len(t) > 1 and t[-1] in DIRS:
        t = t[:-1]
    if len(t) > 1 and t[-1] in TYPES:
        t[-1] = TYPES[t[-1]]
    return " ".join(WORDS.get(w, w) for w in t)


ABBRS = set(TYPES.values())


def base_key(key):
    """Street key without its type: 'TULLY LN' and 'TULLY RD' both become 'TULLY'."""
    t = key.split()
    return " ".join(t[:-1]) if len(t) > 1 and t[-1] in ABBRS else key


def split_street(line):
    # what follows the street is for the driver, not the lookup: "(Trio Trailers)", "#601 - Deliver to lobby"
    line = re.split(r"\s#|\s-\s|,|\b(?:apt|unit|suite|ste|lot|bldg)\b", re.sub(r"\(.*?\)", " ", line), flags=re.I)[0]
    m = re.match(r"^\s*(\d+)[A-Z]?\s+(.*)$", line.strip(), re.I)
    return (int(m.group(1)), m.group(2)) if m else (None, line.strip())


def load_index():
    con = duckdb.connect()
    rows = con.execute(
        f"SELECT number, street, left(postcode, 5), lon, lat FROM '{ADDRESSES}' "
        "WHERE street IS NOT NULL"
    ).fetchall()
    keys = {}
    by_zip, by_name, by_base = {}, {}, {}
    for number, street, zipc, lon, lat in rows:
        k = keys.get(street)
        if k is None:
            k = keys[street] = street_key(street)
        m = re.match(r"\d+", number or "")
        rec = (int(m.group()) if m else None, lon, lat, zipc)
        by_zip.setdefault((k, zipc), []).append(rec)
        by_name.setdefault(k, []).append(rec)
        by_base.setdefault((base_key(k), zipc), []).append(rec + (k,))
    return by_zip, by_name, by_base


def lookup(number, key, zipc, by_zip, by_name, by_base):
    cands = by_zip.get((key, zipc))
    scope = "zip"
    if not cands:
        # same name, different street type, same zip (Tully Ln on file, Tully Rd on the ground)
        cands = by_base.get((base_key(key), zipc))
        if cands:
            key, scope = cands[0][4], "zip, street type differs"
    if not cands:
        # same street name anywhere nearby: only trust it when the zip prefix agrees
        cands = [r for r in by_name.get(key, []) if r[3] and r[3][:3] == zipc[:3]]
        scope = "area"
    if not cands and number is not None:
        # a misspelled street: a near name in the same zip that has this very house number (Kington Pike)
        names = [k for k in difflib.get_close_matches(key, sorted({k for k, z in by_zip if z == zipc}), 3, 0.85)
                 if any(r[0] == number for r in by_zip[k, zipc])]
        if names:
            cands, scope, key = by_zip[names[0], zipc], f"zip, spelled {key} on file", names[0]
    if not cands:
        return None, None, "none", ""
    if number is not None:
        hits = [r for r in cands if r[0] == number]
        if hits:
            r = hits[0]
            return r[1], r[2], "exact", f"{number} {key} ({scope} {r[3]})"
        numbered = [r for r in cands if r[0] is not None and r[0] % 2 == number % 2] or \
                   [r for r in cands if r[0] is not None]
        if numbered:
            r = min(numbered, key=lambda r: abs(r[0] - number))
            return r[1], r[2], "nearby", f"{r[0]} {key} ({scope} {r[3]})"
    cands = sorted(cands, key=lambda r: (r[1], r[2]))
    r = cands[len(cands) // 2]
    return r[1], r[2], "street", f"{key} ({scope} {r[3]})"


def main(src, dst):
    by_zip, by_name, by_base = load_index()
    rows = list(csv.DictReader(open(src, newline="")))
    counts = {}
    fields = list(rows[0].keys())
    for f in ("lat", "lon", "match", "matched_as"):
        if f not in fields:
            fields.append(f)
    for row in rows:
        if row.get("lat") and row.get("lon"):
            row["match"], row["matched_as"] = "override", ""
        else:
            number, name = split_street(row["street"])
            lon, lat, match, as_ = lookup(number, street_key(name), row["zip"][:5], by_zip, by_name, by_base)
            row["lon"] = f"{lon:.6f}" if lon is not None else ""
            row["lat"] = f"{lat:.6f}" if lat is not None else ""
            row["match"], row["matched_as"] = match, as_
        counts[row["match"]] = counts.get(row["match"], 0) + 1
    with open(dst, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print(len(rows), "rows:", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    for row in rows:
        if row["match"] not in ("exact", "override"):
            print(f"  {row['match']:7} {row['street']}, {row['city']} {row['zip']}  ->  {row['matched_as']}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
