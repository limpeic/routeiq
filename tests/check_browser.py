"""Check the whole web app in a real browser (Chromium, driven by Playwright).

Run:  .venv/bin/python tests/check_browser.py
      (once: npm install in frontend/, and .venv/bin/playwright install chromium)

Builds the page, starts a real uvicorn server (offline travel times, fixed
search work and a throwaway database, from helpers.py), and uses the page like
a person: upload the sample files, plan, compare, and come back later.
"""

import helpers  # offline travel times, fixed search work, a throwaway database (first)

import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests
from playwright.sync_api import expect, sync_playwright

from helpers import Checklist

FRONTEND = helpers.ROOT / "frontend"
checks = Checklist()
tmp = tempfile.TemporaryDirectory()
DIST = Path(tmp.name) / "dist"
WAIT_MS = 240_000   # Compare plans fastest and balanced: allow a slow machine


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


build = subprocess.run(["npx", "vite", "build", "--outDir", str(DIST), "--emptyOutDir"], cwd=FRONTEND,
                       capture_output=True, text=True)
assert build.returncode == 0, build.stderr[-800:]
port = free_port()
base = f"http://127.0.0.1:{port}"
server = subprocess.Popen([sys.executable, "-m", "uvicorn", "routeiq.api:app", "--port", str(port)],
                          cwd=helpers.ROOT, env={**os.environ, "ROUTEIQ_FRONTEND_DIST": str(DIST)},
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
errors = []
try:
    for _ in range(100):
        try:
            if requests.get(f"{base}/api/health", timeout=1).ok:
                break
        except requests.ConnectionError:
            time.sleep(0.2)

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        # Any JavaScript error on the page fails the check (scenario 5).
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)

        with checks("1. normal: a first visit picks Cheapest; the sample plans with the waiting message shown"):
            page.goto(base)
            expect(page.get_by_role("radio", name="Cheapest")).to_be_checked()
            page.get_by_label("Orders file").set_input_files(helpers.DATA / "orders.csv")
            page.get_by_label("Vans file", exact=False).set_input_files(helpers.DATA / "vehicles.csv")
            page.get_by_label("Date").fill("2026-11-25")
            page.get_by_role("button", name="Plan routes").click()
            expect(page.get_by_role("status")).to_contain_text("Planning routes")
            result = page.get_by_role("region", name="Cheapest plan")
            expect(result).to_be_visible(timeout=WAIT_MS)
            expect(result).to_contain_text("Rp 550.453")
            expect(result).to_contain_text("11 of 11")

        with checks("2. normal: Compare shows three cards; on the sample both others are the same plan as Cheapest"):
            page.get_by_role("button", name="Compare with other options").click()
            expect(page.get_by_role("status")).to_contain_text("Planning the fastest and balanced options")
            expect(page.get_by_role("region", name="Compare options")).to_be_visible(timeout=WAIT_MS)
            cards = page.get_by_role("article")
            expect(cards).to_have_count(3)
            for name in ("Balanced", "Fastest"):
                expect(page.get_by_role("article", name=name)).to_contain_text("Same plan as Cheapest")

        with checks("3. normal: Fastest is remembered after planning with it and reloading the page"):
            page.get_by_role("radio", name="Fastest").check()
            page.get_by_role("button", name="Plan routes").click()
            expect(page.get_by_role("region", name="Fastest plan")).to_be_visible(timeout=WAIT_MS)
            page.reload()
            expect(page.get_by_role("radio", name="Fastest")).to_be_checked()
            expect(page.get_by_role("radio", name="Cheapest")).not_to_be_checked()

        with checks("4. invalid input: a bad file shows the server's problem list"):
            bad = Path(tmp.name) / "notes.txt"
            bad.write_text("this is not a spreadsheet")
            page.get_by_label("Orders file").set_input_files(bad)
            page.get_by_role("button", name="Plan routes").click()
            expect(page.get_by_role("alert")).to_contain_text("Please fix these problems", timeout=WAIT_MS)

        with checks("5. invariants: no JavaScript errors on the page"):
            # The 400 above is logged by the browser as a failed request; that's expected.
            real = [e for e in errors if "status of 400" not in e]
            assert not real, real

        browser.close()
finally:
    server.terminate()
    server.wait(timeout=10)

checks.finish(lambda: "Browser check OK: plan, compare (3 cards, same plan as Cheapest), remembered choice, "
                      "problem list, no page errors")
