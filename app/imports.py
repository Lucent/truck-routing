"""Taking in uploaded files: a new set of stops for the job, keeping the locations worked out before,
and past years' files for the archive. An import is solved afresh, except in the endgame when asked to keep the plan."""
import csv
import json
import shutil
import tempfile
import time
from email.parser import BytesParser
from pathlib import Path

import job as jobs
import plan
import work
from checks import keys, note_moves
from conf import ARCHIVE, JOBDIR
from job import Job


def keep_locations():
    """A stop the previous import had located keeps that spot when this import cannot find its address exactly,
    and always when the spot was typed in by hand: a location worked out once is not lost to a re-import."""
    job = Job(JOBDIR)
    keep = job.dir / "previous" / "stops.csv"
    if not keep.exists():
        return
    old = {c: r for r in csv.DictReader(open(keep, newline="")) if r["lat"] and r["lon"] for c in keys(r["items"])}
    for s in job.stops:
        o = next((old[c] for c in keys(s["items"]) if c in old), None)
        if o and (o["match"] == "override" or s["match"] in ("none", "street", "nearby") and o["match"] not in ("street", "nearby")):
            s["lat"], s["lon"], s["match"] = o["lat"], o["lon"], o["match"]
            s["matched_as"] = "kept from the earlier import" + (f": {o['matched_as']}" if o["matched_as"] else "")
    job.save_stops()


def carry_over():
    """The endgame's way to take an import: keep the previous plan. Every stop that is still there stays on its
    planned truck in its planned order; only new stops are slotted in, each where it adds the least driving.
    False if there was no plan to keep or the file is mostly different stops, which calls for a fresh solve."""
    job = Job(JOBDIR)
    keep = job.dir / "previous"
    if not (keep / "plan.json").exists():
        return False
    old = {r["id"]: r for r in csv.DictReader(open(keep / "stops.csv", newline=""))}
    # a stop is the same stop if it still carries any of the same items: labels differ between the
    # spreadsheet and the .est, and gain items as more are sold to the same address
    left = {c: s for s in job.active() for c in keys(s["items"])}
    total = len(job.active())
    job.routes = {t: [] for t in job.vehicles()}
    for t, ids in json.loads((keep / "plan.json").read_text())["routes"].items():
        for i in ids:
            s = next((left[c] for c in keys(old[str(i)]["items"]) if c in left), None)
            if s and int(t) in job.allowed(s):
                for c in keys(s["items"]):
                    left.pop(c, None)
                job.routes[int(t)].append(int(s["id"]))
    new = list({s["id"]: s for s in left.values()}.values())
    if len(new) > total / 2:
        return False
    for s in new:
        opts = plan.options(job, s["id"], top=99)
        # the cheapest truck with room, else the cheapest
        room = [o for o in opts if o["new_load"] <= float(job.config["capacity"]) + 1e-9]
        o = (room or opts)[0]
        plan.insert(job, s["id"], o["truck"], o["position"])
    job.save_plan()
    return True


def archive_save(content_type, body):
    message = BytesParser().parsebytes(b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + body)
    ARCHIVE.mkdir(exist_ok=True)
    for part in message.get_payload():
        data = part.get_payload(decode=True)
        target = ARCHIVE / Path(part.get_filename().replace("\\", "/")).name
        # same name, different file: keep both
        n = 1
        while target.exists() and target.read_bytes() != data:
            n += 1
            target = target.with_name(f"{Path(part.get_filename()).stem} ({n}){target.suffix}")
        target.write_bytes(data)


def import_stops(content_type, body):
    """Replace the job's stops with an uploaded routing spreadsheet, Streets & Trips .est file or stops CSV.
    Returns the form's mode: "solve" to solve every truck again, "fit" to keep the plan and fit in what is new."""
    message = BytesParser().parsebytes(b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + body)
    parts = {p.get_param("name", header="content-disposition"): p for p in message.get_payload()}
    part = parts["file"]
    with tempfile.TemporaryDirectory() as tmp:
        kind = Path(part.get_filename().lower()).suffix
        source = Path(tmp) / ("upload" + (kind if kind in (".est", ".xlsx") else ".csv"))
        source.write_bytes(part.get_payload(decode=True))
        if source.suffix != ".csv":
            # keep every uploaded source file for debugging the importer against real files
            kept = Path(JOBDIR) / "uploads" / f"{time.strftime('%Y%m%d-%H%M%S')}{source.suffix}"
            kept.parent.mkdir(parents=True, exist_ok=True)
            kept.write_bytes(source.read_bytes())
        if source.suffix != ".csv":
            work.run("convert", source, source.with_suffix(".csv"), Job(JOBDIR).config["trucks"])
            source = source.with_suffix(".csv")
        keep = Path(JOBDIR) / "previous"
        keep.mkdir(exist_ok=True)
        for name in ("stops.csv", "plan.json"):
            if (Path(JOBDIR) / name).exists():
                shutil.copy(Path(JOBDIR) / name, keep / name)
        jobs.new(JOBDIR, source)
    work.run("geocode", JOBDIR)
    keep_locations()
    note_moves()
    return parts["mode"].get_payload().strip()

