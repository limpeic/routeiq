"""Run every check and report which passed.

Run:  .venv/bin/python tests/run_all.py            (all checks, offline)
      .venv/bin/python tests/run_all.py pay hours  (only check_pay and check_hours)

Each tests/check_*.py runs as its own program, one after another. "plans" is
how many plans in that check also passed the shared invariants
(helpers.check_plan). The exit code is 0 only if every check passed, so this
can also run in CI later.
"""

import subprocess
import sys
import time
from pathlib import Path

import helpers  # sets the offline travel mode, inherited by each check

TESTS = Path(__file__).resolve().parent


def main():
    wanted = sys.argv[1:]
    checks = sorted(TESTS.glob("check_*.py"))
    if wanted:
        checks = [c for c in checks if c.stem.removeprefix("check_") in wanted]
        if not checks:
            sys.exit(f"No checks match {wanted}")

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


if __name__ == "__main__":
    main()
