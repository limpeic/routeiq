# RouteIQ

Delivery route planning for small Jakarta businesses: bakeries, florists, caterers and distributors with a few vans. Upload the day's orders, and RouteIQ plans which van delivers what and in which order. Each plan keeps to time windows, van capacities and driver hours, and shows the cost, the finish time and the distance.

![The whole page after planning a demo day](docs/screenshots/overview.png)

A portfolio project, built to be usable by a real business later. Python (FastAPI, OR-Tools) on the server, React on the page, about 37 automated checks plus 84 page tests.

## What it does

- **Orders from a file.** Upload a CSV or Excel file of orders. Places can be coordinates or pasted Google Maps links. Each order can have a time window, boxes, unloading time, contact details, items and notes, plus a priority (must or flexible). It can also be marked as not planned today. Problems in the file are listed row by row. Excel's usual traps are handled: a phone number that lost its leading 0, and times stored as fractions of a day.
- **Vans entered once.** On "My vans", each van gets a capacity, a start point and an end point, a shift, a cost per km, a driver pay mode (per hour or a day rate), an optional fixed cost and a maximum number of working hours. Each van has an "available today" switch.
- **Choose what matters today.** Choose Cheapest, Balanced or Fastest. Shortest distance and a custom mix sit under Advanced. After planning, "Compare with other options" plans the other two and shows them side by side.
- **A map and a panel per van.** Road-shaped routes, numbered stops, and Google Maps and Waze links for the driver. Each stop shows its arrival time, any waiting, and how much safety margin is left.
- **Honest labels.** **AT RISK**: the stop would be late if traffic were 25% worse than expected. **MAYBE**: a skipped order would fit if traffic were 25% lighter. Orders that can't fit are skipped with the reason (too many boxes, no van can arrive in time, shift too short). Flexible orders are skipped before must orders.

| Plan form | Compare options |
|---|---|
| ![Plan form](docs/screenshots/plan_form.png) | ![Compare cards](docs/screenshots/compare.png) |

![Map with both vans' routes and a stop's popup](docs/screenshots/map.png)

![Van panels with waiting, a reduced buffer and AT RISK](docs/screenshots/van_panels.png)

| Skipped orders and not planned today | My vans | On a phone |
|---|---|---|
| ![Skipped lists](docs/screenshots/skipped.png) | ![My vans](docs/screenshots/my_vans.png) | ![Phone](docs/screenshots/phone.png) |

The screenshots show the labels demo (`data/orders_labels.csv` with `data/vehicles_labels.csv`, planned for 25 November 2026): a day built so that every label appears at least once. Compare uses `data/orders_flexible.csv`, where wide time windows let the three options differ. All sample data uses public Jakarta landmarks with made-up names and phone numbers.

## How it works

```
orders + vans ──> validate ──> OSRM travel times ──> traffic factors ──> OR-Tools ──> plan
                                (every pair, once)    (by area, day,      (rounds until      │
                                                       time of day)        times settle)     v
                                         SQLite (saved plans, vans) <── FastAPI ──> React + Leaflet
```

### Planning: Google OR-Tools

The solver is OR-Tools' vehicle routing library, with:

- **The rules:** capacities, time windows and shifts.
- **Driver pay over the whole shift:** a span cost from leaving to returning, including waiting.
- **Skipping:** each order has a skip cost (a "disjunction"), so the solver can skip an order that can't fit instead of failing the whole day. A must order costs far more to skip than a flexible one.

Each objective is a different way of scoring a plan:

- **Cheapest:** rupiah per km plus driver pay plus fixed costs.
- **Shortest distance:** metres.
- **Fastest:** two passes. First find the earliest time the last van can be back, then the cheapest plan that is still back by then. OR-Tools' built-in "global span" would reward vans for leaving late, so a small helper dimension tracks the last return instead.
- **Balanced:** a slider between "% above the cheapest cost" and "% above the earliest finish". The two best values come from the cheapest and fastest plans, which are saved and reused, so Compare doesn't plan them twice.

### Travel times: OSRM

[OSRM](https://project-osrm.org/) (free, built on OpenStreetMap) gives driving times and distances for every pair of places in one request, and the road shape of each van's route for the map. All of this sits behind one function, `get_travel_matrix()`, so it could later be swapped for Google's Routes API or a self-hosted OSRM without touching the rest.

### Traffic factors (not yet calibrated)

OSRM has no traffic: it drives at roughly free-flow speed, which Jakarta never has. RouteIQ multiplies each drive by a factor from a table in `data/traffic.csv`, chosen by area (Jakarta's five cities), weekday or weekend, and time of day. For example, ×3.0 on weekdays from 06:00 to 10:00.

**The current values are placeholder estimates, not measurements.** They still need to be calibrated against real Jakarta travel times, for example by comparing planned and actual drive times, or by sampling a traffic-aware routing service at different hours. Until then, treat the planned times as rough. The table can be edited without changing any code.

A drive's factor depends on when it starts, and that isn't known until the plan exists. So planning runs in rounds: plan, re-time the plan with the factors, plan again with the new times, and stop when the times settle. On big days, "careful" rounds use the heaviest factor close to each drive's guessed start time. Every plan also keeps a safety buffer (15 minutes by default) before each window ends, and AT RISK and MAYBE re-time the plan with traffic 25% worse or lighter.

### The web app

- **Server:** FastAPI serves the API (planning, file uploads, saved plans, Compare, My vans) and the built page. Plans and vans are saved in SQLite. Each saved plan has a fingerprint of everything that changes routes, so a later Compare or a balanced plan can reuse earlier results.
- **Page:** React (plain JavaScript, built with Vite) with Leaflet and OpenStreetMap tiles. It also works on a phone.

## Testing

Each feature was built tests first: write the scenarios, show them failing, then build until they pass. The scenarios cover normal use, boundaries and edge cases, invalid input, failures (such as OSRM being down), scale (80 orders, 6 vans) and integration.

- **Invariants on every plan.** Every plan made in any check passes through `check_plan()`, which checks 8 rules:
  - every order is reported exactly once;
  - no van carries more than its capacity;
  - every stop is inside its real window;
  - shifts and max hours are kept;
  - times run forwards;
  - unused vans are empty and free;
  - the totals add up;
  - no search was cut short by its safety time cap.
- **Offline and repeatable.** The checks replay saved OSRM answers and never use the network. Each OR-Tools search stops after a fixed amount of work instead of a number of seconds, so a fast laptop, a slow one, or one that went to sleep mid-run all get the same plans.
- **Three layers for the page:**
  - **Page tests:** Vitest and Testing Library run 84 tests against fixtures that are real API answers, and a check fails when the fixtures drift from the API.
  - **API checks:** FastAPI's TestClient.
  - **A real browser:** Playwright drives Chromium through 22 scenarios on a desktop and a 390 × 844 phone screen, offline except for the map tiles.

### Bugs the tests caught

- **A late stop on big days.** On an 80-order day the traffic rounds sometimes settled on a plan that arrived after a window closed. The invariants caught it. The fix added "careful" rounds that plan a missed deadline earlier and use the heaviest nearby traffic factor.
- **"Skip everything" on busy days.** OR-Tools quietly throws away a starting plan if even one stop breaks a rule, then builds a plan from scratch, which can use up the whole time limit. Now a starting plan is repaired first: only the stops that break a rule are taken out.
- **Balanced delivering less than Cheapest.** On the 80-order day, balanced skipped an order that the cheapest plan delivered, because its search ran out of time. Balanced now starts from the cheapest plan, and a safety net keeps the cheapest plan if balanced still does worse.
- **Results that depended on the machine.** A search limited by seconds finds less on a slower or sleeping laptop, so the same check could pass or fail depending on the laptop. The fix was work-based search limits in the checks, plus an invariant that fails any plan whose search hit its time cap.
- **A check that failed only in the full run.** All checks shared one database, so one check's saved plans changed another's answers. Every check now gets its own throwaway database.
- **Layout bugs only a real browser shows:**
  - a CSS rule that un-hid the Advanced options;
  - the map's zoom buttons covering popups;
  - tap targets too small on a phone;
  - a dropdown sticking out of the van form on a wide screen (found while taking these screenshots; now a browser check).

## How I built this

I built RouteIQ with [Claude Code](https://claude.com/claude-code), Anthropic's AI coding tool.

- **My part:** the product and design decisions. These included the four objectives and how they trade cost against finish time, choosing one objective before planning with Compare on request, vans saved once with an "available today" switch, the AT RISK and MAYBE confidence labels, and handling Indonesian data such as phone numbers that lost their leading 0 in Excel.
- **The working rules, also mine:**
  - one feature at a time;
  - tests written first and shown failing;
  - a git commit at each checkpoint;
  - plain explanations of each new piece.
- **Review:** I reviewed each step and approved it before the next one started.
- **Planning partner:** I also used Claude (chat) to think through options, trade-offs and test scenarios before giving Claude Code each step, then decided which way to go.
- **Testing approach:** I set the test categories (normal, boundary, edge, invalid input, failure, invariants, integration, regression) and asked for checks in each.
- **Claude Code's part:** it wrote most of the code, the tests and the documentation, under those rules.
- **My own code:** while learning React, I made one small frontend change myself. The Compare cards now show each plan's distance, with its test (test 10).

## Running it

You need Python 3.11 or newer and Node.js.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pip install -e .
.venv/bin/playwright install chromium            # only for the browser check and the screenshots
cd frontend && npm install && npm run build && cd ..
```

**Web app:**

```bash
.venv/bin/uvicorn routeiq.api:app --reload
```

Open http://127.0.0.1:8000. On "My vans", import `data/vehicles.csv`, then plan `data/orders.csv`. The labels demo is `data/orders_labels.csv`, with `data/vehicles_labels.csv` under Advanced and the date 2026-11-25. The full list of API endpoints is at http://127.0.0.1:8000/docs.

**Command line:**

```bash
.venv/bin/python solve.py --orders data/orders.csv --vehicles data/vehicles.csv --objective cost
```

Travel times come from the public OSRM demo server, which is fine for trying it out but not for daily use.

**Checks:**

```bash
.venv/bin/python tests/run_all.py --quick   # about 4 minutes, offline
.venv/bin/python tests/run_all.py           # everything, about 40 minutes
cd frontend && npm test                     # the page tests only, a few seconds
```

**Remake the screenshots:**

```bash
.venv/bin/python tests/make_screenshots.py
```

This takes about 3 minutes and loads the real map tiles, so it needs internet.

How each feature works in detail is in [docs/features.md](docs/features.md).

## Next steps

- **Calibrate the traffic factors** against real Jakarta travel times (see above).
- **Traffic settings page:** view and edit the traffic factors on the page, instead of in `data/traffic.csv`.
- **Driver view:** a phone page per driver, one stop at a time, with Google Maps and Waze buttons and a Done button that records the time.
- **Couriers:** let the planner send an order by courier (such as Gojek) when that's cheaper than a van detour, with the estimated fee shown as a cost. Later, compare estimated and actual fees.
- **Own OSRM server:** self-host OSRM with Docker instead of the public demo server, for reliability and speed.
- **Allowed areas per van:** for example, "Selatan, Barat" only. An order no van may reach is skipped with "no van serves this area".
- **Road closures:** a point, a radius and an optional time range. Orders inside a closure are flagged, and drives through it get extra time.
