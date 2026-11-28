"""Saved plans, in a SQLite database.

SQLite is a whole database in one file, built into Python (the `sqlite3`
module), so there is no database server to install or run. The file is
data/routeiq.db, or wherever ROUTEIQ_DB_PATH points (the checks use a
throwaway one). It is made on first use and is never committed to git.

One table, `plans`. Each row is one solve() result plus the request it came
from (orders, vans and options), so a plan can be shown again or planned
again later. Rows have a kind:
  - "plan": a plan someone asked for (listed by GET /api/plans);
  - "reference": a lowest-cost or fastest plan that balanced made to compare
    against. Not listed, but reused when the balanced slider moves.

The inputs key: a fingerprint (SHA-256 hash) of everything that changes the
routes: orders, vans, date, traffic on/off and the traffic factors for that
day type, safety buffer, unload time and time limit. Not the objective, the
slider or the AT RISK / MAYBE percentages, which only change labels. Two
requests with the same key plan the same day the same way, so a saved
lowest-cost or fastest plan with that key can stand in for a new one.
"""

import datetime
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH_ENV = "ROUTEIQ_DB_PATH"
DEFAULT_DB_PATH = ROOT / "data" / "routeiq.db"

# Options that change routes, so they go into the inputs key.
KEY_OPTIONS = ("date", "traffic", "safety_buffer_min", "default_unload_min", "time_limit_seconds")

SCHEMA = """
CREATE TABLE IF NOT EXISTS plans (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT NOT NULL,      -- when it was saved, e.g. 2026-11-27T15:04:05
    kind        TEXT NOT NULL,      -- 'plan' or 'reference'
    objective   TEXT NOT NULL,
    inputs_key  TEXT NOT NULL,
    request     TEXT NOT NULL,      -- JSON: orders, vehicles, options
    result      TEXT NOT NULL       -- JSON: what solve() returned
);
CREATE INDEX IF NOT EXISTS plans_by_key ON plans (inputs_key, objective);
"""


def db_path():
    return Path(os.environ.get(DB_PATH_ENV) or DEFAULT_DB_PATH)


def _connect():
    """A new connection for each call. The API runs plans on several worker
    threads, and a SQLite connection may only be used by the thread that
    opened it, so each call opens (and closes) its own."""
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row      # rows can be read by column name
    db.executescript(SCHEMA)          # makes the table the first time
    return db


def table_records(table):
    """A pandas table as plain JSON rows (blanks become null)."""
    return json.loads(table.to_json(orient="records"))


def inputs_key(orders, vehicles, options, traffic=None):
    """The fingerprint of everything that changes the routes (see top).

    orders, vehicles: tables as given to solve(); options: the API's checked
    options (with "date" and "traffic"); traffic: the TrafficTable used.
    """
    parts = {
        "orders": table_records(orders),
        "vehicles": table_records(vehicles),
        "options": {name: options.get(name) for name in KEY_OPTIONS},
        # The factors themselves, not the file: a comment or a weekend change
        # doesn't make a weekday plan out of date.
        "traffic": None if traffic is None else [traffic.day_type, traffic.rows],
    }
    text = json.dumps(parts, sort_keys=True, default=_plain)
    return hashlib.sha256(text.encode()).hexdigest()


def save(kind, result, request, key):
    """Save one plan; returns its id."""
    with closing(_connect()) as db, db:   # `with db`: commit when done
        cursor = db.execute(
            "INSERT INTO plans (created_at, kind, objective, inputs_key, request, result) VALUES (?, ?, ?, ?, ?, ?)",
            (datetime.datetime.now().isoformat(timespec="seconds"), kind, result["objective"], key,
             json.dumps(request, default=_plain), json.dumps(result, default=_plain)))
        return cursor.lastrowid


def find_reference(key, objective):
    """The newest saved plan (asked for or reference) with this inputs key
    and objective, or None."""
    with closing(_connect()) as db:
        row = db.execute("SELECT result FROM plans WHERE inputs_key = ? AND objective = ? ORDER BY id DESC LIMIT 1",
                         (key, objective)).fetchone()
    return None if row is None else json.loads(row["result"])


def find_card(key, objective, at_risk_pct, maybe_pct, balance=None):
    """The newest saved plan (asked for or reference) that can be shown as a
    card: same inputs key and objective, the same AT RISK and MAYBE settings
    (they change the labels), and for balanced the same slider. Or None."""
    with closing(_connect()) as db:
        found = db.execute("SELECT id, request, result FROM plans WHERE inputs_key = ? AND objective = ? "
                           "ORDER BY id DESC", (key, objective)).fetchall()
    for row in found:
        options, result = json.loads(row["request"])["options"], json.loads(row["result"])
        if (options.get("at_risk_pct"), options.get("maybe_pct")) != (at_risk_pct, maybe_pct):
            continue
        if balance is not None and (result.get("balanced") or {}).get("slider") != balance:
            continue
        result["plan_id"] = row["id"]
        return result
    return None


def get(plan_id):
    """One saved plan with its request, or None."""
    with closing(_connect()) as db:
        row = db.execute("SELECT * FROM plans WHERE id = ?", (plan_id,)).fetchone()
    if row is None:
        return None
    plan = json.loads(row["result"])
    plan["plan_id"] = row["id"]      # as in the answer when it was made
    return {"id": row["id"], "created_at": row["created_at"], "kind": row["kind"], "inputs_key": row["inputs_key"],
            "request": json.loads(row["request"]), "plan": plan}


def list_plans(limit=50):
    """The newest plans people asked for (not references), as summaries."""
    with closing(_connect()) as db:
        found = db.execute("SELECT id, created_at, request, result FROM plans WHERE kind = 'plan' "
                           "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [_summary(row) for row in found]


def _summary(row):
    request, result = json.loads(row["request"]), json.loads(row["result"])
    delivered = sum(len(r["stops"]) for r in result["routes"])
    return {"id": row["id"], "created_at": row["created_at"], "objective": result["objective"],
            "balance": (result.get("balanced") or {}).get("slider"), "date": request["options"].get("date"),
            "orders": len(request["orders"]), "delivered": delivered, "skipped": len(result["skipped"]),
            "not_planned": len(result["not_planned"]), "total_cost": result["total_cost"],
            "total_km": result["total_km"], "last_return": result["last_return"]}


def _plain(value):
    """Dates as text and numpy numbers as plain numbers, for JSON."""
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    if hasattr(value, "item"):        # numpy numbers
        return value.item()
    return str(value)
