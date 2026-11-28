"""Vehicle routing with capacities and time windows, using Google OR-Tools.

Input: an orders table and a vehicles table (pandas DataFrames, same columns as
the sample CSVs). Output: a plain dict with each van's stops, times and totals.
"""

import math
import os
import time

import pandas as pd
from ortools.constraint_solver import pywrapcp, routing_enums_pb2

from routeiq.links import google_maps_link, waze_link
from routeiq.orders import included, priority, stop_details
from routeiq.settings import (AT_RISK_TRAFFIC_WORSE_PCT, DEFAULT_SAFETY_BUFFER_MIN, DEFAULT_UNLOAD_MIN,
                              FINISH_WEIGHTED_SEARCH_DIVISOR,
                              FINISH_TIEBREAK_RP_PER_HOUR, MAYBE_TRAFFIC_LIGHTER_PCT,
                              SEARCH_BRANCHES_PER_SOLUTION, SEARCH_SOLUTION_RATE_ENV, SEARCH_TIME_CAP_MULTIPLE,
                              WAITING_COST_RP_PER_HOUR)
from routeiq.traffic import area_of, normalise_area
from routeiq.travel import get_travel_matrix
from routeiq.validate import validate_orders, validate_vehicles

# OR-Tools only works with whole numbers. To keep rupiah precision on small
# amounts (like 11.1 Rp per second of driver time) the solver works in
# hundredths of a rupiah. The report at the end is computed in plain rupiah.
COST_SCALE = 100
DAY_SECONDS = 24 * 3600

# The internal steering costs (settings.py) per second, in solver units. The
# solver needs whole numbers, so Rp 3.000/h becomes 83 (really Rp 2.988/h)
# and Rp 100/h becomes 3 (really Rp 108/h).
WAIT_COST_PER_S = max(1, round(WAITING_COST_RP_PER_HOUR * COST_SCALE / 3600))
FINISH_COST_PER_S = max(1, round(FINISH_TIEBREAK_RP_PER_HOUR * COST_SCALE / 3600))

# ---- Objectives ----------------------------------------------------------
# What the solver minimizes. Whatever the objective, the report always shows
# real cost (Rp), time and distance.
#   cost:     km cost + driver pay + fixed costs (hundredths of a rupiah)
#   distance: total km only, the same for every van
#   fastest:  the time the LAST van gets back, then lowest cost among plans
#             that finish at the same time
#   balanced: a slider (0 to 100) between lowest cost and fastest, see
#             balanced_points_per_s()
OBJECTIVES = ("cost", "distance", "fastest", "balanced")
OBJECTIVE_LABELS = {"cost": "lowest cost", "distance": "shortest distance", "fastest": "fastest",
                    "balanced": "balanced"}
DEFAULT_BALANCE = 50

# Shortest distance works in "points": 1 metre = 10.000 points. The two small
# internal steering costs (waiting, finishing late) stay on as tie-breakers,
# sized so an hour of waiting is worth only 3,6 m and an hour of finish time
# 0,36 m. So they only choose between plans of (almost) the same length.
DISTANCE_POINTS_PER_KM = 10_000_000
DISTANCE_WAIT_PER_S = 10
DISTANCE_FINISH_PER_S = 1


def objective_weights(objective, vehicles):
    """What each van "costs" the solver, in whole points, for one objective.

    Returns one dict per van:
      per_km      points per km driven
      span_per_s  points per second from departure to return
      fixed       points if the van is used at all
      wait_per_s  points per second of waiting (internal)
      finish_per_s points per second of finish time after shift start (internal)
    For "cost", points are hundredths of a rupiah, exactly the real costs.
    "fastest" and "balanced" use the cost weights too; the last van's return
    time is added on top by makespan_points_per_s().
    """
    if objective not in OBJECTIVES:
        raise ValueError(f"objective must be one of {', '.join(OBJECTIVES)}, not {objective!r}")
    weights = []
    for v in vehicles:
        if objective == "distance":
            weights.append({"per_km": DISTANCE_POINTS_PER_KM, "span_per_s": 0, "fixed": 0,
                            "wait_per_s": DISTANCE_WAIT_PER_S, "finish_per_s": DISTANCE_FINISH_PER_S})
            continue
        # cost. Driver pay by pay mode: hourly (both kinds) pays every second
        # of the span, waiting included (hourly_fixed departs at shift start,
        # so its span runs from shift start). Daily pays the day rate as a
        # fixed cost, only if the van goes out.
        fixed = float(v["fixed_cost"])
        span = 0
        if pay_mode(v) == "daily":
            fixed += float(v["driver_cost_per_day"])
        else:
            span = round(float(v["driver_cost_per_hour"]) * COST_SCALE / 3600)
        weights.append({"per_km": int(v["cost_per_km"]) * COST_SCALE, "span_per_s": span,
                        "fixed": round(fixed * COST_SCALE),
                        "wait_per_s": WAIT_COST_PER_S, "finish_per_s": FINISH_COST_PER_S})
    return weights


# Points the solver "pays" for skipping an order. Internal only: never shown
# to drivers or owners. (In build step 6 courier orders get their courier fee.)
#
# The penalties scale with each run's own data and objective, so they work
# the same for two vans or fifty, in rupiah or in metres. objective_bound()
# works out a score that NO plan for the day can exceed, then:
#   flexible = FLEXIBLE_PENALTY_MULTIPLE x that bound. Dropping a flexible
#              order can never improve the score, even if it saved everything.
#   must     = (number of flexible orders + 1) x the flexible penalty. More
#              than dropping every flexible order AND the whole day's score.
FLEXIBLE_PENALTY_MULTIPLE = 2


# Fastest, pass 1: points per second of the last van's return time, as a
# multiple of (the day's cost bound / the day's working span). Big enough that
# finishing earlier clearly wins, small enough that OR-Tools' search still
# moves well. (A weight above the whole day's cost per second made the search
# so slow that 5 s was not enough to find the earliest finish.)
FASTEST_PASS1_WEIGHT = 10


def is_fastest(objective, balance):
    """Fastest, or balanced with the slider at 100 (which is the same thing)."""
    return objective == "fastest" or (objective == "balanced" and balance == 100)


def makespan_points_per_s(objective, cost_bound, balance=None, day_span_s=36000):
    """Points per second of the LAST van's return time (0 = not counted).

    fastest (pass 1, see solve()): FASTEST_PASS1_WEIGHT x cost bound / span.
    balanced: see balanced_points_per_s(); balance = its reference values.
    """
    if is_fastest(objective, balance["slider"] if balance else None):
        return max(1, int(FASTEST_PASS1_WEIGHT * cost_bound / max(1, day_span_s)))
    if objective == "balanced":
        return balanced_points_per_s(balance)
    return 0


def balanced_points_per_s(balance):
    """Points per second of finish time for the balanced slider.

    With w = slider / 100, the best cost C* (lowest-cost plan) and the best
    finish duration T* (fastest plan, measured from the first shift start),
    balanced minimizes
        (1 - w) x (cost - C*) / C*   +   w x (finish - T*) / T*
    i.e. a mix of "% above the best cost" and "% above the best finish". The
    C* and T* parts are constants, so that is the same as minimizing
        cost + (w / (1 - w)) x (C* / T*) x finish
    which is the cost objective plus this many points per second of finish.
    At 50, 1% above the best cost weighs the same as 1% above the best finish.
    """
    w = balance["slider"] / 100
    if w == 0 or balance["best_cost_rp"] <= 0 or balance["best_finish_s"] <= 0:
        return 0
    return max(1, round(w / (1 - w) * balance["best_cost_rp"] * COST_SCALE / balance["best_finish_s"]))


def day_start_s(vehicles):
    """The earliest shift start: finish durations are measured from here."""
    return min(hhmm_to_seconds(v["shift_start"]) for v in vehicles)


def last_return_s(timed_routes, vehicles):
    """Clock time the last USED van reaches its end point (day start if none)."""
    finishes = [r["finish"] for r in timed_routes if r["used"]]
    return max(finishes) if finishes else day_start_s(vehicles)


def plan_score(objective, timed_routes, vehicles, balance=None):
    """How good a re-timed plan is for this objective (smaller is better).

    Used to choose between traffic rounds, so each objective is judged by what
    it is trying to minimize.
    """
    cost = sum(_route_cost(r, v) for r, v in zip(timed_routes, vehicles))
    last = last_return_s(timed_routes, vehicles)
    if objective == "distance":
        return sum(leg["km"] for r in timed_routes for leg in r["legs"])
    if is_fastest(objective, balance["slider"] if balance else None):
        return (last, cost)
    if objective == "balanced":
        return balanced_pcts(balance, cost, last - day_start_s(vehicles))
    return cost


def balanced_pcts(balance, cost, finish_s):
    """The balanced score, plus % above the best cost and % above the best finish."""
    w = balance["slider"] / 100
    cost_pct = 100 * (cost - balance["best_cost_rp"]) / balance["best_cost_rp"] if balance["best_cost_rp"] else 0.0
    finish_pct = (100 * (finish_s - balance["best_finish_s"]) / balance["best_finish_s"]
                  if balance["best_finish_s"] else 0.0)
    return ((1 - w) * cost_pct + w * finish_pct, cost_pct, finish_pct)


def objective_bound(weights, vehicles, dist_m, starts, first_order_node, makespan_per_s=0):
    """An upper bound on the solver's score for the whole day, in points.

    Penalties are left out; everything else the solver counts is in.
      - km: every van leaves its start at most once and every order's place at
        most once, so the day's km is at most the longest leg out of each of
        those places, added up. Priced at the highest per-km weight.
      - each van: its fixed points, plus span, waiting and finish points for
        the whole shift (none of those times can be longer than the shift).
      - the last van's return time (fastest): at most the latest shift end.
    """
    places = list(starts) + list(range(first_order_node, len(dist_m)))
    km = sum(max(dist_m[node]) / 1000 for node in places)
    bound = km * max(w["per_km"] for w in weights)
    for w, v in zip(weights, vehicles):
        shift_s = hhmm_to_seconds(v["shift_end"]) - hhmm_to_seconds(v["shift_start"])
        bound += w["fixed"] + shift_s * (w["span_per_s"] + w["wait_per_s"] + w["finish_per_s"])
    bound += makespan_per_s * max(hhmm_to_seconds(v["shift_end"]) for v in vehicles)
    return bound


def flexible_penalty(bound):
    """Penalty for skipping a flexible order: a multiple of the day's bound."""
    return int(FLEXIBLE_PENALTY_MULTIPLE * bound) + 1


def drop_penalties(orders, bound):
    """Penalty (points) for skipping each order, by its priority (see above)."""
    levels = [priority(o) for o in orders]
    flexible = flexible_penalty(bound)
    must = (levels.count("flexible") + 1) * flexible
    return [must if p == "must" else flexible for p in levels]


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


PAY_MODES = ("hourly_flexible", "hourly_fixed", "daily")


def pay_mode(vehicle):
    """The van's driver pay mode. Blank or missing means "hourly_flexible".

    - hourly_flexible: paid from departure to return; the van may leave late.
    - hourly_fixed: paid from shift start to return; the van leaves at shift start.
    - daily: a flat day rate (driver_cost_per_day) when the van is used; the
      van may leave late, like hourly_flexible.
    """
    value = vehicle.get("pay_mode")
    mode = "hourly_flexible" if pd.isna(value) or not str(value).strip() else str(value).strip().lower()
    if mode not in PAY_MODES:
        raise ValueError(f"Vehicle {vehicle['vehicle_id']}: pay_mode '{value}' must be one of "
                         f"{', '.join(PAY_MODES)} (or blank)")
    if mode == "daily" and pd.isna(vehicle.get("driver_cost_per_day")):
        raise ValueError(f"Vehicle {vehicle['vehicle_id']}: pay_mode daily needs driver_cost_per_day")
    return mode


def leaves_at_shift_start(vehicle):
    """True if the van must leave exactly at shift start (hourly_fixed only)."""
    return pay_mode(vehicle) == "hourly_fixed"


def buffer_left(arrival_s, window_end_s, buffer_min):
    """Whole minutes between arrival and the window end, and a note if too few.

    The solver plans every arrival at least buffer_min before the window ends,
    but a stop can end up with less: a window shorter than the buffer, or real
    traffic times that differ from the ones the kept round planned with.
    Returns (minutes left, note) with note None when the full buffer is kept.
    No window end: (None, None). Example: 09:52 for a window ending 10:00 with
    a 15 min buffer -> (8, "buffer only 8 min (planned 15)").
    """
    if window_end_s >= DAY_SECONDS:
        return None, None
    left_s = window_end_s - arrival_s
    minutes = left_s // 60
    if 0 <= left_s < buffer_min * 60:
        return minutes, f"buffer only {minutes} min (planned {buffer_min:g})"
    return minutes, None


def repair_start_plan(routes, travel, service, windows, demands, vehicles, starts, ends,
                      first_order_node, cuts=None, finish_by=None):
    """Make a starting plan keep the new model's rules by taking stops out.

    OR-Tools only starts a search from a plan that keeps every rule; one stop
    past its planned deadline and it rejects the whole plan. So before handing
    a plan over, drive each van's route with this model's times: leave at the
    earliest allowed moment, wait when early. A stop that would be served
    after its (planned) deadline or overload the van is taken out. Then, if the
    van gets back after its shift end, the finish-by time, or works longer than
    its max hours, stops come off the end of the route until it fits. The
    search can put taken-out stops back wherever they fit.

    routes: order nodes per van (no start or end). windows, cuts, finish_by:
    exactly what the model gets. Returns (repaired routes, taken-out nodes).
    """
    repaired, removed = [], []
    for v_id, (route, v) in enumerate(zip(routes, vehicles)):
        cut = (cuts or {}).get(v_id, {})
        shift_start = hhmm_to_seconds(v["shift_start"])
        shift_end = max(shift_start, hhmm_to_seconds(v["shift_end"]) - cut.get("shift", 0))
        max_work = max_work_seconds(v)
        if max_work is not None:
            max_work = max(0, max_work - cut.get("hours", 0))
        start, end = starts[v_id], ends[v_id]

        # Forward: keep each stop that can be served by its deadline.
        kept, begins, t, prev, load = [], [], shift_start, start, 0
        for node in route:
            tw_start, tw_end, _label = windows[node - first_order_node]
            begin = max(t + service[prev] + travel[prev][node], tw_start)
            if begin > tw_end or load + demands[node] > int(v["capacity"]):
                removed.append(node)
                continue
            kept.append(node)
            begins.append(begin)
            t, prev, load = begin, node, load + demands[node]

        # End of the route: drop stops from the end until the van gets back in time.
        while kept:
            finish = begins[-1] + service[kept[-1]] + travel[kept[-1]][end]
            ok = finish <= shift_end and (finish_by is None or finish <= finish_by)
            if ok and max_work is not None:
                ok = finish - _latest_departure(kept, finish, travel, service, windows, v, start,
                                                end, shift_start, shift_end, first_order_node) <= max_work
            if ok:
                break
            removed.append(kept.pop())
            begins.pop()
        repaired.append(kept)
    return repaired, sorted(removed)


def _latest_departure(kept, finish, travel, service, windows, vehicle, start, end,
                      shift_start, shift_end, first_order_node):
    """Latest the van can leave and still get back at `finish` (used for max hours).

    Walk backwards from the end: each stop must start by the earlier of its
    deadline and "next stop's latest start minus this stop and the drive".
    Waiting early in the day then disappears: the van just leaves later.
    An hourly_fixed van always leaves at shift start.
    """
    if leaves_at_shift_start(vehicle):
        return shift_start
    latest = finish
    nxt = end
    for node in reversed(kept):
        tw_end = windows[node - first_order_node][1]
        latest = min(tw_end, latest - service[node] - travel[node][nxt])
        nxt = node
    depart = latest - service[start] - travel[start][nxt]
    return max(shift_start, min(depart, shift_end))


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
        # A flexible van can leave late enough to skip any waiting, so its
        # shortest working time is there + unload + back. A van that must
        # leave at shift start also counts any wait for the window to open.
        if leaves_at_shift_start(v):
            round_trip = back_at - shift_start
        else:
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
        return "max hours", "even on its own, this order takes longer than the driver's max working hours"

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
            if leaves_at_shift_start(v):
                leave_by = hhmm_to_seconds(v["shift_start"])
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


def search_solution_rate():
    """The checks' search setting (see settings.py), or None for the app's time limit."""
    value = os.environ.get(SEARCH_SOLUTION_RATE_ENV, "").strip()
    return int(value) if value and int(value) > 0 else None


def search_limits(time_limit_seconds, n_orders, finish_weighted=False):
    """(solution limit, branch limit, time limit in seconds) for one OR-Tools search.

    App: (None, None, time_limit_seconds). Checks: stop after a fixed amount
    of work, the same on any machine: rate / n_orders solutions per second of
    time limit (a FINISH_WEIGHTED_SEARCH_DIVISOR-th of that if the search
    weighs or limits the last van's return: fastest's passes, balanced), or
    SEARCH_BRANCHES_PER_SOLUTION branches per solution if no new solutions
    turn up, with a longer time limit as a safety cap.
    Example with rate 12.000, 5 s and 80 orders: (750, 7.500, 500).
    """
    rate = search_solution_rate()
    if rate is None:
        return None, None, time_limit_seconds
    solutions = rate * time_limit_seconds // max(1, n_orders)
    if finish_weighted:
        solutions //= FINISH_WEIGHTED_SEARCH_DIVISOR
    solutions = max(1, solutions)
    return solutions, SEARCH_BRANCHES_PER_SOLUTION * solutions, SEARCH_TIME_CAP_MULTIPLE * time_limit_seconds


def _route_once(travel, dist_m, demands, service, windows, penalties, weights, makespan_per_s,
                vehicles, starts, ends, first_order_node, time_limit_seconds, cuts=None,
                finish_by=None, initial_routes=None):
    """Build and solve one OR-Tools model with a fixed travel-time table.

    travel[i][j]: seconds to drive from node i to node j (traffic included).
    penalties[k]: points the solver "pays" for skipping order k.
    weights: each van's points per km, per second, etc. (objective_weights).
    makespan_per_s: points per second of the last van's return time (0 = off).
    cuts: {van index: {"shift": s, "hours": s}} to plan a van's shift end and
    max hours that many seconds earlier (traffic rounds, see solve()).
    finish_by: if set, every USED van must be back by this clock time
    (fastest, pass 2).
    initial_routes: a plan to start the search from (order nodes per van),
    e.g. pass 1's plan, so pass 2 begins with a plan that already works.
    Returns None if no plan exists, otherwise a dict with each van's node
    sequence (start, stops..., end), its departure time, and the objective.
    """
    num_vehicles = len(vehicles)

    # The manager translates between our node numbers and OR-Tools' internal
    # "index" numbers. Always convert with it inside callbacks.
    manager = pywrapcp.RoutingIndexManager(len(travel), num_vehicles, starts, ends)
    routing = pywrapcp.RoutingModel(manager)

    # ---- Capacity --------------------------------------------------------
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

    # ---- Time ------------------------------------------------------------
    # Time to go from i to j = service time at i + driving time i -> j.
    # One exception: a van's own start -> end hop counts as 0. OR-Tools models
    # an unused van as "start, then straight to end". With separate start and
    # end points that drive could break the van's shift or max hours, making
    # the whole plan infeasible, though an unused van doesn't drive at all.
    # A used van never takes this hop (it always goes via a stop).
    own_end = dict(zip(starts, ends))

    def time_callback(from_index, to_index):
        i = manager.IndexToNode(from_index)
        j = manager.IndexToNode(to_index)
        if own_end.get(i) == j:
            return 0
        return service[i] + travel[i][j]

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
    for k, (tw_start, tw_end, _label) in enumerate(windows):
        index = manager.NodeToIndex(first_order_node + k)
        time_dim.CumulVar(index).SetRange(tw_start, tw_end)

    # Let the solver skip an order if it has to, at a (high) price. Flexible
    # orders have a lower price, so they are the first to go.
    # A disjunction is a group of nodes of which at most one is visited; with a
    # single node in the group it simply means "visit it, or pay the penalty".
    for k, penalty in enumerate(penalties):
        routing.AddDisjunction([manager.NodeToIndex(first_order_node + k)], penalty)

    # Each van must leave and return within its shift.
    for v_id, v in enumerate(vehicles):
        cut = (cuts or {}).get(v_id, {})
        shift_start = hhmm_to_seconds(v["shift_start"])
        shift = (shift_start, max(shift_start, hhmm_to_seconds(v["shift_end"]) - cut.get("shift", 0)))
        if leaves_at_shift_start(v):
            time_dim.CumulVar(routing.Start(v_id)).SetValue(shift[0])
        else:
            time_dim.CumulVar(routing.Start(v_id)).SetRange(*shift)
        time_dim.CumulVar(routing.End(v_id)).SetRange(*shift)
        # Driver max working hours: cap the span (return time minus departure
        # time). The van can still work anywhere inside its shift, just not
        # for longer than this in total.
        max_work = max_work_seconds(v)
        if max_work is not None:
            time_dim.SetSpanUpperBoundForVehicle(max(0, max_work - cut.get("hours", 0)), v_id)
        # After solving, push departure as late as possible and return as early
        # as possible, so the reported times don't include pointless waiting.
        routing.AddVariableMaximizedByFinalizer(time_dim.CumulVar(routing.Start(v_id)))
        routing.AddVariableMinimizedByFinalizer(time_dim.CumulVar(routing.End(v_id)))

    # ---- Objective ---------------------------------------------------------
    # What each van "costs" the solver comes from objective_weights(): real
    # rupiah for lowest cost, metres for shortest distance.
    for v_id, (v, w) in enumerate(zip(vehicles, weights)):
        shift_start_s = hhmm_to_seconds(v["shift_start"])

        # Per-km weight on every road segment. Each van gets its own callback
        # because, for cost, an EV costs less per km than a petrol van.
        def km_points(from_index, to_index, per_km=w["per_km"]):
            i = manager.IndexToNode(from_index)
            j = manager.IndexToNode(to_index)
            return dist_m[i][j] * per_km // 1000

        routing.SetArcCostEvaluatorOfVehicle(routing.RegisterTransitCallback(km_points), v_id)

        # Span (departure to return): hourly driver pay, for cost.
        if w["span_per_s"]:
            time_dim.SetSpanCostCoefficientForVehicle(w["span_per_s"], v_id)

        # Internal steering costs (see settings.py), never reported:
        # waiting ("slack" on the time dimension is waiting time) ...
        time_dim.SetSlackCostCoefficientForVehicle(w["wait_per_s"], v_id)
        # ... and finishing late: a soft upper bound at shift start costs
        # this much per second of finish time after shift start.
        time_dim.SetCumulVarSoftUpperBound(routing.End(v_id), shift_start_s, w["finish_per_s"])

        # Fixed points, only charged if the van is actually used (fixed cost
        # plus a daily driver's day rate, for cost).
        routing.SetFixedCostOfVehicle(w["fixed"], v_id)

    # ---- Last van's return time (fastest) ----------------------------------
    # OR-Tools' "global span" costs (latest return - earliest departure). On
    # the Time dimension that would reward vans for LEAVING later, so we use a
    # second, helper dimension where every van starts at 0 and its end value
    # must be at least its real return time. Its global span is then exactly
    # the last van's return time. Unused vans are let off (their return time
    # can't count), via the van's "active" 0/1 variable.
    if makespan_per_s:
        zero = routing.RegisterTransitCallback(lambda from_index, to_index: 0)
        routing.AddDimension(zero, DAY_SECONDS, DAY_SECONDS, True, "LastReturn")
        last_dim = routing.GetDimensionOrDie("LastReturn")
        solver = routing.solver()
        for v_id in range(num_vehicles):
            used = routing.ActiveVehicleVar(v_id)
            solver.Add(last_dim.CumulVar(routing.End(v_id))
                       >= time_dim.CumulVar(routing.End(v_id)) - DAY_SECONDS * (1 - used))
        last_dim.SetGlobalSpanCostCoefficient(makespan_per_s)

    # ---- Back by a given time (fastest, pass 2) -----------------------------
    # Same trick as above: an unused van is let off via its 0/1 "active" variable.
    if finish_by is not None:
        solver = routing.solver()
        for v_id in range(num_vehicles):
            used = routing.ActiveVehicleVar(v_id)
            solver.Add(time_dim.CumulVar(routing.End(v_id)) <= finish_by + DAY_SECONDS * (1 - used))

    # ---- Solve -----------------------------------------------------------
    # First build a quick reasonable plan, then improve it with guided local
    # search until the time limit runs out.
    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    # Searches that weigh the last return (makespan) or cap it (finish_by)
    # find solutions much more slowly, so they get fewer (see settings.py).
    solution_limit, branch_limit, seconds_limit = search_limits(
        time_limit_seconds, len(windows), finish_weighted=makespan_per_s > 0 or finish_by is not None)
    params.time_limit.seconds = seconds_limit
    if solution_limit is not None:
        params.solution_limit = solution_limit
        # Branches have no routing parameter, so add a plain search limit.
        # (Time, failures and solutions: left to the parameters above.)
        unlimited = 2**62
        routing.AddSearchMonitor(routing.solver().Limit(unlimited, branch_limit, unlimited, unlimited))
    started = time.monotonic()

    solution, start_plan, taken_out = None, None, []
    if initial_routes is not None:
        # Start from the given plan. OR-Tools only accepts a plan that keeps
        # every rule here, so first take out the stops that don't (see
        # repair_start_plan). If it is still rejected (it shouldn't be), take
        # one more stop off the end of each route a few times, then give up
        # and build a plan from scratch as without a starting plan.
        routes, taken_out = repair_start_plan(initial_routes, travel, service, windows, demands,
                                              vehicles, starts, ends, first_order_node, cuts, finish_by)
        routing.CloseModelWithParameters(params)
        hint = None
        for _attempt in range(START_PLAN_EXTRA_TRIMS + 1):
            hint = routing.ReadAssignmentFromRoutes(
                [[manager.NodeToIndex(node) for node in route] for route in routes], True)
            if hint is not None or not any(routes):
                break
            for route in routes:
                if route:
                    taken_out.append(route.pop())
        if hint is not None:
            start_plan = "repaired" if taken_out else "unchanged"
            solution = routing.SolveFromAssignmentWithParameters(hint, params)
        else:
            start_plan = "rejected"
    if solution is None:
        solution = routing.SolveWithParameters(params)
    if solution is None:
        return None

    # How the search stopped: "time" (the app's time limit), or in the
    # checks: "solutions" or "branches" (a fixed amount of work: the same on
    # any machine), "time cap" (ran out of time first: depends on machine
    # speed), or "finished" (the search ended by itself before any limit).
    if solution_limit is None:
        search_stop = "time"
    elif routing.solver().Solutions() >= solution_limit:
        search_stop = "solutions"
    elif routing.solver().Branches() >= branch_limit:
        search_stop = "branches"
    elif time.monotonic() - started >= 0.99 * seconds_limit:
        search_stop = "time cap"
    else:
        search_stop = "finished"

    sequences, departs = [], []
    for v_id in range(num_vehicles):
        index = routing.Start(v_id)
        departs.append(solution.Value(time_dim.CumulVar(index)))
        seq = [manager.IndexToNode(index)]
        while not routing.IsEnd(index):
            index = solution.Value(routing.NextVar(index))
            seq.append(manager.IndexToNode(index))
        sequences.append(seq)
    # start_plan: None (none given), "unchanged", "repaired" (start_plan_removed
    # stops taken out first) or "rejected" (searched from scratch).
    return {"sequences": sequences, "departs": departs, "objective": solution.ObjectiveValue(),
            "start_plan": start_plan, "start_plan_removed": len(taken_out) if start_plan == "repaired" else 0,
            "search_stop": search_stop}


def _retime(plan, vehicles, orders, windows, service, time_m, dist_m, first_order_node, leg_factor):
    """Drive each planned route on the clock, leg by leg, with real traffic.

    Each leg uses the factor for the moment the van actually leaves. That gives
    honest times even when the solver assumed a different slot. Returns the
    timed routes, the time each node is left, any rule the timing breaks
    (arriving after a window ends, past the shift, over max hours) as text,
    and by how many seconds each was broken.
    """
    timed, leave_at, problems = [], {}, []
    # How much each rule is broken by, in seconds, for the next traffic round:
    # late = {order node: s}, shift and hours = {van index: s}.
    overruns = {"late": {}, "shift": {}, "hours": {}}
    for v_id, v in enumerate(vehicles):
        seq, depart = plan["sequences"][v_id], plan["departs"][v_id]
        used = len(seq) > 2  # more than just start and end
        legs = []
        t = depart
        leave_at[seq[0]] = t
        if used:
            for i, j in zip(seq, seq[1:]):
                factor = leg_factor(i, j, t)
                drive = round(time_m[i][j] * factor)
                arrive = t + drive
                if j >= first_order_node:
                    tw_start = windows[j - first_order_node][0]
                    begin = max(arrive, tw_start)  # wait if early
                    t = begin + service[j]
                else:
                    begin = t = arrive
                legs.append({"from": i, "to": j, "factor": factor, "drive_s": drive,
                             "km": dist_m[i][j] / 1000, "arrival": begin,
                             "wait_s": begin - arrive})
                leave_at[j] = t

        finish = t if used else depart
        shift_end = hhmm_to_seconds(v["shift_end"])
        max_work = max_work_seconds(v)
        for leg in legs:
            j = leg["to"]
            if j >= first_order_node:
                o = orders[j - first_order_node]
                real_end = order_window(o)[1]
                if leg["arrival"] > real_end:
                    overruns["late"][j] = leg["arrival"] - real_end
                    problems.append(f"{v['name']}: arrives {seconds_to_hhmm(leg['arrival'])} at "
                                    f"{o['customer']}, after its window ends ({seconds_to_hhmm(real_end)})")
        if used and finish > shift_end:
            overruns["shift"][v_id] = finish - shift_end
            problems.append(f"{v['name']}: reaches its end point at {seconds_to_hhmm(finish)}, "
                            f"after its shift ends ({v['shift_end']})")
        if used and max_work is not None and finish - depart > max_work:
            overruns["hours"][v_id] = finish - depart - max_work
            problems.append(f"{v['name']}: works {(finish - depart) / 3600:.1f} h, "
                            f"over its max of {max_work / 3600:g} h")
        timed.append({"used": used, "depart": depart, "finish": finish, "legs": legs})
    return timed, leave_at, problems, overruns


def _first_guess(vehicles, windows, service, starts, first_order_node):
    """Round 1 guess of when the van leaves each node, used to pick traffic slots.

    Van start points: shift start. Orders: the middle of their window (blank
    sides replaced by the earliest shift start / latest shift end), plus the
    unloading time. Later rounds replace these with the real times.
    """
    day_start = min(hhmm_to_seconds(v["shift_start"]) for v in vehicles)
    day_end = max(hhmm_to_seconds(v["shift_end"]) for v in vehicles)
    guess = {s: hhmm_to_seconds(v["shift_start"]) for s, v in zip(starts, vehicles)}
    for k, (tw_start, tw_end, _label) in enumerate(windows):
        lo, hi = max(tw_start, day_start), min(tw_end, day_end)
        guess[first_order_node + k] = (lo + hi) // 2 + service[first_order_node + k]
    return guess


def best_round(rounds):
    """The round whose RE-TIMED plan is best, which is not always the last one.

    Fewest broken rules (late stops, shift or max hours overruns) first, then
    fewest skipped orders, then the best score for the objective (plan_score).
    If still tied, prefer a settled round (the solver planned it with the
    right times), then the earliest.
    """
    return min(rounds, key=lambda r: (len(r["problems"]), len(r["skipped_nodes"]), r["score"],
                                      not r["settled"]))


# When a traffic round breaks a rule, the next round plans that deadline
# earlier by the overrun plus this margin (see plan_in_rounds in solve()).
ROUND_MARGIN_S = 5 * 60
# ... and from then on plans every drive with the heaviest traffic factor
# within this many seconds either side of the guessed leaving time, so a van
# leaving a bit earlier or later than guessed is not slower than planned.
CAREFUL_WINDOW_S = 30 * 60

# With traffic, the solver plans in rounds. It stops early once the times
# settle; this is the most rounds it will try.
MAX_TRAFFIC_ROUNDS = 4

# If OR-Tools still rejects a repaired starting plan, take one more stop off
# the end of each route and retry this many times before searching without it.
START_PLAN_EXTRA_TRIMS = 3


def solve(orders, vehicles, time_limit_seconds=5, default_unload_min=DEFAULT_UNLOAD_MIN,
          safety_buffer_min=DEFAULT_SAFETY_BUFFER_MIN, traffic=None,
          at_risk_worse_pct=AT_RISK_TRAFFIC_WORSE_PCT, maybe_lighter_pct=MAYBE_TRAFFIC_LIGHTER_PCT,
          objective="cost", balance=DEFAULT_BALANCE, references=None, travel_matrix=None):
    """Plan the day.

    objective: what to minimize, one of OBJECTIVES. The result always reports
    cost, time and distance whatever the objective.
    balance: the balanced slider, 0 (= lowest cost) to 100 (= fastest).
    references: for balanced, {"cost": <result>, "fastest": <result>} from
    earlier solve() calls on the SAME orders and vans (e.g. the comparison
    mode). Balanced then reuses them instead of solving both again. Either
    may be missing; the ones balanced has to make are added to the dict.
    travel_matrix: (time_m, dist_m) already fetched for these same places, to
    skip the OSRM call. Balanced passes it to its own reference solves.

    traffic: a TrafficTable (see traffic.py), or None for plain OSRM times.
    at_risk_worse_pct / maybe_lighter_pct: the confidence labels (see step 4
    below and settings.py). 0 turns a label off.

    How traffic works. OR-Tools needs ONE fixed travel time per pair of
    places, but traffic depends on WHEN the van drives, which the solver is
    still deciding. So we plan in rounds:
      1. Guess when the van leaves each place, and pick each leg's factor
         from that time slot.
      2. Solve with those fixed times.
      3. Re-time the plan leg by leg with the factor for when the van really
         leaves. If every leg got the factor it was planned with, the times
         have settled: stop.
      4. Otherwise use the real leaving times as the next round's guesses.
    If it never settles, keep the round whose RE-TIMED plan is best: fewest
    broken rules, then fewest skipped orders, then lowest cost.
    """
    buffer_s = safety_buffer_min * 60
    # pandas gives numpy numbers; OR-Tools wants plain Python ones, so convert.
    # Check the inputs first: every problem is listed in one clear message.
    validate_orders(orders)
    validate_vehicles(vehicles)
    if objective == "balanced" and not (isinstance(balance, int) and 0 <= balance <= 100):
        raise ValueError(f"balance must be a whole number from 0 to 100, not {balance!r}")
    orders_table, vehicles_table = orders, vehicles  # kept for balanced's reference solves
    orders = orders.to_dict("records")
    vehicles = vehicles.to_dict("records")
    weights = objective_weights(objective, vehicles)

    # Orders marked include = "no" are left out of today's plan before anything
    # else happens: the solver never sees them. They are listed separately as
    # "not planned today", which is different from skipped (the solver tried
    # and could not fit them).
    not_planned = [{"order_id": o["order_id"], "customer": o["customer"],
                    "quantity": int(o["quantity"]), "window": order_window(o)[2]}
                   for o in orders if not included(o)]
    orders = [o for o in orders if included(o)]
    num_vehicles = len(vehicles)

    # ---- 1. Lay out the nodes -------------------------------------------
    # Node numbers: [van starts] + [van ends] + [orders].
    # Each node has a location, a demand (boxes), a service time (seconds)
    # and an area (for traffic factors).
    locations, demands, service = [], [], []
    for v in vehicles:
        locations.append((float(v["start_lat"]), float(v["start_lng"])))
    for v in vehicles:
        locations.append((float(v["end_lat"]), float(v["end_lng"])))
    demands += [0] * (2 * num_vehicles)
    service += [0] * (2 * num_vehicles)
    areas = [area_of(*loc) for loc in locations]

    first_order_node = 2 * num_vehicles
    for o in orders:
        locations.append((float(o["lat"]), float(o["lng"])))
        demands.append(int(o["quantity"]))
        service.append(unload_minutes(o, default_unload_min) * 60)
        # The order's own area wins; otherwise the nearest area centre.
        raw_area = o.get("area")
        areas.append(area_of(*locations[-1]) if pd.isna(raw_area) else normalise_area(raw_area))

    starts = list(range(num_vehicles))
    ends = list(range(num_vehicles, 2 * num_vehicles))
    windows = [planning_window(o, buffer_s) for o in orders]
    n = len(locations)

    # ---- 2. Travel times and distances (one OSRM call) --------------------
    time_m, dist_m = travel_matrix if travel_matrix is not None else get_travel_matrix(locations)

    # Balanced needs the best cost and the best finish for this day: from the
    # results it was given, or from a lowest-cost and a fastest solve now.
    # Every OR-Tools search this call makes and how it stopped (see
    # _route_once), reported as result["search"]. Searches inside balanced's
    # reference solves are added from their own results.
    search_stops = []
    balance_ref = None
    if objective == "balanced":
        reused = sorted(set(references or {}) & {"cost", "fastest"})
        # A dict passed in is filled with the references made here, so the
        # caller can keep them (the API saves them for the next slider move,
        # and shows them as cards under "Compare with other options", so they
        # get the same AT RISK and MAYBE labels as this plan).
        refs = references if isinstance(references, dict) else {}
        for ref_objective in ("cost", "fastest"):
            if ref_objective not in refs:
                refs[ref_objective] = solve(
                    orders_table, vehicles_table, time_limit_seconds, default_unload_min,
                    safety_buffer_min, traffic, at_risk_worse_pct=at_risk_worse_pct,
                    maybe_lighter_pct=maybe_lighter_pct, objective=ref_objective, travel_matrix=(time_m, dist_m))
                ref_search = refs[ref_objective].get("search", {})
                search_stops += ["solutions"] * (ref_search.get("solves", 0) - ref_search.get("time_capped", 0))
                search_stops += ["time cap"] * ref_search.get("time_capped", 0)
            ref = refs[ref_objective]
            if not ref.get("ok") or ref.get("objective") != ref_objective:
                raise ValueError(f"references[{ref_objective!r}] must be an ok {ref_objective} result")
        cost_reference = refs["cost"]  # balanced starts from this plan (and may fall back to it)
        balance_ref = {"slider": balance, "best_cost_rp": refs["cost"]["total_cost"],
                       "best_finish_s": refs["fastest"]["finish_min"] * 60,
                       "reused": reused}

    cost_bound = objective_bound(weights, vehicles, dist_m, starts, first_order_node)
    day_span_s = (max(hhmm_to_seconds(v["shift_end"]) for v in vehicles) - day_start_s(vehicles))
    makespan_per_s = makespan_points_per_s(objective, cost_bound, balance_ref, day_span_s)
    bound = objective_bound(weights, vehicles, dist_m, starts, first_order_node, makespan_per_s)
    penalties = drop_penalties(orders, bound)

    def leg_factor(i, j, t):
        """Traffic factor for driving i -> j, leaving at t."""
        return 1.0 if traffic is None else traffic.leg_factor(areas[i], areas[j], t)

    def scaled(factor_scale):
        """leg_factor with every factor multiplied (1.25 = 25% worse traffic)."""
        return lambda i, j, t: leg_factor(i, j, t) * factor_scale

    # ---- 3. Plan in rounds ------------------------------------------------
    def plan_from_result(result):
        """A reported plan (stops by order ID) back in the solver's own form:
        each van's node sequence (start, stops, end) and departure time."""
        node_of = {str(o["order_id"]): first_order_node + k for k, o in enumerate(orders)}
        if len(result["routes"]) != num_vehicles or any(
                s["order_id"] not in node_of for r in result["routes"] for s in r["stops"]):
            raise ValueError("references must be results for the same orders and vehicles")
        sequences = [[starts[v]] + [node_of[s["order_id"]] for s in r["stops"]] + [ends[v]]
                     for v, r in enumerate(result["routes"])]
        departs = [r["depart_s"] if r["used"] else hhmm_to_seconds(vehicles[v]["shift_start"])
                   for v, r in enumerate(result["routes"])]
        # When the van really left each place (start: departure; a stop: when
        # its unloading ends), to use as the traffic-slot guesses.
        leave_at = {}
        for v, r in enumerate(result["routes"]):
            if r["used"]:
                leave_at[starts[v]] = r["depart_s"]
                for st in r["stops"]:
                    leave_at[node_of[st["order_id"]]] = st["arrival_s"] + st["unload_min"] * 60
        return {"sequences": sequences, "departs": departs, "objective": None, "leave_at": leave_at}

    def plan_in_rounds(leg_factor, penalties, makespan_per_s=makespan_per_s, finish_by=None,
                       start_from=None, hint_from=None):
        """Solve and re-time in rounds (see above). Returns the list of rounds.

        finish_by / start_from: fastest pass 2 (every used van back by then,
        starting from pass 1's best round, including its leaving times).
        hint_from: a plan (from plan_from_result) to start EVERY round's search
        from, with its real leaving times as round 1's traffic guesses, so the
        plan fits round 1's drive times (balanced starts from lowest cost).
        """
        leave_guess = _first_guess(vehicles, windows, service, starts, first_order_node)
        if start_from is not None:
            leave_guess.update(start_from["leave_at"])
        if hint_from is not None:
            leave_guess.update(hint_from["leave_at"])
        rounds = []
        # If a round's re-timed plan breaks a rule (late at a stop, past a
        # shift, over max hours), the next round plans that deadline earlier
        # by the overrun plus ROUND_MARGIN_S, so it is more careful exactly
        # where the last round failed. These add up over the rounds.
        # Rounds whose guesses keep missing (a different stop late each time)
        # also switch to CAREFUL mode: each drive is planned with the heaviest
        # factor within CAREFUL_WINDOW_S of the guessed leaving time. In that
        # mode a round that breaks no rule is good enough to stop.
        earlier = {}     # order node -> seconds to plan its deadline earlier
        cuts = {}        # van index -> {"shift": s, "hours": s}
        careful = False
        steps = range(-CAREFUL_WINDOW_S, CAREFUL_WINDOW_S + 1, 5 * 60)

        def planned_factor(i, j, t):
            if not careful:
                return leg_factor(i, j, t)
            return max(leg_factor(i, j, max(0, t + d)) for d in steps)

        for round_no in range(1, (MAX_TRAFFIC_ROUNDS if traffic else 1) + 1):
            # Each leg's factor comes from when we think the van leaves its start.
            planned_f = [[planned_factor(i, j, leave_guess.get(i, 0)) for j in range(n)] for i in range(n)]
            travel = [[round(time_m[i][j] * planned_f[i][j]) for j in range(n)] for i in range(n)]
            round_windows = [(start, max(start, end - earlier.get(first_order_node + k, 0)), label)
                             for k, (start, end, label) in enumerate(windows)]
            # Which plan this round's search starts from (repaired to fit this
            # round's times in _route_once): fastest pass 2 starts from pass 1's
            # plan, then from its own previous round; balanced always from the
            # lowest-cost plan.
            hint = None
            if start_from is not None:
                previous = rounds[-1]["plan"] if rounds else start_from["plan"]
                hint = [seq[1:-1] for seq in previous["sequences"]]
            elif hint_from is not None:
                hint = [seq[1:-1] for seq in hint_from["sequences"]]
            plan = _route_once(travel, dist_m, demands, service, round_windows, penalties, weights,
                               makespan_per_s, vehicles, starts, ends, first_order_node,
                               time_limit_seconds, cuts, finish_by, hint)
            if plan is None:
                break  # no plan this round, so no real times to improve the guess with
            search_stops.append(plan["search_stop"])

            timed, leave_at, problems, overruns = _retime(plan, vehicles, orders, windows, service,
                                                          time_m, dist_m, first_order_node, leg_factor)
            settled = all(leg["factor"] == planned_f[leg["from"]][leg["to"]]
                          for r in timed for leg in r["legs"])
            visited = {leg["to"] for r in timed for leg in r["legs"]}
            skipped_nodes = [first_order_node + k for k in range(len(orders))
                             if first_order_node + k not in visited]
            cost = sum(_route_cost(r, v) for r, v in zip(timed, vehicles))
            rounds.append({"round": round_no, "plan": plan, "timed": timed, "problems": problems,
                           "skipped_nodes": skipped_nodes, "settled": settled, "cost": cost,
                           "score": plan_score(objective, timed, vehicles, balance_ref),
                           "travel": travel, "careful": careful, "leave_at": leave_at, "pass": 1,
                           "start_plan": plan["start_plan"], "start_plan_removed": plan["start_plan_removed"]})
            if settled or (careful and not problems):
                break
            if problems:
                careful = True
            leave_guess.update(leave_at)
            for node, late in overruns["late"].items():
                earlier[node] = earlier.get(node, 0) + late + ROUND_MARGIN_S
            for rule in ("shift", "hours"):
                for v_id, over in overruns[rule].items():
                    cut = cuts.setdefault(v_id, {})
                    cut[rule] = cut.get(rule, 0) + over + ROUND_MARGIN_S
        return rounds

    # Balanced starts its search from the lowest-cost plan, which already
    # delivers everything it can. (On big days, starting from scratch, its
    # search could run out of time before finding a plan that delivers all.)
    balanced_hint = None
    if objective == "balanced" and not is_fastest(objective, balance):
        balanced_hint = plan_from_result(cost_reference)
    rounds = plan_in_rounds(leg_factor, penalties, hint_from=balanced_hint)
    if not rounds:
        return {"ok": False, "message": "No feasible plan found. Check capacities, time windows and shifts.",
                "not_planned": not_planned}

    best = best_round(rounds)

    # Fastest plans in two passes. Pass 1 (above) weighs the last van's return
    # time heavily and finds how early the day can end. Pass 2 then looks for
    # the cheapest plan with every used van back by that time, starting from
    # pass 1's plan. The better of the two (fewest broken rules and skips,
    # then earliest finish, then cost) is kept, so pass 2 can't make it worse.
    fastest_info = None
    if is_fastest(objective, balance):
        first = best
        finish_by = last_return_s(first["timed"], vehicles)
        second = plan_in_rounds(leg_factor, penalties, makespan_per_s=0, finish_by=finish_by,
                                start_from=first)
        for r in second:
            r["pass"] = 2
        rounds = rounds + second
        best = best_round([first] + second)
        fastest_info = {"first_pass_finish_min": (finish_by - day_start_s(vehicles)) / 60,
                        # Rounded per van, like total_cost, so the two compare exactly.
                        "first_pass_cost": sum(round(_route_cost(r, v)) for r, v in zip(first["timed"], vehicles)),
                        "used_pass": best["pass"]}

    # Balanced safety net: if its plan breaks more rules (late at a stop, past a
    # shift, over max hours) or delivers fewer orders than the lowest-cost
    # plan, keep the lowest-cost plan (re-timed here, so it gets the same
    # report and labels as any plan) and say so. Rules come first, then
    # deliveries, as in best_round(). With traffic, all of balanced's rounds
    # can break a rule when its guessed leaving times keep missing.
    balanced_fallback = None
    if balanced_hint is not None:
        kept = plan_from_result(cost_reference)
        timed, leave_at, problems, _ = _retime(kept, vehicles, orders, windows, service, time_m, dist_m,
                                               first_order_node, leg_factor)
        visited = {leg["to"] for r in timed for leg in r["legs"]}
        cost_skipped = [first_order_node + k for k in range(len(orders)) if first_order_node + k not in visited]
        if (len(problems), len(cost_skipped)) < (len(best["problems"]), len(best["skipped_nodes"])):
            delivered = len(orders) - len(best["skipped_nodes"])
            cost_delivered = len(orders) - len(cost_skipped)
            if len(problems) < len(best["problems"]):
                n = len(best["problems"])
                balanced_fallback = (f"balanced's plan breaks {n} rule{'s' if n != 1 else ''} "
                                     f"({best['problems'][0]}) and the lowest-cost plan breaks "
                                     f"{len(problems)}; kept the lowest-cost plan")
            else:
                balanced_fallback = (f"balanced delivered {delivered} of {len(orders)} orders but lowest cost "
                                     f"delivered {cost_delivered}; kept the lowest-cost plan")
            best = {**best, "round": 0, "plan": kept, "timed": timed, "problems": problems, "leave_at": leave_at,
                    "skipped_nodes": cost_skipped,
                    "cost": sum(_route_cost(r, v) for r, v in zip(timed, vehicles))}

    # ---- 4. Confidence labels (the plan itself never changes) --------------
    # AT RISK: drive the chosen plan again, same stops and departure times,
    # with traffic X% worse. Delays carry on to later stops. Any stop that then
    # arrives after its real window end (not the buffered one) is at risk.
    late_by = {}  # order node -> seconds late with worse traffic
    if at_risk_worse_pct > 0:
        worse, _, _, _ = _retime(best["plan"], vehicles, orders, windows, service, time_m, dist_m,
                              first_order_node, scaled(1 + at_risk_worse_pct / 100))
        for r in worse:
            for leg in r["legs"]:
                j = leg["to"]
                if j >= first_order_node:
                    late = leg["arrival"] - order_window(orders[j - first_order_node])[1]
                    if late > 0:
                        late_by[j] = late

    # MAYBE: plan the day again with traffic X% lighter. Orders delivered in
    # the real plan get a penalty above all skipped orders' penalties added
    # together, so the light plan can't "fit" a skipped order by dropping a
    # delivered one. A skipped order is MAYBE if the light plan delivers it
    # without breaking any rule.
    maybe_nodes = set()
    if maybe_lighter_pct > 0 and best["skipped_nodes"]:
        k0 = first_order_node
        skipped_total = sum(penalties[node - k0] for node in best["skipped_nodes"])
        keep = skipped_total + flexible_penalty(bound)
        light_penalties = [p if k0 + k in best["skipped_nodes"] else max(p, keep)
                           for k, p in enumerate(penalties)]
        light_rounds = plan_in_rounds(scaled(1 - maybe_lighter_pct / 100), light_penalties)
        if light_rounds:
            light = best_round(light_rounds)
            if not light["problems"]:
                maybe_nodes = set(best["skipped_nodes"]) - set(light["skipped_nodes"])

    # ---- 5. Build the report from the best round ---------------------------
    routes = []
    for v_id, v in enumerate(vehicles):
        r = best["timed"][v_id]
        stops, load = [], 0
        for leg in r["legs"]:
            j = leg["to"]
            if j < first_order_node:
                continue
            o = orders[j - first_order_node]
            load += int(o["quantity"])
            lat, lng = float(o["lat"]), float(o["lng"])
            w = windows[j - first_order_node]
            left_min, buffer_note = buffer_left(leg["arrival"], order_window(o)[1], safety_buffer_min)
            stops.append({
                "order_id": o["order_id"],
                "customer": o["customer"],
                "area": areas[j],
                "arrival": seconds_to_hhmm(leg["arrival"]),
                "arrival_s": leg["arrival"],  # exact, in seconds after midnight
                "window": w[2],
                # Planned deadline after the buffer (None if no window end).
                "latest": seconds_to_hhmm(w[1]) if w[1] < DAY_SECONDS else None,
                "quantity": int(o["quantity"]),
                "unload_min": service[j] // 60,
                "drive_min": leg["drive_s"] / 60,
                "traffic_factor": leg["factor"],
                # Minutes waiting for the window to open (0 if none). "arrival"
                # above is when unloading starts, i.e. after any wait.
                "wait_min": leg["wait_s"] / 60,
                "arrived": seconds_to_hhmm(leg["arrival"] - leg["wait_s"]),
                # Whole minutes this stop would be late if traffic were
                # at_risk_worse_pct worse (None = still on time).
                "at_risk_late_min": math.ceil(late_by[j] / 60) if j in late_by else None,
                # The real window end, before the buffer (None if no end).
                "window_end": (seconds_to_hhmm(order_window(o)[1])
                               if order_window(o)[1] < DAY_SECONDS else None),
                # Whole minutes left before the window ends (None if no end), and
                # "buffer only N min (planned 15)" when less than the safety buffer.
                "buffer_min": left_min,
                "buffer_note": buffer_note,
                "google_maps": google_maps_link(lat, lng),
                "waze": waze_link(lat, lng),
                # contact_name, phone, items, notes: for the driver only.
                **stop_details(o),
            })
        end_leg = r["legs"][-1] if r["used"] else None
        routes.append({
            "vehicle_id": v["vehicle_id"],
            "name": v["name"],
            "used": r["used"],
            "depart": seconds_to_hhmm(r["depart"]) if r["used"] else None,
            "return": seconds_to_hhmm(r["finish"]) if r["used"] else None,
            # Exact times in seconds after midnight (the HH:MM above are rounded).
            "depart_s": r["depart"] if r["used"] else None,
            "return_s": r["finish"] if r["used"] else None,
            "end_leg": ({"drive_min": end_leg["drive_s"] / 60, "traffic_factor": end_leg["factor"]}
                        if end_leg else None),
            "stops": stops,
            "load": load,
            "capacity": int(v["capacity"]),
            "max_hours": (max_work_seconds(v) / 3600) if max_work_seconds(v) else None,
            "pay_mode": pay_mode(v),
            "km": sum(leg["km"] for leg in r["legs"]),
            "drive_min": sum(leg["drive_s"] for leg in r["legs"]) / 60,
            "shift_min": (r["finish"] - r["depart"]) / 60,
            "cost": round(_route_cost(r, v)),
        })

    skipped = []
    for node in best["skipped_nodes"]:
        k = node - first_order_node
        o = orders[k]
        # Explain with the travel times the winning round planned with.
        reason, detail = explain_skipped(o, node, vehicles, routes, best["travel"], service,
                                         starts, ends, buffer_s)
        skipped.append({
            "order_id": o["order_id"],
            "customer": o["customer"],
            "quantity": int(o["quantity"]),
            "window": windows[k][2],
            "priority": priority(o),
            # Would fit if traffic were maybe_lighter_pct lighter.
            "maybe": node in maybe_nodes,
            "reason": reason,
            "detail": detail,
        })

    return {
        "ok": True,
        "objective": objective,
        # How the OR-Tools searches were limited: "time" (the app) or
        # "work" (the checks, see settings.py). time_capped = searches
        # that hit the time cap instead, so their plans depend on machine speed.
        "search": {"limit": "work" if search_solution_rate() else "time",
                   "solution_rate": search_solution_rate(),
                   "solves": len(search_stops), "time_capped": search_stops.count("time cap")},
        "routes": routes,
        "skipped": skipped,
        # Left out on purpose (include = no). Not skipped, not in any total.
        "not_planned": not_planned,
        "confidence": {"at_risk_worse_pct": at_risk_worse_pct, "maybe_lighter_pct": maybe_lighter_pct},
        # Rules the re-timed plan breaks (e.g. late at a stop). Empty is good.
        "warnings": best["problems"],
        "traffic": {
            "enabled": traffic is not None,
            "day_type": traffic.day_type if traffic is not None else None,
            "used_round": best["round"],
            "settled": best["settled"],
            "used_pass": best["pass"],
            "rounds": [{"round": r["round"], "pass": r["pass"], "settled": r["settled"], "careful": r["careful"],
                        "problems": len(r["problems"]),
                        "skipped": len(r["skipped_nodes"]), "cost": round(r["cost"]),
                        # The plan this round's search started from (see _route_once).
                        "start_plan": r.get("start_plan"),
                        "start_plan_removed": r.get("start_plan_removed", 0)} for r in rounds],
        },
        "total_km": sum(r["km"] for r in routes),
        "total_drive_min": sum(r["drive_min"] for r in routes),
        "total_shift_min": sum(r["shift_min"] for r in routes),
        "total_cost": sum(r["cost"] for r in routes),
        # When the last van gets back, as a clock time and as minutes after
        # the day's first shift start.
        "last_return": seconds_to_hhmm(last_return_s(best["timed"], vehicles)),
        "finish_min": (last_return_s(best["timed"], vehicles) - day_start_s(vehicles)) / 60,
        "balanced": _balanced_report(balance_ref, best, vehicles, balanced_fallback),
        # Fastest only: what pass 1 found, and which pass the plan comes from.
        "fastest": fastest_info,
        # The solver's internal score (hundredths of a rupiah, drop penalties
        # included). For tests and debugging only; never show it in the UI.
        "solver_objective": best["plan"]["objective"],
        # Also for tests only: the day's bound and the two penalty levels, in
        # the objective's points (hundredths of a rupiah for cost).
        "internal": {
            "objective_bound": round(bound),
            "flexible_penalty": flexible_penalty(bound),
            "must_penalty": max(penalties) if penalties else None,
        },
    }


def _balanced_report(balance_ref, best, vehicles, fallback=None):
    """For balanced: the slider, the reference bests, and how far above them this plan is."""
    if balance_ref is None:
        return None
    cost = sum(round(_route_cost(r, v)) for r, v in zip(best["timed"], vehicles))
    finish_s = last_return_s(best["timed"], vehicles) - day_start_s(vehicles)
    _, cost_pct, finish_pct = balanced_pcts(balance_ref, cost, finish_s)
    return {"slider": balance_ref["slider"], "best_cost": balance_ref["best_cost_rp"],
            "best_finish_min": balance_ref["best_finish_s"] / 60,
            "cost_pct_above_best": cost_pct, "finish_pct_above_best": finish_pct,
            "reused": balance_ref["reused"],
            # Set when the safety net kept the lowest-cost plan instead (why).
            "fallback": fallback}


def _route_cost(timed_route, v):
    """Rupiah cost of one re-timed route: km + driver time + fixed cost.

    An unused van has no legs and costs nothing (it doesn't drive).
    """
    if not timed_route["used"]:
        return 0.0
    km = sum(leg["km"] for leg in timed_route["legs"])
    if pay_mode(v) == "daily":
        driver = float(v["driver_cost_per_day"])  # the tie-breaker is not a real cost
    else:
        # hourly_fixed vans depart at shift start, so this covers shift start to return.
        hours = (timed_route["finish"] - timed_route["depart"]) / 3600
        driver = hours * float(v["driver_cost_per_hour"])
    return km * float(v["cost_per_km"]) + driver + float(v["fixed_cost"])


def steering_cost_rp(route, vehicle):
    """The internal waiting and finish-early costs of one reported route, in Rp.

    Never part of reported costs. Tests use it to check that the solver's
    objective = reported cost + this, so nothing else is hiding in there.
    """
    if not route["used"]:
        return 0.0
    finish_s = hhmm_to_seconds(route["return"]) - hhmm_to_seconds(vehicle["shift_start"])
    wait_s = sum(s["wait_min"] for s in route["stops"]) * 60
    return (finish_s * FINISH_COST_PER_S + wait_s * WAIT_COST_PER_S) / COST_SCALE
