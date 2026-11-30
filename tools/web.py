"""Local web front end for one delivery job.

usage: web.py JOBDIR [PORT]        then open http://localhost:8000

Listens on this machine only unless HOST is set. If PASSWORD is set, every request
must carry it as the HTTP Basic password (any user name); the Docker deployment
requires it because the tunnel makes the page reachable from the internet.
Every page is rebuilt from the job's files on each request, so edits made to
stops.csv or config.json by hand show up on reload. PDFs are rewritten on request
whenever the plan is newer than the printout. A missing JOBDIR starts as an empty job.
"""
import base64
import csv
import json
import math
import shutil
import hmac
import os
import re
import sys
import subprocess
import tempfile
import threading
import time
from email.parser import BytesParser
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote

import job as jobs
import map as maps
import plan
from job import Job

JOBDIR = sys.argv[1]
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8000
HOST = os.environ.get("HOST", "127.0.0.1")
PASSWORD = os.environ.get("PASSWORD", "")

IMPORT = """<form method="post" action="/import" enctype="multipart/form-data">
<label>Import stops <input type="file" name="file" accept=".xlsx,.est,.csv" required onchange="this.form.requestSubmit()"></label>
the routing spreadsheet (.xlsx, its Delivery tab), a Streets &amp; Trips .est file or a stops CSV; replaces every stop. The plan carries over, with new pins slotted in; a first import solves
</form>"""

STYLE = """
:root { font-family: system-ui; color-scheme: light; }
:root:has(#dark:checked) { color-scheme: dark; }
/* one content column; the header and the print bar run edge to edge and pad themselves in to it */
:root { --column: 75rem; --gutter: max(1rem, calc((100vw - var(--column)) / 2)); --brand: #1f4d3a; }
body { margin: 0; }
main { padding: 0 var(--gutter) 3em; }
header { display: flex; flex-wrap: wrap; align-items: center; gap: .5em 2em; padding: .8em var(--gutter); background: var(--brand); color: white; }
header a { color: inherit; }
header > a:first-child { display: flex; align-items: center; gap: .6em; text-decoration: none; }
header svg { block-size: 2.4em; }
header strong { display: block; font-size: 1.4em; }
header nav { flex: 1; }
header form { margin: 0; }
header select { font: inherit; padding: .3em .5em; }
nav { display: flex; flex-wrap: wrap; gap: .25em 1.2em; }
body > nav { padding: .6em var(--gutter); border-block-end: 1px solid GrayText; }
h2 { margin-block: 1.6em .5em; }

/* the hand check: the list on one side, on the other a map of the checked row's spots */
.checks { display: grid; grid-template-columns: minmax(0, 1fr) minmax(18em, 26em); gap: 1em; align-items: start; }
#spot { position: sticky; inset-block-start: 1em; overflow: hidden; block-size: 26em; margin: 0; border: 1px solid GrayText; }
#spot-canvas { position: absolute; inset: 0; }
/* each spot is a shape with its name beside it: the location in use a disc, a pin a ring, the last import a square */
#spot > [data-lon] { position: absolute; z-index: 1; translate: -50% -50%; inline-size: .9em; block-size: .9em; box-sizing: border-box; border: .2em solid CanvasText; border-radius: 1em; outline: 2px solid Canvas; background: CanvasText; }
#spot > [data-kind=pin] { background: Canvas; }
#spot > [data-kind=before] { border-radius: 0; background: Canvas; }
#spot span { position: absolute; inset-inline-start: 1.2em; inset-block-start: -.6em; padding-inline: .3em; border: 1px solid CanvasText; background: Canvas; white-space: nowrap; }
#spot > [data-kind=pin] span { inset-block-start: .7em; }
#spot > [data-kind=before] span { inset-block-start: -1.9em; }
/* controls take the page's text instead of the browser's smaller control font, with room to hit */
button, input, textarea { font: inherit; }
input, textarea { padding: .4em .5em; }
button, ::file-selector-button { padding: .6em 1.3em; font-weight: 600; cursor: pointer; }
form { margin-block: 1em; }
/* browsers take dropped files only on the file input itself, so the input is the big dashed box */
.drop { display: grid; gap: .5em; font-weight: 600; }
.drop input { padding: 5em 1em; border: 3px dashed GrayText; border-radius: 1em; }
progress { inline-size: min(30em, 60vw); block-size: 1.5em; vertical-align: middle; }
table { border-collapse: collapse; }
/* each route a column in its truck's color; a stop moving in is marked, one moving out struck through */
.routes { display: grid; grid-template-columns: repeat(auto-fill, minmax(15em, 1fr)); gap: 1em; align-items: start; }
.routes section, .since section { border: 1px solid GrayText; }
.routes h3 { margin: 0; padding: .4em .7em; background: var(--c); color: var(--ink); }
.routes h3 a { color: inherit; }
.routes p, .routes ol, .routes ul { margin: .5em .7em; }
.routes ol, .routes ul { padding-inline-start: 1.5em; }
.leaving { list-style: none; padding-inline-start: 0; }
ins { text-decoration: none; font-weight: bold; background: color-mix(in srgb, Mark 60%, transparent); }
del { color: GrayText; }
.since { display: grid; grid-template-columns: repeat(auto-fill, minmax(18em, 1fr)); gap: 1em; align-items: start; }
.since h3 { margin: 0; padding: .4em .7em; }
.since ul, .since p { margin: 0 .7em .7em; }
.moves li { padding-block: .25em; border-inline-start: .4em solid var(--c); padding-inline-start: .5em; margin-block: .3em; }
th, td { padding: .3em .7em; text-align: start; border-block-end: 1px solid color-mix(in srgb, GrayText 35%, transparent); }
.n { text-align: end; font-variant-numeric: tabular-nums; }
tr[data-truck] > :first-child, #map a { background: var(--c); color: var(--ink); }
tr[data-truck] > :first-child a { color: inherit; }
form.fields { display: grid; grid-template-columns: max-content minmax(0, 24em); gap: .5em 1em; align-items: baseline; justify-content: start; }
form.fields button { grid-column: 2; justify-self: start; }

#map { position: relative; overflow: hidden; block-size: 80vh; margin-block: 1em; margin-inline: 0; border: 1px solid GrayText; }
#canvas { position: absolute; inset: 0; }
#map > [data-lon] { position: absolute; z-index: 1; translate: -50% -50%; }
/* a stop is a plain dot in its truck's color; pointing at a truck turns its dots into numbered bubbles (map.css) */
#map a { inline-size: .8em; block-size: .8em; overflow: hidden; color: transparent; line-height: 1.5; border-radius: 1em; outline: 1.5px solid Canvas; text-align: center; text-decoration: none; font-weight: bold; }
#map b { padding-inline: .3em; border: 2px solid CanvasText; background: Canvas; }
[popover=hint] { position-area: block-start; position-try-fallbacks: flip-block, flip-inline; inset: auto; margin: .5em; }
"""

THEME = """<script>
{
	// the checkbox is the theme state; restore it before the page paints
	const dark = document.getElementById("dark");
	const saved = localStorage.getItem("Theme");
	dark.checked = saved === "Dark" || (matchMedia("(prefers-color-scheme: dark)").matches && saved !== "Light");
	dark.addEventListener("change", () => localStorage.setItem("Theme", dark.checked ? "Dark" : "Light"));
}
</script>"""

MAPS = {}
ROOT = Path(__file__).resolve().parent.parent
KINDS = {".mjs": "text/javascript", ".js": "text/javascript", ".css": "text/css", ".json": "application/json",
         ".png": "image/png", ".pbf": "application/x-protobuf"}


SOLVING = {}    # while a solve runs in the background: "since" and "until", as epoch seconds
SOLVE_LOCK = threading.Lock()


def start_solve():
    """Solve in the background so no web request waits on it: Cloudflare drops an origin after 100 seconds.
    The solve runs as its own process because OR-Tools holds the interpreter lock for the whole search,
    which in a thread would stall every page until it finished."""
    if not SOLVE_LOCK.acquire(blocking=False):
        return
    job = Job(JOBDIR)
    seconds = int(float(job.config["solve_minutes"]) * 60)
    SOLVING.update(since=time.time(), until=time.time() + seconds)

    def run():
        try:
            job.geocode()
            if job.active():
                subprocess.run([sys.executable, str(ROOT / "tools" / "plan.py"), "solve", JOBDIR, "--seconds",
                                str(seconds - 10)], stdout=subprocess.DEVNULL)
        finally:
            SOLVING.clear()
            SOLVE_LOCK.release()
    threading.Thread(target=run, daemon=True).start()


def meters(a, b):
    """Distance between two (lat, lon) pairs of strings."""
    (la, lo), (lb, lob) = [(float(x), float(y)) for x, y in (a, b)]
    return math.hypot((la - lb) * 111000, (lo - lob) * 111000 * math.cos(math.radians(la)))


def far(m):
    """A distance in meters, said in feet up to a fifth of a mile and in miles beyond."""
    feet = m / 0.3048
    return f"{round(feet, -1):,.0f} feet" if feet < 1056 else f"{feet / 5280:.1f} miles"


def marks(job, s, before):
    """The spots worth comparing for one stop, as map marks: where it is located now, the .est pin
    if that is somewhere else, and where the last import had it if it moved."""
    used = {"exact": "Address point", "nearby": "Nearest house number", "street": "Middle of the street",
            "est": "Streets & Trips pin", "pin": "Pin dropped by hand", "override": "Set by hand"}[s["match"]]
    spots = [("used", used + ", in use", s["lat"], s["lon"])]
    if s["pin_lat"] and (s["pin_lat"], s["pin_lon"]) != (s["lat"], s["lon"]):
        spots.append(("pin", "Pin dropped by hand" if s["pin_placed"] else "Streets & Trips pin", s["pin_lat"], s["pin_lon"]))
    o = next((before[c] for c in keys(s["items"]) if c in before), None)
    if o and meters((s["lat"], s["lon"]), (o["lat"], o["lon"])) > 150:
        spots.append(("before", "Last import", o["lat"], o["lon"]))
    return "".join(f'<b data-stop="{s["id"]}" data-kind="{kind}" data-lon="{lon}" data-lat="{lat}"><span>{label}</span></b>'
                   for kind, label, lat, lon in spots)


def spot_map(inner):
    return (f'<figure id="spot"><div id="spot-canvas"></div>{inner}</figure>'
            '<script type="module" src="/static/spot.js"></script>')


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


def checklist(job):
    rows = checks(job)
    if not rows:
        return ""
    before = previous(job)
    located = [s for s, _ in rows if s["lat"]]
    out = [f'<h2>Locations to check ({len(rows)})</h2><p>Pick a stop to see its spots on the map. Correct sets the spot '
           'by hand; Approve accepts it as it is. Either is remembered across imports until the address or the spot changes.</p>'
           '<section class="checks"><table><thead><tr><th>Stop<th>Address<th>Why<th><tbody>']
    for s, why in rows:
        approve = (f'<form method="post" action="/approve"><button name="id" value="{s["id"]}">Approve</button></form>'
                   if s["lat"] else "")
        # the checked radio is which stop the map shows
        pick = (f'<input type="radio" name="check" value="{s["id"]}"{" checked" if s is located[0] else ""}> '
                if s["lat"] else "")
        out.append(f'<tr><td><label>{pick}<b>{escape(s["items"])}</b></label>'
                   f'<td>{escape(s["street"])}, {escape(s["city"])} {escape(s["zip"])}'
                   f'<td>{"<br>".join(escape(w) for w in why)}<td><a href="/place/{s["id"]}">Correct</a> {approve}')
    out.append("</table>")
    if located:
        out.append(spot_map("".join(marks(job, s, before) for s in located)))
    return "\n".join(out) + "</section>"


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


def keys(label):
    """What identifies a stop across imports: its item codes, or the whole label if it has none."""
    return jobs.codes(label) or [label.strip()]


def carry_over():
    """After an import, keep the previous plan: every pin that is still there stays on its planned truck in
    its planned order, so the same moves are asked for again; only new pins, and pins the user re-drew onto
    a truck nobody suggested, are slotted in where they add the least driving. False if there was no plan
    to keep or the file is mostly different pins, which calls for a fresh solve."""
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
            o = old[str(i)]
            s = next((left[c] for c in keys(o["items"]) if c in left), None)
            # still drawn where it was, or moved exactly as suggested
            if s and int(t) in job.allowed(s) and s["was_truck"] in (o["was_truck"], t):
                for c in keys(s["items"]):
                    left.pop(c, None)
                job.routes[int(t)].append(int(s["id"]))
    new = list({s["id"]: s for s in left.values()}.values())
    if len(new) > total / 2:
        return False
    for s in new:
        opts = plan.options(job, s["id"], top=99)
        # the truck it was drawn on; failing that the cheapest truck with room, then the cheapest
        room = [o for o in opts if o["new_load"] <= float(job.config["capacity"]) + 1e-9]
        o = ([o for o in opts if str(o["truck"]) == s["was_truck"]] or room or opts)[0]
        plan.insert(job, s["id"], o["truck"], o["position"])
    job.save_plan()
    return True


def page(job, title, body, year="", refresh=False):
    # the year select is navigation: this year is the job, an earlier year is its archived file
    pick = "".join(f'<option value="{y}"{" selected" if str(y) == str(year) else ""}>{y}</option>' for y in years())
    pick = (f'<form action="/year"><select name="y" aria-label="Year" onchange="this.form.requestSubmit()">'
            f'<option value="">{time.localtime().tm_year}, this year</option>{pick}</select></form>')
    used = [m["truck"] for m in plan.metrics(job) if m["stops"]] if job.routes and not year else []
    prints = ('<a href="/pdf/load-sheets.pdf">Load sheets</a> <a href="/pdf/pick-list.pdf">Pick list</a> '
              '<a href="/pdf/overview-map.pdf">Map</a> <a href="/pdf/route-maps.pdf">Route maps</a> <span>Truck packets: '
              + " ".join(f'<a href="/pdf/truck-{t:02d}.pdf">{job.label(t)}</a>' for t in used) + "</span>") if used else ""
    return (f'<!DOCTYPE html>\n<html lang="en">\n <head>\n  <meta charset="utf-8">\n'
            f'  <meta name="viewport" content="width=device-width">\n  <title>{escape(title)}</title>\n'
            + ('  <meta http-equiv="refresh" content="15">\n' if SOLVING or refresh else "") +
            f'  <link rel="stylesheet" href="/static/maplibre-gl.css">\n'
            f'  <style>{STYLE}{maps.css()}</style>\n </head>\n <body>\n'
            f'<header><a href="/"><svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" '
            f'd="M12 1 6.5 8.5h3L5 15h4l-3.5 5H11v3h2v-3h5.5L15 15h4l-4.5-6.5h3z"/></svg>'
            f'<span><strong>Fantasy of Trees</strong>Delivery routing</span></a>'
            f'{pick}<nav aria-label="Pages"><a href="/">Routes</a> <a href="/archive">Past years\' files</a></nav>'
            f'<label><input type="checkbox" id="dark"> Dark</label></header>\n{THEME}\n'
            + (f'<nav aria-label="Printouts">Print: {prints}</nav>\n' if used else "") +
            f'<main>\n{body}\n</main>\n </body>\n</html>\n')


def stamp(job):
    return tuple((job.dir / f).stat().st_mtime for f in ("plan.json", "stops.csv", "config.json"))


def moved(job):
    """(stop, drawn truck, planned truck, position) for each stop the plan puts on a truck other than its drawn
    one. A pin with no truck icon has drawn truck 0: it needs the planned truck's icon. Special deliveries
    from an .est carry the special icon, which does not say which S route, so they are never moves; from the
    spreadsheet they have a drawn S route like any other stop."""
    return sorted(((s, int(s["was_truck"] or 0), t, n) for t, ids in job.routes.items()
                   for n, s in enumerate(map(job.stop, ids), start=1)
                   if not (job.special(s) and not s["was_truck"]) and int(s["was_truck"] or 0) != t),
                  key=lambda m: (m[1], m[2], m[3]))


def drawn(job, truck):
    return f"truck <b>{job.label(truck)}</b>" if truck else "<b>no truck</b>"


def moves(job):
    """The pins to re-icon in the .est, each with where it lands in its new route."""
    rows = moved(job)
    if not rows:
        return "<p>Every stop is on the truck its source drew it on.</p>"
    out = [f'<h2>Moves to make</h2><p>{len(rows)} stops change truck. Make these in the spreadsheet (Route #) or the .est, import it again, '
           'and the next solve starts from them.</p><ol class="moves">']
    for s, a, t, n in rows:
        ids = job.routes[t]
        after = escape(job.stop(ids[n - 2])["items"]) if n > 1 else "leaving the convention center"
        before = escape(job.stop(ids[n])["items"]) if n < len(ids) else "back to the convention center"
        out.append(f'<li data-truck="{t}">Move <a href="/place/{s["id"]}"><b>{escape(s["items"])}</b></a> '
                   f'from {drawn(job, a)} to truck <b>{job.label(t)}</b>, as stop {n} of {len(ids)}: '
                   f'after {after}, before {before}</li>')
    return "\n".join(out) + "</ol>"


def since_last(job):
    """What changed between the previous import and this one, matching pins by their label."""
    keep = job.dir / "previous"
    if not (keep / "stops.csv").exists():
        return ""
    old = {r["id"]: r for r in csv.DictReader(open(keep / "stops.csv", newline=""))}
    old_plan = json.loads((keep / "plan.json").read_text())["routes"] if (keep / "plan.json").exists() else {}
    suggested = {old[str(i)]["items"]: int(t) for t, ids in old_plan.items() for i in ids
                 if not job.special(old[str(i)]) and int(old[str(i)]["was_truck"] or 0) != int(t)}
    main = lambda label: keys(label)[0]
    suggested = {main(k): v for k, v in suggested.items()}
    was = {main(r["items"]): r["was_truck"] for r in old.values()}
    now = {main(s["items"]): s for s in job.stops}
    made, todo, unexpected = [], [], []
    for label, s in now.items():
        if label not in was or s["was_truck"] == was[label] and label not in suggested:
            continue
        a, b = was[label], s["was_truck"]
        if label in suggested and b == str(suggested[label]):
            made.append(f"<li>{escape(label)}: {a or 'no truck'} → {b}</li>")
        elif label in suggested:
            todo.append(f"<li>{escape(label)}: suggested {a or 'no truck'} → {suggested[label]}, now on {b or 'no truck'}</li>")
        else:
            unexpected.append(f"<li>{escape(label)}: {a or 'no truck'} → {b or 'no truck'}</li>")
    added = [escape(label) for label in now if label not in was]
    gone = [escape(label) for label in was if label not in now]
    parts = [("Moves made", made), ("Suggested but not made", todo), ("Changed without a suggestion", unexpected)]
    out = ['<h2>Since the last import</h2><div class="since">']
    for title, items in parts:
        out.append(f"<section><h3>{title} ({len(items)})</h3>" + (f"<ul>{''.join(items)}</ul>" if items else "<p>None.</p>")
                   + "</section>")
    out.append("</div>")
    if added or gone:
        out.append(f"<p>New pins: {', '.join(added) or 'none'}. Pins gone: {', '.join(gone) or 'none'}.</p>")
    out.append("<p>The plan was carried over from the last import: new pins were slotted in where they add the least "
               "driving and nothing else moved. Re-solve every truck, below, reworks the whole plan.</p>")
    return "\n".join(out)


def routes(job):
    """Every truck's stops in driving order. A stop moving in is marked; one moving out is struck through where it was."""
    leaving = {}
    for s, a, t, n in moved(job):
        leaving.setdefault(a, []).append((s, t))
    out = ['<h2>Routes</h2><div class="routes">']
    for m in plan.metrics(job):
        t = m["truck"]
        items = []
        for i in m["ids"]:
            s = job.stop(i)
            came = not (job.special(s) and not s["was_truck"]) and int(s["was_truck"] or 0) != t
            label = f'<a href="/place/{i}">{escape(s["items"])}</a>'
            items.append(f"<li><ins>{label}</ins> from {job.label(s['was_truck']) if s['was_truck'] else 'no truck'}</li>"
                         if came else f"<li>{label}</li>")
        gone = "".join(f'<li><del>{escape(s["items"])}</del> to {job.label(b)}</li>' for s, b in leaving.get(t, []))
        out.append(f'<section data-truck="{t}"><h3><a href="/truck/{t}">Truck {job.label(t)}</a></h3>'
                   f'<p>{m["stops"]} stops, {plan.hm(m["total"])}, load {loaded(job, m["load"])}</p>'
                   f'<ol>{"".join(items)}</ol>' + (f'<ul class="leaving">{gone}</ul>' if gone else "") + "</section>")
    return "\n".join(out) + "</div>"


def loaded(job, load):
    """A load, marked when it is past what a truck holds."""
    return f"<mark>{load:g}</mark>" if load > float(job.config["capacity"]) + 1e-9 else f"{load:g}"


def listing(title, stops):
    return f"<h2>{title}</h2><ul>" + "".join(
        f'<li><a href="/place/{s["id"]}">{escape(s["items"])}</a>: {escape(s["street"])}, {escape(s["city"])}</li>'
        for s in stops) + "</ul>"


def index(job):
    out = []
    out.append(checklist(job))
    if SOLVING:
        total, spent = SOLVING["until"] - SOLVING["since"], time.time() - SOLVING["since"]
        out.append(f'<p><label><strong>Solving</strong> <progress id="solving" max="{total:.0f}" value="{spent:.0f}"></progress></label> '
                   f'<output for="solving"></output> This page reloads itself; any plan below is the previous one until then.</p>'
                   """<script>
{
	// the bar is the state: it advances a second at a time between the page's own reloads
	const bar = document.getElementById("solving");
	const left = bar.labels[0].nextElementSibling;
	const tick = () => {
		const seconds = Math.max(0, bar.max - bar.value);
		left.value = seconds ? `${Math.floor(seconds / 60)}:${String(Math.round(seconds % 60)).padStart(2, "0")} left.` : "Finishing.";
		if (bar.value >= bar.max + 3) location.reload();
		bar.value += 1;
	};
	tick();
	setInterval(tick, 1000);
}
</script>""")
    if job.unroutable():
        out.append(listing("No road route to these locations", job.unroutable()))
    out.append(since_last(job))
    if not job.stops:
        out.append("<p>No stops yet.</p>" + IMPORT)
        return page(job, "Fantasy of Trees", "\n".join(out))
    if not job.routes:
        out.append(f'<p>{len(job.active())} stops, no plan yet.</p>'
                   '<form method="post" action="/solve"><button>Solve</button> runs in the background for the minutes set under Trucks</form>')
        out.append(settings(job) + "<h2>Start over</h2>" + IMPORT)
        return page(job, "Fantasy of Trees", "\n".join(out))
    if job.unassigned():
        out.append(listing("Not on a truck yet", job.unassigned()))
    ms = plan.metrics(job)
    used = [m["total"] for m in ms if m["stops"]]
    out.append(moves(job))
    out.append(routes(job))
    out.append('<h2>Totals</h2><table><thead><tr><th class="n">Truck<th class="n">Stops<th class="n">Load<th class="n">Driving'
               '<th class="n">Total<th class="n">Miles<th>Area<th>Print<tbody>')
    for m in ms:
        packet = f'<a href="/pdf/truck-{m["truck"]:02d}.pdf">Packet</a>' if m["stops"] else ""
        out.append(f'<tr data-truck="{m["truck"]}"><td class="n"><a href="/truck/{m["truck"]}"><b>{job.label(m["truck"])}</b></a>'
                   f'<td class="n">{m["stops"]}<td class="n">{loaded(job, m["load"])}'
                   f'<td class="n">{plan.hm(m["drive"])}<td class="n">{plan.hm(m["total"])}'
                   f'<td class="n">{m["miles"]:.0f}<td>{escape(plan.area(job, m["ids"]))}<td>{packet}')
    out.append(f'<tfoot><tr><th class="n">All<th class="n">{sum(m["stops"] for m in ms)}'
               f'<th class="n">{sum(m["load"] for m in ms):g}<th class="n">{plan.hm(sum(m["drive"] for m in ms))}'
               f'<th class="n">{plan.hm(sum(m["total"] for m in ms))}<th class="n">{sum(m["miles"] for m in ms):.0f}'
               f'<th colspan="2">longest {plan.hm(max(used))}, shortest {plan.hm(min(used))}</table>')
    out.append(f'<p>Total counts {job.config["minutes_per_stop"]} minutes at each stop. '
               f'Each truck holds {job.config["capacity"]}; a <mark>marked</mark> load is past that. Point at a truck or a stop to single out its route.</p>')
    key = stamp(job)
    if key not in MAPS:
        MAPS.clear()
        MAPS[key] = maps.html(job)
    out.append(MAPS[key])
    out.append("""<h2>Add a late stop</h2>
<form class="fields" method="post" action="/add">
<label for="items">Items</label><input id="items" name="items" required placeholder="A-9, TT-5">
<label for="street">Street address</label><input id="street" name="street" required>
<label for="city">City</label><input id="city" name="city" value="Knoxville">
<label for="zip">ZIP</label><input id="zip" name="zip" required inputmode="numeric" size="6">
<button>Find where it fits</button>
</form>""")
    out.append(settings(job))
    out.append('<h2>Start over</h2><form method="post" action="/solve"><button>Re-solve every truck</button> '
               'reassigns and reorders everything except stops fixed to a truck, starting from the drawn trucks</form>' + IMPORT)
    return page(job, "Fantasy of Trees", "\n".join(out))


def settings(job):
    c = job.config
    return f"""<h2>Trucks</h2>
<form class="fields" method="post" action="/settings">
<label for="trucks">Regular trucks</label><input id="trucks" name="trucks" type="number" min="1" value="{c["trucks"]}" required>
<label for="special_trucks">S routes</label><input id="special_trucks" name="special_trucks" type="number" min="0" value="{c["special_trucks"]}" required>
<label for="minutes_per_stop">Minutes at each stop</label><input id="minutes_per_stop" name="minutes_per_stop" type="number" min="0" value="{c["minutes_per_stop"]}" required>
<label for="move_minutes">Move a drawn stop only to save</label><input id="move_minutes" name="move_minutes" type="number" min="0" value="{c["move_minutes"]}" required>
<label for="solve_minutes">Solve for minutes</label><input id="solve_minutes" name="solve_minutes" type="number" min="1" step="any" value="{c["solve_minutes"]}" required>
<label for="solve_cores">Parallel searches</label><input id="solve_cores" name="solve_cores" type="number" min="1" max="16" value="{c["solve_cores"]}" required>
<label for="capacity">Each truck holds</label><input id="capacity" name="capacity" type="number" min="0" step="any" value="{c["capacity"]}" required>
<label for="sizes">Truck space per item</label><input id="sizes" name="sizes" value="{escape(", ".join(f"{k} {v:g}" for k, v in c["sizes"].items()))}" required>
<label for="special_items">Special deliveries</label><textarea id="special_items" name="special_items" rows="3">{escape(", ".join(c["special_items"]))}</textarea>
<button>Save</button>
</form>
<p>Truck space is by item-code prefix, with <code>default</code> for every other prefix. Moving a drawn stop is in minutes of driving saved: 0 lets the solver redraw every truck, a large
number keeps every stop on the truck its .est pin gave it. Stops carrying any of these item codes, or imported on the special-delivery pin, ride only the S routes, split
between them however is shortest. Takes effect at the next solve.</p>"""


ARCHIVE = Path(JOBDIR).parent / "archive"


YEARS = {}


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


YEARDIR = Path(JOBDIR).parent / "years"
YEAR_BUSY = set()


def build_year(y):
    """Write the job folder for a past year from its archived .est. Pins 218-229 are trucks 1-12;
    286 and 287 are the lettered routes S and T, kept as S routes after the trucks; any other pin rides no truck."""
    import est_to_csv
    with tempfile.TemporaryDirectory() as tmp:
        table = Path(tmp) / "pins.csv"
        est_to_csv.main(str(table), [str(years()[y])])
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
            Job(YEARDIR / str(y)).geocode()
            subprocess.run([sys.executable, str(ROOT / "tools" / "plan.py"), "solve", str(YEARDIR / str(y)),
                            "--seconds", "30", "--as-drawn"], stdout=subprocess.DEVNULL)
        finally:
            YEAR_BUSY.discard(y)
    threading.Thread(target=run, daemon=True).start()


def year(job, y):
    """A past year from its archived file: every stop on the truck it was drawn on, each truck's stops
    ordered into the shortest loop from the convention center and back."""
    source = years()[y]
    folder = YEARDIR / str(y)
    if not ((folder / "plan.json").exists() and (folder / "stops.csv").stat().st_mtime >= source.stat().st_mtime):
        start_year(y)
        return page(job, str(y), f"<h1>{y}</h1><p><strong>Working out {y}'s routes</strong> from "
                    f"<i>{escape(source.name)}</i>: locating every stop, then ordering each truck's stops into its "
                    "best loop. About a minute. This page reloads itself.</p>", year=y, refresh=True)
    shown = Job(folder)
    used = [m for m in plan.metrics(shown) if m["stops"]]
    name = {int(t): n for t, n in shown.config["route_names"].items()}
    out = [f"<h1>{y}</h1>",
           f'<p>{len(shown.active())} deliveries on {len(used)} routes from <i>{escape(source.name)}</i>. Every stop is on '
           f'the truck it was drawn on; each truck drives its stops in the shortest loop. Together: '
           f'{plan.hm(sum(m["drive"] for m in used))} driving, {sum(m["miles"] for m in used):.0f} miles, longest route '
           f'{plan.hm(max(m["total"] for m in used))} and shortest {plan.hm(min(m["total"] for m in used))} counting '
           f'{shown.config["minutes_per_stop"]} minutes at each stop.</p>']
    out.append(maps.html(shown, href="#route-{}"))
    out.append('<h2>Routes</h2><div class="routes">')
    for m in used:
        if m["stops"]:
            out.append(f'<section data-truck="{m["truck"]}" id="route-{m["truck"]}"><h3>{name.get(m["truck"], "Truck %d" % m["truck"])}</h3>'
                       f'<p>{m["stops"]} stops, {plan.hm(m["drive"])} driving, {plan.hm(m["total"])} total, '
                       f'{m["miles"]:.0f} miles</p><ol>' + "".join(
                           f'<li><b>{escape(s["items"])}</b><br>{escape(s["street"])}, {escape(s["city"])} {escape(s["zip"])}</li>'
                           for s in map(shown.stop, m["ids"])) + "</ol></section>")
    out.append("</div>")
    other = [s for s in shown.stops if s["truck"] == "x"] + shown.unresolved() + shown.unroutable()
    if other:
        out.append(f"<h2>Not on a route ({len(other)})</h2><ul>" + "".join(
            f'<li><b>{escape(s["items"])}</b> {escape(s["street"])}, {escape(s["city"])}</li>' for s in other) + "</ul>")
    return page(job, str(y), "\n".join(out), year=y)


def archive(job):
    """Where past years' .est files are dropped and kept under their own names. Nothing here touches the job."""
    files = sorted(ARCHIVE.glob("*")) if ARCHIVE.exists() else []
    rows = "".join(f'<tr><td>{escape(f.name)}<td class="n">{f.stat().st_size / 1024:.0f} KB'
                   f'<td>{time.strftime("%Y-%m-%d %H:%M", time.localtime(f.stat().st_mtime))}' for f in files)
    return page(job, "Archive", f"""<h1>Past years</h1>
<p>Drop Streets &amp; Trips .est files from earlier years here, as many at once as you like. They are saved under
their own file names and kept apart from the current job: nothing is imported, solved or replaced.</p>
<form method="post" action="/archive" enctype="multipart/form-data">
<label class="drop">Drop .est files here, or choose them
<input type="file" name="file" accept=".est" multiple required onchange="this.form.requestSubmit()"></label>
</form>
<h2>{len(files)} saved</h2>
<table><thead><tr><th>File<th class="n">Size<th>Saved<tbody>{rows}</table>""")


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
    """Replace the job's stops with an uploaded routing spreadsheet, Streets & Trips .est file or stops CSV."""
    message = BytesParser().parsebytes(b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + body)
    part = message.get_payload()[0]
    with tempfile.TemporaryDirectory() as tmp:
        kind = Path(part.get_filename().lower()).suffix
        source = Path(tmp) / ("upload" + (kind if kind in (".est", ".xlsx") else ".csv"))
        source.write_bytes(part.get_payload(decode=True))
        if source.suffix != ".csv":
            # keep every uploaded source file for debugging the importer against real files
            kept = Path(JOBDIR) / "uploads" / f"{time.strftime('%Y%m%d-%H%M%S')}{source.suffix}"
            kept.parent.mkdir(parents=True, exist_ok=True)
            kept.write_bytes(source.read_bytes())
        if source.suffix == ".xlsx":
            import xlsx_to_csv
            xlsx_to_csv.main(str(source.with_suffix(".csv")), str(source), Job(JOBDIR).config["trucks"])
            source = source.with_suffix(".csv")
        elif source.suffix == ".est":
            import est_to_csv
            est_to_csv.main(str(source.with_suffix(".csv")), [str(source)])
            source = source.with_suffix(".csv")
        keep = Path(JOBDIR) / "previous"
        keep.mkdir(exist_ok=True)
        for name in ("stops.csv", "plan.json"):
            if (Path(JOBDIR) / name).exists():
                shutil.copy(Path(JOBDIR) / name, keep / name)
        jobs.new(JOBDIR, source)
    Job(JOBDIR).geocode()
    keep_locations()
    note_moves()


def truck(job, n):
    m = plan.metrics(job)[n - 1]
    index_, secs, _ = job.times()
    out = [f'<h1>Truck {job.label(n)}</h1>',
           f'<p>{m["stops"]} stops, load {m["load"]:g} of {job.config["capacity"]}, {plan.hm(m["drive"])} driving, '
           f'{plan.hm(m["total"])} total, {m["miles"]:.0f} miles. '
           + (f'<a href="/pdf/truck-{n:02d}.pdf">Print packet: loading sheet and turn-by-turn directions</a>'
              if m["stops"] else "") + "</p>",
           '<table><thead><tr><th class="n">Stop<th class="n">Leg<th>Items<th>Address<th><tbody>']
    prev = 0
    for k, stop_id in enumerate(m["ids"], start=1):
        s = job.stop(stop_id)
        leg, prev = secs[prev][index_[stop_id]], index_[stop_id]
        note = " (location approximate)" if s["match"] in ("nearby", "street", "est") else ""
        out.append(f'<tr><td class="n">{k}<td class="n">{leg / 60:.0f} min<td><b>{escape(s["items"])}</b>'
                   f'<td>{escape(s["street"])}, {escape(s["city"])} {escape(s["zip"])}{note}'
                   f'<td><form method="post" action="/remove"><button name="id" value="{stop_id}">Take off</button></form>')
    if m["ids"]:
        out.append(f'<tr><td><td class="n">{secs[prev][0] / 60:.0f} min<td colspan="3">back to '
                   f'{escape(job.config["depot"]["name"])}')
    out.append("</table>")
    out.append("<h2>Loading order</h2><p>First in rides at the cab end; last in sits at the door and comes off first.</p><ol>"
               + "".join(f"<li><b>{escape(job.stop(i)['items'])}</b></li>" for i in reversed(m["ids"])) + "</ol>")
    return page(job, f"Truck {job.label(n)}", "\n".join(out))


def place(job, stop_id):
    s = job.stop(stop_id)
    out = [f'<h1>{escape(s["items"])}</h1>',
           f'<p>{escape(s["street"])}, {escape(s["city"])} {escape(s["zip"])}</p>']
    cut_off = s["lat"] and s["lon"] and s in job.unroutable()
    if cut_off or not (s["lat"] and s["lon"]):
        why = (f"It was located by {escape(s['match'])} {escape(s['matched_as'])}, but no road route reaches that "
               "point, so no truck can take it. Right-click the house, or the public road at its driveway,"
               if cut_off else "This address is not in the local data. Right-click the house")
        out.append(f"""<p>{why} in a map, copy its coordinates, and paste them here.</p>
<form class="fields" method="post" action="/locate"><input type="hidden" name="id" value="{stop_id}">
<label for="pair">Latitude, longitude</label><input id="pair" name="pair" required placeholder="35.9606, -83.9210">
<button>Set location</button></form>""")
        return page(job, s["items"], "\n".join(out))
    out.append(f'<p>Located by: {escape(s["match"])} {escape(s["matched_as"])}</p>')
    before = previous(job)
    why = concerns(job, s, before)
    o = next((before[c] for c in keys(s["items"]) if c in before), None)
    spots = [("Use the pin from the .est", s["pin_lat"], s["pin_lon"])] if s["pin_lat"] else []
    if o and meters((s["lat"], s["lon"]), (o["lat"], o["lon"])) > 150:
        spots.append(("Use the last import's location", o["lat"], o["lon"]))
    out.append("<h2>Location</h2>" + "".join(f"<p>{escape(w)}</p>" for w in why)
               + '<section class="checks"><p>Click the map to fill in a new latitude and longitude, then Set location.</p>'
               + spot_map(marks(job, s, before)) + "</section>"
               + "".join(f'<form method="post" action="/locate"><input type="hidden" name="id" value="{stop_id}">'
                         f'<button name="pair" value="{la}, {lo}">{label}</button> '
                         f'{far(meters((s["lat"], s["lon"]), (la, lo)))} from here</form>' for label, la, lo in spots)
               + f"""<form class="fields" method="post" action="/locate"><input type="hidden" name="id" value="{stop_id}">
<label for="pair">Latitude, longitude</label><input id="pair" name="pair" required placeholder="35.9606, -83.9210">
<button>Set location</button></form>"""
               + (f'<form method="post" action="/approve"><button name="id" value="{stop_id}">Approve this location</button></form>'
                  if why and approved(job).get(keys(s["items"])[0]) != fingerprint(s) else ""))
    opts = plan.options(job, stop_id)
    out.append('<h2>Where it fits</h2><p>Nothing else moves. Least added time first.</p>'
               '<table><thead><tr><th class="n">Truck<th class="n">As stop<th class="n">Adds<th class="n">Route becomes'
               '<th class="n">Load becomes<th>After<th><tbody>')
    for o in opts:
        after = escape(job.stop(o["after"])["items"]) if o["after"] else "leaving the depot"
        out.append(f'<tr data-truck="{o["truck"]}"><td class="n"><b>{job.label(o["truck"])}</b><td class="n">{o["position"] + 1}'
                   f'<td class="n">{plan.hm(o["added"])}<td class="n">{plan.hm(o["new_total"])}<td class="n">{loaded(job, o["new_load"])}<td>{after}'
                   f'<td><form method="post" action="/insert"><input type="hidden" name="id" value="{stop_id}">'
                   f'<input type="hidden" name="position" value="{o["position"]}">'
                   f'<button name="truck" value="{o["truck"]}">Put it here</button></form>')
    out.append("</table>")
    return page(job, s["items"], "\n".join(out))


def printout(job, name):
    """A PDF from the job's pdf folder, rewritten first if the plan changed since it was printed."""
    path = job.dir / "pdf" / name
    if not path.exists() or path.stat().st_mtime < max(stamp(job)):
        import pdf
        pdf.write_all(job)
    return path.read_bytes()


class Handler(BaseHTTPRequestHandler):
    def send(self, body, kind="text/html; charset=utf-8", gzipped=False):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        if gzipped:
            self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        self.wfile.write(data)

    def asset(self, parts):
        """Map library files under static/, and vector tiles stored gzipped under tiles/."""
        path = (ROOT / unquote("/".join(parts))).resolve()
        if parts[0] == "tiles":
            path = path.with_name(path.name + ".gz")
        if not path.is_relative_to(ROOT / parts[0]) or not path.is_file():
            # a tile outside the downloaded area is simply empty
            self.send_response(204 if parts[0] == "tiles" else 404)
            self.end_headers()
        elif parts[0] == "tiles":
            self.send(path.read_bytes(), "application/x-protobuf", gzipped=True)
        else:
            self.send(path.read_bytes(), KINDS[path.suffix])

    def log_message(self, *args):
        pass

    def allowed(self):
        """True if no password is configured or the request carries it; otherwise answers 401."""
        given = self.headers.get("Authorization", "")
        if PASSWORD and given.startswith("Basic "):
            given = base64.b64decode(given[6:]).decode().partition(":")[2]
        if not PASSWORD or hmac.compare_digest(given.encode(), PASSWORD.encode()):
            return True
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Tree routing"')
        self.end_headers()
        return False

    def go(self, where):
        self.send_response(303)
        self.send_header("Location", where)
        self.end_headers()

    def do_GET(self):
        if not self.allowed():
            return
        parts = self.path.split("?")[0].strip("/").split("/")
        if parts[0] in ("static", "tiles"):
            return self.asset(parts)
        job = Job(JOBDIR)
        if parts == [""]:
            self.send(index(job))
        elif parts == ["archive"]:
            self.send(archive(job))
        elif parts == ["year"]:
            y = parse_qs(self.path.partition("?")[2]).get("y", [""])[0]
            self.go(f"/year/{int(y)}" if y else "/")
        elif parts[0] == "year":
            self.send(year(job, int(parts[1])))
        elif parts[0] == "truck":
            self.send(truck(job, int(parts[1])))
        elif parts[0] == "place":
            self.send(place(job, int(parts[1])))
        elif parts[0] == "pdf" and len(parts) == 2 and parts[1].endswith(".pdf") and ".." not in parts[1]:
            self.send(printout(job, parts[1]), "application/pdf")
        else:
            self.send_error(404)

    def do_POST(self):
        if not self.allowed():
            return
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/archive":
            archive_save(self.headers["Content-Type"], body)
            return self.go("/archive")
        if self.path == "/import":
            import_stops(self.headers["Content-Type"], body)
            if not carry_over():
                start_solve()
            return self.go("/")
        job = Job(JOBDIR)
        form = {k: v[0].strip() for k, v in parse_qs(body.decode(), keep_blank_values=True).items()}
        if self.path == "/solve":
            start_solve()
            self.go("/")
        elif self.path == "/settings":
            job.config.update(trucks=int(form["trucks"]), special_trucks=int(form["special_trucks"]),
                              capacity=float(form["capacity"]), minutes_per_stop=int(form["minutes_per_stop"]), move_minutes=int(form["move_minutes"]), solve_minutes=float(form["solve_minutes"]), solve_cores=int(form["solve_cores"]), sizes=jobs.sizes(form["sizes"]), special_items=jobs.codes(form["special_items"]))
            job.save_config()
            self.go("/")
        elif self.path == "/add":
            row = job.add_stop(form["items"], form["street"], form["city"], form["zip"])
            job.geocode()
            self.go(f"/place/{row['id']}")
        elif self.path == "/approve":
            row = job.stop(form["id"])
            (job.dir / "approved.json").write_text(json.dumps(approved(job) | {keys(row["items"])[0]: fingerprint(row)}, indent=1))
            self.go("/")
        elif self.path == "/locate":
            lat, lon = [float(x) for x in form["pair"].replace(",", " ").split()]
            row = job.stop(form["id"])
            row["lat"], row["lon"], row["match"] = f"{lat:.6f}", f"{lon:.6f}", "override"
            job.save_stops()
            self.go(f"/place/{form['id']}")
        elif self.path == "/insert":
            plan.insert(job, int(form["id"]), int(form["truck"]), int(form["position"]))
            self.go(f"/truck/{form['truck']}")
        elif self.path == "/remove":
            plan.remove(job, int(form["id"]))
            self.go(f"/place/{form['id']}")
        else:
            self.send_error(404)


if __name__ == "__main__":
    if not (Path(JOBDIR) / "stops.csv").exists():
        jobs.write_stops(JOBDIR, [])
    print(f"http://localhost:{PORT}  serving {JOBDIR}", flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
