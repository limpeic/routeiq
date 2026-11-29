"""Check the whole web app in a real browser (Chromium, driven by Playwright).

Run:  .venv/bin/python tests/check_browser.py
      (once: npm install in frontend/, and .venv/bin/playwright install chromium)

Builds the page, starts a real uvicorn server (offline travel times, fixed
search work and a throwaway database, from helpers.py), and uses the page like
a person: upload the sample files, plan, compare, and come back later.
"""

import helpers  # offline travel times, fixed search work, a throwaway database (first)

import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from helpers import Checklist, start_server

FRONTEND = helpers.ROOT / "frontend"
checks = Checklist()
tmp = tempfile.TemporaryDirectory()
DIST = Path(tmp.name) / "dist"
# A 1x1 transparent PNG, the stand-in for every map tile.
BLANK_PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                          "1f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")
WAIT_MS = 240_000   # Compare plans fastest and balanced: allow a slow machine


build = subprocess.run(["npx", "vite", "build", "--outDir", str(DIST), "--emptyOutDir"], cwd=FRONTEND,
                       capture_output=True, text=True)
assert build.returncode == 0, build.stderr[-800:]
errors = []
with start_server({"ROUTEIQ_FRONTEND_DIST": str(DIST)}) as base:
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        # Any JavaScript error on the page fails the check (scenario 5).
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
        # Map tiles: answered here with a blank image, so the check stays
        # offline and doesn't load OpenStreetMap's servers. Every other request
        # must go to our own server.
        tiles, elsewhere = [], []
        page.route("https://tile.openstreetmap.org/**",
                   lambda route: (tiles.append(route.request.url),
                                  route.fulfill(status=200, content_type="image/png", body=BLANK_PNG)))
        page.on("request", lambda req: None if req.url.startswith((base, "https://tile.openstreetmap.org/"))
                else elsewhere.append(req.url))

        with checks("0. edge: Shortest distance and the custom mix stay hidden until Advanced is opened"):
            # jsdom (the frontend checks) doesn't apply App.css, so only a real browser can show this.
            page.goto(base)
            expect(page.get_by_role("radio", name="Shortest distance")).not_to_be_visible()
            page.get_by_role("button", name="Advanced").click()
            expect(page.get_by_text("Shortest distance")).to_be_visible()
            page.get_by_role("button", name="Advanced").click()
            expect(page.get_by_text("Shortest distance")).not_to_be_visible()

        with checks("V0. normal: with no vans saved the plan form says how to add them; importing the vans fixes it"):
            page.goto(base)
            line = page.get_by_test_id("vans-line")
            expect(line).to_contain_text("No vans yet. Add your vans on My vans, or import a vans file there.")
            line.get_by_role("button", name="Go to My vans").click()
            my_vans = page.get_by_role("region", name="My vans")
            my_vans.get_by_label("Vans file (CSV or Excel)").set_input_files(helpers.DATA / "vehicles.csv")
            my_vans.get_by_role("button", name="Import").click()
            expect(my_vans).to_contain_text("Imported: added V1, V2.")
            page.get_by_role("tab", name="Plan").click()
            expect(line).to_contain_text("Vans: 2 of 2 available today")

        with checks("1. normal: a first visit picks Cheapest; the sample plans with the waiting message shown"):
            page.goto(base)
            expect(page.get_by_role("radio", name="Cheapest")).to_be_checked()
            page.get_by_label("Orders file").set_input_files(helpers.DATA / "orders.csv")   # the saved vans
            page.get_by_label("Date").fill("2026-11-25")
            page.get_by_role("button", name="Plan routes").click()
            expect(page.get_by_role("status")).to_contain_text("Planning routes")
            result = page.get_by_role("region", name="Cheapest plan")
            expect(result).to_be_visible(timeout=WAIT_MS)
            expect(result).to_contain_text("Rp 550.453")
            expect(result).to_contain_text("11 of 11")

        with checks("1b. normal: the map shows each van's road line, numbered stops, start and end markers"):
            area = page.get_by_role("region", name="Map")
            expect(area).to_be_visible()
            expect(area.locator("path.van-line")).to_have_count(2)
            expect(area.locator(".stop-marker")).to_have_count(11)
            expect(area.locator(".place-marker.start")).to_have_count(1)   # both vans load at the kitchen
            expect(area.locator(".place-marker.end")).to_have_count(2)
            expect(area.locator(".leaflet-control-attribution")).to_contain_text("OpenStreetMap")
            expect(area.locator(".map-note")).to_have_count(0)              # road shapes, not straight lines
            assert tiles, "no map tiles were asked for"

        with checks("1c. normal: clicking a stop opens its popup with arrival, window and navigation links"):
            area.locator(".stop-marker[title^='1. Grand Indonesia']").click()
            popup = area.locator(".leaflet-popup")
            expect(popup).to_contain_text("1. Grand Indonesia")
            expect(popup).to_contain_text("Arrives 09:17")
            expect(popup).to_contain_text("Window 08:00-11:00")
            expect(popup.get_by_role("link", name="Google Maps")).to_have_attribute(
                "href", "https://www.google.com/maps/dir/?api=1&destination=-6.1951,106.8209&travelmode=driving")
            expect(popup.get_by_role("link", name="Waze")).to_have_attribute(
                "href", "https://waze.com/ul?ll=-6.1951,106.8209&navigate=yes")

        with checks("2. normal: Compare shows three cards; on the sample both others are the same plan as Cheapest"):
            page.get_by_role("button", name="Compare with other options").click()
            expect(page.get_by_role("status")).to_contain_text("Planning the fastest and balanced options")
            compare = page.get_by_role("region", name="Compare options")
            expect(compare).to_be_visible(timeout=WAIT_MS)
            cards = compare.get_by_role("article")       # (the van panels are articles too)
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

        with checks("7. normal: the van panels show waits, reduced buffers, AT RISK and contact details"):
            # The demo day with every label (see check_demo.py).
            page.get_by_role("radio", name="Cheapest").check()
            page.get_by_label("Orders file").set_input_files(helpers.DATA / "orders_labels.csv")
            page.get_by_role("button", name="Advanced").click()      # its vans file, for this plan only
            page.get_by_label("Use a different vans file for this plan only").set_input_files(
                helpers.DATA / "vehicles_labels.csv")
            expect(page.get_by_test_id("vans-line")).to_contain_text("from vehicles_labels.csv, for this plan only")
            page.get_by_label("Date").fill("2026-11-25")   # (the reload in 3 set it back to today)
            page.get_by_role("button", name="Plan routes").click()
            vans = page.get_by_role("region", name="Vans")
            expect(vans).to_be_visible(timeout=WAIT_MS)
            expect(vans).to_contain_text("Arrives 07:19, wait 41 min (window opens 08:00)")
            expect(vans).to_contain_text("buffer only 10 min (planned 15)")
            expect(vans).to_contain_text("could be 2 min late if traffic is 25% worse (window ends 10:35)")
            expect(vans.get_by_role("link", name="0812-0000-0101")).to_have_attribute("href", "tel:081200000101")
            expect(page.get_by_role("region", name="Skipped orders")).to_contain_text("Kelapa Gading early drop")
            expect(page.get_by_role("region", name="Not planned today")).to_contain_text("Pondok Indah Mall")

        with checks("8. normal: hovering AT RISK shows its explanation; tapping MAYBE shows its own"):
            at_risk = vans.get_by_role("button", name="AT RISK")
            at_risk.hover()
            expect(page.get_by_role("tooltip")).to_contain_text("would arrive late if traffic were 25% worse")
            page.mouse.move(0, 0)
            expect(page.get_by_role("tooltip")).to_have_count(0)
            page.get_by_role("button", name="MAYBE").click()
            expect(page.get_by_role("tooltip")).to_contain_text("would fit if traffic were 25% lighter")

        with checks("9. normal: clicking a stop in a panel highlights it on the map and opens its popup"):
            vans.get_by_role("button", name="2. Mall Kelapa Gading").click()
            area = page.get_by_role("region", name="Map")
            marker = area.locator(".stop-marker.highlighted")
            expect(marker).to_have_count(1)
            expect(marker).to_have_attribute("title", "2. Mall Kelapa Gading (Van 2 (EV))")
            expect(area.locator(".leaflet-popup")).to_contain_text("2. Mall Kelapa Gading")
            expect(marker).to_be_in_viewport()          # the page scrolled the map into view

        with checks("V1. normal: add a van with the form, switch Van 2 off; the next plan uses Van 1 and the new van"):
            page.get_by_label("Use a different vans file for this plan only").set_input_files([])   # back to saved vans
            page.get_by_role("tab", name="My vans").click()
            my_vans = page.get_by_role("region", name="My vans")
            my_vans.get_by_role("button", name="Add a van").click()
            form = page.get_by_role("form", name="Van details")
            form.get_by_label("End point same as start").uncheck()      # this van ends elsewhere
            for label, value in [("Van ID", "V3"), ("Name", "Van 3 (scooter)"), ("Capacity (boxes)", "12"),
                                 ("Start latitude", "-6.2443"), ("Start longitude", "106.798"),
                                 ("End latitude", "-6.1786"), ("End longitude", "106.8686"),
                                 ("Cost per km (Rp)", "700"), ("Driver cost per hour (Rp)", "30000")]:
                form.get_by_label(label, exact=True).fill(value)
            form.get_by_role("button", name="Save van").click()
            expect(my_vans.get_by_role("listitem", name="Van 3 (scooter)")).to_be_visible()
            my_vans.get_by_role("listitem", name="Van 2 (EV)").get_by_role("switch").click()
            expect(my_vans.get_by_role("listitem", name="Van 2 (EV)").get_by_role("switch")).not_to_be_checked()
            page.get_by_role("tab", name="Plan").click()
            expect(page.get_by_test_id("vans-line")).to_contain_text("Vans: 2 of 3 available today")
            page.get_by_label("Orders file").set_input_files(helpers.DATA / "orders.csv")
            page.get_by_role("button", name="Plan routes").click()
            panels = page.get_by_role("region", name="Vans")
            # Wait for the new plan itself (the plan before it also had two vans).
            expect(panels.get_by_role("article", name="Van 3 (scooter)")).to_be_visible(timeout=WAIT_MS)
            expect(panels.get_by_role("article")).to_have_count(2)
            expect(panels.get_by_role("article", name="Van 2 (EV)")).to_have_count(0)

        with checks("V2. regression: on a wide screen every field of the van form stays inside the form"):
            # The "Driver pay" choice once stuck out past the form's right edge
            # (a dropdown is as wide as its longest option).
            page.get_by_role("tab", name="My vans").click()
            page.get_by_role("region", name="My vans").get_by_role("button", name="Add a van").click()
            form = page.get_by_role("form", name="Van details")
            right = form.bounding_box()["x"] + form.bounding_box()["width"]
            sticking_out = [f.evaluate("e => e.closest('label').innerText.split('\\n')[0]")
                            for f in form.locator("input, select").all()
                            if f.bounding_box()["x"] + f.bounding_box()["width"] > right + 0.5]
            assert not sticking_out, f"past the form's right edge: {sticking_out}"
            form.get_by_role("button", name="Cancel").click()
            page.get_by_role("tab", name="Plan").click()

        with checks("6. invariants: the page only talks to our server (and the map tiles)"):
            assert not elsewhere, elsewhere

        with checks("5. invariants: no JavaScript errors on the page"):
            # The 400 above is logged by the browser as a failed request; that's expected.
            real = [e for e in errors if "status of 400" not in e]
            assert not real, real

        # ---- A phone-sized screen (item 8): about an iPhone 14, touch, no mouse ----
        phone = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        phone.route("https://tile.openstreetmap.org/**",
                    lambda route: route.fulfill(status=200, content_type="image/png", body=BLANK_PNG))
        phone.on("pageerror", lambda exc: errors.append(str(exc)))

        def sideways(pg):
            """How far the page can scroll sideways (0: everything fits the screen width)."""
            return pg.evaluate("document.documentElement.scrollWidth - window.innerWidth")

        def too_small(pg, selector, least):
            """The visible elements matching selector less than `least` px tall."""
            return pg.evaluate("""([sel, least]) => [...document.querySelectorAll(sel)]
                .filter((el) => el.offsetParent !== null && el.getBoundingClientRect().height < least)
                .map((el) => el.textContent.trim().slice(0, 40))""", [selector, least])

        with checks("P1. phone: the start page fits the screen width; main buttons are easy to tap (44 px)"):
            phone.goto(base)
            expect(phone.get_by_role("button", name="Plan routes")).to_be_visible()
            assert sideways(phone) <= 0, sideways(phone)
            assert not too_small(phone, ".choice span, button.primary", 44), too_small(phone, ".choice span, button.primary", 44)

        with checks("P2. phone: a planned day fits the screen width, panels one under the other"):
            phone.get_by_label("Orders file").set_input_files(helpers.DATA / "orders_labels.csv")
            phone.get_by_role("button", name="Advanced").click()
            phone.get_by_label("Use a different vans file for this plan only").set_input_files(
                helpers.DATA / "vehicles_labels.csv")
            phone.get_by_label("Date").fill("2026-11-25")
            phone.get_by_role("button", name="Plan routes").click()
            expect(phone.get_by_role("region", name="Vans")).to_be_visible(timeout=WAIT_MS)
            assert sideways(phone) <= 0, sideways(phone)
            van1, van2 = (phone.get_by_role("article", name=n).bounding_box() for n in ("Van 1 (petrol)", "Van 2 (EV)"))
            assert van2["y"] >= van1["y"] + van1["height"], (van1, van2)
            box = phone.get_by_role("region", name="Map").locator(".leaflet-container").bounding_box()
            assert box["width"] >= 300 and box["x"] >= 0 and box["x"] + box["width"] <= 390, box

        with checks("P3. phone: every button is at least 24 px tall; stop names and Compare at least 44 px"):
            assert not too_small(phone, "button", 24), too_small(phone, "button", 24)
            assert not too_small(phone, ".stop-name, .plan button", 44), too_small(phone, ".stop-name, .plan button", 44)

        with checks("P4. phone: tapping AT RISK shows its whole explanation on the screen"):
            phone.get_by_role("region", name="Vans").get_by_role("button", name="AT RISK").tap()
            tip = phone.get_by_role("tooltip")
            expect(tip).to_be_visible()
            b = tip.bounding_box()
            assert b["x"] >= 0 and b["x"] + b["width"] <= 390, b

        with checks("P5. phone: tapping a stop shows it on the map, with its popup on the screen"):
            phone.get_by_role("button", name="2. Mall Kelapa Gading").tap()
            expect(phone.locator(".stop-marker.highlighted")).to_be_in_viewport()
            popup = phone.locator(".leaflet-popup")
            expect(popup).to_contain_text("AT RISK")              # the popup shows AT RISK too
            expect(popup).to_be_in_viewport(ratio=1)              # waits for the page to finish scrolling
            b = popup.bounding_box()
            assert b["x"] >= 0 and b["x"] + b["width"] <= 390, b
            # Nothing (like the map's zoom buttons) covers the popup's corners.
            covered = phone.evaluate("""() => {
                const box = document.querySelector('.leaflet-popup-content').getBoundingClientRect();
                return [[box.left + 4, box.top + 4], [box.right - 4, box.top + 4], [box.left + 4, box.bottom - 4]]
                    .filter(([x, y]) => !document.elementFromPoint(x, y)?.closest('.leaflet-popup'));
            }""")
            assert not covered, f"something covers the popup at {covered}"

        with checks("P6. normal: input warnings show next to the plan"):
            expect(phone.get_by_role("region", name="Please check")).to_contain_text("lost its leading 0")

        with checks("P7. phone: My vans fits the screen; switches and buttons are easy to tap"):
            phone.get_by_role("tab", name="My vans").click()
            expect(phone.get_by_role("region", name="My vans").get_by_role("listitem")).to_have_count(3)
            assert sideways(phone) <= 0, sideways(phone)
            assert not too_small(phone, ".vans-page button, .switch, [role=tab]", 44), \
                too_small(phone, ".vans-page button, .switch, [role=tab]", 44)

        browser.close()

checks.finish(lambda: "Browser check OK: phone size, plan, map (lines, stops, popup links), van panels (labels, explanations, highlight), compare (3 cards, same plan as Cheapest), remembered choice, "
                      "problem list, no page errors")
