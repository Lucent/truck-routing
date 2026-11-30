"""Every page of the site, built from the job's files. Fixed markup lives in templates/."""
import csv
import json
import re
import time
from html import escape
from string import Template

import conf
import plan
import work
from checks import approved, checks, concerns, far, fingerprint, keys, meters, previous
from conf import ARCHIVE, ROOT, YEARDIR
from job import Job
from solving import SOLVING
from years import start_year, years


def when(stamp):
    """A moment as the local date and 12-hour time: "Nov 29, 2026, 3:18 pm"."""
    t = time.localtime(stamp)
    return f"{time.strftime('%b', t)} {t.tm_mday}, {t.tm_year}, {(t.tm_hour - 1) % 12 + 1}:{t.tm_min:02} {'am' if t.tm_hour < 12 else 'pm'}"


def template(name, **values):
    return Template((ROOT / "templates" / f"{name}.html").read_text().rstrip("\n")).substitute(values)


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


def checklist(job):
    rows = checks(job)
    if not rows:
        return ""
    before = previous(job)
    located = [s for s, _ in rows if s["lat"]]
    out = [f'<h3>Locations to check ({len(rows)})</h3><p>Pick a stop to see its spots on the map. Correct sets the spot '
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


def page(job, title, body, year="", refresh=False):
    # the year select is navigation: this year is the job, an earlier year is its archived file
    pick = "".join(f'<option value="{y}"{" selected" if str(y) == str(year) else ""}>{y}</option>' for y in years())
    used = [m["truck"] for m in plan.metrics(job) if m["stops"]] if job.routes and not year else []
    prints = ('<nav aria-label="Printouts">Print: <a href="/pdf/load-sheets.pdf">Load sheets</a> '
              '<a href="/pdf/pick-list.pdf">Pick list</a> <a href="/pdf/call-sheet.pdf">Call sheet</a> '
              '<a href="/pdf/overview-map.pdf">Map</a> '
              '<a href="/pdf/route-maps.pdf">Route maps</a> <span>Truck packets: '
              + " ".join(f'<a href="/pdf/truck-{t:02d}.pdf">{job.label(t)}</a>' for t in used) + "</span></nav>\n") if used else ""
    return template("page", title=escape(title), years=pick, this_year=time.localtime().tm_year, prints=prints, body=body,
                    refresh='  <meta http-equiv="refresh" content="15">\n' if SOLVING or refresh else "")


def stamp(job):
    return tuple((job.dir / f).stat().st_mtime for f in ("plan.json", "stops.csv", "config.json"))


def webmap(job, href="/truck/{}"):
    """The route map's markup, redrawn by a task when the plan, stops or settings are newer than it."""
    path = job.dir / "map.html"
    if not path.exists() or path.stat().st_mtime < max(stamp(job)):
        work.run("map", job.dir, href)
    return path.read_text()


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
        return "<h3>Moves to make</h3><p>None: every stop is on the truck its source drew it on.</p>"
    out = [f'<h3>Moves to make</h3><p>{len(rows)} stops change truck. Make these in the spreadsheet (Route #) or the .est, import it again, '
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
    out = ['<h3>Since the last import</h3><div class="since">']
    for title, items in parts:
        out.append(f"<section><h4>{title} ({len(items)})</h4>" + (f"<ul>{''.join(items)}</ul>" if items else "<p>None.</p>")
                   + "</section>")
    out.append("</div>")
    if added or gone:
        out.append(f"<p>New pins: {', '.join(added) or 'none'}. Pins gone: {', '.join(gone) or 'none'}.</p>")
    return "\n".join(out)


def routes(job):
    """Every truck's stops in driving order. A stop moving in is marked; one moving out is struck through where it was."""
    leaving = {}
    for s, a, t, n in moved(job):
        leaving.setdefault(a, []).append((s, t))
    out = ['<h3>Routes</h3><div class="routes">']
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
        out.append(f'<section data-truck="{t}"><h4><a href="/truck/{t}">Truck {job.label(t)}</a></h4>'
                   f'<p>{m["stops"]} stops, {plan.hm(m["total"])}, load {loaded(job, m["load"])}</p>'
                   f'<ol>{"".join(items)}</ol>' + (f'<ul class="leaving">{gone}</ul>' if gone else "") + "</section>")
    return "\n".join(out) + "</div>"


def loaded(job, load):
    """A load, marked when it is past what a truck holds."""
    return f"<mark>{load:g}</mark>" if load > float(job.config["capacity"]) + 1e-9 else f"{load:g}"


def listing(title, stops):
    return f"<h3>{title}</h3><ul>" + "".join(
        f'<li><a href="/place/{s["id"]}">{escape(s["items"])}</a>: {escape(s["street"])}, {escape(s["city"])}</li>'
        for s in stops) + "</ul>"


def inventory(job):
    """(spreadsheet, what it says about the items) from the newest routing spreadsheet uploaded, whether
    imported as stops or dropped with the past years' files; (None, None) before there is one.
    A task reads the spreadsheet into items.json whenever it is the newer of the two."""
    sheets = [*(job.dir / "uploads").glob("*.xlsx"), *ARCHIVE.glob("*.xlsx")]
    if not sheets:
        return None, None
    newest = max(sheets, key=lambda f: f.stat().st_mtime)
    cache = job.dir / "items.json"
    if not cache.exists() or cache.stat().st_mtime < newest.stat().st_mtime:
        work.run("items", newest, cache)
    return newest, json.loads(cache.read_text())


def unsold(job):
    """Every item nobody has bought, for the floor walk."""
    source, items = inventory(job)
    if not source:
        return page(job, "Unsold", "<h1>Unsold</h1><p>No routing spreadsheet has been uploaded yet.</p>")
    order = lambda r: (r["code"].split("-")[0], int(r["code"].split("-")[1]) if r["code"].split("-")[-1].isdigit() else 0)
    rows = "".join(f'<tr><td><b>{escape(r["code"])}</b><td>{escape(r["designer"])}<td>{escape(r["inv"])}'
                   for r in sorted(items["unsold"], key=order))
    return page(job, "Unsold", f'<h1>Unsold ({len(items["unsold"])})</h1>'
                f'<p>From the Avaliable tab of <i>{escape(source.name)}</i>, uploaded {when(source.stat().st_mtime)}.</p>'
                f'<table><thead><tr><th>Item<th>Designer<th>Inventory<tbody>{rows}</table>')


def worthwhile(job):
    """Up to five single changes that each save enough driving to be worth doing by hand, one button each."""
    least = job.config["swap_minutes"]
    found = plan.changes(job)
    head = (f"<h3>Worthwhile changes</h3><p>One stop moved, or two stops traded between trucks, where that saves at least "
            f"{least} minutes of driving. Everything else stays where it is. Each one means re-tagging and "
            "re-staging the items named, and reprinting both trucks.</p>")
    if not found:
        return head + f"<p>No single change saves {least} minutes.</p>"
    rows = []
    for f in found:
        names = [f'<b>{escape(job.stop(i)["items"])}</b>' for i in f["stops"]]
        to = {i: t for t, ids in f["routes"].items() for i in ids}
        frm = {i: t for t, ids in job.routes.items() for i in ids}
        say = (f"Move {names[0]} from truck {job.label(frm[f['stops'][0]])} to truck {job.label(to[f['stops'][0]])}"
               if len(names) == 1 else
               f"Trade {names[0]} (truck {job.label(frm[f['stops'][0]])}) with {names[1]} (truck {job.label(frm[f['stops'][1]])})")
        rows.append(f'<tr><td>{say}<td class="n">{plan.hm(f["saved"])}'
                    f'<td><form method="post" action="/change"><input type="hidden" name="routes" value="{escape(json.dumps(f["routes"]))}">'
                    '<button>Make this change</button></form>')
    return (head + '<table><thead><tr><th>Change<th class="n">Saves<th><tbody>' + "".join(rows) + "</table>"
            "<p>Each saving is measured against the plan as it stands; the list is worked out again after every change.</p>")


def importer(leading):
    """The import form. In the endgame it leads the page and asks whether to keep the plan; before that
    it sits at the foot and an upload always solves every truck again."""
    if conf.endgame() != leading:
        return ""
    return template("import", mode=template("endgame") if leading else '<input type="hidden" name="mode" value="solve">')


def group(name, title, parts):
    """One of the main page's sections, left out when it has nothing in it."""
    body = "\n".join(p for p in parts if p)
    return f'<section id="{name}"><h2>{title}</h2>\n{body}\n</section>' if body else ""


def index(job):
    """The main page, in the order the work goes: what needs a decision, the plan itself, changes to it, setup."""
    solving = ""
    if SOLVING:
        total, spent = SOLVING["until"] - SOLVING["since"], time.time() - SOLVING["since"]
        solving = template("solving", total=f"{total:.0f}", spent=f"{spent:.0f}")
    attention = [solving, checklist(job),
                 listing("No road route to these locations", job.unroutable()) if job.unroutable() else "",
                 listing("Not on a truck yet", job.unassigned()) if job.routes and job.unassigned() else ""]
    resolve = ('<h3>Start over</h3><form method="post" action="/solve"><button>Re-solve every truck</button> '
               'reassigns and reorders everything except stops fixed to a truck, starting from the drawn trucks</form>')
    late = (template("late-stop", button="Find where it fits", effect="nothing else moves: the trucks are being loaded")
            if conf.endgame() else
            template("late-stop", button="Add and re-solve", effect="every truck is solved again with the new stop"))
    if not job.stops:
        groups = [group("attention", "Needs attention", attention),
                  group("setup", "Setup", ["<p>No stops yet.</p>" + importer(False)])]
    elif not job.routes:
        groups = [group("attention", "Needs attention", attention),
                  group("plan", "Plan", [f'<p>{len(job.active())} stops, no plan yet.</p><form method="post" action="/solve">'
                                         '<button>Solve</button> runs in the background for the minutes set under Solving</form>']),
                  group("setup", "Setup", [settings(job), importer(False)])]
    else:
        groups = [group("attention", "Needs attention", attention),
                  group("plan", "Plan", [webmap(job), routes(job), totals(job)]),
                  group("changes", "Changes", [since_last(job), moves(job), worthwhile(job), late]),
                  group("setup", "Setup", [settings(job), resolve, importer(False)])]
    groups = [g for g in groups if g]
    jump = '<nav aria-label="On this page">' + " ".join(
        f'<a href="#{name}">{title}</a>' for name, title in re.findall(r'<section id="(\w+)"><h2>([^<]*)</h2>', "".join(groups))) + "</nav>"
    return page(job, "Fantasy of Trees", "\n".join([importer(True), jump] + groups))


def totals(job):
    ms = plan.metrics(job)
    used = [m["total"] for m in ms if m["stops"]]
    out = []
    out.append('<h3>Totals</h3><table><thead><tr><th class="n">Truck<th class="n">Stops<th class="n">Load<th class="n">Driving'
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
               f'Each truck holds {job.config["capacity"]}; a <mark>marked</mark> load is past that.</p>')
    return "\n".join(out)


def settings(job):
    c = job.config
    # an S-route item nobody can deliver is a typo or a change of plan: say which, right under the list
    _, items = inventory(job)
    on_trucks = {code for s in job.stops for code in keys(s["items"])}
    unknown = [x for x in c["special_items"] if items and x not in items["designers"]]
    idle = [x for x in c["special_items"] if x not in on_trucks and x not in unknown]
    flags = ((f'<p><mark>Not in the spreadsheet: {escape(", ".join(unknown))}.</mark> Check the code.</p>' if unknown else "")
             + (f'<p><mark>Not among the delivery stops: {escape(", ".join(idle))}.</mark> '
                'Sold for pick-up, not sold, or not imported yet; it has no effect on the routes.</p>' if idle else ""))
    return template("settings", **{k: c[k] for k in ("trucks", "special_trucks", "depart", "minutes_per_stop", "move_minutes", "swap_minutes",
                                                     "solve_minutes", "solve_cores", "capacity")},
                    sizes=escape(", ".join(f"{k} {v:g}" for k, v in c["sizes"].items())),
                    special_items=escape(", ".join(c["special_items"])), special_flags=flags)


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
    out.append(webmap(shown, "#route-{}"))
    out.append('<h2>Routes</h2><div class="routes">')
    for m in used:
        if m["stops"]:
            out.append(f'<section data-truck="{m["truck"]}" id="route-{m["truck"]}"><h4>{name.get(m["truck"], "Truck %d" % m["truck"])}</h4>'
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
                   f'<td>{when(f.stat().st_mtime)}' for f in files)
    return page(job, "Archive", template("archive", count=len(files), rows=rows))


def truck(job, n):
    m = plan.metrics(job)[n - 1]
    index_, secs, _ = job.times()
    out = [f'<h1>Truck {job.label(n)}</h1>',
           f'<p>{m["stops"]} stops, load {m["load"]:g} of {job.config["capacity"]}, {plan.hm(m["drive"])} driving, '
           f'{plan.hm(m["total"])} total, {m["miles"]:.0f} miles. '
           + (f'<a href="/pdf/truck-{n:02d}.pdf">Print packet: loading sheet and turn-by-turn directions</a>'
              if m["stops"] else "") + "</p>",
           f'<p>Leaving at {plan.clock(job, 0)}, with {job.config["minutes_per_stop"]} minutes at each stop.</p>',
           '<table><thead><tr><th class="n">Stop<th class="n">Arrives<th class="n">Leg<th>Items<th>Address<th><tbody>']
    prev = 0
    arrives = plan.arrivals(job, m["ids"])
    for k, stop_id in enumerate(m["ids"], start=1):
        s = job.stop(stop_id)
        leg, prev = secs[prev][index_[stop_id]], index_[stop_id]
        note = " (location approximate)" if s["match"] in ("nearby", "street", "est") else ""
        out.append(f'<tr><td class="n">{k}<td class="n">{plan.clock(job, arrives[k - 1])}<td class="n">{leg / 60:.0f} min<td><b>{escape(s["items"])}</b>'
                   f'<td>{escape(s["street"])}, {escape(s["city"])} {escape(s["zip"])}{note}'
                   f'<td><form method="post" action="/remove"><button name="id" value="{stop_id}">Take off</button></form>')
    if m["ids"]:
        out.append(f'<tr><td><td class="n">{plan.clock(job, arrives[-1])}<td class="n">{secs[prev][0] / 60:.0f} min<td colspan="3">back to '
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
        out.append(f"<p>{why} in a map, copy its coordinates, and paste them here.</p>" + template("locate", id=stop_id))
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
               + template("locate", id=stop_id)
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
        # packets name each item's designer, from the spreadsheet as it stands now
        inventory(job)
        work.run("pdf", job.dir)
    return path.read_bytes()

