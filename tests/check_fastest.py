"""Check the fastest objective, planned in two passes.

Run:  .venv/bin/python tests/check_fastest.py

Pass 1 finds the earliest the last van can be back. Pass 2 finds the cheapest
plan that is back by then. Before this, one pass with a huge finish-time
weight made the search slow: at 5 s on the flexible demo it came back at
09:35 for Rp 534.086 while balanced found 09:34 for Rp 525.363.
"""

import helpers  # offline travel times (first, before anything else)

import datetime
import subprocess
import sys
import os
import time

from helpers import Checklist, solve
from routeiq.orders import load_orders, load_vehicles
from routeiq.traffic import TrafficTable

DATA = helpers.DATA
orders = load_orders(DATA / "orders.csv")
vehicles = load_vehicles(DATA / "vehicles.csv")
flexible = load_orders(DATA / "orders_flexible.csv")          # every window 08:00-16:00
any_time = orders.assign(tw_start=None, tw_end=None)
LIMIT = 5                                                     # the CLI default
# The flexible demo's plans are the same at 1, 2 and 5 s (the checks stop each
# search after a fixed amount of work, see helpers.py), so 2 s keeps twice the
# work they need and saves about 5 minutes per run.
FLEX_LIMIT = 2
checks = Checklist()


def plan(day, objective, limit=LIMIT, **kw):
    return solve(day, vehicles, time_limit_seconds=limit, objective=objective, maybe_lighter_pct=0, **kw)


def flex(objective, **kw):
    return plan(flexible, objective, limit=FLEX_LIMIT, **kw)


t0 = time.time()
fast = flex("fastest")
fast_seconds = time.time() - t0
others = {"cost": flex("cost"), "distance": flex("distance")}
others.update({f"balanced {w}": flex("balanced", balance=w) for w in (10, 50, 90)})

with checks("1. normal: on the flexible demo, fastest is back no later than any other objective"):
    later = {k: r["last_return"] for k, r in others.items() if r["finish_min"] < fast["finish_min"] - 1 / 60}
    assert not later, f"fastest back {fast['last_return']}, but earlier: {later}"

with checks("2. normal: no plan back at the same time is cheaper than fastest"):
    for day_name, day in (("flexible", flexible), ("any time", any_time)):
        f = fast if day_name == "flexible" else plan(day, "fastest")
        b = others["balanced 50"] if day_name == "flexible" else plan(day, "balanced", balance=50)
        if abs(b["finish_min"] - f["finish_min"]) < 0.5:
            assert f["total_cost"] <= b["total_cost"], (day_name, f["total_cost"], b["total_cost"])

with checks("3. edge: pass 2 keeps pass 1's finish and costs no more"):
    p = fast["fastest"]
    assert p["used_pass"] in (1, 2), p
    assert fast["finish_min"] <= p["first_pass_finish_min"] + 1 / 60, (fast["finish_min"], p)
    assert fast["total_cost"] <= p["first_pass_cost"], (fast["total_cost"], p)

with checks("4. integration: fastest never drops an order to finish earlier"):
    full = orders.assign(quantity=[20 if o == "O01" else q for o, q in zip(orders["order_id"], orders["quantity"])])
    assert len(plan(full, "fastest")["skipped"]) <= len(plan(full, "cost")["skipped"])

with checks("5. boundary: 0 orders and 1 order"):
    none = plan(orders.iloc[0:0], "fastest")
    assert none["ok"] and none["total_cost"] == 0 and none["fastest"]["used_pass"] in (1, 2)
    one = plan(orders[orders["order_id"] == "O05"], "fastest")
    assert one["skipped"] == [] and sum(r["used"] for r in one["routes"]) == 1

with checks("6. regression: the sample is still back 12:10 for Rp 506.893"):
    sample = plan(orders, "fastest")
    assert (sample["last_return"], sample["total_cost"]) == ("12:10", 506_893), (
        sample["last_return"], sample["total_cost"])

with checks("7. integration: with weekday traffic, valid and back no later than lowest cost"):
    traffic = TrafficTable.from_csv(DATA / "traffic.csv", datetime.date(2026, 11, 25))
    tf, tc = flex("fastest", traffic=traffic), flex("cost", traffic=traffic)
    assert tf["warnings"] == [] and tf["finish_min"] <= tc["finish_min"], (tf["last_return"], tc["last_return"])

with checks("8. regression: balanced at 100 is the same plan as fastest"):
    b100 = flex("balanced", balance=100)
    assert (b100["last_return"], b100["total_cost"]) == (fast["last_return"], fast["total_cost"]), (
        b100["last_return"], b100["total_cost"], fast["last_return"], fast["total_cost"])

with checks("9. boundary: in the app, two passes finish within 2 x the time limit plus overhead"):
    # The app's time limits (the checks otherwise stop each search after a
    # fixed amount of work, see helpers.py), so time a run with them.
    os.environ["ROUTEIQ_SEARCH_SOLUTION_RATE"] = "0"
    try:
        t0 = time.time()
        plan(flexible, "fastest")
        app_seconds = time.time() - t0
    finally:
        os.environ["ROUTEIQ_SEARCH_SOLUTION_RATE"] = "12000"
    assert app_seconds <= 2 * LIMIT + 5, app_seconds

with checks("10. normal: the CLI says what each pass found"):
    out = subprocess.run([sys.executable, "solve.py", "--no-traffic", "--objective", "fastest",
                          "--time-limit", str(FLEX_LIMIT), "--orders", str(DATA / "orders_flexible.csv")],
                         cwd=helpers.ROOT, capture_output=True, text=True, check=True).stdout
    line = next((x for x in out.splitlines() if x.startswith("Fastest:")), None)
    assert line and "pass 1" in line and "pass 2" in line, out.splitlines()[:6]

checks.finish(lambda: f"Fastest check OK: flexible demo back {fast['last_return']} for Rp {fast['total_cost']:,} "
              f"in {fast_seconds:.0f}s (pass 1: back {fast['fastest']['first_pass_finish_min']:.0f} min "
              f"after 07:00, Rp {fast['fastest']['first_pass_cost']:,})")
