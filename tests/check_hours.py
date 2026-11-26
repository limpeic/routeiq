"""Check driver max working hours per vehicle (max_hours in vehicles.csv).

Run:  .venv/bin/python tests/check_hours.py
"""

import helpers  # offline travel times (first, before anything else)
from pathlib import Path

import pandas as pd

from routeiq.orders import load_orders
from routeiq.solver import max_work_seconds, solve
from helpers import solve  # the real solve(), plus the invariants on every plan

DATA = Path(__file__).resolve().parent.parent / "data"
orders = load_orders(DATA / "orders.csv")
vehicles = pd.read_csv(DATA / "vehicles.csv")

# Check 1: reading the setting. Blank or missing means no limit.
assert max_work_seconds({"vehicle_id": "a", "max_hours": 8}) == 8 * 3600
assert max_work_seconds({"vehicle_id": "b", "max_hours": 7.5}) == 7.5 * 3600
assert max_work_seconds({"vehicle_id": "c", "max_hours": float("nan")}) is None
assert max_work_seconds({"vehicle_id": "d"}) is None
try:
    max_work_seconds({"vehicle_id": "e", "max_hours": 0})
    raise AssertionError("max_hours 0 should be rejected")
except ValueError:
    pass

# Check 2: the sample data has one limited van and one blank, and the plan
# delivers everything while keeping each limited van within its hours.
assert vehicles["max_hours"].isna().any() and vehicles["max_hours"].notna().any()
result = solve(orders, vehicles, time_limit_seconds=2)
assert result["skipped"] == []
for r in result["routes"]:
    if r["max_hours"]:
        assert r["shift_min"] <= r["max_hours"] * 60, r

# Check 3: the limit really binds. One van, two orders far apart in time:
#   O07 must be served by 09:45 (window ends 10:00, minus the buffer)
#   O11 can't be served before 12:00
# So doing both takes well over 2 hours. With no limit the van does both and
# waits in between; with max 2 hours it can only do one.
two = orders[orders["order_id"].isin(["O07", "O11"])]
# A van that may leave late (hourly_flexible), so waiting is not what breaks the limit.
one_van = vehicles.iloc[[1]].assign(pay_mode=None)

unlimited = solve(two, one_van.assign(max_hours=None), time_limit_seconds=1)
assert unlimited["skipped"] == [], unlimited["skipped"]
assert unlimited["routes"][0]["shift_min"] > 120

limited = solve(two, one_van.assign(max_hours=2), time_limit_seconds=1)
assert len(limited["skipped"]) == 1, limited["skipped"]
assert limited["skipped"][0]["reason"] == "max hours", limited["skipped"][0]
assert limited["routes"][0]["shift_min"] <= 120, limited["routes"][0]

# Check 4: an order whose round trip alone is longer than the limit is skipped
# with reason "max hours". Kelapa Gading and back can't be done in 15 minutes.
far = orders[orders["order_id"] == "O08"]
tiny = solve(far, vehicles.assign(max_hours=0.25), time_limit_seconds=1)
assert [s["order_id"] for s in tiny["skipped"]] == ["O08"]
assert tiny["skipped"][0]["reason"] == "max hours", tiny["skipped"][0]

print(f"Hours check OK: both orders in {unlimited['routes'][0]['shift_min']:.0f} min with no limit; "
      f"with max 2 h, skipped {limited['skipped'][0]['order_id']} "
      f"({limited['skipped'][0]['reason']}: {limited['skipped'][0]['detail']})")
