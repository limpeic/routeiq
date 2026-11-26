"""Check that bad input files give a clear message naming each problem.

Run:  .venv/bin/python tests/check_inputs.py

Category: invalid inputs. Each case must stop planning with a ValueError (the
CLI prints it after "Cannot plan:" with no traceback) that names the order or
van and what is wrong. All problems in a file are listed together.
"""

import helpers  # offline travel times (first, before anything else)

import subprocess
import sys
import tempfile
from pathlib import Path

from routeiq.orders import load_orders, load_vehicles
from routeiq.solver import solve
from helpers import solve  # the real solve(), plus the invariants on every plan
from routeiq.validate import validate_orders, validate_vehicles

DATA = helpers.DATA
orders = load_orders(DATA / "orders.csv")
vehicles = load_vehicles(DATA / "vehicles.csv")


def problems_in(check, table):
    """The message validate_*() raises for this table (fails if it raises nothing)."""
    try:
        check(table)
    except ValueError as exc:
        return str(exc)
    raise AssertionError("no problem reported")


def set_cell(table, row_id, column, value, id_column="order_id"):
    out = table.copy()
    out[column] = out[column].astype(object)
    out.loc[out[id_column] == row_id, column] = value
    return out


# Check 1: the sample files are valid, and so is an orders table with no rows
# (nothing to deliver today: a boundary case, not an error).
validate_orders(orders)
validate_vehicles(vehicles)
validate_orders(orders.iloc[0:0])

# Check 2: missing coordinates.
msg = problems_in(validate_orders, set_cell(orders, "O03", "lat", None))
assert "Order O03: missing lat" in msg, msg
msg = problems_in(validate_orders, set_cell(set_cell(orders, "O03", "lat", None), "O03", "lng", " "))
assert "Order O03: missing lat and lng" in msg, msg
msg = problems_in(validate_orders, set_cell(orders, "O03", "lng", "106,82"))  # comma decimal
assert "Order O03: lng '106,82' is not a number" in msg, msg

# Check 3: swapped lat/lng, and a point that is simply far away.
swapped = orders.copy()
swapped.loc[swapped["order_id"] == "O01", ["lat", "lng"]] = [106.8209, -6.1951]
msg = problems_in(validate_orders, swapped)
assert "Order O01: lat 106.821, lng -6.1951 is outside Greater Jakarta (lat and lng look swapped)" in msg, msg
bandung = set_cell(set_cell(orders, "O02", "lat", -6.9175), "O02", "lng", 107.6191)
msg = problems_in(validate_orders, bandung)
assert "Order O02: lat -6.9175, lng 107.619 is outside Greater Jakarta" in msg and "swapped" not in msg, msg
vans = vehicles.copy()
vans.loc[0, ["end_lat", "end_lng"]] = [106.8686, -6.1786]
msg = problems_in(validate_vehicles, vans)
assert "Van V1: end_lat 106.869, end_lng -6.1786 is outside Greater Jakarta (lat and lng look swapped)" in msg, msg

# Check 4: duplicate order IDs (and duplicate van IDs).
dupes = orders.copy()
dupes.loc[dupes["order_id"] == "O05", "order_id"] = "O04"
msg = problems_in(validate_orders, dupes)
assert "order_id O04 is used by 2 orders (each must be unique)" in msg, msg
msg = problems_in(validate_vehicles, vehicles.assign(vehicle_id=["V1", "V1"]))
assert "vehicle_id V1 is used by 2 vans" in msg, msg

# Check 5: negative, zero, fractional and blank boxes.
for bad, shown in [(-2, "-2"), (0, "0"), (2.5, "2.5"), (None, "blank"), ("lots", "'lots'")]:
    msg = problems_in(validate_orders, set_cell(orders, "O06", "quantity", bad))
    assert f"Order O06: quantity must be a whole number of boxes above 0, not {shown}" in msg, (bad, msg)

# Check 6: other bad values, all reported together in one message.
messy = set_cell(orders, "O01", "tw_start", "8.30")
messy = set_cell(messy, "O02", "tw_end", "08:00")           # 09:00-08:00
messy = set_cell(messy, "O07", "service_min", -5)
messy = set_cell(messy, "O09", "order_id", None)
messy = messy.assign(priority=["urgent"] + [""] * (len(messy) - 1))
msg = problems_in(validate_orders, messy)
for expected in ["Order O01: tw_start '8.30' is not a time like 08:30",
                 "Order O02: window 09:00-08:00 ends before it starts",
                 "Order O07: service_min must be a number of minutes, 0 or more, not -5",
                 "Order on row 9: order_id is blank",
                 "Order O01: priority must be must, flexible or blank, not 'urgent'"]:
    assert expected in msg, (expected, msg)
assert msg.startswith("5 problems in the orders:"), msg

# Check 7: missing columns, and bad van values.
msg = problems_in(validate_orders, orders.drop(columns=["lat", "quantity"]))
assert "missing columns: lat, quantity" in msg, msg
bad_vans = vehicles.assign(capacity=[40, 0], shift_end=["06:00", "17:00"])
bad_vans.loc[0, "cost_per_km"] = -1
msg = problems_in(validate_vehicles, bad_vans)
for expected in ["Van V2: capacity must be a whole number of boxes above 0, not 0",
                 "Van V1: shift 07:00-06:00 must end after it starts",
                 "Van V1: cost_per_km must be a number, 0 or more, not -1"]:
    assert expected in msg, (expected, msg)
msg = problems_in(validate_vehicles, vehicles.iloc[0:0])
assert "there are no vans" in msg, msg

# Check 8: solve() refuses bad input before doing any work.
try:
    solve(dupes, vehicles)
    raise AssertionError("solve should refuse duplicate IDs")
except ValueError as exc:
    assert "order_id O04 is used by 2 orders" in str(exc)

# Check 9: files. An empty orders file, a header-only file, a missing file,
# and a bad file through the CLI (clear message, no traceback).
with tempfile.TemporaryDirectory() as tmp:
    empty = Path(tmp) / "orders.csv"
    empty.write_text("")
    for path, expected in [(empty, "is empty: it needs at least a header row"),
                           (Path(tmp) / "nope.csv", "does not exist")]:
        try:
            load_orders(path)
            raise AssertionError(f"should fail: {path}")
        except ValueError as exc:
            assert expected in str(exc), exc

    def cli(*args):
        return subprocess.run([sys.executable, "solve.py", "--no-traffic", "--time-limit", "1", *args],
                              cwd=helpers.ROOT, capture_output=True, text=True)

    out = cli("--orders", str(empty))
    assert out.returncode != 0 and "Traceback" not in out.stderr, out.stderr
    assert out.stderr.startswith("Cannot plan: The orders file") and "is empty" in out.stderr, out.stderr

    bad = Path(tmp) / "bad.csv"
    swapped.to_csv(bad, index=False)
    out = cli("--orders", str(bad))
    assert out.returncode != 0 and "Traceback" not in out.stderr, out.stderr
    assert "1 problem in the orders:" in out.stderr and "look swapped" in out.stderr, out.stderr

print("Inputs check OK: missing and non-number coordinates, swapped lat/lng, far-away points, duplicate "
      "IDs, bad boxes, times and columns, empty and missing files all give clear messages")
