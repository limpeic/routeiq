"""Run the frontend checks (Vitest) as one of the Python checks.

Run:  .venv/bin/python tests/check_frontend.py   (needs `npm install` in frontend/ once)
or, in frontend/:  npm test

The frontend checks are frontend/src/*.test.jsx. They open the page in a
pretend browser (jsdom) with a pretend server answering from the fixtures in
frontend/src/test/fixtures (real API answers, see make_ui_fixtures.py).
"""

import helpers  # (first, like every check)

import re
import subprocess

from helpers import Checklist

FRONTEND = helpers.ROOT / "frontend"
checks = Checklist()
summary = ""

with checks("1. every frontend check passes (npm test)"):
    assert (FRONTEND / "node_modules").exists(), "run `npm install` in frontend/ first"
    out = subprocess.run(["npm", "test", "--", "--reporter=verbose"], cwd=FRONTEND, capture_output=True, text=True)
    text = re.sub(r"\x1b\[[0-9;]*m", "", out.stdout + out.stderr)   # without terminal colours
    failed = [line.strip() for line in text.splitlines() if line.strip().startswith(("×", "FAIL"))]
    assert out.returncode == 0, "\n".join(failed[:20]) or text[-1500:]
    summary = next((line.strip() for line in text.splitlines() if line.strip().startswith("Tests")), "")

checks.finish(lambda: f"Frontend check OK: {summary}")
