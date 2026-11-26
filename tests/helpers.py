"""Shared setup for every check. Import it first: `import helpers`.

Travel times: the checks run OFFLINE from a saved travel matrix
(tests/data/travel_matrix.json), so they need no internet and always see the
same numbers. To add trips for new places (a new check, new sample data):
    ROUTEIQ_TRAVEL_MODE=record .venv/bin/python tests/run_all.py
To test against the live OSRM server instead:
    ROUTEIQ_TRAVEL_MODE=osrm .venv/bin/python tests/check_travel.py
"""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

# setdefault: a mode set on the command line wins. Subprocesses (the CLI
# checks) inherit these, so they run offline too.
os.environ.setdefault("ROUTEIQ_TRAVEL_MODE", "replay")
os.environ.setdefault("ROUTEIQ_TRAVEL_CACHE", str(ROOT / "tests" / "data" / "travel_matrix.json"))
