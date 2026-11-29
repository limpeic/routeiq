"""Make the README screenshots in docs/screenshots/ (not a check).

Run:  .venv/bin/python tests/make_screenshots.py
      (once: npm install in frontend/, and .venv/bin/playwright install chromium)

Like check_browser.py, it builds the page and starts a real server with
offline travel times, fixed search work and a throwaway database (helpers.py),
so the plans are the same every time. Unlike the check, it loads the real
OpenStreetMap tiles (a few dozen images), so the maps look real; that needs
internet. Takes a few minutes (Compare plans two more options).

Screenshots:
  overview.png      the whole page after planning the labels demo
  plan_form.png     the plan form: orders file, objective, Advanced, vans file
  map.png           the labels demo on the map, with a stop's popup open
  van_panels.png    the labels demo's van panels (waits, buffers, AT RISK)
  skipped.png       skipped orders (MAYBE, flexible) and "Not planned today"
  compare.png       Compare on data/orders_flexible.csv (three different plans)
  my_vans.png       My vans, with the "Add a van" form open
  phone.png         the labels demo on a phone-sized screen
"""

import helpers  # offline travel times, fixed search work, a throwaway database (first)

import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from helpers import start_server

OUT = helpers.ROOT / "docs" / "screenshots"
FRONTEND = helpers.ROOT / "frontend"
WAIT_MS = 360_000
DATE = "2026-11-25"   # a weekday, so weekday traffic (the labels demo's date)

tmp = tempfile.TemporaryDirectory()
DIST = Path(tmp.name) / "dist"
subprocess.run(["npx", "vite", "build", "--outDir", str(DIST), "--emptyOutDir"], cwd=FRONTEND,
               capture_output=True, check=True)
OUT.mkdir(parents=True, exist_ok=True)


def shot(target, name):
    target.screenshot(path=str(OUT / name), animations="disabled")
    print(f"  {name}")


def plan_labels_demo(page):
    """Choose the labels demo files (its own vans file, for this plan only) and plan."""
    page.get_by_label("Orders file").set_input_files(helpers.DATA / "orders_labels.csv")
    page.get_by_role("button", name="Advanced").click()
    page.get_by_label("Use a different vans file for this plan only").set_input_files(
        helpers.DATA / "vehicles_labels.csv")
    page.get_by_label("Date").fill(DATE)
    page.get_by_label("Date").blur()     # no typing highlight in the screenshot


def wait_for_tiles(page):
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(800)          # let the tiles fade in


with start_server({"ROUTEIQ_FRONTEND_DIST": str(DIST)}) as base:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
        page.goto(base)

        # My vans: import the sample vans, then open the "Add a van" form.
        page.get_by_role("tab", name="My vans").click()
        my_vans = page.get_by_role("region", name="My vans")
        my_vans.get_by_label("Vans file (CSV or Excel)").set_input_files(helpers.DATA / "vehicles.csv")
        my_vans.get_by_role("button", name="Import").click()
        expect(my_vans).to_contain_text("Imported: added V1, V2.")
        my_vans.get_by_role("button", name="Add a van").click()
        shot(my_vans, "my_vans.png")
        my_vans.get_by_role("button", name="Cancel").click()

        # The plan form, filled in for the labels demo.
        page.get_by_role("tab", name="Plan").click()
        plan_labels_demo(page)
        shot(page.locator("form.plan-form"), "plan_form.png")

        # The labels demo planned: map, van panels, skipped lists.
        page.get_by_role("button", name="Plan routes").click()
        vans = page.get_by_role("region", name="Vans")
        expect(vans).to_be_visible(timeout=WAIT_MS)
        vans.get_by_role("button", name="2. Mall Kelapa Gading").click()   # highlight it, open its popup
        area = page.get_by_role("region", name="Map")
        area.scroll_into_view_if_needed()
        wait_for_tiles(page)
        shot(area, "map.png")
        shot(vans, "van_panels.png")
        page.screenshot(path=str(OUT / "overview.png"), full_page=True, animations="disabled")
        print("  overview.png")
        # Both lists in one picture, with MAYBE's explanation open.
        skipped = page.get_by_role("region", name="Skipped orders")
        skipped.get_by_role("button", name="MAYBE").click()
        top = skipped.bounding_box()
        bottom = page.get_by_role("region", name="Not planned today").bounding_box()
        page.screenshot(path=str(OUT / "skipped.png"), full_page=True, animations="disabled",
                        clip={"x": top["x"], "y": top["y"] + page.evaluate("window.scrollY"),
                              "width": top["width"], "height": bottom["y"] + bottom["height"] - top["y"]})
        print("  skipped.png")
        page.mouse.click(5, 5)          # close the explanation

        # Compare on the flexible demo (wide windows, so the three options differ), saved vans.
        page.get_by_label("Use a different vans file for this plan only").set_input_files([])
        page.get_by_label("Orders file").set_input_files(helpers.DATA / "orders_flexible.csv")
        page.get_by_role("button", name="Plan routes").click()
        expect(page.get_by_role("button", name="Compare with other options")).to_be_visible(timeout=WAIT_MS)
        page.get_by_role("button", name="Compare with other options").click()
        compare = page.get_by_role("region", name="Compare options")
        expect(compare).to_be_visible(timeout=WAIT_MS)
        shot(compare, "compare.png")

        # A phone: the labels demo with a stop opened from its van panel.
        phone = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                                 device_scale_factor=2)
        phone.goto(base)
        plan_labels_demo(phone)
        phone.get_by_role("button", name="Plan routes").click()
        phone_vans = phone.get_by_role("region", name="Vans")
        expect(phone_vans).to_be_visible(timeout=WAIT_MS)
        phone_vans.get_by_role("button", name="2. Mall Kelapa Gading").tap()
        wait_for_tiles(phone)
        shot(phone, "phone.png")
        browser.close()

print(f"Screenshots saved in {OUT.relative_to(helpers.ROOT)}/")
