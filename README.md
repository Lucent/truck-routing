# Truck routing

Delivery routing for a charity auction: about 100 sold items, about 10 trucks, one day.
The app decides which truck carries each stop and in what order. It keeps finish times even,
fits in late sales without upsetting trucks already loaded, and prints the paperwork.

It runs entirely offline. Addresses are looked up against a local address file and drive times
come from a local road graph, so no address is ever sent to an outside service.

## The problem

This is a **capacitated vehicle routing problem (CVRP)** with a **min-max (makespan)** objective.
Each truck's stop order is a traveling salesman problem nested inside it. The solver
([OR-Tools](https://developers.google.com/optimization/routing)) minimizes:

- **total driving**, from real road drive times ([Valhalla](https://github.com/valhalla/valhalla)) plus a fixed time at each stop
- **the spread of finish times**: a global span cost whose weight is set on the page (`balance`, 0–100), so no one truck is out until dark
- **overloading**: capacity is soft. Item sizes vary by item code, and each item past a truck's capacity costs ten hours of driving, so a plan always comes out and any overloaded truck is flagged
- **changes to the routes as drawn**: moving a stop off the truck a person assigned it to costs `move_minutes`, so the solver only changes what pays for itself

Further rules:

- Some stops are **pinned** to a truck or kept off every truck.
- **Special deliveries** ride only the separate S routes.
- A solve runs a **portfolio of parallel searches**: about 16 combinations of first-solution strategy and metaheuristic (guided local search, tabu, simulated annealing), one per core. The lowest objective wins.

## Late additions

Items keep selling until the trucks leave. In the final stretch the plan holds still and changes are kept small:

- **Cheapest insertion** lists the best places to slot a new stop into the existing routes. Nothing on the trucks has to move.
- An **import that only fits in what is new**: planned stops keep their truck and order, new ones are inserted, and canceled ones drop out.
- **Worthwhile changes** lists up to five single moves or two-stop swaps that each save at least ten minutes of driving. Nothing changes until someone clicks one.

## The show floor

The items stand on a show floor before they are loaded, and the floor plan is an Illustrator file. The app
reads it directly (it is a PDF inside) with the standard library:

- every item's position, from its code written on the plan
- what is solid: booths, platforms and tables are the closed outlines inside the hall
- detail figures drawn to the side, mapped back onto their footprint on the floor

Each truck has a staging square on the plan and one line in its color, from the square past every one of its
items in the order that walks least, around everything solid (shortest paths on a grid, straightened and
rounded). Trucks are routed in turn, and floor an earlier line uses costs more, so the lines run side by side
and cross only where they must. Items are listed in loading order with the walk to the square. Drag a square
and the lines are drawn again.

## Locations

Geocoding is done locally against [Overture](https://overturemaps.org/) address points, queried with DuckDB.
Every stop gets a match quality: exact, nearby, street, or a hand-dropped pin. A location safeguard flags:

- stops with no house number
- inexact matches
- address points far from the pin a person dropped
- spots that moved since the last import

Each flagged stop is corrected on a map or approved. An approval holds until the address or spot changes.

## Input and output

**In**
- the routing spreadsheet (`.xlsx`)
- Microsoft Streets & Trips `.est` files. These are read directly: an OLE container holding an Access database, with pin positions stored as Morton codes.

**Out**
- an interactive map: MapLibre over locally served vector tiles, with route colors chosen to stay distinct under deuteranopia
- per-truck loading and pick lists
- turn-by-turn route packets with arrival times and a QR code per stop that opens phone navigation
- a call sheet with the arrival hour to promise each customer
- a list of unsold items

Past years' files can be loaded to compare how they were drawn against the solver's plan.

## Design

- The web server is the Python standard library only, with server-rendered HTML and plain forms. It idles at about 35 MB.
- Anything heavy runs as a child process: Valhalla, DuckDB, ReportLab, openpyxl, and the solve itself.
- The container is stock `python:slim` with the code mounted read-only. There is no image to build.
- No dependency is pinned. `requirements.txt` and `package.json` name packages only, there is no lockfile, and each `./install.sh` takes the newest of everything. Python packages go into `./lib`; MapLibre and the Protomaps styles go into `static/vendor/`. Both installs run in stock containers, so the host needs only Docker.
- Behind HTTP Basic auth, published through a Cloudflare tunnel.

## Running it

```sh
cp .env.example .env        # set PASSWORD and TUNNEL_TOKEN
./install.sh                # Python packages into ./lib, browser libraries into static/vendor/
docker compose up -d        # app and tunnel
```

The app also needs reference data in `data/`, which is not in git. It needs internet to build and is rarely rebuilt:

| Data | Built by |
|---|---|
| `data/addresses.parquet` | `scripts/fetch_addresses.py` (Overture address points for the region) |
| `data/valhalla/` | Geofabrik state extract → pyvalhalla's `valhalla_build_tiles` |
| `data/tiles/` | `scripts/fetch_tiles.mjs` (Protomaps vector tiles, zoom 0–15) |
| printed-map backdrop | `scripts/backdrop.py` |

`CLAUDE.md` is the detailed reference: job file formats, the `.est` encoding, and the operational rules.
