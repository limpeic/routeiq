"""Shared setup for every check. Import it first: `import helpers`.

Travel times: the checks run OFFLINE from a saved travel matrix
(tests/data/travel_matrix.json), so they need no internet and always see the
same numbers. To add trips for new places (a new check, new sample data):
    ROUTEIQ_TRAVEL_MODE=record .venv/bin/python tests/run_all.py
To test against the live OSRM server instead:
    ROUTEIQ_TRAVEL_MODE=osrm .venv/bin/python tests/check_travel.py
"""

import atexit
import os
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"                       # the sample data
TESTS_DATA = ROOT / "tests" / "data"       # data made for the checks only

# setdefault: a mode set on the command line wins. Subprocesses (the CLI
# checks) inherit these, so they run offline too.
os.environ.setdefault("ROUTEIQ_TRAVEL_MODE", "replay")
os.environ.setdefault("ROUTEIQ_TRAVEL_CACHE", str(ROOT / "tests" / "data" / "travel_matrix.json"))
# Each OR-Tools search stops after a fixed amount of work (about what this Mac
# does in the time limit) instead of a number of seconds, so plans are the
# same on a fast, slow, busy or sleeping machine (see routeiq/settings.py).
# The app is unchanged.
os.environ.setdefault("ROUTEIQ_SEARCH_SOLUTION_RATE", "12000")
# Plans the API saves go to a throwaway database, never the app's own
# data/routeiq.db. A new, empty one for every check (always set, not
# setdefault: run_all.py imports this file too, and one database shared by
# the whole run let one check's saved plans change another check's answers).
# Removed when the check ends; a server the check starts inherits it.
_DB_DIR = tempfile.TemporaryDirectory(prefix="routeiq-checks-")
os.environ["ROUTEIQ_DB_PATH"] = str(Path(_DB_DIR.name) / "plans.db")


# ---- Invariants: rules EVERY plan must keep ---------------------------------
# Checks import solve from here instead of routeiq.solver:
#     from helpers import solve
# It is the real solve(), followed by check_plan() on every successful plan,
# so every check also tests these rules on every plan it makes.

import pandas as pd  # noqa: E402  (after the environment setup above)

from routeiq.orders import included  # noqa: E402
from routeiq.solver import order_window, pay_mode  # noqa: E402
from routeiq.solver import solve as _real_solve  # noqa: E402

PLANS_CHECKED = 0  # how many plans check_plan() has passed in this run


@atexit.register
def _report_plans_checked():
    # Printed last; run_all.py shows it next to each check's result.
    if PLANS_CHECKED:
        print(f"Invariants OK on {PLANS_CHECKED} plans")


def _seconds(text):
    hours, minutes = str(text).strip().split(":")
    return int(hours) * 3600 + int(minutes) * 60


def check_plan(result, orders, vehicles):
    """Assert the rules every plan must keep. Returns the result unchanged.

    1. Every order is reported exactly once: delivered (on exactly one van),
       skipped (with a reason), or not planned (include = no). Nothing extra,
       nothing lost.
    2. No van carries more than its capacity; its load is its stops' boxes.
    3. Every stop is served inside its REAL window (not just the buffered one).
    4. Every used van leaves and gets back within its shift; hourly_fixed vans
       leave exactly at shift start.
    5. Every van with max_hours works no longer than that.
    6. Times run forwards: each stop starts after the previous stop's
       unloading plus the drive; waits are never negative.
    7. Unused vans have no stops, no km and no cost; totals add up.
    8. With a work limit (the checks), no search stopped at its time cap
       instead: that plan would depend on how fast the machine is.
    Each failure message starts with its rule, e.g. "[rule 3]".
    """
    global PLANS_CHECKED
    assert result["ok"], f"[rule 0] not a plan: {result}"
    order_rows = {str(o["order_id"]): o for o in orders.to_dict("records")}
    van_rows = vehicles.to_dict("records")

    # 1. Each order exactly once.
    delivered = [s["order_id"] for r in result["routes"] for s in r["stops"]]
    skipped = [s["order_id"] for s in result["skipped"]]
    not_planned = [s["order_id"] for s in result["not_planned"]]
    reported = delivered + skipped + not_planned
    assert sorted(reported) == sorted(order_rows), (
        f"[rule 1] orders reported {sorted(reported)} != orders given {sorted(order_rows)}")
    excluded = {i for i, o in order_rows.items() if not included(o)}
    assert set(not_planned) == excluded, f"[rule 1] not planned {not_planned}, include = no {excluded}"
    assert all(s["reason"] for s in result["skipped"]), f"[rule 1] skipped with no reason: {result['skipped']}"

    assert len(result["routes"]) == len(van_rows), "[rule 7] one route per van"
    for r, v in zip(result["routes"], van_rows):
        name = r["name"]
        if not r["used"]:
            assert r["stops"] == [] and r["km"] == 0 and r["cost"] == 0, f"[rule 7] unused {name}: {r}"
            continue
        # 2. Capacity.
        load = sum(int(order_rows[s["order_id"]]["quantity"]) for s in r["stops"])
        assert r["load"] == load, f"[rule 2] {name}: load {r['load']} but its stops hold {load}"
        assert load <= int(v["capacity"]), f"[rule 2] {name}: {load} boxes, capacity {v['capacity']}"

        # 3. Real windows.
        for s in r["stops"]:
            start, end, _ = order_window(order_rows[s["order_id"]])
            assert start <= s["arrival_s"] <= end, (
                f"[rule 3] {name}: {s['order_id']} served at {s['arrival_s']} s, window {s['window']}")

        # 4. Shift.
        shift_start, shift_end = _seconds(v["shift_start"]), _seconds(v["shift_end"])
        assert shift_start <= r["depart_s"] <= r["return_s"] <= shift_end, (
            f"[rule 4] {name}: works {r['depart_s']}-{r['return_s']} s, "
            f"shift {v['shift_start']}-{v['shift_end']}")
        if pay_mode(v) == "hourly_fixed":
            assert r["depart_s"] == shift_start, f"[rule 4] {name}: hourly_fixed leaves {r['depart']}"

        # 5. Max hours.
        if not pd.isna(v.get("max_hours")):
            assert r["return_s"] - r["depart_s"] <= float(v["max_hours"]) * 3600 + 1e-6, (
                f"[rule 5] {name}: works {(r['return_s'] - r['depart_s']) / 3600:.2f} h, max {v['max_hours']}")

        # 6. Times run forwards (1 s allowance for rounding the drive).
        t = r["depart_s"]
        for s in r["stops"]:
            reached = t + s["drive_min"] * 60
            assert s["wait_min"] >= 0, f"[rule 6] {name}: negative wait at {s['order_id']}"
            assert s["arrival_s"] >= reached - 1, (
                f"[rule 6] {name}: {s['order_id']} starts at {s['arrival_s']} s, before it can be reached ({reached})")
            assert abs(s["arrival_s"] - reached - s["wait_min"] * 60) <= 1, (
                f"[rule 6] {name}: {s['order_id']} arrival, drive and wait don't add up")
            t = s["arrival_s"] + s["unload_min"] * 60
        assert r["return_s"] >= t - 1, f"[rule 6] {name}: back at {r['return_s']} s, before the last stop is done"

    # 7. Totals add up.
    assert result["total_cost"] == sum(r["cost"] for r in result["routes"]), "[rule 7] total cost"
    assert abs(result["total_km"] - sum(r["km"] for r in result["routes"])) < 1e-6, "[rule 7] total km"

    # 8. Plans that don't depend on machine speed.
    search = result["search"]
    assert search["limit"] != "work" or search["time_capped"] == 0, (
        f"[rule 8] {search['time_capped']} of {search['solves']} searches stopped at the time cap before "
        f"finishing their work, so this plan depends on machine speed")
    PLANS_CHECKED += 1
    return result


def solve(orders, vehicles, *args, **kwargs):
    """routeiq.solver.solve(), then check_plan() on the result if it is a plan."""
    result = _real_solve(orders, vehicles, *args, **kwargs)
    if result["ok"]:
        check_plan(result, orders, vehicles)
    return result


# ---- Checklist: run every scenario, then report them all ---------------------
# For tests-first work: a plain assert stops at the first failure, so you only
# ever see one. With a Checklist, each scenario runs in its own block and the
# end of the run lists every scenario as PASS or FAIL:
#     checks = Checklist()
#     with checks("1. fastest finishes first"):
#         assert ...
#     checks.finish("Fastest check OK: ...")

import contextlib  # noqa: E402
import sys  # noqa: E402


class Checklist:
    def __init__(self):
        self.results = []

    @contextlib.contextmanager
    def __call__(self, name):
        try:
            yield
        except Exception as exc:  # an assert or an error: record it, carry on
            self.results.append((name, f"{type(exc).__name__}: {exc}"[:400]))
        else:
            self.results.append((name, None))

    def finish(self, summary):
        failed = [(name, why) for name, why in self.results if why]
        for name, why in self.results:
            print(f"  {'FAIL' if why else 'PASS'}  {name}")
            if why:
                print(f"        {why}")
        if failed:
            sys.exit(f"{len(failed)} of {len(self.results)} scenarios FAILED")
        # A function (lambda) is only called now, once everything passed, so it
        # may use values that a failing scenario would not have.
        print(summary() if callable(summary) else summary)


# ---- Shared tools for the API, frontend and browser checks -------------------

import json  # noqa: E402
import socket  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402


def records(table):
    """A pandas table as the JSON rows a browser would send (blanks become null)."""
    return json.loads(table.to_json(orient="records"))


class FakeResponse:
    """A stand-in for a requests.Response, for checks that replace requests.get."""

    def __init__(self, status=200, body=None, text=""):
        self.status_code, self._body, self.text = status, body, text

    def json(self):
        if self._body is None:
            raise ValueError("not JSON")
        return self._body


@contextlib.contextmanager
def start_server(env=None, wait_s=20):
    """Run a real uvicorn server on a free port; gives its base URL, and stops it after.

    with start_server() as base:
        requests.get(f"{base}/api/health")
    """
    import requests
    with socket.socket() as s:            # port 0: the system picks a free one
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "routeiq.api:app", "--port", str(port)],
                              cwd=ROOT, env={**os.environ, **(env or {})},
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + wait_s
        while True:
            try:
                if requests.get(f"{base}/api/health", timeout=1).ok:
                    break
            except requests.ConnectionError:
                pass
            if server.poll() is not None or time.monotonic() > deadline:
                raise AssertionError(f"server did not start: {server.stderr.read().decode()[-300:]}")
            time.sleep(0.2)
        yield base
    finally:
        server.terminate()
        server.wait(timeout=10)
