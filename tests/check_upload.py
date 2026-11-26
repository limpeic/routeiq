"""Check file uploads (CSV and Excel) and the template downloads.

Run:  .venv/bin/python tests/check_upload.py

POST /api/plan/upload takes an orders file, an optional vehicles file and the
options (as JSON text). Real files are messy, so this covers what Excel and
people do to them: Indonesian CSVs (; and decimal commas), Google Maps links
instead of coordinates, odd headers, several sheets, empty rows, phone numbers
that lost their leading 0, times stored as fractions of a day, wrong file types.
"""

import helpers  # offline travel times (first, before anything else)

import csv
import datetime
import io
import json
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

from openpyxl import Workbook, load_workbook

from helpers import Checklist, check_plan
from routeiq.orders import load_orders, load_vehicles

warnings.filterwarnings("ignore", message=".*httpx.*")
DATA = helpers.DATA
orders = load_orders(DATA / "orders.csv")
vehicles = load_vehicles(DATA / "vehicles.csv")
ORDER_ROWS = list(csv.reader(open(DATA / "orders.csv", newline="")))      # raw text, header first
VEHICLE_ROWS = list(csv.reader(open(DATA / "vehicles.csv", newline="")))
SAMPLE_COST = 506_893
checks = Checklist()

try:
    from fastapi.testclient import TestClient

    from routeiq.api import MAX_UPLOAD_BYTES, app
    client = TestClient(app)
except ImportError as exc:
    client, MAX_UPLOAD_BYTES, import_error = None, 5_000_000, exc


# ---- Building test files ----------------------------------------------------

def csv_bytes(rows, sep=","):
    out = io.StringIO()
    csv.writer(out, delimiter=sep, lineterminator="\n").writerows(rows)
    return out.getvalue().encode()


def xlsx_bytes(sheets):
    """sheets: {name: rows}; the first one is the first sheet."""
    book = Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def typed(rows, times="time", phones="text"):
    """Raw CSV rows -> Excel-style values: numbers as numbers, times as real
    Excel time cells (or fractions of a day), phones as text (or numbers)."""
    header, out = rows[0], [rows[0]]
    for row in rows[1:]:
        cells = []
        for name, value in zip(header, row):
            if value == "":
                cells.append(None)
            elif name in ("tw_start", "tw_end", "shift_start", "shift_end"):
                h, m = map(int, value.split(":"))
                cells.append(datetime.time(h, m) if times == "time" else (h * 60 + m) / 1440)
            elif name == "phone":
                cells.append(int(value.replace("-", "").replace("+", "").replace(" ", "").lstrip("0"))
                             if phones == "number" and value.startswith("0") else value)
            else:
                try:
                    cells.append(int(value))
                except ValueError:
                    try:
                        cells.append(float(value))
                    except ValueError:
                        cells.append(value)
        out.append(cells)
    return out


def column(rows, name, values):
    """Rows with one column replaced (values: one per data row)."""
    i = rows[0].index(name)
    return [rows[0]] + [r[:i] + [v] + r[i + 1:] for r, v in zip(rows[1:], values)]


def upload(orders_file, vehicles_file=("vehicles.csv", csv_bytes(VEHICLE_ROWS)), options=None):
    assert client is not None, f"routeiq.api is missing or has no uploads: {import_error}"
    files = {"orders_file": orders_file}
    if vehicles_file is not None:
        files["vehicles_file"] = vehicles_file
    data = {"options": json.dumps(options if options is not None else {"traffic": False, "time_limit_seconds": 2})}
    return client.post("/api/plan/upload", files=files, data=data)


def planned(response, orders_table=orders, vehicles_table=vehicles):
    assert response.status_code == 200, (response.status_code, response.text[:600])
    return check_plan(response.json(), orders_table, vehicles_table)


def same_as_sample(response):
    result = planned(response)
    assert result["total_cost"] == SAMPLE_COST, result["total_cost"]
    return result


def problems(response, status=400):
    assert response.status_code == status, (response.status_code, response.text[:400])
    return " | ".join(response.json()["problems"])


# ---- Scenarios --------------------------------------------------------------

with checks("1. normal: sample CSV files give the sample plan"):
    sample = same_as_sample(upload(("orders.csv", csv_bytes(ORDER_ROWS))))
    assert sample["input_warnings"] == [], sample["input_warnings"]

with checks("2. normal: the same data as .xlsx (real Excel time cells)"):
    same_as_sample(upload(("orders.xlsx", xlsx_bytes({"orders": typed(ORDER_ROWS)})),
                          ("vehicles.xlsx", xlsx_bytes({"vehicles": typed(VEHICLE_ROWS)}))))

with checks("3. normal: templates, and one workbook with both sheets"):
    assert client is not None, f"routeiq.api is missing or has no uploads: {import_error}"
    for name, required in (("orders", ["order_id", "customer", "lat", "lng", "maps_link", "quantity", "phone"]),
                           ("vehicles", ["vehicle_id", "capacity", "shift_start", "pay_mode"])):
        response = client.get(f"/api/templates/{name}.csv")
        assert response.status_code == 200 and "attachment" in response.headers["content-disposition"], response
        header = response.text.splitlines()[0].split(",")
        assert all(c in header for c in required) and len(response.text.splitlines()) == 1, header
    book = load_workbook(io.BytesIO(client.get("/api/templates/routeiq.xlsx").content))
    assert book.sheetnames == ["orders", "vehicles"], book.sheetnames
    both = xlsx_bytes({"orders": typed(ORDER_ROWS), "vehicles": typed(VEHICLE_ROWS)})
    same_as_sample(upload(("routeiq.xlsx", both), vehicles_file=None))

with checks("4. normal (Lim 1): ; separators, decimal commas, dots as thousands"):
    def indonesian(rows, money=()):
        out = [rows[0]]
        for row in rows[1:]:
            cells = []
            for name, value in zip(rows[0], row):
                if name in ("lat", "lng", "start_lat", "start_lng", "end_lat", "end_lng"):
                    value = value.replace(".", ",")
                elif name in money and value:
                    value = f"{int(value):,}".replace(",", ".")      # 320000 -> 320.000
                cells.append(value)
            out.append(cells)
        return out
    money = ("cost_per_km", "driver_cost_per_hour", "driver_cost_per_day", "fixed_cost")
    same_as_sample(upload(("orders.csv", csv_bytes(indonesian(ORDER_ROWS), sep=";")),
                          ("vehicles.csv", csv_bytes(indonesian(VEHICLE_ROWS, money), sep=";"))))

coords = list(zip(orders["lat"], orders["lng"]))
LINK_STYLES = [
    "https://www.google.com/maps/place/Somewhere/@{lat},{lng},17z/data=!3m1!4b1!4m6!3m5!8m2!3d{lat}!4d{lng}",
    "https://www.google.com/maps?q={lat},{lng}",
    "https://maps.google.com/?ll={lat},{lng}&z=16",
    "https://www.google.com/maps/dir/?api=1&destination={lat},{lng}&travelmode=driving",
    "https://www.google.com/maps/search/{lat},+{lng}",
]

with checks("5. normal (Lim 2): a maps_link column instead of coordinates"):
    links = [LINK_STYLES[k % len(LINK_STYLES)].format(lat=lat, lng=lng) for k, (lat, lng) in enumerate(coords)]
    rows = column(column(column(ORDER_ROWS, "lat", [""] * len(coords)), "lng", [""] * len(coords)), "area",
                  [r[ORDER_ROWS[0].index("area")] for r in ORDER_ROWS[1:]])
    rows = [rows[0] + ["maps_link"]] + [r + [link] for r, link in zip(rows[1:], links)]
    same_as_sample(upload(("orders.csv", csv_bytes(rows))))

with checks("6. edge (Lim 2): a link pasted into the lat cell, lng left blank"):
    lat_cells = [LINK_STYLES[0].format(lat=lat, lng=lng) for lat, lng in coords]
    rows = column(column(ORDER_ROWS, "lat", lat_cells), "lng", [""] * len(coords))
    same_as_sample(upload(("orders.csv", csv_bytes(rows))))

with checks("7. invalid (Lim 2): a short link, and a link with no coordinates, give clear messages"):
    lat_cells = [r[ORDER_ROWS[0].index("lat")] for r in ORDER_ROWS[1:]]
    lat_cells[2] = "https://maps.app.goo.gl/AbCdEf123"           # O03
    lat_cells[3] = "https://www.google.com/maps/place/Kota+Kasablanka"   # O04
    lng_cells = [r[ORDER_ROWS[0].index("lng")] for r in ORDER_ROWS[1:]]
    lng_cells[2] = lng_cells[3] = ""
    text = problems(upload(("orders.csv", csv_bytes(column(column(ORDER_ROWS, "lat", lat_cells), "lng", lng_cells)))))
    assert "Order O03: the short link https://maps.app.goo.gl/AbCdEf123 has no coordinates in it" in text, text
    assert "open it in a browser" in text.lower(), text
    assert "Order O04: no coordinates found in the link https://www.google.com/maps/place/Kota+Kasablanka" in text, text

with checks("8. edge (Lim 3): headers with other capitals and extra spaces"):
    messy = {"order_id": " Order ID ", "lat": "LAT", "tw_start": "Tw_Start ", "customer": "Customer"}
    rows = [[messy.get(c, c) for c in ORDER_ROWS[0]]] + ORDER_ROWS[1:]
    same_as_sample(upload(("orders.csv", csv_bytes(rows))))

with checks("9. edge (Lim 3): several sheets: the one named orders, else the first"):
    notes = [["These are my notes"], ["Nothing to plan here"]]
    same_as_sample(upload(("book.xlsx", xlsx_bytes({"Notes": notes, "Orders": typed(ORDER_ROWS)}))))
    same_as_sample(upload(("book.xlsx", xlsx_bytes({"Sheet1": typed(ORDER_ROWS), "Sheet2": notes}))))

with checks("10. edge (Lim 3): an empty first row, and empty rows at the end"):
    same_as_sample(upload(("orders.csv", b"\n" + csv_bytes(ORDER_ROWS) + b",,,,\n\n")))
    same_as_sample(upload(("orders.xlsx", xlsx_bytes({"orders": [[None]] + typed(ORDER_ROWS) + [[None], [None]]}))))

with checks("11. invalid (Lim 4): PDF, image, old .xls and other files give clear messages"):
    cases = [("orders.pdf", b"%PDF-1.7\n...", "orders.pdf looks like a PDF, not a spreadsheet"),
             ("photo.png", b"\x89PNG\r\n\x1a\n....", "photo.png looks like an image, not a spreadsheet"),
             ("scan.jpg", b"\xff\xd8\xff\xe0....", "scan.jpg looks like an image, not a spreadsheet"),
             ("orders.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1....", "orders.xls is an old Excel file (.xls)"),
             ("orders.docx", b"PK\x03\x04....", "orders.docx is not a .csv or .xlsx file"),
             ("orders.csv", b"%PDF-1.4 renamed", "orders.csv looks like a PDF, not a spreadsheet")]
    for name, content, expected in cases:
        response = upload((name, content))
        assert response.json().get("error") == "invalid_file", response.text
        assert expected in problems(response), (name, response.text)

with checks("12. edge (Excel trap): a phone that lost its leading 0 is planned, with a warning"):
    result = planned(upload(("orders.xlsx", xlsx_bytes({"orders": typed(ORDER_ROWS, phones="number")}))))
    joined = " | ".join(result["input_warnings"])
    assert "Order O01: phone 81200000101 looks like it lost its leading 0" in joined, result["input_warnings"]
    assert not any("O03" in w for w in result["input_warnings"]), result["input_warnings"]   # +62 is fine

with checks("13. edge (Excel trap): times as fractions of a day, and 8:30 / 08:30:00, become HH:MM"):
    same_as_sample(upload(("orders.xlsx", xlsx_bytes({"orders": typed(ORDER_ROWS, times="fraction")})),
                          ("vehicles.xlsx", xlsx_bytes({"vehicles": typed(VEHICLE_ROWS, times="fraction")}))))
    starts = [r[ORDER_ROWS[0].index("tw_start")] for r in ORDER_ROWS[1:]]
    as_fraction = [repr((int(t[:2]) * 60 + int(t[3:])) / 1440) if t else "" for t in starts]
    same_as_sample(upload(("orders.csv", csv_bytes(column(ORDER_ROWS, "tw_start", as_fraction)))))
    odd = [t.lstrip("0") if t.startswith("0") else t for t in starts]                      # 08:00 -> 8:00
    ends = [r[ORDER_ROWS[0].index("tw_end")] + ":00" if r[ORDER_ROWS[0].index("tw_end")] else ""
            for r in ORDER_ROWS[1:]]                                                       # 11:00 -> 11:00:00
    same_as_sample(upload(("orders.csv", csv_bytes(column(column(ORDER_ROWS, "tw_start", odd), "tw_end", ends)))))

with checks("14. boundary: a header-only file plans nothing; a too-big file is refused"):
    empty = planned(upload(("orders.csv", csv_bytes(ORDER_ROWS[:1]))), orders.iloc[0:0])
    assert empty["total_cost"] == 0, empty["total_cost"]
    big = upload(("orders.csv", csv_bytes(ORDER_ROWS) + b"#" * (MAX_UPLOAD_BYTES + 1)))
    assert big.status_code == 413 and "too big" in " ".join(big.json()["problems"]), big.text[:300]

with checks("15. invalid: no orders file, bad options text, a data problem in an upload"):
    assert client is not None, f"routeiq.api is missing or has no uploads: {import_error}"
    response = client.post("/api/plan/upload", files={"vehicles_file": ("v.csv", csv_bytes(VEHICLE_ROWS))})
    assert "orders_file is missing" in problems(response), response.text
    response = client.post("/api/plan/upload", files={"orders_file": ("o.csv", csv_bytes(ORDER_ROWS)),
                                                      "vehicles_file": ("v.csv", csv_bytes(VEHICLE_ROWS))},
                           data={"options": "{objective: cost"})
    assert "options must be JSON" in problems(response), response.text
    swapped = column(column(ORDER_ROWS, "lat", [r[ORDER_ROWS[0].index("lng")] for r in ORDER_ROWS[1:]]),
                     "lng", [r[ORDER_ROWS[0].index("lat")] for r in ORDER_ROWS[1:]])
    assert "look swapped" in problems(upload(("orders.csv", csv_bytes(swapped))))

with checks("16. integration: the CLI reads .xlsx and Indonesian CSV files too"):
    with tempfile.TemporaryDirectory() as tmp:
        xlsx = Path(tmp) / "orders.xlsx"
        xlsx.write_bytes(xlsx_bytes({"orders": typed(ORDER_ROWS, times="fraction", phones="number")}))
        semi = Path(tmp) / "vehicles.csv"
        semi.write_bytes(csv_bytes([VEHICLE_ROWS[0]] + [[c.replace(".", ",") if "lat" in n or "lng" in n else c
                                                        for n, c in zip(VEHICLE_ROWS[0], r)]
                                                       for r in VEHICLE_ROWS[1:]], sep=";"))
        out = subprocess.run([sys.executable, "solve.py", "--no-traffic", "--time-limit", "2",
                              "--orders", str(xlsx), "--vehicles", str(semi)],
                             cwd=helpers.ROOT, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr[-500:]
    assert "cost Rp 506.893" in out.stdout and "lost its leading 0" in out.stdout, out.stdout[-800:]

checks.finish(lambda: "Upload check OK: CSV, Excel, templates, Indonesian CSVs, Maps links, odd headers, "
                      "sheets, empty rows, wrong file types, lost leading 0s, Excel time fractions, CLI")
