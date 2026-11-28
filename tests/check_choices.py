"""Check "Compare with other options": POST /api/plan/choices.

Run:  .venv/bin/python tests/check_choices.py

The owner plans with one objective first (Cheapest, Balanced or Fastest;
Shortest distance or a slider value under Advanced). "Compare" then sends
that plan's id, and the answer has three cards (cost, balanced at 50,
fastest), each a full plan with its labels and route lines. Saved plans of
the same day are reused, so only what's missing is planned:
  - after Cheapest: fastest (2 searches) and balanced (1);
  - after Fastest: cheapest (1) and balanced (1);
  - after Balanced 50: nothing (balanced saved both when it was planned).
same_as says which cards are the same plan as an earlier card (same stops in
the same order for every van), so the page can say "Same plan as Cheapest".
"""

import helpers  # offline travel times, a throwaway database (first)

import json
import warnings

from helpers import Checklist, check_plan, solve
from routeiq.orders import load_orders, load_vehicles
from routeiq.travel import TravelMatrixError

warnings.filterwarnings("ignore", message=".*httpx.*")
from fastapi.testclient import TestClient  # noqa: E402

import routeiq.api as api  # noqa: E402

DATA = helpers.DATA
orders = load_orders(DATA / "orders.csv")
vehicles = load_vehicles(DATA / "vehicles.csv")
flexible = load_orders(DATA / "orders_flexible.csv")
client = TestClient(api.app)
checks = Checklist()
CARDS = ("cost", "balanced", "fastest")


def records(table):
    return json.loads(table.to_json(orient="records"))


def plan(day=orders, **options):
    options = {"traffic": False, "time_limit_seconds": 2, **options}
    response = client.post("/api/plan", json={"orders": records(day), "vehicles": records(vehicles),
                                              "options": options})
    assert response.status_code == 200, (response.status_code, response.text[:300])
    return response.json()


def choices(plan_id):
    response = client.post("/api/plan/choices", json={"plan_id": plan_id})
    assert response.status_code == 200, (response.status_code, response.text[:300])
    return response.json()


def stops(result):
    return [[s["order_id"] for s in r["stops"]] for r in result["routes"]]


def expected_same_as(answer):
    """same_as worked out here: each card (and "yours") points to the first
    earlier card with the same stops."""
    shown = [(name, answer["cards"][name]) for name in CARDS]
    if answer["yours"] is not None:
        shown.append(("yours", answer["yours"]))
    same = {}
    for i, (name, result) in enumerate(shown):
        for earlier, other in shown[:i]:
            if earlier not in same and stops(other) == stops(result):
                same[name] = earlier
                break
    return same


with checks("11. normal: GET /api/options has a compare waiting message for each first choice"):
    info = client.get("/api/options").json()
    messages = info.get("compare_waiting_messages", {})
    assert set(messages) == {"cost", "fastest", "balanced", "other"}, messages
    assert all(isinstance(m, str) and m for m in messages.values()), messages

with checks("1. normal: after Cheapest, compare plans fastest (2 searches) and balanced (1)"):
    cheapest = plan(date="2026-12-01")
    answer = choices(cheapest["plan_id"])
    assert answer["made"] == ["fastest", "balanced"], answer["made"]
    assert answer["cards"]["cost"]["plan_id"] == cheapest["plan_id"], "the first plan is reused as its card"
    assert answer["cards"]["fastest"]["search"]["solves"] == 2, answer["cards"]["fastest"]["search"]
    assert answer["cards"]["balanced"]["search"]["solves"] == 1, answer["cards"]["balanced"]["search"]
    assert answer["cards"]["balanced"]["balanced"]["slider"] == 50, answer["cards"]["balanced"]["balanced"]
    assert answer["yours"] is None, "Cheapest is one of the three cards"

with checks("2. normal: on the sample all three cards are the same plan (late windows pin the finish)"):
    assert answer["same_as"] == {"balanced": "cost", "fastest": "cost"}, answer["same_as"]
    assert {answer["cards"][c]["total_cost"] for c in CARDS} == {506_893}

with checks("13. invariants: every card keeps every rule, has route lines and is saved"):
    for name in CARDS:
        card = answer["cards"][name]
        check_plan(card, orders, vehicles)
        assert all(r["line"] for r in card["routes"] if r["used"]), name
        saved = client.get(f"/api/plans/{card['plan_id']}").json()["plan"]
        assert stops(saved) == stops(card) and saved["total_cost"] == card["total_cost"], name

with checks("6. normal: comparing again plans nothing new"):
    again = choices(cheapest["plan_id"])
    assert again["made"] == [], again["made"]
    assert {c: again["cards"][c]["plan_id"] for c in CARDS} == {c: answer["cards"][c]["plan_id"] for c in CARDS}

with checks("3. normal: flexible demo after Fastest: plans cheapest and balanced; cards differ where plans differ"):
    fast = plan(flexible, objective="fastest", date="2026-12-01")
    flex = choices(fast["plan_id"])
    assert flex["made"] == ["cost", "balanced"], flex["made"]
    assert flex["cards"]["cost"]["search"]["solves"] == 1 and flex["cards"]["balanced"]["search"]["solves"] == 1
    assert flex["same_as"] == expected_same_as(flex), (flex["same_as"], expected_same_as(flex))
    assert flex["same_as"].get("fastest") != "cost" and flex["same_as"].get("balanced") != "cost", flex["same_as"]
    assert flex["cards"]["cost"]["total_cost"] < flex["cards"]["fastest"]["total_cost"]
    assert flex["cards"]["fastest"]["finish_min"] < flex["cards"]["cost"]["finish_min"]

with checks("7. integration: the cards are exactly what solve() plans for each objective"):
    common = dict(time_limit_seconds=2, maybe_lighter_pct=25, at_risk_worse_pct=25)
    direct = {"cost": solve(flexible, vehicles, objective="cost", **common),
              "fastest": solve(flexible, vehicles, objective="fastest", **common)}
    direct["balanced"] = solve(flexible, vehicles, objective="balanced", balance=50, **common,
                               references={"cost": direct["cost"], "fastest": direct["fastest"]})
    for name in CARDS:
        assert (stops(flex["cards"][name]), flex["cards"][name]["total_cost"]) == \
               (stops(direct[name]), direct[name]["total_cost"]), name

with checks("4. normal: after Balanced 50, nothing is planned: its comparison plans were saved with labels"):
    bal = plan(flexible, objective="balanced", balance=50, date="2026-12-02", at_risk_pct=30, maybe_pct=20)
    after_bal = choices(bal["plan_id"])
    assert after_bal["made"] == [], after_bal["made"]
    assert after_bal["cards"]["balanced"]["plan_id"] == bal["plan_id"]
    for name in CARDS:
        assert after_bal["cards"][name]["confidence"] == {"at_risk_worse_pct": 30, "maybe_lighter_pct": 20}, (
            name, after_bal["cards"][name]["confidence"])

with checks("5. normal: Advanced choices: compare adds the three cards, and the first plan as 'yours'"):
    dist = plan(flexible, objective="distance", date="2026-12-03")
    after_dist = choices(dist["plan_id"])
    assert after_dist["made"] == ["cost", "fastest", "balanced"], after_dist["made"]
    assert after_dist["yours"]["plan_id"] == dist["plan_id"] and after_dist["yours"]["objective"] == "distance"
    assert after_dist["same_as"] == expected_same_as(after_dist), after_dist["same_as"]
    slider = plan(flexible, objective="balanced", balance=70, date="2026-12-04")
    after_slider = choices(slider["plan_id"])
    assert after_slider["made"] == ["balanced"], after_slider["made"]  # cost and fastest saved by balanced 70
    assert after_slider["yours"]["balanced"]["slider"] == 70
    assert after_slider["cards"]["balanced"]["balanced"]["slider"] == 50

with checks("8. edge: a saved plan with other label settings is not used as a card"):
    plan(date="2026-12-05", at_risk_pct=10)                   # cheapest, AT RISK at 10%
    bal25 = plan(objective="balanced", balance=50, date="2026-12-05")
    assert bal25["balanced"]["reused"] == ["cost"], bal25["balanced"]  # fine for balanced's own comparison
    labelled = choices(bal25["plan_id"])
    assert labelled["cards"]["cost"]["confidence"]["at_risk_worse_pct"] == 25, labelled["cards"]["cost"]["confidence"]
    assert labelled["made"] == ["cost"], labelled["made"]

with checks("12. regression: balanced's own plan is unchanged (sample Rp 506.893, back 12:10, 4 searches)"):
    b = solve(orders, vehicles, time_limit_seconds=2, objective="balanced", balance=50)
    assert (b["total_cost"], b["last_return"], b["search"]["solves"]) == (506_893, "12:10", 4), (
        b["total_cost"], b["last_return"], b["search"])

with checks("9. invalid input: missing, malformed or unknown plan ids"):
    for payload, status in [({}, 400), ({"plan_id": "abc"}, 400), ({"plan_id": 1.5}, 400), ({"plan_id": True}, 400),
                            ([], 400), ({"plan_id": 999_999}, 404)]:
        response = client.post("/api/plan/choices", json=payload)
        assert response.status_code == status, (payload, response.status_code, response.text[:200])
        assert response.json()["error"] in ("invalid_request", "not_found"), response.text[:200]

with checks("10. failure: OSRM down while comparing gives 503; the first plan is still there"):
    first = plan(date="2026-12-06")
    real_solve = api.solve

    def down(*args, **kwargs):
        raise TravelMatrixError("could not connect to the OSRM server (test)")

    api.solve = down
    try:
        response = client.post("/api/plan/choices", json={"plan_id": first["plan_id"]})
    finally:
        api.solve = real_solve
    assert response.status_code == 503 and response.json()["error"] == "travel_unavailable", response.text[:200]
    assert client.get(f"/api/plans/{first['plan_id']}").status_code == 200

with checks("14. failure: when no plan exists, the 422 answer gives the solver's reason (plan and compare)"):
    first = plan(date="2026-12-07")
    api.solve = lambda *args, **kwargs: {"ok": False, "message": "test reason: no plan"}
    try:
        responses = [client.post("/api/plan", json={"orders": records(orders), "vehicles": records(vehicles),
                                                    "options": {"traffic": False}}),
                     client.post("/api/plan/choices", json={"plan_id": first["plan_id"]})]
    finally:
        api.solve = real_solve
    for response in responses:
        assert response.status_code == 422 and response.json() == {
            "error": "no_plan", "message": "test reason: no plan"}, (response.status_code, response.text[:200])

checks.finish(lambda: f"Choices check OK: sample after Cheapest made {answer['made']}, all the same plan; "
                      f"flexible after Fastest made {flex['made']}, same_as {flex['same_as']}; "
                      f"after Balanced nothing to plan")
