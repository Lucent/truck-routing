"""Past years: which years have a file in the archive, and building each into a job of its own."""
import csv
import json
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import job as jobs
import work
from conf import ARCHIVE, YEARDIR

YEARS = {}
YEAR_BUSY = set()


def years():
    """Past years on file, newest first: {year: its .est}. A year with several files is shown from
    the one Streets & Trips saved last."""
    if not ARCHIVE.exists():
        return {}
    key = ARCHIVE.stat().st_mtime
    if key not in YEARS:
        import olefile
        last = {}
        for f in ARCHIVE.glob("*.est"):
            ole = olefile.OleFileIO(str(f))
            saved = ole.get_metadata().last_saved_time
            ole.close()
            if saved.year not in last or saved > last[saved.year][0]:
                last[saved.year] = (saved, f)
        YEARS.clear()
        YEARS[key] = {y: f for y, (_, f) in sorted(last.items(), reverse=True)}
    return YEARS[key]


def build_year(y):
    """Write the job folder for a past year from its archived .est. Pins 218-229 are trucks 1-12;
    286 and 287 are the lettered routes S and T, kept as S routes after the trucks; any other pin rides no truck."""
    with tempfile.TemporaryDirectory() as tmp:
        table = Path(tmp) / "pins.csv"
        work.run("convert", years()[y], table)
        pins = list(csv.DictReader(open(table, newline="")))
    rows = []
    for r in pins:
        if r["street"].startswith("701 Henley") or "Convention Center" in r["items"]:
            continue
        row = dict.fromkeys(jobs.FIELDS, "")
        row.update({k: r[k] for k in jobs.FIELDS if r.get(k)})
        row["pin_placed"] = r["placed"]
        symbol = int(r["pin_symbol"] or 0)
        if 218 <= symbol <= 229:
            # the numbered pins run on past 10: 2015 was drawn with pins 2 to 11
            row["was_truck"] = str(symbol - 217)
        elif symbol in (286, 287):
            row["special"] = "S" if symbol == 286 else "T"
        else:
            row["truck"] = "x"
        row["id"] = str(len(rows) + 1)
        rows.append(row)
    # the lettered routes are numbered after the last numbered truck that year, at least 10
    trucks = max([10] + [int(r["was_truck"]) for r in rows if r["was_truck"]])
    lettered = sorted({r["special"] for r in rows if r["special"]})
    for r in rows:
        if r["special"]:
            r["was_truck"], r["special"] = str(trucks + 1 + lettered.index(r["special"])), "1"
    jobs.write_stops(YEARDIR / str(y), rows)
    # this year's special item codes mean nothing in another year
    config = dict(jobs.DEFAULT_CONFIG, trucks=trucks, special_trucks=len(lettered), special_items=[],
                  route_names={str(trucks + 1 + n): f"Route {letter}" for n, letter in enumerate(lettered)})
    (YEARDIR / str(y) / "config.json").write_text(json.dumps(config, indent=1))


def start_year(y):
    """Build a past year in the background and order each truck's own stops into its best loop; the
    year's page shows progress until the plan exists."""
    if y in YEAR_BUSY:
        return
    YEAR_BUSY.add(y)

    def run():
        try:
            build_year(y)
            work.run("geocode", YEARDIR / str(y))
            subprocess.run([sys.executable, str(Path(__file__).with_name("plan.py")), "solve", str(YEARDIR / str(y)),
                            "--seconds", "30", "--as-drawn"], stdout=subprocess.DEVNULL)
        finally:
            YEAR_BUSY.discard(y)
    threading.Thread(target=run, daemon=True).start()

