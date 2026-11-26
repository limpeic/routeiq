"""Boundary and edge cases: the smallest days, and limits hit exactly.

Run:  .venv/bin/python tests/check_boundaries.py

Boundary: 0 orders, 1 order, load exactly at capacity, arrival exactly at the
plan-by time, work exactly at max hours. Each limit is also tried one step
past it, where the order must be skipped with the right reason.
Edge: two orders at the identical address go on the same van, back to back,
with no driving between them.

To make "exactly" exact, some orders sit at the van's own loading point
(Blok M kitchen): the drive there takes 0 seconds, so every time is known to
the second.
"""

import helpers  # offline travel times (first, before anything else)

import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd

from helpers import solve
from routeiq.orders import load_orders, load_vehicles
from routeiq.solver import hhmm_to_seconds

orders = load_orders(helpers.DATA / "orders.csv")
vehicles = load_vehicles(helpers.DATA / "vehicles.csv")
van1 = vehicles.iloc[[0]]
KITCHEN = (float(van1.iloc[0]["start_lat"]), float(van1.iloc[0]["start_lng"]))
SEVEN = hhmm_to_seconds("07:00")


def at_kitchen(order_id="K1", **columns):
    """One order at the kitchen itself, with any columns changed."""
    row = orders.iloc[[0]].assign(order_id=order_id, customer="Kitchen pickup", lat=KITCHEN[0],
                                  lng=KITCHEN[1], tw_start=None, tw_end=None, service_min=None)
    return row.assign(**columns)


def delivered(result):
    return [s["order_id"] for r in result["routes"] for s in r["stops"]]


# ---- Boundary: how many orders ---------------------------------------------
# 0 orders: a valid plan where nothing moves and nothing costs anything.
none = solve(orders.iloc[0:0], vehicles, time_limit_seconds=1)
assert none["ok"] and not any(r["used"] for r in none["routes"]), none
assert none["total_cost"] == 0 and none["total_km"] == 0 and none["skipped"] == [] == none["not_planned"]
# The CLI says so plainly, with a header-only file.
with tempfile.TemporaryDirectory() as tmp:
    header_only = Path(tmp) / "orders.csv"
    header_only.write_text((helpers.DATA / "orders.csv").read_text().splitlines()[0] + "\n")
    out = subprocess.run([sys.executable, "solve.py", "--no-traffic", "--orders", str(header_only)],
                         cwd=helpers.ROOT, capture_output=True, text=True, check=True).stdout
assert "No orders to plan today." in out and "TOTAL: 0.0 km" in out, out

# 1 order: delivered by exactly one van.
one = solve(orders[orders["order_id"] == "O05"], vehicles, time_limit_seconds=1)
assert delivered(one) == ["O05"] and sum(r["used"] for r in one["routes"]) == 1, one["routes"]

# ---- Boundary: load exactly at capacity ------------------------------------
# Van 1 holds 40. Five any-time orders of 8 boxes = 40 exactly: all fit.
five = orders[orders["order_id"].isin(["O01", "O02", "O03", "O04", "O05"])].assign(
    quantity=8, tw_start=None, tw_end=None)
full = solve(five, van1, time_limit_seconds=2)
assert full["skipped"] == [] and full["routes"][0]["load"] == 40 == int(van1.iloc[0]["capacity"])
# One box more (41): exactly one order can't come, and the reason is capacity.
over = solve(five.assign(quantity=[9, 8, 8, 8, 8]), van1, time_limit_seconds=2)
assert len(over["skipped"]) == 1 and over["skipped"][0]["reason"] == "capacity", over["skipped"]
assert over["routes"][0]["load"] <= 40

# ---- Boundary: arrival exactly at the plan-by time --------------------------
# Window until 07:15, buffer 15 min: plan by 07:00. The van can't leave before
# 07:00 and the drive is 0 s, so it must arrive at exactly 07:00.
exact = solve(at_kitchen(tw_end="07:15"), van1, time_limit_seconds=1)
stop = exact["routes"][0]["stops"][0]
assert exact["skipped"] == [] and stop["latest"] == "07:00" and stop["arrival_s"] == SEVEN, stop
# One minute tighter (until 07:14, plan by 06:59): impossible, so skipped.
late = solve(at_kitchen(tw_end="07:14"), van1, time_limit_seconds=1)
assert [(s["order_id"], s["reason"]) for s in late["skipped"]] == [("K1", "time window")], late["skipped"]

# ---- Boundary: work exactly at max hours ------------------------------------
# A van that starts AND ends at the kitchen, one 30 min stop at the kitchen:
# its working time is exactly 30 min. max 0.5 h fits; 0.49 h does not.
home = van1.assign(end_lat=KITCHEN[0], end_lng=KITCHEN[1])
job = at_kitchen(service_min=30)
fits = solve(job, home.assign(max_hours=0.5), time_limit_seconds=1)
assert fits["skipped"] == [] and fits["routes"][0]["shift_min"] == 30, fits["routes"][0]["shift_min"]
too_long = solve(job, home.assign(max_hours=0.49), time_limit_seconds=1)
assert [(s["order_id"], s["reason"]) for s in too_long["skipped"]] == [("K1", "max hours")], too_long["skipped"]

# ---- Edge: two orders at the identical address -----------------------------
# A second order at Grand Indonesia (O01's exact coordinates), any time. On a
# day with room in the vans and loose windows, both go on the same van, one
# right after the other, with 0 min driving between them.
twin = orders[orders["order_id"] == "O01"].assign(order_id="O01B", tw_start=None, tw_end=None,
                                                    quantity=2, contact_name="Second tenant")
light_day = pd.concat([orders[orders["order_id"].isin(["O01", "O02", "O05", "O09"])], twin],
                      ignore_index=True)
same = solve(light_day, vehicles, time_limit_seconds=2)
route = next(r for r in same["routes"] if "O01" in [s["order_id"] for s in r["stops"]])
ids = [s["order_id"] for s in route["stops"]]
assert "O01B" in ids, (ids, [[s["order_id"] for s in r["stops"]] for r in same["routes"]])
first, second = sorted([ids.index("O01"), ids.index("O01B")])
assert second == first + 1, f"not back to back: {ids}"
assert route["stops"][second]["drive_min"] == 0, route["stops"][second]
gap = route["stops"][second]["arrival_s"] - route["stops"][first]["arrival_s"]
assert gap == route["stops"][first]["unload_min"] * 60 + route["stops"][second]["wait_min"] * 60, gap
# On the full sample day the twin can't join O01's van: Van 2 is full (35/35)
# and Van 1 reaches Taman Suropati (O07) exactly at its 09:45 plan-by time, so
# a 10 min stop in between would make it late. The plan is still valid (the
# invariants check it), with the two Grand Indonesia orders on different vans.
busy = solve(pd.concat([orders, twin], ignore_index=True), vehicles, time_limit_seconds=3)
vans_of = {s["order_id"]: r["name"] for r in busy["routes"] for s in r["stops"]}
assert busy["skipped"] == [] and vans_of["O01"] != vans_of["O01B"], vans_of

print(f"Boundaries check OK: 0 and 1 orders; load 40/40 fits, 41 skips one (capacity); arrival exactly "
      f"at plan-by 07:00, 07:14 skipped; exactly 30 min at max 0.5 h, 0.49 h skipped; same-address orders "
      f"{ids[first]} -> {ids[second]} back to back, 0 min drive")
