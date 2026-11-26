"""Check the stop detail columns: contact_name, phone, items, notes.

Run:  .venv/bin/python tests/check_details.py

The solver must ignore them completely; they only travel through to each stop.
"""

import helpers  # offline travel times (first, before anything else)
import subprocess
import sys
import tempfile
from pathlib import Path

import pandas as pd

from routeiq.orders import DETAIL_COLUMNS, load_orders, stop_details
from routeiq.solver import solve
from helpers import solve  # the real solve(), plus the invariants on every plan

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
orders = load_orders(DATA / "orders.csv")
vehicles = pd.read_csv(DATA / "vehicles.csv")


def stops_by_id(result):
    return {s["order_id"]: s for r in result["routes"] for s in r["stops"]}


# Check 1: phones keep their leading 0 and "+62" exactly as typed.
# (A plain pd.read_csv would turn "0812..." into a number and drop the 0.)
phones = dict(zip(orders["order_id"], orders["phone"]))
assert phones["O01"] == "0812-0000-0101" and phones["O03"] == "+62 812-0000-0103", phones
with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "orders.csv"
    path.write_text("order_id,phone\nA,081200000101\n")
    assert load_orders(path)["phone"][0] == "081200000101"

# Check 2: blanks and missing columns become None; spaces are trimmed.
assert stop_details({"phone": float("nan"), "notes": "  ring twice  "}) == {
    "contact_name": None, "phone": None, "items": None, "notes": "ring twice"}
assert stop_details({"items": "   "})["items"] is None

# Check 3: the solver ignores the columns. Same plan with them removed.
with_details = solve(orders, vehicles, time_limit_seconds=2)
without = solve(orders.drop(columns=DETAIL_COLUMNS), vehicles, time_limit_seconds=2)
assert with_details["total_cost"] == without["total_cost"]
assert [[s["order_id"] for s in r["stops"]] for r in with_details["routes"]] == \
       [[s["order_id"] for s in r["stops"]] for r in without["routes"]]
assert all(s[c] is None for s in stops_by_id(without).values() for c in DETAIL_COLUMNS)

# Check 4: every stop carries its own order's details, unchanged
# (including the commas and quotes in some notes).
stops = stops_by_id(with_details)
for o in orders.to_dict("records"):
    for c in DETAIL_COLUMNS:
        expected = None if pd.isna(o[c]) else o[c]
        assert stops[o["order_id"]][c] == expected, (o["order_id"], c, stops[o["order_id"]][c])
assert stops["O07"]["notes"] == 'Office "Griya Menteng", ring the bell twice'

# Check 5: the CLI prints them, and leaves out blank ones.
out = subprocess.run([sys.executable, "solve.py", "--no-traffic", "--time-limit", "2"],
                     cwd=ROOT, capture_output=True, text=True, check=True).stdout
assert "contact: Budi Santoso  0812-0000-0101" in out
assert "items:   Croissant x40, roti sobek x20" in out
assert "notes:   Leave with the concierge if no one answers" in out
# Kota Kasablanka has a phone but no contact name: just the phone, no stray gap.
assert "contact: 0812-0000-0104\n" in out
# Gandaria City has no details at all: its stop line goes straight to the map link.
gandaria = out.split("Gandaria City")[1].split("\n")
assert gandaria[1].strip().startswith("drive") and gandaria[2].strip().startswith("https://"), gandaria[:3]

print(f"Details check OK: {sum(1 for s in stops.values() if s['phone'])} stops with phones, "
      f"plan unchanged without the columns (Rp {without['total_cost']:,})")
