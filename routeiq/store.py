"""Saved plans, in a SQLite database.

SQLite is a whole database in one file, built into Python (the `sqlite3`
module), so there is no database server to install or run. The file is
data/routeiq.db, or wherever ROUTEIQ_DB_PATH points (the checks use a
throwaway one). It is made on first use and is never committed to git.

Two tables. `vans`: "My vans", the vans saved once and reused for every
plan (see the vans functions at the end). `plans`: Each row is one solve() result plus the request it came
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
CREATE TABLE IF NOT EXISTS vans (
    vehicle_id  TEXT PRIMARY KEY,   -- the van's own ID, e.g. V1
    position    INTEGER NOT NULL,   -- its place in the list (map colours follow it)
    available   INTEGER NOT NULL,   -- 1 = available today, 0 = switched off
    van         TEXT NOT NULL       -- JSON: the vehicles.csv columns
);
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
    text = json.dumps(parts, sort_keys=True, default=plain)
    return hashlib.sha256(text.encode()).hexdigest()


def save(kind, result, request, key):
    """Save one plan; returns its id."""
    with closing(_connect()) as db, db:   # `with db`: commit when done
        cursor = db.execute(
            "INSERT INTO plans (created_at, kind, objective, inputs_key, request, result) VALUES (?, ?, ?, ?, ?, ?)",
            (datetime.datetime.now().isoformat(timespec="seconds"), kind, result["objective"], key,
             json.dumps(request, default=plain), json.dumps(result, default=plain)))
        return cursor.lastrowid


def find_plan(key, objective, labels=None, balance=None):
    """The newest saved plan (asked for or reference) with this inputs key and
    objective, or None. Used two ways:
      - balanced's comparison plans: any labels will do (labels=None);
      - Compare cards: the same AT RISK and MAYBE settings, labels=(at_risk_pct,
        maybe_pct), as they change the labels; for balanced also the same slider.
    """
    with closing(_connect()) as db:
        found = db.execute("SELECT id, request, result FROM plans WHERE inputs_key = ? AND objective = ? "
                           "ORDER BY id DESC", (key, objective)).fetchall()
    for row in found:
        options, result = json.loads(row["request"])["options"], json.loads(row["result"])
        if labels is not None and (options.get("at_risk_pct"), options.get("maybe_pct")) != tuple(labels):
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


def plain(value):
    """Dates as text and numpy numbers as plain numbers, for JSON."""
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    if hasattr(value, "item"):        # numpy numbers
        return value.item()
    return str(value)


# ---- My vans ------------------------------------------------------------------

def _van(row):
    return {**json.loads(row["van"]), "available": bool(row["available"])}


def list_vans():
    """The saved vans in their order, each with "available" (True / False)."""
    with closing(_connect()) as db:
        return [_van(row) for row in db.execute("SELECT * FROM vans ORDER BY position")]


def get_van(vehicle_id):
    with closing(_connect()) as db:
        row = db.execute("SELECT * FROM vans WHERE vehicle_id = ?", (vehicle_id,)).fetchone()
    return None if row is None else _van(row)


def _add(db, van, available):
    position = db.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM vans").fetchone()[0]
    db.execute("INSERT INTO vans (vehicle_id, position, available, van) VALUES (?, ?, ?, ?)",
               (van["vehicle_id"], position, int(available), json.dumps(van, default=plain)))


def add_van(van, available=True):
    """Add a van at the end of the list (its vehicle_id must be new)."""
    with closing(_connect()) as db, db:
        _add(db, van, available)


def update_van(vehicle_id, van, available):
    """Change a saved van (also its ID); it keeps its place in the list."""
    with closing(_connect()) as db, db:
        db.execute("UPDATE vans SET vehicle_id = ?, available = ?, van = ? WHERE vehicle_id = ?",
                   (van["vehicle_id"], int(available), json.dumps(van, default=plain), vehicle_id))


def delete_van(vehicle_id):
    """Remove a van; False when there was no such van."""
    with closing(_connect()) as db, db:
        return db.execute("DELETE FROM vans WHERE vehicle_id = ?", (vehicle_id,)).rowcount > 0


def import_vans(vans):
    """Merge vans by ID, all at once: a new ID is added (available today), a
    known one updated (it keeps its switch and place), others are kept.
    Returns (added IDs, updated IDs)."""
    added, updated = [], []
    with closing(_connect()) as db, db:      # one transaction: all or nothing
        for van in vans:
            row = db.execute("SELECT available FROM vans WHERE vehicle_id = ?", (van["vehicle_id"],)).fetchone()
            if row is None:
                _add(db, van, True)
                added.append(van["vehicle_id"])
            else:
                db.execute("UPDATE vans SET van = ? WHERE vehicle_id = ?",
                           (json.dumps(van, default=plain), van["vehicle_id"]))
                updated.append(van["vehicle_id"])
    return added, updated
