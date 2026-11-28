"""Check that FastAPI serves the built web page next to the API.

Run:  .venv/bin/python tests/check_app.py   (needs `npm install` in frontend/ once)

`npm run build` (in frontend/) turns the React app into plain files in
frontend/dist: index.html and an assets/ folder. FastAPI serves them at /,
so one server (uvicorn) gives both the page and the API. This check builds
the app into a temporary folder (ROUTEIQ_FRONTEND_DIST points there), so it
always tests the current code.
"""

import helpers  # offline travel times (first, before anything else)

import os
import re
import subprocess
import tempfile
import warnings
from pathlib import Path

from helpers import Checklist

warnings.filterwarnings("ignore", message=".*httpx.*")
from fastapi.testclient import TestClient  # noqa: E402

from routeiq.api import app  # noqa: E402

FRONTEND = helpers.ROOT / "frontend"
checks = Checklist()
client = TestClient(app)
tmp = tempfile.TemporaryDirectory()
DIST = Path(tmp.name) / "dist"

with checks("0. setup: the app builds"):
    assert (FRONTEND / "node_modules").exists(), "run `npm install` in frontend/ first"
    out = subprocess.run(["npx", "vite", "build", "--outDir", str(DIST), "--emptyOutDir"], cwd=FRONTEND,
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr[-800:]
    os.environ["ROUTEIQ_FRONTEND_DIST"] = str(DIST)

with checks("1. normal: GET / gives the page, and the files it needs load"):
    page = client.get("/")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html"), page.text[:200]
    assert '<div id="root">' in page.text, page.text[:300]
    files = re.findall(r'(?:src|href)="(/assets/[^"]+)"', page.text)
    assert any(f.endswith(".js") for f in files) and any(f.endswith(".css") for f in files), files
    for path in files:
        response = client.get(path)
        kind = "javascript" if path.endswith(".js") else "css"
        assert response.status_code == 200 and kind in response.headers["content-type"], (path, response.headers)
        assert response.content == (DIST / path.lstrip("/")).read_bytes(), path

with checks("2. normal: the API answers as before next to the page"):
    assert client.get("/api/health").json()["status"] == "ok"
    assert client.get("/api/options").json()["objectives"][0]["label"] == "Cheapest"

with checks("3. edge: unknown /api paths and missing files give 404, not the page"):
    for path in ("/api/nothing-here", "/assets/missing.js"):
        response = client.get(path)
        assert response.status_code == 404 and '<div id="root">' not in response.text, (path, response.text[:200])

with checks("4. invalid input: file paths can't climb out of the assets folder"):
    secret = Path(tmp.name) / "secret.txt"
    secret.write_text("do not serve")
    for path in ("/assets/../../secret.txt", "/assets/%2e%2e/%2e%2e/secret.txt", "/assets/..%2F..%2Fsecret.txt"):
        response = client.get(path)
        assert response.status_code == 404 and "do not serve" not in response.text, (path, response.status_code)

with checks("5. failure: before the app is built, / says how to build it; the API still works"):
    os.environ["ROUTEIQ_FRONTEND_DIST"] = str(Path(tmp.name) / "not-built")
    try:
        response = client.get("/")
        assert response.status_code == 503 and "npm run build" in response.text, (response.status_code, response.text)
        assert client.get("/api/health").status_code == 200
    finally:
        os.environ["ROUTEIQ_FRONTEND_DIST"] = str(DIST)

checks.finish(lambda: f"App check OK: the built page and its {len(files)} files are served at /, next to the API")
