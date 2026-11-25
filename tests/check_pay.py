"""Check driver pay modes: hourly_flexible, hourly_fixed, daily.

Run:  .venv/bin/python tests/check_pay.py
"""

from pathlib import Path

import pandas as pd

from routeiq.orders import load_orders
from routeiq.settings import DAILY_FINISH_TIEBREAK_RP_PER_HOUR
from routeiq.solver import hhmm_to_seconds, pay_mode, solve
from routeiq.travel import get_travel_matrix

DATA = Path(__file__).resolve().parent.parent / "data"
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
# Village, 11:00-15:00. The three modes should behave differently.
van = vehicles.iloc[[1]].assign(max_hours=None, fixed_cost=0)
kemang = orders[orders["order_id"] == "O06"]
RATE, DAY_RATE, PER_KM = 40000, 320000, 900


def plan(mode, which=kemang):
    r = solve(which, van.assign(pay_mode=mode), time_limit_seconds=1)
    assert r["ok"] and r["skipped"] == [], r
    return r, r["routes"][0]


# Check 2: hourly_flexible leaves late to avoid waiting; paid from departure.
r_flex, flex = plan(None)
assert hhmm_to_seconds(flex["depart"]) > hhmm_to_seconds("10:00"), flex["depart"]
assert abs(flex["cost"] - (flex["km"] * PER_KM + flex["shift_min"] / 60 * RATE)) <= 1

# Check 3: hourly_fixed leaves at shift start, waits, and pays for the wait.
r_fixed, fixed = plan("hourly_fixed")
assert fixed["depart"] == "07:00", fixed["depart"]
# Departure is 07:00, so shift_min is exact time from shift start (the
# printed HH:MM times are rounded to the minute, too rough at Rp 40.000/hour).
hours_from_start = fixed["shift_min"] / 60
assert abs(fixed["cost"] - (fixed["km"] * PER_KM + hours_from_start * RATE)) <= 1
assert fixed["cost"] > flex["cost"] + 3 * RATE  # 4 hours of waiting, roughly, are paid

# Check 4: daily leaves at shift start and pays the flat day rate, whatever
# the hours. The tie-breaker is NOT part of the reported cost.
r_daily, daily = plan("daily")
assert daily["depart"] == "07:00", daily["depart"]
assert abs(daily["cost"] - (daily["km"] * PER_KM + DAY_RATE)) <= 1, daily["cost"]
# Same daily van, an order that opens at 08:00 instead: shorter day, same driver pay.
early = kemang.assign(tw_start="08:00")
_, daily_early = plan("daily", early)
assert daily_early["shift_min"] < daily["shift_min"] - 60
assert abs((daily_early["cost"] - daily_early["km"] * PER_KM) - DAY_RATE) <= 1

# Check 5: the daily tie-breaker is in the solver's objective, and it is
# small: about Rp 100 per hour of the day. The solver works in whole
# hundredths of a rupiah per second, so Rp 100/h (2.78 per second) is rounded
# to 3, which is really Rp 108/h. (Objective is in 1/100 Rp.)
per_second = round(DAILY_FINISH_TIEBREAK_RP_PER_HOUR * 100 / 3600)
tiebreak_rp = r_daily["solver_objective"] / 100 - r_daily["total_cost"]
expected_rp = daily["shift_min"] * 60 * per_second / 100
assert abs(tiebreak_rp - expected_rp) <= 5, (tiebreak_rp, expected_rp)

# Check 6: daily finishes as early as it can. Pondok Indah (any time) and
# Cilandak (from 12:00): do Pondok Indah first, be at Cilandak right at 12:00,
# then go straight to the end point.
two = orders[orders["order_id"].isin(["O05", "O11"])]
_, d2 = plan("daily", two)
assert [s["order_id"] for s in d2["stops"]] == ["O05", "O11"], d2["stops"]
assert d2["stops"][1]["arrival"] == "12:00"
v = van.iloc[0]
cil = orders.set_index("order_id").loc["O11"]
time_m, _ = get_travel_matrix([(cil["lat"], cil["lng"]), (v["end_lat"], v["end_lng"])])
earliest_finish = hhmm_to_seconds("12:00") + 8 * 60 + time_m[0][1]
assert abs(hhmm_to_seconds(d2["return"]) - earliest_finish) <= 60, (d2["return"], earliest_finish)

print(f"Pay check OK: Kemang 11:00-15:00 costs Rp {flex['cost']:,} flexible (leaves {flex['depart']}), "
      f"Rp {fixed['cost']:,} hourly fixed, Rp {daily['cost']:,} daily (both leave 07:00)")
