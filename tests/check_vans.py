"""Check "My vans": vans saved once in the database and reused for every plan.

Run:  .venv/bin/python tests/check_vans.py

Endpoints:
    GET    /api/vans                 the saved vans, in order, each with "available"
    POST   /api/vans                 add a van (the vehicles.csv columns, plus "available")
    PUT    /api/vans/{vehicle_id}    change a van (also its ID, and the "available today" switch)
    DELETE /api/vans/{vehicle_id}    remove a van
    POST   /api/vans/import          a CSV or Excel vans file, merged by van ID: new IDs
                                     are added (available), known IDs updated (their
                                     switch kept), vans not in the file kept
A plan (POST /api/plan/upload) takes its vans from, in this order: a vans file
sent with the plan (a one-off, not saved), a filled-in vehicles sheet in the
orders workbook, or the saved vans that are available today.
"""

import helpers  # offline travel times, a throwaway database (first)

import io
import json
import sqlite3
import warnings

from helpers import Checklist, check_plan, records
from routeiq.orders import load_orders, load_vehicles

warnings.filterwarnings("ignore", message=".*httpx.*")
from fastapi.testclient import TestClient  # noqa: E402

import routeiq.api as api  # noqa: E402

DATA = helpers.DATA
orders = load_orders(DATA / "orders.csv")
vehicles = load_vehicles(DATA / "vehicles.csv")
VAN1, VAN2 = records(vehicles)
client = TestClient(api.app)
checks = Checklist()
NO_VANS = "No vans yet. Add your vans on My vans, or import a vans file there."
NONE_AVAILABLE = "No vans are available today. Switch on at least one van on My vans."


def saved():
    return client.get("/api/vans").json()["vans"]


def ids():
    return [v["vehicle_id"] for v in saved()]


def plan(vans_file=None, orders_name="orders.csv", orders_bytes=None, **options):
    files = {"orders_file": (orders_name, orders_bytes or (DATA / "orders.csv").read_bytes())}
    if vans_file is not None:
        files["vehicles_file"] = vans_file
    options = {"traffic": False, "time_limit_seconds": 1, "date": "2026-11-25", **options}
    return client.post("/api/plan/upload", files=files, data={"options": json.dumps(options)})


def csv_file(rows, name="vans.csv"):
    import pandas as pd
    out = io.StringIO()
    pd.DataFrame(rows).to_csv(out, index=False)
    return (name, out.getvalue().encode())


def problems_of(response):
    assert response.status_code == 400, (response.status_code, response.text[:300])
    return response.json()["problems"]


with checks("1. boundary: no vans saved at first"):
    response = client.get("/api/vans")
    assert response.status_code == 200 and response.json() == {"vans": []}, response.text[:200]

with checks("11. edge: no saved vans and no vans file: planning says how to add vans"):
    response = plan()
    assert response.status_code == 400 and response.json() == {"error": "no_vans", "problems": [NO_VANS]}, \
        response.text[:300]

with checks("2. normal: add a van; it is available today and kept in the database"):
    response = client.post("/api/vans", json=VAN1)
    assert response.status_code == 201, response.text[:300]
    added = response.json()
    assert added["vehicle_id"] == "V1" and added["available"] is True and added["capacity"] == 40, added
    client.post("/api/vans", json=VAN2)
    assert ids() == ["V1", "V2"], ids()
    with sqlite3.connect(helpers.os.environ["ROUTEIQ_DB_PATH"]) as db:     # a new connection sees them
        assert db.execute("SELECT COUNT(*) FROM vans").fetchone()[0] == 2

with checks("10. normal: a plan without a vans file uses the saved vans"):
    response = plan()
    assert response.status_code == 200, response.text[:300]
    result = response.json()
    check_plan(result, orders, vehicles)
    assert [r["name"] for r in result["routes"]] == ["Van 1 (petrol)", "Van 2 (EV)"]
    assert result["total_cost"] == 506_893, result["total_cost"]                 # the sample, as with the file
    assert client.get(f"/api/plans/{result['plan_id']}").json()["request"]["vehicles"] == [VAN1, VAN2]

with checks("3. invalid input: bad fields give the usual problem list, and nothing is saved"):
    bad = dict(VAN1, vehicle_id="V9", capacity=0, start_lat=106.798, start_lng=-6.2443,
               shift_start="17:00", shift_end="07:00")
    found = problems_of(client.post("/api/vans", json=bad))
    assert all(p.startswith("Van V9: ") for p in found), found
    assert any("capacity" in p for p in found) and any("swapped" in p for p in found), found
    assert any("shift 17:00-07:00" in p for p in found), found
    assert ids() == ["V1", "V2"], ids()

with checks("4. invalid input: adding an ID that already exists is refused"):
    found = problems_of(client.post("/api/vans", json=dict(VAN2, name="Another van")))
    assert found == ["Van V2 already exists; edit it, or use another van ID"], found
    assert saved()[1]["name"] == "Van 2 (EV)"

with checks("5. normal: change a van; the change is kept, and the order of the vans too"):
    response = client.put("/api/vans/V1", json=dict(VAN1, cost_per_km=3000, available=True))
    assert response.status_code == 200 and response.json()["cost_per_km"] == 3000, response.text[:300]
    assert [(v["vehicle_id"], v["cost_per_km"]) for v in saved()] == [("V1", 3000), ("V2", 900)]

with checks("5b. edge: a van can get a new ID, but not one another van has"):
    assert client.put("/api/vans/V2", json=dict(VAN2, vehicle_id="EV1")).status_code == 200
    assert ids() == ["V1", "EV1"], ids()
    found = problems_of(client.put("/api/vans/EV1", json=dict(VAN2, vehicle_id="V1")))
    assert found == ["Van V1 already exists; edit it, or use another van ID"], found
    client.put("/api/vans/EV1", json=VAN2)                                   # back to V2

with checks("6. normal: a van switched off is left out of the plan"):
    client.put("/api/vans/V2", json=dict(VAN2, available=False))
    assert [v["available"] for v in saved()] == [True, False]
    result = plan().json()
    assert [r["name"] for r in result["routes"]] == ["Van 1 (petrol)"], [r["name"] for r in result["routes"]]

with checks("11b. edge: every van switched off: planning says so"):
    client.put("/api/vans/V1", json=dict(VAN1, cost_per_km=3000, available=False))
    response = plan()
    assert response.status_code == 400 and response.json() == {"error": "no_vans", "problems": [NONE_AVAILABLE]}, \
        response.text[:300]

with checks("12. normal: a vans file sent with the plan is used for that plan only, and not saved"):
    before = saved()
    labels_vans = ("vehicles_labels.csv", (DATA / "vehicles_labels.csv").read_bytes())
    response = plan(labels_vans, "orders_labels.csv", (DATA / "orders_labels.csv").read_bytes())
    assert response.status_code == 200, response.text[:300]
    result = response.json()
    assert [r["pay_mode"] for r in result["routes"]] == ["hourly_fixed", "daily"]     # from the file
    assert saved() == before, "the one-off vans file changed the saved vans"
    request = client.get(f"/api/plans/{result['plan_id']}").json()["request"]
    assert request["vehicles"][0]["pay_mode"] == "hourly_fixed"

with checks("13. edge: an orders workbook with an empty vehicles sheet uses the saved vans"):
    client.put("/api/vans/V1", json=dict(VAN1, available=True))
    client.put("/api/vans/V2", json=dict(VAN2, available=True))
    template = client.get("/api/templates/routeiq.xlsx").content                  # empty sheets
    from openpyxl import load_workbook
    book = load_workbook(io.BytesIO(template))
    for row in records(orders):
        book["orders"].append([row.get(c) for c in [c.value for c in book["orders"][1]]])
    out = io.BytesIO()
    book.save(out)
    response = plan(orders_name="routeiq.xlsx", orders_bytes=out.getvalue())
    assert response.status_code == 200, response.text[:300]
    assert [r["name"] for r in response.json()["routes"]] == ["Van 1 (petrol)", "Van 2 (EV)"]

with checks("8. edge: a Google Maps link instead of start and end coordinates"):
    linked = dict(VAN1, vehicle_id="V3", name="Van 3", start_lat=None, start_lng=None,
                  start_maps_link="https://www.google.com/maps/@-6.2443,106.798,17z",
                  end_lat="https://www.google.com/maps/place/x/@-6.1786,106.8686,17z", end_lng=None)
    response = client.post("/api/vans", json=linked)
    assert response.status_code == 201, response.text[:300]
    van3 = response.json()
    assert (van3["start_lat"], van3["start_lng"], van3["end_lat"], van3["end_lng"]) == \
           (-6.2443, 106.798, -6.1786, 106.8686), van3
    assert "start_maps_link" not in van3, van3
    found = problems_of(client.post("/api/vans", json=dict(linked, vehicle_id="V4", start_maps_link="https://maps.app.goo.gl/abc")))
    assert any("Van V4: the short link" in p for p in found), found

with checks("9. edge: the optional fields (max hours, pay mode, day rate) may be blank"):
    response = client.post("/api/vans", json=dict(VAN1, vehicle_id="V5", name="Van 5", max_hours=None,
                                                  pay_mode=None, driver_cost_per_day=None))
    assert response.status_code == 201, response.text[:300]
    v5 = response.json()
    assert (v5["max_hours"], v5["pay_mode"], v5["driver_cost_per_day"]) == (None, None, None), v5

with checks("7. normal: remove a van; unknown IDs give 404"):
    assert client.delete("/api/vans/V5").json() == {"deleted": "V5"}
    assert ids() == ["V1", "V2", "V3"], ids()
    for method, path in (("delete", "/api/vans/V5"), ("put", "/api/vans/V5"), ("delete", "/api/vans/nope")):
        response = getattr(client, method)(path, **({"json": VAN1} if method == "put" else {}))
        assert response.status_code == 404 and response.json()["error"] == "not_found", (method, path, response.text)

with checks("14. normal: import merges by van ID: new vans added, known ones updated (switch kept), others kept"):
    client.put("/api/vans/V2", json=dict(VAN2, available=False))
    file = csv_file([dict(VAN2, cost_per_km=1000), dict(VAN1, vehicle_id="V7", name="Van 7")])
    response = client.post("/api/vans/import", files={"vans_file": file})
    assert response.status_code == 200, response.text[:300]
    answer = response.json()
    assert (answer["added"], answer["updated"]) == (["V7"], ["V2"]), answer
    vans = {v["vehicle_id"]: v for v in saved()}
    assert list(vans) == ["V1", "V2", "V3", "V7"], list(vans)
    assert vans["V2"]["cost_per_km"] == 1000 and vans["V2"]["available"] is False, vans["V2"]
    assert vans["V7"]["available"] is True and answer["vans"] == saved()

with checks("15. failure: an import with a bad row, or a file that isn't a spreadsheet, changes nothing"):
    before = saved()
    bad = csv_file([dict(VAN1, cost_per_km=5), dict(VAN2, vehicle_id="V8", capacity=-1)])
    found = problems_of(client.post("/api/vans/import", files={"vans_file": bad}))
    assert any(p.startswith("Van V8: capacity") for p in found), found
    response = client.post("/api/vans/import", files={"vans_file": ("notes.pdf", b"%PDF-1.4 not a sheet")})
    assert response.status_code == 400 and response.json()["error"] == "invalid_file", response.text[:200]
    missing = client.post("/api/vans/import", files={})
    assert missing.status_code == 400, missing.text[:200]
    assert saved() == before

with checks("16. integration: a saved plan and Compare keep the vans they were planned with"):
    for v in ("V3", "V7"):
        client.delete(f"/api/vans/{v}")
    client.put("/api/vans/V1", json=VAN1)
    client.put("/api/vans/V2", json=VAN2)
    first = plan(date="2026-12-08").json()
    client.put("/api/vans/V1", json=dict(VAN1, cost_per_km=9999))           # changed after planning
    kept = client.get(f"/api/plans/{first['plan_id']}").json()["request"]["vehicles"]
    assert kept[0]["cost_per_km"] == 2500, kept[0]
    cards = client.post("/api/plan/choices", json={"plan_id": first["plan_id"]}).json()["cards"]
    assert cards["cost"]["total_cost"] == first["total_cost"] == 506_893, cards["cost"]["total_cost"]
    assert cards["fastest"]["total_cost"] == 506_893, cards["fastest"]["total_cost"]   # not with Rp 9.999 per km

with checks("17. regression: POST /api/plan (JSON) still needs its own vehicles"):
    response = client.post("/api/plan", json={"orders": records(orders), "options": {"traffic": False}})
    assert response.status_code == 400 and any("vehicles is missing" in p for p in response.json()["problems"])

checks.finish(lambda: f"Vans check OK: add, change, switch off, remove, import (merge by ID), plans use the saved "
                      f"vans unless a vans file is sent; {len(saved())} vans saved")
