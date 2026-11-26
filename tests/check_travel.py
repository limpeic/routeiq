"""Standalone check for the OSRM travel matrix, using the sample orders.

Run:  .venv/bin/python tests/check_travel.py

By default it reads the saved matrix (offline, like every check). To check
the live OSRM demo server instead:
    ROUTEIQ_TRAVEL_MODE=osrm .venv/bin/python tests/check_travel.py
"""

import helpers  # offline travel times (first, before anything else)
from pathlib import Path

import pandas as pd

from routeiq.orders import load_orders
from routeiq.travel import get_travel_matrix

# Find data/ relative to this file, so the script works from any folder.
DATA = Path(__file__).resolve().parent.parent / "data"
orders = load_orders(DATA / "orders.csv")
vehicles = pd.read_csv(DATA / "vehicles.csv")

# Point 0 is the kitchen (van 1's start), then one point per order.
depot = (vehicles.loc[0, "start_lat"], vehicles.loc[0, "start_lng"])
names = ["Kitchen (Blok M)"] + list(orders["customer"])
locations = [depot] + list(zip(orders["lat"], orders["lng"]))

time_m, dist_m = get_travel_matrix(locations)
n = len(locations)

# Check 1: right shape.
assert len(time_m) == n and all(len(row) == n for row in time_m), "time matrix wrong shape"
assert len(dist_m) == n and all(len(row) == n for row in dist_m), "distance matrix wrong shape"

# Check 2: going from a place to itself costs nothing.
assert all(time_m[i][i] == 0 and dist_m[i][i] == 0 for i in range(n)), "diagonal not zero"

# Check 3: every trip between two different places takes some time and distance,
# and the implied average speed is believable for a city (5 to 90 km/h).
for i in range(n):
    for j in range(n):
        if i == j:
            continue
        assert time_m[i][j] > 0 and dist_m[i][j] > 0, f"zero trip {names[i]} -> {names[j]}"
        kmh = (dist_m[i][j] / 1000) / (time_m[i][j] / 3600)
        assert 5 <= kmh <= 90, f"odd speed {kmh:.0f} km/h for {names[i]} -> {names[j]}"

# Show the trips from the kitchen so a human can eyeball them.
print(f"Matrix OK: {n} x {n}\n")
print(f"{'From kitchen to':<26}{'km':>7}{'min':>7}")
for j in range(1, n):
    print(f"{names[j]:<26}{dist_m[0][j] / 1000:>7.1f}{time_m[0][j] / 60:>7.1f}")
