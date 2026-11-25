"""Vehicle routing with capacities and time windows, using Google OR-Tools.

Input: an orders table and a vehicles table (pandas DataFrames, same columns as
the sample CSVs). Output: a plain dict with each van's stops, times and totals.
"""

import pandas as pd
from ortools.constraint_solver import pywrapcp, routing_enums_pb2

from routeiq.links import google_maps_link, waze_link
from routeiq.settings import DEFAULT_SAFETY_BUFFER_MIN, DEFAULT_UNLOAD_MIN
from routeiq.travel import get_travel_matrix

# OR-Tools only works with whole numbers. To keep rupiah precision on small
# amounts (like 11.1 Rp per second of driver time) the solver works in
# hundredths of a rupiah. The report at the end is computed in plain rupiah.
COST_SCALE = 100
DAY_SECONDS = 24 * 3600

# Cost the solver "pays" for skipping an order, in rupiah. It is far above the
# cost of any realistic route, so orders are only skipped when they truly cannot
# fit. (In build step 6 this becomes the courier fee per order.)
DROP_PENALTY_RP = 10_000_000


def hhmm_to_seconds(text):
    """'08:30' -> 30600 (seconds since midnight)."""
    hours, minutes = str(text).strip().split(":")
    return int(hours) * 3600 + int(minutes) * 60


def seconds_to_hhmm(seconds):
    """30600 -> '08:30'."""
    minutes = int(round(seconds / 60))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def order_window(order):
    """Return (start_seconds, end_seconds, label) for an order's time window.

    A blank side means "no limit on that side": start becomes 0 (midnight) and
    end becomes DAY_SECONDS. The vans' shifts still keep every stop inside
    working hours, so a fully blank window means "any time during the shift".
    """
    raw_start, raw_end = order.get("tw_start"), order.get("tw_end")
    has_start, has_end = not pd.isna(raw_start), not pd.isna(raw_end)
    start = hhmm_to_seconds(raw_start) if has_start else 0
    end = hhmm_to_seconds(raw_end) if has_end else DAY_SECONDS

    if has_start and has_end:
        label = f"{raw_start}-{raw_end}"
    elif has_start:
        label = f"from {raw_start}"
    elif has_end:
        label = f"until {raw_end}"
    else:
        label = "any time"

    if start > end:
        raise ValueError(f"Order {order['order_id']}: window {label} ends before it starts")
    return start, end, label


def planning_window(order, buffer_s):
    """Like order_window(), but the end is pulled earlier by the safety buffer.

    The customer's window stays as it is for display; this is the window the
    solver actually plans against. Example with a 15 min buffer:
    08:00-11:00 -> plan to arrive between 08:00 and 10:45.

    - No tw_end (blank): no deadline, so nothing to protect. End stays open.
    - Window shorter than the buffer (e.g. 09:00-09:10): the deadline would
      land before the window opens, so we plan to arrive right at the opening
      time instead of dropping the order. The buffer shrinks to what fits.
    """
    start, end, label = order_window(order)
    if end < DAY_SECONDS:
        end = max(start, end - buffer_s)
    return start, end, label


def max_work_seconds(vehicle):
    """A van's max_hours as seconds, or None if blank or the column is missing.

    Working time = leaving the start point to arriving at the end point,
    waiting and unloading included (the same time the driver is paid for).
    max_hours can be a decimal, e.g. 7.5.
    """
    value = vehicle.get("max_hours")
    if pd.isna(value):
        return None
    if float(value) <= 0:
        raise ValueError(f"Vehicle {vehicle['vehicle_id']}: max_hours must be more than 0")
    return int(float(value) * 3600)


def explain_skipped(order, node, vehicles, routes, time_m, service, starts, ends, buffer_s):
    """Guess why the solver skipped an order. Returns (reason, detail).

    OR-Tools only says WHICH orders were dropped, not why. So we try the order
    on its own with each van, as if the van had nothing else to do:
      1. Is it too big for the van?             -> "capacity"
      2. Can the van get there before the window closes?  -> "time window"
      3. Can the van serve it and get back before the shift ends? -> "shift"
      4. Is the round trip longer than the driver's max hours?   -> "max hours"
    If some van could do it alone, the order was squeezed out by the others.
    """
    qty = int(order["quantity"])
    # Use the buffered deadline, the same one the solver had to meet.
    tw_start, tw_end, window_label = planning_window(order, buffer_s)
    buffered = tw_end < order_window(order)[1]

    fails = []  # the first failed check for each van
    for v_id, v in enumerate(vehicles):
        shift_start = hhmm_to_seconds(v["shift_start"])
        shift_end = hhmm_to_seconds(v["shift_end"])
        earliest_arrival = shift_start + time_m[starts[v_id]][node]
        serve_at = max(earliest_arrival, tw_start)
        back_at = serve_at + service[node] + time_m[node][ends[v_id]]
        # The van can leave late enough to skip any waiting, so the shortest
        # possible working time is just there + unload + back.
        round_trip = time_m[starts[v_id]][node] + service[node] + time_m[node][ends[v_id]]
        max_work = max_work_seconds(v)
        if qty > int(v["capacity"]):
            fails.append("capacity")
        elif earliest_arrival > tw_end:
            fails.append("time window")
        elif back_at > shift_end:
            fails.append("shift")
        elif max_work is not None and round_trip > max_work:
            fails.append("max hours")
        else:
            fails.append(None)  # this van could do it alone

    biggest = max(int(v["capacity"]) for v in vehicles)
    if all(f == "capacity" for f in fails):
        return "capacity", f"{qty} boxes, but the biggest van holds {biggest}"
    # Ignore vans that are too small and look at what stopped the rest.
    others = [f for f in fails if f != "capacity"]
    if all(f == "time window" for f in others):
        note = " with the safety buffer" if buffered else ""
        return "time window", (f"no van can arrive by {seconds_to_hhmm(tw_end)}{note} "
                               f"(window {window_label})")
    if all(f in ("time window", "shift") for f in others):
        return "shift", "a van could reach it in time, but not reach its end point before its shift ends"
    if all(f in ("time window", "shift", "max hours") for f in others):
        return "max hours", "the round trip alone is longer than the driver's max working hours"

    # Some van could deliver it on its own, so other orders crowded it out.
    room = max(r["capacity"] - r["load"] for r in routes)
    if qty > room:
        return "capacity", f"{qty} boxes, but the most space left in any van is {room}"
    # Did the max hours limit block every van that could have taken it?
    # Estimate how long the van's day would stretch with this order added:
    # it must leave early enough to meet the order's deadline (or its current
    # first stop), and gets back no sooner than its current return or the
    # order's earliest finish. Shortest possible case: there + unload + back.
    out_of_hours = []
    for v_id, v in enumerate(vehicles):
        if fails[v_id] is not None:
            continue
        max_work = max_work_seconds(v)
        there, back = time_m[starts[v_id]][node], time_m[node][ends[v_id]]
        span = there + service[node] + back
        r = routes[v_id]
        if r["used"]:
            leave_by = min(hhmm_to_seconds(r["depart"]), tw_end - there)
            home_from = max(hhmm_to_seconds(r["return"]), tw_start + service[node] + back)
            span = max(span, home_from - leave_by)
        out_of_hours.append(max_work is not None and span > max_work)
    if out_of_hours and all(out_of_hours):
        return "max hours", "fits on its own, but adding it would push the driver past max working hours"
    return "time window", "fits on its own, but the vans' schedules are full with other orders"


def unload_minutes(order, default_min):
    """An order's own service_min if filled in, otherwise the default.

    A blank CSV cell arrives from pandas as NaN ("not a number"), and a missing
    column means the key is absent, so pd.isna(None) covers both cases.
    """
    value = order.get("service_min")
    return default_min if pd.isna(value) else int(value)


def solve(orders, vehicles, time_limit_seconds=5, default_unload_min=DEFAULT_UNLOAD_MIN,
          safety_buffer_min=DEFAULT_SAFETY_BUFFER_MIN):
    buffer_s = safety_buffer_min * 60
    # pandas gives numpy numbers; OR-Tools wants plain Python ones, so convert.
    orders = orders.to_dict("records")
    vehicles = vehicles.to_dict("records")
    num_vehicles = len(vehicles)

    # ---- 1. Lay out the nodes -------------------------------------------
    # Node numbers: [van starts] + [van ends] + [orders].
    # Each node has a location, a demand (boxes) and a service time (seconds).
    locations, demands, service = [], [], []
    for v in vehicles:
        locations.append((float(v["start_lat"]), float(v["start_lng"])))
    for v in vehicles:
        locations.append((float(v["end_lat"]), float(v["end_lng"])))
    demands += [0] * (2 * num_vehicles)
    service += [0] * (2 * num_vehicles)

    first_order_node = 2 * num_vehicles
    for o in orders:
        locations.append((float(o["lat"]), float(o["lng"])))
        demands.append(int(o["quantity"]))
        service.append(unload_minutes(o, default_unload_min) * 60)

    starts = list(range(num_vehicles))
    ends = list(range(num_vehicles, 2 * num_vehicles))

    # ---- 2. Travel times and distances (one OSRM call) --------------------
    time_m, dist_m = get_travel_matrix(locations)

    # The manager translates between our node numbers and OR-Tools' internal
    # "index" numbers. Always convert with it inside callbacks.
    manager = pywrapcp.RoutingIndexManager(len(locations), num_vehicles, starts, ends)
    routing = pywrapcp.RoutingModel(manager)

    # ---- 3. Capacity -----------------------------------------------------
    def demand_callback(index):
        return demands[manager.IndexToNode(index)]

    demand_cb = routing.RegisterUnaryTransitCallback(demand_callback)
    routing.AddDimensionWithVehicleCapacity(
        demand_cb,
        0,  # no slack: load can't change by itself
        [int(v["capacity"]) for v in vehicles],
        True,  # the box counter starts at 0 for every van
        "Capacity",
    )

    # ---- 4. Time ---------------------------------------------------------
    # Time to go from i to j = service time at i + driving time i -> j.
    # One exception: a van's own start -> end hop counts as 0. OR-Tools models
    # an unused van as "start, then straight to end". With separate start and
    # end points that drive could break the van's shift or max hours, making
    # the whole plan infeasible, though an unused van doesn't drive at all.
    # A used van never takes this hop (it always goes via a stop).
    def time_callback(from_index, to_index):
        i = manager.IndexToNode(from_index)
        j = manager.IndexToNode(to_index)
        if i in starts and j == ends[starts.index(i)]:
            return 0
        return service[i] + time_m[i][j]

    time_cb = routing.RegisterTransitCallback(time_callback)
    routing.AddDimension(
        time_cb,
        DAY_SECONDS,  # slack = allowed waiting time (e.g. arriving before a window opens)
        DAY_SECONDS,  # the time value can go up to the end of the day
        False,  # don't force every van to start at 00:00
        "Time",
    )
    time_dim = routing.GetDimensionOrDie("Time")

    # Each order must be served inside its window, with the end pulled earlier
    # by the safety buffer. Blank sides are open (0 or end of day); the shift
    # limits below keep them in working hours.
    windows = [planning_window(o, buffer_s) for o in orders]
    for k, (tw_start, tw_end, _label) in enumerate(windows):
        index = manager.NodeToIndex(first_order_node + k)
        time_dim.CumulVar(index).SetRange(tw_start, tw_end)

    # Let the solver skip an order if it has to, at a (high) price.
    # A disjunction is a group of nodes of which at most one is visited; with a
    # single node in the group it simply means "visit it, or pay the penalty".
    for k in range(len(orders)):
        routing.AddDisjunction([manager.NodeToIndex(first_order_node + k)], DROP_PENALTY_RP * COST_SCALE)

    # Each van must leave and return within its shift.
    for v_id, v in enumerate(vehicles):
        shift = (hhmm_to_seconds(v["shift_start"]), hhmm_to_seconds(v["shift_end"]))
        time_dim.CumulVar(routing.Start(v_id)).SetRange(*shift)
        time_dim.CumulVar(routing.End(v_id)).SetRange(*shift)
        # Driver max working hours: cap the span (return time minus departure
        # time). The van can still work anywhere inside its shift, just not
        # for longer than this in total.
        max_work = max_work_seconds(v)
        if max_work is not None:
            time_dim.SetSpanUpperBoundForVehicle(max_work, v_id)
        # After solving, push departure as late as possible and return as early
        # as possible, so the reported times don't include pointless waiting.
        routing.AddVariableMaximizedByFinalizer(time_dim.CumulVar(routing.Start(v_id)))
        routing.AddVariableMinimizedByFinalizer(time_dim.CumulVar(routing.End(v_id)))

    # ---- 5. Cost (lowest-cost objective) ---------------------------------
    for v_id, v in enumerate(vehicles):
        # Per-km cost on every road segment. Each van gets its own callback
        # because an EV costs less per km than a petrol van.
        cost_per_km = int(v["cost_per_km"])

        def km_cost(from_index, to_index, cost_per_km=cost_per_km):
            i = manager.IndexToNode(from_index)
            j = manager.IndexToNode(to_index)
            return dist_m[i][j] * cost_per_km * COST_SCALE // 1000

        routing.SetArcCostEvaluatorOfVehicle(routing.RegisterTransitCallback(km_cost), v_id)

        # Driver cost: charged for every second between leaving and returning
        # (the "span"), because drivers are paid while waiting too.
        per_second = round(float(v["driver_cost_per_hour"]) * COST_SCALE / 3600)
        time_dim.SetSpanCostCoefficientForVehicle(per_second, v_id)

        # Fixed cost, only charged if the van is actually used.
        routing.SetFixedCostOfVehicle(int(v["fixed_cost"]) * COST_SCALE, v_id)

    # ---- 6. Solve --------------------------------------------------------
    # First build a quick reasonable plan, then improve it with guided local
    # search until the time limit runs out.
    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    params.time_limit.seconds = time_limit_seconds

    solution = routing.SolveWithParameters(params)
    if solution is None:
        return {"ok": False, "message": "No feasible plan found. Check capacities, time windows and shifts."}

    # ---- 7. Read the plan back out ---------------------------------------
    routes = []
    for v_id, v in enumerate(vehicles):
        stops, km, drive_s = [], 0.0, 0
        load = 0
        index = routing.Start(v_id)
        depart = solution.Value(time_dim.CumulVar(index))
        while not routing.IsEnd(index):
            next_index = solution.Value(routing.NextVar(index))
            i, j = manager.IndexToNode(index), manager.IndexToNode(next_index)
            km += dist_m[i][j] / 1000
            drive_s += time_m[i][j]
            if j >= first_order_node:
                o = orders[j - first_order_node]
                load += int(o["quantity"])
                lat, lng = float(o["lat"]), float(o["lng"])
                stops.append({
                    "order_id": o["order_id"],
                    "customer": o["customer"],
                    "arrival": seconds_to_hhmm(solution.Value(time_dim.CumulVar(next_index))),
                    "window": windows[j - first_order_node][2],
                    # Planned deadline after the buffer (None if no window end).
                    "latest": (seconds_to_hhmm(windows[j - first_order_node][1])
                               if windows[j - first_order_node][1] < DAY_SECONDS else None),
                    "quantity": int(o["quantity"]),
                    "unload_min": service[j] // 60,
                    "google_maps": google_maps_link(lat, lng),
                    "waze": waze_link(lat, lng),
                })
            index = next_index
        back = solution.Value(time_dim.CumulVar(index))

        used = len(stops) > 0
        if not used:
            # An unused van's route is OR-Tools' empty "start -> end" hop. It
            # doesn't actually drive, so zero everything BEFORE the cost sum.
            km, drive_s = 0.0, 0
        shift_s = (back - depart) if used else 0
        cost = (km * float(v["cost_per_km"])
                + shift_s / 3600 * float(v["driver_cost_per_hour"])
                + (float(v["fixed_cost"]) if used else 0))
        routes.append({
            "vehicle_id": v["vehicle_id"],
            "name": v["name"],
            "used": used,
            "depart": seconds_to_hhmm(depart) if used else None,
            "return": seconds_to_hhmm(back) if used else None,
            "stops": stops,
            "load": load,
            "capacity": int(v["capacity"]),
            "max_hours": (max_work_seconds(v) / 3600) if max_work_seconds(v) else None,
            "km": km,
            "drive_min": drive_s / 60,
            "shift_min": shift_s / 60,
            "cost": round(cost),
        })

    # A skipped order's "next" points back at itself.
    skipped = []
    for k, o in enumerate(orders):
        index = manager.NodeToIndex(first_order_node + k)
        if solution.Value(routing.NextVar(index)) == index:
            reason, detail = explain_skipped(
                o, first_order_node + k, vehicles, routes, time_m, service, starts, ends, buffer_s
            )
            skipped.append({
                "order_id": o["order_id"],
                "customer": o["customer"],
                "quantity": int(o["quantity"]),
                "window": windows[k][2],
                "reason": reason,
                "detail": detail,
            })

    return {
        "ok": True,
        "routes": routes,
        "skipped": skipped,
        "total_km": sum(r["km"] for r in routes),
        "total_drive_min": sum(r["drive_min"] for r in routes),
        "total_shift_min": sum(r["shift_min"] for r in routes),
        "total_cost": sum(r["cost"] for r in routes),
        # The solver's internal score (hundredths of a rupiah, drop penalties
        # included). For tests and debugging only; never show it in the UI.
        "solver_objective": solution.ObjectiveValue(),
    }
