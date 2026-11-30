# Tree routing

Delivery routing for Fantasy of Trees (East Tennessee Children's Hospital fundraiser). About 60–100 sold items leave the Knoxville Convention Center on about 10 trucks. The app assigns stops to trucks, orders them, balances finish times, slots in late additions, and prints loading sheets and turn-by-turn packets.

Served at https://routing.lucent.tools (HTTP Basic; the app checks only the password, set in `.env`).

## Rules

- Delivery addresses are private. Everything runs locally: no address goes to an outside geocoder or routing service. Never print stops, `.env` values or job files into a session.
- The site runs from the docker host (`docker.bluff`, `/srv/docker/tree-routing`), which also runs the tunnel; that folder is the working copy. The same tunnel token must never run on two hosts at once: requests would split between two different jobs. Reach other machines with `ssh.exe`.
- Web pages follow `~/Ptree/AGENTS.md` and `~/Ptable/STYLE.md`: semantic HTML, native controls, `system-ui`, no font sizes, state in the DOM, no speculative error handling. No headless browsers or screenshots; the user does visual checks. Test with curl.
- Python changes go through the project `.venv` locally or the image; never system packages.
- Pages say distances in feet and miles (`web.far`); the code measures and compares in meters.
- The job volume holds only what the app writes. Do not copy data into `jobs/` by hand; stops arrive through the page's Import form.

## Layout

| Path | What |
|---|---|
| `tools/web.py` | The whole web app: stdlib `http.server`, server-rendered pages, forms post and redirect |
| `tools/job.py` | A job folder (`config.json`, `stops.csv`, `plan.json`, `matrix.json`, `pdf/`), geocoding, drive-time cache |
| `tools/plan.py` | OR-Tools solve, per-truck metrics, cheapest-insertion options for late stops |
| `tools/geocode.py` | Address lookup against `data/addresses.parquet` (Overture address points) |
| `tools/matrix.py` | Valhalla drive times and routes from `osm/valhalla/tiles` |
| `tools/pdf.py`, `tools/map.py` | ReportLab printouts; `map.py` also emits the web map's markup and truck-color CSS |
| `tools/est_to_csv.py` | Reads Streets & Trips `.est` files (OLE container holding an Access database) |
| `static/map.js` | MapLibre map over local vector tiles; stops are HTML links with `interestfor` hint popovers |
| `static/spot.js` | The hand-check map: the checked row's spots (in use, `.est` pin, last import) framed together, no closer than zoom 15 (about half a mile across); on a stop's page a click fills in coordinates |
| `static/base.js` | The MapLibre style both maps share: local basemap with overlay layers under its labels |
| `static/` | Vendored MapLibre, Protomaps basemap styles, fonts, sprites. No CDN at runtime |
| `tiles/` | Protomaps vector tiles, `z/x/y.mvt.gz`, zoom 0–15, for longitude -85.0 to -82.9 and latitude 35.15 to 36.65 only. A stop outside that box shows a blank map up close: widen the box in `fetch_tiles.mjs` and rerun it (it fetches only what is missing) |
| `tools/palette.json` | Twelve route colors per theme, chosen for worst-pair CIEDE2000 under deuteranopia |

## Run and deploy

```
docker compose up -d --build app     # after any change to tools/ or static/
docker compose up -d                 # app + cloudflared tunnel
docker compose logs -f app
./trees jobs/NAME 8000               # plain local server from .venv, no password, localhost only
```

Code and reference data are baked into the image, so edits need a rebuild. The container serves the job at `jobs/current`. `.env` holds `PASSWORD`, `TUNNEL_TOKEN` and optionally `LOCAL_PORT` (the address the app is published on without the tunnel: `192.168.50.50:8084` on the docker host, `127.0.0.1:8080` by default); the tunnel's public hostname routes to `http://app:80`.

To test a build without touching the real job, run the image with `--tmpfs /app/jobs:uid=33,gid=33` and drive it with HTTP requests from `docker exec`.

## Job files

- `stops.csv`: `truck` blank lets the solver decide, a number fixes the stop to that truck, `x` keeps it off every truck. `lat`/`lon` typed by hand override the lookup. `name`, `phone`, `note` print on the route sheet.
- `config.json`: `trucks` (regular trucks), `special_trucks` (S routes, numbered after the trucks and shown as SP-1, SP-2), `special_items` (item codes that always ride the S routes; editable on the page), `capacity`, `minutes_per_stop`, `balance` (0–100, weight on equal finish times), `sizes` (truck space per item-code prefix, e.g. `{"A": 1, "TT": 0.25, "default": 1}`), `depot`.
- Item labels look like `A-9, TT-5`: the first code is the main item, the rest ride along and appear on the pick list.
- `jobs/archive/`: past years' `.est` files dropped on the `/archive` page, kept under their own names for improving the app; never imported into the job. Holds addresses: same reading rule as `uploads/`.
- The header's year select lists every year that has a file in `jobs/archive/` (year = when Streets & Trips last saved it; several files in a year: the one saved last). `/year/YYYY` shows that year as a job built in `jobs/years/YYYY/` (`web.build_year`, `web.start_year`, `web.year`): pins 218–229 are trucks 1–12 (2015 was drawn with pins 2–11), 286 and 287 are routes S and T (numbered after that year's last truck, named in the year's `config.json` `route_names`), every stop stays on the truck it was drawn on, and `plan.py solve --as-drawn` orders each truck into its shortest loop. It is built in the background on first view and rebuilt when the archived file is newer.
- `uploads/`: every `.est` uploaded through Import, kept as `YYYYMMDD-HHMMSS.est` for debugging the importer. Holds addresses; read from it with scripts that print only structure and numbers.
- The routing spreadsheet (`.xlsx`) is the main source: Import reads its `Delivery` tab (`tools/xlsx_to_csv.py`). Rows sharing an address or tied by `Deliver With` are one stop; `Route #` 1–N is the drawn truck, `Sponsor N` is S route N (`was_truck` = trucks + N, `special = 1`); purchaser name and phone print on the route sheet. Stops are matched across imports by item code (`web.keys`), and a location found by an earlier import is kept when the new address does not match exactly (`web.keep_locations`).
- Imported `.est` pins: symbols 218–227 are trucks 1–10 (kept as `was_truck` for comparison), symbol 286 marks a special delivery (`special = 1`, S routes only; the file does not say which S route), the convention center pin is dropped, any other symbol becomes `truck = x`.
- `stops.csv` `special`: 1 keeps a stop on the S routes, as does any item code in `special_items`; the solver splits them between the S routes however is shortest and never puts them on a regular truck.
- A pin's position is `Grid`/`Precision` in `UD_Main`: one 64-bit Morton code, even bits latitude, odd bits longitude, 360/2³² degrees per unit (`est_to_csv.position`). Pins placed from an address sit about 100 m from the house. Pins dropped by hand have no `GeocodeShort`; their address is typed in `NoteShort`. For every pin an exact address-point match wins; otherwise the pin stands in (`match = pin` if dropped by hand, `est` if Streets & Trips placed it; `est` is flagged approximate).

## Things that bite

- The base image is pinned to Python 3.14: `ortools` has no wheels for 3.15, and `python-crfsuite` needs the compile stage.
- The container filesystem is read-only; only `/tmp` and `/app/jobs` are writable. `HOME=/tmp` keeps DuckDB and ReportLab happy.
- `map.js` positions pins with `left`/`top` on every map move, not transforms, so popovers anchor correctly.
- A stop matched as `nearby` or `street` is only approximately located; printouts and pages flag it.
- A solve runs in the background as its own process for `solve_minutes`: a 10-second pass to learn the average route, then a portfolio of `solve_cores` parallel searches (`plan.VARIANTS`, one core each, different starts and metaheuristics), keeping the lowest objective. The container gets 14 cores for this.
- The drawn `.est` routes are the plan to keep: a stop leaving its `was_truck` costs `move_minutes` (config, on the page) of driving, so the solver changes only what pays. Truck numbers stay the drawn ones.
- An import keeps the plan (`web.carry_over`): pins are matched to `previous/` by label and stay on their planned truck and order, so the same moves are listed again; new pins are slotted in by cheapest insertion. Only a first import, or a mostly different file, solves afresh.
- Location safeguard (`web.concerns`): after every import the page lists stops with no house number, an inexact match, an address point far from its pin (150 m hand-dropped, 500 m Streets & Trips), or a spot that moved over 150 m since the last import. Correct sets the spot (`match = override`, kept across imports); Approve records the address and spot in `approved.json` and asks again if either changes.
- Capacity is soft: the solver always returns a plan, charging ten hours of driving per item over capacity, and pages flag any truck loaded past it.

## Rebuilding reference data

Each needs internet and is rarely needed:

- `tools/fetch_addresses.py`: address points for East Tennessee into `data/addresses.parquet`.
- Road graph: download the Geofabrik Tennessee extract to `osm/`, then `valhalla_build_tiles` from the `.venv` (put `.venv/bin` on `PATH`).
- `tools/backdrop.py`: major roads and towns for the printed map.
- `tools/fetch_tiles.mjs`: web map tiles; needs `npm install pmtiles` under `vendor/`.
- `tools/palette.mjs`: route colors; needs `~/Ptree/apache/htdocs/colors/math.js`.
