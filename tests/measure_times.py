"""Measure how long planning takes, per objective, day size and traffic.

Run:  .venv/bin/python tests/measure_times.py            (plans, then Compare)
      .venv/bin/python tests/measure_times.py --plans    (only plans)
      .venv/bin/python tests/measure_times.py --compare  (only Compare)

Not a check (run_all.py skips it): it prints wall time and how many OR-Tools
solves each plan needed, at the default 5 s per solve. The waiting messages in
routeiq/api.py (OBJECTIVE_INFO, COMPARE_WAITING_MESSAGES) come from these times.

Compare: after a first plan through the API, how long "Compare with other
options" (POST /api/plan/choices) takes, per first choice. It plans only
what isn't saved yet (after Balanced: nothing).
"""

import datetime
import os
import sys
import time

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
only = sys.argv[1] if len(sys.argv) > 1 else None
for day, (o, v) in (days.items() if only != "--compare" else []):
    for tr in (None, traffic):
        for obj in ("cost", "distance", "fastest", "balanced"):
            calls["n"] = 0
            t0 = time.time()
            r = S.solve(o, v, time_limit_seconds=LIMIT, objective=obj, traffic=tr)
            sec = time.time() - t0
            print(f"{day:28} {'traffic' if tr else 'no traffic':10} {obj:9} {sec:6.1f} s  "
                  f"{calls['n']:2} solves  skipped {len(r['skipped'])}", flush=True)

if only != "--plans":
    import warnings
    warnings.filterwarnings("ignore", message=".*httpx.*")
    from fastapi.testclient import TestClient
    from routeiq.api import app
    client = TestClient(app)
    first_choices = {"cost": {"objective": "cost"}, "fastest": {"objective": "fastest"},
                     "balanced": {"objective": "balanced", "balance": 50},
                     "other": {"objective": "distance"}}
    print("\nCompare with other options (after a first plan; key as in COMPARE_WAITING_MESSAGES)")
    for n, (day, (o, v)) in enumerate(days.items()):
        for t, tr in enumerate((False, True)):
            for k, (key, choice) in enumerate(first_choices.items()):
                # A Tuesday of its own for each run (weekday traffic), so nothing saved earlier is reused.
                week = 8 * n + 4 * t + k
                date = (datetime.date(2026, 12, 1) + datetime.timedelta(days=7 * week)).isoformat()
                options = {**choice, "traffic": tr, "date": date, "time_limit_seconds": LIMIT}
                first = client.post("/api/plan", json={"orders": helpers.records(o), "vehicles": helpers.records(v),
                                                       "options": options}).json()
                calls["n"] = 0
                t0 = time.time()
                answer = client.post("/api/plan/choices", json={"plan_id": first["plan_id"]}).json()
                sec = time.time() - t0
                print(f"{day:28} {'traffic' if tr else 'no traffic':10} after {key:9} {sec:6.1f} s  "
                      f"{calls['n']:2} solves  made {answer['made']}", flush=True)
