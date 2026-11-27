"""Check the reduced-buffer note: stops with less than the full safety buffer.

Run:  .venv/bin/python tests/check_buffer_left.py

The solver plans every arrival at least the safety buffer (15 min) before the
window ends. Two things can leave a stop with less:
  - a window shorter than the buffer (09:00-09:10 leaves at most 10 min);
  - with traffic, the kept round's real drive times can differ from the ones
    it was planned with, so a stop can arrive inside the buffer (still within
    its window, so no rule is broken).
Such stops get "buffer only N min (planned 15)" in the result and the CLI.
"""

import helpers  # offline travel times (first, before anything else)

import datetime
import subprocess
import sys
import tempfile
from pathlib import Path

import routeiq.solver as solver_module
from helpers import Checklist, solve
from routeiq.orders import load_orders, load_vehicles
from routeiq.solver import DAY_SECONDS, hhmm_to_seconds
from routeiq.traffic import TrafficTable

checks = Checklist()
note = getattr(solver_module, "buffer_left", None)
orders = load_orders(helpers.DATA / "orders.csv")
vehicles = load_vehicles(helpers.DATA / "vehicles.csv")


def t(hhmm):
    return hhmm_to_seconds(hhmm)


with checks("1. normal: buffer_left() gives whole minutes left and a note when below the setting"):
    assert note is not None, "routeiq.solver has no buffer_left()"
    assert note(t("09:52"), t("10:00"), 15) == (8, "buffer only 8 min (planned 15)")
    assert note(t("09:30"), t("10:00"), 15) == (30, None)

with checks("2. boundary: exactly the full buffer has no note; one second less has"):
    assert note(t("09:45"), t("10:00"), 15) == (15, None)
    assert note(t("09:45") + 1, t("10:00"), 15) == (14, "buffer only 14 min (planned 15)")
    assert note(t("10:00"), t("10:00"), 15) == (0, "buffer only 0 min (planned 15)")

with checks("3. edge: no window end, or buffer setting 0: no note"):
    assert note(t("09:52"), DAY_SECONDS, 15) == (None, None)
    assert note(t("09:59"), t("10:00"), 0) == (1, None)

short = orders.copy()
short.loc[short["order_id"] == "O01", ["tw_start", "tw_end"]] = ["09:00", "09:10"]

with checks("4. normal: a window shorter than the buffer (09:00-09:10) gets the note in the result"):
    plan = solve(short, vehicles, time_limit_seconds=2, traffic=None)
    stop = next(s for r in plan["routes"] for s in r["stops"] if s["order_id"] == "O01")
    assert (stop["arrival"], stop["buffer_min"], stop["buffer_note"]) == \
           ("09:00", 10, "buffer only 10 min (planned 15)"), stop

with checks("5. normal: the sample's stops keep the full buffer, so no notes"):
    plain = solve(orders, vehicles, time_limit_seconds=2)
    stops = [s for r in plain["routes"] for s in r["stops"]]
    assert all(s["buffer_note"] is None for s in stops), [s["buffer_note"] for s in stops]
    assert all(s["buffer_min"] is None or s["buffer_min"] >= 15 for s in stops)
    no_end = [s["order_id"] for s in stops if s["window_end"] is None]
    assert no_end and all(s["buffer_min"] is None for s in stops if s["window_end"] is None), no_end

with checks("6. edge: safety buffer 0 means no notes, even on the short window"):
    zero = solve(short, vehicles, time_limit_seconds=2, safety_buffer_min=0)
    assert all(s["buffer_note"] is None for r in zero["routes"] for s in r["stops"])

with checks("7. integration: 80 orders with traffic: a note exactly where less than 15 min is left"):
    big = solve(load_orders(helpers.TESTS_DATA / "scale_orders_80.csv"),
                load_vehicles(helpers.TESTS_DATA / "scale_vehicles_6.csv"), time_limit_seconds=5,
                traffic=TrafficTable.from_csv(helpers.DATA / "traffic.csv", datetime.date(2026, 11, 25)),
                maybe_lighter_pct=0)
    for s in (s for r in big["routes"] for s in r["stops"]):
        if s["window_end"] is None:
            assert s["buffer_note"] is None, s
            continue
        left = t(s["window_end"]) - s["arrival_s"]
        expected = f"buffer only {left // 60} min (planned 15)" if left < 15 * 60 else None
        assert s["buffer_note"] == expected, (s["order_id"], s["arrival_s"], s["window_end"], s["buffer_note"])
    reduced = [s["order_id"] for r in big["routes"] for s in r["stops"] if s["buffer_note"]]

with checks("8. normal: the CLI prints the note under the stop"):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "orders_short.csv"
        short.to_csv(path, index=False)
        out = subprocess.run([sys.executable, "solve.py", "--orders", str(path), "--no-traffic",
                              "--time-limit", "2"], cwd=helpers.ROOT, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr[-500:]
    lines = out.stdout.splitlines()
    at = next(i for i, line in enumerate(lines) if "09:00" in line and "window 09:00-09:10" in line)
    assert any("buffer only 10 min (planned 15)" in line for line in lines[at:at + 6]), lines[at:at + 6]

checks.finish(lambda: f"Buffer note check OK: short window 09:00-09:10 -> 'buffer only 10 min (planned 15)'; "
                      f"80 orders with traffic: {len(reduced)} stops with a reduced buffer {reduced}")
