"""Command-line route planner.

Usage (from the project root):
    .venv/bin/python solve.py
    .venv/bin/python solve.py --orders data/orders.csv --vehicles data/vehicles.csv --time-limit 10
"""

import argparse
import sys

import pandas as pd

from routeiq.settings import DEFAULT_SAFETY_BUFFER_MIN, DEFAULT_UNLOAD_MIN
from routeiq.solver import solve
from routeiq.travel import TravelMatrixError


def rupiah(amount):
    return "Rp " + f"{amount:,.0f}".replace(",", ".")


def main():
    parser = argparse.ArgumentParser(description="Plan delivery routes for the day.")
    parser.add_argument("--orders", default="data/orders.csv")
    parser.add_argument("--vehicles", default="data/vehicles.csv")
    parser.add_argument("--time-limit", type=int, default=5, help="solver seconds")
    parser.add_argument("--default-unload-min", type=int, default=DEFAULT_UNLOAD_MIN,
                        help="minutes per stop when an order's service_min is blank")
    parser.add_argument("--safety-buffer-min", type=int, default=DEFAULT_SAFETY_BUFFER_MIN,
                        help="plan each arrival at least this many minutes before its window ends")
    args = parser.parse_args()

    orders = pd.read_csv(args.orders)
    vehicles = pd.read_csv(args.vehicles)

    try:
        result = solve(orders, vehicles, time_limit_seconds=args.time_limit,
                       default_unload_min=args.default_unload_min,
                       safety_buffer_min=args.safety_buffer_min)
    except TravelMatrixError as exc:
        sys.exit(f"Travel times unavailable: {exc}")

    if not result["ok"]:
        sys.exit(result["message"])

    print(f"Safety buffer: arrive at least {args.safety_buffer_min} min before each window ends")
    for r in result["routes"]:
        print("=" * 72)
        if not r["used"]:
            print(f"{r['name']}: not used")
            continue
        limit = f" (max {r['max_hours']:g} h)" if r["max_hours"] else ""
        print(f"{r['name']}  |  leaves {r['depart']}, ends {r['return']}{limit}  |  "
              f"load {r['load']}/{r['capacity']}")
        print("-" * 72)
        for n, s in enumerate(r["stops"], start=1):
            latest = f" (plan by {s['latest']})" if s["latest"] else ""
            print(f"{n:>2}. {s['arrival']}  {s['customer']:<24} window {s['window']}{latest}  "
                  f"{s['quantity']:>2} boxes, {s['unload_min']} min stop")
            print(f"    {s['google_maps']}")
        print("-" * 72)
        print(f"    {r['km']:.1f} km, {r['drive_min']:.0f} min driving, "
              f"{r['shift_min']:.0f} min shift, cost {rupiah(r['cost'])}")

    print("=" * 72)
    if result["skipped"]:
        print(f"SKIPPED ORDERS ({len(result['skipped'])}), NOT DELIVERED:")
        for s in result["skipped"]:
            print(f"  {s['order_id']}  {s['customer']:<24} {s['quantity']:>2} boxes, "
                  f"window {s['window']}")
            print(f"       reason: {s['reason'].upper()}: {s['detail']}")
        print("=" * 72)
    print(f"TOTAL: {result['total_km']:.1f} km, {result['total_drive_min']:.0f} min driving, "
          f"{result['total_shift_min']:.0f} min of driver time, cost {rupiah(result['total_cost'])}")


if __name__ == "__main__":
    main()
