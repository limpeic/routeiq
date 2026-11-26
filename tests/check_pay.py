"""Check driver pay modes and the internal waiting / finish-early costs.

Run:  .venv/bin/python tests/check_pay.py

Pay modes: hourly_flexible and daily may leave any time after shift start;
hourly_fixed leaves at shift start. All modes get a small internal cost for
waiting and for finishing late; neither is ever in the reported cost.
"""

import helpers  # offline travel times (first, before anything else)
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd

from routeiq.orders import load_orders
from routeiq.solver import hhmm_to_seconds, pay_mode, solve, steering_cost_rp
from helpers import solve  # the real solve(), plus the invariants on every plan

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
orders = load_orders(DATA / "orders.csv")
vehicles = pd.read_csv(DATA / "vehicles.csv")

# Check 1: reading the setting.
assert pay_mode({"vehicle_id": "a"}) == "hourly_flexible"                       # column missing
assert pay_mode({"vehicle_id": "b", "pay_mode": float("nan")}) == "hourly_flexible"  # blank
assert pay_mode({"vehicle_id": "c", "pay_mode": " Hourly_Fixed "}) == "hourly_fixed"
assert pay_mode({"vehicle_id": "d", "pay_mode": "daily", "driver_cost_per_day": 300000}) == "daily"
for bad in [{"vehicle_id": "e", "pay_mode": "weekly"},
            {"vehicle_id": "f", "pay_mode": "daily", "driver_cost_per_day": float("nan")}]:
    try:
        pay_mode(bad)
        raise AssertionError(f"should be rejected: {bad}")
    except ValueError:
        pass
assert list(vehicles["pay_mode"].fillna("")) == ["", "daily"]  # sample covers blank and daily

# One van (Van 2's settings), one order whose window opens late: Kemang
# Village, 11:00-15:00. Shift starts 07:00.
van = vehicles.iloc[[1]].assign(max_hours=None, fixed_cost=0)
kemang = orders[orders["order_id"] == "O06"]
RATE, DAY_RATE, PER_KM = 40000, 320000, 900


def plan(mode, which=kemang):
    vans = van.assign(pay_mode=mode)
    r = solve(which, vans, time_limit_seconds=1)
    assert r["ok"] and r["skipped"] == [], r
    # The objective is exactly reported cost + internal steering costs, so the
    # steering costs never leak into what is reported. (1 Rp/min of rounding.)
    steering = sum(steering_cost_rp(x, v) for x, v in zip(r["routes"], vans.to_dict("records")))
    assert abs(r["solver_objective"] / 100 - r["total_cost"] - steering) <= r["total_shift_min"] + 1, (
        mode, r["solver_objective"], r["total_cost"], steering)
    return r["routes"][0]


# Check 2: hourly_flexible leaves late enough not to wait, and (finish-early
# tie-breaker) arrives as the window OPENS, not at the last possible moment.
flex = plan(None)
assert flex["stops"][0]["arrival"] == "11:00" and flex["stops"][0]["wait_min"] < 1, flex["stops"][0]
assert abs(flex["cost"] - (flex["km"] * PER_KM + flex["shift_min"] / 60 * RATE)) <= 1

# Check 3: hourly_fixed leaves at shift start, waits, and pays for the wait.
fixed = plan("hourly_fixed")
assert fixed["depart"] == "07:00", fixed["depart"]
assert fixed["stops"][0]["wait_min"] > 200, fixed["stops"][0]  # arrives ~07:10, waits until 11:00
# Departure is 07:00, so shift_min is exact time from shift start.
assert abs(fixed["cost"] - (fixed["km"] * PER_KM + fixed["shift_min"] / 60 * RATE)) <= 1
assert fixed["cost"] > flex["cost"] + 3 * RATE

# Check 4: daily is no longer forced to leave at 07:00. Like flexible, it
# leaves late enough not to wait and arrives as the window opens. Its cost is
# the day rate + km, whatever the hours.
daily = plan("daily")
assert hhmm_to_seconds(daily["depart"]) > hhmm_to_seconds("10:00"), daily["depart"]
assert daily["stops"][0]["arrival"] == "11:00" and daily["stops"][0]["wait_min"] < 1
assert abs(daily["cost"] - (daily["km"] * PER_KM + DAY_RATE)) <= 1, daily["cost"]
daily_long = plan("daily", orders[orders["order_id"].isin(["O07", "O11"])])  # 08:00-10:00 and 12:00-16:00
assert daily_long["shift_min"] > daily["shift_min"] + 60
assert abs((daily_long["cost"] - daily_long["km"] * PER_KM) - DAY_RATE) <= 1

# Check 5: Lim's example. A daily van with Pacific Place (08:30-10:30) and
# Central Park (any time) must not leave at 07:00 and sit at Pacific Place
# until 08:30. Whatever it does (leave later, or Central Park first), there
# should be no long wait anywhere.
ex = plan("daily", orders[orders["order_id"].isin(["O03", "O10"])])
assert all(s["wait_min"] < 5 for s in ex["stops"]), [(s["order_id"], s["wait_min"]) for s in ex["stops"]]

# Check 6: finishing early, in every mode. Pondok Indah (any time) plus
# Cilandak (from 12:00): do Pondok Indah first and be at Cilandak right at
# 12:00, rather than doing Cilandak first and finishing later.
for mode in (None, "hourly_fixed", "daily"):
    r = plan(mode, orders[orders["order_id"].isin(["O05", "O11"])])
    assert [s["order_id"] for s in r["stops"]] == ["O05", "O11"], (mode, r["stops"])
    assert r["stops"][1]["arrival"] == "12:00", (mode, r["stops"][1])

# Check 7: the CLI prints waiting time on a stop where the van arrives early.
with tempfile.TemporaryDirectory() as tmp:
    kemang.to_csv(Path(tmp) / "orders.csv", index=False)
    van.assign(pay_mode="hourly_fixed").to_csv(Path(tmp) / "vehicles.csv", index=False)
    out = subprocess.run([sys.executable, "solve.py", "--no-traffic", "--time-limit", "1",
                          "--orders", str(Path(tmp) / "orders.csv"),
                          "--vehicles", str(Path(tmp) / "vehicles.csv")],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
wait_line = [line.strip() for line in out.splitlines() if "wait" in line]
assert len(wait_line) == 1 and wait_line[0].endswith("(window opens 11:00)"), out
assert f"wait {fixed['stops'][0]['wait_min']:.0f} min" in wait_line[0], wait_line

print(f"Pay check OK: Kemang 11:00-15:00: flexible leaves {flex['depart']} Rp {flex['cost']:,}; "
      f"daily leaves {daily['depart']} Rp {daily['cost']:,}; hourly fixed leaves 07:00 Rp {fixed['cost']:,} "
      f"({wait_line[0]})")
