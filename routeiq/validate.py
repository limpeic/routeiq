"""Checking the orders and vehicles tables before planning.

solve() calls validate_orders() and validate_vehicles() first. Each one looks
at every row and collects ALL the problems it finds, then raises one
ValueError listing them, so a person can fix the whole file in one go. Each
line names the order or van and what is wrong with it.
"""

import re

import pandas as pd

from routeiq.orders import included, priority

# A generous box around Greater Jakarta (Jabodetabek: Bogor in the south,
# Tangerang in the west, Bekasi in the east). A point outside it is almost
# certainly a typo, or lat and lng swapped.
JAKARTA_LAT = (-6.80, -5.90)
JAKARTA_LNG = (106.35, 107.30)

ORDER_COLUMNS = ["order_id", "customer", "lat", "lng", "quantity"]
VEHICLE_COLUMNS = ["vehicle_id", "name", "capacity", "start_lat", "start_lng", "end_lat", "end_lng",
                   "shift_start", "shift_end", "cost_per_km", "driver_cost_per_hour", "fixed_cost"]
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def blank(value):
    return value is None or (isinstance(value, float) and pd.isna(value)) or str(value).strip() == ""


def number(value):
    """The value as a float, or None if it is blank or not a number."""
    if blank(value):
        return None
    try:
        result = float(str(value).strip())
    except ValueError:
        return None
    return None if pd.isna(result) else result


def _in_jakarta(lat, lng):
    return JAKARTA_LAT[0] <= lat <= JAKARTA_LAT[1] and JAKARTA_LNG[0] <= lng <= JAKARTA_LNG[1]


def _check_point(problems, who, lat_value, lng_value, what="lat/lng"):
    """Missing, not a number, or outside Greater Jakarta (maybe swapped)."""
    lat_name, lng_name = what.split("/")
    missing = [name for name, value in ((lat_name, lat_value), (lng_name, lng_value)) if blank(value)]
    if missing:
        problems.append(f"{who}: missing {' and '.join(missing)}")
        return
    lat, lng = number(lat_value), number(lng_value)
    if lat is None or lng is None:
        bad = lat_name if lat is None else lng_name
        problems.append(f"{who}: {bad} {(lat_value if lat is None else lng_value)!r} is not a number")
        return
    if not _in_jakarta(lat, lng):
        hint = " (lat and lng look swapped)" if _in_jakarta(lng, lat) else ""
        problems.append(f"{who}: {lat_name} {lat:g}, {lng_name} {lng:g} is outside Greater Jakarta{hint}")


def _check_time(problems, who, column, value, required):
    if blank(value):
        if required:
            problems.append(f"{who}: {column} is missing")
        return False
    if not HHMM.match(str(value).strip()):
        problems.append(f"{who}: {column} {value!r} is not a time like 08:30")
        return False
    return True


def _whole_above_zero(value):
    n = number(value)
    return n is not None and n > 0 and n == int(n)


def _missing_columns(table, required):
    return [c for c in required if c not in table.columns]


class InputProblems(ValueError):
    """A ValueError that also carries the problems as a list.

    It is still a ValueError, so code that catches ValueError (the CLI) keeps
    working, while the web API can send .problems back as a JSON list.
    """

    def __init__(self, kind, problems):
        self.kind, self.problems = kind, list(problems)
        lines = "\n".join(f"  - {p}" for p in self.problems)
        super().__init__(f"{len(self.problems)} problem{'s' if len(self.problems) > 1 else ''} "
                         f"in the {kind}:\n{lines}")


def _raise(kind, problems):
    if problems:
        raise InputProblems(kind, problems)


def _duplicates(problems, table, column, kind):
    counts = table[column].dropna().astype(str).str.strip().value_counts()
    for value, count in counts[counts > 1].items():
        problems.append(f"{column} {value} is used by {count} {kind} (each must be unique)")


def validate_orders(orders):
    """Raise ValueError listing every problem in the orders table (none = fine).

    An orders table with no rows is fine: nothing to deliver today.
    """
    missing = _missing_columns(orders, ORDER_COLUMNS)
    _raise("orders", [f"missing column{'s' if len(missing) > 1 else ''}: {', '.join(missing)}"]
           if missing else [])
    problems = []
    _duplicates(problems, orders, "order_id", "orders")
    for row_number, o in enumerate(orders.to_dict("records"), start=1):
        who = f"Order {o['order_id']}" if not blank(o["order_id"]) else f"Order on row {row_number}"
        if blank(o["order_id"]):
            problems.append(f"{who}: order_id is blank")
        _check_point(problems, who, o["lat"], o["lng"])
        if not _whole_above_zero(o["quantity"]):
            problems.append(f"{who}: quantity must be a whole number of boxes above 0, not "
                            f"{'blank' if blank(o['quantity']) else repr(o['quantity'])}")
        ok_start = _check_time(problems, who, "tw_start", o.get("tw_start"), required=False)
        ok_end = _check_time(problems, who, "tw_end", o.get("tw_end"), required=False)
        if ok_start and ok_end and str(o["tw_start"]).strip() > str(o["tw_end"]).strip():
            problems.append(f"{who}: window {o['tw_start']}-{o['tw_end']} ends before it starts")
        service = o.get("service_min")
        if not blank(service) and (number(service) is None or number(service) < 0):
            problems.append(f"{who}: service_min must be a number of minutes, 0 or more, not {service!r}")
        for read in (included, priority):
            try:
                read(o)
            except ValueError as exc:
                problems.append(str(exc))
    _raise("orders", problems)


def validate_vehicles(vehicles):
    """Raise ValueError listing every problem in the vehicles table (none = fine)."""
    from routeiq.solver import pay_mode  # here, not at the top: solver imports this module

    missing = _missing_columns(vehicles, VEHICLE_COLUMNS)
    _raise("vehicles", [f"missing column{'s' if len(missing) > 1 else ''}: {', '.join(missing)}"]
           if missing else [])
    if len(vehicles) == 0:
        _raise("vehicles", ["there are no vans: add at least one row"])
    problems = []
    _duplicates(problems, vehicles, "vehicle_id", "vans")
    for row_number, v in enumerate(vehicles.to_dict("records"), start=1):
        who = f"Van {v['vehicle_id']}" if not blank(v["vehicle_id"]) else f"Van on row {row_number}"
        if blank(v["vehicle_id"]):
            problems.append(f"{who}: vehicle_id is blank")
        _check_point(problems, who, v["start_lat"], v["start_lng"], "start_lat/start_lng")
        _check_point(problems, who, v["end_lat"], v["end_lng"], "end_lat/end_lng")
        if not _whole_above_zero(v["capacity"]):
            problems.append(f"{who}: capacity must be a whole number of boxes above 0, not {v['capacity']!r}")
        ok_start = _check_time(problems, who, "shift_start", v["shift_start"], required=True)
        ok_end = _check_time(problems, who, "shift_end", v["shift_end"], required=True)
        if ok_start and ok_end and str(v["shift_start"]).strip() >= str(v["shift_end"]).strip():
            problems.append(f"{who}: shift {v['shift_start']}-{v['shift_end']} must end after it starts")
        try:
            mode = pay_mode(v)
        except ValueError as exc:
            problems.append(str(exc))
            mode = None
        money = ["cost_per_km", "fixed_cost"] + (["driver_cost_per_hour"] if mode != "daily" else [])
        for column in money:
            if number(v[column]) is None or number(v[column]) < 0:
                problems.append(f"{who}: {column} must be a number, 0 or more, not "
                                f"{'blank' if blank(v[column]) else repr(v[column])}")
        max_hours = v.get("max_hours")
        if not blank(max_hours) and (number(max_hours) is None or number(max_hours) <= 0):
            problems.append(f"{who}: max_hours must be a number of hours above 0 (or blank), not {max_hours!r}")
    _raise("vehicles", problems)
