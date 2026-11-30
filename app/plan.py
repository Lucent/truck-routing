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
    from ortools.routing import enums_pb2
    from ortools.routing.python import routing as engine

    index, secs, _ = _secs(job)
    stops = job.active()
    node = [0] + [index[int(s["id"])] for s in stops]          # solver node -> matrix row
    trucks = len(job.vehicles())
    service = int(job.config["minutes_per_stop"]) * 60
    demand = [0] + [round(job.size(s) * 100) for s in stops]
    capacity = round(float(job.config["capacity"]) * 100)

    manager = engine.IndexManager(len(node), trucks, 0)
    routing = engine.Model(manager)

    def transit(a, b):
        i, j = manager.index_to_node(a), manager.index_to_node(b)
        return round(secs[node[i]][node[j]]) + (service if i else 0)

    t = routing.register_transit_callback(transit)
    # the truck a stop was drawn on in the .est is the plan to keep: arriving at it on any other truck costs
    # move_minutes of driving, so a stop changes truck only when that saves more
    drawn = [None] + [int(s["was_truck"]) if s["was_truck"].isdigit() else None for s in stops]
    move = int(job.config["move_minutes"]) * 60
    for v in range(trucks):
        def cost(a, b, v=v + 1):
            k = manager.index_to_node(b)
            return transit(a, b) + (move if drawn[k] and drawn[k] != v else 0)
        routing.set_arc_cost_evaluator_of_vehicle(routing.register_transit_callback(cost), v)
    routing.add_dimension(t, 0, 24 * 3600, True, "Time")
    # balance: every second shaved off the longest route is worth this many seconds of total driving
    weight = int(job.config["balance"]) // 10
    time = routing.get_dimension_or_die("Time")
    time.set_global_span_cost_coefficient(weight)
    if floor:
        # the S routes go wherever the special deliveries are; only the regular trucks are evened out
        for v in range(int(job.config["trucks"])):
            time.set_cumul_var_soft_lower_bound(routing.end(v), floor, weight)

    d = routing.register_unary_transit_callback(lambda a: demand[manager.index_to_node(a)])
    # capacity is a strong preference, not a limit: a plan always comes out, and a truck over it costs
    # ten hours of driving per item of overflow, so loads go past capacity only when nothing else fits
    routing.add_dimension_with_vehicle_capacity(d, 0, [sum(demand)] * trucks, True, "Load")
    load = routing.get_dimension_or_die("Load")
    for v in range(trucks):
        load.set_cumul_var_soft_upper_bound(routing.end(v), capacity, 360)

    for n, s in enumerate(stops, start=1):
        allowed = job.allowed(s)
        fixed = (s["was_truck"] if as_drawn else s["truck"]).strip()
        if fixed.isdigit() and int(fixed) in allowed:
            allowed = [int(fixed)]
        routing.vehicle_var(manager.node_to_index(n)).set_values([-1] + [t - 1 for t in allowed])

    params = engine.default_routing_search_parameters()
    params.first_solution_strategy = getattr(enums_pb2.FirstSolutionStrategy, variant[0])
    params.local_search_metaheuristic = getattr(enums_pb2.LocalSearchMetaheuristic, variant[1])
    params.guided_local_search_lambda_coefficient = variant[2]
    params.time_limit.FromSeconds(seconds)
    solution = routing.solve_with_parameters(params)
    if not solution:
        return None

    routes = {}
    for v in range(trucks):
        ids, i = [], solution.value(routing.next_var(routing.start(v)))
        while not routing.is_end(i):
            ids.append(int(stops[manager.index_to_node(i) - 1]["id"]))
            i = solution.value(routing.next_var(i))
        routes[v + 1] = ids
    return solution.objective_value(), routes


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


def changes(job, top=5):
    """The few changes worth making by hand to a plan that is otherwise staying put: one stop moved to
    another truck, or two stops on different trucks trading places. Each must save at least the config's
    swap_minutes of driving, fit the trucks' capacity and keep special deliveries on the S routes.

    Returns dicts, biggest saving first: saved (seconds of driving), stops (the ids that change truck),
    and routes ({truck: ids} for the two trucks as they would become). Each is measured against the plan
    as it stands, so after making one, ask again.
    """
    index, secs, _ = _secs(job)
    least = int(job.config["swap_minutes"]) * 60
    capacity = float(job.config["capacity"]) + 1e-9
    routes = {t: job.routes.get(t, []) for t in job.vehicles()}
    load = {t: sum(job.size(job.stop(i)) for i in ids) for t, ids in routes.items()}
    where = {i: t for t, ids in routes.items() for i in ids}

    def length(ids):
        path = [0] + [index[i] for i in ids] + [0]
        return sum(secs[a][b] for a, b in zip(path, path[1:]))

    def slot(ids, i):
        """ids with stop i put where it adds the least driving."""
        return min((ids[:p] + [i] + ids[p:] for p in range(len(ids) + 1)), key=length)

    now = {t: length(ids) for t, ids in routes.items()}
    found = []
    for a, x in where.items():
        size_a, without_a = job.size(job.stop(a)), [i for i in routes[x] if i != a]
        for y in job.allowed(job.stop(a)):
            if y == x:
                continue
            if load[y] + size_a <= capacity:
                new = {x: without_a, y: slot(routes[y], a)}
                found.append({"saved": now[x] + now[y] - length(new[x]) - length(new[y]), "stops": [a], "routes": new})
            for b in routes[y]:
                # each pair once, and only where both trucks are allowed and still within capacity
                if b < a or x not in job.allowed(job.stop(b)):
                    continue
                size_b = job.size(job.stop(b))
                if load[x] - size_a + size_b > capacity or load[y] - size_b + size_a > capacity:
                    continue
                new = {x: slot(without_a, b), y: slot([i for i in routes[y] if i != b], a)}
                found.append({"saved": now[x] + now[y] - length(new[x]) - length(new[y]), "stops": [a, b], "routes": new})
    return sorted((f for f in found if f["saved"] >= least), key=lambda f: -f["saved"])[:top]


def insert(job, stop_id, truck, position):
    job.routes.setdefault(truck, []).insert(position, int(stop_id))
    job.save_plan()


def remove(job, stop_id):
    for ids in job.routes.values():
        if int(stop_id) in ids:
            ids.remove(int(stop_id))
    job.save_plan()


def hm(seconds):
    """A length of time, written so it cannot be read as a time of day: "4 h 43 min", "43 min"."""
    h, m = int(seconds) // 3600, int(seconds) % 3600 // 60
    return f"{h} h {m:02} min" if h else f"{m} min"


def arrivals(job, ids):
    """Seconds after leaving the depot at which a truck reaches each of its stops, and last the depot again."""
    index, secs, _ = _secs(job)
    service = int(job.config["minutes_per_stop"]) * 60
    out, t, prev = [], 0, 0
    for i in ids:
        t += secs[prev][index[i]]
        out.append(t)
        t += service
        prev = index[i]
    return out + [t + secs[prev][0]]


def clock(job, seconds, step=1):
    """The time of day `seconds` after the trucks leave, as "1:40 pm"; step rounds it down to that many minutes."""
    h, m = map(int, job.config["depart"].split(":"))
    minutes = (h * 60 + m + int(seconds) // 60) // step * step
    return "%d:%02d %s" % ((minutes // 60 - 1) % 12 + 1, minutes % 60, "am" if minutes // 60 % 24 < 12 else "pm")


def window(job, seconds):
    """The hour a customer is told to expect the truck: from the half hour before its arrival."""
    start = int(seconds) // 1800 * 1800
    return f"{clock(job, start)} to {clock(job, start + 3600)}"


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
