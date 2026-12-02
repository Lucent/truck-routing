"""The web server for one delivery job.

usage: server.py JOBDIR [PORT]        then open http://localhost:8000

Listens on this machine only unless HOST is set. If PASSWORD is set, every request
must carry it as the HTTP Basic password (any user name); the Docker deployment
requires it because the tunnel makes the page reachable from the internet.
Every page is rebuilt from the job's files on each request, so edits made to
stops.csv or config.json by hand show up on reload. A missing JOBDIR starts as an empty job.

This process is standard library only. Routing, PDFs, address lookup and file conversion
run as tasks in work.py, and a solve as plan.py, each in a process of its own.
"""
import base64
import hmac
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote

import colors
import conf
import floor as floors
import job as jobs
import plan
import work
from checks import approved, fingerprint, keys
from conf import HOST, JOBDIR, PASSWORD, PORT, ROOT
from imports import archive_save, carry_over, import_stops
from job import Job
from pages import archive, floor, index, place, printout, staging, truck, unsold, year
from solving import start_solve

KINDS = {".mjs": "text/javascript", ".js": "text/javascript", ".css": "text/css", ".json": "application/json",
         ".png": "image/png", ".pbf": "application/x-protobuf"}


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
        """Files under static/, and vector tiles stored gzipped under data/tiles/."""
        home = ROOT / "data" if parts[0] == "tiles" else ROOT
        path = (home / unquote("/".join(parts))).resolve()
        if parts[0] == "tiles":
            path = path.with_name(path.name + ".gz")
        if not path.is_relative_to(home / parts[0]) or not path.is_file():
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
        if parts == ["trucks.css"]:
            return self.send(colors.css(), "text/css")
        job = Job(JOBDIR)
        if parts == [""]:
            self.send(index(job))
        elif parts == ["archive"]:
            self.send(archive(job))
        elif parts == ["unsold"]:
            self.send(unsold(job))
        elif parts == ["floor"]:
            self.send(floor(job))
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
            mode = import_stops(self.headers["Content-Type"], body)
            if not (mode == "fit" and carry_over()):
                start_solve()
            return self.go("/")
        job = Job(JOBDIR)
        form = {k: v[0].strip() for k, v in parse_qs(body.decode(), keep_blank_values=True).items()}
        if self.path == "/solve":
            start_solve()
            self.go("/")
        elif self.path == "/settings":
            job.config.update(trucks=int(form["trucks"]), special_trucks=int(form["special_trucks"]),
                              capacity=float(form["capacity"]), minutes_per_stop=int(form["minutes_per_stop"]), move_minutes=int(form["move_minutes"]), solve_minutes=float(form["solve_minutes"]), solve_cores=int(form["solve_cores"]), sizes=jobs.sizes(form["sizes"]), special_items=jobs.codes(form["special_items"]),
                              depart=form["depart"], swap_minutes=int(form["swap_minutes"]))
            job.save_config()
            self.go("/")
        elif self.path == "/add":
            row = job.add_stop(form["items"], form["street"], form["city"], form["zip"])
            job.save_stops()
            work.run("geocode", JOBDIR)
            # found: every truck is solved again with it; not found: its page asks where it is.
            # In the endgame its page lists where it fits instead, and nothing else moves
            if Job(JOBDIR).stop(row["id"])["lat"] and not conf.endgame():
                start_solve()
                self.go("/")
            else:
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
            # a stop in a new place changes every drive time to and from it; in the endgame the trucks hold still
            if not conf.endgame():
                start_solve()
            self.go(f"/place/{form['id']}")
        elif self.path == "/change":
            # one worthwhile change from the page: the two trucks it touches, each as its new list of stops
            for truck, ids in json.loads(form["routes"]).items():
                job.routes[int(truck)] = ids
            job.save_plan()
            self.go("/")
        elif self.path == "/insert":
            plan.insert(job, int(form["id"]), int(form["truck"]), int(form["position"]))
            self.go(f"/truck/{form['truck']}")
        elif self.path == "/staging":
            # a staging square dragged or clicked into place on the floor plan: floor.js sets the answer in place
            floors.place(JOBDIR, form["truck"], form["x"], form["y"])
            self.send(staging(job), "application/json")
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
