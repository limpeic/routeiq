"""Measure how long planning takes, per objective, day size and traffic.

Run:  .venv/bin/python tests/measure_times.py

Not a check (run_all.py skips it): it prints wall time and how many OR-Tools
solves each plan needed, at the default 5 s per solve.
"""

import datetime
import time

import os

# Measure the app's real behaviour: searches stop at their time limit, not at
# the checks' fixed amount of work (helpers would set that otherwise).
os.environ["ROUTEIQ_SEARCH_SOLUTION_RATE"] = "0"
import helpers  # noqa: E402  offline travel times (run from the project root, like the checks)
import routeiq.solver as S
from routeiq.orders import load_orders, load_vehicles
from routeiq.traffic import TrafficTable

# Count OR-Tools runs by wrapping the function that does one.
calls = {"n": 0}
real = S._route_once


def counted(*a, **k):
    calls["n"] += 1
    return real(*a, **k)


S._route_once = counted

R = helpers.ROOT
days = {"sample (11 orders, 2 vans)": (load_orders(R / "data/orders.csv"), load_vehicles(R / "data/vehicles.csv")),
        "80 orders, 6 vans": (load_orders(R / "tests/data/scale_orders_80.csv"), load_vehicles(R / "tests/data/scale_vehicles_6.csv"))}
traffic = TrafficTable.from_csv(R / "data/traffic.csv", datetime.date(2026, 11, 25))
LIMIT = 5
print(f"time limit {LIMIT} s per OR-Tools solve")
for day, (o, v) in days.items():
    for tr in (None, traffic):
        for obj in ("cost", "distance", "fastest", "balanced"):
            calls["n"] = 0
            t0 = time.time()
            r = S.solve(o, v, time_limit_seconds=LIMIT, objective=obj, traffic=tr)
            sec = time.time() - t0
            print(f"{day:28} {'traffic' if tr else 'no traffic':10} {obj:9} {sec:6.1f} s  "
                  f"{calls['n']:2} solves  skipped {len(r['skipped'])}", flush=True)
