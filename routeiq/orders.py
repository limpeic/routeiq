"""Reading orders.csv.

Use load_orders() instead of a bare pd.read_csv(): pandas guesses column types,
and it would read a phone number like 08120000101 as the number 8120000101,
silently dropping the leading 0. Text columns are read as text here.
"""

import pandas as pd

# Columns that are always text, even if they look like numbers.
TEXT_COLUMNS = ["order_id", "customer", "area", "contact_name", "phone", "items", "notes"]

# Shown to the driver for each stop; the solver never looks at these.
DETAIL_COLUMNS = ["contact_name", "phone", "items", "notes"]


def load_orders(path):
    return pd.read_csv(path, dtype={c: str for c in TEXT_COLUMNS})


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
