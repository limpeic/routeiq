# RouteIQ

Delivery route optimization app for Jakarta businesses (bakeries, florists, caterers, distributors). Users upload daily orders, configure their vehicles, and get optimized routes per vehicle. Currently a portfolio project, designed so it could serve real users later.

## Working rules (follow these every session)

1. **Check what exists first.** At the start of each session, review the project files and git log before writing anything, so you don't rebuild features that already exist.
2. **One feature at a time.** Build one feature, test it, confirm it works, then move to the next. Never leave several features half finished.
3. **Git checkpoints.** Commit before starting anything big or risky. Small low-risk edits (labels, text tweaks) can share one commit. Substantive changes (new logic, data or pipeline changes) each get their own commit. Push to GitHub (`origin`, private repo `limpeic/routeiq`) after each finished checklist item, once its checks pass.
4. **Explain as you go.** The owner (Lim) is learning Python and JavaScript. Briefly explain what each new piece does and why.
5. **No em-dashes** in any text written for the user (UI copy, docs, comments meant for reading).
6. **Secrets live in `.env`.** API keys and other secrets always go in a `.env` file, never in code. `.env` must stay listed in `.gitignore` so it is never committed.
7. **Tests first.** For each new feature: list the test scenarios and expected behaviour first, turn them into checks, run them and show they fail, then build the feature until they pass. Suggest extra scenarios using the categories normal, boundary, edge, invalid input, failure, invariants, integration, regression.

## Setup and running

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pip install -e .          # makes `import routeiq` work from any script
.venv/bin/playwright install chromium   # the browser for check_browser.py (once, ~100 MB)
cd frontend && npm install && npm run build   # the web page (Node.js from Homebrew)
```

- Plan routes: `.venv/bin/python solve.py` (options: `--orders`, `--vehicles`, `--time-limit`, `--date YYYY-MM-DD`, `--traffic`, `--no-traffic`, `--at-risk-pct`, `--maybe-pct`, `--objective`, `--balance`)
- Web app and API (local): `.venv/bin/uvicorn routeiq.api:app --reload`, then http://127.0.0.1:8000 is the page (after `npm run build` in `frontend/`) and http://127.0.0.1:8000/docs lists and tries every endpoint. While working on the page: also `npm run dev` in `frontend/` and open http://localhost:5173 (reloads on every save; passes `/api` on to uvicorn).
- Frontend checks only: `npm test` in `frontend/` (a few seconds).
- README screenshots: `.venv/bin/python tests/make_screenshots.py` (about 3 min; needs internet for the map tiles; writes `docs/screenshots/`). Remake them after a visible UI change.
- Measure planning times: `.venv/bin/python tests/measure_times.py` (not a check; `--plans` or `--compare` for one part). The waiting messages in `routeiq/api.py` come from it.
- **Quick checks (everyday use, while working):** `.venv/bin/python tests/run_all.py --quick` (about 3 min, offline). Skips the slow checks in `SLOW_CHECKS` (`check_scale`, `check_start_plan`, `check_search_limit`, `check_objectives`, `check_integration`, `check_priority`, `check_fastest`, `check_balanced`, `check_saved_plans`, `check_choices`, `check_ui_fixtures`, `check_browser`, as listed in `run_all.py`).
- **Full checks:** `.venv/bin/python tests/run_all.py` (about 38 min, offline; check_fastest alone about 6,5). Run before committing any change to the solver, travel times, traffic or objectives (the slow checks cover big days and the four objectives), and before pushing. Quick is enough for UI, API wiring, docs and test-only changes. Results don't depend on machine speed (see Testing, search limits), but timing does: run plugged in with the lid open (a Mac on battery, or with the lid closed, sleeps in ~15 min cycles even with `caffeinate`, freezing the run), and in the foreground if you want it fast. If a run is too long for one go, run the quick checks, then the slow ones by name (`run_all.py balanced browser choices fastest integration objectives priority saved_plans scale search_limit start_plan ui_fixtures`).
- One check: `.venv/bin/python tests/run_all.py pay` or `.venv/bin/python tests/check_pay.py`.

### Testing (details: `docs/features.md`, Testing in detail)

- Checks are `tests/check_*.py` scripts (plain asserts, no test framework), each starting with `import helpers`. Checks that plan take `solve` from `helpers`, so every plan goes through the invariants (`helpers.check_plan()`, rules 1 to 8, failures start with `[rule N]`). `helpers.py` also has `records()`, `FakeResponse` and `start_server()` for the API, page and browser checks, and gives every check its own throwaway database.
- **Offline:** checks replay saved OSRM answers (`tests/data/travel_matrix.json`, `tests/data/route_lines.json`) and never use the network. After adding a check or data with new places: `ROUTEIQ_TRAVEL_MODE=record .venv/bin/python tests/run_all.py`, then commit the files. After changing what the UI fixtures plan: `ROUTEIQ_TRAVEL_MODE=record .venv/bin/python tests/make_ui_fixtures.py`. Live OSRM: `ROUTEIQ_TRAVEL_MODE=osrm .venv/bin/python tests/check_travel.py`.
- **Machine speed:** in the checks each OR-Tools search stops after a fixed amount of work (`ROUTEIQ_SEARCH_SOLUTION_RATE=12000`, set by `helpers.py`), so plans are the same on a fast, slow or sleeping machine; the app keeps its time limits.
- **Frontend:** `frontend/src/*.test.jsx` (Vitest in jsdom) answer the page's requests from `src/test/fixtures/*.json`, real API answers made by `tests/make_ui_fixtures.py`; after an intended API change run it and commit the fixtures (`check_ui_fixtures.py` fails until then). `check_browser.py` drives a real Chromium (desktop and a 390 x 844 phone).
- **Categories:** normal (one check per feature), boundary and edge (`check_boundaries.py`), invalid inputs (`check_inputs.py`), failure (`check_failures.py`), invariants (every plan), scale (`check_scale.py`), integration (`check_integration.py`, `check_app.py`, `check_browser.py`), My vans (`check_vans.py`), demo data (`check_demo.py`), frontend (`check_frontend.py`, `check_ui_fixtures.py`), regression (`run_all.py`).

## Feature reference

How each feature works is in `docs/features.md`. Read the section before changing a feature, and update it in the same commit. Sections:

- **Orders and vans:** defaults, unloading time and time windows; stop details (contact, phone, items, notes); include column (not planned today); priority column (must, flexible); labels demo (`data/orders_labels.csv`); driver max hours; start and end points; driver pay modes; files (CSV, Excel, Google Maps links, the Excel traps); input validation.
- **Solver:** safety buffer and reduced-buffer notes; traffic factors, rounds and careful rounds; starting plans (`repair_start_plan()`); objectives (cost, distance, fastest in two passes, balanced); internal steering costs; AT RISK and MAYBE.
- **Web API:** endpoints and answers; saved plans (SQLite, inputs key, references); Compare (`POST /api/plan/choices`); map data (road lines, places); My vans (`/api/vans`, where a plan's vans come from).
- **Web page:** files and build; map; van panels and lists; messages, problems, warnings and phone screens; My vans page.

## Tech stack

- **Backend:** Python, FastAPI, pandas for Excel/CSV upload
- **Solver:** Google OR-Tools (vehicle routing with capacities and time windows)
- **Travel times:** OSRM (free, OpenStreetMap). Use the public demo server (`router.project-osrm.org`) during early development; self-host with Docker later.
- **Frontend:** React (plain JavaScript, built with Vite) with Leaflet and OpenStreetMap tiles
- **Database:** SQLite (`data/routeiq.db`: saved plans and My vans)

## Key design decisions

- **Travel-time provider is isolated.** One function, something like `get_travel_matrix(locations) -> (time_matrix, distance_matrix)`. Today it calls OSRM with the full table. Later it can be swapped for Google Routes API or a "near pairs only" version without changing the rest of the app.
- **Full matrix for v1.** OSRM is free, so fetch every pair. Cost-saving tricks come later.
- **Time-of-day traffic factors.** OSRM has no traffic, so multiply its travel times by a user-editable factor table keyed by area, day type (weekday/weekend) and time slot. Example: South Jakarta, weekday, 07:00 to 09:00, x1.8.
- **Vehicle costs:** each vehicle has one cost per km and one driver cost per hour (EVs just get a lower cost per km), plus an optional fixed cost for using the vehicle and an optional max km per day (EV range).
- **Driver cost covers the whole shift.** The driver is paid from leaving the start point to arriving at the end point, including waiting and unloading, not just driving. In OR-Tools this is a span cost on the time dimension (`SetSpanCostCoefficientForVehicle`). The solver can delay a van's departure to cut waiting time.
- **Separate start and end points** per vehicle.
- **Infeasible orders:** use OR-Tools disjunctions (drop penalties) so the solver can skip orders it can't fit, and flag them.
- **Courier outsourcing:** set an order's drop penalty to its third-party courier fee (e.g. Gojek). If the solver skips it, label it "send via courier".
- **Addresses:** v1 accepts coordinates or pasted Google Maps links (which contain coordinates). Text-address geocoding comes later.
- **Driver navigation:** no API. Each stop gets free deep links:
  - Google Maps: `https://www.google.com/maps/dir/?api=1&destination=LAT,LNG&travelmode=driving`
  - Waze: `https://waze.com/ul?ll=LAT,LNG&navigate=yes`

## Optimization objectives

Always report cost, time and distance regardless of objective.

- **Lowest cost:** arc cost = cost_per_km x distance, plus span cost = driver_cost_per_hour x shift length (start to end, waiting included), plus vehicle fixed cost
- **Shortest distance:** arc cost = distance
- **Fastest:** the earliest time the last used van is back, then the lowest cost that keeps it: two passes, with a helper "LastReturn" dimension (not OR-Tools' global span, which would reward leaving late). See `docs/features.md`, Objectives.
- **Balanced:** weighted mix of cost and finish time, set by a slider

## Build order

1. **Solver script (CLI).** Sample CSVs (about 10 Jakarta orders, 2 vans) -> OSRM matrix -> OR-Tools with capacities and time windows -> print each van's stops, arrival times, totals, and Google Maps links.
2. **Constraints:** driver max hours, separate start/end, infeasible order flagging, traffic factors.
3. **Objectives:** the four modes, all metrics reported.
4. **API and dashboard:** FastAPI endpoints, file upload, React map with color-coded routes, arrival times, capacity use.
5. **Driver view:** mobile web page per driver, one stop at a time, Google Maps / Waze buttons, Done button that records timestamps.
6. **Courier outsourcing and comparisons:** drop-penalty couriers, compare objectives, compare against a manual plan.

### Step 2 checklist (one at a time; test, commit, then wait for Lim's OK)

- [x] 1. Disjunctions: skip orders that cannot fit (high drop penalty), print skipped orders with the likely reason (capacity, time window, shift)
- [x] 2. Unloading time: default setting (10 min), overridable per order in orders.csv
- [x] 3. Optional time windows: blank window means any time within the vehicle's working hours
- [x] 4. Safety buffer setting (default 15 min): planned arrival at least that long before each window ends
- [x] 5. Driver max working hours per vehicle
- [x] 6. Separate start and end points: change sample data so vans start and end in different places, check routes
- [x] 7. Traffic factors: explain options and recommend one first, wait for Lim's answer before coding
- [x] 8. Customer name, phone, items and notes columns in orders.csv: ignored by the solver, shown in the output for each stop
- [x] 9. Driver pay mode per vehicle, three options:
   - "hourly_flexible" (current behaviour): paid from departure to return; the solver can delay departure.
   - "hourly_fixed": paid from shift start to return; the van leaves at shift start.
   - "daily": a fixed cost when the van is used; the van may leave any time after shift start.
   - (Revised: all modes get small internal costs for waiting and for finishing late.)

- [x] 10. Optional "include" column in orders.csv: blank or yes = include, no = leave out of today's plan. Excluded orders are listed separately in the output as "Not planned today", not as skipped.
- [x] 11. Optional "priority" column in orders.csv: blank or "must" = huge drop penalty, "flexible" = a smaller penalty that is still far above any route cost, so flexible orders are only dropped before must orders when something has to be dropped. Skipped flexible orders should say so in the output. Add a test where the vans are too full and a flexible order gets dropped instead of a must order.
- [x] 12. Delivery confidence labels:
   - (a) At risk: after planning, re-time the final plan with traffic factors 25% worse. Flag any stop that would then miss its window as "AT RISK", with how late it would be. Don't change the plan, only flag.
   - (b) Maybe: for each skipped order, check whether it would fit with traffic factors 25% lighter. If yes, label it "MAYBE (possible if traffic is light)" instead of plain skipped.
   - Both percentages are settings. Add a test for each label.

### Step 3 checklist (one at a time; test, commit, then wait for Lim's OK)

- [x] 1. Objective setting plus shortest distance (solver points per objective; penalties sized in the objective's own units)
- [x] 2. Fastest: the last van's return time, then lowest cost (Lim chose option A)
- [x] 3. Balanced (Lim chose option A): slider 0 to 100 mixes "% above the best cost" and "% above the best finish", with the best values from a lowest-cost and a fastest solve. Finish = duration from shift start, not clock time. Accept earlier lowest-cost and fastest results so the comparison mode (build step 6) can reuse them instead of solving again.

### Step 4 decisions (Lim, 2026-11-26)

- A. The browser waits for the plan (no background jobs yet), showing a message like "Planning routes, usually 10 to 40 seconds".
- B. Route lines follow the roads: one OSRM route request per van, behind `routeiq/travel.py`, with offline replay for checks.
- C. React with plain JavaScript (no TypeScript). Explain the JavaScript and React parts as they are built.
- D. Leaflet with OpenStreetMap tiles.
- E. CSV and Excel uploads. Excel traps to handle: phone numbers that already lost their leading 0 (warn, e.g. "phone 81200000103 looks like it lost its leading 0"), and times stored as fractions of a day (convert back to HH:MM).
- F. Before Step 4: fastest plans in two passes (earliest finish first, then the cheapest plan that keeps it), with a full check run.

### Step 4 decisions for items 5 to 8 (Lim, 2026-11-27)

- G. Objective choice (revised 2026-11-28): the user picks one objective before planning, as three clear buttons: Cheapest (`objective=cost`, the default for first-time users), Balanced (balance 50) and Fastest (`objective=fastest`). Shortest distance and the 0 to 100 slider go under "Advanced". Only the chosen plan is calculated, with that objective's waiting message from `GET /api/options`. The app remembers the last choice (browser storage) and preselects it next time. After a plan appears, a "Compare with other options" button calculates the other two through `POST /api/plan/choices`, reusing the saved plan(s), and shows the three cards side by side with real cost and finish time, saying "Same plan as ..." when two match.
- H. Lim is new to JavaScript and React: after building, walk through the main files, and leave one small change for Lim to make.

### Step 4 decisions for My vans (Lim, 2026-11-29)

- I. Vans are entered once on a "My vans" page (add, edit, remove), saved in the database and reused for every plan, each with an "available today" switch. Importing a vans file merges by van ID: new IDs added, known IDs updated, other vans kept.
- J. Plans use the saved vans by default. Under "Advanced" on the plan form, "Use a different vans file for this plan only" (not saved) keeps demo files like `vehicles_labels.csv` and what-if plans working. With no saved vans and no file, a clear message says how to add vans.

### Step 4 checklist (one at a time; tests first, commit, then wait for Lim's OK)

- [x] 0. Fastest two-pass fix (decision F)
- [x] 1. FastAPI `POST /api/plan` (JSON orders, vans, options) and `GET /api/health`. Bad input: 400 with the list of problems. Travel failures: 503.
- [x] 2. Upload endpoint for CSV and Excel (with the two Excel traps), plus blank template downloads
- [x] 3. Save each plan in SQLite (`GET /api/plans`, `GET /api/plans/{id}`). Also save the lowest-cost and fastest results balanced used, so moving the slider reuses them (`references`) instead of planning them again.
- [x] 4. Road-shaped route lines from OSRM, with offline replay
- [x] 5. React app (Vite, plain JS) served by FastAPI: upload form, options (objectives, default lowest cost, and waiting messages from `GET /api/options`), totals
- [x] 6. Map: one colour per van, numbered stops, start and end markers, popups with arrival, window, Maps/Waze links
- [x] 7. Van panels: stops with arrival, waits, AT RISK, capacity bar, cost, km, time; skipped (MAYBE, flexible) and "Not planned today" lists
- [x] 8. Loading message, readable list of input problems, phone-sized screen check
- [x] 9. My vans (decisions I and J): saved vans with an "available today" switch, add / edit / remove / import, used by every plan unless a one-off vans file is given

## Courier feature (later, build step 6)

Notes only. Don't build any of this yet.

- Courier settings: base fee, fee per km, max boxes per courier order, and a busy-time factor table (by day type and time slot, like traffic factors).
- Estimated fee per order = (base + per km x distance from start point) x busy-time factor. Optional "courier_fee" column in orders.csv overrides the estimate for that order.
- Optional "allow_courier" column per order. Only orders with allow_courier = yes and boxes <= max boxes can go by courier.
- For courier-allowed orders, the drop penalty equals the estimated courier fee, so the solver picks van or courier by cost.
- After booking, the owner or driver enters the actual fee in the app. Reports show estimated vs actual, and the app suggests adjusting the base fee, per km rate or busy-time factors when actual fees are consistently different.
- UI rule: penalties are internal solver values and are never shown to drivers or owners. For courier-allowed orders, show the fee as "Courier cost" and include it in the totals. Never use the word "penalty" in the UI.

## Deferred (do not build yet)

- Overtime pay past shift end (a separate idea, not part of step 2 item 9)
- Ganjil genap (odd-even plate) rules
- Google Maps API, geocoding, caching, near-pairs matrix
- Live road closures (drivers' Google Maps / Waze handle these)
- `allowed_areas` per vehicle: optional column in `vehicles.csv`, comma-separated (e.g. "Selatan, Barat"; the same five areas as the traffic table). Blank = the van can go anywhere. The solver keeps each van inside its allowed areas. An order no allowed van can reach is skipped with the reason "no van serves this area".
- Manual road closures, simple version first: a closures file or form with a point, a radius and an optional time range. Orders inside a closed area are flagged, and trips passing through it get extra time. Works with the public OSRM. Routing around a specific street (needs a self-hosted OSRM) and re-planning during the day belong to the later live tracking feature.
- A limit on how long saved plans are kept (they contain customer names and phone numbers).
- Transfer points / cross-docking
- Live tracking and dynamic replanning
- AI assistant
