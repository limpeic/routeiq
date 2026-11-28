"""Check the web API: POST /api/plan and GET /api/health.

Run:  .venv/bin/python tests/check_api.py

Uses FastAPI's TestClient, which calls the app directly in this process (no
real server, no network), plus one real uvicorn server for the health check.
Every plan the API returns also goes through the shared invariants.
"""

import helpers  # offline travel times (first, before anything else)

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pandas as pd
import requests

from helpers import Checklist, check_plan, solve
from routeiq.orders import load_orders, load_vehicles

DATA = helpers.DATA
orders = load_orders(DATA / "orders.csv")
vehicles = load_vehicles(DATA / "vehicles.csv")
checks = Checklist()

try:
    import warnings
    # FastAPI's TestClient warns about its own use of httpx; not our code.
    warnings.filterwarnings("ignore", message=".*httpx.*")
    from fastapi.testclient import TestClient

    from routeiq.api import MAX_TIME_LIMIT_SECONDS, app
    client = TestClient(app)
except ImportError as exc:  # before the API exists: every scenario fails clearly
    client, MAX_TIME_LIMIT_SECONDS, import_error = None, 30, exc


def records(table):
    """A DataFrame as the JSON a browser would send: blanks become null."""
    return json.loads(table.to_json(orient="records"))


def body(orders_table=orders, vehicles_table=vehicles, **options):
    return {"orders": records(orders_table), "vehicles": records(vehicles_table), "options": options}


def post(payload, **kw):
    assert client is not None, f"routeiq.api is missing: {import_error}"
    return client.post("/api/plan", json=payload, **kw)


def plan_ok(payload, orders_table=orders, vehicles_table=vehicles):
    """POST, expect 200, and run the invariants on the plan."""
    response = post(payload)
    assert response.status_code == 200, (response.status_code, response.text[:500])
    return check_plan(response.json(), orders_table, vehicles_table)


def problems_of(response):
    assert response.status_code == 400, (response.status_code, response.text[:300])
    data = response.json()
    assert data["error"] in ("invalid_input", "invalid_request"), data
    assert isinstance(data["problems"], list) and data["problems"], data
    return data


with checks("1. normal: GET /api/health answers ok"):
    assert client is not None, f"routeiq.api is missing: {import_error}"
    response = client.get("/api/health")
    assert response.status_code == 200 and response.json()["status"] == "ok", response.text

with checks("2. normal: the sample plan matches solve() and keeps the invariants"):
    api = plan_ok(body(traffic=False, time_limit_seconds=2))
    direct = solve(orders, vehicles, time_limit_seconds=2)
    assert api["total_cost"] == direct["total_cost"] == 506_893, (api["total_cost"], direct["total_cost"])
    assert [[s["order_id"] for s in r["stops"]] for r in api["routes"]] == \
           [[s["order_id"] for s in r["stops"]] for r in direct["routes"]]

with checks("3. normal: options reach the solver (objective, traffic, date)"):
    dist = plan_ok(body(traffic=False, objective="distance", time_limit_seconds=2))
    assert dist["objective"] == "distance" and round(dist["total_km"], 1) == 80.5, dist["total_km"]
    weekday = plan_ok(body(traffic=True, date="2026-11-25", time_limit_seconds=2))
    assert weekday["traffic"]["day_type"] == "weekday" and weekday["total_cost"] == 550_453, weekday["total_cost"]
    weekend = plan_ok(body(traffic=True, date="2026-11-28", time_limit_seconds=2))
    assert weekend["traffic"]["day_type"] == "weekend", weekend["traffic"]

with checks("4. normal: strict JSON (no NaN), phones keep their leading 0 and +62"):
    response = post(body(traffic=False, time_limit_seconds=1))
    json.loads(response.text, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(f"not JSON: {c}")))
    phones = {s["order_id"]: s["phone"] for r in response.json()["routes"] for s in r["stops"]}
    assert phones["O01"] == "0812-0000-0101" and phones["O03"] == "+62 812-0000-0103", phones

with checks("5. boundary: 0 orders gives an empty plan"):
    empty = plan_ok(body(orders.iloc[0:0], traffic=False, time_limit_seconds=1), orders.iloc[0:0])
    assert empty["total_cost"] == 0 and not any(r["used"] for r in empty["routes"])

with checks("6. boundary: time limit and balance at and past their limits"):
    plan_ok(body(orders.iloc[0:2], traffic=False, time_limit_seconds=1), orders.iloc[0:2])
    for bad in (0, MAX_TIME_LIMIT_SECONDS + 1, 2.5):
        data = problems_of(post(body(traffic=False, time_limit_seconds=bad)))
        assert any("time_limit_seconds" in p for p in data["problems"]), data
    for ok in (0, 100):
        plan_ok(body(orders.iloc[0:2], traffic=False, objective="balanced", balance=ok, time_limit_seconds=1),
                orders.iloc[0:2])
    assert any("balance" in p for p in problems_of(post(body(objective="balanced", balance=101)))["problems"])

with checks("7. edge: numbers sent as text, and extra order fields, are accepted"):
    texty = [dict(o, lat=str(o["lat"]), lng=str(o["lng"]), quantity=str(o["quantity"]), colour="red")
             for o in records(orders.iloc[0:3])]
    plan_ok({"orders": texty, "vehicles": records(vehicles), "options": {"traffic": False, "time_limit_seconds": 1}},
            orders.iloc[0:3])

with checks("8. invalid input: duplicate IDs and swapped lat/lng give the CLI's messages as a list"):
    dupes = orders.copy()
    dupes.loc[dupes["order_id"] == "O05", "order_id"] = "O04"
    dupes.loc[dupes["order_id"] == "O01", ["lat", "lng"]] = [106.8209, -6.1951]
    data = problems_of(post(body(dupes)))
    assert data["error"] == "invalid_input", data
    assert "order_id O04 is used by 2 orders (each must be unique)" in data["problems"], data
    assert any(p.startswith("Order O01:") and "look swapped" in p for p in data["problems"]), data

with checks("9. invalid input: missing vehicles, not JSON, orders not a list"):
    for payload in ({"orders": records(orders)}, {"orders": "O01", "vehicles": []}):
        data = problems_of(post(payload))
        assert data["error"] == "invalid_request", data
    data = problems_of(client.post("/api/plan", content="not json", headers={"content-type": "application/json"}))
    assert data["error"] == "invalid_request", data
    assert all("vehicles" in p or "orders" in p or "JSON" in p for p in
               problems_of(post({"orders": records(orders)}))["problems"])

with checks("10. invalid input: unknown objective, bad date, unknown option"):
    data = problems_of(post(body(objective="cheapest", date="25/11/2026", objectve="cost")))
    joined = " | ".join(data["problems"])
    assert "objective must be one of cost, distance, fastest, balanced" in joined, joined
    assert "date '25/11/2026' is not a date like 2026-11-25" in joined, joined
    assert "unknown option 'objectve'" in joined, joined

with checks("11. failure: travel times unavailable gives 503 with the reason"):
    with tempfile.TemporaryDirectory() as tmp:
        empty_cache = Path(tmp) / "empty.json"
        empty_cache.write_text(json.dumps({"trips": {}}))
        real = os.environ["ROUTEIQ_TRAVEL_CACHE"]
        os.environ["ROUTEIQ_TRAVEL_CACHE"] = str(empty_cache)
        try:
            response = post(body(traffic=False, time_limit_seconds=1))
        finally:
            os.environ["ROUTEIQ_TRAVEL_CACHE"] = real
    assert response.status_code == 503, (response.status_code, response.text[:300])
    data = response.json()
    assert data["error"] == "travel_unavailable" and "no saved travel time" in data["message"], data

with checks("12. integration: a real uvicorn server answers /api/health"):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "routeiq.api:app", "--port", str(port)],
                              cwd=helpers.ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for _ in range(50):
            try:
                answer = requests.get(f"http://127.0.0.1:{port}/api/health", timeout=1)
                break
            except requests.ConnectionError:
                time.sleep(0.2)
        else:
            raise AssertionError(f"server did not start: {server.stderr.read1().decode()[:300] if server.poll() is not None else ''}")
        assert answer.status_code == 200 and answer.json()["status"] == "ok", answer.text
    finally:
        server.terminate()
        server.wait(timeout=10)

with checks("13. normal: GET /api/options lists the objectives as the page shows them, Cheapest is the default"):
    assert client is not None, f"routeiq.api is missing: {import_error}"
    response = client.get("/api/options")
    assert response.status_code == 200, (response.status_code, response.text[:300])
    data = response.json()
    names = [o["name"] for o in data["objectives"]]
    # The three main buttons in order, then Shortest distance under Advanced (decision G).
    assert names == ["cost", "balanced", "fastest", "distance"], names
    assert [o["name"] for o in data["objectives"] if o["default"]] == ["cost"], data["objectives"]
    assert [o["label"] for o in data["objectives"]] == ["Cheapest", "Balanced", "Fastest", "Shortest distance"]
    assert [o["advanced"] for o in data["objectives"]] == [False, False, False, True], data["objectives"]
    d = data["defaults"]
    assert (d["objective"], d["time_limit_seconds"], d["safety_buffer_min"], d["traffic"], d["balance"]) == \
           ("cost", 5, 15, True, 50), d

with checks("14. normal: each objective has its own waiting message"):
    messages = {o["name"]: o["waiting_message"] for o in client.get("/api/options").json()["objectives"]}
    assert messages["cost"] == messages["distance"] == "Planning routes, usually 5 to 40 seconds", messages
    assert messages["fastest"] == ("Finding the earliest finish, then the cheapest plan that keeps it, "
                                   "usually 10 to 60 seconds"), messages
    assert messages["balanced"] == ("Balanced first plans the cheapest and the fastest routes to compare "
                                    "against, usually 20 to 100 seconds"), messages

checks.finish(lambda: f"API check OK: health, sample plan Rp {api['total_cost']:,} via POST /api/plan, "
                      f"options, bad input as 400 problem lists, travel failure as 503, real server")
