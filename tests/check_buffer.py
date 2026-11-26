"""Check the safety buffer: planned arrival at least N minutes before a window ends.

Run:  .venv/bin/python tests/check_buffer.py
"""

import helpers  # offline travel times (first, before anything else)
import math
from pathlib import Path

import pandas as pd

from routeiq.orders import load_orders
from routeiq.settings import DEFAULT_SAFETY_BUFFER_MIN
from routeiq.solver import DAY_SECONDS, hhmm_to_seconds, planning_window, seconds_to_hhmm, solve
from helpers import solve  # the real solve(), plus the invariants on every plan
from routeiq.travel import get_travel_matrix

DATA = Path(__file__).resolve().parent.parent / "data"
orders = load_orders(DATA / "orders.csv")
vehicles = pd.read_csv(DATA / "vehicles.csv")
BUF = 15 * 60

# Check 1: planning_window() moves only the end, and only when there is one.
assert DEFAULT_SAFETY_BUFFER_MIN == 15
assert planning_window({"order_id": "a", "tw_start": "08:00", "tw_end": "11:00"}, BUF)[:2] == (
    hhmm_to_seconds("08:00"), hhmm_to_seconds("10:45"))
assert planning_window({"order_id": "b", "tw_start": None, "tw_end": None}, BUF)[1] == DAY_SECONDS
assert planning_window({"order_id": "c", "tw_start": "14:00", "tw_end": None}, BUF)[1] == DAY_SECONDS
assert planning_window({"order_id": "d", "tw_start": None, "tw_end": "11:00"}, BUF)[1] == hhmm_to_seconds("10:45")
# A window shorter than the buffer: plan to arrive right when it opens.
assert planning_window({"order_id": "e", "tw_start": "09:00", "tw_end": "09:10"}, BUF)[:2] == (
    hhmm_to_seconds("09:00"), hhmm_to_seconds("09:00"))
# Buffer 0 changes nothing.
assert planning_window({"order_id": "f", "tw_start": "08:00", "tw_end": "11:00"}, 0)[1] == hhmm_to_seconds("11:00")

# Check 2: on the sample data, every stop with a window end arrives at least
# 15 min before it, and nothing is skipped.
result = solve(orders, vehicles, time_limit_seconds=2)
assert result["skipped"] == []
ends = dict(zip(orders["order_id"], orders["tw_end"]))
for r in result["routes"]:
    for s in r["stops"]:
        if pd.isna(ends[s["order_id"]]):
            assert s["latest"] is None
            continue
        gap = hhmm_to_seconds(ends[s["order_id"]]) - hhmm_to_seconds(s["arrival"])
        assert gap >= BUF, f"{s['order_id']} arrives {s['arrival']}, only {gap // 60} min before window end"

# Check 3: the buffer alone decides a tight order. One order whose window ends
# 10 min after the earliest possible arrival (shift start + driving time):
#   buffer 0  -> delivered
#   buffer 15 -> skipped, reason "time window"
o = orders[orders["order_id"] == "O08"].copy()  # Kelapa Gading, far from the depot
v = vehicles.iloc[0]
time_m, _ = get_travel_matrix([(v["start_lat"], v["start_lng"]), (o.iloc[0]["lat"], o.iloc[0]["lng"])])
earliest = hhmm_to_seconds(v["shift_start"]) + time_m[0][1]
deadline = math.ceil(earliest / 60) * 60 + 10 * 60  # round up to a whole minute, then +10 min
tight = o.assign(tw_start=None, tw_end=seconds_to_hhmm(deadline))

no_buffer = solve(tight, vehicles, time_limit_seconds=1, safety_buffer_min=0)
assert no_buffer["skipped"] == [], no_buffer["skipped"]

with_buffer = solve(tight, vehicles, time_limit_seconds=1, safety_buffer_min=15)
assert [s["order_id"] for s in with_buffer["skipped"]] == ["O08"]
assert with_buffer["skipped"][0]["reason"] == "time window"
assert "safety buffer" in with_buffer["skipped"][0]["detail"]

print(f"Buffer check OK: all sample stops >= 15 min early; "
      f"window until {seconds_to_hhmm(deadline)} delivered with no buffer, skipped with 15 min "
      f"({with_buffer['skipped'][0]['detail']})")
