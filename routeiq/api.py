"""The web API (FastAPI).

Run a local server (from the project root):
    .venv/bin/uvicorn routeiq.api:app --reload
then open http://127.0.0.1:8000/docs for a page listing every endpoint, where
you can also try them out.

Endpoints:
    GET  /api/health   is the server up?
    GET  /api/options  the objectives (labels, default, waiting messages) and option defaults
    POST /api/plan     plan a day from JSON orders, vehicles and options
    POST /api/plan/upload        the same from files: orders_file (CSV or Excel),
                                 vehicles_file (optional if the orders workbook
                                 has a "vehicles" sheet), options (JSON text)
    POST /api/plan/choices       "Compare with other options" for a saved plan:
                                 the cheapest, balanced and fastest cards
    GET  /api/plans    the newest saved plans, as summaries (?limit=, default 50)
    GET  /api/plans/{id}         one saved plan with the request it came from
    GET  /api/templates/orders.csv, vehicles.csv, routeiq.xlsx   blank templates

Every plan made is saved in SQLite (see store.py) and its answer has a
plan_id. Balanced reuses saved lowest-cost and fastest plans of the same day.

How FastAPI works, briefly: `app = FastAPI()` is the web application. A
decorator like `@app.get("/api/health")` above a function says "when a
browser asks for GET /api/health, run this function and send back what it
returns as JSON". Errors are turned into JSON answers by the
`@app.exception_handler(...)` functions below.

Answers from POST /api/plan:
    200  the plan: what solve() returns, as JSON, plus plan_id and input_warnings
    400  {"error": "invalid_input" | "invalid_request" | "invalid_file", "problems": [...]}
         something in the request needs fixing; every problem is listed
    413  {"error": "file_too_big", "problems": [...]}   an uploaded file over MAX_UPLOAD_BYTES
A plan (200) also has "input_warnings": things worth checking in the input that
didn't stop planning, e.g. a phone number that lost its leading 0.
    422  {"error": "no_plan", "message": ...}   no plan exists at all
    503  {"error": "travel_unavailable", "message": ...}   OSRM is down or slow
"""

import datetime
import io
import json
import os
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response

from routeiq.files import (ORDER_TEMPLATE, VEHICLE_TEMPLATE, FileProblems, clean_records, read_spreadsheet,
                           workbook_has_sheet)
from routeiq.settings import (AT_RISK_TRAFFIC_WORSE_PCT, DEFAULT_SAFETY_BUFFER_MIN, DEFAULT_UNLOAD_MIN,
                              MAYBE_TRAFFIC_LIGHTER_PCT)
from routeiq import store, travel
from routeiq.solver import DEFAULT_BALANCE, OBJECTIVES, solve
from routeiq.traffic import TrafficTable
from routeiq.travel import TravelMatrixError
from routeiq.validate import InputProblems, validate_vehicles

ROOT = Path(__file__).resolve().parent.parent
TRAFFIC_TABLE = ROOT / "data" / "traffic.csv"

# The website's cap on solver seconds per OR-Tools run (a plan may need
# several runs: traffic rounds, fastest's two passes, balanced's references).
MAX_TIME_LIMIT_SECONDS = 30
DEFAULT_TIME_LIMIT_SECONDS = 5
# Uploaded files bigger than this are refused (an orders file for a busy day
# is well under 1 MB).
MAX_UPLOAD_BYTES = 5_000_000

app = FastAPI(title="RouteIQ", version="0.1.0",
              description="Delivery route planning for Jakarta businesses.")


class BadRequest(Exception):
    """The request itself is malformed (not about the orders' contents)."""

    def __init__(self, problems):
        self.problems = problems


# ---- Error answers ---------------------------------------------------------

@app.exception_handler(InputProblems)
def _input_problems(request: Request, exc: InputProblems):
    return JSONResponse(status_code=400, content={"error": "invalid_input", "problems": exc.problems})


@app.exception_handler(FileProblems)
def _file_problems(request: Request, exc: FileProblems):
    # FileProblems is a kind of InputProblems; FastAPI uses the most specific handler.
    return JSONResponse(status_code=400, content={"error": "invalid_file", "problems": exc.problems})


class FileTooBig(Exception):
    def __init__(self, name):
        self.name = name


@app.exception_handler(FileTooBig)
def _file_too_big(request: Request, exc: FileTooBig):
    return JSONResponse(status_code=413, content={"error": "file_too_big", "problems": [
        f"{exc.name} is too big (over {MAX_UPLOAD_BYTES // 1_000_000} MB). Is it the right file?"]})


@app.exception_handler(BadRequest)
def _bad_request(request: Request, exc: BadRequest):
    return JSONResponse(status_code=400, content={"error": "invalid_request", "problems": exc.problems})


@app.exception_handler(RequestValidationError)
def _not_json(request: Request, exc: RequestValidationError):
    # FastAPI's own check failed, e.g. the body is not valid JSON. Answer in
    # the same shape as our other 400s instead of FastAPI's default 422.
    return JSONResponse(status_code=400, content={
        "error": "invalid_request", "problems": ["the request body must be JSON with orders, vehicles and options"]})


class NoVans(Exception):
    """No vans to plan with: none saved, or none available today."""

    def __init__(self, message):
        self.message = message


@app.exception_handler(NoVans)
def _no_vans(request: Request, exc: NoVans):
    return JSONResponse(status_code=400, content={"error": "no_vans", "problems": [exc.message]})


@app.exception_handler(TravelMatrixError)
def _travel_unavailable(request: Request, exc: TravelMatrixError):
    return JSONResponse(status_code=503, content={"error": "travel_unavailable", "message": str(exc)})


# ---- Endpoints -------------------------------------------------------------

@app.get("/api/health")
def health():
    return {"status": "ok", "version": app.version}


# What the website shows for each objective, in this order: three main
# buttons (Cheapest is the default for first-time users), then Shortest
# distance under "Advanced" (decision G). The waiting message is shown while
# a plan is being made; the times come from tests/measure_times.py (worst
# case: every traffic round used, plus the MAYBE re-plan; balanced also plans
# its two references unless they were saved).
OBJECTIVE_INFO = [
    {"name": "cost", "label": "Cheapest", "default": True, "advanced": False,
     "waiting_message": "Planning routes, usually 5 to 40 seconds"},
    {"name": "balanced", "label": "Balanced", "default": False, "advanced": False,
     "waiting_message": "Balanced first plans the cheapest and the fastest routes to compare against, "
                        "usually 20 to 100 seconds"},
    {"name": "fastest", "label": "Fastest", "default": False, "advanced": False,
     "waiting_message": "Finding the earliest finish, then the cheapest plan that keeps it, usually 10 to 60 seconds"},
    {"name": "distance", "label": "Shortest distance", "default": False, "advanced": True,
     "waiting_message": "Planning routes, usually 5 to 40 seconds"},
]


# "Compare with other options": what is left to plan depends on the first
# choice (see plan_choices). Keyed by the first plan's objective; "other" is
# Shortest distance or a slider value other than 50. Times measured with
# `tests/measure_times.py --compare` (5 s limit; sample and 80 orders, with
# and without traffic): after cost 15 to 35 s, after fastest 10 to 40 s, after
# balanced 0 s, other 20 to 56 s; rounded up a little.
COMPARE_WAITING_MESSAGES = {
    "cost": "Planning the fastest and balanced options, usually 15 to 40 seconds",
    "fastest": "Planning the cheapest and balanced options, usually 10 to 45 seconds",
    "balanced": "Loading the cheapest and fastest options (already planned)",
    "other": "Planning the three options, usually 20 to 60 seconds",
}


@app.get("/api/options")
def options_info():
    defaults = {name: default for name, (default, _read, _msg) in OPTIONS.items()}
    defaults["date"] = datetime.date.today().isoformat()
    return {"objectives": OBJECTIVE_INFO, "defaults": defaults,
            "compare_waiting_messages": COMPARE_WAITING_MESSAGES,
            "max_time_limit_seconds": MAX_TIME_LIMIT_SECONDS}


# A plain `def` (not `async def`): FastAPI then runs it on a separate worker
# thread, so a plan that takes 30 seconds doesn't stop the server from
# answering other requests (like /api/health) in the meantime.
@app.post("/api/plan")
def plan(payload=Body(None)):
    if not isinstance(payload, dict):
        raise BadRequest(["the request body must be a JSON object with orders, vehicles and options"])
    problems = []
    for key in ("orders", "vehicles"):
        if key not in payload:
            problems.append(f"{key} is missing (a list of {key})")
        elif not isinstance(payload[key], list) or not all(isinstance(x, dict) for x in payload[key]):
            problems.append(f"{key} must be a list of objects, one per {key[:-1]}")
    options, option_problems = read_options(payload.get("options") or {})
    problems += option_problems
    if problems:
        raise BadRequest(problems)

    # Rows are cleaned like a file's (Maps links, decimal commas, times, ...).
    # An empty list still gets the template columns: 0 orders is an empty day.
    orders = clean_records(payload["orders"], "orders", None if payload["orders"] else ORDER_TEMPLATE)
    vehicles = clean_records(payload["vehicles"], "vehicles", None if payload["vehicles"] else VEHICLE_TEMPLATE)
    return _plan(orders, vehicles, options)


# A plain `def` again; UploadFile gives the file, Form a text field of the form.
@app.post("/api/plan/upload")
def plan_upload(orders_file: UploadFile | None = File(None), vehicles_file: UploadFile | None = File(None),
                options: str | None = Form(None)):
    problems = []
    if orders_file is None:
        problems.append("orders_file is missing (upload the orders as a .csv or .xlsx file)")
    try:
        raw_options = json.loads(options) if options else {}
    except json.JSONDecodeError:
        raw_options = {}
        problems.append('options must be JSON, e.g. {"objective": "cost", "traffic": true}')
    options, option_problems = read_options(raw_options)
    problems += option_problems
    if problems:
        raise BadRequest(problems)

    orders_name, orders_bytes = orders_file.filename or "orders file", _read(orders_file)
    orders = read_spreadsheet(orders_name, orders_bytes, "orders")
    # The vans: a vans file sent with this plan (a one-off, not saved), else a
    # filled-in vehicles sheet in the orders workbook, else My vans.
    vehicles = None
    if vehicles_file is not None:
        vehicles = read_spreadsheet(vehicles_file.filename or "vehicles file", _read(vehicles_file), "vehicles")
    elif workbook_has_sheet(orders_name, orders_bytes, "vehicles"):
        vehicles = read_spreadsheet(orders_name, orders_bytes, "vehicles")   # one workbook, two sheets
        if len(vehicles) == 0:
            vehicles = None                                               # an empty sheet: use My vans
    if vehicles is None:
        vehicles = _saved_vans_table()
    for frame, template in ((orders, ORDER_TEMPLATE), (vehicles, VEHICLE_TEMPLATE)):
        if frame.columns.empty:          # a file with only empty rows
            for column in template:
                frame[column] = []
    return _plan(orders, vehicles, options)


MAX_PLANS_LISTED = 500


@app.get("/api/plans")
def saved_plans(limit: str | None = None):
    """The newest saved plans, as summaries (open one with /api/plans/{id})."""
    count = 50 if limit is None else (int(limit) if limit.isdigit() else 0)
    if not 1 <= count <= MAX_PLANS_LISTED:
        raise BadRequest([f"limit must be a whole number from 1 to {MAX_PLANS_LISTED}"])
    return {"plans": store.list_plans(count)}


@app.get("/api/plans/{plan_id}")
def saved_plan(plan_id: str):
    """One saved plan: the plan itself and the request it was made from."""
    # The id is read as text so that "abc" gets the same 404 as an unknown number.
    found = store.get(int(plan_id)) if plan_id.isdigit() else None
    if found is None:
        return JSONResponse(status_code=404, content={"error": "not_found", "problems": [
            f"no saved plan {plan_id!r}; GET /api/plans lists them"]})
    return found


CARDS = ("cost", "balanced", "fastest")   # the three cards, in the order shown
CARD_BALANCE = 50


@app.post("/api/plan/choices")
def plan_choices(payload=Body(None)):
    """"Compare with other options": the three cards for a saved plan's day.

    Body: {"plan_id": <id of the plan on screen>}. Answer:
        cards    {"cost": plan, "balanced": plan, "fastest": plan}, full plans
                 with labels, lines and plan_id (balanced at 50)
        yours    the plan on screen when it isn't one of the cards (Shortest
                 distance, or another slider value), else None
        same_as  {"balanced": "cost", ...}: a card that is the same plan as an
                 earlier one (same stops in the same order for every van)
        made     the cards that had to be planned now; the rest were saved
    """
    plan_id = payload.get("plan_id") if isinstance(payload, dict) else None
    if isinstance(plan_id, bool) or not isinstance(plan_id, int):
        raise BadRequest(["plan_id must be the id of a saved plan, a whole number (from plan_id in a plan)"])
    saved = store.get(plan_id)
    if saved is None:
        return JSONResponse(status_code=404, content={"error": "not_found", "problems": [
            f"no saved plan {plan_id}; GET /api/plans lists them"]})

    # The day exactly as it was planned: the saved (already cleaned) rows and options.
    rows = saved["request"]
    orders = clean_records(rows["orders"], "orders", None if rows["orders"] else ORDER_TEMPLATE)
    vehicles = clean_records(rows["vehicles"], "vehicles", None if rows["vehicles"] else VEHICLE_TEMPLATE)
    options, problems = read_options(rows["options"])
    if problems:
        raise BadRequest(problems)
    request, traffic, _ = _prepare(orders, vehicles, options)
    key = saved["inputs_key"]   # the saved plan's own key, so its saved neighbours are found
    labels = (rows["options"].get("at_risk_pct"), rows["options"].get("maybe_pct"))

    first = saved["plan"]
    slot = {"cost": "cost", "fastest": "fastest"}.get(first["objective"])
    if first["objective"] == "balanced" and (first.get("balanced") or {}).get("slider") == CARD_BALANCE:
        slot = "balanced"
    cards = {name: first if name == slot else store.find_plan(
        key, name, labels, balance=CARD_BALANCE if name == "balanced" else None) for name in CARDS}

    made = []
    for name in ("cost", "fastest", "balanced"):
        if cards[name] is not None:
            continue
        card_options = {**options, "objective": name}
        references = None
        if name == "balanced":
            card_options["balance"] = CARD_BALANCE
            references = {"cost": cards["cost"], "fastest": cards["fastest"]}
        cards[name] = _make(orders, vehicles, card_options, _with_objective(
            request, name, CARD_BALANCE if name == "balanced" else None), traffic, key, "reference", references)
        if not cards[name]["ok"]:
            return _no_plan(cards[name])
        made.append(name)

    yours = None if slot else first
    shown = [(name, cards[name]) for name in CARDS] + ([("yours", yours)] if yours else [])
    same_as = {}
    for i, (name, result) in enumerate(shown):
        for earlier, other in shown[:i]:
            if earlier not in same_as and _stops(other) == _stops(result):
                same_as[name] = earlier
                break
    return {"cards": cards, "yours": yours, "same_as": same_as, "made": made}


def _stops(result):
    return [[stop["order_id"] for stop in route["stops"]] for route in result["routes"]]


# ---- My vans ----------------------------------------------------------------
# Vans entered once and reused for every plan (store.py keeps them). A van is
# the vehicles.csv columns plus "available" (the "available today" switch).
# Start and end may be given as a Google Maps link (start_maps_link,
# end_maps_link, or a link in the coordinate field), like an order's place.

NO_VANS_MESSAGE = "No vans yet. Add your vans on My vans, or import a vans file there."
NONE_AVAILABLE_MESSAGE = "No vans are available today. Switch on at least one van on My vans."


def read_vans(rows):
    """Van rows (from JSON or a file) -> clean van dicts with the vehicles.csv
    columns, checked like a vans file (InputProblems -> 400 with every problem)."""
    table = clean_records(rows, "vehicles")
    for column in VEHICLE_TEMPLATE:
        if column not in table.columns:
            table[column] = None
    validate_vehicles(table)
    return [{column: van[column] for column in VEHICLE_TEMPLATE} for van in store.table_records(table)]


def _van_body(payload):
    """(the van's fields, available) from a request body."""
    if not isinstance(payload, dict):
        raise BadRequest(["the request body must be a JSON object with the van's fields"])
    available = payload.get("available", True)
    if not isinstance(available, bool):
        raise BadRequest(["available must be true or false"])
    fields = {k: v for k, v in payload.items() if k != "available"}
    return read_vans([fields])[0], available


def _taken(vehicle_id):
    return BadRequest([f"Van {vehicle_id} already exists; edit it, or use another van ID"])


def _no_van(vehicle_id):
    return JSONResponse(status_code=404, content={"error": "not_found", "problems": [
        f"no saved van {vehicle_id!r}; GET /api/vans lists them"]})


def _saved_vans_table():
    """The saved vans that are available today, as a vehicles table for solve()."""
    vans = store.list_vans()
    if not vans:
        raise NoVans(NO_VANS_MESSAGE)
    available = [{k: v for k, v in van.items() if k != "available"} for van in vans if van["available"]]
    if not available:
        raise NoVans(NONE_AVAILABLE_MESSAGE)
    return clean_records(available, "vehicles", VEHICLE_TEMPLATE)


@app.get("/api/vans")
def list_vans():
    return {"vans": store.list_vans()}


@app.post("/api/vans", status_code=201)
def add_van(payload=Body(None)):
    van, available = _van_body(payload)
    if store.get_van(van["vehicle_id"]) is not None:
        raise _taken(van["vehicle_id"])
    store.add_van(van, available)
    return store.get_van(van["vehicle_id"])


@app.put("/api/vans/{vehicle_id}")
def change_van(vehicle_id: str, payload=Body(None)):
    if store.get_van(vehicle_id) is None:
        return _no_van(vehicle_id)
    van, available = _van_body(payload)
    if van["vehicle_id"] != vehicle_id and store.get_van(van["vehicle_id"]) is not None:
        raise _taken(van["vehicle_id"])
    store.update_van(vehicle_id, van, available)
    return store.get_van(van["vehicle_id"])


@app.delete("/api/vans/{vehicle_id}")
def remove_van(vehicle_id: str):
    if not store.delete_van(vehicle_id):
        return _no_van(vehicle_id)
    return {"deleted": vehicle_id}


@app.post("/api/vans/import")
def import_vans(vans_file: UploadFile | None = File(None)):
    """A vans file (CSV or Excel), merged by van ID (see store.import_vans)."""
    if vans_file is None:
        raise BadRequest(["vans_file is missing (a .csv or .xlsx file with the vans)"])
    table = read_spreadsheet(vans_file.filename or "vans file", _read(vans_file), "vehicles")
    vans = read_vans(store.table_records(table))       # every row checked before anything is saved
    added, updated = store.import_vans(vans)
    return {"added": added, "updated": updated, "vans": store.list_vans()}


@app.get("/api/templates/{name}")
def template(name: str):
    """Blank templates: just the header row(s), ready to fill in."""
    if name in ("orders.csv", "vehicles.csv"):
        columns = ORDER_TEMPLATE if name == "orders.csv" else VEHICLE_TEMPLATE
        return Response(",".join(columns) + "\n", media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})
    if name == "routeiq.xlsx":
        from openpyxl import Workbook
        book = Workbook()
        book.active.title = "orders"
        book.active.append(ORDER_TEMPLATE)
        book.create_sheet("vehicles").append(VEHICLE_TEMPLATE)
        out = io.BytesIO()
        book.save(out)
        return Response(out.getvalue(),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})
    return JSONResponse(status_code=404, content={"error": "not_found", "problems": [
        f"no template {name!r}; there are orders.csv, vehicles.csv and routeiq.xlsx"]})


# ---- Helpers ---------------------------------------------------------------

def _plan(orders, vehicles, options):
    """Plan with checked options, save the plan and answer with it.

    The plan gets the input warnings, route lines and its saved id (plan_id).
    Balanced first looks for saved lowest-cost and fastest plans of the same
    day (same inputs key, see store.py) and reuses them; the ones it has to
    make are saved as references for the next slider move and for Compare.
    """
    request, traffic, key = _prepare(orders, vehicles, options)
    references = None
    if options["objective"] == "balanced":
        references = {name: found for name in ("cost", "fastest")
                      if (found := store.find_plan(key, name)) is not None}
    result = _make(orders, vehicles, options, request, traffic, key, "plan", references)
    if not result["ok"]:
        return _no_plan(result)
    return result


def _prepare(orders, vehicles, options):
    """(request to save, traffic table or None, inputs key). Takes "date" and
    "traffic" out of options, which leaves solve()'s own parameters."""
    request = {"orders": store.table_records(orders), "vehicles": store.table_records(vehicles),
               "options": {API_NAMES.get(k, k): store.plain(v) if k == "date" else v for k, v in options.items()}}
    date, use_traffic = options.pop("date"), options.pop("traffic")
    traffic = TrafficTable.from_csv(TRAFFIC_TABLE, date) if use_traffic else None
    key = store.inputs_key(orders, vehicles, {**options, "date": date, "traffic": use_traffic}, traffic)
    return request, traffic, key


def _make(orders, vehicles, options, request, traffic, key, kind, references=None):
    """Solve, add input warnings and route lines, and save as kind ("plan" or
    "reference"). References balanced had to make are saved too. Returns the
    plan with its plan_id; a result that isn't ok (no plan exists) as it is."""
    saved_before = set(references or {})
    result = solve(orders, vehicles, traffic=traffic, references=references, **options)  # InputProblems -> 400
    if not result["ok"]:
        return result
    warnings = orders.attrs.get("warnings", []) + vehicles.attrs.get("warnings", [])
    for name, made in (references or {}).items():
        if name not in saved_before:
            made["input_warnings"] = warnings
            add_map_data(made, orders, vehicles)
            made["plan_id"] = store.save("reference", made, _with_objective(request, name), key)
    result["input_warnings"] = warnings
    add_map_data(result, orders, vehicles)
    result["plan_id"] = store.save(kind, result, request, key)
    return result


def _no_plan(result):
    return JSONResponse(status_code=422, content={"error": "no_plan", "message": result["message"]})


def _with_objective(request, objective, balance=None):
    """The same request with another objective (and slider)."""
    options = {**request["options"], "objective": objective}
    if balance is not None:
        options["balance"] = balance
    return {**request, "options": options}


def add_map_data(result, orders, vehicles):
    """What the map needs, added to each route (decision B in CLAUDE.md):

      route["start"], route["end"]  {"lat", "lng"} of the van's start and end points
      stop["lat"], stop["lng"]      where each stop is
      route["line"]                 the road shape: [lat, lng] points from one OSRM
                                    route request per used van (start, stops in
                                    order, end); None for an unused van, or when
                                    OSRM can't give the shape
      route["line_note"]            why there is no line, so the map draws
                                    straight lines between the stops instead
    A missing shape never stops the plan: the travel times were already fetched.
    """
    where = {str(o["order_id"]): (float(o["lat"]), float(o["lng"])) for o in orders.to_dict("records")}
    for route, van in zip(result["routes"], vehicles.to_dict("records")):
        start = (float(van["start_lat"]), float(van["start_lng"]))
        end = (float(van["end_lat"]), float(van["end_lng"]))
        route["start"] = {"lat": start[0], "lng": start[1]}
        route["end"] = {"lat": end[0], "lng": end[1]}
        for stop in route["stops"]:
            stop["lat"], stop["lng"] = where[stop["order_id"]]
        route["line"], route["line_note"] = None, None
        if not route["used"]:
            continue
        points = [start] + [where[stop["order_id"]] for stop in route["stops"]] + [end]
        try:
            route["line"] = travel.get_route_line(points)
        except TravelMatrixError as exc:
            route["line_note"] = f"road shape unavailable ({exc}); showing straight lines between stops"


def _read(upload):
    """An uploaded file's bytes, refusing files over MAX_UPLOAD_BYTES."""
    content = upload.file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise FileTooBig(upload.filename or "the file")
    return content


def _whole(value, low, high):
    """value if it is a whole number from low to high (not true/false), else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
        return None
    return int(value) if low <= value <= high else None


# name: (default, how to read it, what to say if it is wrong)
OPTIONS = {
    "objective": ("cost", lambda v: v if v in OBJECTIVES else None,
                  f"objective must be one of {', '.join(OBJECTIVES)}"),
    "balance": (DEFAULT_BALANCE, lambda v: _whole(v, 0, 100), "balance must be a whole number from 0 to 100"),
    "date": (None, lambda v: _date(v), "date {value!r} is not a date like 2026-11-25"),
    "traffic": (True, lambda v: v if isinstance(v, bool) else None, "traffic must be true or false"),
    "safety_buffer_min": (DEFAULT_SAFETY_BUFFER_MIN, lambda v: _whole(v, 0, 240),
                          "safety_buffer_min must be a whole number of minutes from 0 to 240"),
    "default_unload_min": (DEFAULT_UNLOAD_MIN, lambda v: _whole(v, 0, 240),
                           "default_unload_min must be a whole number of minutes from 0 to 240"),
    "time_limit_seconds": (DEFAULT_TIME_LIMIT_SECONDS, lambda v: _whole(v, 1, MAX_TIME_LIMIT_SECONDS),
                           f"time_limit_seconds must be a whole number from 1 to {MAX_TIME_LIMIT_SECONDS}"),
    "at_risk_pct": (AT_RISK_TRAFFIC_WORSE_PCT, lambda v: _whole(v, 0, 200),
                    "at_risk_pct must be a whole number from 0 to 200"),
    "maybe_pct": (MAYBE_TRAFFIC_LIGHTER_PCT, lambda v: _whole(v, 0, 90),
                  "maybe_pct must be a whole number from 0 to 90"),
}
# The option names above -> solve()'s parameter names, and back.
SOLVE_NAMES = {"at_risk_pct": "at_risk_worse_pct", "maybe_pct": "maybe_lighter_pct"}
API_NAMES = {solve_name: name for name, solve_name in SOLVE_NAMES.items()}


def _date(value):
    try:
        return datetime.date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def read_options(raw):
    """Check the options. Returns (solve() keyword arguments, problems)."""
    if not isinstance(raw, dict):
        return {}, ["options must be an object, e.g. {\"objective\": \"cost\"}"]
    problems = [f"unknown option {name!r} (known: {', '.join(OPTIONS)})" for name in raw if name not in OPTIONS]
    options = {}
    for name, (default, read, message) in OPTIONS.items():
        if name not in raw or raw[name] is None:
            options[name] = default
            continue
        value = read(raw[name])
        if value is None:
            problems.append(message.format(value=raw[name]))
        options[name] = value
    options["date"] = options["date"] or datetime.date.today()
    return {SOLVE_NAMES.get(k, k): v for k, v in options.items()}, problems


# ---- The web page ------------------------------------------------------------
# `npm run build` in frontend/ makes the React app into plain files:
# frontend/dist/index.html and frontend/dist/assets/*. They are served here,
# so one server gives both the page (at /) and the API (at /api/...).
# ROUTEIQ_FRONTEND_DIST points elsewhere (check_app.py builds into a temporary folder).
FRONTEND_DIST_ENV = "ROUTEIQ_FRONTEND_DIST"
ASSET_TYPES = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".png": "image/png",
               ".ico": "image/x-icon", ".woff2": "font/woff2"}


def _frontend_dist():
    return Path(os.environ.get(FRONTEND_DIST_ENV) or ROOT / "frontend" / "dist")


@app.get("/", include_in_schema=False)
def page():
    index = _frontend_dist() / "index.html"
    if not index.is_file():
        return Response("The RouteIQ page isn't built yet. In the frontend folder run: npm install, then "
                        "npm run build. (The API works: see /docs.)\n", status_code=503, media_type="text/plain")
    return FileResponse(index, media_type="text/html")


@app.get("/assets/{name:path}", include_in_schema=False)
def asset(name: str):
    folder = (_frontend_dist() / "assets").resolve()
    path = (folder / name).resolve()
    # Only files inside the assets folder: "../" can't reach anything else.
    if path.parent != folder or not path.is_file():
        return JSONResponse(status_code=404, content={"error": "not_found", "problems": [f"no file {name!r}"]})
    return FileResponse(path, media_type=ASSET_TYPES.get(path.suffix, "application/octet-stream"))
