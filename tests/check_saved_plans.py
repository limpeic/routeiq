"""Check saving plans in SQLite: GET /api/plans, GET /api/plans/{id}, and
balanced reusing saved lowest-cost and fastest plans.

Run:  .venv/bin/python tests/check_saved_plans.py

Every plan the API makes is saved with its request (orders, vans, options).
Balanced needs a lowest-cost and a fastest plan of the same day to compare
against. They are saved too (as hidden "reference" rows), so moving the
slider plans only balanced itself. A saved plan is reused only when every
input that changes routes is the same: orders, vans, the traffic table, date,
traffic on/off, safety buffer, unload time and time limit. The slider and the
label percentages (at risk, maybe) don't change routes, so they don't matter.
"""

import helpers  # offline travel times, and a temporary database for the checks (first)

import json
import os
import sqlite3
import tempfile
import warnings
from pathlib import Path

from helpers import Checklist, check_plan, solve
from routeiq.orders import load_orders, load_vehicles

warnings.filterwarnings("ignore", message=".*httpx.*")
from fastapi.testclient import TestClient  # noqa: E402

import routeiq.api as api  # noqa: E402

DATA = helpers.DATA
orders = load_orders(DATA / "orders.csv")
vehicles = load_vehicles(DATA / "vehicles.csv")
checks = Checklist()
client = TestClient(api.app)
# A fresh, empty database just for this check.
tmp = tempfile.TemporaryDirectory()
DB = Path(tmp.name) / "plans.db"
os.environ["ROUTEIQ_DB_PATH"] = str(DB)


def records(table):
    return json.loads(table.to_json(orient="records"))


def body(orders_table=orders, vehicles_table=vehicles, **options):
    options = {"traffic": False, "time_limit_seconds": 1, **options}
    return {"orders": records(orders_table), "vehicles": records(vehicles_table), "options": options}


def post(payload):
    response = client.post("/api/plan", json=payload)
    assert response.status_code == 200, (response.status_code, response.text[:400])
    return response.json()


def routes(result):
    return [[s["order_id"] for s in r["stops"]] for r in result["routes"]]


def rows():
    with sqlite3.connect(DB) as db:
        return db.execute("SELECT COUNT(*) FROM plans").fetchone()[0]


with checks("11. boundary: an empty database lists no plans"):
    response = client.get("/api/plans")
    assert response.status_code == 200 and response.json() == {"plans": []}, response.text[:300]

with checks("1. normal: a plan is saved; GET /api/plans/{id} gives it back with its request"):
    first = post(body(date="2026-11-25"))
    assert isinstance(first.get("plan_id"), int), list(first)
    saved = client.get(f"/api/plans/{first['plan_id']}").json()
    assert saved["id"] == first["plan_id"] and saved["kind"] == "plan", {k: saved.get(k) for k in ("id", "kind")}
    assert saved["plan"] == first, "the saved plan differs from the answer"
    assert saved["request"]["orders"] == records(orders), "saved orders differ"
    assert saved["request"]["vehicles"] == records(vehicles), "saved vehicles differ"
    assert saved["request"]["options"]["date"] == "2026-11-25" and saved["request"]["options"]["objective"] == "cost"
    assert saved["created_at"], saved

with checks("13. invariants: a plan read back from the database keeps every rule"):
    check_plan(saved["plan"], orders, vehicles)

with checks("2. normal: GET /api/plans lists plans newest first with a summary"):
    second = post(body(objective="distance", date="2026-11-25"))
    listed = client.get("/api/plans").json()["plans"]
    assert [p["id"] for p in listed] == [second["plan_id"], first["plan_id"]], listed
    top = listed[0]
    assert (top["objective"], top["date"], top["orders"], top["delivered"], top["skipped"]) == \
           ("distance", "2026-11-25", 11, 11, 0), top
    assert top["total_cost"] == second["total_cost"] and top["total_km"] == second["total_km"], top
    assert top["last_return"] == second["last_return"] and "plan" not in top, top

with checks("3. normal: the upload endpoint saves its plans too"):
    with open(DATA / "orders.csv", "rb") as o, open(DATA / "vehicles.csv", "rb") as v:
        response = client.post("/api/plan/upload", files={"orders_file": ("orders.csv", o), "vehicles_file": (
            "vehicles.csv", v)}, data={"options": json.dumps({"traffic": False, "time_limit_seconds": 1})})
    assert response.status_code == 200, response.text[:300]
    uploaded = response.json()
    assert client.get(f"/api/plans/{uploaded['plan_id']}").json()["plan"] == uploaded

with checks("4. normal: the first balanced plan makes its references; moving the slider reuses them"):
    day = dict(date="2026-11-26", time_limit_seconds=2)
    b50 = post(body(objective="balanced", balance=50, **day))
    assert b50["balanced"]["reused"] == [] and b50["search"]["solves"] == 1 + 1 + 2, (
        b50["balanced"], b50["search"])               # balanced + lowest cost + fastest's 2 passes
    b80 = post(body(objective="balanced", balance=80, **day))
    assert b80["balanced"]["reused"] == ["cost", "fastest"], b80["balanced"]
    assert b80["search"]["solves"] == 1, b80["search"]  # only balanced's own search
    # Exactly the plan solve() makes with the references made by the first request.
    refs = {"cost": solve(orders, vehicles, time_limit_seconds=2, objective="cost", at_risk_worse_pct=0,
                          maybe_lighter_pct=0),
            "fastest": solve(orders, vehicles, time_limit_seconds=2, objective="fastest", at_risk_worse_pct=0,
                             maybe_lighter_pct=0)}
    direct = solve(orders, vehicles, time_limit_seconds=2, objective="balanced", balance=80, references=refs)
    assert (routes(b80), b80["total_cost"]) == (routes(direct), direct["total_cost"])

with checks("2b. normal: references are saved but not listed"):
    listed = client.get("/api/plans").json()["plans"]
    assert [p["objective"] for p in listed[:2]] == ["balanced", "balanced"], listed[:2]
    assert len(listed) == 5 and rows() == 7, (len(listed), rows())  # + the lowest-cost and fastest references

with checks("5. normal: a lowest-cost plan the owner asked for is reused as balanced's reference"):
    day = dict(date="2026-11-27", time_limit_seconds=2)
    post(body(objective="cost", **day))
    b = post(body(objective="balanced", balance=50, **day))
    assert b["balanced"]["reused"] == ["cost"] and b["search"]["solves"] == 1 + 2, (b["balanced"], b["search"])

with checks("7. edge: the slider and the label percentages don't stop reuse"):
    b = post(body(objective="balanced", balance=20, at_risk_pct=10, maybe_pct=0, date="2026-11-27",
                  time_limit_seconds=2))
    assert b["balanced"]["reused"] == ["cost", "fastest"], b["balanced"]

with checks("6. edge: anything that changes routes stops reuse"):
    changed_order = orders.copy()
    changed_order.loc[0, "quantity"] = int(changed_order.loc[0, "quantity"]) + 1
    renamed_van = vehicles.copy()
    renamed_van.loc[0, "cost_per_km"] = float(renamed_van.loc[0, "cost_per_km"]) + 1
    base = dict(objective="balanced", balance=50, date="2026-11-27", time_limit_seconds=2)
    for name, payload in [
            ("an order's boxes", body(changed_order, **base)),
            ("a van's cost per km", body(orders, renamed_van, **base)),
            ("the time limit", body(**{**base, "time_limit_seconds": 3})),
            ("the safety buffer", body(**base, safety_buffer_min=20)),
            ("the unload time", body(**base, default_unload_min=12)),
            ("traffic on", body(**{**base, "traffic": True})),
    ]:
        assert post(payload)["balanced"]["reused"] == [], name

with checks("6b. edge: with traffic, the date and the traffic table matter"):
    base = dict(objective="balanced", balance=50, traffic=True, time_limit_seconds=2)
    post(body(**base, date="2026-11-25"))  # Wednesday
    assert post(body(**{**base, "balance": 60}, date="2026-11-25"))["balanced"]["reused"] == ["cost", "fastest"]
    assert post(body(**base, date="2026-11-24"))["balanced"]["reused"] == [], "another day"
    text = (DATA / "traffic.csv").read_text()
    assert "all,weekday,06:00,10:00,3.0" in text and "all,weekend,20:00,24:00,1.3" in text
    real_table = api.TRAFFIC_TABLE
    for name, edited_text, reused in [
            ("a comment added", "# calibrated later\n" + text, ["cost", "fastest"]),
            ("a weekend factor changed", text.replace("all,weekend,20:00,24:00,1.3", "all,weekend,20:00,24:00,1.4"),
             ["cost", "fastest"]),
            ("a weekday factor changed", text.replace("all,weekday,06:00,10:00,3.0", "all,weekday,06:00,10:00,3.5"),
             [])]:
        edited = Path(tmp.name) / "traffic.csv"
        edited.write_text(edited_text)
        api.TRAFFIC_TABLE = edited
        try:
            got = post(body(**base, date="2026-11-25"))["balanced"]["reused"]
        finally:
            api.TRAFFIC_TABLE = real_table
        assert got == reused, (name, got)

with checks("8. invalid input: unknown or malformed plan IDs give 404"):
    for bad in ("999999", "abc", "-1", "1.5"):
        response = client.get(f"/api/plans/{bad}")
        assert response.status_code == 404 and response.json()["error"] == "not_found", (bad, response.text[:200])

with checks("9. failure: requests that fail save nothing"):
    before = rows()
    bad = orders.copy()
    bad.loc[0, "lat"] = 106.8   # outside Jakarta
    assert client.post("/api/plan", json=body(bad)).status_code == 400
    assert client.post("/api/plan", json=body(options_typo=1)).status_code == 400
    too_full = orders.assign(quantity=10_000)
    response = client.post("/api/plan", json=body(too_full.iloc[0:1]))
    assert rows() == before + (1 if response.status_code == 200 else 0), (response.status_code, rows(), before)

with checks("10. boundary: the list's limit (default 50, from 1 to 500)"):
    assert len(client.get("/api/plans?limit=1").json()["plans"]) == 1
    for bad in ("0", "501", "x"):
        response = client.get(f"/api/plans?limit={bad}")
        assert response.status_code == 400 and "limit" in response.json()["problems"][0], (bad, response.text[:200])

with checks("12. integration: the plans stay in the database file (a new connection sees them)"):
    with sqlite3.connect(DB) as db:
        kinds = dict(db.execute("SELECT kind, COUNT(*) FROM plans GROUP BY kind").fetchall())
    assert kinds.get("plan", 0) >= 10 and kinds.get("reference", 0) >= 4, kinds

with checks("15. integration: plans saved at the same time from several threads all get their own id"):
    from concurrent.futures import ThreadPoolExecutor
    before = rows()
    with ThreadPoolExecutor(4) as pool:
        ids = list(pool.map(lambda i: post(body(orders.iloc[0:i + 1], date="2026-11-30"))["plan_id"], range(4)))
    assert len(set(ids)) == 4 and rows() == before + 4, (ids, rows(), before)

with checks("14. edge: the checks never write the app's own database"):
    assert not (helpers.ROOT / "data" / "routeiq.db").exists() or os.environ["ROUTEIQ_DB_PATH"] != str(
        helpers.ROOT / "data" / "routeiq.db")
    assert "routeiq.db" in (helpers.ROOT / ".gitignore").read_text() or "*.db" in (
        helpers.ROOT / ".gitignore").read_text(), ".gitignore doesn't list the database"

checks.finish(lambda: f"Saved plans check OK: {rows()} rows; balanced slider moves reuse the saved lowest-cost "
                      f"and fastest plans (1 search instead of 4)")
