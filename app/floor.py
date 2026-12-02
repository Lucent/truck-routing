"""The show floor: where every item stands, and the walk from each sold item to its truck's staging spot.

usage: floor.py PLAN.ai        prints what the plan holds, to check a new year's file

The floor plan is an Illustrator file saved with PDF compatibility (Illustrator's default): one page
whose drawing is a compressed stream of outlines and text. Standard library only.

Coordinates are the page's points with y running down, as SVG draws them. How the drawing is read:

- The largest closed outline is the hall. Every other closed outline is solid: a booth, a platform
  the trees stand on, a table. Nobody walks through one.
- An item is its code written on the plan ("TT-12"); it stands at the middle of that text.
- A detail figure is drawn off to the side in a frame labelled "Fig. A", and the same label, smaller,
  marks its footprint on the floor. Items in the frame stand in the footprint, at the same place
  within it. Bare numbers in a figure take the prefix its footprint names in brackets: "(S)".
"""
import heapq
import json
import math
import re
import sys
import zlib
from collections import Counter
from pathlib import Path

BOOTH_FEET = 10   # the side of a booth square, which is what gives the drawing its scale
CELL = 9          # the walking grid, in points: about 7 inches when a booth is 144 points
CODE = re.compile(r"[A-Z]+-\d+")


# ---- the drawing, out of the file

def drawing(path):
    """(page width, page height, the page's drawing operators as text, {font: {character: width}}, {mark: layer})."""
    data = Path(path).read_bytes()
    objs = {int(m[1]): m[2] for m in re.finditer(rb"(\d+) 0 obj(.*?)endobj", data, re.S)}
    text = lambda n: objs[int(n)].decode("latin1")
    page = next(text(n) for n in objs if re.search(r"/Type\s*/Page\b", text(n)))
    box = [float(v) for v in re.search(r"/MediaBox\[(.*?)\]", page)[1].split()]
    head, raw = objs[int(re.search(r"/Contents (\d+)", page)[1])].split(b"stream", 1)
    raw = raw.strip(b"\r\n").rsplit(b"endstream", 1)[0]
    content = (zlib.decompress(raw) if b"FlateDecode" in head else raw).decode("latin1")
    fonts = {}
    for name, n in re.findall(r"/(TT\d+) (\d+) 0 R", page):
        first = int(re.search(r"/FirstChar (\d+)", text(n))[1])
        fonts[name] = {first + i: float(w) for i, w in enumerate(re.search(r"/Widths\[(.*?)\]", text(n))[1].split())}
    layers = {mark: re.search(r"/Name\((.*?)\)", text(n))[1] for mark, n in re.findall(r"/(MC\d+) (\d+) 0 R", page)}
    return box[2], box[3], content, fonts, layers


def times(a, b):
    """Matrix a, then matrix b."""
    return (a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3], a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5])


def marks(path):
    """(width, height, pieces of text, outlines) as drawn. A piece of text is one string the file
    shows, with its left and right ends; an outline is a list of points, curves traced as short lines."""
    width, height, content, fonts, layers = drawing(path)
    number = re.compile(r"[-+]?\d*\.?\d+")
    token = re.compile(r"\((?:\\.|[^\\()])*\)|\[.*?\]|<<.*?>>|/[^\s/\[\]()<>]*|[-+]?\d*\.?\d+|[A-Za-z*'\"]+")
    ctm, saved, layer = (1, 0, 0, -1, 0, height), [], ""   # flips y to run down
    at = lambda m, x, y: (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])
    tm = line = font = None
    fill = None
    path_, sub, clip, args, texts, outlines = [], [], False, [], [], []
    for tok in token.findall(content):
        if tok[0] in "([</" or number.fullmatch(tok):
            args.append(tok)
            continue
        n = [float(a) for a in args if number.fullmatch(a)]
        if tok == "q":
            saved.append((ctm, fill))
        elif tok == "Q":
            ctm, fill = saved.pop()
        elif tok == "cm":
            ctm = times(tuple(n), ctm)
        elif tok == "BDC":
            layer = layers.get(args[1][1:], "")
        elif tok in ("scn", "sc", "rg", "g", "k"):
            fill = tuple(n)
        elif tok == "BT":
            tm = line = (1, 0, 0, 1, 0, 0)
        elif tok == "Tf":
            font = fonts[args[0][1:]]
        elif tok == "Tm":
            tm = line = tuple(n)
        elif tok in ("Td", "TD"):
            tm = line = times((1, 0, 0, 1, n[0], n[1]), line)
        elif tok in ("Tj", "TJ"):
            said = "".join(re.sub(r"\\([()\\])", r"\1", s[1:-1]) for s in re.findall(r"\((?:\\.|[^\\()])*\)", args[-1]))
            wide = sum(font.get(ord(ch), 500) for ch in said) / 1000
            m = times(tm, ctm)
            size = math.hypot(m[0], m[1])
            # the middle of the letters sits about a third of their size above the baseline
            (x0, y0), (x1, y1) = at(m, 0, 0.35), at(m, wide, 0.35)
            texts.append({"text": said, "a": (x0, y0), "b": (x1, y1), "size": size, "layer": layer,
                          "turned": abs(m[1]) > abs(m[0])})
            tm = times((1, 0, 0, 1, wide, 0), tm)
        elif tok == "re":
            x, y, w, h = n
            path_.append([at(ctm, x, y), at(ctm, x + w, y), at(ctm, x + w, y + h), at(ctm, x, y + h), at(ctm, x, y)])
        elif tok == "m":
            sub = [at(ctm, *n)]
            path_.append(sub)
        elif tok == "l":
            sub.append(at(ctm, *n))
        elif tok == "c":
            p0, p1, p2, p3 = sub[-1], at(ctm, n[0], n[1]), at(ctm, n[2], n[3]), at(ctm, n[4], n[5])
            for i in range(1, 9):
                u, v = i / 8, 1 - i / 8
                sub.append(tuple(v ** 3 * p0[k] + 3 * v * v * u * p1[k] + 3 * v * u * u * p2[k] + u ** 3 * p3[k] for k in (0, 1)))
        elif tok == "h":
            sub.append(sub[0])
        elif tok in ("W", "W*"):
            clip = True
        elif tok in ("S", "s", "f", "F", "f*", "B", "B*", "b", "b*", "n"):
            if tok != "n" and not clip:
                # a filled black shape is a blocked-off square; everything else is drawn as its outline
                outlines += [{"points": p, "solid": tok in ("B", "b") and fill == (0, 0, 0), "layer": layer} for p in path_]
            path_, sub, clip = [], [], False
        args = []
    return width, height, texts, outlines


# ---- what the drawing means

def labels(texts):
    """Pieces of text that sit end to end are one label: Illustrator writes "TT-12" as "TT", "-", "12"."""
    out = []
    for t in sorted((t for t in texts if t["text"].strip()), key=lambda t: t["a"][1] if t["turned"] else t["a"][0]):
        for l in out:
            last = l[-1]
            size = max(last["size"], t["size"])
            gap = math.dist(last["b"], t["a"])
            across = abs(last["b"][0] - t["a"][0] if t["turned"] else last["b"][1] - t["a"][1])
            starts_new = CODE.fullmatch("".join(p["text"] for p in l).strip()) and t["text"].strip()[0].isalpha()
            if last["turned"] == t["turned"] and gap < 0.5 * size and across < 0.5 * size and not starts_new:
                l.append(t)
                break
        else:
            out.append([t])
    made = []
    for l in out:
        big = max(l, key=lambda t: t["size"])
        made.append({"text": re.sub(r"\s+", " ", "".join(t["text"] for t in l)).strip(),
                     "x": (l[0]["a"][0] + l[-1]["b"][0]) / 2, "y": (l[0]["a"][1] + l[-1]["b"][1]) / 2,
                     "size": big["size"], "turned": big["turned"]})
    return made


def bounds(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def inside(x, y, points):
    hit = False
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def read(path):
    """The floor plan as the app uses it: the outlines, the labels, and every item's place."""
    width, height, texts, outlines = marks(path)
    said = labels(texts)
    closed = [o for o in outlines if len(o["points"]) > 3 and math.dist(o["points"][0], o["points"][-1]) < 0.5]
    for o in closed:
        o["box"] = bounds(o["points"])
        o["area"] = (o["box"][2] - o["box"][0]) * (o["box"][3] - o["box"][1])
    hall = max(closed, key=lambda o: o["area"])
    solid = [o for o in closed if o is not hall]
    holds = lambda o, x, y: o["box"][0] <= x <= o["box"][2] and o["box"][1] <= y <= o["box"][3] and inside(x, y, o["points"])
    around = lambda l: min((o for o in solid if holds(o, l["x"], l["y"])), key=lambda o: o["area"], default=None)

    # detail figures: the larger "Fig. A" is in the frame, the smaller one marks the footprint on the floor
    figures = []
    named = {}
    for l in said:
        if m := re.match(r"Fig\.? ?([A-Z])\b", l["text"]):
            named.setdefault(m[1], []).append(l)
    for pair in named.values():
        if len(pair) == 2:
            big, small = sorted(pair, key=lambda l: -l["size"])
            frame, foot = around(big), around(small)
            drawn = [o for o in solid if o is not frame and holds(frame, (o["box"][0] + o["box"][2]) / 2, (o["box"][1] + o["box"][3]) / 2)]
            prefix = next((m[1] for l in said if around(l) is foot and (m := re.fullmatch(r"\(([A-Z]+)\)", l["text"]))), None)
            figures.append({"frame": frame, "from": bounds([p for o in drawn for p in o["points"]]), "to": foot["box"],
                            "turned": small["turned"], "prefix": prefix})

    def stands(x, y, f):
        """Where a spot in a figure's frame is on the floor. A footprint labelled sideways is the figure
        turned a quarter: its left-to-right runs up the page."""
        u, v = (x - f["from"][0]) / (f["from"][2] - f["from"][0]), (y - f["from"][1]) / (f["from"][3] - f["from"][1])
        x0, y0, x1, y1 = f["to"]
        return (x0 + v * (x1 - x0), y1 - u * (y1 - y0)) if f["turned"] else (x0 + u * (x1 - x0), y0 + v * (y1 - y0))

    items, other, twice = {}, [], []
    for l in said:
        figure = next((f for f in figures if holds(f["frame"], l["x"], l["y"])), None)
        code = l["text"] if CODE.fullmatch(l["text"]) else (
            f'{figure["prefix"]}-{l["text"]}' if figure and figure["prefix"] and l["text"].isdigit() else None)
        if code:
            x, y = stands(l["x"], l["y"], figure) if figure else (l["x"], l["y"])
            if code in items:
                twice.append(code)
            items[code] = {"x": round(l["x"], 1), "y": round(l["y"], 1), "at": [round(x, 1), round(y, 1)]}
        l["x"], l["y"], l["size"] = round(l["x"], 1), round(l["y"], 1), round(l["size"], 1)
        l["code"] = code
        other.append(l)
    squares = Counter(round(o["box"][2] - o["box"][0]) for o in solid
                      if len(o["points"]) == 5 and abs((o["box"][2] - o["box"][0]) - (o["box"][3] - o["box"][1])) < 1)
    # for the floor page's checks: an item's circle with nothing written in it, and a code written twice
    spots = [o["box"] for o in solid if 20 < o["box"][2] - o["box"][0] < 45 and abs((o["box"][2] - o["box"][0]) - (o["box"][3] - o["box"][1])) < 2]
    blank = [[round((b[0] + b[2]) / 2, 1), round((b[1] + b[3]) / 2, 1)] for b in spots
             if not any(b[0] <= l["x"] <= b[2] and b[1] <= l["y"] <= b[3] for l in said)]
    return {"width": width, "height": height, "per_foot": squares.most_common(1)[0][0] / BOOTH_FEET, "booth_feet": BOOTH_FEET,
            "hall": [round(v, 1) for v in hall["box"]], "items": items, "labels": other, "blank": blank, "twice": twice,
            "outlines": [{"points": [[round(x, 1), round(y, 1)] for x, y in o["points"]], "solid": o["solid"],
                          "closed": "box" in o and o is not hall, "hall": o is hall} for o in outlines]}


# ---- walking

def grid(plan):
    """Which cells of the walking grid are open: inside the hall and inside nothing else."""
    cols, rows = int(plan["width"] // CELL) + 1, int(plan["height"] // CELL) + 1
    x0, y0, x1, y1 = plan["hall"]
    open_ = [[x0 < (c + .5) * CELL < x1 and y0 < (r + .5) * CELL < y1 for c in range(cols)] for r in range(rows)]
    for o in plan["outlines"]:
        if o["closed"]:
            bx0, by0, bx1, by1 = bounds(o["points"])
            for r in range(max(0, int(by0 // CELL)), min(rows, int(by1 // CELL) + 1)):
                for c in range(max(0, int(bx0 // CELL)), min(cols, int(bx1 // CELL) + 1)):
                    if open_[r][c] and inside((c + .5) * CELL, (r + .5) * CELL, o["points"]):
                        open_[r][c] = False
    return open_


def nearest(open_, x, y):
    """The open cell closest to a point: where someone stands to reach an item on its platform."""
    rows, cols = len(open_), len(open_[0])
    r0, c0 = min(rows - 1, max(0, int(y // CELL))), min(cols - 1, max(0, int(x // CELL)))
    best, reach = None, 0
    while best is None or reach * CELL <= best[0] + CELL:
        for r in range(max(0, r0 - reach), min(rows, r0 + reach + 1)):
            for c in range(max(0, c0 - reach), min(cols, c0 + reach + 1)):
                if max(abs(r - r0), abs(c - c0)) == reach and open_[r][c]:
                    d = math.hypot((c + .5) * CELL - x, (r + .5) * CELL - y)
                    if best is None or d < best[0]:
                        best = (d, r, c)
        reach += 1
    return best[1], best[2]


def search(open_, start, ends, extra=None):
    """Least-cost steps outward from one cell until every end is reached: ({cell: cost}, {cell: the cell
    before it}). extra makes a cell dearer to step into, by that fraction. With one end the search leans
    toward it."""
    rows, cols = len(open_), len(open_[0])
    wanted = set(ends)
    goal = ends[0] if len(ends) == 1 else None
    lean = (lambda r, c: math.hypot(r - goal[0], c - goal[1])) if goal else (lambda r, c: 0)
    cost, back, queue = {start: 0}, {}, [(lean(*start), 0, start)]
    steps = [(dr, dc, math.hypot(dr, dc)) for dr in (-1, 0, 1) for dc in (-1, 0, 1) if dr or dc]
    while queue and wanted:
        _, d, here = heapq.heappop(queue)
        if d > cost[here]:
            continue
        wanted.discard(here)
        r, c = here
        for dr, dc, far in steps:
            nr, nc = r + dr, c + dc
            # a diagonal step may not cut a corner
            if 0 <= nr < rows and 0 <= nc < cols and open_[nr][nc] and open_[r][nc] and open_[nr][c]:
                to = d + far * (1 + extra[nr][nc]) if extra else d + far
                if to < cost.get((nr, nc), math.inf):
                    cost[(nr, nc)] = to
                    back[(nr, nc)] = here
                    heapq.heappush(queue, (to + lean(nr, nc), to, (nr, nc)))
    return cost, back


def shortest_order(far):
    """The order to visit every point once, starting from point 0, that walks least: nearest next, then
    stretches of the walk are turned around for as long as that shortens it. far[a][b] is the walk between two."""
    order, left = [0], set(range(1, len(far)))
    while left:
        order.append(min(left, key=lambda j: far[order[-1]][j]))
        left.discard(order[-1])
    length = lambda o: sum(far[a][b] for a, b in zip(o, o[1:]))
    better = True
    while better:
        better = False
        for i in range(1, len(order) - 1):
            for j in range(i + 1, len(order)):
                turned = order[:i] + order[i:j + 1][::-1] + order[j + 1:]
                if length(turned) < length(order) - 1e-9:
                    order, better = turned, True
    return order


def straight(cells, free):
    """A walk of grid cells with its stretches pulled straight wherever every cell in between is free."""
    def clear(a, b):
        steps = int(max(abs(a[0] - b[0]), abs(a[1] - b[1])) * 3) or 1
        return all(free(round(a[0] + (b[0] - a[0]) * i / steps), round(a[1] + (b[1] - a[1]) * i / steps)) for i in range(steps + 1))
    out, i = [cells[0]], 0
    while i < len(cells) - 1:
        j = min(len(cells) - 1, i + 60)
        while j > i + 1 and not clear(cells[i], cells[j]):
            j -= 1
        out.append(cells[j])
        i = j
    return out


def survey(open_, spot, targets):
    """What a truck's line needs that depends only on its own spot and items: where to stand for each
    item, how far each is from the spot on foot, and the order that visits them all with the least walking."""
    nodes = [nearest(open_, *spot)] + [nearest(open_, x, y) for x, y in targets]
    reach = [search(open_, a, nodes)[0] for a in nodes]
    far = [[cost.get(b, math.inf) for b in nodes] for cost in reach]
    return nodes, [d * CELL for d in far[0][1:]], shortest_order(far)


WALL, LINE, BESIDE = 2.0, 4.0, 0.5   # how much dearer a step is right beside something solid, on another truck's line, next to one
REACH = 5                            # cells from anything solid before the floor costs nothing extra: about 3 feet


def room(open_):
    """How many cells each open cell is from the nearest solid one or the hall's wall, counted up to REACH + 1."""
    rows, cols = len(open_), len(open_[0])
    far = [[0 if not open_[r][c] else REACH + 1 for c in range(cols)] for r in range(rows)]
    edge = [(r, c) for r in range(rows) for c in range(cols) if not open_[r][c]]
    for d in range(1, REACH + 1):
        reached = []
        for r, c in edge:
            for rr in (r - 1, r, r + 1):
                for cc in (c - 1, c, c + 1):
                    if 0 <= rr < rows and 0 <= cc < cols and far[rr][cc] > d:
                        far[rr][cc] = d
                        reached.append((rr, cc))
        edge = reached
    return far


def smooth(cells, open_, slack=1.6):
    """A walk with its wobbles taken out: the fewest of its cells such that it strays no more than
    slack cells from where it ran, and still crosses nothing solid."""
    def sight(a, b):
        steps = int(max(abs(a[0] - b[0]), abs(a[1] - b[1])) * 3) or 1
        return all(open_[round(a[0] + (b[0] - a[0]) * i / steps)][round(a[1] + (b[1] - a[1]) * i / steps)] for i in range(steps + 1))

    def keep(lo, hi):
        a, b = cells[lo], cells[hi]
        if hi - lo < 2:
            return []
        long = math.dist(a, b) or 1
        off = lambda p: abs((b[0] - a[0]) * (a[1] - p[1]) - (a[0] - p[0]) * (b[1] - a[1])) / long
        worst = max(range(lo + 1, hi), key=lambda i: off(cells[i]))
        if off(cells[worst]) <= slack and sight(a, b):
            return []
        return keep(lo, worst) + [worst] + keep(worst, hi)

    return [cells[i] for i in [0] + keep(0, len(cells) - 1) + [len(cells) - 1]] if len(cells) > 2 else cells


def line(open_, used, taken, far, nodes, order):
    """One truck's line: from its spot past each item in order, as points. It runs out in the open floor,
    dipping in to each item and back out, and keeps off the lines already drawn (used), crossing one only
    when going around costs more. Each stretch from one item to the next claims its floor as soon as it is
    drawn, for the trucks that follow and for this truck's own later stretches: coming back from an item,
    the line runs beside the way it went in, not on top of it."""
    rows, cols = len(open_), len(open_[0])
    pulled = [nodes[0]]
    for a, b in zip(order, order[1:]):
        cost, back = search(open_, nodes[a], [nodes[b]], used)
        if nodes[b] not in cost:
            continue
        leg = [nodes[b]]
        while leg[-1] != nodes[a]:
            leg.append(back[leg[-1]])
        # straight across open floor no line has claimed, so the lines stay apart and away from the walls,
        # and smoothed where it had to weave
        leg = smooth(straight(leg[::-1], lambda r, c: far[r][c] > REACH and not taken[r][c]), open_)
        mine = set()
        for p, q in zip(leg, leg[1:]):
            steps = int(max(abs(p[0] - q[0]), abs(p[1] - q[1])) * 2) or 1
            mine |= {(round(p[0] + (q[0] - p[0]) * i / steps), round(p[1] + (q[1] - p[1]) * i / steps)) for i in range(steps + 1)}
        beside = {(r + dr, c + dc) for r, c in mine for dr in (-1, 0, 1) for dc in (-1, 0, 1)} - mine
        for r, c in mine:
            used[r][c] += LINE
            taken[r][c] = True
        for r, c in beside:
            if 0 <= r < rows and 0 <= c < cols:
                used[r][c] += BESIDE
                taken[r][c] = True
        pulled += leg[1:]
    return [[round((c + .5) * CELL, 1), round((r + .5) * CELL, 1)] for r, c in pulled]


POINTS = 240   # every line is drawn with this many points, so the browser can morph one into another


def flow(points, far, pins):
    """A line of straight stretches as one flowing curve of POINTS points. Each point along it is drawn
    toward its two neighbors, a little at a time, and refuses any move that takes it nearer to something
    solid. The ends and the pins, where the line reaches an item, stay where they are."""
    dense = [points[0]]
    for a, b in zip(points, points[1:]):
        n = max(1, round(math.dist(a, b) / 6))
        dense += [[a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n] for i in range(1, n)] + [b]
    loose = [i for i in range(1, len(dense) - 1) if tuple(dense[i]) not in pins]
    for _ in range(14):
        for i in loose:
            x = (dense[i - 1][0] + 2 * dense[i][0] + dense[i + 1][0]) / 4
            y = (dense[i - 1][1] + 2 * dense[i][1] + dense[i + 1][1]) / 4
            if far[int(y // CELL)][int(x // CELL)] >= far[int(dense[i][1] // CELL)][int(dense[i][0] // CELL)]:
                dense[i] = [x, y]
    along = [0]
    for a, b in zip(dense, dense[1:]):
        along.append(along[-1] + math.dist(a, b))
    out, i = [], 0
    for k in range(POINTS):
        at = along[-1] * k / (POINTS - 1)
        while i < len(dense) - 2 and along[i + 1] < at:
            i += 1
        part = (at - along[i]) / ((along[i + 1] - along[i]) or 1)
        out.append([round(dense[i][0] + (dense[i + 1][0] - dense[i][0]) * part, 1), round(dense[i][1] + (dense[i + 1][1] - dense[i][1]) * part, 1)])
    return out


def default_spots(plan, trucks):
    """Until someone places them: side by side along the bottom wall from the left corner, 6 feet apart."""
    x0, _, _, y1 = plan["hall"]
    step = 6 * plan["per_foot"]
    return {t: [round(x0 + step * (i + .7), 1), round(y1 - step / 2, 1)] for i, t in enumerate(trucks)}


def place(folder, truck, x, y):
    """Remember where a truck's items are staged. Kept apart from config.json: moving a spot reprints nothing."""
    placed = Path(folder) / "staging.json"
    spots = json.loads(placed.read_text()) if placed.exists() else {}
    placed.write_text(json.dumps(spots | {str(int(truck)): [round(float(x), 1), round(float(y), 1)]}))


def build(folder, source):
    """floor.json for a job: the plan, and for each truck its staging spot, its items in loading order
    (the last stop's items first) with how far each is from the spot, and one line from the spot past
    every item. A truck whose spot and items are as they were keeps its order and distances; the lines
    are always drawn again, in truck order, because each keeps clear of the ones before it."""
    import job as jobs
    job = jobs.Job(folder)
    out = Path(folder) / "floor.json"
    old = json.loads(out.read_text()) if out.exists() else {}
    plan = read(source)
    placed = Path(folder) / "staging.json"
    spots = default_spots(plan, job.vehicles()) | ({int(t): s for t, s in json.loads(placed.read_text()).items()} if placed.exists() else {})
    open_ = grid(plan)
    rows, cols = len(open_), len(open_[0])
    # a step costs more the nearer it is to something solid, so a line keeps to the open floor and only
    # dips in where an item is
    far = room(open_)
    used = [[WALL * (REACH + 1 - d) / REACH if d else 0.0 for d in row] for row in far]
    # the staging squares are in the way of every line: floor to keep off
    for x, y in spots.values():
        for r in range(max(0, int((y - 36) // CELL)), min(rows, int((y + 36) // CELL) + 1)):
            for c in range(max(0, int((x - 36) // CELL)), min(cols, int((x + 36) // CELL) + 1)):
                used[r][c] += LINE
    taken = [[False] * cols for _ in range(rows)]
    trucks = {}
    for t in job.vehicles():
        codes = [c for i in reversed(job.routes.get(t, [])) for c in jobs.codes(job.stop(i)["items"])]
        on_plan = [c for c in codes if c in plan["items"]]
        was = old.get("trucks", {}).get(str(t), {})
        if old.get("items") == plan["items"] and was.get("spot") == spots[t] and [w["code"] for w in was.get("walks", [])] == codes and "nodes" in was:
            nodes, order, walks = [tuple(n) for n in was["nodes"]], was["order"], was["walks"]
        else:
            nodes, walked, order = survey(open_, spots[t], [plan["items"][c]["at"] for c in on_plan])
            feet = {c: round(d / plan["per_foot"]) if d < math.inf else None for c, d in zip(on_plan, walked)}
            stand = {c: [(n[1] + .5) * CELL, (n[0] + .5) * CELL] for c, n in zip(on_plan, nodes[1:])}
            walks = [{"code": c, "feet": feet.get(c), "stand": stand.get(c)} for c in codes]
        pins = {((n[1] + .5) * CELL, (n[0] + .5) * CELL) for n in nodes}
        trucks[t] = {"spot": spots[t], "walks": walks, "nodes": nodes, "order": order,
                     "line": flow([spots[t]] + line(open_, used, taken, far, nodes, order), far, pins) if on_plan else []}
    out.write_text(json.dumps(plan | {"trucks": trucks, "source": Path(source).name}))


if __name__ == "__main__":
    plan = read(sys.argv[1])
    kinds = Counter(c.split("-")[0] for c in plan["items"])
    print(f'{plan["width"]:g} x {plan["height"]:g} points, {plan["per_foot"]:g} points to the foot if a booth is {BOOTH_FEET} ft')
    print(f'{len(plan["items"])} items:', ", ".join(f"{k} {n}" for k, n in sorted(kinds.items())))
    print("other labels:", ", ".join(sorted({l["text"] for l in plan["labels"] if not l["code"]})))
    open_ = grid(plan)
    print(f"{sum(map(sum, open_))} of {len(open_) * len(open_[0])} grid cells are open floor")
