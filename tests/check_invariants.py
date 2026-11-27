"""Check the checker: the shared invariants really catch broken plans.

Run:  .venv/bin/python tests/check_invariants.py

Every check runs helpers.check_plan() on every plan it makes. That is only
worth something if check_plan() fails on a bad plan. So take a good plan,
break it in each way the invariants cover, and make sure each break is caught
BY THE RIGHT RULE (each failure message starts with "[rule N]").
"""

import helpers  # offline travel times (first, before anything else)

import copy

from helpers import check_plan, solve
from routeiq.orders import load_orders, load_vehicles
from routeiq.solver import order_window

orders = load_orders(helpers.DATA / "orders.csv")
vehicles = load_vehicles(helpers.DATA / "vehicles.csv")
good = solve(orders, vehicles, time_limit_seconds=2)   # passes the invariants (via the wrapper)
one_order = orders[orders["order_id"] == "O11"]
good_one = solve(one_order, vehicles, time_limit_seconds=1)  # one van used, one idle
caught = []


def must_fail(rule, description, change, plan=good, orders=orders, vehicles=vehicles):
    bad = copy.deepcopy(plan)
    change(bad)
    try:
        check_plan(bad, orders, vehicles)
    except AssertionError as exc:
        assert f"[rule {rule}]" in str(exc), f"{description}: caught by the wrong rule: {exc}"
        caught.append(description)
        return
    raise AssertionError(f"check_plan missed: {description}")


def van2(plan):
    return plan["routes"][1]


by_id = orders.set_index("order_id", drop=False)
# A Van 2 stop whose window has a start and an end, to break on either side.
windowed = next(k for k, s in enumerate(van2(good)["stops"])
                if 0 < order_window(by_id.loc[s["order_id"]])[0] and order_window(by_id.loc[s["order_id"]])[1] < 86400)
w_start, w_end, _ = order_window(by_id.loc[van2(good)["stops"][windowed]["order_id"]])

# Rule 1: each order exactly once.
must_fail(1, "an order lost", lambda p: van2(p)["stops"].pop())
must_fail(1, "an order delivered twice", lambda p: p["routes"][0]["stops"].append(van2(p)["stops"][0]))
must_fail(1, "an order both delivered and skipped",
          lambda p: p["skipped"].append({**van2(p)["stops"][0], "reason": "capacity"}))
must_fail(1, "an included order listed as not planned",
          lambda p: p["not_planned"].append({"order_id": van2(p)["stops"][0]["order_id"]}))
must_fail(1, "a skipped order with no reason",
          lambda p: p["skipped"].append({"order_id": van2(p)["stops"].pop()["order_id"], "reason": ""}))
# Rule 2: capacity.
small = vehicles.copy()
small.loc[1, "capacity"] = van2(good)["load"] - 1
must_fail(2, "a van over capacity", lambda p: None, vehicles=small)
must_fail(2, "a load that doesn't match the stops", lambda p: van2(p).update(load=van2(p)["load"] + 1))
# Rule 3: the real window, on either side.
must_fail(3, "a stop after its window ends", lambda p: van2(p)["stops"][windowed].update(arrival_s=w_end + 60))
must_fail(3, "a stop before its window opens", lambda p: van2(p)["stops"][windowed].update(arrival_s=w_start - 60))
# Rule 4: shift (07:00-17:00) and hourly_fixed departure.
must_fail(4, "leaving before the shift", lambda p: van2(p).update(depart_s=6 * 3600))
must_fail(4, "back after the shift", lambda p: van2(p).update(return_s=17 * 3600 + 60))
must_fail(4, "hourly_fixed not leaving at shift start", lambda p: None,
          vehicles=vehicles.assign(pay_mode=["hourly_fixed", "daily"]))
# Rule 5: max hours (Van 1 works about 1.4 h; give it a 1 h limit).
must_fail(5, "over max hours", lambda p: None, vehicles=vehicles.assign(max_hours=[1, None]))
# Rule 6: times run forwards.
must_fail(6, "a stop starting before the van can drive there",
          lambda p: van2(p)["stops"][1].update(drive_min=van2(p)["stops"][1]["drive_min"] + 30))
must_fail(6, "a negative wait", lambda p: van2(p)["stops"][0].update(wait_min=-5))
must_fail(6, "back before the last stop is done", lambda p: van2(p).update(return_s=van2(p)["stops"][-1]["arrival_s"]))
# Rule 7: unused vans and totals.
idle = next(k for k, r in enumerate(good_one["routes"]) if not r["used"])
must_fail(7, "an unused van with a cost",
          lambda p: (p["routes"][idle].update(cost=5), p.update(total_cost=p["total_cost"] + 5)),
          plan=good_one, orders=one_order)
must_fail(7, "totals that don't add up", lambda p: p.update(total_cost=p["total_cost"] + 1))
# Rule 8: no search stopped at its time cap (checks use a solution limit).
must_fail(8, "a search that stopped at the time cap", lambda p: p["search"].update(time_capped=1))

print(f"Invariants check OK: each of {len(caught)} ways of breaking a good plan is caught by the right rule")
