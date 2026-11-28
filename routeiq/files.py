"""Reading orders and vehicles from uploaded or local files (CSV and Excel).

Used by load_orders() / load_vehicles() (the CLI and the checks) and by the
web API, so every way in reads files the same way.

Real files are messy. This module copes with:
  - the file type: decided from the first bytes, not the name (a PDF renamed
    to .csv is still a PDF), with a clear message for PDFs, images, old .xls;
  - CSVs saved by Excel with Indonesian settings: ";" between columns,
    decimal commas (-6,2443) and dots between thousands (320.000);
  - Excel workbooks with several sheets: the one named "orders" (or
    "vehicles"), else the first;
  - empty rows (before the header, between rows, at the end);
  - headers with other capitals or extra spaces (" Order ID " -> order_id);
  - Excel times: real time cells, or numbers that are fractions of a day
    (0.354166... = 08:30), plus 8:30 and 08:30:00;
  - phone numbers Excel stored as numbers, losing the leading 0 (a warning);
  - Google Maps links instead of coordinates (a maps_link column, or a link
    pasted into the lat cell).
"""

import csv
import datetime
import io
import re
import urllib.parse
import zipfile

import pandas as pd

from routeiq.validate import InputProblems, blank

# Columns by what they hold.
ORDER_TEXT = ["order_id", "customer", "area", "include", "priority", "contact_name", "phone", "items",
              "notes", "maps_link"]
VEHICLE_TEXT = ["vehicle_id", "name", "pay_mode"]
TIME_COLUMNS = ["tw_start", "tw_end", "shift_start", "shift_end"]
COORDINATE_COLUMNS = ["lat", "lng", "start_lat", "start_lng", "end_lat", "end_lng"]
# Whole amounts where "320.000" (Indonesian thousands) means 320000.
AMOUNT_COLUMNS = ["quantity", "capacity", "cost_per_km", "driver_cost_per_hour", "driver_cost_per_day",
                  "fixed_cost"]
DECIMAL_COLUMNS = ["service_min", "max_hours"]

# The columns of the blank templates, in this order.
ORDER_TEMPLATE = ["order_id", "customer", "lat", "lng", "maps_link", "quantity", "tw_start", "tw_end",
                  "service_min", "area", "include", "priority", "contact_name", "phone", "items", "notes"]
VEHICLE_TEMPLATE = ["vehicle_id", "name", "capacity", "start_lat", "start_lng", "end_lat", "end_lng",
                    "shift_start", "shift_end", "cost_per_km", "driver_cost_per_hour", "fixed_cost",
                    "max_hours", "pay_mode", "driver_cost_per_day"]
SHEET_NAMES = {"orders": ("orders",), "vehicles": ("vehicles", "vans")}


class FileProblems(InputProblems):
    """The file itself can't be read (wrong type, unreadable)."""

    def __init__(self, problems):
        super().__init__("file", problems)


# ---- Reading ------------------------------------------------------------------

def read_spreadsheet(name, content, kind):
    """Bytes of an uploaded or local file -> a clean DataFrame.

    kind: "orders" or "vehicles". Warnings (e.g. a lost leading 0) are in
    the returned table's .attrs["warnings"]. Raises FileProblems if the file
    can't be read, InputProblems for bad Google Maps links.
    """
    rows = _xlsx_rows(name, content, kind) if file_type(name, content) == "xlsx" else _csv_rows(content)
    return clean_rows(rows, kind)


def file_type(name, content):
    """'csv' or 'xlsx'; anything else raises FileProblems with a clear message."""
    advice = "Upload a .csv or .xlsx file (in Excel: File > Save As > CSV or Excel Workbook)."
    head = content[:8]
    if head.startswith(b"%PDF"):
        raise FileProblems([f"{name} looks like a PDF, not a spreadsheet. {advice}"])
    if head.startswith((b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"RIFF", b"BM")):
        raise FileProblems([f"{name} looks like an image, not a spreadsheet. {advice}"])
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        raise FileProblems([f"{name} is an old Excel file (.xls). Open it in Excel and save it as "
                            f".xlsx (Excel Workbook), then upload that."])
    if head.startswith(b"PK\x03\x04"):  # a zip: .xlsx, but also .docx, .pptx, ...
        try:
            if "xl/workbook.xml" in zipfile.ZipFile(io.BytesIO(content)).namelist():
                return "xlsx"
        except zipfile.BadZipFile:
            pass
        raise FileProblems([f"{name} is not a .csv or .xlsx file. {advice}"])
    if b"\x00" in content[:4096]:
        raise FileProblems([f"{name} is not a .csv or .xlsx file. {advice}"])
    return "csv"


def _csv_rows(content):
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("cp1252", errors="replace")  # older Windows Excel
    lines = text.splitlines()
    first = next((line for line in lines if line.strip(" ,;\t")), "")
    # The separator is whichever of , ; or tab the header line uses most.
    # (Excel with Indonesian settings saves CSVs with ";".)
    separator = max([",", ";", "\t"], key=first.count)
    return list(csv.reader(io.StringIO(text), delimiter=separator))


def _xlsx_rows(name, content, kind):
    from openpyxl import load_workbook  # only needed for Excel files

    try:
        book = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # a damaged or password-protected file
        raise FileProblems([f"{name} could not be opened as an Excel file ({type(exc).__name__})."]) from exc
    sheet = sheet_for(book.sheetnames, kind) or book.sheetnames[0]
    return [list(row) for row in book[sheet].iter_rows(values_only=True)]


def sheet_for(sheet_names, kind):
    """The sheet named for this kind ("orders", "vehicles"/"vans"), or None."""
    by_name = {s.strip().lower(): s for s in sheet_names}
    return next((by_name[n] for n in SHEET_NAMES[kind] if n in by_name), None)


def workbook_has_sheet(name, content, kind):
    """True if this is an Excel file with a sheet for this kind."""
    try:
        if file_type(name, content) != "xlsx":
            return False
    except FileProblems:
        return False
    from openpyxl import load_workbook
    return sheet_for(load_workbook(io.BytesIO(content), read_only=True).sheetnames, kind) is not None


# ---- Cleaning -------------------------------------------------------------------

def header_name(value):
    """' Order ID ' -> 'order_id'."""
    return re.sub(r"\s+", "_", str(value).replace(" ", " ").strip().lower())


def clean_rows(rows, kind):
    """Raw rows (header first) -> a clean DataFrame. Empty rows are dropped."""
    rows = [r for r in rows if any(not blank(v) for v in r)]
    if not rows:
        frame = pd.DataFrame()
        frame.attrs["warnings"] = []
        return frame
    header = [header_name(h) if not blank(h) else None for h in rows[0]]
    keep = [i for i, h in enumerate(header) if h]
    records = [{header[i]: (row[i] if i < len(row) else None) for i in keep} for row in rows[1:]]
    return clean_records(records, kind, columns=[header[i] for i in keep])


def clean_records(records, kind, columns=None):
    """Rows as dicts (from a file or from JSON) -> a clean DataFrame."""
    columns = columns or list(dict.fromkeys(k for r in records for k in r))
    records = [{header_name(k): v for k, v in r.items()} for r in records]
    columns = [header_name(c) for c in columns]
    text = ORDER_TEXT if kind == "orders" else VEHICLE_TEXT
    warnings, problems = [], []
    for row_number, r in enumerate(records, start=1):
        for column in columns:
            value = r.get(column)
            if blank(value):
                r[column] = None
            elif column in text:
                r[column] = _text(value)
            elif column in TIME_COLUMNS:
                r[column] = _time(value)
            elif column in COORDINATE_COLUMNS:
                r[column] = _number(value, thousands=False)
            elif column in AMOUNT_COLUMNS:
                r[column] = _number(value, thousands=True)
            elif column in DECIMAL_COLUMNS:
                r[column] = _number(value, thousands=False)
            elif isinstance(value, str):
                r[column] = value.strip()
        if kind == "vehicles":
            who = f"Van {r.get('vehicle_id')}" if r.get("vehicle_id") else f"Van on row {row_number}"
            for prefix in ("start_", "end_"):
                _coordinates_from_link(r, who, problems, prefix)
        if kind == "orders":
            who = f"Order {r.get('order_id')}" if r.get("order_id") else f"Order on row {row_number}"
            _coordinates_from_link(r, who, problems)
            phone = r.get("phone")
            if phone and re.fullmatch(r"8\d{8,12}", phone):
                warnings.append(f"{who}: phone {phone} looks like it lost its leading 0 (Excel drops it "
                                f"from numbers); it may need to be 0{phone}")
    if problems:
        raise InputProblems(kind, problems)
    filled = ("lat", "lng") if kind == "orders" else ("start_lat", "start_lng", "end_lat", "end_lng")
    for column in filled:          # columns filled from a link, when the file had only the link
        if any(column in r for r in records) and column not in columns:
            columns.append(column)
    frame = pd.DataFrame(records, columns=columns)
    for column in COORDINATE_COLUMNS + AMOUNT_COLUMNS + DECIMAL_COLUMNS:
        if column in frame.columns:
            frame[column] = _numeric_if_possible(frame[column])
    frame.attrs["warnings"] = warnings
    return frame


def _text(value):
    if isinstance(value, float) and value == int(value):
        value = int(value)  # Excel keeps every number as 81200000101.0
    return str(value).strip() or None


def _time(value):
    """Excel and typed times -> 'HH:MM' (anything else is left for the checks to report)."""
    if isinstance(value, datetime.datetime):
        value = value.time()
    if isinstance(value, datetime.time):
        return f"{value.hour:02d}:{value.minute:02d}"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _fraction_to_hhmm(value) or str(value)
    text = str(value).strip()
    match = re.fullmatch(r"(\d{1,2}):(\d{2})(?::\d{2})?", text)   # 8:30, 08:30, 08:30:00
    if match:
        return f"{int(match.group(1)):02d}:{match.group(2)}"
    try:
        return _fraction_to_hhmm(float(text.replace(",", "."))) or text
    except ValueError:
        return text


def _fraction_to_hhmm(day_fraction):
    """Excel stores 08:30 as 0.354166... (a fraction of a day)."""
    if 0 <= day_fraction < 1:
        minutes = round(day_fraction * 1440)
        return f"{minutes // 60:02d}:{minutes % 60:02d}"
    return None


def _number(value, thousands):
    """A cell -> a number if it is one, else the text as it was (for the checks to report).

    "-6,2443" -> -6.2443 (decimal comma). With thousands=True (whole amounts
    like costs) "320.000" -> 320000 and "1.234,5" -> 1234.5.
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    text = str(value).strip().replace(" ", "")
    if re.search(r"(google\.|goo\.gl|https?://)", text):
        return str(value).strip()                         # a link: handled separately
    if thousands and re.fullmatch(r"-?\d{1,3}(\.\d{3})+(,\d+)?", text):
        text = text.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d+,\d+", text):
        text = text.replace(",", ".")
    try:
        number = float(text)
    except ValueError:
        return str(value).strip()
    return int(number) if number == int(number) and "." not in text else number


def _numeric_if_possible(series):
    """A column of numbers becomes a real number column; any text left in it
    stays text, so validate.py can name the cell."""
    values = [v for v in series if v is not None]
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values):
        return pd.to_numeric(series)
    return series


# ---- Google Maps links ----------------------------------------------------------

LINK_PATTERNS = [
    r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)",          # the exact place, in data=...
    r"@(-?\d+\.\d+),(-?\d+\.\d+)",              # the map's centre, /@lat,lng,17z
]
LINK_PARAMETERS = ["q", "query", "ll", "destination", "daddr", "center"]
SHORT_LINK_HOSTS = ("maps.app.goo.gl", "goo.gl", "g.co")


def coordinates_from_link(link):
    """(lat, lng) from a Google Maps link, or None if it has none.

    Short links (maps.app.goo.gl/...) never contain coordinates; they would
    have to be opened on the internet to find out where they point.
    """
    url = urllib.parse.unquote(link.strip())
    for pattern in LINK_PATTERNS:
        match = re.search(pattern, url)
        if match:
            return float(match.group(1)), float(match.group(2))
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    for name in LINK_PARAMETERS:
        for value in query.get(name, []):
            match = re.fullmatch(r"\s*(-?\d+\.\d+)\s*,\s*\+?\s*(-?\d+\.\d+)\s*", value)
            if match:
                return float(match.group(1)), float(match.group(2))
    match = re.search(r"/(?:search|place|dir)/(-?\d+\.\d+),\s*\+?\s*(-?\d+\.\d+)", url)
    if match:
        return float(match.group(1)), float(match.group(2))
    return None


def is_link(value):
    return isinstance(value, str) and bool(re.search(r"(google\.|goo\.gl|https?://|maps\.app)", value))


def _coordinates_from_link(r, who, problems, prefix=""):
    """Fill lat/lng from a maps_link column, or from a link pasted into lat/lng.

    prefix: "" for an order (lat, lng, maps_link); "start_" or "end_" for a
    van (start_lat, start_lng, start_maps_link, and the same for end).
    """
    lat, lng, link_column = f"{prefix}lat", f"{prefix}lng", f"{prefix}maps_link"
    link = next((r.get(c) for c in (lat, lng) if is_link(r.get(c))), None)
    if link is None and (blank(r.get(lat)) or blank(r.get(lng))) and r.get(link_column):
        link = r[link_column]
    if link is None:
        return
    host = urllib.parse.urlparse(link if "://" in link else "https://" + link).netloc.lower()
    point = coordinates_from_link(link)
    if point is None and host.endswith(SHORT_LINK_HOSTS):
        problems.append(f"{who}: the short link {link} has no coordinates in it. Open it in a browser, "
                        f"then copy the full link from the address bar (or the coordinates).")
    elif point is None:
        problems.append(f"{who}: no coordinates found in the link {link}. Use a link with @lat,lng in it "
                        f"(or type the coordinates).")
    else:
        r[lat], r[lng] = point
