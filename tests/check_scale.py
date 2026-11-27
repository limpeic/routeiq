"""Scale: bigger days still finish in time and keep every rule.

Run:  .venv/bin/python tests/check_scale.py

Two made-up busy days (tests/make_scale_data.py): about 50 orders with 3 vans,
and about 80 orders with 6 vans from two depots. Each must:
  - finish within the time limit: one plain solve (no traffic, no MAYBE
    re-plan) takes the solver's time limit plus a little Python work;
  - pass the shared invariants (helpers.check_plan, via helpers.solve);
  - deliver nearly everything (the vans have room for all of it).
Then the same days with weekday traffic, which plans in rounds: still valid.
(This check found that on big days the traffic rounds could return a plan
with a late stop; "careful" rounds in solve() fixed it.)
"""

import helpers  # offline travel times (first, before anything else)

import datetime
import time

from helpers import solve
from routeiq.orders import load_orders, load_vehicles
from routeiq.solver import MAX_TRAFFIC_ROUNDS, search_limits
from routeiq.traffic import TrafficTable

DATA = helpers.TESTS_DATA
TIME_LIMIT = 10           # solver seconds per solve
OVERHEAD = 5              # allowance for reading the matrix, re-timing, the report
CAP = search_limits(TIME_LIMIT, 1)[-1]  # the time limit each search actually gets
traffic = TrafficTable.from_csv(helpers.DATA / "traffic.csv", datetime.date(2026, 11, 25))  # a Wednesday

summary = []
for n_orders, n_vans in [(50, 3), (80, 6)]:
    orders = load_orders(DATA / f"scale_orders_{n_orders}.csv")
    vehicles = load_vehicles(DATA / f"scale_vehicles_{n_vans}.csv")
    assert len(orders) == n_orders and len(vehicles) == n_vans
    assert orders["quantity"].sum() <= vehicles["capacity"].sum()  # room for everything

    # Plain solve: exactly one OR-Tools run, so it must finish within its limit.
    # (In the checks each search stops after a number of solutions, with a
    # time cap of SEARCH_TIME_CAP_MULTIPLE x the limit; see settings.py.)
    t0 = time.time()
    plain = solve(orders, vehicles, time_limit_seconds=TIME_LIMIT, maybe_lighter_pct=0)
    seconds = time.time() - t0
    assert seconds <= CAP + OVERHEAD, f"{n_orders} orders took {seconds:.1f}s"
    delivered = sum(len(r["stops"]) for r in plain["routes"])
    assert delivered >= 0.95 * n_orders, (delivered, plain["skipped"])
    assert sum(r["used"] for r in plain["routes"]) >= 2

    # With traffic: up to MAX_TRAFFIC_ROUNDS solves (plus a MAYBE re-plan if
    # anything is skipped), each within the limit. Still a valid plan.
    t0 = time.time()
    busy = solve(orders, vehicles, time_limit_seconds=TIME_LIMIT, traffic=traffic)
    t_seconds = time.time() - t0
    runs = len(busy["traffic"]["rounds"]) * (2 if busy["skipped"] else 1)
    assert t_seconds <= runs * CAP + MAX_TRAFFIC_ROUNDS * OVERHEAD, (runs, t_seconds)
    assert busy["warnings"] == [], busy["warnings"]
    # Big days rarely settle: the guesses keep missing. After a round that
    # breaks a rule, the next one must plan carefully (heaviest nearby traffic).
    rounds = busy["traffic"]["rounds"]
    for before, after in zip(rounds, rounds[1:]):
        if before["problems"]:
            assert after["careful"], rounds

    summary.append(f"{n_orders} orders/{n_vans} vans: {delivered} delivered in {seconds:.1f}s "
                   f"(limit {TIME_LIMIT}s), Rp {plain['total_cost']:,}; with traffic "
                   f"{len(busy['traffic']['rounds'])} rounds in {t_seconds:.0f}s")

print("Scale check OK: " + "; ".join(summary))
