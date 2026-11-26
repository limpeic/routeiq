"""Check the delivery confidence labels (AT RISK and MAYBE).

Run:  .venv/bin/python tests/check_confidence.py

AT RISK: the final plan, driven again with traffic 25% worse, would miss a
window. MAYBE: a skipped order would fit if traffic were 25% lighter. Both
only add labels; the plan itself never changes.

Setup: one van that leaves at 07:00 (hourly_fixed), one far-away order (Mall
Kelapa Gading), no traffic table and no safety buffer, so every time can be
worked out by hand from the OSRM drive time.
"""

import helpers  # offline travel times (first, before anything else)
import math
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd

from routeiq.orders import load_orders
from routeiq.settings import AT_RISK_TRAFFIC_WORSE_PCT, MAYBE_TRAFFIC_LIGHTER_PCT
from routeiq.solver import hhmm_to_seconds, seconds_to_hhmm, solve
from helpers import solve  # the real solve(), plus the invariants on every plan
from routeiq.travel import get_travel_matrix

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
orders = load_orders(DATA / "orders.csv")
vehicles = pd.read_csv(DATA / "vehicles.csv")

van = vehicles.iloc[[0]].assign(pay_mode="hourly_fixed", max_hours=None)
o08 = orders[orders["order_id"] == "O08"]
time_m, _ = get_travel_matrix([(van.iloc[0]["start_lat"], van.iloc[0]["start_lng"]),
                               (o08.iloc[0]["lat"], o08.iloc[0]["lng"])])
DRIVE = time_m[0][1]                        # seconds, plain OSRM
LEAVE = hhmm_to_seconds("07:00")
earliest = LEAVE + round(DRIVE)             # earliest possible arrival today
assert DRIVE > 20 * 60, DRIVE               # long enough that 25% is several minutes


def until(seconds):
    """The order with its window replaced by "until HH:MM" (minute rounded down)."""
    return o08.assign(tw_start=None, tw_end=seconds_to_hhmm(seconds // 60 * 60))


def run(which, **kw):
    return solve(which, van, time_limit_seconds=1, safety_buffer_min=0, **kw)


# Check 1: the settings.
assert AT_RISK_TRAFFIC_WORSE_PCT == 25 and MAYBE_TRAFFIC_LIGHTER_PCT == 25

# Check 2: AT RISK. The window ends 3 min after the earliest arrival: on time
# today, but 25% worse traffic adds about DRIVE/4 and makes it late.
tight = until(earliest + 3 * 60 + 59)       # +59 s so rounding down still leaves >= 3 min
r = run(tight)
assert r["skipped"] == [], r["skipped"]
stop = r["routes"][0]["stops"][0]
deadline = hhmm_to_seconds(stop["window_end"])
expected_late = math.ceil((LEAVE + round(DRIVE * 1.25) - deadline) / 60)
assert expected_late >= 1, expected_late
assert stop["at_risk_late_min"] == expected_late, (stop["at_risk_late_min"], expected_late)
# The label never changes the plan: same arrival and cost with it turned off.
off = run(tight, at_risk_worse_pct=0)
assert off["routes"][0]["stops"][0]["at_risk_late_min"] is None
assert off["routes"][0]["stops"][0]["arrival"] == stop["arrival"] and off["total_cost"] == r["total_cost"]

# Check 3: a stop with plenty of slack is not at risk; neither is one with no
# window end. (Windows ending an hour after the earliest arrival, and blank.)
relaxed = run(until(earliest + 60 * 60))
assert relaxed["routes"][0]["stops"][0]["at_risk_late_min"] is None
open_end = run(o08.assign(tw_start=None, tw_end=None))
assert open_end["routes"][0]["stops"][0]["at_risk_late_min"] is None

# Check 4: both stops of a route are checked, with the delay carried on. Add
# Kemang Village (O06), served after Kelapa Gading, with a window ending 1 min
# after its planned arrival: the van leaves Kelapa Gading late and its own
# leg is slower too, so Kemang is flagged as well.
both = pd.concat([tight, orders[orders["order_id"] == "O06"].assign(tw_start=None)])
plan = run(both.assign(tw_end=[tight.iloc[0]["tw_end"], "23:59"]))
order_of_stops = [s["order_id"] for s in plan["routes"][0]["stops"]]
assert order_of_stops == ["O08", "O06"], order_of_stops
kemang_arrival = hhmm_to_seconds(plan["routes"][0]["stops"][1]["arrival"])
chained = run(both.assign(tw_end=[tight.iloc[0]["tw_end"], seconds_to_hhmm(kemang_arrival + 60)]))
flags = {s["order_id"]: s["at_risk_late_min"] for s in chained["routes"][0]["stops"]}
assert flags["O08"] is not None and flags["O06"] is not None, flags

# Check 5: MAYBE. The window ends 3 min BEFORE the earliest arrival: skipped
# today, but with 25% lighter traffic the van gets there in about 3/4 of the
# time, so it would fit.
short = until(earliest - 3 * 60)
r = run(short)
assert [s["order_id"] for s in r["skipped"]] == ["O08"], r["skipped"]
assert r["skipped"][0]["reason"] == "time window" and r["skipped"][0]["maybe"] is True, r["skipped"]
assert r["total_cost"] == 0 and not r["routes"][0]["used"]  # the plan itself is unchanged
assert run(short, maybe_lighter_pct=0)["skipped"][0]["maybe"] is False

# Check 6: not MAYBE when even light traffic can't make it (window ends at
# half the drive time), or when the order is too big for the van.
hopeless = run(until(LEAVE + round(DRIVE * 0.5)))
assert hopeless["skipped"][0]["maybe"] is False, hopeless["skipped"]
too_big = run(o08.assign(quantity=999))
assert too_big["skipped"][0]["reason"] == "capacity" and too_big["skipped"][0]["maybe"] is False

# Check 7: MAYBE never comes from dropping a delivered order. Van capacity
# 10: Kelapa Gading (9 boxes, any time) is delivered; a second order (5
# boxes, MAYBE-tight window) can't fit next to it, light traffic or not.
crowd = pd.concat([o08.assign(tw_start=None, tw_end=None),
                   short.assign(order_id="X1", quantity=5)])
r = solve(crowd, van.assign(capacity=10), time_limit_seconds=1, safety_buffer_min=0)
assert [s["order_id"] for s in r["routes"][0]["stops"]] == ["O08"], r["routes"][0]["stops"]
assert [(s["order_id"], s["maybe"]) for s in r["skipped"]] == [("X1", False)], r["skipped"]

# Check 8: the CLI shows both labels.
with tempfile.TemporaryDirectory() as tmp:
    orders_path, vans_path = Path(tmp) / "orders.csv", Path(tmp) / "vehicles.csv"
    van.to_csv(vans_path, index=False)

    def cli(df):
        df.to_csv(orders_path, index=False)
        return subprocess.run([sys.executable, "solve.py", "--no-traffic", "--time-limit", "1",
                               "--safety-buffer-min", "0", "--orders", str(orders_path),
                               "--vehicles", str(vans_path)],
                              cwd=ROOT, capture_output=True, text=True, check=True).stdout

    out = cli(tight)
    line = f"AT RISK: {expected_late} min late if traffic is 25% worse (window ends {stop['window_end']})"
    assert line in out, out
    assert "AT RISK (1), would be late if traffic is 25% worse:" in out, out
    out = cli(short)
    assert "Mall Kelapa Gading" in out and "MAYBE (possible if traffic is light)" in out, out

print(f"Confidence check OK: drive {DRIVE / 60:.0f} min; window until {stop['window_end']} -> "
      f"AT RISK {expected_late} min late at +25%; window until {short.iloc[0]['tw_end']} -> "
      f"skipped, MAYBE at -25%; hopeless and too-big orders stay plain skipped")
