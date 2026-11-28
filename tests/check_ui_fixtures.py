"""Check that the frontend checks' fixtures still match what the API answers.

Run:  .venv/bin/python tests/check_ui_fixtures.py

The frontend checks answer the page's requests with saved JSON files
(frontend/src/test/fixtures). This makes them again from the real API and
fails if any differ, so a change in the API can't leave the frontend tested
against old answers. To update them: .venv/bin/python tests/make_ui_fixtures.py
"""

import helpers  # (first, like every check)

import json

import make_ui_fixtures
from helpers import Checklist

checks = Checklist()
made = {}

with checks("1. regression: every fixture is what the API answers today"):
    made = make_ui_fixtures.make()
    saved = sorted(p.name for p in make_ui_fixtures.OUT.glob("*.json"))
    assert saved == sorted(made), (saved, sorted(made))
    differ = [name for name, answer in made.items()
              if (make_ui_fixtures.OUT / name).read_text() != make_ui_fixtures.text(answer)]
    assert not differ, (f"{differ} differ from the API's answers; if the change is intended, run "
                        f".venv/bin/python tests/make_ui_fixtures.py and commit the files")

checks.finish(lambda: f"UI fixtures check OK: {len(made)} files match the API")
