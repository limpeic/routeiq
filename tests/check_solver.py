"""Standalone check for the solver, using the sample CSVs.

Run:  .venv/bin/python tests/check_solver.py
"""

import helpers  # offline travel times (first, before anything else)
from pathlib import Path

import pandas as pd

from routeiq.orders import load_orders
from routeiq.solver import hhmm_to_seconds, order_window, solve
from helpers import solve  # the real solve(), plus the invariants on every plan

# Find data/ relative to this file, so the script works from any folder.
DATA = Path(__file__).resolve().parent.parent / "data"
orders = load_orders(DATA / "orders.csv")
vehicles = pd.read_csv(DATA / "vehicles.csv")
result = solve(orders, vehicles, time_limit_seconds=3)
assert result["ok"], result.get("message")

# order_window() turns blank window sides into "no limit" (00:00 or 24:00).
windows = {o["order_id"]: order_window(o)[:2] for o in orders.to_dict("records")}
seen = []
for r in result["routes"]:
    # No van carries more than it can hold.
    assert r["load"] <= r["capacity"], f"{r['name']} overloaded"
    for s in r["stops"]:
        seen.append(s["order_id"])
        # Every arrival is inside the order's time window.
        start, end = windows[s["order_id"]]
        t = hhmm_to_seconds(s["arrival"])
        assert start <= t <= end, f"{s['order_id']} outside window"
        # And inside the van's working day.
        assert hhmm_to_seconds(r["depart"]) <= t <= hhmm_to_seconds(r["return"])

# The sample data is all feasible, so nothing should be skipped.
assert result["skipped"] == [], f"unexpected skips: {result['skipped']}"

# Every order is delivered exactly once.
assert sorted(seen) == sorted(orders["order_id"]), "orders missing or duplicated"
print(f"Solver OK: {len(seen)} orders, total cost Rp {result['total_cost']:,}")
