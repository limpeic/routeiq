"""Check the optimization objectives.

Run:  .venv/bin/python tests/check_objectives.py

Whatever the objective, the report always shows real cost (Rp), time and
distance. Objectives: "cost" (lowest cost, the default), "distance" (shortest
total km, the same for every van), "fastest" (the last van back as early as
possible, then lowest cost) and "balanced" (a 0-100 slider between the two:
a mix of % above the best cost and % above the best finish).
"""

import helpers  # offline travel times (first, before anything else)
import subprocess
import sys
from pathlib import Path

import pandas as pd

import routeiq.solver as solver_module
from routeiq.orders import load_orders
from routeiq.solver import (DISTANCE_FINISH_PER_S, DISTANCE_POINTS_PER_KM, DISTANCE_WAIT_PER_S,
                            OBJECTIVES, hhmm_to_seconds, solve)
from helpers import solve  # the real solve(), plus the invariants on every plan

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
orders = load_orders(DATA / "orders.csv")
vehicles = pd.read_csv(DATA / "vehicles.csv")


def used(result):
    return [(r["name"], [s["order_id"] for s in r["stops"]]) for r in result["routes"] if r["used"]]


# Check 1: cost is the default, and a wrong name is rejected.
assert OBJECTIVES == ("cost", "distance", "fastest", "balanced")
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

# Check 7: fastest on the sample. Cilandak's window opens at 12:00, so no
# plan can bring the last van back before about 12:10. Every plan ties on
# that, and the tie goes to lowest cost: the same plan as lowest cost.
fast = solve(orders, vehicles, time_limit_seconds=3, objective="fastest")
assert fast["objective"] == "fastest" and fast["skipped"] == []
assert fast["last_return"] == cost["last_return"] == "12:10", (fast["last_return"], cost["last_return"])
assert fast["total_cost"] == cost["total_cost"], (fast["total_cost"], cost["total_cost"])
assert abs(fast["finish_min"] - 310) < 1, fast["finish_min"]  # 07:00 -> 12:10 (exact seconds, not rounded)

# Check 8: without the late window starts (Kemang 11:00, Cilandak 12:00),
# fastest brings the last van back much earlier than lowest cost, and pays
# more for it.
early = orders.assign(tw_start=[None if o in ("O06", "O11") else t
                                for o, t in zip(orders["order_id"], orders["tw_start"])])
e_cost = solve(early, vehicles, time_limit_seconds=3)
e_fast = solve(early, vehicles, time_limit_seconds=3, objective="fastest")
gain = e_cost["finish_min"] - e_fast["finish_min"]
assert gain >= 30, (e_cost["last_return"], e_fast["last_return"])
assert e_fast["total_cost"] > e_cost["total_cost"], (e_fast["total_cost"], e_cost["total_cost"])
assert e_fast["skipped"] == [] and e_cost["skipped"] == []

# Check 9: an unused van doesn't count as "the last van". Van 2 works an
# afternoon shift (13:00-20:00); one any-time order goes on Van 1 in the
# morning. If unused vans counted, the last return would be 13:00 or later.
afternoon = vehicles.assign(shift_start=["07:00", "13:00"], shift_end=["17:00", "20:00"])
r = solve(orders[orders["order_id"] == "O05"], afternoon, time_limit_seconds=1, objective="fastest")
assert used(r) == [("Van 1 (petrol)", ["O05"])], used(r)
assert hhmm_to_seconds(r["last_return"]) < hhmm_to_seconds("10:00"), r["last_return"]

# Check 10: balanced, on the same "no late windows" day. Slider 0 is the
# lowest-cost plan, 100 the fastest plan, and the slider in between never
# does worse on BOTH counts: moving right, cost goes up (or stays) and the
# last van gets back earlier (or the same).
sweep = {w: solve(early, vehicles, time_limit_seconds=3, objective="balanced", balance=w)
         for w in (0, 10, 50, 100)}
assert sweep[0]["total_cost"] == e_cost["total_cost"] and sweep[0]["last_return"] == e_cost["last_return"]
assert sweep[100]["last_return"] == e_fast["last_return"] and sweep[100]["total_cost"] == e_fast["total_cost"]
for a, b in [(0, 10), (10, 50), (50, 100)]:
    assert sweep[b]["total_cost"] >= sweep[a]["total_cost"], (a, b)
    assert sweep[b]["finish_min"] <= sweep[a]["finish_min"] + 0.5, (a, b)
# Slider 10 finds a plan in between: a little dearer, a lot earlier.
mid = sweep[10]["balanced"]
assert 0 < mid["cost_pct_above_best"] < 4 and 0 < mid["finish_pct_above_best"] < 30, mid

# Check 11: the % are measured against the right bests, and finish is a
# DURATION from the first shift start (07:00), not a clock time.
b = sweep[50]["balanced"]
assert b["best_cost"] == e_cost["total_cost"] and abs(b["best_finish_min"] - e_fast["finish_min"]) < 0.01, b
r50 = sweep[50]
assert abs(b["cost_pct_above_best"] - 100 * (r50["total_cost"] - b["best_cost"]) / b["best_cost"]) < 0.01
assert abs(b["finish_pct_above_best"] - 100 * (r50["finish_min"] - b["best_finish_min"]) / b["best_finish_min"]) < 0.01
assert abs(r50["finish_min"] - (hhmm_to_seconds(r50["last_return"]) - hhmm_to_seconds("07:00")) / 60) < 1
# At 50, 1% above the best cost weighs the same as 1% above the best finish:
# points per second of finish = best cost (points) / best finish (seconds).
ref = {"slider": 50, "best_cost_rp": 500_000, "best_finish_s": 5 * 3600}
assert solver_module.balanced_points_per_s(ref) == round(500_000 * 100 / (5 * 3600))
assert solver_module.balanced_points_per_s({**ref, "slider": 75}) == round(3 * 500_000 * 100 / (5 * 3600))
assert solver_module.balanced_points_per_s({**ref, "slider": 0}) == 0
for bad in (-1, 101, 50.5, "50"):
    try:
        solve(early, vehicles, objective="balanced", balance=bad)
        raise AssertionError(f"should be rejected: {bad!r}")
    except ValueError as exc:
        assert "balance must be" in str(exc)

# Check 12: reuse. Given earlier lowest-cost and fastest results, balanced
# does not solve either again, and gives the same plan as working them out
# itself. Count solve() calls and OSRM matrix fetches to prove it.
calls = {"solve": [], "matrix": 0}
real_solve, real_matrix = solver_module.solve, solver_module.get_travel_matrix


def counting_solve(*args, **kw):
    calls["solve"].append(kw.get("objective", "cost"))
    return real_solve(*args, **kw)


def counting_matrix(locations):
    calls["matrix"] += 1
    return real_matrix(locations)


solver_module.solve, solver_module.get_travel_matrix = counting_solve, counting_matrix
try:
    reused = real_solve(early, vehicles, time_limit_seconds=3, objective="balanced", balance=10,
                        references={"cost": e_cost, "fastest": e_fast})
    assert calls == {"solve": [], "matrix": 1}, calls  # no extra solves, one OSRM call
    calls["solve"], calls["matrix"] = [], 0
    own = real_solve(early, vehicles, time_limit_seconds=3, objective="balanced", balance=10)
    # Without references: one lowest-cost and one fastest solve, still one OSRM call.
    assert sorted(calls["solve"]) == ["cost", "fastest"] and calls["matrix"] == 1, calls
finally:
    solver_module.solve, solver_module.get_travel_matrix = real_solve, real_matrix
helpers.check_plan(reused, early, vehicles)  # real_solve skips the wrapper, so check here
helpers.check_plan(own, early, vehicles)
assert reused["balanced"]["reused"] == ["cost", "fastest"] and own["balanced"]["reused"] == []
assert (reused["total_cost"], reused["last_return"]) == (own["total_cost"], own["last_return"])
# A reference for the wrong objective is refused.
try:
    solve(early, vehicles, objective="balanced", references={"cost": e_fast, "fastest": e_fast})
    raise AssertionError("should be rejected")
except ValueError as exc:
    assert "references['cost']" in str(exc)

# Check 13: the demo file data/orders_flexible.csv is the sample with every
# window widened to 08:00-16:00 (so the four objectives give different plans).
# Nothing else may drift. Each objective wins on its own measure there.
flex_demo = load_orders(DATA / "orders_flexible.csv")
assert (flex_demo["tw_start"] == "08:00").all() and (flex_demo["tw_end"] == "16:00").all()
assert flex_demo.drop(columns=["tw_start", "tw_end"]).equals(orders.drop(columns=["tw_start", "tw_end"]))
demo = {obj: solve(flex_demo, vehicles, time_limit_seconds=3, objective=obj) for obj in OBJECTIVES}
assert demo["cost"]["total_cost"] == min(d["total_cost"] for d in demo.values())
assert demo["distance"]["total_km"] == min(d["total_km"] for d in demo.values())
assert demo["fastest"]["finish_min"] < demo["cost"]["finish_min"] - 20
assert demo["distance"]["total_km"] < demo["cost"]["total_km"] - 10

# Check 14: the CLI takes --objective and says which one it used.
out = subprocess.run([sys.executable, "solve.py", "--no-traffic", "--time-limit", "2",
                      "--objective", "distance"],
                     cwd=ROOT, capture_output=True, text=True, check=True).stdout
assert out.splitlines()[0] == "Objective: shortest distance", out.splitlines()[0]
out = subprocess.run([sys.executable, "solve.py", "--no-traffic", "--time-limit", "2"],
                     cwd=ROOT, capture_output=True, text=True, check=True).stdout
assert out.splitlines()[0] == "Objective: lowest cost", out.splitlines()[0]
out = subprocess.run([sys.executable, "solve.py", "--no-traffic", "--time-limit", "2",
                      "--objective", "balanced", "--balance", "30"],
                     cwd=ROOT, capture_output=True, text=True, check=True).stdout
assert out.splitlines()[0] == "Objective: balanced 30 (0 = lowest cost, 100 = fastest)", out.splitlines()[:2]
assert "vs lowest cost (Rp 506.893)" in out.splitlines()[1] and "vs fastest" in out.splitlines()[1], out

print(f"Objectives check OK: lowest cost {cost['total_km']:.1f} km Rp {cost['total_cost']:,}; "
      f"shortest distance {dist['total_km']:.1f} km Rp {dist['total_cost']:,}; "
      f"O11 alone: cost -> petrol van, distance -> EV; no late windows: fastest back "
      f"{e_fast['last_return']} (Rp {e_fast['total_cost']:,}) vs {e_cost['last_return']} (Rp {e_cost['total_cost']:,}); "
      f"balanced 10 back {sweep[10]['last_return']} (Rp {sweep[10]['total_cost']:,}); references reused")
