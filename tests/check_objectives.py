"""Check the optimization objectives.

Run:  .venv/bin/python tests/check_objectives.py

Whatever the objective, the report always shows real cost (Rp), time and
distance. So far: "cost" (lowest cost, the default) and "distance" (shortest
total km, the same for every van).
"""

import subprocess
import sys
from pathlib import Path

import pandas as pd

from routeiq.orders import load_orders
from routeiq.solver import (DISTANCE_FINISH_PER_S, DISTANCE_POINTS_PER_KM, DISTANCE_WAIT_PER_S,
                            OBJECTIVES, hhmm_to_seconds, solve)

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
orders = load_orders(DATA / "orders.csv")
vehicles = pd.read_csv(DATA / "vehicles.csv")


def used(result):
    return [(r["name"], [s["order_id"] for s in r["stops"]]) for r in result["routes"] if r["used"]]


# Check 1: cost is the default, and a wrong name is rejected.
assert OBJECTIVES[:2] == ("cost", "distance")
cost = solve(orders, vehicles, time_limit_seconds=3)
assert cost["objective"] == "cost" and cost["total_cost"] == 506_893, cost["total_cost"]
try:
    solve(orders, vehicles, objective="cheapest")
    raise AssertionError("should be rejected")
except ValueError as exc:
    assert "objective must be one of" in str(exc)

# Check 2: shortest distance drives fewer km than lowest cost, and lowest cost
# is cheaper than shortest distance. Each wins at its own goal.
dist = solve(orders, vehicles, time_limit_seconds=3, objective="distance")
assert dist["objective"] == "distance" and dist["skipped"] == []
assert dist["total_km"] < cost["total_km"] - 5, (dist["total_km"], cost["total_km"])
assert dist["total_cost"] > cost["total_cost"], (dist["total_cost"], cost["total_cost"])

# Check 3: the distance plan still reports real cost, time and distance: each
# van's cost is the real Rp cost of the route it drives (km + driver + fixed).
for r in dist["routes"]:
    assert r["used"] and r["km"] > 0 and r["shift_min"] > 0 and r["drive_min"] > 0
assert dist["total_cost"] == sum(r["cost"] for r in dist["routes"])
assert dist["total_shift_min"] > 0 and dist["total_drive_min"] > 0

# Check 4: in distance mode the solver counts only metres, plus the tiny
# waiting / finish tie-breakers: no Rp per km, no driver pay, no day rate.
# So its score = total metres x 10.000, plus at most the tie-breakers for two
# full shifts (waiting and finish time can't be longer than the shift).
points_for_km = sum(r["km"] for r in dist["routes"]) * DISTANCE_POINTS_PER_KM
extra = dist["solver_objective"] - points_for_km
max_extra = sum(hhmm_to_seconds(v.shift_end) - hhmm_to_seconds(v.shift_start) for v in vehicles.itertuples()) \
    * (DISTANCE_WAIT_PER_S + DISTANCE_FINISH_PER_S)
assert -100 <= extra <= max_extra, (extra, max_extra)  # -100: whole-point rounding per leg
# An hour of waiting is worth only 3,6 m, and an hour of finishing later 0,36 m.
assert DISTANCE_WAIT_PER_S * 3600 / (DISTANCE_POINTS_PER_KM / 1000) == 3.6
assert DISTANCE_FINISH_PER_S * 3600 / (DISTANCE_POINTS_PER_KM / 1000) == 0.36

# Check 5: one order in the south (Cilandak Town Square). Lowest cost sends
# the petrol van (avoids the EV's Rp 320.000 day rate, even though the petrol
# van then drives up to Cempaka Putih). Shortest distance sends the EV, which
# ends right next to it.
one = orders[orders["order_id"] == "O11"]
c1 = solve(one, vehicles, time_limit_seconds=1)
d1 = solve(one, vehicles, time_limit_seconds=1, objective="distance")
assert used(c1) == [("Van 1 (petrol)", ["O11"])], used(c1)
assert used(d1) == [("Van 2 (EV)", ["O11"])], used(d1)
assert d1["total_km"] < c1["total_km"] and d1["total_cost"] > c1["total_cost"]

# Check 6: drop penalties scale in distance points too. Vans too full (O01
# grows to 20 boxes, 76 boxes for 75 spaces): a flexible order is dropped,
# never a must one; and with room for everything, flexible orders all stay.
full = orders.assign(quantity=[20 if o == "O01" else q for o, q in zip(orders["order_id"], orders["quantity"])])
flex = full.assign(priority=["flexible" if o == "O06" else "" for o in full["order_id"]])
r = solve(flex, vehicles, time_limit_seconds=2, objective="distance")
assert [s["order_id"] for s in r["skipped"]] == ["O06"], r["skipped"]
all_flex = solve(orders.assign(priority="flexible"), vehicles, time_limit_seconds=2, objective="distance")
assert all_flex["skipped"] == [], all_flex["skipped"]
assert all_flex["internal"]["flexible_penalty"] > all_flex["solver_objective"]

# Check 7: the CLI takes --objective and says which one it used.
out = subprocess.run([sys.executable, "solve.py", "--no-traffic", "--time-limit", "2",
                      "--objective", "distance"],
                     cwd=ROOT, capture_output=True, text=True, check=True).stdout
assert out.splitlines()[0] == "Objective: shortest distance", out.splitlines()[0]
out = subprocess.run([sys.executable, "solve.py", "--no-traffic", "--time-limit", "2"],
                     cwd=ROOT, capture_output=True, text=True, check=True).stdout
assert out.splitlines()[0] == "Objective: lowest cost", out.splitlines()[0]

print(f"Objectives check OK: lowest cost {cost['total_km']:.1f} km Rp {cost['total_cost']:,}; "
      f"shortest distance {dist['total_km']:.1f} km Rp {dist['total_cost']:,}; "
      f"O11 alone: cost -> petrol van, distance -> EV")
