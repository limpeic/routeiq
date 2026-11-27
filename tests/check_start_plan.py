"""Check that searches given a starting plan really start from it.

Run:  .venv/bin/python tests/check_start_plan.py

OR-Tools only accepts a starting plan that keeps every rule of the new
model (capacity, planned deadlines, shifts, max hours, finish-by time). It
used to reject the whole plan when one stop broke a rule, and then build a
plan from scratch, which on busy days can use up the whole time limit and
come back with "skip everything":
  - fastest's pass 2 had a starting plan in its first traffic round only;
  - balanced's starting plan (the lowest-cost plan) was rejected in every
    traffic round, because a few of its stops arrive inside the safety buffer.
Now a starting plan is repaired first: stops that break a rule in the new
model are taken out, and the search puts them back where it can.
"""

import helpers  # offline travel times (first, before anything else)

import datetime

from ortools.constraint_solver import pywrapcp

import routeiq.solver as solver_module
from helpers import Checklist, solve
from routeiq.orders import load_orders, load_vehicles
from routeiq.solver import DAY_SECONDS, hhmm_to_seconds, objective_weights
from routeiq.traffic import TrafficTable

checks = Checklist()
repair = getattr(solver_module, "repair_start_plan", None)


def t(hhmm):
    return hhmm_to_seconds(hhmm)


# ---- A tiny hand-made day: one van, start node 0, end node 1, orders 2, 3, 4.
# Every drive takes 10 min, every stop 5 min. The van can leave from 08:00.
def van(**changes):
    v = {"vehicle_id": "T1", "name": "Test van", "capacity": 10, "shift_start": "08:00",
         "shift_end": "17:00", "cost_per_km": 1000, "driver_cost_per_hour": 0, "fixed_cost": 0,
         "max_hours": None, "pay_mode": None, "driver_cost_per_day": None}
    v.update(changes)
    return v


TRAVEL = [[0 if i == j else 600 for j in range(5)] for i in range(5)]
DIST = [[0 if i == j else 1000 for j in range(5)] for i in range(5)]
SERVICE = [0, 0, 300, 300, 300]
DEMANDS = [0, 0, 1, 1, 1]
OPEN = (0, DAY_SECONDS, "any time")


def tiny_repair(routes, windows, vehicle=None, **kw):
    assert repair is not None, "routeiq.solver has no repair_start_plan()"
    return repair(routes, TRAVEL, SERVICE, windows, DEMANDS, [vehicle or van()], [0], [1], 2, **kw)


with checks("3. normal: one stop past its planned deadline is the only one taken out"):
    # Order 3 would be reached at 08:25 after order 2, but must be served by 08:15.
    windows = [(0, t("08:30"), ""), (0, t("08:15"), ""), OPEN]
    assert tiny_repair([[2, 3, 4]], windows) == ([[2, 4]], [3])

with checks("4. edge: a plan that keeps every rule is handed over unchanged"):
    assert tiny_repair([[2, 3, 4]], [OPEN, OPEN, OPEN]) == ([[2, 3, 4]], [])

with checks("4b. normal: stops that push the van past its (cut) shift end come off the end"):
    # 2 at 08:10, 3 at 08:25, 4 at 08:40, back 08:55. Shift ends 08:40.
    assert tiny_repair([[2, 3, 4]], [OPEN] * 3, van(shift_end="08:40")) == ([[2, 3]], [4])
    # The same with the shift end planned 15 min earlier by a traffic round's cut.
    assert tiny_repair([[2, 3, 4]], [OPEN] * 3, van(shift_end="08:55"), cuts={0: {"shift": 900}}) == ([[2, 3]], [4])
    # A finish-by time (fastest pass 2) works the same way.
    assert tiny_repair([[2, 3, 4]], [OPEN] * 3, finish_by=t("08:40")) == ([[2, 3]], [4])

with checks("4c. edge: waiting for the first window doesn't count against max hours (the van can leave later)"):
    # Order 2 opens at 10:00. Leaving at 09:50, the van is back 10:45: 55 min of work.
    windows = [(t("10:00"), DAY_SECONDS, ""), OPEN, OPEN]
    assert tiny_repair([[2, 3, 4]], windows, van(max_hours=1)) == ([[2, 3, 4]], [])
    # An hourly_fixed van leaves at 08:00, so even one stop is 2 h 15 min of work.
    assert tiny_repair([[2, 3, 4]], windows, van(max_hours=1, pay_mode="hourly_fixed")) == ([[]], [2, 3, 4])

with checks("4d. edge: capacity: a stop that would overload the van is taken out"):
    assert tiny_repair([[2, 3, 4]], [OPEN] * 3, van(capacity=2)) == ([[2, 3]], [4])

with checks("5. edge: every stop late -> empty route; the search still runs and fills it"):
    windows = [(0, t("08:05"), ""), (0, t("08:05"), ""), OPEN]
    assert tiny_repair([[2, 3]], windows) == ([[]], [2, 3])
    plan = solver_module._route_once(TRAVEL, DIST, DEMANDS, SERVICE, windows, [10**9] * 3,
                                     objective_weights("cost", [van()]), 0, [van()], [0], [1], 2, 1,
                                     initial_routes=[[2, 3]])
    assert plan is not None and plan["sequences"] == [[0, 4, 1]], plan
    assert plan.get("start_plan") == "repaired" and plan.get("start_plan_removed") == 2, plan

# ---- The 80-order day with traffic ------------------------------------------
big_orders = load_orders(helpers.TESTS_DATA / "scale_orders_80.csv")
big_vans = load_vehicles(helpers.TESTS_DATA / "scale_vehicles_6.csv")
traffic = TrafficTable.from_csv(helpers.DATA / "traffic.csv", datetime.date(2026, 11, 25))

with checks("1. regression: fastest with traffic: every pass-2 round starts from a plan, none skips everything"):
    fast = solve(big_orders, big_vans, time_limit_seconds=5, objective="fastest", traffic=traffic,
                 maybe_lighter_pct=0)
    rounds = fast["traffic"]["rounds"]
    first_skips = min(r["skipped"] for r in rounds if r["pass"] == 1)
    second = [r for r in rounds if r["pass"] == 2]
    assert second, rounds
    for r in second:
        assert r.get("start_plan") in ("unchanged", "repaired"), r
        assert r["skipped"] <= first_skips, (r, first_skips)

with checks("2. regression: balanced with traffic: every round starts from the lowest-cost plan"):
    cost = solve(big_orders, big_vans, time_limit_seconds=5, objective="cost", traffic=traffic, maybe_lighter_pct=0)
    bal = solve(big_orders, big_vans, time_limit_seconds=5, objective="balanced", balance=50, traffic=traffic,
                maybe_lighter_pct=0, references={"cost": cost, "fastest": fast})
    for r in bal["traffic"]["rounds"]:
        assert r.get("start_plan") in ("unchanged", "repaired"), bal["traffic"]["rounds"]
    assert bal["balanced"]["fallback"] is None, bal["balanced"]

# ---- The sample ----------------------------------------------------------------
orders = load_orders(helpers.DATA / "orders.csv")
vehicles = load_vehicles(helpers.DATA / "vehicles.csv")

with checks("6. regression: the sample's plans are unchanged (Rp 506.893, back 12:10)"):
    for objective in ("cost", "fastest", "balanced"):
        r = solve(orders, vehicles, time_limit_seconds=2, objective=objective, maybe_lighter_pct=0)
        assert (r["total_cost"], r["last_return"]) == (506_893, "12:10"), (objective, r["total_cost"], r["last_return"])
    pass2 = [rd for rd in solve(orders, vehicles, time_limit_seconds=2, objective="fastest")["traffic"]["rounds"]
             if rd["pass"] == 2]
    assert [rd.get("start_plan") for rd in pass2] == ["unchanged"], pass2

with checks("7. failure: if OR-Tools still rejects the plan, the search starts from scratch as before"):
    real_read = pywrapcp.RoutingModel.ReadAssignmentFromRoutes
    pywrapcp.RoutingModel.ReadAssignmentFromRoutes = lambda self, *a: None
    try:
        r = solve(orders, vehicles, time_limit_seconds=2, objective="fastest", maybe_lighter_pct=0)
    finally:
        pywrapcp.RoutingModel.ReadAssignmentFromRoutes = real_read
    assert sum(len(x["stops"]) for x in r["routes"]) == 11, r["skipped"]
    assert [rd.get("start_plan") for rd in r["traffic"]["rounds"] if rd["pass"] == 2] == ["rejected"], r["traffic"]

checks.finish(lambda: f"Start plan check OK: repairs take out only rule-breaking stops; with traffic every "
                      f"fastest pass-2 and balanced round starts from a plan "
                      f"({[r['start_plan'] for r in bal['traffic']['rounds']]})")
