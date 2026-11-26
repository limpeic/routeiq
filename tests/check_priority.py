"""Check the optional "priority" column in orders.csv.

Run:  .venv/bin/python tests/check_priority.py

Blank or "must" = a huge drop penalty; "flexible" = a smaller penalty, still
far above any route cost. Both scale with each run's data (a multiple of an
upper bound on the day's cost), so they hold for an expensive day too. When the
vans can't fit everything, flexible orders are dropped before any must order,
and the output says so.
"""

import helpers  # offline travel times (first, before anything else)
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd

from routeiq.orders import load_orders, priority
from routeiq.solver import COST_SCALE, drop_penalties, flexible_penalty, solve
from helpers import solve  # the real solve(), plus the invariants on every plan

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
orders = load_orders(DATA / "orders.csv")
vehicles = pd.read_csv(DATA / "vehicles.csv")
CAPACITY = int(vehicles["capacity"].sum())  # 40 + 35 = 75 boxes


def skipped_ids(result):
    return sorted(s["order_id"] for s in result["skipped"])


def flexible(df, ids):
    return df.assign(priority=["flexible" if o in ids else "" for o in df["order_id"]])


def with_qty(df, order_id, qty):
    return df.assign(quantity=[qty if o == order_id else q for o, q in zip(df["order_id"], df["quantity"])])


# Check 1: reading the value. Blank, missing, must and flexible (any capitals
# or spaces) are fine; anything else is rejected.
assert priority({"order_id": "a"}) == "must"
assert priority({"order_id": "b", "priority": float("nan")}) == "must"
assert priority({"order_id": "c", "priority": " MUST "}) == "must"
assert priority({"order_id": "d", "priority": "Flexible"}) == "flexible"
for bad in ["low", "optional", "flex"]:
    try:
        priority({"order_id": "e", "priority": bad})
        raise AssertionError(f"should be rejected: {bad!r}")
    except ValueError as exc:
        assert "priority" in str(exc)

# Check 2: penalty sizes, from the day's cost bound.
#   - the bound really is above what the day costs;
#   - flexible is above the bound (dropping one can never save money);
#   - must is above all flexible penalties combined plus the bound.
assert drop_penalties([{"order_id": "a"}, {"order_id": "b", "priority": "flexible"}], 1000) == [4002, 2001]
many = [{"order_id": str(k), "priority": "flexible"} for k in range(15)] + [{"order_id": "m"}]
pen = drop_penalties(many, 1000)
assert pen[-1] > sum(pen[:-1]) + 1000, pen
sample = solve(orders.assign(priority=["flexible"] * 3 + [""] * (len(orders) - 3)), vehicles,
               time_limit_seconds=2)
inner = sample["internal"]  # in solver points: hundredths of a rupiah for cost
assert inner["objective_bound"] / COST_SCALE > sample["total_cost"], inner
# (The reported bound is rounded to a whole point, so allow 2 points.)
assert abs(inner["flexible_penalty"] - flexible_penalty(inner["objective_bound"])) <= 2, inner
assert inner["flexible_penalty"] > inner["objective_bound"], inner
assert inner["must_penalty"] > 3 * inner["flexible_penalty"] + inner["objective_bound"], inner

# Check 3: a flexible order is never dropped just to save money. With room
# for everything, marking every order flexible changes nothing.
base = solve(orders, vehicles, time_limit_seconds=2)
all_flex = solve(orders.assign(priority="flexible"), vehicles, time_limit_seconds=2)
assert base["skipped"] == [] and all_flex["skipped"] == []
assert all_flex["total_cost"] == base["total_cost"]

# Check 4: the vans are too full. Grand Indonesia (O01) grows from 8 to 20
# boxes, so 76 boxes must fit in 75 spaces and one order has to go.
full = with_qty(orders, "O01", 20)
assert full["quantity"].sum() == CAPACITY + 1
# With every order must, the solver drops the order that is most expensive to
# serve: Mall Kelapa Gading (O08), far out in the north-east.
all_must = solve(full, vehicles, time_limit_seconds=2)
assert skipped_ids(all_must) == ["O08"], all_must["skipped"]
assert all_must["skipped"][0]["priority"] == "must"
# Mark a different order flexible: now IT is dropped and O08 (must) is
# delivered, even though that plan costs more in km and driver time.
for flex_id in ["O06", "O10"]:  # Kemang Village, Central Park Mall
    r = solve(flexible(full, [flex_id]), vehicles, time_limit_seconds=2)
    assert skipped_ids(r) == [flex_id], (flex_id, r["skipped"])
    assert r["skipped"][0]["priority"] == "flexible" and r["skipped"][0]["reason"] == "capacity"
    assert r["total_cost"] > all_must["total_cost"], (flex_id, r["total_cost"], all_must["total_cost"])

# Check 5: two flexible orders are dropped rather than one must order, even
# though one must order would free more space. O01 grows to 26 boxes (7 too
# many); Kemang (3) + Cilandak (4) are flexible and together free exactly 7.
fuller = with_qty(orders, "O01", 26)
assert fuller["quantity"].sum() == CAPACITY + 7
two = solve(flexible(fuller, ["O06", "O11"]), vehicles, time_limit_seconds=3)
assert skipped_ids(two) == ["O06", "O11"], two["skipped"]

# Check 6: a much more expensive day (a bigger business). Same orders, but
# every cost is 100x: Rp 250.000/km, Rp 4.000.000/h, Rp 32.000.000 per day,
# Rp 5.000.000 per van used. The day now costs tens of millions, far above the
# old fixed Rp 2.000.000 flexible penalty, so the penalties must scale up.
pricey = vehicles.assign(cost_per_km=vehicles["cost_per_km"] * 100,
                         driver_cost_per_hour=vehicles["driver_cost_per_hour"] * 100,
                         driver_cost_per_day=vehicles["driver_cost_per_day"] * 100,
                         fixed_cost=5_000_000)
exp_base = solve(orders, pricey, time_limit_seconds=2)
assert exp_base["skipped"] == [] and exp_base["total_cost"] > 20_000_000, exp_base["total_cost"]
# Kelapa Gading alone adds more than the old Rp 2.000.000 to the day, so a
# fixed penalty of that size would have dropped it just to save money.
without_o08 = solve(orders[orders["order_id"] != "O08"], pricey, time_limit_seconds=2)
o08_extra = exp_base["total_cost"] - without_o08["total_cost"]
assert o08_extra > 2_000_000, o08_extra
# With every order flexible and room for all, nothing is dropped.
exp_flex = solve(orders.assign(priority="flexible"), pricey, time_limit_seconds=2)
assert exp_flex["skipped"] == [], exp_flex["skipped"]
assert exp_flex["internal"]["flexible_penalty"] / COST_SCALE > exp_flex["total_cost"]
# Vans too full: still the flexible order goes, not the expensive must one.
exp_full = solve(flexible(full, ["O06"]), pricey, time_limit_seconds=2)
assert skipped_ids(exp_full) == ["O06"], exp_full["skipped"]
exp_two = solve(flexible(fuller, ["O06", "O11"]), pricey, time_limit_seconds=3)
assert skipped_ids(exp_two) == ["O06", "O11"], exp_two["skipped"]

# Check 7: the CLI says a skipped order was flexible, and a bad value stops
# with a clear message instead of a traceback.
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "orders.csv"
    flexible(full, ["O06"]).to_csv(path, index=False)
    out = subprocess.run([sys.executable, "solve.py", "--no-traffic", "--time-limit", "2",
                          "--orders", str(path)],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
    section = out.split("SKIPPED ORDERS")[1].split("=" * 72)[0]
    assert "O06  Kemang Village" in section and "flexible order: dropped before any must order" in section, section
    assert "penalty" not in out.lower()  # internal values never reach the output

    orders.assign(priority=["low"] + [""] * (len(orders) - 1)).to_csv(path, index=False)
    bad = subprocess.run([sys.executable, "solve.py", "--no-traffic", "--orders", str(path)],
                         cwd=ROOT, capture_output=True, text=True)
    assert bad.returncode != 0 and "Traceback" not in bad.stderr, bad.stderr
    assert "priority must be must, flexible or blank, not 'low'" in bad.stderr, bad.stderr

print(f"Priority check OK: vans 1 box too full -> all must drops O08 (Rp {all_must['total_cost']:,}); "
      f"with O06 flexible, O06 dropped instead; 2 flexible dropped before 1 must; "
      f"100x costs day Rp {exp_base['total_cost']:,} (O08 adds Rp {o08_extra:,}), nothing flexible dropped")
