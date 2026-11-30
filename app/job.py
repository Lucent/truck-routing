"""A job is one year's delivery: a folder holding config.json, stops.csv and plan.json.

usage: job.py new JOBDIR SOURCE.csv     start a job from a stops CSV or an est_to_csv export
       job.py geocode JOBDIR            resolve any stops that have no coordinates yet

stops.csv columns:
  id         stable number, assigned here
  items      item codes at this address, e.g. "F-1, AA-1"
  street, city, state, zip
  truck      blank = solver decides, a number = fixed to that truck, x = not on any truck
  special    1 = a special delivery, only ever on the S routes (as is any stop carrying an
             item code listed in config special_items)
  was_truck  truck it rode on in an imported .est (for comparison only)
  name, phone, note   optional customer and delivery details, printed on the route sheet
  lat, lon   filled by geocode; type them in yourself for a house the lookup cannot find
  match      exact / nearby / street / none / override, or from an imported .est pin:
             pin (dropped on the house by hand) / est (Streets & Trips' own placement, about 100 m off)
  pin_lat, pin_lon   where the imported .est pin sat; used only when the address lookup is not exact
  pin_placed         1 if that pin was dropped on the map by hand rather than placed from an address
"""
import csv
import hashlib
import json
import re
import sys
from pathlib import Path

FIELDS = ["id", "items", "street", "city", "state", "zip", "truck", "was_truck",
          "name", "phone", "note", "lat", "lon", "match", "matched_as", "pin_lat", "pin_lon", "pin_placed",
          "special"]

DEFAULT_CONFIG = {
    "depot": {"name": "Knoxville Convention Center", "street": "701 Henley St",
              "city": "Knoxville", "zip": "37902", "lat": "", "lon": ""},
    "trucks": 8,
    # S routes: numbered after the trucks, shown as SP-1, SP-2; they carry the special deliveries only
    "special_trucks": 2,
    "special_items": ["C-57", "C-77", "B-10", "HM-3", "F-30", "B-7", "M-21", "F-13", "TT-86", "TT-97", "TT-103"],
    "capacity": 8,
    # when the trucks leave the depot, 24-hour HH:MM: arrival times on pages and printouts count from it
    "depart": "09:00",
    "minutes_per_stop": 20,
    # driving a stop must save before it leaves the truck it was drawn on in the .est
    "move_minutes": 5,
    # driving a change made by hand must save to be offered: each one means re-tagging, re-staging and reprinting
    "swap_minutes": 10,
    "solve_minutes": 5,
    # parallel searches per solve, one core each
    "solve_cores": 16,
    "balance": 50,
    "sizes": {"PT": 0.5, "M": 0.5, "C": 0.1, "D": 0.1, "TT": 0.1, "S": 0.1, "default": 1},
}


class Job:
    def __init__(self, path):
        self.dir = Path(path)
        # settings added since a job was started take their defaults
        self.config = DEFAULT_CONFIG | json.loads((self.dir / "config.json").read_text())
        with open(self.dir / "stops.csv", newline="") as f:
            self.stops = list(csv.DictReader(f))
        plan = self.dir / "plan.json"
        raw = json.loads(plan.read_text())["routes"] if plan.exists() else {}
        self.routes = {int(k): v for k, v in raw.items()}
        self._times = None

    # ---- files

    def save_stops(self):
        with open(self.dir / "stops.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
            w.writeheader()
            w.writerows(self.stops)
        self._times = None

    def save_plan(self):
        (self.dir / "plan.json").write_text(json.dumps({"routes": self.routes}, indent=1))

    # ---- stops

    def stop(self, stop_id):
        return next(s for s in self.stops if int(s["id"]) == int(stop_id))

    def located(self):
        """Stops that ride on a truck and have a location."""
        return [s for s in self.stops if s["truck"].strip().lower() != "x" and s["lat"] and s["lon"]]

    def unroutable(self):
        """Located stops with no drive time to or from the depot, e.g. snapped onto a road cut off from the rest."""
        if not self.located():
            # a job with no stops located yet has no drive times, and its depot may not be located either
            return []
        index, secs, _ = self.times()
        return [s for s in self.located() if secs[0][index[int(s["id"])]] is None or secs[index[int(s["id"])]][0] is None]

    def active(self):
        """Stops the solver can put on a truck: located and reachable by road."""
        cut_off = {s["id"] for s in self.unroutable()}
        return [s for s in self.located() if s["id"] not in cut_off]

    def unresolved(self):
        return [s for s in self.stops if s["truck"].strip().lower() != "x" and not (s["lat"] and s["lon"])]

    def unassigned(self):
        placed = {i for ids in self.routes.values() for i in ids}
        return [s for s in self.active() if int(s["id"]) not in placed]

    # ---- trucks

    def vehicles(self):
        """Truck numbers: the regular trucks 1..trucks, then the S routes."""
        return list(range(1, int(self.config["trucks"]) + int(self.config["special_trucks"]) + 1))

    def label(self, truck, short=False):
        n = int(truck) - int(self.config["trucks"])
        return (f"S{n}" if short else f"SP-{n}") if n > 0 else str(truck)

    def special(self, stop):
        listed = set(codes(" ".join(self.config["special_items"])))
        return stop.get("special") == "1" or bool(listed & set(codes(stop["items"])))

    def allowed(self, stop):
        """Trucks this stop may ride: the S routes for a special delivery, otherwise the regular trucks.
        With no S routes set, special deliveries ride the regular trucks."""
        trucks = int(self.config["trucks"])
        return [t for t in self.vehicles() if (t > trucks) == self.special(stop)] or self.vehicles()

    def save_config(self):
        (self.dir / "config.json").write_text(json.dumps(self.config, indent=1))

    def size(self, stop):
        """Truck space a stop takes: the sum of its items' sizes from config."""
        sizes = self.config["sizes"]
        codes = re.findall(r"\b([A-Z]+)-\d+", stop["items"])
        if not codes:
            return sizes.get("default", 1)
        return sum(sizes.get(c, sizes.get("default", 1)) for c in codes)

    def add_stop(self, items, street, city, zipc, truck=""):
        new_id = max([int(s["id"]) for s in self.stops] or [0]) + 1
        row = dict.fromkeys(FIELDS, "")
        row.update(id=str(new_id), items=items, street=street, city=city, state="TN", zip=zipc, truck=truck)
        self.stops.append(row)
        return row

    # ---- locations

    def geocode(self):
        """Fill coordinates for stops that lack them. Returns the rows it touched."""
        import geocode as g
        index = g.load_index()
        todo = [s for s in self.stops if not (s["lat"] and s["lon"])]
        depot = self.config["depot"]
        if not (depot["lat"] and depot["lon"]):
            todo.append(depot)
        for row in todo:
            number, name = g.split_street(row["street"])
            lon, lat, match, as_ = g.lookup(number, g.street_key(name), row["zip"][:5], *index)
            if lat is not None:
                row["lat"], row["lon"] = f"{lat:.6f}", f"{lon:.6f}"
            row["match"], row["matched_as"] = match, as_
            # the address point is the house; an imported pin only stands in when the lookup is not exact
            if match != "exact" and row.get("pin_lat"):
                row["lat"], row["lon"] = row["pin_lat"], row["pin_lon"]
                row["match"] = "pin" if row.get("pin_placed") else "est"
                row["matched_as"] = (f"{'pin placed by hand' if row.get('pin_placed') else 'Streets & Trips pin'}; "
                                     f"lookup found {match} {as_}").strip()
        for s in self.stops:
            if s["lat"] and s["lon"] and not s["match"]:
                s["match"] = "override"
        self.save_stops()
        self.save_config()
        return todo

    def times(self):
        """(index, seconds, miles): index maps stop id -> matrix row, the depot is id 0."""
        if self._times:
            return self._times
        ids, points, key = self._points()
        cache = self.dir / "matrix.json"
        data = json.loads(cache.read_text()) if cache.exists() else {}
        if data.get("key") != key:
            # Valhalla works them out in a process of its own (work.py), from the stops as saved
            import work
            work.run("times", self.dir)
            data = json.loads(cache.read_text())
            assert data["key"] == key, "stops changed in memory without being saved"
        self._times = ({i: n for n, i in enumerate(ids)}, data["seconds"], data["miles"])
        return self._times

    def _points(self):
        """Stop ids in matrix order, their (lat, lon), and the key a cached matrix must carry to match them."""
        import matrix
        depot = self.config["depot"]
        ids = [0] + [int(s["id"]) for s in self.located()]
        points = [(float(depot["lat"]), float(depot["lon"]))] + \
                 [(float(s["lat"]), float(s["lon"])) for s in self.located()]
        return ids, points, hashlib.sha1(json.dumps([matrix.VERSION, points]).encode()).hexdigest()

    def build_times(self):
        """Compute the drive times and write matrix.json. Runs as a task in work.py."""
        import matrix
        _, points, key = self._points()
        secs, miles = matrix.matrix(points)
        (self.dir / "matrix.json").write_text(json.dumps({"key": key, "seconds": secs, "miles": miles}))


def sizes(text):
    """Truck space per item-code prefix from "PT .5, M .5, default 1"."""
    out = {("default" if k.lower() == "default" else k.upper()): float(v)
           for k, v in re.findall(r"([A-Za-z]+)\s*[:=]?\s*(\d*\.?\d+)", text)}
    return {"default": 1.0} | out


def codes(text):
    """Item codes in a label, normalized: "f13, tt-86" gives ["F-13", "TT-86"]."""
    return [f"{a.upper()}-{int(n)}" for a, n in re.findall(r"\b([A-Za-z]+)\s*-?\s*(\d+)\b", text)]


def write_stops(jobdir, rows):
    """Start or restart a job folder with these stops; any earlier plan is dropped."""
    jobdir = Path(jobdir)
    jobdir.mkdir(parents=True, exist_ok=True)
    with open(jobdir / "stops.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    if not (jobdir / "config.json").exists():
        (jobdir / "config.json").write_text(json.dumps(DEFAULT_CONFIG, indent=1))
    (jobdir / "plan.json").unlink(missing_ok=True)


def new(jobdir, source):
    rows = []
    with open(source, newline="") as f:
        for r in csv.DictReader(f):
            row = dict.fromkeys(FIELDS, "")
            row.update({k: r[k] for k in FIELDS if k in r and r[k]})
            symbol = r.get("pin_symbol", "")
            if symbol:
                # Streets & Trips export: numbered pins 218-227 are trucks 1-10, pin 286 marks
                # the special deliveries, the convention center is the depot, any other pin is off
                if r["street"].startswith("701 Henley") or "Convention Center" in r["items"]:
                    continue
                row["pin_placed"] = r.get("placed", "")
                n = int(symbol) - 217
                if 1 <= n <= 10:
                    row["was_truck"] = str(n)
                elif int(symbol) == 286:
                    row["special"] = "1"
                else:
                    row["truck"] = "x"
            row["id"] = str(len(rows) + 1)
            rows.append(row)
    write_stops(jobdir, rows)
    print(len(rows), "stops")


def report(job):
    counts = {}
    for s in job.stops:
        counts[s["match"] or "missing"] = counts.get(s["match"] or "missing", 0) + 1
    print(len(job.stops), "stops:", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))


if __name__ == "__main__":
    if sys.argv[1] == "new":
        new(sys.argv[2], sys.argv[3])
        job = Job(sys.argv[2])
        job.geocode()
        report(job)
    elif sys.argv[1] == "geocode":
        job = Job(sys.argv[2])
        job.geocode()
        report(job)
