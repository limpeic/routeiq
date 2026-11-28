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
- Measure planning times: `.venv/bin/python tests/measure_times.py` (not a check).
- **Quick checks (everyday use, while working):** `.venv/bin/python tests/run_all.py --quick` (about 1 min, offline). Skips the slow checks in `SLOW_CHECKS` (`check_scale`, `check_start_plan`, `check_search_limit`, `check_objectives`, `check_integration`, `check_priority`, `check_fastest`, `check_balanced`, `check_saved_plans`, `check_choices`, `check_ui_fixtures`, `check_browser`).
- **Full checks:** `.venv/bin/python tests/run_all.py` (about 30 min, offline; check_fastest alone about 7). Run before committing any change to the solver, travel times, traffic or objectives (the slow checks cover big days and the four objectives), and before pushing. Quick is enough for UI, API wiring, docs and test-only changes. Results don't depend on machine speed (see Testing, search limits), but timing does: run plugged in with the lid open (a Mac on battery, or with the lid closed, sleeps in ~15 min cycles even with `caffeinate`, freezing the run), and in the foreground if you want it fast. If a run is too long for one go, run the quick checks, then the slow ones by name (`run_all.py balanced browser choices fastest integration objectives priority saved_plans scale search_limit start_plan ui_fixtures`).
- One check: `.venv/bin/python tests/run_all.py pay` or `.venv/bin/python tests/check_pay.py`.

### Testing

- Checks are `tests/check_*.py` scripts (plain asserts, no test framework). Each starts with `import helpers`, and takes `solve` from `helpers`.
- **Offline travel times.** `routeiq/travel.py` has three modes, set by `ROUTEIQ_TRAVEL_MODE`: `osrm` (default for the app: call OSRM), `replay` (default for checks: read `tests/data/travel_matrix.json`, never use the network), `record` (use the file, fetch missing trips from OSRM and save them). Road shapes for the map (`get_route_line()`) use the same modes with their own file, `tests/data/route_lines.json` (`ROUTEIQ_ROUTE_CACHE` overrides), keyed by the van's places in order; the saved shapes are `check_route_lines.py`'s and those of the UI fixture plans (record them with `ROUTEIQ_TRAVEL_MODE=record .venv/bin/python tests/make_ui_fixtures.py` after changing what the fixtures plan); other checks' API plans get `line` None with a note, which they don't check. After adding a check or data with new places, run once with `ROUTEIQ_TRAVEL_MODE=record .venv/bin/python tests/run_all.py` and commit the updated matrix file. Live OSRM check: `ROUTEIQ_TRAVEL_MODE=osrm .venv/bin/python tests/check_travel.py`.
- **Invariants.** `helpers.solve` runs the real `solve()` and then `helpers.check_plan()` on every plan: each order reported exactly once (delivered, skipped or not planned), no van over capacity, every stop inside its real window, shifts kept (hourly_fixed leaves at shift start), max hours kept, times running forwards, unused vans empty and free, totals adding up, no search stopped at its time cap (rule 8). Failures start with `[rule N]`. `check_invariants.py` proves each rule catches a broken plan. `run_all.py` shows how many plans each check verified.
- **Frontend.** `frontend/src/*.test.jsx` (Vitest + React Testing Library in jsdom, a pretend browser) open the page with a pretend server (`src/test/fakeServer.js`) answering from `src/test/fixtures/*.json`. The fixtures are real API answers made offline by `tests/make_ui_fixtures.py` (route lines cut to 3 points, date fixed to 2026-11-25); `check_ui_fixtures.py` (slow) makes them again and fails when they differ, so after an intended API change run `make_ui_fixtures.py` and commit them. `check_frontend.py` runs `npm test` inside `run_all.py`; `check_app.py` builds the page into a temporary folder and checks FastAPI serves it; `check_browser.py` (slow) builds it, starts uvicorn and drives Chromium with Playwright (plan, compare, remembered choice, problem list, no page errors).
- **Categories:** normal (one check per feature), boundary and edge (`check_boundaries.py`), invalid inputs (`check_inputs.py`), failure (`check_failures.py`), invariants (every check), scale (`check_scale.py`, 50 orders/3 vans and 80 orders/6 vans from `tests/make_scale_data.py`), integration (`check_integration.py`), regression (`run_all.py`).
- **Search limits (checks only).** The app stops each OR-Tools search at its time limit, so a slow, busy or sleeping machine searches less and can find a different plan. `helpers.py` sets `ROUTEIQ_SEARCH_SOLUTION_RATE=12000`, so in the checks each search stops after a fixed amount of work instead, about what this Mac does in the same time (`search_limits()` in the solver, settings in `settings.py`): 12.000 / (number of orders) solutions per second of time limit (OR-Tools finds about 13.000/s on a 1-order day, 1.200/s on the sample, 130/s with 80 orders); a third of that (`FINISH_WEIGHTED_SEARCH_DIVISOR`) for searches that weigh or limit the finish time (fastest's two passes, balanced), which are 1.5 to 17x slower per solution (so on small days the checks search more than the app); or `SEARCH_BRANCHES_PER_SOLUTION` (10) search branches per allowed solution, which ends searches that find no new solutions (a day where skipping is the only plan). The time limit becomes a safety cap, `SEARCH_TIME_CAP_MULTIPLE` (100) times longer, room for a machine slowed several times. The same inputs then give the same plan on any machine speed (proved in `check_search_limit.py`, including a run slowed with `taskpolicy -b`). Each result has `search` (`limit` "time" or "work", `solves`, `time_capped`); invariant rule 8 fails a plan if any search hit the cap. Unset or 0 = the app's time limit; `measure_times.py` sets 0 to measure real app times. Plans can still differ between computers or OR-Tools versions, so checks on big days still assert rules and ranges, not exact costs.

Planning defaults live in `routeiq/settings.py`. In `orders.csv`, `service_min` (unloading minutes) is optional: a blank cell uses `DEFAULT_UNLOAD_MIN` (10), or the `--default-unload-min` CLI flag. `tw_start` / `tw_end` are optional too: a blank side has no limit, so a fully blank window means any time within the van's working hours.

Safety buffer: the solver plans each arrival at least `DEFAULT_SAFETY_BUFFER_MIN` (15) minutes before the order's `tw_end` (override with `--safety-buffer-min`). Orders with no `tw_end` get no buffer. If a window is shorter than the buffer, the planned deadline becomes the window start. Each stop reports `buffer_min` (whole minutes left before the window ends) and `buffer_note`: "buffer only N min (planned 15)" when less than the full buffer is left (a window shorter than the buffer, or, with traffic, a kept round whose real times differ from the planned ones; the window itself is still kept). The CLI prints the note under the stop. Lim chose to allow this (option A) rather than rejecting such rounds.

Driver max hours: `max_hours` in `vehicles.csv` (optional, decimals allowed) caps a van's working time from leaving the start point to arriving at the end point, waiting and unloading included. Blank means no limit beyond the shift.

Start and end points: each van has its own `start_lat/lng` and `end_lat/lng`. In the sample, both vans load at the Blok M kitchen; Van 1 ends in Cempaka Putih (north-east), Van 2 in Cilandak (south). An unused van's direct start-to-end hop counts as 0 minutes, so a far end point can't make the plan infeasible.

Traffic factors (`routeiq/traffic.py`, table in `data/traffic.csv`): OSRM driving times are multiplied by a factor by area, day type (from `--date`, default today) and time slot. The current values are placeholder guesses to calibrate. Areas are Jakarta's five cities (Pusat, Utara, Barat, Selatan, Timur), picked by nearest centre point; an optional `area` column in `orders.csv` overrides that. A leg's factor is the average of its two areas' factors, in the slot the van leaves in. Only driving time is multiplied (not unloading or distance). `solve()` takes `traffic=None` (plain OSRM) by default; the CLI loads the table unless `--no-traffic`.

Because OR-Tools needs fixed travel times, the solver plans in rounds (max 4): guess leaving times, solve, re-time each route leg by leg with the real slot factors, repeat until every leg's factor matches. The kept round is the best re-timed plan (fewest broken rules, then fewest skips, then cost, then settled), not just the last. The output prints each round, the round used, and each leg's factor.

Stop details: optional `contact_name`, `phone`, `items` and `notes` columns in `orders.csv` are ignored by the solver and printed under each stop (blanks left out). `customer` stays the stop's place name. Always read orders with `routeiq.orders.load_orders()`, which keeps text columns as text (a plain `pd.read_csv` drops a phone number's leading 0).

Driver pay modes: optional `pay_mode` column in `vehicles.csv` (blank = `hourly_flexible`). `hourly_flexible` and `daily` may leave any time after shift start; `hourly_fixed` pins departure to shift start and pays from then to return. `daily` adds `driver_cost_per_day` as a fixed cost when the van is used, with no hourly span cost. In the sample, Van 1 is hourly_flexible and Van 2 is daily (Rp 320.000).

Include column: optional `include` in `orders.csv`. Blank or `yes` = plan it today, `no` = leave it out. `solve()` removes those orders before planning and returns them in `not_planned` (printed as "NOT PLANNED TODAY", separate from skipped; no km, cost or capacity). Any other value is an error, so a typo cannot silently drop an order. Demo: `.venv/bin/python solve.py --orders data/orders_demo.csv` (the sample with O08 set to `no`; the main sample has no include column).

Labels demo (`data/orders_labels.csv` with `data/vehicles_labels.csv`, date 2026-11-25 for weekday traffic): every label at once: Van 1 (hourly_fixed) waits 41 min at Gandaria City, Plaza Senayan 09:00-09:10 has "buffer only 10 min (planned 15)", Mall Kelapa Gading until 10:35 is AT RISK (2 min), O12 (Kelapa Gading by 08:15) is skipped but MAYBE, O13 (flexible, 20 boxes) is dropped because the vans are full, O05 is not planned today, and O08's phone lost its leading 0 (an input warning). `check_demo.py` keeps it that way; `make_ui_fixtures.py` (`plan_labels.json`) and `check_browser.py` use the same files.

Priority column: optional `priority` in `orders.csv` (blank or `must`, or `flexible`). Drop penalties scale with each run's data: `day_cost_bound_rp()` is an upper bound on the day's solver cost (longest leg out of each van start and order place, at the highest cost per km, plus each van's fixed cost, full-shift driver pay or day rate, and full-shift steering costs). Flexible penalty = `FLEXIBLE_PENALTY_MULTIPLE` (2) x the bound, so dropping one never saves money. Must penalty = (number of flexible orders + 1) x flexible, so any number of flexible orders go before one must order. Skipped flexible orders print "flexible order: dropped before any must order". Penalties are internal and never printed (`result["internal"]` is for tests only).

Delivery confidence labels (labels only, the plan never changes; settings `AT_RISK_TRAFFIC_WORSE_PCT` and `MAYBE_TRAFFIC_LIGHTER_PCT`, both 25, 0 = off): AT RISK re-times the chosen plan (same stops and departures) with every traffic factor x1.25; a stop arriving after its real window end gets `at_risk_late_min`. MAYBE (only when something is skipped) plans again with factors x0.75, with delivered orders given a penalty above all skipped ones combined so nothing delivered is swapped out; a skipped order delivered in that light plan with no broken rules gets `maybe = True`. With no traffic table the factors start from 1.0, so "lighter" means faster than plain OSRM. The sample has no AT RISK stops at 25% (wide windows plus the buffer).

Objectives: `solve(objective=...)` / `--objective` (default `cost`). `objective_weights()` gives each van its solver points per km, per second of span, fixed, waiting and finish. `cost` = hundredths of a rupiah (exactly the real costs). `distance` = 10.000 points per metre, the same for every van, no driver or fixed costs; waiting and finish stay on as tie-breakers worth 3,6 m and 0,36 m per hour. `objective_bound()` (an upper bound on the day's score in points) sizes the drop penalties for every objective. Reports always show real cost, time and distance. Sample: lowest cost 95,4 km Rp 506.893; shortest distance 80,5 km Rp 543.055. `fastest` plans in two passes. Pass 1 weighs the last USED van's return time at `FASTEST_PASS1_WEIGHT` (10) x cost bound / day span per second, and finds how early the day can end. Pass 2 plans for lowest cost with every used van back by that time (`finish_by`), starting from pass 1's plan (`initial_routes`). The better of the two is kept (fewest broken rules and skips, then earliest finish, then cost). Balanced at 100 takes the same path. `result["fastest"]` holds pass 1's finish and cost and the pass used; the CLI prints a `Fastest:` line and "pass N round M". (Before: one pass with a weight above the whole day's cost per second made the search too slow to find the earliest finish in 5 s.) Each pass gets the full time limit, so fastest takes about twice as long. It uses a helper "LastReturn" dimension (every van starts at 0, end >= real return if the van is used), because OR-Tools' own global span on Time would reward leaving late. On the sample Cilandak (from 12:00) pins the last return to 12:10, so fastest = the lowest-cost plan; without the late window starts, fastest is back 10:26 vs 11:37. Traffic rounds are chosen by `plan_score()` for the objective (km for distance, last return then cost for fastest). Demo: `data/orders_flexible.csv` is the sample with every window 08:00-16:00, so the four objectives give different plans (`.venv/bin/python solve.py --orders data/orders_flexible.csv --objective fastest`). Results include `last_return` and `finish_min` (minutes after the earliest shift start). `balanced` (`--balance 0..100`, default 50) minimizes (1 - w) x % above the best cost + w x % above the best finish, where the best cost comes from a lowest-cost solve, the best finish from a fastest solve, and finish is a duration from the earliest shift start. That equals cost + (w / (1 - w)) x (C* / T*) points per second of last return (`balanced_points_per_s()`); 0 = lowest cost, 100 = fastest. `solve(references={"cost": r1, "fastest": r2})` reuses earlier results instead of solving again (the API's saved plans and Compare); `solve(travel_matrix=(time_m, dist_m))` skips the OSRM call, and balanced passes it to its own reference solves. `result["balanced"]` has the slider, the bests and both % above best. Balanced starts its search from the lowest-cost reference plan (`plan_from_result()` turns a result back into node sequences). Safety net: if balanced's plan breaks more rules (late, shift, max hours) or still delivers fewer orders than that plan, the lowest-cost plan is re-timed and kept, and `result["balanced"]["fallback"]` says why (the CLI prints it as a NOTE). With traffic, all of balanced's rounds can occasionally break a rule when guessed leaving times keep missing; the safety net covers that.

Internal steering costs (all pay modes, never in reported costs; `settings.py`): `WAITING_COST_RP_PER_HOUR` (Rp 3.000/h of waiting for a window, OR-Tools slack cost) and `FINISH_TIEBREAK_RP_PER_HOUR` (Rp 100/h of finish time after shift start, a soft upper bound on the end time). Both are kept far below km and driver costs so they only decide between near-equal plans. Tests check that solver objective = reported cost + `steering_cost_rp()`. When a van arrives before a window opens, the stop shows the wait.

Input validation (`routeiq/validate.py`): `solve()` first checks the orders and vehicles and raises one ValueError listing every problem (missing or non-number coordinates, points outside Greater Jakarta with a hint when lat and lng look swapped, duplicate IDs, boxes not a whole number above 0, bad times, missing columns, no vans). Load files with `load_orders()` / `load_vehicles()`, which give clear messages for empty or missing files. A header-only orders file is valid: nothing to plan. The CLI prints "Cannot plan: ..." or "Travel times unavailable: ..." and exits, never a traceback.

Starting plans (`repair_start_plan()` in the solver): OR-Tools only starts a search from a plan that keeps every rule of the new model, and otherwise builds one from scratch, which on busy days can use the whole time limit and return "skip everything". So a starting plan is repaired first: each van's route is driven with the round's drive times and planned deadlines (earliest departure, waiting when early); stops served after their planned deadline or overloading the van are taken out, then stops come off the end until the van is back within its (cut) shift, the finish-by time and max hours (latest departure, so early waiting doesn't count). The search puts taken-out stops back where they fit. If OR-Tools still rejects it, one more stop comes off each route (up to `START_PLAN_EXTRA_TRIMS`, 3), then the search starts from scratch. Fastest's pass 2 starts round 1 from pass 1's plan and later rounds from its own previous round; balanced starts every round from the lowest-cost plan. Each round in `result["traffic"]["rounds"]` has `start_plan` (None, `unchanged`, `repaired` with `start_plan_removed`, or `rejected`), printed on the CLI's round lines.

Careful traffic rounds: on big days the rounds often don't settle and each round can be late at a different stop. After a round breaks a rule, later rounds plan that deadline earlier (overrun + `ROUND_MARGIN_S`, 5 min) and switch to careful mode: each drive uses the heaviest factor within `CAREFUL_WINDOW_S` (30 min) of its guessed leaving time. A careful round that breaks no rule is accepted. Results include exact `arrival_s`, `depart_s` and `return_s` (seconds after midnight) next to the rounded HH:MM.

Files (`routeiq/files.py`, used by `load_orders()` / `load_vehicles()`, the CLI and both plan endpoints): CSV or .xlsx, type decided from the first bytes (PDF, images, old .xls, other zips get clear messages). CSV separator `,` `;` or tab, whichever the header uses most. Decimal commas (`-6,2443`) everywhere; dots as thousands (`320.000`) only in whole-amount columns (`AMOUNT_COLUMNS`: quantity, capacity, costs), never in coordinates. Excel: the sheet named `orders` / `vehicles` (or `vans`), else the first. Empty rows dropped, headers normalised (`" Order ID "` -> `order_id`). Times: Excel time cells, day fractions (0.354166 = 08:30), `8:30`, `08:30:00` -> `HH:MM`. Phones: an all-digit number starting with 8 gives a warning ("looks like it lost its leading 0"), never a silent fix. Google Maps links: a `maps_link` column (used when lat/lng are blank) or a link in the lat/lng cell; `!3d..!4d..` (exact place) first, then `@lat,lng`, then `q` / `ll` / `destination` / `/search/`; short links (maps.app.goo.gl) and links without coordinates are listed as problems. Warnings ride along in `table.attrs["warnings"]`; the CLI prints INPUT WARNINGS and plans include `input_warnings`.

Web API (`routeiq/api.py`, FastAPI): `GET /api/health`; `POST /api/plan` with `{"orders": [...], "vehicles": [...], "options": {...}}` (rows as JSON objects with the CSV column names). Options: `objective`, `balance`, `date` (YYYY-MM-DD, default today), `traffic` (true/false, default true, uses `data/traffic.csv`), `safety_buffer_min`, `default_unload_min`, `time_limit_seconds` (1 to `MAX_TIME_LIMIT_SECONDS`, default 5), `at_risk_pct`, `maybe_pct`; unknown names are refused. `POST /api/plan/upload` (multipart: `orders_file`, `vehicles_file` optional when the orders workbook has a `vehicles` sheet, `options` as JSON text; files over `MAX_UPLOAD_BYTES` (5 MB) get 413; unreadable files 400 `invalid_file`). `GET /api/templates/orders.csv`, `vehicles.csv` (header rows) and `routeiq.xlsx` (sheets orders and vehicles). JSON rows to `/api/plan` are cleaned the same way as file rows. `GET /api/options` gives the objectives in the page's order (Cheapest, Balanced, Fastest, then Shortest distance with `advanced` true), labels, the default (Cheapest) and a waiting message each (`OBJECTIVE_INFO`, sized from `tests/measure_times.py`: cost/distance 5 to 40 s, fastest 10 to 60 s, balanced 20 to 100 s), `compare_waiting_messages` (by first choice: cost, fastest, balanced, other), plus the option defaults. Answers: 200 = exactly `solve()`'s result; 400 `{"error": "invalid_input" | "invalid_request", "problems": [...]}` (input problems come from `validate.InputProblems`, a ValueError carrying the list); 422 `no_plan`; 503 `travel_unavailable`. The plan endpoint is a plain `def`, so FastAPI runs it on a worker thread and long plans don't block other requests.

Saved plans (`routeiq/store.py`, SQLite, Python's built-in `sqlite3`): every plan the two plan endpoints make is saved with its request (cleaned orders, vans, options) in `data/routeiq.db` (`ROUTEIQ_DB_PATH` overrides; `*.db` is in `.gitignore`; `helpers.py` points the checks at a throwaway file). Answers get `plan_id`. `GET /api/plans` lists the newest plans as summaries (`?limit=`, 1 to 500, default 50); `GET /api/plans/{id}` gives `{id, created_at, kind, request, plan}` (unknown or malformed id: 404 `not_found`). Failed requests save nothing. Each row has an inputs key, a SHA-256 of everything that changes routes: orders, vans, date, traffic on/off and that day type's traffic factors (not the file, so comments or other day types don't matter), safety buffer, unload time, time limit; not objective, slider or AT RISK / MAYBE percentages. Balanced looks up the newest saved lowest-cost and fastest plans with the same key (asked-for plans count too) and passes them as `references`; `solve()` fills a passed `references` dict with any reference it had to make, and the API saves those as hidden `kind = "reference"` rows. So moving the slider runs 1 search instead of 4 (`result["balanced"]["reused"]`). The references balanced makes get the request's AT RISK and MAYBE settings (they can be shown as Compare cards), and are saved with route lines.

Compare (`POST /api/plan/choices` with `{"plan_id": N}`, decision G): rebuilds the day from the saved request and answers `{cards: {cost, balanced, fastest}, yours, same_as, made}`. Cards are full plans (labels, lines, `plan_id`); balanced is at 50. Each card is the plan on screen if it fits, else the newest saved plan with the same inputs key, objective, AT RISK / MAYBE settings and (balanced) slider (`store.find_card()`), else planned now and saved as a reference: after Cheapest it plans fastest and balanced, after Fastest cheapest and balanced, after Balanced 50 nothing. `yours` is the plan on screen when it is not a card (Shortest distance, another slider value). `same_as` maps a card to the first earlier card with the same stops in the same order for every van (sample: `{"balanced": "cost", "fastest": "cost"}`; flexible demo: `{"fastest": "balanced"}`). `made` lists the cards planned now. Bad `plan_id` 400, unknown 404, 422 / 503 as for plans.

Web page (`frontend/`, React with plain JavaScript, built by Vite; decisions C and G): `npm run build` writes `frontend/dist`, which FastAPI serves at `/` and `/assets/...` (`ROUTEIQ_FRONTEND_DIST` overrides; before a build `/` answers 503 with how to build). `node_modules/` and `dist/` are not committed; `package-lock.json` is. Files: `src/main.jsx` (start), `src/App.jsx` (the page's state, the form, plan and compare), `src/api.js` (fetch calls and readable error messages), `src/choice.js` (choices, remembering the last one in localStorage `routeiq.choice`, names), `src/format.js` (Rp 550.453, 82,4 km), `src/mapData.js` (what the map draws), `src/problems.js` (grouping problems and warnings), `src/components/` (`ObjectiveChoice`, `PlanSummary`, `CompareCards`, `RouteMap`, `StopPopup`, `VanPanels`, `SkippedLists`, `Label`, `AtRisk`, `Message`), `src/App.css` (`[hidden]` always hides: jsdom doesn't apply the CSS, so only `check_browser.py` sees styling bugs).

Map (`RouteMap.jsx`, react-leaflet, OpenStreetMap tiles credited as required; decision D): for the plan on screen, one colour per van by its place in the vans file (`VAN_COLOURS`, 8, then they repeat; Van 2 keeps its colour when Van 1 stays home), the road line (dashed straight lines through start, stops and end when `line` is None, with a note), numbered stop markers (1, 2, 3 in visiting order), one Start / End marker per place listing the vans there, popups (number, customer, van, arrival, wait if early, window, Google Maps and Waze links in a new tab), a legend (van, colour, stops). Unused vans stay off; a day with no deliveries says so. `check_browser.py` answers tile requests with a blank image (offline) and fails on any request to another site.

Van panels (`VanPanels.jsx`, item 7): one per van (unused: "Not used today"): leaves / back, km, working time ("2 h 55 min"), cost, a load bar ("25 of 40 boxes (63%)", orange when full), and the stops in order: "Arrives 09:17", or with a wait "Arrives 07:19, wait 41 min (window opens 08:00)"; the window; the `buffer_note`; AT RISK "could be N min late if traffic is 25% worse (window ends 10:35)" (percentages from `plan.confidence`); contact name, phone as a `tel:` link, "Items: ...", "Note: ..." (blanks left out). Clicking a stop's name highlights it (`App` state `highlight` {van, number}; clicking again clears; a new plan or card clears it): the row turns yellow, the map marker grows with a ring, opens its popup and the map scrolls into view. `SkippedLists.jsx`: "Skipped orders" (customer, ID, boxes, window, the reason's detail, MAYBE and flexible labels) and "Not planned today", each shown only when not empty. `Label.jsx`: AT RISK, MAYBE and flexible open a one-sentence explanation on tap or hover (`role="tooltip"`). Fixture `plan_labels.json`: the labels demo files (see Include column above).

Messages (`Message.jsx`, item 8): the waiting message counts "12 s so far" and, past the usual maximum read from the message ("usually 5 to 40 seconds"), adds "Taking longer than usual, still working." Input problems (400) and input warnings are grouped by `problems.js`: "In the orders file" / "In the vans file" / "Other", then by order or van ("Order O01" with its problems under it). Warnings show in a "Please check" box next to the plan (not an error). AT RISK looks the same in the van panel and the map popup (`AtRisk.jsx`). Phone screens (`@media (max-width: 600px)`): main buttons and stop names at least 44 px tall, every button at least 24 px, popups at most 260 px wide, zoom buttons bottom right (top left they covered popups). `check_browser.py` P1 to P6 check a 390 x 844 touch screen: nothing wider than the screen, tap sizes, panels stacked, the map, the AT RISK explanation and the popup fully on screen and not covered.

Map data (decision B): `api.add_map_data()` gives each route `start` and `end` (`{lat, lng}`), each stop its `lat` and `lng`, and `line` to each route, the road shape from the van's start through its stops in order to its end, as `[lat, lng]` points rounded to 5 decimals (one OSRM `route` request per used van with `overview=full`, `geometries=geojson`; `travel.get_route_line()`; table and route share `_osrm_get()` and its error messages). Unused vans: `line` None. If OSRM can't give a shape, the plan is still returned: `line` None and `line_note` "road shape unavailable (...); showing straight lines between stops". `solve()` and the CLI have no lines. On the sample the lines measure 28,5 and 67,1 km vs the planned 28,5 and 67,0 (about 3.700 points, ~60 KB per plan).

Run all checks after any change to the travel or solver code.

## Tech stack

- **Backend:** Python, FastAPI, pandas for Excel/CSV upload
- **Solver:** Google OR-Tools (vehicle routing with capacities and time windows)
- **Travel times:** OSRM (free, OpenStreetMap). Use the public demo server (`router.project-osrm.org`) during early development; self-host with Docker later.
- **Frontend:** React with Leaflet or MapLibre for maps
- **Database:** SQLite for now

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
- **Fastest:** minimize the finish time of the last vehicle (global span cost on the time dimension)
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
