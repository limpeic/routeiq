"""Check optional time windows: a blank window means any time in the van's working hours.

Run:  .venv/bin/python tests/check_windows.py
"""

import helpers  # offline travel times (first, before anything else)
from pathlib import Path

import pandas as pd

from routeiq.orders import load_orders
from routeiq.solver import hhmm_to_seconds, order_window, solve
from helpers import solve  # the real solve(), plus the invariants on every plan

DATA = Path(__file__).resolve().parent.parent / "data"
orders = load_orders(DATA / "orders.csv")
vehicles = pd.read_csv(DATA / "vehicles.csv")


def stop_of(result, order_id):
    for r in result["routes"]:
        for s in r["stops"]:
            if s["order_id"] == order_id:
                return s
    return None


# Check 1: order_window() reads blank sides as open, and labels them clearly.
assert order_window({"order_id": "a", "tw_start": "08:00", "tw_end": "11:00"}) == (28800, 39600, "08:00-11:00")
assert order_window({"order_id": "b", "tw_start": None, "tw_end": None})[2] == "any time"
assert order_window({"order_id": "c", "tw_start": "14:00", "tw_end": None})[2] == "from 14:00"
assert order_window({"order_id": "d", "tw_start": None, "tw_end": "11:00"})[2] == "until 11:00"
try:
    order_window({"order_id": "e", "tw_start": "12:00", "tw_end": "09:00"})
    raise AssertionError("a backwards window should be rejected")
except ValueError:
    pass

# Check 2: the sample data has blank windows (O05, O10) and they get delivered.
blank_ids = list(orders.loc[orders["tw_start"].isna() & orders["tw_end"].isna(), "order_id"])
assert blank_ids, "sample data should include some blank windows"
result = solve(orders, vehicles, time_limit_seconds=2)
assert result["skipped"] == []
for oid in blank_ids:
    assert stop_of(result, oid)["window"] == "any time"

# Check 3: a blank window follows the shift. Move both shifts to the afternoon
# (13:00-17:00). A blank-window order is still delivered, after 13:00.
# The same order with a morning window (08:00-10:00) can't be, so it is skipped.
afternoon = vehicles.assign(shift_start="13:00", shift_end="17:00")
one_open = orders[orders["order_id"] == "O05"]
r = solve(one_open, afternoon, time_limit_seconds=1)
s = stop_of(r, "O05")
assert s is not None and hhmm_to_seconds(s["arrival"]) >= hhmm_to_seconds("13:00"), s

one_morning = one_open.assign(tw_start="08:00", tw_end="10:00")
r = solve(one_morning, afternoon, time_limit_seconds=1)
assert [x["order_id"] for x in r["skipped"]] == ["O05"]
assert r["skipped"][0]["reason"] == "time window"

# Check 4: a half-blank window ("from 15:00") is respected.
from_three = one_open.assign(tw_start="15:00")
r = solve(from_three, vehicles, time_limit_seconds=1)
s = stop_of(r, "O05")
assert s["window"] == "from 15:00" and hhmm_to_seconds(s["arrival"]) >= hhmm_to_seconds("15:00"), s

print(f"Window check OK: blank windows {blank_ids} delivered, "
      f"afternoon shift arrival {stop_of(solve(one_open, afternoon, time_limit_seconds=1), 'O05')['arrival']}")
