"""Check that impossible orders are skipped (not crashing the plan) with the right reason.

Run:  .venv/bin/python tests/check_skipped.py

Adds three deliberately impossible orders to the sample data:
  X1: 50 boxes, but the biggest van holds 40            -> capacity
  X2: window 06:00-06:30, but shifts start at 07:00     -> time window
  X3: Kelapa Gading at 16:50-17:00; a van can get there,
      but not unload and reach an end point by 17:00    -> shift
"""

import helpers  # offline travel times (first, before anything else)
from pathlib import Path

import pandas as pd

from routeiq.orders import load_orders
from routeiq.solver import solve
from helpers import solve  # the real solve(), plus the invariants on every plan

DATA = Path(__file__).resolve().parent.parent / "data"
orders = load_orders(DATA / "orders.csv")
vehicles = pd.read_csv(DATA / "vehicles.csv")

impossible = pd.DataFrame([
    {"order_id": "X1", "customer": "Huge order", "lat": -6.2297, "lng": 106.8270,
     "quantity": 50, "tw_start": "09:00", "tw_end": "15:00", "service_min": 10},
    {"order_id": "X2", "customer": "Too early", "lat": -6.2088, "lng": 106.8456,
     "quantity": 2, "tw_start": "06:00", "tw_end": "06:30", "service_min": 10},
    {"order_id": "X3", "customer": "Too late to return", "lat": -6.1574, "lng": 106.9087,
     "quantity": 2, "tw_start": "16:50", "tw_end": "17:00", "service_min": 12},
])
all_orders = pd.concat([orders, impossible], ignore_index=True)

result = solve(all_orders, vehicles, time_limit_seconds=3)
assert result["ok"], "solver should still return a plan"

reasons = {s["order_id"]: s["reason"] for s in result["skipped"]}
expected = {"X1": "capacity", "X2": "time window", "X3": "shift"}
assert reasons == expected, f"expected {expected}, got {reasons}"

# The 11 normal orders should all still be delivered.
delivered = sorted(s["order_id"] for r in result["routes"] for s in r["stops"])
assert delivered == sorted(orders["order_id"]), f"normal orders not all delivered: {delivered}"

for s in result["skipped"]:
    print(f"{s['order_id']}: {s['reason']}: {s['detail']}")
print("Skip check OK: 3 impossible orders skipped with the right reasons, 11 delivered")
