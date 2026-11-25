"""Check the optional "priority" column in orders.csv.

Run:  .venv/bin/python tests/check_priority.py

Blank or "must" = the huge drop penalty; "flexible" = a smaller penalty, still
far above any route cost. When the vans can't fit everything, flexible orders
are dropped before any must order, and the output says so.
"""

import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd

from routeiq.orders import load_orders, priority
from routeiq.solver import DROP_PENALTY_RP, FLEXIBLE_DROP_PENALTY_RP, drop_penalties, solve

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

# Check 2: penalty sizes. Must keeps the current huge penalty; flexible is
# smaller but above any route cost. With many flexible orders, the must
# penalty grows so that dropping ALL flexible orders still beats one must.
assert drop_penalties([{"order_id": "a"}, {"order_id": "b", "priority": "flexible"}]) == [
    DROP_PENALTY_RP, FLEXIBLE_DROP_PENALTY_RP]
assert FLEXIBLE_DROP_PENALTY_RP < DROP_PENALTY_RP
assert FLEXIBLE_DROP_PENALTY_RP > 3 * solve(orders, vehicles, time_limit_seconds=2)["total_cost"]
many = [{"order_id": str(k), "priority": "flexible"} for k in range(15)] + [{"order_id": "m"}]
pen = drop_penalties(many)
assert pen[-1] > sum(pen[:-1]), pen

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

# Check 6: the CLI says a skipped order was flexible, and a bad value stops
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
      f"with O06 flexible, O06 dropped instead; 2 flexible dropped before 1 must")
