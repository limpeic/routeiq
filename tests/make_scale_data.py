"""Make the made-up "busy day" files used by check_scale.py.

Run:  .venv/bin/python tests/make_scale_data.py

Writes tests/data/scale_orders_50.csv, scale_vehicles_3.csv,
scale_orders_80.csv and scale_vehicles_6.csv. A fixed random seed means the
same files every time; they are committed, so this only needs running again
if you want to change them (then record their trips, see helpers.py).
"""

import random
from pathlib import Path

import pandas as pd

OUT = Path(__file__).resolve().parent / "data"
BLOK_M = (-6.2443, 106.7980)
CAKUNG = (-6.1870, 106.9400)   # a second depot in the east
# Orders land on land: north of here is Jakarta Bay.
LAT, LNG = (-6.33, -6.14), (106.72, 106.95)


def make_orders(n, seed):
    rng = random.Random(seed)
    rows = []
    for k in range(1, n + 1):
        lat, lng = round(rng.uniform(*LAT), 4), round(rng.uniform(*LNG), 4)
        if rng.random() < 0.4:
            start = end = None                     # any time
        else:
            opens = rng.choice(range(8, 14))       # opens 08:00 to 13:00
            start, end = f"{opens:02d}:00", f"{opens + rng.choice([2, 3, 4]):02d}:00"
        rows.append({"order_id": f"S{k:03d}", "customer": f"Customer {k}", "lat": lat, "lng": lng,
                     "quantity": rng.randint(1, 6), "tw_start": start, "tw_end": end, "service_min": None})
    return pd.DataFrame(rows)


def make_vehicles(n):
    rows = []
    for k in range(1, n + 1):
        depot = BLOK_M if k <= 3 else CAKUNG
        ev = k % 2 == 0
        daily = k % 3 == 0
        rows.append({"vehicle_id": f"SV{k}", "name": f"Van {k} ({'EV' if ev else 'petrol'})",
                     "capacity": 70 if n == 3 else 60,
                     "start_lat": depot[0], "start_lng": depot[1], "end_lat": depot[0], "end_lng": depot[1],
                     "shift_start": "07:00", "shift_end": "18:00",
                     "cost_per_km": 900 if ev else 2500, "driver_cost_per_hour": 40000, "fixed_cost": 0,
                     "max_hours": 9 if k % 2 else None,
                     "pay_mode": "daily" if daily else None,
                     "driver_cost_per_day": 320000 if daily else None})
    return pd.DataFrame(rows)


if __name__ == "__main__":
    for n_orders, n_vans, seed in [(50, 3, 50), (80, 6, 80)]:
        make_orders(n_orders, seed).to_csv(OUT / f"scale_orders_{n_orders}.csv", index=False)
        make_vehicles(n_vans).to_csv(OUT / f"scale_vehicles_{n_vans}.csv", index=False)
        print(f"Wrote scale_orders_{n_orders}.csv and scale_vehicles_{n_vans}.csv")
