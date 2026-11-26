"""Integration: many features together on one day, in code and through the CLI.

Run:  .venv/bin/python tests/check_integration.py

One combined Wednesday: weekday traffic, Van 2 on daily pay, the 15 min
safety buffer, Central Park Mall marked include = no, Kemang Village and
Pondok Indah Mall marked flexible, and Grand Indonesia grown to 28 boxes so
the vans can't fit everything. Then the same files with one van removed from
vehicles.csv: still a valid plan.
"""

import helpers  # offline travel times (first, before anything else)

import datetime
import subprocess
import sys
import tempfile
from pathlib import Path

from helpers import solve
from routeiq.orders import load_orders, load_vehicles
from routeiq.solver import hhmm_to_seconds, pay_mode
from routeiq.traffic import TrafficTable

orders = load_orders(helpers.DATA / "orders.csv")
vehicles = load_vehicles(helpers.DATA / "vehicles.csv")
WEDNESDAY = datetime.date(2026, 11, 25)
traffic = TrafficTable.from_csv(helpers.DATA / "traffic.csv", WEDNESDAY)

day = orders.assign(
    include=["no" if o == "O10" else "" for o in orders["order_id"]],
    priority=["flexible" if o in ("O05", "O06") else "" for o in orders["order_id"]],
    quantity=[28 if o == "O01" else q for o, q in zip(orders["order_id"], orders["quantity"])])
planned_boxes = day.loc[day["order_id"] != "O10", "quantity"].sum()
assert planned_boxes > vehicles["capacity"].sum()  # 77 boxes for 75 spaces (O10's 7 don't count)

r = solve(day, vehicles, time_limit_seconds=3, traffic=traffic)   # + the shared invariants

# include = no: listed separately, not skipped, not on a van.
assert [x["order_id"] for x in r["not_planned"]] == ["O10"], r["not_planned"]
# Too full: only flexible orders are dropped, never a must order.
assert r["skipped"], "something has to be dropped"
assert all(s["priority"] == "flexible" for s in r["skipped"]), r["skipped"]
assert all(s["reason"] == "capacity" for s in r["skipped"]), r["skipped"]
# Traffic: weekday factors, applied to the drives.
assert r["traffic"]["enabled"] and r["traffic"]["day_type"] == "weekday" and r["warnings"] == []
assert all(s["traffic_factor"] > 1 for x in r["routes"] for s in x["stops"])
# Buffer: every stop with a window end is planned 15 min before it.
ends = dict(zip(orders["order_id"], orders["tw_end"]))
for x in r["routes"]:
    for s in x["stops"]:
        if isinstance(ends[s["order_id"]], str):
            assert hhmm_to_seconds(s["latest"]) == hhmm_to_seconds(ends[s["order_id"]]) - 15 * 60, s
# Daily pay: Van 2 costs its day rate plus km, whatever its hours.
van2, v2 = r["routes"][1], vehicles.iloc[1]
assert pay_mode(v2) == "daily" and van2["used"]
assert abs(van2["cost"] - (van2["km"] * v2["cost_per_km"] + v2["driver_cost_per_day"])) <= 1, van2["cost"]

# The same day through the CLI, from files.
with tempfile.TemporaryDirectory() as tmp:
    orders_file, one_van_file = Path(tmp) / "orders.csv", Path(tmp) / "vehicles.csv"
    day.to_csv(orders_file, index=False)

    def cli(vehicles_file):
        return subprocess.run([sys.executable, "solve.py", "--time-limit", "3", "--date", str(WEDNESDAY),
                               "--orders", str(orders_file), "--vehicles", str(vehicles_file)],
                              cwd=helpers.ROOT, capture_output=True, text=True, check=True).stdout

    out = cli(helpers.DATA / "vehicles.csv")
    assert "Traffic: Wed 25 Nov 2026 (weekday)" in out, out
    assert "NOT PLANNED TODAY (1), include = no:" in out and "O10  Central Park Mall" in out
    assert "flexible order: dropped before any must order" in out
    assert "paid per day" in out and "Safety buffer: arrive at least 15 min" in out

    # Remove a van from vehicles.csv (each one in turn): still a valid plan.
    # One van can't carry everything, so must orders get skipped too, each
    # with a reason, and the invariants still hold.
    for keep in (0, 1):
        one_van = vehicles.iloc[[keep]]
        alone = solve(day, one_van, time_limit_seconds=3, traffic=traffic)
        assert alone["ok"] and len(alone["routes"]) == 1 and alone["routes"][0]["used"]
        assert alone["skipped"] and all(s["reason"] for s in alone["skipped"])
        assert alone["routes"][0]["load"] <= int(one_van.iloc[0]["capacity"])
        one_van.to_csv(one_van_file, index=False)
        out = cli(one_van_file)
        assert out.count("=" * 72) >= 2 and "SKIPPED ORDERS" in out and vehicles.iloc[1 - keep]["name"] not in out

print(f"Integration check OK: traffic + daily pay + buffer + include=no + flexible on one day: "
      f"{sum(len(x['stops']) for x in r['routes'])} delivered, flexible {[s['order_id'] for s in r['skipped']]} "
      f"dropped, O10 not planned, Rp {r['total_cost']:,}; one van removed: still valid")
