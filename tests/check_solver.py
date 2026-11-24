"""Standalone check for the solver, using the sample CSVs.

Run:  .venv/bin/python tests/check_solver.py
"""

from pathlib import Path

import pandas as pd

from routeiq.solver import hhmm_to_seconds, solve

# Find data/ relative to this file, so the script works from any folder.
DATA = Path(__file__).resolve().parent.parent / "data"
orders = pd.read_csv(DATA / "orders.csv")
vehicles = pd.read_csv(DATA / "vehicles.csv")
result = solve(orders, vehicles, time_limit_seconds=3)
assert result["ok"], result.get("message")

windows = {o.order_id: (o.tw_start, o.tw_end) for o in orders.itertuples()}
seen = []
for r in result["routes"]:
    # No van carries more than it can hold.
    assert r["load"] <= r["capacity"], f"{r['name']} overloaded"
    for s in r["stops"]:
        seen.append(s["order_id"])
        # Every arrival is inside the order's time window.
        start, end = windows[s["order_id"]]
        t = hhmm_to_seconds(s["arrival"])
        assert hhmm_to_seconds(start) <= t <= hhmm_to_seconds(end), f"{s['order_id']} outside window"

# The sample data is all feasible, so nothing should be skipped.
assert result["skipped"] == [], f"unexpected skips: {result['skipped']}"

# Every order is delivered exactly once.
assert sorted(seen) == sorted(orders["order_id"]), "orders missing or duplicated"
print(f"Solver OK: {len(seen)} orders, total cost Rp {result['total_cost']:,}")
