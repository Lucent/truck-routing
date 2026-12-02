"""Printouts for a solved job, written to JOBDIR/pdf.

usage: pdf.py JOBDIR

  truck-NN.pdf     page 1 the loading sheet, then its floor page, then stop-by-stop driving directions
  load-sheets.pdf  every truck's loading sheet and floor page, a page each, for the showroom floor
  pick-list.pdf    ride-along items (everything after the first code on a stop) and their truck, then every truck's floor page
  overview-map.pdf every stop and route on a map (see map.py)
"""
import json
import sys
from xml.sax.saxutils import escape

from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import Flowable, KeepInFrame, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

import matrix
import plan
from colors import PALETTE, ink
from job import Job, codes

WIDTH = letter[0] - 1.0 * inch


def style(size, bold=False, color=colors.black, align=0, after=0):
    return ParagraphStyle("s", fontName="Helvetica-Bold" if bold else "Helvetica", fontSize=size,
                          leading=size * 1.15, textColor=color, alignment=align, spaceAfter=after)


def banner(text, sub):
    t = Table([[Paragraph(escape(text), style(26, True, colors.white, 1))],
               [Paragraph(escape(sub), style(13, False, colors.white, 1))]], colWidths=[WIDTH])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.black),
                           ("TOPPADDING", (0, 0), (-1, 0), 8), ("BOTTOMPADDING", (0, 1), (-1, 1), 8)]))
    return t


def item_count(job, ids):
    return sum(max(1, len(job.stop(i)["items"].replace(",", " ").split())) for i in ids)


def load_sheet(job, truck, ids):
    """The cargo area seen from above: cab at the top of the page, door at the bottom.

    The last delivery is loaded first and rides against the cab; the first delivery is
    loaded last and sits at the door.
    """
    n = len(ids)
    big = 44 if n <= 5 else 38 if n <= 7 else 30 if n <= 9 else 22 if n <= 12 else 15
    flow = [Paragraph(f"TRUCK {job.label(truck)}", style(64, True, align=1, after=4)),
            Paragraph(f"{n} stops &nbsp;&middot;&nbsp; {item_count(job, ids)} items &nbsp;&middot;&nbsp; "
                      f"count them onto the truck", style(15, align=1, after=10)),
            banner("CAB END", "load these FIRST, pushed all the way in")]
    rows = []
    for order, stop_id in enumerate(reversed(ids), start=1):
        s = job.stop(stop_id)
        stop_no = n - order + 1
        rows.append([Paragraph(str(order), style(big, True, align=1)),
                     Paragraph(escape(s["items"]), style(big, True)),
                     Paragraph(f"<b>stop {stop_no}</b><br/>{escape(s['street'])}<br/>{escape(s['city'])} {escape(s['zip'])}",
                               style(max(11, big * 0.36)))])
    t = Table([[Paragraph("load", style(10, align=1)), Paragraph("items", style(10)),
                Paragraph("comes off at", style(10))]] + rows,
              colWidths=[0.9 * inch, WIDTH - 3.7 * inch, 2.8 * inch])
    t.setStyle(TableStyle([("GRID", (0, 1), (-1, -1), 1, colors.black),
                           ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                           ("TOPPADDING", (0, 1), (-1, -1), 7), ("BOTTOMPADDING", (0, 1), (-1, -1), 9)]))
    flow += [t, banner("DOOR END", "load these LAST, they come off FIRST")]
    # always exactly one page, shrunk to fit if a truck has many stops, so the sheets can be taped down one per truck
    return [KeepInFrame(WIDTH - 12, letter[1] - 0.9 * inch - 12, flow, mode="shrink")]


class FloorMap(Flowable):
    """The show floor with one truck on it, from floor.json: its line, its staging square, and a numbered
    dot on each of its items, numbered in loading order. The plan is drawn 36 inches wide, so at page width
    its item codes are too small to read: the dots carry numbers, and the list under the map names them.
    An item in a detail figure gets its dot twice, in the figure and where it stands on the floor."""

    def __init__(self, data, truck, width):
        super().__init__()
        self.data, self.truck, self.k = data, truck, width / data["width"]
        self.width, self.height = width, data["height"] * self.k

    def draw(self):
        c, data, k = self.canv, self.data, self.k
        at = lambda x, y: (x * k, self.height - y * k)
        mine = data["trucks"][str(self.truck)]
        fill = colors.HexColor(PALETTE[(self.truck - 1) % len(PALETTE)])
        text = getattr(colors, ink(PALETTE[(self.truck - 1) % len(PALETTE)]))

        def trace(points):
            p = c.beginPath()
            p.moveTo(*at(*points[0]))
            for q in points[1:]:
                p.lineTo(*at(*q))
            return p

        c.setLineWidth(0.4)
        c.setFillColor(colors.lightgrey)
        for o in data["outlines"]:
            c.drawPath(trace(o["points"]), stroke=1, fill=int(o["solid"]))
        c.setFillColor(colors.black)
        size_of = {}
        for l in data["labels"]:
            size_of[l["code"]] = l["size"]
            if l["size"] * k >= 4.5 and not l["turned"]:
                c.setFont("Helvetica", l["size"] * k)
                c.drawCentredString(l["x"] * k, self.height - l["y"] * k - l["size"] * k * .35, l["text"])
        c.setStrokeColor(fill)
        c.setLineJoin(1)
        c.setLineCap(1)
        c.setLineWidth(0.6)
        for w in mine["walks"]:
            if w["stand"]:
                c.drawPath(trace([w["stand"], data["items"][w["code"]]["at"]]))
        c.setLineWidth(2)
        c.drawPath(trace(mine["line"]))
        c.setStrokeColor(colors.black)
        c.setLineWidth(0.5)
        c.setFont("Helvetica-Bold", 7.5)
        for n, w in enumerate(mine["walks"], start=1):
            if not w["stand"]:
                continue
            item = data["items"][w["code"]]
            # a booth's dot sits above its name, which is big enough to read
            lift = size_of[w["code"]] * .6 + 8 / k if size_of[w["code"]] > 20 else 0
            for x, y in {(item["x"], item["y"] - lift), (item["at"][0], item["at"][1] - lift)}:
                c.setFillColor(fill)
                c.circle(*at(x, y), 6.5, stroke=1, fill=1)
                c.setFillColor(text)
                c.drawCentredString(x * k, self.height - y * k - 2.7, str(n))
        x, y = at(*mine["spot"])
        c.setFillColor(fill)
        c.roundRect(x - 9, y - 9, 18, 18, 3, stroke=1, fill=1)
        c.setFillColor(text)
        c.setFont("Helvetica-Bold", 10)
        c.drawCentredString(x, y - 3.5, "T")


def floor_page(job, data, truck, ids):
    """One page for the people bringing a truck's items out: the floor with its line, and under it the
    items in the order to bring them."""
    stop_of = {c: n for n, i in enumerate(ids, start=1) for c in codes(job.stop(i)["items"])}
    rows = [[str(n), w["code"], f'{w["feet"]} ft' if w["stand"] else "not on the plan", f'stop {stop_of[w["code"]]}']
            for n, w in enumerate(data["trucks"][str(truck)]["walks"], start=1)]
    t = Table([["bring", "item", "walk to the square", "comes off at"]] + rows,
              colWidths=[0.8 * inch, 2.2 * inch, 2.2 * inch, 1.6 * inch], repeatRows=1)
    t.setStyle(TableStyle([("FONT", (0, 0), (-1, -1), "Helvetica", 13), ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 10),
                           ("FONT", (0, 1), (1, -1), "Helvetica-Bold", 13),
                           ("GRID", (0, 1), (-1, -1), 0.5, colors.black), ("BOTTOMPADDING", (0, 1), (-1, -1), 6)]))
    flow = [Paragraph(f"TRUCK {job.label(truck)} &nbsp; on the floor", style(28, True, after=4)),
            Paragraph("Bring the items to the square marked T in number order: number 1 goes on the truck first and comes "
                      "off last. The line starts at the square and passes every one of them.", style(11, after=8)),
            FloorMap(data, truck, WIDTH - 12), Spacer(1, 8), t]
    return [KeepInFrame(WIDTH - 12, letter[1] - 0.9 * inch - 12, flow, mode="shrink")]


QR = 1.15 * inch


def navigate(stop):
    """A QR code that opens phone navigation to the stop's located spot, not its typed address:
    a location corrected on the site reaches the driver."""
    code = QrCodeWidget(f"https://www.google.com/maps/dir/?api=1&destination={stop['lat']},{stop['lon']}")
    x0, y0, x1, y1 = code.getBounds()
    drawing = Drawing(QR, QR, transform=[QR / (x1 - x0), 0, 0, QR / (y1 - y0), 0, 0])
    drawing.add(code)
    return drawing


def route_pages(job, truck, ids, m):
    depot = job.config["depot"]
    arrives = plan.arrivals(job, ids)
    # who made each item, once a routing spreadsheet has been read (pages.inventory)
    known = job.dir / "items.json"
    designers = json.loads(known.read_text())["designers"] if known.exists() else {}
    points = [depot] + [job.stop(i) for i in ids] + [depot]
    trip = matrix.actor().route({
        "locations": [{"lat": float(p["lat"]), "lon": float(p["lon"])} for p in points],
        "costing": "auto", "units": "miles"})["trip"]
    flow = [Paragraph(f"TRUCK {job.label(truck)} &nbsp; route", style(28, True, after=4)),
            Paragraph(f"{len(ids)} stops &middot; {m['miles']:.0f} miles &middot; {plan.hm(m['drive'])} driving "
                      f"&middot; about {plan.hm(m['total'])} with {job.config['minutes_per_stop']} minutes per stop "
                      f"&middot; start and end at {escape(depot['name'])} &middot; leave at {plan.clock(job, 0)}, "
                      f"back about {plan.clock(job, arrives[-1])}", style(11, after=12))]
    for n, leg in enumerate(trip["legs"]):
        last = n == len(ids)
        if last:
            head = f"Return to {escape(depot['name'])}"
            lines = [f"{escape(depot['street'])}, {escape(depot['city'])}"]
        else:
            s = job.stop(ids[n])
            head = f"Stop {n + 1} &nbsp; {escape(s['items'])}"
            lines = [f"<b>{escape(s['street'])}, {escape(s['city'])} {escape(s['zip'])}</b>",
                     f"Arrive about {plan.clock(job, arrives[n])}"]
            made = [f"{c} by {escape(designers[c])}" for c in codes(s["items"]) if designers.get(c)]
            if made:
                lines.append("; ".join(made))
            who = " &middot; ".join(escape(s[k]) for k in ("name", "phone") if s.get(k))
            if who:
                lines.append(who)
            if s.get("note"):
                lines.append(escape(s["note"]))
            if s["match"] in ("nearby", "street", "est"):
                lines.append("<b>Map location is approximate: find the house number on arrival.</b>")
        block = [Paragraph(head, style(17, True, after=2))]
        block += [Paragraph(x, style(12, after=1)) for x in lines]
        block.append(Paragraph(f"{leg['summary']['length']:.1f} miles, {leg['summary']['time'] / 60:.0f} minutes",
                               style(10, color=colors.grey, after=3)))
        if not last:
            # the stop's details beside a code the driver scans to navigate there
            code = [navigate(job.stop(ids[n])), Paragraph("scan to navigate", style(8, align=1))]
            block = [Table([[block, code]], colWidths=[WIDTH - QR - 0.2 * inch, QR + 0.2 * inch],
                           style=TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (0, 0), 0),
                                             ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))]
        steps = [Paragraph(f"{k}. {escape(mv['instruction'])}"
                           + (f" <font color='grey'>{mv['length']:.1f} mi</font>" if mv["length"] >= 0.05 else ""),
                           style(10, after=1)) for k, mv in enumerate(leg["maneuvers"], start=1)]
        # keep the heading with the first few steps; long legs may still break across pages
        flow += [KeepTogether(block + steps[:4])] + steps[4:] + [Spacer(1, 12)]
    return flow


def build(path, flow):
    SimpleDocTemplate(str(path), pagesize=letter, leftMargin=0.5 * inch, rightMargin=0.5 * inch,
                      topMargin=0.45 * inch, bottomMargin=0.45 * inch).build(flow)


def pick_list(job, ms):
    rows = []
    for m in ms:
        for n, stop_id in enumerate(m["ids"], start=1):
            codes = job.stop(stop_id)["items"].replace(",", " ").split()
            for c in codes[1:]:
                rows.append((c, codes[0], job.label(m["truck"]), n))
    rows.sort(key=lambda r: (r[0].split("-")[0], int(r[0].split("-")[1]) if r[0].split("-")[-1].isdigit() else 0))
    data = [["item", "goes with", "truck", "stop"]] + [[a, b, str(c), str(d)] for a, b, c, d in rows]
    t = Table(data, colWidths=[2.2 * inch, 2.2 * inch, 1.2 * inch, 1.2 * inch], repeatRows=1)
    t.setStyle(TableStyle([("FONT", (0, 0), (-1, -1), "Helvetica", 16), ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 12),
                           ("GRID", (0, 1), (-1, -1), 0.5, colors.black), ("BOTTOMPADDING", (0, 1), (-1, -1), 8)]))
    return [Paragraph("Ride-along items", style(28, True, after=4)),
            Paragraph(f"{len(rows)} items that travel with another item", style(12, after=10)), t]


def call_sheet(job, ms):
    """For the office: who to phone, in the order the trucks reach them, with the hour to promise."""
    data = [["truck", "stop", "expect between", "name", "phone", "items", "address"]]
    for m in ms:
        arrives = plan.arrivals(job, m["ids"])
        for n, stop_id in enumerate(m["ids"]):
            s = job.stop(stop_id)
            data.append([job.label(m["truck"]), str(n + 1), plan.window(job, arrives[n])]
                        + [Paragraph(escape(x), style(9)) for x in (s["name"], s["phone"], s["items"], f"{s['street']}, {s['city']}")])
    t = Table(data, colWidths=[0.5 * inch, 0.4 * inch, 1.35 * inch, 1.4 * inch, 0.95 * inch, 1.1 * inch, WIDTH - 5.7 * inch],
              repeatRows=1)
    t.setStyle(TableStyle([("FONT", (0, 0), (-1, -1), "Helvetica", 9), ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 9),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.5, colors.grey)]))
    return [Paragraph("Call sheet", style(28, True, after=4)),
            Paragraph(f"Trucks leave at {plan.clock(job, 0)} and spend {job.config['minutes_per_stop']} minutes at each stop. "
                      "Each hour starts on the half hour before the truck is due.", style(11, after=10)), t]


def write_all(job):
    out = job.dir / "pdf"
    out.mkdir(exist_ok=True)
    ms = [m for m in plan.metrics(job) if m["ids"]]
    # once a floor plan has been read (pages.floorplan), each truck's loading sheet is followed by its floor page
    known = job.dir / "floor.json"
    data = json.loads(known.read_text()) if known.exists() else None
    on_floor = lambda m: [PageBreak()] + floor_page(job, data, m["truck"], m["ids"]) if data else []
    sheets = []
    for m in ms:
        sheet = load_sheet(job, m["truck"], m["ids"])
        build(out / f"truck-{m['truck']:02d}.pdf",
              sheet + on_floor(m) + [PageBreak()] + route_pages(job, m["truck"], m["ids"], m))
        sheets += load_sheet(job, m["truck"], m["ids"]) + on_floor(m) + [PageBreak()]
    build(out / "load-sheets.pdf", sheets[:-1])
    build(out / "pick-list.pdf", pick_list(job, ms) + [x for m in ms for x in on_floor(m)])
    build(out / "call-sheet.pdf", call_sheet(job, ms))
    import map
    map.write(job)
    return out, len(ms)


if __name__ == "__main__":
    out, n = write_all(Job(sys.argv[1]))
    print(f"{n} trucks written to {out}")
