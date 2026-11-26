"""Check the optional "include" column in orders.csv.

Run:  .venv/bin/python tests/check_include.py

Blank or "yes" = plan the order today; "no" = leave it out. Left-out orders
are listed as "not planned today", never as skipped, and add nothing to the
plan (no km, no cost, no capacity).
"""

import helpers  # offline travel times (first, before anything else)
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd

from routeiq.orders import included, load_orders
from routeiq.solver import solve
from helpers import solve  # the real solve(), plus the invariants on every plan

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
orders = load_orders(DATA / "orders.csv")
vehicles = pd.read_csv(DATA / "vehicles.csv")


def planned_ids(result):
    return sorted(s["order_id"] for r in result["routes"] for s in r["stops"])


# Check 1: reading the value. Blank, missing, yes and no (any capitals or
# spaces) are fine; anything else is rejected, so a typo can't drop an order.
assert included({"order_id": "a"})                               # no column
assert included({"order_id": "b", "include": float("nan")})      # blank cell
assert included({"order_id": "c", "include": "  "})
assert included({"order_id": "d", "include": " YES "})
assert not included({"order_id": "e", "include": "No"})
for bad in ["maybe", "n", "0", "noo"]:
    try:
        included({"order_id": "f", "include": bad})
        raise AssertionError(f"should be rejected: {bad!r}")
    except ValueError as exc:
        assert "include" in str(exc)

# Check 2: the sample plans every order (no "no" in it), so the plan with an
# all-"yes" include column is the same as without the column.
base = solve(orders, vehicles, time_limit_seconds=2)
all_yes = solve(orders.assign(include="yes"), vehicles, time_limit_seconds=2)
assert base["not_planned"] == [] and all_yes["not_planned"] == []
assert planned_ids(all_yes) == planned_ids(base) == sorted(orders["order_id"])

# Check 3: two orders marked "no" are left out. They are in not_planned, not
# in skipped, and not on any van. Everything else is still delivered.
out_ids = ["O03", "O08"]  # Pacific Place SCBD, Mall Kelapa Gading
marked = orders.assign(include=["no" if o in out_ids else "" for o in orders["order_id"]])
r = solve(marked, vehicles, time_limit_seconds=2)
assert r["ok"] and r["skipped"] == [], r["skipped"]
assert [x["order_id"] for x in r["not_planned"]] == out_ids, r["not_planned"]
assert planned_ids(r) == sorted(set(orders["order_id"]) - set(out_ids))
pp = r["not_planned"][0]
assert pp["customer"] == "Pacific Place SCBD" and pp["window"] == "08:30-10:30", pp

# Check 4: a left-out order really is gone: the plan is identical to simply
# deleting those rows from the file (same stops, same cost).
deleted = solve(orders[~orders["order_id"].isin(out_ids)], vehicles, time_limit_seconds=2)
assert [[s["order_id"] for s in x["stops"]] for x in r["routes"]] == \
       [[s["order_id"] for s in x["stops"]] for x in deleted["routes"]]
assert r["total_cost"] == deleted["total_cost"]

# Check 5: a left-out order doesn't use capacity. Make one order far too big
# for any van: with include = no it is simply not planned, not skipped.
huge = orders.assign(quantity=[999 if o == "O01" else q for o, q in zip(orders["order_id"], orders["quantity"])])
assert "O01" in [x["order_id"] for x in solve(huge, vehicles, time_limit_seconds=2)["skipped"]]
huge_out = solve(huge.assign(include=["no" if o == "O01" else "yes" for o in huge["order_id"]]),
                 vehicles, time_limit_seconds=2)
assert huge_out["skipped"] == [] and [x["order_id"] for x in huge_out["not_planned"]] == ["O01"]

# Check 6: every order left out still gives a valid (empty) plan.
none = solve(orders.assign(include="no"), vehicles, time_limit_seconds=1)
assert none["ok"] and none["total_cost"] == 0 and len(none["not_planned"]) == len(orders)

# Check 7: the CLI prints a "NOT PLANNED TODAY" section (not under SKIPPED),
# and a bad value stops with a clear message instead of a traceback.
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "orders.csv"
    marked.to_csv(path, index=False)
    out = subprocess.run([sys.executable, "solve.py", "--no-traffic", "--time-limit", "2",
                          "--orders", str(path)],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout
    assert "NOT PLANNED TODAY (2), include = no:" in out, out
    assert "SKIPPED" not in out
    section = out.split("NOT PLANNED TODAY")[1].split("=" * 72)[0]
    assert "O03  Pacific Place" in section and "O08  Mall Kelapa Gading" in section, section

    orders.assign(include=["maybe"] + [""] * (len(orders) - 1)).to_csv(path, index=False)
    bad = subprocess.run([sys.executable, "solve.py", "--no-traffic", "--orders", str(path)],
                         cwd=ROOT, capture_output=True, text=True)
    assert bad.returncode != 0 and "Traceback" not in bad.stderr, bad.stderr
    assert "include must be yes, no or blank, not 'maybe'" in bad.stderr, bad.stderr

# Check 8: the demo file is the sample plus an include column with exactly
# one "no" (O08), and nothing else changed.
demo = load_orders(DATA / "orders_demo.csv")
assert list(demo.loc[demo["include"] == "no", "order_id"]) == ["O08"]
assert demo.drop(columns="include").equals(orders), "orders_demo.csv drifted from orders.csv"

print(f"Include check OK: O03 and O08 not planned today, {len(planned_ids(r))} orders delivered, "
      f"Rp {r['total_cost']:,} (same as deleting the rows); bad values rejected")
