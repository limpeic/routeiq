"""Command-line route planner.

Usage (from the project root):
    .venv/bin/python solve.py
    .venv/bin/python solve.py --orders data/orders.csv --vehicles data/vehicles.csv --time-limit 10
    .venv/bin/python solve.py --date 2026-11-28        (a Saturday: weekend traffic)
    .venv/bin/python solve.py --no-traffic             (plain OSRM times)
    .venv/bin/python solve.py --objective distance     (shortest distance instead of lowest cost)
    .venv/bin/python solve.py --objective fastest      (last van back as early as possible)
    .venv/bin/python solve.py --objective balanced --balance 30   (0 = lowest cost ... 100 = fastest)
"""

import argparse
import datetime
import sys

from routeiq.orders import load_orders, load_vehicles
from routeiq.settings import (AT_RISK_TRAFFIC_WORSE_PCT, DEFAULT_SAFETY_BUFFER_MIN, DEFAULT_UNLOAD_MIN,
                              MAYBE_TRAFFIC_LIGHTER_PCT)
from routeiq.solver import DEFAULT_BALANCE, OBJECTIVE_LABELS, OBJECTIVES, solve
from routeiq.traffic import TrafficTable
from routeiq.travel import TravelMatrixError


# How each driver pay mode is shown in the van header.
PAY_LABELS = {
    "hourly_flexible": "paid hourly from departure",
    "hourly_fixed": "paid hourly from shift start",
    "daily": "paid per day",
}


def rupiah(amount):
    return "Rp " + f"{amount:,.0f}".replace(",", ".")


def start_plan_text(rd):
    """How a traffic round's search started, for the round line ('' if from scratch)."""
    if rd.get("start_plan") == "repaired":
        n = rd["start_plan_removed"]
        return f", started from a plan with {n} stop{'s' if n != 1 else ''} taken out"
    if rd.get("start_plan") == "unchanged":
        return ", started from a plan"
    if rd.get("start_plan") == "rejected":
        return ", start plan rejected"
    return ""


def balanced_lines(b):
    """The header lines for a balanced plan (result["balanced"])."""
    lines = [f"Objective: balanced {b['slider']} (0 = lowest cost, 100 = fastest)",
             f"  cost {b['cost_pct_above_best']:+.1f}% vs lowest cost ({rupiah(b['best_cost'])}), "
             f"last van back {b['finish_pct_above_best']:+.1f}% vs fastest "
             f"({b['best_finish_min']:.0f} min after the first shift start)"]
    if b["fallback"]:
        lines.append(f"  NOTE: {b['fallback']}")
    return lines


def main():
    parser = argparse.ArgumentParser(description="Plan delivery routes for the day.")
    parser.add_argument("--orders", default="data/orders.csv")
    parser.add_argument("--vehicles", default="data/vehicles.csv")
    parser.add_argument("--time-limit", type=int, default=5, help="solver seconds")
    parser.add_argument("--objective", choices=OBJECTIVES, default="cost",
                        help="what to minimize (cost, time and distance are always reported)")
    parser.add_argument("--balance", type=int, default=DEFAULT_BALANCE,
                        help="for --objective balanced: 0 = lowest cost ... 100 = fastest")
    parser.add_argument("--default-unload-min", type=int, default=DEFAULT_UNLOAD_MIN,
                        help="minutes per stop when an order's service_min is blank")
    parser.add_argument("--safety-buffer-min", type=int, default=DEFAULT_SAFETY_BUFFER_MIN,
                        help="plan each arrival at least this many minutes before its window ends")
    parser.add_argument("--date", type=datetime.date.fromisoformat, default=datetime.date.today(),
                        help="delivery date, YYYY-MM-DD (picks weekday or weekend traffic); default today")
    parser.add_argument("--traffic", default="data/traffic.csv", help="traffic factor table")
    parser.add_argument("--no-traffic", action="store_true", help="ignore traffic, use plain OSRM times")
    parser.add_argument("--at-risk-pct", type=int, default=AT_RISK_TRAFFIC_WORSE_PCT,
                        help="flag stops that would be late with traffic this %% worse (0 = off)")
    parser.add_argument("--maybe-pct", type=int, default=MAYBE_TRAFFIC_LIGHTER_PCT,
                        help="label skipped orders that would fit with traffic this %% lighter (0 = off)")
    args = parser.parse_args()

    try:
        orders = load_orders(args.orders)
        vehicles = load_vehicles(args.vehicles)
        traffic = None if args.no_traffic else TrafficTable.from_csv(args.traffic, args.date)
        result = solve(orders, vehicles, time_limit_seconds=args.time_limit,
                       default_unload_min=args.default_unload_min,
                       safety_buffer_min=args.safety_buffer_min, traffic=traffic,
                       at_risk_worse_pct=args.at_risk_pct, maybe_lighter_pct=args.maybe_pct,
                       objective=args.objective, balance=args.balance)
    except TravelMatrixError as exc:
        sys.exit(f"Travel times unavailable: {exc}")
    except ValueError as exc:  # a bad input file or value, e.g. include = "maybe"
        sys.exit(f"Cannot plan: {exc}")

    if not result["ok"]:
        sys.exit(result["message"])

    input_warnings = orders.attrs.get("warnings", []) + vehicles.attrs.get("warnings", [])
    if input_warnings:
        print("INPUT WARNINGS (check these in your files):")
        for w in input_warnings:
            print(f"  {w}")
    if result["balanced"] is None:
        print(f"Objective: {OBJECTIVE_LABELS[result['objective']]}")
    else:
        print("\n".join(balanced_lines(result["balanced"])))
    f = result["fastest"]
    if f:
        kept = "used pass 2's plan" if f["used_pass"] == 2 else "kept pass 1's plan (pass 2 found nothing cheaper)"
        print(f"Fastest: pass 1 found the last van can be back {f['first_pass_finish_min']:.0f} min after "
              f"the first shift start (cost {rupiah(f['first_pass_cost'])}); pass 2 looked for the "
              f"cheapest plan back by then; {kept}")
    print(f"Safety buffer: arrive at least {args.safety_buffer_min} min before each window ends")
    t = result["traffic"]
    if not t["enabled"]:
        print("Traffic: off (plain OSRM times)")
    else:
        print(f"Traffic: {args.date:%a %d %b %Y} ({t['day_type']}), factors from {args.traffic} "
              f"(placeholder guesses, calibrate them)")
        for rd in t["rounds"]:
            used = "  <- used" if (rd["pass"], rd["round"]) == (t["used_pass"], t["used_round"]) else ""
            careful = " (careful: heaviest traffic within 30 min)" if rd["careful"] else ""
            which = f"pass {rd['pass']} round" if result["fastest"] else "round"
            print(f"  {which} {rd['round']}{careful}: {'settled' if rd['settled'] else 'not settled'}, "
                  f"{rd['problems']} problems, {rd['skipped']} skipped, cost {rupiah(rd['cost'])}"
                  f"{start_plan_text(rd)}{used}")
        if not t["settled"]:
            print(f"  Times did not settle in {len(t['rounds'])} rounds; using the best re-timed round.")
    if not (result["skipped"] or result["not_planned"] or any(r["stops"] for r in result["routes"])):
        print("No orders to plan today.")
    for r in result["routes"]:
        print("=" * 72)
        if not r["used"]:
            print(f"{r['name']}: not used")
            continue
        limit = f" (max {r['max_hours']:g} h)" if r["max_hours"] else ""
        pay = PAY_LABELS[r["pay_mode"]]
        print(f"{r['name']}  |  leaves {r['depart']}, ends {r['return']}{limit}  |  "
              f"load {r['load']}/{r['capacity']}  |  {pay}")
        print("-" * 72)
        for n, s in enumerate(r["stops"], start=1):
            latest = f" (plan by {s['latest']})" if s["latest"] else ""
            print(f"{n:>2}. {s['arrival']}  {s['customer']:<24} window {s['window']}{latest}  "
                  f"{s['quantity']:>2} boxes, {s['unload_min']} min stop")
            print(f"    drive {s['drive_min']:.0f} min (traffic x{s['traffic_factor']:.2f}), "
                  f"area {s['area']}")
            if s["at_risk_late_min"] is not None:
                print(f"    AT RISK: {s['at_risk_late_min']} min late if traffic is "
                      f"{result['confidence']['at_risk_worse_pct']}% worse "
                      f"(window ends {s['window_end']})")
            if s["buffer_note"]:
                print(f"    {s['buffer_note']}, window ends {s['window_end']}")
            if s["wait_min"] >= 1:
                print(f"    arrives {s['arrived']}, wait {s['wait_min']:.0f} min "
                      f"(window opens {s['arrival']})")
            contact = "  ".join(x for x in (s["contact_name"], s["phone"]) if x)
            if contact:
                print(f"    contact: {contact}")
            if s["items"]:
                print(f"    items:   {s['items']}")
            if s["notes"]:
                print(f"    notes:   {s['notes']}")
            print(f"    {s['google_maps']}")
        e = r["end_leg"]
        print(f"    -> end point {r['return']}: drive {e['drive_min']:.0f} min "
              f"(traffic x{e['traffic_factor']:.2f})")
        print("-" * 72)
        print(f"    {r['km']:.1f} km, {r['drive_min']:.0f} min driving, "
              f"{r['shift_min']:.0f} min shift, cost {rupiah(r['cost'])}")

    print("=" * 72)
    if result["skipped"]:
        print(f"SKIPPED ORDERS ({len(result['skipped'])}), NOT DELIVERED:")
        for s in result["skipped"]:
            label = "  MAYBE (possible if traffic is light)" if s["maybe"] else ""
            print(f"  {s['order_id']}  {s['customer']:<24} {s['quantity']:>2} boxes, "
                  f"window {s['window']}{label}")
            print(f"       reason: {s['reason'].upper()}: {s['detail']}")
            if s["priority"] == "flexible":
                print("       flexible order: dropped before any must order")
        print("=" * 72)
    at_risk = [s for r in result["routes"] for s in r["stops"] if s["at_risk_late_min"] is not None]
    if at_risk:
        print(f"AT RISK ({len(at_risk)}), would be late if traffic is "
              f"{result['confidence']['at_risk_worse_pct']}% worse:")
        for s in at_risk:
            print(f"  {s['order_id']}  {s['customer']:<24} planned {s['arrival']}, "
                  f"window {s['window']}, {s['at_risk_late_min']} min late")
        print("=" * 72)
    if result["not_planned"]:
        print(f"NOT PLANNED TODAY ({len(result['not_planned'])}), include = no:")
        for s in result["not_planned"]:
            print(f"  {s['order_id']}  {s['customer']:<24} {s['quantity']:>2} boxes, "
                  f"window {s['window']}")
        print("=" * 72)
    if result["warnings"]:
        print("WARNINGS (the re-timed plan breaks these rules):")
        for w in result["warnings"]:
            print(f"  {w}")
        print("=" * 72)
    print(f"LAST VAN BACK: {result['last_return']} ({result['finish_min']:.0f} min after the first shift start)")
    print(f"TOTAL: {result['total_km']:.1f} km, {result['total_drive_min']:.0f} min driving, "
          f"{result['total_shift_min']:.0f} min of driver time, cost {rupiah(result['total_cost'])}")


if __name__ == "__main__":
    main()
