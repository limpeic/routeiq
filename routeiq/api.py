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
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response

from routeiq.files import (ORDER_TEMPLATE, VEHICLE_TEMPLATE, FileProblems, clean_records, read_spreadsheet,
                           workbook_has_sheet)
from routeiq.settings import (AT_RISK_TRAFFIC_WORSE_PCT, DEFAULT_SAFETY_BUFFER_MIN, DEFAULT_UNLOAD_MIN,
                              MAYBE_TRAFFIC_LIGHTER_PCT)
from routeiq import store, travel
from routeiq.solver import DEFAULT_BALANCE, OBJECTIVES, solve
from routeiq.traffic import TrafficTable
from routeiq.travel import TravelMatrixError
from routeiq.validate import InputProblems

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


@app.exception_handler(TravelMatrixError)
def _travel_unavailable(request: Request, exc: TravelMatrixError):
    return JSONResponse(status_code=503, content={"error": "travel_unavailable", "message": str(exc)})


# ---- Endpoints -------------------------------------------------------------

@app.get("/api/health")
def health():
    return {"status": "ok", "version": app.version}


# What the website shows for each objective, in this order. Lowest cost is
# the default. The waiting message is shown while a plan is being made; the
# times come from tests/measure_times.py (worst case: every traffic round
# used, plus the MAYBE re-plan; balanced also plans its two references).
OBJECTIVE_INFO = [
    {"name": "cost", "label": "Lowest cost", "default": True,
     "waiting_message": "Planning routes, usually 5 to 40 seconds"},
    {"name": "distance", "label": "Shortest distance", "default": False,
     "waiting_message": "Planning routes, usually 5 to 40 seconds"},
    {"name": "fastest", "label": "Fastest", "default": False,
     "waiting_message": "Finding the earliest finish, then the cheapest plan that keeps it, usually 10 to 60 seconds"},
    {"name": "balanced", "label": "Balanced", "default": False,
     "waiting_message": "Balanced first plans the cheapest and the fastest routes to compare against, "
                        "usually 20 to 100 seconds"},
]


@app.get("/api/options")
def options_info():
    defaults = {name: default for name, (default, _read, _msg) in OPTIONS.items()}
    defaults["date"] = datetime.date.today().isoformat()
    return {"objectives": OBJECTIVE_INFO, "defaults": defaults,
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
    if vehicles_file is not None:
        vehicles = read_spreadsheet(vehicles_file.filename or "vehicles file", _read(vehicles_file), "vehicles")
    elif workbook_has_sheet(orders_name, orders_bytes, "vehicles"):
        vehicles = read_spreadsheet(orders_name, orders_bytes, "vehicles")   # one workbook, two sheets
    else:
        raise BadRequest(["vehicles_file is missing (upload the vans as a .csv or .xlsx file, "
                          "or add a sheet named vehicles to the orders workbook)"])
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

    The plan gets the input warnings and its saved id (plan_id) added.
    Balanced first looks for saved lowest-cost and fastest plans of the same
    day (same inputs key, see store.py) and reuses them; the ones it has to
    make are saved as references for the next slider move.
    """
    request = {"orders": store.table_records(orders), "vehicles": store.table_records(vehicles),
               "options": {API_NAMES.get(k, k): store._plain(v) if k == "date" else v for k, v in options.items()}}
    date, use_traffic = options.pop("date"), options.pop("traffic")  # not solve() parameters
    traffic = TrafficTable.from_csv(TRAFFIC_TABLE, date) if use_traffic else None
    key = store.inputs_key(orders, vehicles, {**options, "date": date, "traffic": use_traffic}, traffic)
    references, saved_before = None, set()
    if options["objective"] == "balanced":
        references = {name: found for name in ("cost", "fastest")
                      if (found := store.find_reference(key, name)) is not None}
        saved_before = set(references)
    result = solve(orders, vehicles, traffic=traffic, references=references, **options)  # InputProblems -> 400
    if not result["ok"]:
        return JSONResponse(status_code=422, content={"error": "no_plan", "message": result["message"]})
    result["input_warnings"] = orders.attrs.get("warnings", []) + vehicles.attrs.get("warnings", [])
    for name, made in (references or {}).items():
        if name not in saved_before:
            options_used = {**request["options"], "objective": name}
            store.save("reference", made, {**request, "options": options_used}, key)
    add_route_lines(result, orders, vehicles)
    result["plan_id"] = store.save("plan", result, request, key)
    return result


def add_route_lines(result, orders, vehicles):
    """Give each route its road shape for the map (decision B in CLAUDE.md).

    One OSRM route request per used van: its start, its stops in order, its
    end. route["line"] is a list of [lat, lng]; None for an unused van, or
    when OSRM can't give the shape. Then route["line_note"] says why, and
    the map draws straight lines between the stops instead. A missing shape
    never stops the plan: the travel times were already fetched.
    """
    where = {str(o["order_id"]): (float(o["lat"]), float(o["lng"])) for o in orders.to_dict("records")}
    for route, van in zip(result["routes"], vehicles.to_dict("records")):
        route["line"], route["line_note"] = None, None
        if not route["used"]:
            continue
        points = ([(float(van["start_lat"]), float(van["start_lng"]))]
                  + [where[stop["order_id"]] for stop in route["stops"]]
                  + [(float(van["end_lat"]), float(van["end_lng"]))])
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
