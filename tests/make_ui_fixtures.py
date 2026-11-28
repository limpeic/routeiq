"""Make the frontend checks' fake server answers from the REAL API.

Run:  .venv/bin/python tests/make_ui_fixtures.py
      (after a change to what the API answers; then commit the files)

The frontend checks (frontend/src/*.test.jsx) don't start a server: they
answer the page's requests with these saved JSON files. Making them from the
real API (offline, like every check) means the page is tested against what
the API really sends. check_ui_fixtures.py makes them again and fails if they
differ from the committed ones, so a change in the API can't go unnoticed.

To keep the files small, each route line keeps only its first 3 points.
"""

import helpers  # offline travel times, fixed search work, a throwaway database (first)

import json
import sys
import warnings

warnings.filterwarnings("ignore", message=".*httpx.*")
from fastapi.testclient import TestClient  # noqa: E402

from helpers import records  # noqa: E402
from routeiq.api import app  # noqa: E402
from routeiq.orders import load_orders, load_vehicles  # noqa: E402

OUT = helpers.ROOT / "frontend" / "src" / "test" / "fixtures"
DATE = "2026-11-25"   # a Wednesday; fixed so the files don't change from day to day


def shorten(value):
    """Route lines cut to 3 points, everywhere in an answer."""
    if isinstance(value, dict):
        return {k: (v[:3] if k == "line" and isinstance(v, list) else shorten(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [shorten(v) for v in value]
    return value


def make():
    """{file name: answer} for every fixture."""
    client = TestClient(app)
    orders = load_orders(helpers.DATA / "orders.csv")
    flexible = load_orders(helpers.DATA / "orders_flexible.csv")
    vehicles = load_vehicles(helpers.DATA / "vehicles.csv")

    def plan(day, vans=vehicles, **options):
        body = {"orders": records(day), "vehicles": records(vans),
                "options": {"date": DATE, "time_limit_seconds": 2, **options}}
        return client.post("/api/plan", json=body)

    def choices(answer):
        return client.post("/api/plan/choices", json={"plan_id": answer["plan_id"]}).json()

    out = {}
    options = client.get("/api/options").json()
    options["defaults"]["date"] = DATE
    out["options.json"] = options

    out["plan_cost_sample.json"] = plan(orders).json()                 # Cheapest on the sample
    out["choices_sample.json"] = choices(out["plan_cost_sample.json"])  # all three the same plan
    out["plan_fastest_flexible.json"] = plan(flexible, objective="fastest").json()
    out["choices_flexible.json"] = choices(out["plan_fastest_flexible.json"])
    out["plan_distance_flexible.json"] = plan(flexible, objective="distance").json()   # an Advanced choice
    out["choices_distance_flexible.json"] = choices(out["plan_distance_flexible.json"])
    small_vans = vehicles.assign(capacity=20)                           # too small: some orders skipped
    out["plan_skipped.json"] = plan(orders, small_vans, traffic=False).json()
    # The demo day with every label (see check_demo.py). 5 s, the page's
    # default, as check_browser.py uploads the same files.
    out["plan_labels.json"] = plan(load_orders(helpers.DATA / "orders_labels.csv"),
                                   load_vehicles(helpers.DATA / "vehicles_labels.csv"), time_limit_seconds=5).json()
    bad = orders.copy()
    bad.loc[0, ["lat", "lng"]] = [106.8, -6.2]                          # lat and lng swapped
    bad.loc[1, "quantity"] = -3
    response = plan(bad)
    assert response.status_code == 400, response.text[:200]
    out["problems_400.json"] = response.json()
    # My vans: import the sample vans, add a spare van that is switched off.
    with open(helpers.DATA / "vehicles.csv", "rb") as vans_file:
        out["vans_import.json"] = client.post("/api/vans/import", files={"vans_file": ("vehicles.csv", vans_file)}).json()
    spare = dict(records(vehicles)[0], vehicle_id="V3", name="Van 3 (spare)", capacity=25, available=False)
    client.post("/api/vans", json=spare)
    out["vans.json"] = client.get("/api/vans").json()
    out["van_problems_400.json"] = client.post("/api/vans", json=dict(spare, vehicle_id="V9", capacity=0,
                                                                       shift_start="17:00", shift_end="07:00")).json()
    for van in ("V1", "V2", "V3"):
        client.delete(f"/api/vans/{van}")
    with open(helpers.DATA / "orders.csv", "rb") as orders_file:
        out["no_vans_400.json"] = client.post("/api/plan/upload", files={"orders_file": ("orders.csv", orders_file)},
                                              data={"options": json.dumps({"date": DATE})}).json()
    return {name: shorten(answer) for name, answer in out.items()}


def text(answer):
    return json.dumps(answer, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, answer in make().items():
        (OUT / name).write_text(text(answer))
        print(f"wrote {OUT.relative_to(helpers.ROOT) / name}")
    sys.exit(0)
