"""Check traffic factors: areas, the factor table, planning rounds and re-timing.

Run:  .venv/bin/python tests/check_traffic.py
"""

import helpers  # offline travel times (first, before anything else)
import datetime
from pathlib import Path

import pandas as pd

from routeiq.orders import load_orders
from routeiq.solver import best_round, hhmm_to_seconds, order_window, solve
from helpers import solve  # the real solve(), plus the invariants on every plan
from routeiq.traffic import TrafficTable, area_of, day_type_of, normalise_area
from routeiq.travel import get_travel_matrix

DATA = Path(__file__).resolve().parent.parent / "data"
orders = load_orders(DATA / "orders.csv")
vehicles = pd.read_csv(DATA / "vehicles.csv")
WEDNESDAY, SATURDAY = datetime.date(2026, 11, 25), datetime.date(2026, 11, 28)


def table(rows, day_type="weekday"):
    return TrafficTable(pd.DataFrame(rows, columns=["area", "day_type", "from", "to", "factor"]), day_type)


# Check 1: areas. Nearest centre, the override name check, and day types.
assert area_of(-6.1951, 106.8209) == "Pusat"      # Grand Indonesia
assert area_of(-6.1574, 106.9087) == "Utara"      # Mall Kelapa Gading
assert area_of(-6.1772, 106.7907) == "Barat"      # Central Park Mall
assert area_of(-6.2913, 106.7999) == "Selatan"    # Cilandak Town Square
assert normalise_area(" selatan ") == "Selatan"
try:
    normalise_area("Selatn")
    raise AssertionError("a misspelt area should be rejected")
except ValueError:
    pass
assert day_type_of(WEDNESDAY) == "weekday" and day_type_of(SATURDAY) == "weekend"

# Check 2: table lookups.
t = table([("all", "weekday", "06:00", "10:00", 3.0),
           ("Utara", "weekday", "06:00", "10:00", 4.0),
           ("all", "weekend", "06:00", "10:00", 1.5)])
assert t.factor("Pusat", hhmm_to_seconds("08:00")) == 3.0   # the "all" row
assert t.factor("Utara", hhmm_to_seconds("08:00")) == 4.0   # its own row beats "all"
assert t.factor("Pusat", hhmm_to_seconds("10:00")) == 1.0   # "to" is not included; no row -> 1.0
assert t.leg_factor("Pusat", "Utara", hhmm_to_seconds("07:00")) == 3.5  # average of both areas
assert table([("all", "weekend", "06:00", "10:00", 1.5)], "weekend").factor("Pusat", 7 * 3600) == 1.5

# The real sample table: weekday and weekend placeholders as agreed.
wed = TrafficTable.from_csv(DATA / "traffic.csv", WEDNESDAY)
sat = TrafficTable.from_csv(DATA / "traffic.csv", SATURDAY)
for hhmm, expected in [("05:00", 1.3), ("06:00", 3.0), ("12:00", 2.0), ("17:00", 3.0), ("21:00", 1.3)]:
    assert wed.factor("Pusat", hhmm_to_seconds(hhmm)) == expected, hhmm
for hhmm, expected in [("07:00", 1.3), ("12:00", 1.6), ("20:30", 1.3)]:
    assert sat.factor("Pusat", hhmm_to_seconds(hhmm)) == expected, hhmm

# Check 3: every printed leg is honest. Rebuild each van's day leg by leg:
# the factor must be the table's factor for the moment the van LEAVES, the
# drive must be OSRM time x that factor, and arrivals must follow on.
result = solve(orders, vehicles, time_limit_seconds=3, traffic=wed)
assert result["ok"] and result["skipped"] == [] and result["warnings"] == [], result["warnings"]
by_id = orders.set_index("order_id")
for r, v in zip(result["routes"], vehicles.itertuples()):
    if not r["used"]:
        continue
    points = ([(v.start_lat, v.start_lng)]
              + [(by_id.loc[s["order_id"], "lat"], by_id.loc[s["order_id"], "lng"]) for s in r["stops"]]
              + [(v.end_lat, v.end_lng)])
    areas = [area_of(*points[0])] + [s["area"] for s in r["stops"]] + [area_of(*points[-1])]
    time_m, _ = get_travel_matrix(points)
    leave = hhmm_to_seconds(r["depart"])
    legs = [(s["traffic_factor"], s["drive_min"], s) for s in r["stops"]]
    legs.append((r["end_leg"]["traffic_factor"], r["end_leg"]["drive_min"], None))
    for k, (factor, drive_min, stop) in enumerate(legs):
        assert factor == wed.leg_factor(areas[k], areas[k + 1], leave), (r["name"], k)
        assert abs(drive_min * 60 - time_m[k][k + 1] * factor) <= 1, (r["name"], k)
        arrive = leave + round(drive_min * 60)
        if stop is None:
            assert abs(arrive - hhmm_to_seconds(r["return"])) <= 60
        else:
            tw_start = order_window(by_id.loc[stop["order_id"]].to_dict() | {"order_id": stop["order_id"]})[0]
            assert abs(max(arrive, tw_start) - hhmm_to_seconds(stop["arrival"])) <= 60, stop
            leave = hhmm_to_seconds(stop["arrival"]) + stop["unload_min"] * 60

# The area override works: Kota Kasablanka is in Selatan, not the nearest-centre Pusat.
stops = {s["order_id"]: s for r in result["routes"] for s in r["stops"]}
assert area_of(by_id.loc["O04", "lat"], by_id.loc["O04", "lng"]) == "Pusat"
assert stops["O04"]["area"] == "Selatan"

# Traffic makes the day slower and costlier than plain OSRM times.
plain = solve(orders, vehicles, time_limit_seconds=3)
assert result["total_drive_min"] > plain["total_drive_min"] * 1.3
assert result["total_cost"] > plain["total_cost"]
assert plain["traffic"]["enabled"] is False and len(plain["traffic"]["rounds"]) == 1

# Check 4: rounds. One order with no window, and traffic that gets heavy
# from 09:00. Round 1 guesses the van leaves the order around midday (x2.0),
# but it really leaves just after 07:00 (x1.0). The guess is wrong, so a
# second round is needed. The round used must be settled and clean.
early_light = table([("all", "weekday", "00:00", "09:00", 1.0),
                     ("all", "weekday", "09:00", "24:00", 2.0)])
one = orders[orders["order_id"] == "O10"]
r = solve(one, vehicles, time_limit_seconds=1, traffic=early_light)
rounds = r["traffic"]["rounds"]
assert len(rounds) >= 2 and not rounds[0]["settled"], rounds
assert r["traffic"]["settled"] and r["warnings"] == [], (rounds, r["warnings"])
assert r["traffic"]["used_round"] == 2, rounds

# Check 5: if rounds don't settle, the best RE-TIMED round wins, not the last.
fake = [{"round": 1, "settled": False, "problems": [], "skipped_nodes": [], "score": 300},
        {"round": 2, "settled": False, "problems": [], "skipped_nodes": [], "score": 250},
        {"round": 3, "settled": False, "problems": ["late"], "skipped_nodes": [], "score": 100},
        {"round": 4, "settled": False, "problems": [], "skipped_nodes": [7], "score": 90}]
assert best_round(fake)["round"] == 2
# On an equal re-timed plan, a settled round beats an earlier unsettled one.
tie = [{"round": 1, "settled": False, "problems": [], "skipped_nodes": [], "score": 100},
       {"round": 2, "settled": True, "problems": [], "skipped_nodes": [], "score": 100}]
assert best_round(tie)["round"] == 2

print(f"Traffic check OK: weekday plan Rp {result['total_cost']:,} vs Rp {plain['total_cost']:,} "
      f"without traffic; rounds test used round {r['traffic']['used_round']} of {len(rounds)}")
