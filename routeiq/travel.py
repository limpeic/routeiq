"""Travel-time provider.

This is the ONLY place in the app that knows where travel times come from.
Everything else just calls get_travel_matrix() and gets two square tables back.
To switch to another provider later (Google Routes API, a self-hosted OSRM,
a "near pairs only" version), change this file and nothing else.
"""

import json
import os
from pathlib import Path

import requests

# Public OSRM demo server. Fine for development, but it is rate limited and
# has no uptime promise. Later we point this at our own Docker OSRM.
OSRM_URL = "https://router.project-osrm.org"
TIMEOUT_SECONDS = 30
# The demo server refuses tables with more places than this.
MAX_TABLE_POINTS = 100

# Where travel times come from, set with the ROUTEIQ_TRAVEL_MODE environment
# variable:
#   osrm    (default) ask the OSRM server every time.
#   replay  offline: read every trip from a saved file, never use the network.
#           The checks run this way, so they don't need internet and always
#           see the same numbers.
#   record  use the saved file where it has the trip, ask OSRM for the rest
#           and add them to the file. Run the checks once like this after
#           adding a check with new places.
# The saved file is ROUTEIQ_TRAVEL_CACHE (default tests/data/travel_matrix.json).
MODES = ("osrm", "replay", "record")
DEFAULT_CACHE = Path(__file__).resolve().parent.parent / "tests" / "data" / "travel_matrix.json"


class TravelMatrixError(Exception):
    """Raised when the routing server cannot give us a usable matrix."""


def get_travel_matrix(locations):
    """Return (time_matrix, distance_matrix) for every pair of locations.

    locations: list of (lat, lng) tuples.
    time_matrix[i][j]: driving time from locations[i] to locations[j], in whole seconds.
    distance_matrix[i][j]: driving distance for the same trip, in whole meters.

    Times have no traffic in them. Traffic factors get applied later, on top.
    """
    if len(locations) < 2:
        raise ValueError("Need at least 2 locations to build a matrix")
    mode = os.environ.get("ROUTEIQ_TRAVEL_MODE", "osrm").strip().lower()
    if mode not in MODES:
        raise TravelMatrixError(f"ROUTEIQ_TRAVEL_MODE must be one of {', '.join(MODES)}, not {mode!r}")
    if mode == "osrm":
        return _osrm_table(locations)
    return _from_saved(locations, record=(mode == "record"))


def _osrm_table(locations):
    """One OSRM table call for every pair of locations."""
    if len(locations) > MAX_TABLE_POINTS:
        raise TravelMatrixError(f"{len(locations)} places is more than the {MAX_TABLE_POINTS} "
                                f"the OSRM server accepts in one request")

    data = _osrm_get("table", locations, {"annotations": "duration,distance"})

    # OSRM gives null when two points have no road connection between them.
    # We refuse to guess, so the caller hears about it straight away.
    durations = data["durations"]
    distances = data["distances"]
    for i, row in enumerate(durations):
        for j, value in enumerate(row):
            if value is None or distances[i][j] is None:
                raise TravelMatrixError(f"no road route between place {i + 1} {locations[i]} "
                                        f"and place {j + 1} {locations[j]}")

    # The solver works with whole numbers, so round here once.
    time_matrix = [[round(v) for v in row] for row in durations]
    distance_matrix = [[round(v) for v in row] for row in distances]
    return time_matrix, distance_matrix


def _coords(points):
    """OSRM wants "lng,lat" (longitude first), the opposite of Google Maps.
    Mixing these up is the most common bug with OSRM, so it lives in one place."""
    return ";".join(f"{lng},{lat}" for lat, lng in points)


def _osrm_get(service, points, params):
    """One OSRM request ("table" or "route"); its JSON, or a clear TravelMatrixError."""
    url = f"{OSRM_URL}/{service}/v1/driving/{_coords(points)}"
    headers = {"User-Agent": "RouteIQ/0.1 (development)"}

    try:
        response = requests.get(url, params=params, headers=headers, timeout=TIMEOUT_SECONDS)
    except requests.Timeout as exc:
        raise TravelMatrixError(f"the OSRM server did not answer within {TIMEOUT_SECONDS} seconds "
                                f"(timed out). Try again in a minute.") from exc
    except requests.ConnectionError as exc:
        raise TravelMatrixError(f"could not connect to the OSRM server at {OSRM_URL} "
                                f"(no internet, or the server is down).") from exc
    except requests.RequestException as exc:
        raise TravelMatrixError(f"could not reach the OSRM server: {exc}") from exc

    if response.status_code != 200:
        raise TravelMatrixError(f"the OSRM server answered HTTP {response.status_code}: "
                                f"{response.text[:200]}")
    try:
        data = response.json()
    except ValueError as exc:
        raise TravelMatrixError("the OSRM server sent an answer that is not valid JSON") from exc
    if data.get("code") != "Ok":
        raise TravelMatrixError(f"OSRM error: {data.get('code')} {data.get('message', '')}")
    return data


def _key(point):
    """A saved-file key for one place: 6 decimals is about 10 cm."""
    lat, lng = point
    return f"{float(lat):.6f},{float(lng):.6f}"


def _cache_path():
    return Path(os.environ.get("ROUTEIQ_TRAVEL_CACHE", DEFAULT_CACHE))


def _from_saved(locations, record):
    """Build the matrix from the saved file (recording missing trips if asked).

    The file holds {"trips": {"from|to": [seconds, metres]}}, keyed by
    coordinates, so any check can reuse trips another check recorded.
    """
    path = _cache_path()
    saved = json.loads(path.read_text()) if path.exists() else {"trips": {}}
    trips = saved["trips"]
    keys = [_key(p) for p in locations]

    def missing():
        return [(a, b) for a in keys for b in keys if a != b and f"{a}|{b}" not in trips]

    if missing():
        if not record:
            a, b = missing()[0]
            raise TravelMatrixError(
                f"no saved travel time from {a} to {b} in {path} ({len(missing())} trips missing). "
                f"Run once with ROUTEIQ_TRAVEL_MODE=record (needs internet) to save them.")
        unique = list(dict.fromkeys(keys))
        points = [tuple(float(x) for x in k.split(",")) for k in unique]
        time_m, dist_m = _osrm_table(points)
        for i, a in enumerate(unique):
            for j, b in enumerate(unique):
                if a != b:
                    trips[f"{a}|{b}"] = [time_m[i][j], dist_m[i][j]]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(saved, sort_keys=True, separators=(",", ":")))

    def trip(a, b):
        return [0, 0] if a == b else trips[f"{a}|{b}"]

    time_matrix = [[trip(a, b)[0] for b in keys] for a in keys]
    distance_matrix = [[trip(a, b)[1] for b in keys] for a in keys]
    return time_matrix, distance_matrix


# ---- Road shapes for the map -----------------------------------------------
# Saved shapes for replay and record, like the travel-time file above:
# {"lines": {"place;place;...": [[lat, lng], ...]}}.
DEFAULT_LINE_CACHE = DEFAULT_CACHE.parent / "route_lines.json"
LINE_DECIMALS = 5   # about 1 m, plenty for a map


def get_route_line(points):
    """The road shape of one van's trip through points, in order.

    points: list of (lat, lng): the van's start, its stops, its end.
    Returns a list of [lat, lng] along the roads (OSRM "route" with the full
    shape, not simplified, so it follows the streets when zoomed in).
    Raises TravelMatrixError when the shape can't be had.
    """
    mode = os.environ.get("ROUTEIQ_TRAVEL_MODE", "osrm").strip().lower()
    if mode not in MODES:
        raise TravelMatrixError(f"ROUTEIQ_TRAVEL_MODE must be one of {', '.join(MODES)}, not {mode!r}")
    if mode == "osrm":
        return _osrm_line(points)
    path = Path(os.environ.get("ROUTEIQ_ROUTE_CACHE") or DEFAULT_LINE_CACHE)
    saved = json.loads(path.read_text()) if path.exists() else {"lines": {}}
    key = ";".join(_key(p) for p in points)
    if key not in saved["lines"]:
        if mode == "replay":
            raise TravelMatrixError(f"no saved road shape for {key} in {path}. "
                                    f"Run once with ROUTEIQ_TRAVEL_MODE=record (needs internet) to save it.")
        saved["lines"][key] = _osrm_line(points)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(saved, sort_keys=True, separators=(",", ":")))
    return saved["lines"][key]


def _osrm_line(points):
    data = _osrm_get("route", points, {"overview": "full", "geometries": "geojson"})
    try:
        coordinates = data["routes"][0]["geometry"]["coordinates"]
    except (KeyError, IndexError, TypeError) as exc:
        raise TravelMatrixError("the OSRM server sent a route without a road shape") from exc
    # GeoJSON is [lng, lat] too; turn each point round for the map.
    return [[round(lat, LINE_DECIMALS), round(lng, LINE_DECIMALS)] for lng, lat in coordinates]
