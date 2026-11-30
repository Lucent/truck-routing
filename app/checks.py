"""The location safeguard: which stops' locations deserve a look, and what has been approved or moved."""
import csv
import json
import math
import re

import job as jobs
from conf import JOBDIR
from job import Job


def meters(a, b):
    """Distance between two (lat, lon) pairs of strings."""
    (la, lo), (lb, lob) = [(float(x), float(y)) for x, y in (a, b)]
    return math.hypot((la - lb) * 111000, (lo - lob) * 111000 * math.cos(math.radians(la)))


def far(m):
    """A distance in meters, said in feet up to a fifth of a mile and in miles beyond."""
    feet = m / 0.3048
    return f"{round(feet, -1):,.0f} feet" if feet < 1056 else f"{feet / 5280:.1f} miles"


def previous(job):
    """Where stops were before an import moved them, by item code. The spot is remembered until the stop is
    corrected or approved, so a warning nobody has dealt with survives further imports."""
    path = job.dir / "moved.json"
    return json.loads(path.read_text()) if path.exists() else {}


def note_moves():
    """After an import: remember the earlier spot of every stop that is now more than 150 m from it."""
    job = Job(JOBDIR)
    keep = job.dir / "previous" / "stops.csv"
    if not keep.exists():
        return
    old = {c: r for r in csv.DictReader(open(keep, newline="")) if r["lat"] and r["lon"] for c in keys(r["items"])}
    moved = previous(job)
    for s in job.stops:
        o = next((old[c] for c in keys(s["items"]) if c in old), None)
        if o and s["lat"] and meters((s["lat"], s["lon"]), (o["lat"], o["lon"])) > 150:
            moved.setdefault(keys(s["items"])[0], {"lat": o["lat"], "lon": o["lon"]})
    (job.dir / "moved.json").write_text(json.dumps(moved, indent=1))


def fingerprint(s):
    """What an approval covers: this address at this spot. Either changing asks again."""
    return "|".join((s["street"], s["zip"], s["lat"], s["lon"]))


def approved(job):
    path = job.dir / "approved.json"
    return json.loads(path.read_text()) if path.exists() else {}


def concerns(job, s, before):
    """Reasons to doubt where a stop is located, as sentences. Hand-set locations are trusted."""
    if not (s["lat"] and s["lon"]):
        return ["Address not found: it is on no truck until it has a location."]
    if s["match"] == "override":
        return []
    out = []
    here = (s["lat"], s["lon"])
    if not re.match(r"\s*\d", s["street"]):
        out.append("No house number: the driver has only the street.")
    if s["match"] in ("nearby", "street", "est", "pin"):
        out.append({"nearby": "House number not in the address data; the nearest number on the street is used.",
                    "street": "Only the street was found; the middle of it is used.",
                    "est": "Address not matched; the Streets & Trips pin is used.",
                    "pin": "Address not matched; a pin dropped by hand is used."}[s["match"]])
    # a pin someone dropped is a deliberate claim about the house; one Streets & Trips placed is only roughly right
    elif s["pin_lat"] and meters(here, (s["pin_lat"], s["pin_lon"])) > (150 if s["pin_placed"] else 500):
        out.append(f"The address point is {far(meters(here, (s['pin_lat'], s['pin_lon'])))} from the "
                   f"{'pin dropped by hand' if s['pin_placed'] else 'Streets & Trips pin'}.")
    o = next((before[c] for c in keys(s["items"]) if c in before), None)
    if o and meters(here, (o["lat"], o["lon"])) > 150:
        out.append(f"Moved {far(meters(here, (o['lat'], o['lon'])))} from where the last import had it.")
    return out


def checks(job):
    """Stops whose location deserves a look and has not been approved as it stands."""
    before, ok = previous(job), approved(job)
    found = [(s, concerns(job, s, before)) for s in job.stops if s["truck"].strip().lower() != "x"]
    return [(s, why) for s, why in found if why and ok.get(keys(s["items"])[0]) != fingerprint(s)]


def keys(label):
    """What identifies a stop across imports: its item codes, or the whole label if it has none."""
    return jobs.codes(label) or [label.strip()]


