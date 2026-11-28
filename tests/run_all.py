"""Run every check and report which passed.

Run:  .venv/bin/python tests/run_all.py            (all checks, offline, ~11 min)
      .venv/bin/python tests/run_all.py --quick    (skip the slow ones, ~2 min)
      .venv/bin/python tests/run_all.py pay hours  (only check_pay and check_hours)

Each tests/check_*.py runs as its own program, one after another. "plans" is
how many plans in that check also passed the shared invariants
(helpers.check_plan). The exit code is 0 only if every check passed, so this
can also run in CI later.
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import helpers  # sets the offline travel mode, inherited by each check

TESTS = Path(__file__).resolve().parent
# Skipped by --quick: the checks that take minutes (big days, many solves).
SLOW_CHECKS = {"check_scale", "check_start_plan", "check_search_limit", "check_objectives", "check_integration", "check_priority", "check_fastest",
               "check_balanced", "check_saved_plans", "check_choices", "check_ui_fixtures", "check_browser"}


def main():
    args = sys.argv[1:]
    quick = "--quick" in args
    wanted = [a for a in args if a != "--quick"]
    checks = sorted(TESTS.glob("check_*.py"))
    skipped = sorted(c.stem for c in checks if c.stem in SLOW_CHECKS) if quick else []
    checks = [c for c in checks if c.stem not in skipped]
    if wanted:
        checks = [c for c in checks if c.stem.removeprefix("check_") in wanted]
        if not checks:
            sys.exit(f"No checks match {wanted}")

    # On a Mac, stay awake until this run ends: a laptop that sleeps halfway
    # freezes the run (a 2 s solve "took" 15 min) and a solve cut short by
    # the sleep can find a worse plan. caffeinate -w stops when this program
    # ends. It can't keep a Mac on battery with the lid closed awake, so run
    # the full checks plugged in, with the lid open.
    if shutil.which("caffeinate"):
        subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])

    failed = []
    started = time.time()
    for check in checks:
        t0 = time.time()
        run = subprocess.run([sys.executable, str(check)], cwd=helpers.ROOT,
                             capture_output=True, text=True)
        seconds = time.time() - t0
        lines = run.stdout.strip().splitlines()
        plans = next((line.split()[3] for line in lines if line.startswith("Invariants OK on")), "-")
        last = ([line for line in lines if not line.startswith("Invariants OK on")] or [""])[-1]
        if run.returncode == 0:
            print(f"PASS  {check.stem:<20} {seconds:5.1f}s  {plans:>3} plans  {last[:80]}")
        else:
            failed.append(check.stem)
            print(f"FAIL  {check.stem:<20} {seconds:5.1f}s")
            # Show the end of the error so the problem is visible right away.
            for line in (run.stderr or run.stdout).strip().splitlines()[-12:]:
                print(f"      {line}")

    total = time.time() - started
    print("-" * 72)
    if failed:
        print(f"{len(failed)} of {len(checks)} checks FAILED ({total:.0f}s): {', '.join(failed)}")
        sys.exit(1)
    print(f"All {len(checks)} checks passed ({total:.0f}s)")
    if skipped:
        print(f"Quick mode: skipped {', '.join(skipped)}. Run without --quick before committing "
              f"solver, travel or objective changes.")


if __name__ == "__main__":
    main()
