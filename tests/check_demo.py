"""Check the labels demo: data/orders_labels.csv and data/vehicles_labels.csv.

Run:  .venv/bin/python tests/check_demo.py

A day made to show every label at once, in the browser or the CLI:
    .venv/bin/python solve.py --orders data/orders_labels.csv --vehicles data/vehicles_labels.csv --date 2026-11-25
It is the sample with weekday traffic, changed so that: Van 1 (hourly_fixed)
leaves at 07:00 and waits at Gandaria City; Plaza Senayan's window 09:00-09:10
leaves only 10 min of buffer; Mall Kelapa Gading until 10:35 is AT RISK; an
early Kelapa Gading order (O12, by 08:15) is skipped but MAYBE; a flexible
20-box order (O13) is dropped because the vans are full; Pondok Indah Mall
(O05) is not planned today; and Kelapa Gading's phone lost its leading 0 (an
input warning). The frontend checks use the same day (make_ui_fixtures.py).
"""

import helpers  # offline travel times (first, before anything else)

import datetime
import subprocess
import sys

from helpers import Checklist, solve
from routeiq.orders import load_orders, load_vehicles
from routeiq.traffic import TrafficTable

checks = Checklist()
ORDERS, VANS = helpers.DATA / "orders_labels.csv", helpers.DATA / "vehicles_labels.csv"
DATE = datetime.date(2026, 11, 25)   # a Wednesday: weekday traffic

with checks("1. normal: the demo day has every label"):
    orders, vans = load_orders(ORDERS), load_vehicles(VANS)
    plan = solve(orders, vans, time_limit_seconds=5, traffic=TrafficTable.from_csv(helpers.DATA / "traffic.csv", DATE))
    stops = {s["order_id"]: s for r in plan["routes"] for s in r["stops"]}
    skipped = {s["order_id"]: s for s in plan["skipped"]}
    assert round(stops["O09"]["wait_min"]) == 41, stops["O09"]["wait_min"]
    assert stops["O02"]["buffer_note"] == "buffer only 10 min (planned 15)", stops["O02"]["buffer_note"]
    assert stops["O08"]["at_risk_late_min"] == 2, stops["O08"]["at_risk_late_min"]
    assert skipped["O12"]["maybe"] is True, skipped.get("O12")
    assert skipped["O13"]["priority"] == "flexible" and skipped["O13"]["reason"] == "capacity", skipped.get("O13")
    assert set(skipped) == {"O12", "O13"}, set(skipped)
    assert [o["order_id"] for o in plan["not_planned"]] == ["O05"], plan["not_planned"]

with checks("2. normal: Kelapa Gading's phone gives an input warning"):
    warnings = orders.attrs.get("warnings", [])
    assert len(warnings) == 1 and "81200000108 looks like it lost its leading 0" in warnings[0], warnings

with checks("3. integration: the CLI prints every label"):
    out = subprocess.run([sys.executable, "solve.py", "--orders", str(ORDERS), "--vehicles", str(VANS),
                          "--date", DATE.isoformat()], cwd=helpers.ROOT, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr[-500:]
    for text in ("INPUT WARNINGS", "wait", "buffer only 10 min (planned 15)", "AT RISK", "MAYBE",
                 "flexible order", "NOT PLANNED TODAY"):
        assert text in out.stdout, (text, out.stdout[-1500:])

checks.finish(lambda: "Demo check OK: wait, reduced buffer, AT RISK, MAYBE, flexible, not planned and an input "
                      "warning, in solve() and the CLI")
