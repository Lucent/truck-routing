"""Maps of a solved job: every stop and every truck's route in its own color.

usage: map.py JOBDIR        writes JOBDIR/pdf/overview-map.pdf

The PDF has the whole delivery area on page 1 and the stops near the depot on page 2.
html() builds the markup the web page's MapLibre map starts from (static/map.js).
Colors come from tools/palette.json (chosen to stay apart under deuteranopia); each
stop also carries its truck number so color is never the only cue.
"""
import json
import math
import sys
from html import escape
from pathlib import Path

from reportlab.lib.colors import HexColor, black, white
from reportlab.lib.pagesizes import landscape, letter
from reportlab.pdfgen import canvas

import matrix
import plan
from job import Job

ROOT = Path(__file__).resolve().parent.parent
_palette = json.loads((Path(__file__).parent / "palette.json").read_text())
PALETTE, DARK = _palette["colors"], _palette["dark"]
W, H = landscape(letter)
MARGIN, LEGEND = 24, 150


def color(truck):
    return HexColor(PALETTE[(truck - 1) % len(PALETTE)])


def text_on(c):
    return white if 0.2126 * c.red + 0.7152 * c.green + 0.0722 * c.blue < 0.45 else black


def ink(hexcolor):
    return "white" if text_on(HexColor(hexcolor)) == white else "black"


def decode(shape):
    """Valhalla route shape (polyline, 6 decimals) -> [(lon, lat)]."""
    pts, i, lat, lon = [], 0, 0, 0
    while i < len(shape):
        for which in (0, 1):
            shift = result = 0
            while True:
                b = ord(shape[i]) - 63
                i += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if which == 0:
                lat += delta
            else:
                lon += delta
        pts.append((lon / 1e6, lat / 1e6))
    return pts


def route_shapes(job, ms):
    depot = job.config["depot"]
    actor = matrix.actor()
    shapes = {}
    for m in ms:
        points = [depot] + [job.stop(i) for i in m["ids"]] + [depot]
        trip = actor.route({"locations": [{"lat": float(p["lat"]), "lon": float(p["lon"])} for p in points],
                            "costing": "auto", "units": "miles"})["trip"]
        shapes[m["truck"]] = [p for leg in trip["legs"] for p in decode(leg["shape"])]
    return shapes


def bounds(points, pad=0.08):
    lons, lats = [p[0] for p in points], [p[1] for p in points]
    dx, dy = (max(lons) - min(lons)) * pad + 0.01, (max(lats) - min(lats)) * pad + 0.01
    return min(lons) - dx, min(lats) - dy, max(lons) + dx, max(lats) + dy


def views(job):
    """Everything the map views need: trucks, route shapes, stop points, the full box and the close-in box."""
    ms = [m for m in plan.metrics(job) if m["ids"]]
    shapes = route_shapes(job, ms)
    depot = (float(job.config["depot"]["lon"]), float(job.config["depot"]["lat"]))
    stops = [(float(job.stop(i)["lon"]), float(job.stop(i)["lat"])) for m in ms for i in m["ids"]]
    close = sorted(stops, key=lambda p: math.hypot((p[0] - depot[0]) * 0.81, p[1] - depot[1]))
    close = close[: max(3, len(close) * 2 // 3)]
    return ms, shapes, stops, bounds(stops + [depot]), bounds(close + [depot])


# ---- web

def css():
    """Truck colors for both themes, and the rule that singles out a truck being pointed at."""
    trucks = range(1, len(PALETTE) + 1)
    out = [f'[data-truck="{t}"] {{ --c: light-dark({PALETTE[t - 1]}, {DARK[t - 1]}); '
           f'--ink: light-dark({ink(PALETTE[t - 1])}, {ink(DARK[t - 1])}); }}' for t in trucks]
    out += [f':root:has([data-truck="{t}"]:hover) #map a:not([data-truck="{t}"]) {{ opacity: .12; }}\n'
            f':root:has([data-truck="{t}"]:hover) #map a[data-truck="{t}"] '
            f'{{ inline-size: auto; block-size: auto; min-inline-size: 1.5em; color: var(--ink); z-index: 2; }}' for t in trucks]
    return "\n".join(out)


def html(job, href="/truck/{}"):
    """Markup for the web map: stops as links carrying their coordinates, routes as GeoJSON,
    and one hint popover per stop. static/map.js draws the map under them. href is where a
    stop's link leads, given its truck number."""
    ms, shapes, _, box, _ = views(job)
    out = [f'<figure id="map" data-bounds="{",".join(f"{v:.5f}" for v in box)}"><div id="canvas"></div>']
    tips = []
    for m in ms:
        for n, stop_id in enumerate(m["ids"], start=1):
            s = job.stop(stop_id)
            out.append(f'<a data-truck="{m["truck"]}" href="{href.format(m["truck"])}" interestfor="tip{stop_id}" '
                       f'data-lon="{s["lon"]}" data-lat="{s["lat"]}">{job.label(m["truck"], short=True)}</a>')
            note = "<br><i>location approximate</i>" if s["match"] in ("nearby", "street", "est") else ""
            tips.append(f'<p popover="hint" id="tip{stop_id}"><b>{escape(s["items"])}</b><br>'
                        f'{escape(s["street"])}<br>{escape(s["city"])} {escape(s["zip"])}<br>'
                        f'Truck {job.label(m["truck"])}, stop {n} of {m["stops"]}{note}</p>')
    depot = job.config["depot"]
    out.append(f'<b data-lon="{depot["lon"]}" data-lat="{depot["lat"]}">KCC</b></figure>')
    routes = {"type": "FeatureCollection", "features": [
        {"type": "Feature",
         "properties": {"truck": m["truck"], "light": PALETTE[(m["truck"] - 1) % len(PALETTE)],
                        "dark": DARK[(m["truck"] - 1) % len(DARK)]},
         "geometry": {"type": "LineString", "coordinates": [[round(x, 5), round(y, 5)] for x, y in shapes[m["truck"]]]}}
        for m in ms]}
    out.append(f'<script type="application/json" id="routes">{json.dumps(routes, separators=(",", ":"))}</script>')
    out.append('<script type="module" src="/static/map.js"></script>')
    return "\n".join(out + tips)


# ---- PDF

def page(c, job, ms, shapes, backdrop, box, title, numbered=False):
    """One landscape map page. numbered is for a single truck's own map: discs carry the stop's place in the
    route instead of the truck, and the legend lists the stops in order."""
    west, south, east, north = box
    k = math.cos(math.radians((south + north) / 2))
    area_w, area_h = W - 2 * MARGIN - LEGEND, H - 2 * MARGIN - 20
    scale = min(area_w / ((east - west) * k), area_h / (north - south))
    cx, cy = (west + east) / 2, (south + north) / 2
    ox, oy = MARGIN + area_w / 2, MARGIN + area_h / 2

    def xy(lon, lat):
        return ox + (lon - cx) * k * scale, oy + (lat - cy) * scale

    def line(pts):
        p = c.beginPath()
        p.moveTo(*xy(*pts[0]))
        for q in pts[1:]:
            p.lineTo(*xy(*q))
        c.drawPath(p)

    c.saveState()
    clip = c.beginPath()
    clip.rect(MARGIN, MARGIN, area_w, area_h)
    c.clipPath(clip, stroke=0)

    # backdrop: major roads in grey, heavier for interstates
    for rank, grey, width in ((2, 0.86, 0.4), (1, 0.80, 0.7), (0, 0.72, 1.3)):
        c.setStrokeGray(grey)
        c.setLineWidth(width)
        for r in backdrop["roads"]:
            if r["rank"] == rank:
                line(r["pts"])
    c.setFillGray(0.45)
    for t in backdrop["towns"]:
        x, y = xy(t["lon"], t["lat"])
        c.setFont("Helvetica-Oblique", 9 if t["kind"] == "city" else 7.5)
        c.drawCentredString(x, y, t["name"])

    # routes, each drawn over a white casing so crossings stay readable
    c.setLineJoin(1)
    c.setLineCap(1)
    for m in ms:
        c.setStrokeColor(white)
        c.setLineWidth(4.2)
        line(shapes[m["truck"]])
    for m in ms:
        c.setStrokeColor(color(m["truck"]))
        c.setLineWidth(2.4)
        line(shapes[m["truck"]])

    # stops: a disc in the truck's color carrying the truck number
    for m in ms:
        col = color(m["truck"])
        for n, stop_id in enumerate(m["ids"], start=1):
            s = job.stop(stop_id)
            x, y = xy(float(s["lon"]), float(s["lat"]))
            c.setFillColor(col)
            c.setStrokeColor(white)
            c.setLineWidth(1)
            c.circle(x, y, 7, stroke=1, fill=1)
            c.setFillColor(text_on(col))
            c.setFont("Helvetica-Bold", 8)
            c.drawCentredString(x, y - 2.8, str(n) if numbered else job.label(m["truck"], short=True))
    depot = job.config["depot"]
    x, y = xy(float(depot["lon"]), float(depot["lat"]))
    c.setFillColor(white)
    c.setStrokeColor(black)
    c.setLineWidth(1.5)
    c.rect(x - 6, y - 6, 12, 12, stroke=1, fill=1)
    c.setFillColor(black)
    c.setFont("Helvetica-Bold", 7)
    c.drawCentredString(x, y - 2.5, "KCC")
    c.restoreState()

    c.setStrokeColor(black)
    c.setLineWidth(0.5)
    c.rect(MARGIN, MARGIN, area_w, area_h)
    c.setFillColor(black)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(MARGIN, H - MARGIN - 10, title)

    # legend
    lx, ly = W - MARGIN - LEGEND + 12, H - MARGIN - 34
    c.setFont("Helvetica-Bold", 9)
    if numbered:
        c.drawString(lx, ly + 14, "stop   items")
        for n, stop_id in enumerate(ms[0]["ids"], start=1):
            c.setFont("Helvetica-Bold", 10)
            c.drawRightString(lx + 14, ly, str(n))
            c.setFont("Helvetica", 9)
            c.drawString(lx + 22, ly, job.stop(stop_id)["items"][:26])
            ly -= 16
        c.showPage()
        return
    c.drawString(lx, ly + 14, "truck   stops   time")
    for m in ms:
        col = color(m["truck"])
        c.setFillColor(col)
        c.rect(lx, ly - 4, 34, 15, stroke=0, fill=1)
        c.setFillColor(text_on(col))
        c.setFont("Helvetica-Bold", 11)
        c.drawCentredString(lx + 17, ly, job.label(m["truck"]))
        c.setFillColor(black)
        c.setFont("Helvetica", 10)
        c.drawString(lx + 44, ly, f"{m['stops']}")
        c.drawString(lx + 72, ly, plan.hm(m["total"]))
        c.setFont("Helvetica", 7)
        c.drawString(lx, ly - 13, plan.area(job, m["ids"])[:34])
        ly -= 36
    c.showPage()


def write(job):
    out = job.dir / "pdf"
    out.mkdir(exist_ok=True)
    ms, shapes, stops, whole, close = views(job)
    backdrop = json.loads((ROOT / "data" / "backdrop.json").read_text())
    c = canvas.Canvas(str(out / "overview-map.pdf"), pagesize=landscape(letter))
    page(c, job, ms, shapes, backdrop, whole, f"All routes: {len(stops)} stops, {len(ms)} trucks")
    page(c, job, ms, shapes, backdrop, close, "Close-in stops")
    c.save()
    # one page per truck, zoomed to its own full path
    depot = (float(job.config["depot"]["lon"]), float(job.config["depot"]["lat"]))
    c = canvas.Canvas(str(out / "route-maps.pdf"), pagesize=landscape(letter))
    for m in ms:
        page(c, job, [m], shapes, backdrop, bounds(shapes[m["truck"]] + [depot]),
             f"Truck {job.label(m['truck'])}: {m['stops']} stops, {plan.hm(m['total'])}, {m['miles']:.0f} miles", numbered=True)
    c.save()
    return out / "overview-map.pdf"


if __name__ == "__main__":
    print(write(Job(sys.argv[1])))
