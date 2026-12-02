# Tree routing

Delivery routing for Fantasy of Trees (East Tennessee Children's Hospital fundraiser). About 60–100 sold items leave the Knoxville Convention Center on about 10 trucks. The app assigns stops to trucks, orders them, balances finish times, slots in late additions, and prints loading sheets and turn-by-turn packets.

Served at https://routing.lucent.tools (HTTP Basic; the app checks only the password, set in `.env`).

## Rules

- Delivery addresses are private. Everything runs locally: no address goes to an outside geocoder or routing service. Never print stops, `.env` values or job files into a session.
- The site runs from the docker host (`docker.bluff`, `/srv/docker/tree-routing`), which also runs the tunnel; that folder is the working copy. The same tunnel token must never run on two hosts at once: requests would split between two different jobs. Reach other machines with `ssh.exe`.
- Web pages follow `~/Ptree/AGENTS.md` and `~/Ptable/STYLE.md`: semantic HTML, native controls, `system-ui`, no font sizes, state in the DOM, no speculative error handling. No headless browsers or screenshots; the user does visual checks. Test with curl.
- The look is Ptable's: a soft page (`--page`) with sheets (`--sheet`) lifted by its two-layer shadow, which deepens under the pointer (`--resting`, `--raised`, `--pressed`, all at the top of `site.css`). A new surface joins the one sheet rule; a new control uses the same shadows and `--lift` instead of a border. Tabs are radios unseen behind their labels, the checked one underlined in its own ink.
- Python packages live in `./lib` and browser libraries in `static/vendor/`, both filled by `./install.sh` (pip in `python:slim`, npm in `node:slim`); never system packages, and no Node on the host. Nothing is pinned: `requirements.txt` and `package.json` name packages only, and `.npmrc` turns off the lockfile.
- The web server imports only the standard library and this project's light modules. Anything needing Valhalla, DuckDB, ReportLab or openpyxl is a task in `app/work.py`, run as a child process; a solve is `app/plan.py` as a child process. Keep it that way: the server idles at about 35 MB.
- Pages say distances in feet and miles (`checks.far`); the code measures and compares in meters.
- The job volume holds only what the app writes. Do not copy data into `jobs/` by hand; stops arrive through the page's Import form.

## Layout

| Path | What |
|---|---|
| `app/server.py` | Entry point: stdlib `http.server`, routing, the password check, static files and tiles; forms post and redirect |
| `app/pages.py` | Every page, server-rendered; fixed markup is in `templates/` (`string.Template`, `$name` placeholders) |
| `app/checks.py` | The location safeguard: concerns, approvals, moved stops, distances |
| `app/imports.py` | Uploaded files: importing stops, carrying the plan and locations over, saving past years' files |
| `app/years.py` | Past years: which years the archive holds, building each into a job |
| `app/solving.py` | Starting a background solve of the current job; `SOLVING` while one runs |
| `app/work.py` | The heavy tasks (`geocode`, `times`, `map`, `pdf`, `convert`, `items`, `floor`), each run as a child process by `work.run` |
| `app/conf.py` | How the server was started: job folder, port, password, archive and years folders |
| `app/job.py` | A job folder (`config.json`, `stops.csv`, `plan.json`, `matrix.json`, `map.html`, `pdf/`), geocoding, drive-time cache |
| `app/plan.py` | OR-Tools solve, per-truck metrics, cheapest-insertion options for late stops |
| `app/geocode.py` | Address lookup against `data/addresses.parquet` (Overture address points); `street_types.json` is the USPS street-type table |
| `app/matrix.py` | Valhalla drive times and routes from `data/valhalla` |
| `app/pdf.py`, `app/map.py` | ReportLab printouts; `map.py` also writes the web map's markup |
| `app/floor.py` | The show floor from the Illustrator plan: item positions, what is solid, the walk from each item to its truck's staging square. Standard library only |
| `app/colors.py`, `app/palette.json` | Twelve route colors per theme, chosen for worst-pair CIEDE2000 under deuteranopia; served as `/trucks.css` |
| `app/est_to_csv.py`, `app/xlsx_to_csv.py` | Read Streets & Trips `.est` files (OLE container holding an Access database) and the routing spreadsheet |
| `static/site.css`, `static/theme.js`, `static/solving.js` | The stylesheet, the theme checkbox's memory, the solve progress bar |
| `static/map.js` | MapLibre map over local vector tiles; stops are HTML links with `interestfor` hint popovers |
| `static/spot.js` | The hand-check map: the checked row's spots (in use, `.est` pin, last import) framed together, no closer than zoom 15 (about half a mile across); on a stop's page a click fills in coordinates |
| `static/floor.js` | Dragging the floor plan's staging squares; a drop posts the spot and sets the lines it gets back in place |
| `static/base.js` | The MapLibre style both maps share: local basemap with overlay layers under its labels |
| `static/vendor/` | Not in git: MapLibre and the Protomaps basemap styles copied out of `node_modules`, and the Protomaps sprites downloaded, by `scripts/vendor.mjs` after `npm install`. `package.json` names packages only and there is no lockfile, so each `./install.sh` takes the newest. Nothing else is fetched from outside except the map's label fonts, which `base.js` loads from Protomaps' host (`protomaps.github.io/basemaps-assets`); offline, MapLibre draws the labels itself in the browser's sans-serif |
| `data/tiles/` | Protomaps vector tiles, `z/x/y.mvt.gz`, zoom 0–15, for longitude -85.0 to -82.9 and latitude 35.15 to 36.65 only. A stop outside that box shows a blank map up close: widen the box in `scripts/fetch_tiles.mjs` and rerun it (it fetches only what is missing) |
| `data/`, `lib/`, `node_modules/`, `jobs/`, `.env` | Not in git: reference data, installed packages, the job volume, secrets |
| `scripts/` | One-off builders of the reference data and the palette |

## Run and deploy

```
./install.sh                         # once, and after `docker compose pull`: fills ./lib and static/vendor/
docker compose up -d                 # app + cloudflared tunnel
docker compose restart app           # after any change under app/
docker compose logs -f app
```

There is no image to build: the app container is stock `python:slim` with `app/`, `static/`, `templates/`, `data/` and `lib/` mounted read-only and `jobs/` writable. Templates and static files are read on each request, so they take effect on reload; Python modules need the restart. The container serves the job at `jobs/current`. `.env` holds `PASSWORD`, `TUNNEL_TOKEN` and optionally `LOCAL_PORT` (the address the app is published on without the tunnel: `192.168.50.50:8084` on the docker host, `127.0.0.1:8080` by default); the tunnel's public hostname routes to `http://app:80`.

To test a change without touching the real job, run a second `python:slim` container with the same mounts except `--tmpfs /app/jobs:uid=33,gid=33`, copy `jobs/` into it from a read-only mount, and drive it with HTTP requests. Comparing each page's `<main>` against the live site catches unintended changes.

## Job files

- `stops.csv`: `truck` blank lets the solver decide, a number fixes the stop to that truck, `x` keeps it off every truck. `lat`/`lon` typed by hand override the lookup. `name`, `phone`, `note` print on the route sheet.
- `config.json`: `trucks` (regular trucks), `special_trucks` (S routes, numbered after the trucks and shown as SP-1, SP-2), `special_items` (item codes that always ride the S routes; editable on the page), `capacity`, `minutes_per_stop`, `balance` (0–100, weight on equal finish times), `sizes` (truck space per item-code prefix, e.g. `{"A": 1, "TT": 0.25, "default": 1}`), `depot`.
- Item labels look like `A-9, TT-5`: the first code is the main item, the rest ride along and appear on the pick list.
- `jobs/archive/`: past years' `.est` files, and the floor plan `.ai`, dropped on the `/archive` page, kept under their own names for improving the app; never imported into the job. Holds addresses: same reading rule as `uploads/`.
- The header's year select lists every year that has a file in `jobs/archive/` (year = when Streets & Trips last saved it; several files in a year: the one saved last). `/year/YYYY` shows that year as a job built in `jobs/years/YYYY/` (`years.build_year`, `years.start_year`, `pages.year`): pins 218–229 are trucks 1–12 (2015 was drawn with pins 2–11), 286 and 287 are routes S and T (numbered after that year's last truck, named in the year's `config.json` `route_names`), every stop stays on the truck it was drawn on, and `plan.py solve --as-drawn` orders each truck into its shortest loop. It is built in the background on first view and rebuilt when the archived file is newer.
- `uploads/`: every `.est` uploaded through Import, kept as `YYYYMMDD-HHMMSS.est` for debugging the importer. Holds addresses; read from it with scripts that print only structure and numbers.
- The routing spreadsheet (`.xlsx`) is the main source: Import reads its `Delivery` tab (`app/xlsx_to_csv.py`). Rows sharing an address or tied by `Deliver With` are one stop; `Route #` 1–N is the drawn truck, `Sponsor N` is S route N (`was_truck` = trucks + N, `special = 1`); purchaser name and phone print on the route sheet. Stops are matched across imports by item code (`checks.keys`), and a location found by an earlier import is kept when the new address does not match exactly (`imports.keep_locations`).
- Imported `.est` pins: symbols 218–227 are trucks 1–10 (kept as `was_truck` for comparison), symbol 286 marks a special delivery (`special = 1`, S routes only; the file does not say which S route), the convention center pin is dropped, any other symbol becomes `truck = x`.
- `stops.csv` `special`: 1 keeps a stop on the S routes, as does any item code in `special_items`; the solver splits them between the S routes however is shortest and never puts them on a regular truck.
- A pin's position is `Grid`/`Precision` in `UD_Main`: one 64-bit Morton code, even bits latitude, odd bits longitude, 360/2³² degrees per unit (`est_to_csv.position`). Pins placed from an address sit about 100 m from the house. Pins dropped by hand have no `GeocodeShort`; their address is typed in `NoteShort`. For every pin an exact address-point match wins; otherwise the pin stands in (`match = pin` if dropped by hand, `est` if Streets & Trips placed it; `est` is flagged approximate).

## Things that bite

- `./lib` holds compiled packages for the Python in `python:slim`. When a pull moves that image to a new Python, rerun `./install.sh` before restarting, or every task fails on import.
- The newest Python gets the newest OR-Tools, currently a 10.0 release candidate: `plan.py` uses its interface (`ortools.routing.python.routing`, snake_case methods), not the 9.x `pywrapcp` one. On ARM hosts OR-Tools has no wheel for that Python at all.
- The container filesystem is read-only; only `/tmp` and `/app/jobs` are writable. `HOME=/tmp` keeps DuckDB and ReportLab happy.
- `map.js` positions pins with `left`/`top` on every map move, not transforms, so popovers anchor correctly.
- A stop matched as `nearby` or `street` is only approximately located; printouts and pages flag it.
- A solve runs in the background as its own process for `solve_minutes`: a 10-second pass to learn the average route, then a portfolio of `solve_cores` parallel searches (`plan.VARIANTS`, one core each, different starts and metaheuristics), keeping the lowest objective. The container gets 18 cores for this. Measured on a 63-stop job: with nothing preallocated, 16 searches reach their best plan in under a minute and 32 found nothing better; a single search needs several minutes.
- The drawn `.est` routes are the plan to keep: a stop leaving its `was_truck` costs `move_minutes` (config, on the page) of driving, so the solver changes only what pays. Truck numbers stay the drawn ones.
- Every change to the stops solves every truck again (`solving.start_solve`): an import, a late stop once it is located, a location set by hand. A change that arrives while a solve is running stops that solve and starts a new one. Imports keep locations (`imports.keep_locations`) but not the plan. Putting a stop on a truck by hand ("Put it here", "Take off") lasts only until the next solve.
- Times of day are Knoxville time, 12-hour (`TZ` in `docker-compose.yml`; `pages.when`, `plan.clock`). Lengths of time read "4 h 43 min" (`plan.hm`) so they are never mistaken for a time of day.
- The routing spreadsheet also feeds `/unsold` and the designer named beside each item in the packets: `pages.inventory` takes the newest `.xlsx` from the job's `uploads/` or `jobs/archive/` and a task writes `items.json` (the `Avaliable` tab, spelled as the sheet spells it, and `Designer` from `Sold`). Its tabs: `Full List`, `Sold`, `Avaliable`, `Delivery`, `Pick-Up`; columns `Code`, `Designer`, `INV.`, `Route #`, purchaser and address, `D/P`, `Routed?`, `Deliver With`, `Status`, `Date Sold`, `Price`, `Payment Method`.
- The endgame runs from 6 pm Sunday through Monday (`conf.endgame`): the last surprises are fitted onto trucks already staged, so the plan holds still. The import form moves to the top of the page as a large prompt (`templates/endgame.html`) defaulting to "only fit in what is new" (`imports.carry_over`: planned stops keep truck and order, new ones are slotted in by cheapest insertion, vanished ones drop out); a late stop lists where it fits instead of re-solving; a moved location does not re-solve. To try it on another day, start the server with `conf.endgame` patched to return True.
- "Worthwhile changes" on the main page (`plan.changes`, `pages.worthwhile`, `POST /change`) lists up to five single changes to a plan that is otherwise staying put: one stop moved to another truck, or two stops traded, each saving at least `swap_minutes` (10) of driving against the plan as it stands. Nothing is applied without its button. Right after a full solve the list is normally empty; it earns its keep after endgame fit-ins.
- Arrival times count from `depart` in the config ("Trucks leave at" on the page): `plan.arrivals`, `plan.clock`, `plan.window`. They are on the truck page, in the packet, and in `call-sheet.pdf` (name, phone and the hour to promise, per stop). Each packet stop carries a QR code that opens phone navigation to the stop's located coordinates.
- Location safeguard (`checks.concerns`): after every import the page lists stops with no house number, an inexact match, an address point far from its pin (150 m hand-dropped, 500 m Streets & Trips), or a spot that moved over 150 m since the last import. Correct sets the spot (`match = override`, kept across imports); Approve records the address and spot in `approved.json` and asks again if either changes.
- Capacity is soft: the solver always returns a plan, charging ten hours of driving per item over capacity, and pages flag any truck loaded past it.

- The floor plan (`/floor`, and "On the floor" on each truck's page) comes from the newest `.ai` in `jobs/archive/`: an Illustrator file saved PDF-compatible, read by `app/floor.py` (`python app/floor.py PLAN.ai` prints what it finds; run it on a new year's file first). How the drawing is read: the largest closed outline is the hall and every other closed outline is solid; an item is its code as text, standing at the middle of the text (Illustrator writes `TT-12` as three strings, joined when they sit end to end); a detail figure's frame and its footprint on the floor carry the same "Fig. A" label, larger in the frame, and items in the frame are placed in the footprint; bare numbers in a figure take the prefix its footprint names in brackets, `(S)`. The scale is a guess: a booth square is taken as 10 ft (`floor.BOOTH_FEET`).
- A task writes `floor.json` in the job whenever the plan file, stops, routes, a spot or `floor.py` itself is newer: the plan, and per truck its staging spot, its items in loading order with the walk from the spot in feet, and one line from the spot past every item in the order that walks least (`floor.survey`; kept while the truck's spot and items are unchanged). The lines are redrawn every time, in truck order (`floor.line`): shortest paths on a 9-point grid (`floor.CELL`) where floor costs more on or beside an earlier truck's line, under a staging square, and the nearer it is to anything solid out to `REACH` cells (`LINE`, `BESIDE`, `WALL`). So each line runs in the open floor, dips in to an item and back out, keeps clear of the lines before it, and crosses one only where going around is dearer. It is then straightened over open unclaimed floor, smoothed, and relaxed into a curve of exactly `floor.POINTS` points (`floor.flow`), never moving nearer to something solid. Moving one square can therefore reroute other trucks' lines. Spots moved on the page are in `staging.json`, kept out of `config.json` so that moving one does not redraw the route map; unplaced trucks line up along the bottom wall from the left.
- After the trucks, the floor page's last choice is "Unsold + delivery": no truck is drawn, and the items the spreadsheet has unsold or sold for delivery are filled (`[data-status]`, `--unsold`, `--delivery`), with a table of each. Under the map, Checks lists where the spreadsheet, the floor plan, and the routes disagree (`pages.floor_checks`); a check that finds nothing prints nothing. For these the `items` task also writes `delivery` (route and Deliver With per code), `pickup`, `listed`, `sold`, and `odd` (a D/P that is neither D nor P) into `items.json`, and `floor.read` reports `blank` circles and codes written `twice`. `items.json` is rewritten when `work.py` is newer than it, as `floor.json` is for `floor.py`.
- Printouts carry a floor page per truck (`pdf.FloorMap`, `pdf.floor_page`, drawn from `floor.json`): after each loading sheet in `load-sheets.pdf` and the packets, and after the table in `pick-list.pdf`. The plan is 36 inches wide and its item codes are unreadable at page width, so the truck's items are numbered dots in loading order, named in the list under the map. `pages.printout` rewrites the PDFs when `floor.json` is newer, so a moved square reprints them on the next request.
- The floor page never reloads (Ptree's doctrine: the DOM is the state, mutate in place, animation is CSS). Which truck is drawn is a radio; `trucks.css` hides the others with sibling selectors, so the radios, the figure and the loading tables are siblings in `.stage`. `POST /staging` answers JSON (every line's `d`, every item's walk) and `floor.js` sets it in place; because every line has the same number of points, `transition: d` morphs the old line into the new. A square's position is its `transform`, read back from the DOM.

## Rebuilding reference data

Each needs internet and is rarely needed:

- `scripts/fetch_addresses.py`: address points for East Tennessee into `data/addresses.parquet`.
- Road graph: download the Geofabrik Tennessee extract to `data/tennessee-latest.osm.pbf`, then run pyvalhalla's `valhalla_build_tiles` (in `lib/bin`) with its tile folder set to `data/valhalla`.
- `scripts/backdrop.py`: major roads and towns for the printed map; needs `pip install osmium`.
- `scripts/fetch_tiles.mjs`: web map tiles; `pmtiles` comes from `package.json`.
- `scripts/palette.mjs`: route colors into `app/palette.json`; needs `~/Ptree/apache/htdocs/colors/math.js`.
