"""Assign stops to trucks, order them, and slot in late additions.

usage: plan.py solve JOBDIR [--as-drawn] [--seconds N]   --as-drawn keeps each stop on its was_truck and only orders it
       plan.py show JOBDIR
       plan.py options JOBDIR STOP_ID      where a stop would fit with the least added time
"""
import sys
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context

from job import Job


def _secs(job):
    index, secs, miles = job.times()
    return index, secs, miles


def solve(job, seconds=50, as_drawn=False):
    """Full solve. Returns True and stores job.routes, or False if nothing feasible was found.

    Two passes: a quick one to learn the average route length, then the real one, which also
    discourages any truck from finishing far earlier than that average.
    """
    weight = int(job.config["balance"]) // 10
    first = _solve(job, 10 if weight and not as_drawn else seconds, as_drawn, 0)
    if not first:
        return False
    job.routes = first[1]
    if weight and not as_drawn:
        totals = [m["total"] for m in metrics(job) if m["truck"] <= int(job.config["trucks"])]
        floor = int(0.85 * sum(totals) / len(totals))
        # the routing search is single-threaded and sticks in different places depending on how it starts, so
        # the real pass is a portfolio: one search per core, each started and steered differently, best plan kept
        cores = int(job.config["solve_cores"])
        with ProcessPoolExecutor(cores, mp_context=get_context("spawn")) as pool:
            found = [r for r in pool.map(_work, [(str(job.dir), seconds, floor, v) for v in VARIANTS[:cores]]) if r]
        if found:
            job.routes = min(found, key=lambda r: r[0])[1]
    job.save_plan()
    return True


# (first solution, metaheuristic, guided-local-search lambda): the plain default first, then variety
VARIANTS = [("PARALLEL_CHEAPEST_INSERTION", "GUIDED_LOCAL_SEARCH", 0.1), ("PATH_CHEAPEST_ARC", "GUIDED_LOCAL_SEARCH", 0.1),
            ("SAVINGS", "GUIDED_LOCAL_SEARCH", 0.1), ("LOCAL_CHEAPEST_INSERTION", "GUIDED_LOCAL_SEARCH", 0.1),
            ("PARALLEL_CHEAPEST_INSERTION", "GUIDED_LOCAL_SEARCH", 0.03), ("PARALLEL_CHEAPEST_INSERTION", "GUIDED_LOCAL_SEARCH", 0.3),
            ("PARALLEL_CHEAPEST_INSERTION", "SIMULATED_ANNEALING", 0.1), ("PARALLEL_CHEAPEST_INSERTION", "TABU_SEARCH", 0.1),
            ("PATH_CHEAPEST_ARC", "GUIDED_LOCAL_SEARCH", 0.03), ("SAVINGS", "GUIDED_LOCAL_SEARCH", 0.3),
            ("CHRISTOFIDES", "GUIDED_LOCAL_SEARCH", 0.1), ("PATH_CHEAPEST_ARC", "SIMULATED_ANNEALING", 0.1),
            ("SAVINGS", "TABU_SEARCH", 0.1), ("LOCAL_CHEAPEST_INSERTION", "GUIDED_LOCAL_SEARCH", 0.3),
            ("PATH_MOST_CONSTRAINED_ARC", "GUIDED_LOCAL_SEARCH", 0.1), ("LOCAL_CHEAPEST_INSERTION", "TABU_SEARCH", 0.1)]


def _work(args):
    jobdir, seconds, floor, variant = args
    return _solve(Job(jobdir), seconds, False, floor, variant)


def _solve(job, seconds, as_drawn, floor, variant=VARIANTS[0]):
    """(objective, routes) from one search, or None if it found no plan. Objectives compare across variants."""
    from ortools.constraint_solver import pywrapcp, routing_enums_pb2

    index, secs, _ = _secs(job)
    stops = job.active()
    node = [0] + [index[int(s["id"])] for s in stops]          # solver node -> matrix row
    trucks = len(job.vehicles())
    service = int(job.config["minutes_per_stop"]) * 60
    demand = [0] + [round(job.size(s) * 100) for s in stops]
    capacity = round(float(job.config["capacity"]) * 100)

    manager = pywrapcp.RoutingIndexManager(len(node), trucks, 0)
    routing = pywrapcp.RoutingModel(manager)

    def transit(a, b):
        i, j = manager.IndexToNode(a), manager.IndexToNode(b)
        return round(secs[node[i]][node[j]]) + (service if i else 0)

    t = routing.RegisterTransitCallback(transit)
    # the truck a stop was drawn on in the .est is the plan to keep: arriving at it on any other truck costs
    # move_minutes of driving, so a stop changes truck only when that saves more
    drawn = [None] + [int(s["was_truck"]) if s["was_truck"].isdigit() else None for s in stops]
    move = int(job.config["move_minutes"]) * 60
    for v in range(trucks):
        def cost(a, b, v=v + 1):
            k = manager.IndexToNode(b)
            return transit(a, b) + (move if drawn[k] and drawn[k] != v else 0)
        routing.SetArcCostEvaluatorOfVehicle(routing.RegisterTransitCallback(cost), v)
    routing.AddDimension(t, 0, 24 * 3600, True, "Time")
    # balance: every second shaved off the longest route is worth this many seconds of total driving
    weight = int(job.config["balance"]) // 10
    time = routing.GetDimensionOrDie("Time")
    time.SetGlobalSpanCostCoefficient(weight)
    if floor:
        # the S routes go wherever the special deliveries are; only the regular trucks are evened out
        for v in range(int(job.config["trucks"])):
            time.SetCumulVarSoftLowerBound(routing.End(v), floor, weight)

    d = routing.RegisterUnaryTransitCallback(lambda a: demand[manager.IndexToNode(a)])
    # capacity is a strong preference, not a limit: a plan always comes out, and a truck over it costs
    # ten hours of driving per item of overflow, so loads go past capacity only when nothing else fits
    routing.AddDimensionWithVehicleCapacity(d, 0, [sum(demand)] * trucks, True, "Load")
    load = routing.GetDimensionOrDie("Load")
    for v in range(trucks):
        load.SetCumulVarSoftUpperBound(routing.End(v), capacity, 360)

    for n, s in enumerate(stops, start=1):
        allowed = job.allowed(s)
        fixed = (s["was_truck"] if as_drawn else s["truck"]).strip()
        if fixed.isdigit() and int(fixed) in allowed:
            allowed = [int(fixed)]
        routing.VehicleVar(manager.NodeToIndex(n)).SetValues([-1] + [t - 1 for t in allowed])

    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = getattr(routing_enums_pb2.FirstSolutionStrategy, variant[0])
    params.local_search_metaheuristic = getattr(routing_enums_pb2.LocalSearchMetaheuristic, variant[1])
    params.guided_local_search_lambda_coefficient = variant[2]
    params.time_limit.FromSeconds(seconds)
    solution = routing.SolveWithParameters(params)
    if not solution:
        return None

    routes = {}
    for v in range(trucks):
        ids, i = [], solution.Value(routing.NextVar(routing.Start(v)))
        while not routing.IsEnd(i):
            ids.append(int(stops[manager.IndexToNode(i) - 1]["id"]))
            i = solution.Value(routing.NextVar(i))
        routes[v + 1] = ids
    return solution.ObjectiveValue(), routes


def metrics(job):
    """One dict per truck: stops, load, drive seconds, total seconds (drive + time at stops), miles."""
    index, secs, miles = _secs(job)
    service = int(job.config["minutes_per_stop"]) * 60
    out = []
    for truck in job.vehicles():
        ids = job.routes.get(truck, [])
        path = [0] + [index[i] for i in ids] + [0]
        drive = sum(secs[a][b] for a, b in zip(path, path[1:])) if ids else 0
        dist = sum(miles[a][b] for a, b in zip(path, path[1:])) if ids else 0
        out.append({"truck": truck, "ids": ids, "stops": len(ids),
                    "load": sum(job.size(job.stop(i)) for i in ids),
                    "drive": drive, "total": drive + service * len(ids), "miles": dist})
    return out


def options(job, stop_id, top=6):
    """Cheapest places to slot one stop into the existing routes, nothing else moved.

    Returns dicts sorted by added seconds: truck, position (0 = first stop), added, new_total, after, before.
    """
    index, secs, _ = _secs(job)
    n = index[int(stop_id)]
    size = job.size(job.stop(stop_id))
    service = int(job.config["minutes_per_stop"]) * 60
    allowed = job.allowed(job.stop(stop_id))
    found = []
    for m in metrics(job):
        if m["truck"] not in allowed:
            continue
        path = [0] + [index[i] for i in m["ids"]] + [0]
        names = [None] + m["ids"] + [None]
        best = None
        for p in range(len(path) - 1):
            a, b = path[p], path[p + 1]
            added = secs[a][n] + secs[n][b] - secs[a][b] + service
            if best is None or added < best["added"]:
                best = {"truck": m["truck"], "position": p, "added": added,
                        "new_total": m["total"] + added, "new_load": m["load"] + size, "after": names[p], "before": names[p + 1]}
        found.append(best)
    return sorted(found, key=lambda o: o["added"])[:top]


def insert(job, stop_id, truck, position):
    job.routes.setdefault(truck, []).insert(position, int(stop_id))
    job.save_plan()


def remove(job, stop_id):
    for ids in job.routes.values():
        if int(stop_id) in ids:
            ids.remove(int(stop_id))
    job.save_plan()


def hm(seconds):
    return "%d:%02d" % (seconds // 3600, seconds % 3600 // 60)


def area(job, ids):
    seen = []
    for i in ids:
        c = job.stop(i)["city"]
        if c not in seen:
            seen.append(c)
    return ", ".join(seen)


def show(job):
    ms = metrics(job)
    print("truck stops  load  drive  total  miles  area")
    for m in ms:
        print("%4d  %4d  %4.4g  %5s  %5s  %5.0f  %s" % (
            m["truck"], m["stops"], m["load"], hm(m["drive"]), hm(m["total"]), m["miles"], area(job, m["ids"])))
    used = [m for m in ms if m["stops"]]
    print("all trucks: drive %s, total %s, %.0f miles; longest route %s, shortest %s; unassigned %d" % (
        hm(sum(m["drive"] for m in ms)), hm(sum(m["total"] for m in ms)), sum(m["miles"] for m in ms),
        hm(max(m["total"] for m in used)), hm(min(m["total"] for m in used)), len(job.unassigned())))


if __name__ == "__main__":
    cmd, job = sys.argv[1], Job(sys.argv[2])
    if cmd == "solve":
        seconds = int(sys.argv[sys.argv.index("--seconds") + 1]) if "--seconds" in sys.argv else 50
        ok = solve(job, seconds, as_drawn="--as-drawn" in sys.argv)
        print("solved" if ok else "no feasible plan: check capacity and fixed trucks")
        if ok:
            show(job)
    elif cmd == "show":
        show(job)
    elif cmd == "options":
        for o in options(job, int(sys.argv[3])):
            print("truck %d, stop #%d: +%s, route becomes %s" % (
                o["truck"], o["position"] + 1, hm(o["added"]), hm(o["new_total"])))
