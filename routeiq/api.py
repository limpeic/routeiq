"""The web API (FastAPI).

Run a local server (from the project root):
    .venv/bin/uvicorn routeiq.api:app --reload
then open http://127.0.0.1:8000/docs for a page listing every endpoint, where
you can also try them out.

Endpoints:
    GET  /api/health   is the server up?
    GET  /api/options  the objectives (labels, default, waiting messages) and option defaults
    POST /api/plan     plan a day from JSON orders, vehicles and options

How FastAPI works, briefly: `app = FastAPI()` is the web application. A
decorator like `@app.get("/api/health")` above a function says "when a
browser asks for GET /api/health, run this function and send back what it
returns as JSON". Errors are turned into JSON answers by the
`@app.exception_handler(...)` functions below.

Answers from POST /api/plan:
    200  the plan: exactly what solve() returns, as JSON
    400  {"error": "invalid_input" | "invalid_request", "problems": [...]}
         something in the request needs fixing; every problem is listed
    422  {"error": "no_plan", "message": ...}   no plan exists at all
    503  {"error": "travel_unavailable", "message": ...}   OSRM is down or slow
"""

import datetime
import math
from pathlib import Path

import pandas as pd
from fastapi import Body, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from routeiq.orders import TEXT_COLUMNS
from routeiq.settings import (AT_RISK_TRAFFIC_WORSE_PCT, DEFAULT_SAFETY_BUFFER_MIN, DEFAULT_UNLOAD_MIN,
                              MAYBE_TRAFFIC_LIGHTER_PCT)
from routeiq.solver import DEFAULT_BALANCE, OBJECTIVES, solve
from routeiq.traffic import TrafficTable
from routeiq.travel import TravelMatrixError
from routeiq.validate import ORDER_COLUMNS, VEHICLE_COLUMNS, InputProblems

ROOT = Path(__file__).resolve().parent.parent
TRAFFIC_TABLE = ROOT / "data" / "traffic.csv"

# The website's cap on solver seconds per OR-Tools run (a plan may need
# several runs: traffic rounds, fastest's two passes, balanced's references).
MAX_TIME_LIMIT_SECONDS = 30
DEFAULT_TIME_LIMIT_SECONDS = 5
VEHICLE_TEXT_COLUMNS = ["vehicle_id", "name", "pay_mode"]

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

    orders = table(payload["orders"], ORDER_COLUMNS, TEXT_COLUMNS)
    vehicles = table(payload["vehicles"], VEHICLE_COLUMNS, VEHICLE_TEXT_COLUMNS)
    date, use_traffic = options.pop("date"), options.pop("traffic")  # not solve() parameters
    traffic = TrafficTable.from_csv(TRAFFIC_TABLE, date) if use_traffic else None
    result = solve(orders, vehicles, traffic=traffic, **options)  # InputProblems -> 400 (above)
    if not result["ok"]:
        return JSONResponse(status_code=422, content={"error": "no_plan", "message": result["message"]})
    return result


# ---- Helpers ---------------------------------------------------------------

def table(rows, columns, text_columns):
    """JSON rows -> the DataFrame solve() expects.

    Text columns stay text (an ID like 7 becomes "7", like load_orders()
    does for files). An empty list still gets the column names, so 0 orders
    is a valid (empty) day rather than "missing columns".
    """
    frame = pd.DataFrame(rows) if rows else pd.DataFrame(columns=columns)
    for column in text_columns:
        if column in frame.columns:
            frame[column] = frame[column].map(lambda v: None if _blank(v) else str(v)).astype(object)
    return frame


def _blank(value):
    return value is None or (isinstance(value, float) and math.isnan(value))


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
# The option names above -> solve()'s parameter names.
SOLVE_NAMES = {"at_risk_pct": "at_risk_worse_pct", "maybe_pct": "maybe_lighter_pct"}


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
