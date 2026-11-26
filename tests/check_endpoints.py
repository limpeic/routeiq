"""Check separate start and end points per vehicle.

Run:  .venv/bin/python tests/check_endpoints.py

Sample data: both vans load at the Blok M kitchen. Van 1 ends in Cempaka Putih
(north-east), Van 2 ends in Cilandak (south).
"""

import helpers  # offline travel times (first, before anything else)
from pathlib import Path

import pandas as pd

from routeiq.orders import load_orders
from routeiq.solver import hhmm_to_seconds, solve, steering_cost_rp
from helpers import solve  # the real solve(), plus the invariants on every plan
from routeiq.travel import get_travel_matrix

DATA = Path(__file__).resolve().parent.parent / "data"
orders = load_orders(DATA / "orders.csv")
vehicles = pd.read_csv(DATA / "vehicles.csv")
by_id = orders.set_index("order_id")


def order_ids(route):
    return [s["order_id"] for s in route["stops"]]


# Check 1: the sample vans really do start and end in different places.
for v in vehicles.itertuples():
    assert (v.start_lat, v.start_lng) != (v.end_lat, v.end_lng), v.vehicle_id

# Check 2: each van's km and end time include the last leg to ITS OWN end point.
# Rebuild each route as start -> stops -> end and add up OSRM's numbers.
result = solve(orders, vehicles, time_limit_seconds=3)
assert result["ok"] and result["skipped"] == []
for r, v in zip(result["routes"], vehicles.itertuples()):
    if not r["used"]:
        continue
    points = ([(v.start_lat, v.start_lng)]
              + [(by_id.loc[o, "lat"], by_id.loc[o, "lng"]) for o in order_ids(r)]
              + [(v.end_lat, v.end_lng)])
    time_m, dist_m = get_travel_matrix(points)
    km = sum(dist_m[k][k + 1] for k in range(len(points) - 1)) / 1000
    assert abs(km - r["km"]) < 0.1, f"{r['name']}: {r['km']:.1f} km reported, {km:.1f} km rebuilt"
    # End time = arrival at the last stop + its unloading + drive to the end point.
    last = r["stops"][-1]
    finish = hhmm_to_seconds(last["arrival"]) + last["unload_min"] * 60 + time_m[-2][-1]
    assert abs(finish - hhmm_to_seconds(r["return"])) <= 60, (r["name"], r["return"])

# Check 3: end points steer which van gets which order. Two identical vans
# (same costs, both start at Blok M), one ending north-east and one south.
# Kelapa Gading (O08) is in the north-east, Cilandak Town Square (O11) in the
# south, so each order should go to the van that ends near it.
pair = orders[orders["order_id"].isin(["O08", "O11"])]
twins = pd.concat([vehicles.iloc[[0]]] * 2, ignore_index=True)
twins["vehicle_id"] = ["NORTH", "SOUTH"]
twins["name"] = ["Ends north-east", "Ends south"]
twins["max_hours"] = None
twins.loc[1, ["end_lat", "end_lng"]] = vehicles.loc[1, ["end_lat", "end_lng"]].values
r = solve(pair, twins, time_limit_seconds=1)
assert order_ids(r["routes"][0]) == ["O08"], r["routes"]
assert order_ids(r["routes"][1]) == ["O11"], r["routes"]

# Check 4: an unused van with a far-away end point doesn't break the plan.
# Its direct start -> end drive is longer than 15 min, but with no orders it
# doesn't drive at all, so a 15 min max_hours must still give a valid plan.
idle = solve(orders.iloc[0:0], vehicles.assign(max_hours=0.25), time_limit_seconds=1)
assert idle["ok"] and not any(x["used"] for x in idle["routes"]), idle

# Check 5: an unused van's start -> end hop costs 0 km and Rp 0, both in the
# printed totals and in the solver's own objective.
assert idle["total_km"] == 0 and idle["total_cost"] == 0, idle
assert idle["solver_objective"] == 0, idle["solver_objective"]
# One small order: one van used, the other idle. The idle van adds nothing, so
# the solver's objective (hundredths of a rupiah) = printed total + the used
# van's internal steering costs (waiting, finish time). Allow 1 Rp per minute
# of rounding in the per-second driver cost.
one = solve(orders[orders["order_id"] == "O11"], vehicles, time_limit_seconds=1)
idle_vans = [x for x in one["routes"] if not x["used"]]
assert len(idle_vans) == 1 and idle_vans[0]["km"] == 0 and idle_vans[0]["cost"] == 0, idle_vans
steering = sum(steering_cost_rp(x, v) for x, v in zip(one["routes"], vehicles.to_dict("records")))
assert abs(one["solver_objective"] / 100 - one["total_cost"] - steering) <= one["total_shift_min"], (
    one["solver_objective"], one["total_cost"], steering)

print("Endpoint check OK: "
      + "; ".join(f"{x['name']} ends {x['return']} after {order_ids(x)[-1]}"
                  for x in result["routes"] if x["used"])
      + f"; twins split O08 -> north-east van, O11 -> south van")
