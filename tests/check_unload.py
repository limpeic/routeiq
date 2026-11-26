"""Check the per-stop unloading time: a default, overridable per order.

Run:  .venv/bin/python tests/check_unload.py
"""

import helpers  # offline travel times (first, before anything else)
from pathlib import Path

import pandas as pd

from routeiq.orders import load_orders
from routeiq.settings import DEFAULT_UNLOAD_MIN
from routeiq.solver import solve
from helpers import solve  # the real solve(), plus the invariants on every plan

DATA = Path(__file__).resolve().parent.parent / "data"
orders = load_orders(DATA / "orders.csv")
vehicles = pd.read_csv(DATA / "vehicles.csv")


def unload_by_order(result):
    return {s["order_id"]: s["unload_min"] for r in result["routes"] for s in r["stops"]}


def expected(default):
    # Blank cell -> default, filled cell -> its own value.
    return {o.order_id: default if pd.isna(o.service_min) else int(o.service_min)
            for o in orders.itertuples()}


# Check 1: the sample data has both blanks and overrides, so this tests both paths.
assert orders["service_min"].isna().any() and orders["service_min"].notna().any()
assert DEFAULT_UNLOAD_MIN == 10

# Check 2: with the normal default, blanks get 10 and overrides keep their value.
normal = solve(orders, vehicles, time_limit_seconds=2)
assert unload_by_order(normal) == expected(10), unload_by_order(normal)

# Check 3: change the default; only the blank rows change.
slow = solve(orders, vehicles, time_limit_seconds=2, default_unload_min=20)
assert unload_by_order(slow) == expected(20), unload_by_order(slow)

# Longer stops mean more paid driver time, so the plan must cost more.
assert slow["total_shift_min"] > normal["total_shift_min"]
assert slow["total_cost"] > normal["total_cost"]

# Check 4: an orders file with no service_min column at all uses the default everywhere.
no_column = solve(orders.drop(columns=["service_min"]), vehicles, time_limit_seconds=2)
assert set(unload_by_order(no_column).values()) == {10}

print(f"Unload check OK: default 10 min -> Rp {normal['total_cost']:,}, "
      f"default 20 min -> Rp {slow['total_cost']:,}")
