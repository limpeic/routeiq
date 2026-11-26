"""Check that travel-time failures give a clear error, never a crash.

Run:  .venv/bin/python tests/check_failures.py

The OSRM server can be down, slow, or answer something odd. Each case must
raise TravelMatrixError with a message a person can act on, and the CLI must
print it and stop (no Python traceback). Runs offline: the network calls are
replaced with fakes that fail on purpose.
"""

import helpers  # offline travel times (first, before anything else)

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import requests

import routeiq.travel as travel
from routeiq.travel import TravelMatrixError, get_travel_matrix

POINTS = [(-6.2443, 106.7980), (-6.1951, 106.8209)]  # Blok M kitchen, Grand Indonesia


class FakeResponse:
    def __init__(self, status=200, body=None, text=""):
        self.status_code, self._body, self.text = status, body, text

    def json(self):
        if self._body is None:
            raise ValueError("not JSON")
        return self._body


def live_call_fails_with(fake_get, *expected_words):
    """Run one live-mode call with requests.get replaced; check the message."""
    real_get, real_mode = requests.get, os.environ["ROUTEIQ_TRAVEL_MODE"]
    requests.get, os.environ["ROUTEIQ_TRAVEL_MODE"] = fake_get, "osrm"
    try:
        get_travel_matrix(POINTS)
    except TravelMatrixError as exc:
        message = str(exc)
        assert all(w in message for w in expected_words), (expected_words, message)
        return message
    finally:
        requests.get, os.environ["ROUTEIQ_TRAVEL_MODE"] = real_get, real_mode
    raise AssertionError(f"no error raised, expected {expected_words}")


def raises(exc):
    def fake_get(*args, **kwargs):
        raise exc
    return fake_get


def answers(response):
    return lambda *args, **kwargs: response


# Check 1: each way OSRM can fail gives its own clear message.
timeout = live_call_fails_with(raises(requests.Timeout("read timed out")), "did not answer", "timed out")
live_call_fails_with(raises(requests.ConnectionError("refused")), "could not connect", "no internet")
live_call_fails_with(answers(FakeResponse(503, text="Service Unavailable")), "HTTP 503", "Service Unavailable")
live_call_fails_with(answers(FakeResponse(200, body=None)), "not valid JSON")
live_call_fails_with(answers(FakeResponse(200, body={"code": "InvalidQuery", "message": "bad coords"})),
                     "InvalidQuery", "bad coords")
no_road = {"code": "Ok", "durations": [[0, None], [None, 0]], "distances": [[0, None], [None, 0]]}
live_call_fails_with(answers(FakeResponse(200, body=no_road)), "no road route between place 1")

# Check 2: too many places for one OSRM request is caught before calling.
try:
    travel._osrm_table([POINTS[0]] * (travel.MAX_TABLE_POINTS + 1))
    raise AssertionError("should be refused")
except TravelMatrixError as exc:
    assert "more than the 100" in str(exc), exc

# Check 3: offline replay with a trip that was never saved says how to fix it.
with tempfile.TemporaryDirectory() as tmp:
    empty = Path(tmp) / "empty.json"
    empty.write_text(json.dumps({"trips": {}}))
    os.environ["ROUTEIQ_TRAVEL_CACHE"], real_cache = str(empty), os.environ["ROUTEIQ_TRAVEL_CACHE"]
    try:
        get_travel_matrix(POINTS)
        raise AssertionError("should fail")
    except TravelMatrixError as exc:
        assert "no saved travel time" in str(exc) and "ROUTEIQ_TRAVEL_MODE=record" in str(exc), exc
    finally:
        os.environ["ROUTEIQ_TRAVEL_CACHE"] = real_cache

    # Check 4: a wrong mode name is refused.
    os.environ["ROUTEIQ_TRAVEL_MODE"] = "offline"
    try:
        get_travel_matrix(POINTS)
        raise AssertionError("should fail")
    except TravelMatrixError as exc:
        assert "must be one of osrm, replay, record" in str(exc), exc
    finally:
        os.environ["ROUTEIQ_TRAVEL_MODE"] = "replay"

    # Check 5: the CLI prints the problem and stops cleanly, no traceback.
    out = subprocess.run([sys.executable, "solve.py", "--no-traffic", "--time-limit", "1"],
                         cwd=helpers.ROOT, capture_output=True, text=True,
                         env={**os.environ, "ROUTEIQ_TRAVEL_CACHE": str(empty)})
    assert out.returncode != 0 and "Traceback" not in out.stderr, out.stderr
    assert out.stderr.startswith("Travel times unavailable: no saved travel time"), out.stderr

# Check 6: replay really is offline. With every network call made to fail,
# the saved matrix still gives the sample's trips.
real_get = requests.get
requests.get = raises(AssertionError("replay must not use the network"))
try:
    time_m, dist_m = get_travel_matrix(POINTS + [POINTS[0]])  # a repeated place is fine too
finally:
    requests.get = real_get
assert time_m[0][1] > 0 and dist_m[0][1] > 0 and time_m[0][2] == 0 and dist_m[2][0] == 0, (time_m, dist_m)

print(f"Failure check OK: timeout, no connection, HTTP error, bad JSON, OSRM error and no road each "
      f"give a clear message (e.g. \"{timeout}\"); CLI stops cleanly; replay works offline")
