"""Check the map data: road-shaped route lines, and the places of stops, starts and ends.

Run:  .venv/bin/python tests/check_route_lines.py

The plan endpoints add a "line" to each used van's route: the road shape
from the van's start, through its stops in order, to its end point, as
[lat, lng] points from one OSRM route request per van (routeiq/travel.py).
Like travel times, the checks replay saved shapes (tests/data/route_lines.json)
and never use the network. If OSRM can't give a shape, the plan is still
returned: that van's line is None and line_note says why, so the map can
draw straight lines between the stops instead.
"""

import helpers  # offline travel times (first, before anything else)

import json
import math
import os
import tempfile
import warnings
from pathlib import Path

import requests

import routeiq.travel as travel
from helpers import Checklist, check_plan, solve
from routeiq.orders import load_orders, load_vehicles

warnings.filterwarnings("ignore", message=".*httpx.*")
from fastapi.testclient import TestClient  # noqa: E402

import routeiq.api as api  # noqa: E402

DATA = helpers.DATA
orders = load_orders(DATA / "orders.csv")
vehicles = load_vehicles(DATA / "vehicles.csv")
client = TestClient(api.app)
checks = Checklist()
line_of = getattr(travel, "get_route_line", None)
KITCHEN, GRAND_INDONESIA, SARINAH = (-6.2443, 106.7980), (-6.1951, 106.8209), (-6.1876, 106.8236)


def metres(a, b):
    """Straight-line distance between two [lat, lng] points (haversine)."""
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6_371_000 * math.asin(math.sqrt(h))


def length_km(line):
    return sum(metres(a, b) for a, b in zip(line, line[1:])) / 1000


def passes_in_order(line, points, within_m=300):
    """The line comes within within_m of each point, in this order."""
    at = 0
    for p in points:
        hits = [i for i in range(at, len(line)) if metres(line[i], p) <= within_m]
        if not hits:
            return False
        at = hits[0]
    return True


def records(table):
    return json.loads(table.to_json(orient="records"))


def post(orders_table=orders, vehicles_table=vehicles, **options):
    options = {"traffic": False, "time_limit_seconds": 1, **options}
    response = client.post("/api/plan", json={"orders": records(orders_table), "vehicles": records(vehicles_table),
                                              "options": options})
    assert response.status_code == 200, (response.status_code, response.text[:300])
    return response.json()


def van_points(result, v, orders_table=orders, vehicles_table=vehicles):
    """Start, stops in order and end of van v, as (lat, lng)."""
    van = vehicles_table.iloc[v]
    where = {str(o["order_id"]): (float(o["lat"]), float(o["lng"])) for o in orders_table.to_dict("records")}
    return ([(float(van["start_lat"]), float(van["start_lng"]))]
            + [where[s["order_id"]] for s in result["routes"][v]["stops"]]
            + [(float(van["end_lat"]), float(van["end_lng"]))])


class FakeResponse:
    def __init__(self, status=200, body=None, text=""):
        self.status_code, self._body, self.text = status, body, text

    def json(self):
        if self._body is None:
            raise ValueError("not JSON")
        return self._body


class live:
    """Use the live mode with requests.get replaced by a fake."""
    def __init__(self, fake_get):
        self.fake_get = fake_get

    def __enter__(self):
        self.real_get, self.real_mode = requests.get, os.environ["ROUTEIQ_TRAVEL_MODE"]
        requests.get, os.environ["ROUTEIQ_TRAVEL_MODE"] = self.fake_get, "osrm"

    def __exit__(self, *exc):
        requests.get, os.environ["ROUTEIQ_TRAVEL_MODE"] = self.real_get, self.real_mode


with checks("1. normal: get_route_line() gives road points from the first place, through each, to the last"):
    assert line_of is not None, "routeiq.travel has no get_route_line()"
    line = line_of([KITCHEN, GRAND_INDONESIA, SARINAH])
    assert len(line) > 10 and all(len(p) == 2 for p in line), line[:3]
    assert passes_in_order(line, [KITCHEN, GRAND_INDONESIA, SARINAH]), (line[0], line[-1])
    assert 7 < length_km(line) < 20, length_km(line)  # by road, more than the 8 km straight line

with checks("2. normal: every used van in a plan gets a line from its start, through its stops, to its end"):
    plan = post()
    check_plan(plan, orders, vehicles)
    for v, route in enumerate(plan["routes"]):
        assert route["used"] and route["line"], route["name"]
        assert route["line_note"] is None, route["line_note"]
        assert passes_in_order(route["line"], van_points(plan, v)), route["name"]

with checks("8. integration: each line is as long as the van's planned km (same roads)"):
    for route in plan["routes"]:
        assert abs(length_km(route["line"]) - route["km"]) <= 0.05 * route["km"], (
            route["name"], length_km(route["line"]), route["km"])

with checks("7. invariants: points are [lat, lng] (not swapped) inside Greater Jakarta, rounded to 5 decimals"):
    for route in plan["routes"]:
        for lat, lng in route["line"]:
            assert -6.6 < lat < -5.9 and 106.4 < lng < 107.2, (lat, lng)
            assert round(lat, 5) == lat and round(lng, 5) == lng, (lat, lng)

with checks("3. edge: an unused van and an empty day have no line, and no note"):
    one_van = post(orders.iloc[0:1])
    unused = [r for r in one_van["routes"] if not r["used"]]
    assert unused and all(r["line"] is None and r["line_note"] is None for r in unused), unused
    empty = post(orders.iloc[0:0])
    assert all(r["line"] is None and r["line_note"] is None for r in empty["routes"])

with checks("4. edge: two orders at the same place, and a van that ends where it starts"):
    twins = orders.iloc[0:2].copy()
    twins.loc[:, ["lat", "lng"]] = [orders.iloc[0][["lat", "lng"]].tolist()] * 2
    home = vehicles.copy()
    home["end_lat"], home["end_lng"] = home["start_lat"], home["start_lng"]
    p = post(twins, home)
    used = [v for v, r in enumerate(p["routes"]) if r["used"]]
    assert used and all(p["routes"][v]["line"] and passes_in_order(p["routes"][v]["line"], van_points(p, v, twins, home))
                        for v in used), [p["routes"][v]["line_note"] for v in used]

with checks("12. normal: the live request asks OSRM for lng,lat pairs and the full road shape"):
    asked = []

    def fake_ok(url, params=None, **kw):
        asked.append((url, params))
        return FakeResponse(body={"code": "Ok", "routes": [{"geometry": {"type": "LineString", "coordinates": [
            [106.798, -6.2443], [106.80123456, -6.23], [106.8209, -6.1951]]}}]})

    with live(fake_ok):
        line = line_of([KITCHEN, GRAND_INDONESIA])
    url, params = asked[0]
    assert "/route/v1/driving/106.798,-6.2443;106.8209,-6.1951" in url, url
    assert params["overview"] == "full" and params["geometries"] == "geojson", params
    assert line == [[-6.2443, 106.798], [-6.23, 106.80123], [-6.1951, 106.8209]], line

with checks("6. failure: timeout, no connection, HTTP error, bad JSON and an OSRM error each raise a clear message"):
    def raising(exc):
        def fake(*a, **kw):
            raise exc
        return fake

    cases = [(raising(requests.Timeout()), "did not answer"), (raising(requests.ConnectionError()), "could not connect"),
             (lambda *a, **kw: FakeResponse(503, text="busy"), "HTTP 503"),
             (lambda *a, **kw: FakeResponse(200, None), "not valid JSON"),
             (lambda *a, **kw: FakeResponse(200, {"code": "NoRoute", "message": "Impossible route"}), "NoRoute")]
    for fake, words in cases:
        with live(fake):
            try:
                line_of([KITCHEN, GRAND_INDONESIA])
            except travel.TravelMatrixError as exc:
                assert words in str(exc), (words, str(exc))
            else:
                raise AssertionError(f"no error for {words}")

with checks("5. failure: when OSRM can't give a shape, the plan still comes back, with a note per van"):
    real = travel.get_route_line

    def down(points):
        raise travel.TravelMatrixError("could not connect to the OSRM server (test)")

    travel.get_route_line = down
    try:
        p = post()
    finally:
        travel.get_route_line = real
    assert p["total_cost"] == plan["total_cost"], p["total_cost"]
    for route in p["routes"]:
        assert route["line"] is None and "could not connect" in route["line_note"], route["line_note"]
        assert "straight lines" in route["line_note"], route["line_note"]

with checks("11. normal: record mode fetches a missing shape once and saves it; replay then reads it"):
    with tempfile.TemporaryDirectory() as tmp:
        saved = Path(tmp) / "lines.json"
        calls = []

        def fake_record(url, params=None, **kw):
            calls.append(url)
            return FakeResponse(body={"code": "Ok", "routes": [{"geometry": {"coordinates": [
                [106.798, -6.2443], [106.8209, -6.1951]]}}]})

        real_get, old = requests.get, (os.environ["ROUTEIQ_TRAVEL_MODE"], os.environ.get("ROUTEIQ_ROUTE_CACHE"))
        requests.get, os.environ["ROUTEIQ_ROUTE_CACHE"] = fake_record, str(saved)
        try:
            os.environ["ROUTEIQ_TRAVEL_MODE"] = "record"
            first = line_of([KITCHEN, GRAND_INDONESIA])
            again = line_of([KITCHEN, GRAND_INDONESIA])
            os.environ["ROUTEIQ_TRAVEL_MODE"] = "replay"
            replayed = line_of([KITCHEN, GRAND_INDONESIA])
            try:
                line_of([GRAND_INDONESIA, KITCHEN])   # the other way round was never saved
            except travel.TravelMatrixError as exc:
                missing = str(exc)
            else:
                missing = None
        finally:
            requests.get = real_get
            os.environ["ROUTEIQ_TRAVEL_MODE"] = old[0]
            if old[1] is None:
                os.environ.pop("ROUTEIQ_ROUTE_CACHE")
            else:
                os.environ["ROUTEIQ_ROUTE_CACHE"] = old[1]
        assert len(calls) == 1 and first == again == replayed == [[-6.2443, 106.798], [-6.1951, 106.8209]], calls
        assert missing and "ROUTEIQ_TRAVEL_MODE=record" in missing, missing

with checks("9. regression: solve() itself (and so the CLI) has no lines; only the API adds them"):
    direct = solve(orders, vehicles, time_limit_seconds=1)
    assert all("line" not in r for r in direct["routes"])
    assert direct["total_cost"] == plan["total_cost"] == 506_893, (direct["total_cost"], plan["total_cost"])

with checks("10. integration: a saved plan keeps its lines"):
    saved_plan = client.get(f"/api/plans/{plan['plan_id']}").json()["plan"]
    assert [r["line"] for r in saved_plan["routes"]] == [r["line"] for r in plan["routes"]]

with checks("13. integration: the upload endpoint adds lines too"):
    with open(DATA / "orders.csv", "rb") as o, open(DATA / "vehicles.csv", "rb") as v:
        response = client.post("/api/plan/upload", files={"orders_file": ("orders.csv", o),
                                                          "vehicles_file": ("vehicles.csv", v)},
                               data={"options": json.dumps({"traffic": False, "time_limit_seconds": 1})})
    assert all(r["line"] for r in response.json()["routes"] if r["used"]), response.text[:300]

with checks("14. normal: for the map, each stop has its place and each route its start and end"):
    for v, route in enumerate(plan["routes"]):
        points = van_points(plan, v)
        assert [route["start"]["lat"], route["start"]["lng"]] == list(points[0]), route["start"]
        assert [route["end"]["lat"], route["end"]["lng"]] == list(points[-1]), route["end"]
        assert [(s["lat"], s["lng"]) for s in route["stops"]] == points[1:-1], route["name"]

with checks("15. edge: unused vans have their start and end too (the map leaves them out itself)"):
    unused = [r for r in one_van["routes"] if not r["used"]]
    assert all(r["start"] and r["end"] for r in unused), unused

checks.finish(lambda: f"Route line check OK: sample vans {[len(r['line']) for r in plan['routes']]} road points, "
                      f"{[round(length_km(r['line']), 1) for r in plan['routes']]} km vs planned "
                      f"{[round(r['km'], 1) for r in plan['routes']]}")
