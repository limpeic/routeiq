"""Check that balanced never delivers fewer orders than lowest cost.

Run:  .venv/bin/python tests/check_balanced.py

On the 80-order day, balanced used to skip 1 order (2 with traffic) that
lowest cost delivered: its search ran out of time before finding a plan that
delivers everything. Fix: balanced starts its search from the lowest-cost
reference plan. Safety net: if balanced still delivers fewer orders, the
lowest-cost plan is kept and the result says so.
"""

import helpers  # offline travel times (first, before anything else)

import datetime
import inspect
import subprocess
import sys
import tempfile
from pathlib import Path

import routeiq.solver as solver_module
from helpers import Checklist, solve
from routeiq.orders import load_orders, load_vehicles
from routeiq.traffic import TrafficTable

big_orders = load_orders(helpers.TESTS_DATA / "scale_orders_80.csv")
big_vans = load_vehicles(helpers.TESTS_DATA / "scale_vehicles_6.csv")
orders = load_orders(helpers.DATA / "orders.csv")
vehicles = load_vehicles(helpers.DATA / "vehicles.csv")
traffic = TrafficTable.from_csv(helpers.DATA / "traffic.csv", datetime.date(2026, 11, 25))
checks = Checklist()


def delivered(result):
    return sum(len(r["stops"]) for r in result["routes"])


# The lowest-cost plans to compare with, passed as references so balanced
# compares against exactly these.
big_cost = solve(big_orders, big_vans, time_limit_seconds=5, objective="cost", maybe_lighter_pct=0)
big_fast = solve(big_orders, big_vans, time_limit_seconds=5, objective="fastest", maybe_lighter_pct=0)

with checks("1. normal: 80 orders, no traffic: balanced delivers as many orders as lowest cost"):
    b = solve(big_orders, big_vans, time_limit_seconds=5, objective="balanced", balance=50,
              references={"cost": big_cost, "fastest": big_fast})
    assert delivered(b) >= delivered(big_cost), (delivered(b), delivered(big_cost), b["skipped"])
    assert b["balanced"]["fallback"] is None, b["balanced"]  # fixed by the start plan, not the safety net

# A stand-in for a bad search: every balanced solve (it has a finish-time
# weight but no finish_by, unlike fastest's pass 2) loses one stop.
real_route_once = solver_module._route_once
signature = inspect.signature(real_route_once)


def losing_one_stop(*args, **kwargs):
    plan = real_route_once(*args, **kwargs)
    call = signature.bind(*args, **kwargs)
    call.apply_defaults()
    is_balanced = call.arguments["makespan_per_s"] > 0 and call.arguments["finish_by"] is None
    if plan is not None and is_balanced:
        for seq in plan["sequences"]:
            if len(seq) > 2:      # a used van: drop its last stop
                del seq[-2]
                break
    return plan


small_cost = solve(orders, vehicles, time_limit_seconds=2, objective="cost", maybe_lighter_pct=0)
small_fast = solve(orders, vehicles, time_limit_seconds=2, objective="fastest", maybe_lighter_pct=0)
refs = {"cost": small_cost, "fastest": small_fast}

with checks("2. failure: if balanced still delivers fewer, keep the lowest-cost plan and say so"):
    solver_module._route_once = losing_one_stop
    try:
        net = solve(orders, vehicles, time_limit_seconds=2, objective="balanced", balance=50,
                    maybe_lighter_pct=0, references=refs)
    finally:
        solver_module._route_once = real_route_once
    assert delivered(net) == delivered(small_cost) == 11, (delivered(net), net["skipped"])
    fallback = net["balanced"]["fallback"]
    assert fallback and "kept the lowest-cost plan" in fallback and "11" in fallback and "10" in fallback, fallback
    assert net["total_cost"] == small_cost["total_cost"], (net["total_cost"], small_cost["total_cost"])

with checks("3. normal: no fallback note when balanced delivers everything"):
    plain = solve(orders, vehicles, time_limit_seconds=2, objective="balanced", balance=50, references=refs)
    assert plain["balanced"]["fallback"] is None, plain["balanced"]

with checks("4. regression: the sample's balanced 50 plan is unchanged (Rp 506.893, back 12:10)"):
    assert (plain["total_cost"], plain["last_return"]) == (506_893, "12:10"), (plain["total_cost"], plain["last_return"])

with checks("5. normal: the CLI shows the fallback note"):
    # The CLI is a separate program, so the stand-in can't reach it; show the
    # note through the same printing code instead.
    sys.path.insert(0, str(helpers.ROOT))
    import solve as cli_module
    assert hasattr(cli_module, "balanced_lines"), "solve.py has no balanced_lines()"
    text = "\n".join(cli_module.balanced_lines(net["balanced"]))
    assert "kept the lowest-cost plan" in text, text

real_retime = solver_module._retime


def breaking_a_rule(plan, *args, **kwargs):
    """Every plan a balanced search found (it has a solver score) breaks a rule.

    The lowest-cost plan re-timed for the safety net has no score (objective
    None), so it is left alone.
    """
    timed, leave_at, problems, overruns = real_retime(plan, *args, **kwargs)
    if plan.get("objective") is not None:
        problems = problems + ["Van 1 (petrol): arrives 11:06 at Test stop, after its window ends (11:00)"]
    return timed, leave_at, problems, overruns


with checks("7. failure: if balanced breaks more rules than lowest cost, keep the lowest-cost plan and say so"):
    solver_module._retime = breaking_a_rule
    try:
        broken = solve(orders, vehicles, time_limit_seconds=2, objective="balanced", balance=50,
                       maybe_lighter_pct=0, references=refs)
    finally:
        solver_module._retime = real_retime
    fallback = broken["balanced"]["fallback"]
    assert fallback and "kept the lowest-cost plan" in fallback and "breaks 1 rule" in fallback \
        and "after its window ends" in fallback, fallback
    assert broken["total_cost"] == small_cost["total_cost"], (broken["total_cost"], small_cost["total_cost"])

with checks("6. integration: 80 orders with traffic: balanced delivers as many as lowest cost"):
    tc = solve(big_orders, big_vans, time_limit_seconds=5, objective="cost", traffic=traffic, maybe_lighter_pct=0)
    tf = solve(big_orders, big_vans, time_limit_seconds=5, objective="fastest", traffic=traffic, maybe_lighter_pct=0)
    tb = solve(big_orders, big_vans, time_limit_seconds=5, objective="balanced", balance=50, traffic=traffic,
               maybe_lighter_pct=0, references={"cost": tc, "fastest": tf})
    assert delivered(tb) >= delivered(tc), (delivered(tb), delivered(tc), tb["skipped"])
    # Delivering as many comes from the start plan, not the safety net. (On a
    # slowed machine, all of balanced's traffic rounds can break a rule; the
    # safety net then keeps the lowest-cost plan, which is allowed here.)
    assert "delivered" not in (tb["balanced"]["fallback"] or ""), tb["balanced"]

checks.finish(lambda: f"Balanced check OK: 80 orders: balanced delivers {delivered(b)} like lowest cost "
                      f"({delivered(big_cost)}); with traffic {delivered(tb)}; safety net keeps the "
                      f"lowest-cost plan when balanced loses an order")
