"""Reading orders.csv.

Use load_orders() instead of a bare pd.read_csv(): pandas guesses column types,
and it would read a phone number like 08120000101 as the number 8120000101,
silently dropping the leading 0. Text columns are read as text here. Files
can be CSV or Excel; see routeiq/files.py for everything the reader copes with.
"""

from pathlib import Path

import pandas as pd

# Columns that are always text, even if they look like numbers.
TEXT_COLUMNS = ["order_id", "customer", "area", "include", "priority", "contact_name", "phone", "items", "notes"]

# Shown to the driver for each stop; the solver never looks at these.
DETAIL_COLUMNS = ["contact_name", "phone", "items", "notes"]


def _load(path, kind):
    """Read an orders or vehicles file (CSV or Excel) with routeiq.files.

    Warnings found while reading (e.g. a phone that lost its leading 0) are
    in the returned table's .attrs["warnings"].
    """
    from routeiq.files import read_spreadsheet  # here: files imports validate, which imports this module

    path = Path(path)
    if not path.exists():
        raise ValueError(f"The {kind} file {path} does not exist")
    content = path.read_bytes()
    if not content.strip():
        raise ValueError(f"The {kind} file {path} is empty: it needs at least a header row "
                         f"(see data/{kind}.csv for the columns)")
    return read_spreadsheet(path.name, content, kind)


def load_orders(path):
    return _load(path, "orders")


def load_vehicles(path):
    return _load(path, "vehicles")


def stop_details(order):
    """The optional detail columns for one order, with blanks as None.

    A blank cell (or a missing column) gives None, and extra spaces are trimmed,
    so the output can simply skip anything that is None.
    """
    details = {}
    for column in DETAIL_COLUMNS:
        value = order.get(column)
        text = None if pd.isna(value) else str(value).strip()
        details[column] = text or None
    return details


def included(order):
    """Is this order part of today's plan? Reads the optional "include" column.

    Blank (or no column) or "yes" means include; "no" means leave it out of
    today's plan. Capitals and spaces don't matter. Anything else is an error,
    so a typo like "noo" can't silently drop or keep an order.
    """
    value = order.get("include")
    if pd.isna(value) or str(value).strip() == "":
        return True
    text = str(value).strip().lower()
    if text in ("yes", "no"):
        return text == "yes"
    raise ValueError(f"Order {order.get('order_id')}: include must be yes, no or blank, not {value!r}")


PRIORITIES = ("must", "flexible")


def priority(order):
    """How important is delivering this order today? Reads the optional "priority" column.

    Blank (or no column) or "must" means must; "flexible" means it may be
    dropped first if the vans can't fit everything. Capitals and spaces don't
    matter; anything else is an error.
    """
    value = order.get("priority")
    if pd.isna(value) or str(value).strip() == "":
        return "must"
    text = str(value).strip().lower()
    if text in PRIORITIES:
        return text
    raise ValueError(f"Order {order.get('order_id')}: priority must be must, flexible or blank, not {value!r}")
