"""Check that the checks' plans don't depend on how fast the machine is.

Run:  .venv/bin/python tests/check_search_limit.py

The app stops each OR-Tools search after a number of SECONDS, so a slow or
busy machine searches less and can find a different plan. In the checks
(helpers.py sets ROUTEIQ_SEARCH_SOLUTION_RATE=12000) each search stops after a
fixed amount of WORK instead, about what this Mac does in the same time:
12.000 / (number of orders) solutions per second of time limit (a third for
searches that weigh or limit the finish time), or 10 search branches per solution
when no new solutions turn up (a day where skipping is the only plan). The
time limit becomes a safety cap, 100 x longer. A solve that reaches the cap
would depend on machine speed again, so the invariants flag it ([rule 8]).
"""

import helpers  # offline travel times and the checks' search setting (first)

import json
import os
import platform
import shutil
import subprocess
import sys
import time

import routeiq.solver as solver_module
from helpers import Checklist, check_plan, solve
from routeiq.orders import load_orders, load_vehicles

checks = Checklist()
limits = getattr(solver_module, "search_limits", None)
ENV = "ROUTEIQ_SEARCH_SOLUTION_RATE"
orders = load_orders(helpers.DATA / "orders.csv")
vehicles = load_vehicles(helpers.DATA / "vehicles.csv")
big_orders = load_orders(helpers.TESTS_DATA / "scale_orders_80.csv")
big_vans = load_vehicles(helpers.TESTS_DATA / "scale_vehicles_6.csv")


class setting:
    """Temporarily set (or with None, remove) the search setting."""
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        self.old = os.environ.get(ENV)
        if self.value is None:
            os.environ.pop(ENV, None)
        else:
            os.environ[ENV] = str(self.value)

    def __exit__(self, *exc):
        if self.old is None:
            os.environ.pop(ENV, None)
        else:
            os.environ[ENV] = self.old


def routes(result):
    return [[s["order_id"] for s in r["stops"]] for r in result["routes"]]


with checks("1. normal: in the checks, a T-second solve on a day with n orders stops after 12.000 / n x T "
            "solutions or 10 branches per solution, capped at 100 x T seconds"):
    assert os.environ.get(ENV) == "12000", os.environ.get(ENV)
    assert limits is not None, "routeiq.solver has no search_limits()"
    assert limits(5, 80) == (750, 7_500, 500), limits(5, 80)
    assert limits(3, 11) == (3_272, 32_720, 300), limits(3, 11)
    assert limits(1, 0) == (12_000, 120_000, 100), limits(1, 0)  # no orders: counted as one

with checks("1b. normal: the sample's best plan (Rp 506.893) with a 1 s search"):
    best = solve(orders, vehicles, time_limit_seconds=1, maybe_lighter_pct=0)
    assert best["total_cost"] == 506_893, best["total_cost"]

with checks("1c. normal: searches that weigh or limit the finish time (1.5 to 17x slower per solution) "
            "get a third"):
    assert limits(5, 80, finish_weighted=True) == (250, 2_500, 500), limits(5, 80, finish_weighted=True)
    assert limits(2, 11, finish_weighted=True) == (727, 7_270, 200), limits(2, 11, finish_weighted=True)

with checks("2. normal: the app (setting unset or 0) keeps its time limit"):
    for value in (None, "0"):
        with setting(value):
            assert limits(5, 80) == (None, None, 5), (value, limits(5, 80))
            t0 = time.time()
            app = solve(orders, vehicles, time_limit_seconds=1, maybe_lighter_pct=0)
            seconds = time.time() - t0
        assert app["search"]["limit"] == "time", app["search"]
        assert 0.9 <= seconds <= 10, seconds  # stops at its 1 s limit (10: room for a slow machine)

with checks("3. normal: the 80-order day gives exactly the same plan twice"):
    first = solve(big_orders, big_vans, time_limit_seconds=5, maybe_lighter_pct=0)
    second = solve(big_orders, big_vans, time_limit_seconds=5, maybe_lighter_pct=0)
    assert first["search"] == {"limit": "work", "solution_rate": 12_000, "solves": 1, "time_capped": 0}, \
        first["search"]
    assert (routes(first), first["total_cost"]) == (routes(second), second["total_cost"])

with checks("4. failure: a run slowed down on purpose (macOS background priority) gives the same plan"):
    if platform.system() != "Darwin" or not shutil.which("taskpolicy"):
        print("        (skipped: needs macOS taskpolicy)")
    else:
        code = ("import sys; sys.path.insert(0, 'tests'); import helpers, json; "
                "from routeiq.orders import load_orders, load_vehicles; from routeiq.solver import solve; "
                "r = solve(load_orders(helpers.TESTS_DATA / 'scale_orders_80.csv'), "
                "load_vehicles(helpers.TESTS_DATA / 'scale_vehicles_6.csv'), time_limit_seconds=5, "
                "maybe_lighter_pct=0); "
                "print(json.dumps([[[s['order_id'] for s in x['stops']] for x in r['routes']], r['total_cost']]))")
        t0 = time.time()
        out = subprocess.run(["taskpolicy", "-b", sys.executable, "-c", code], cwd=helpers.ROOT,
                             capture_output=True, text=True)
        slow_seconds = time.time() - t0
        assert out.returncode == 0, out.stderr[-500:]
        slow_routes, slow_cost = json.loads(out.stdout.strip().splitlines()[-1])
        assert (slow_routes, slow_cost) == (routes(first), first["total_cost"]), (slow_cost, first["total_cost"])

with checks("5. invariants: a solve that stops at the time cap is flagged by [rule 8]"):
    with setting(10**12):  # far more solutions than a 1 s solve can find before its 10 s cap
        capped = solver_module.solve(orders, vehicles, time_limit_seconds=1, maybe_lighter_pct=0)
    assert capped["search"]["time_capped"] == 1, capped["search"]
    try:
        check_plan(capped, orders, vehicles)
    except AssertionError as exc:
        assert "[rule 8]" in str(exc), exc
    else:
        raise AssertionError("check_plan did not flag a solve that stopped at the time cap")

with checks("6. normal: every solve is counted (fastest: two passes, balanced: its own and its references)"):
    fast = solve(orders, vehicles, time_limit_seconds=1, objective="fastest", maybe_lighter_pct=0)
    assert fast["search"]["solves"] == 2, fast["search"]
    bal = solve(orders, vehicles, time_limit_seconds=1, objective="balanced", maybe_lighter_pct=0)
    assert bal["search"]["solves"] == 1 + 1 + 2, bal["search"]  # balanced + lowest cost + fastest's 2

with checks("7. integration: the CLI inherits the setting and prints the same plan twice"):
    runs = [subprocess.run([sys.executable, "solve.py", "--orders", "data/orders_flexible.csv", "--time-limit", "2",
                            "--date", "2026-11-25"], cwd=helpers.ROOT, capture_output=True, text=True)
            for _ in range(2)]
    assert all(r.returncode == 0 for r in runs), runs[0].stderr[-500:]
    assert runs[0].stdout == runs[1].stdout

with checks("8. edge: a day where skipping is the only plan stops on the branch limit and isn't flagged"):
    # Kelapa Gading and back can't be done in 15 min, so the only plan skips it.
    # Such a search finds no new solutions; it is stopped by its work (branches).
    far = orders[orders["order_id"] == "O08"]
    only_skip = solve(far, vehicles.assign(max_hours=0.25), time_limit_seconds=5, maybe_lighter_pct=0)
    assert [x["order_id"] for x in only_skip["skipped"]] == ["O08"], only_skip["skipped"]
    assert only_skip["search"]["time_capped"] == 0, only_skip["search"]

checks.finish(lambda: f"Search limit check OK: 80 orders give the same plan (Rp {first['total_cost']:,}) twice "
                      f"and when slowed down; the app keeps its time limit; a capped solve is flagged")
