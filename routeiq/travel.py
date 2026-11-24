"""Travel-time provider.

This is the ONLY place in the app that knows where travel times come from.
Everything else just calls get_travel_matrix() and gets two square tables back.
To switch to another provider later (Google Routes API, a self-hosted OSRM,
a "near pairs only" version), change this file and nothing else.
"""

import requests

# Public OSRM demo server. Fine for development, but it is rate limited and
# has no uptime promise. Later we point this at our own Docker OSRM.
OSRM_URL = "https://router.project-osrm.org"
TIMEOUT_SECONDS = 30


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

    # OSRM wants "lng,lat" (longitude first), the opposite of Google Maps.
    # Mixing these up is the most common bug with OSRM, so it lives in one place.
    coords = ";".join(f"{lng},{lat}" for lat, lng in locations)
    url = f"{OSRM_URL}/table/v1/driving/{coords}"
    params = {"annotations": "duration,distance"}
    headers = {"User-Agent": "RouteIQ/0.1 (development)"}

    try:
        response = requests.get(url, params=params, headers=headers, timeout=TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        raise TravelMatrixError(f"Could not reach OSRM: {exc}") from exc

    if response.status_code != 200:
        raise TravelMatrixError(f"OSRM returned HTTP {response.status_code}: {response.text[:200]}")

    data = response.json()
    if data.get("code") != "Ok":
        raise TravelMatrixError(f"OSRM error: {data.get('code')} {data.get('message', '')}")

    # OSRM gives null when two points have no road connection between them.
    # We refuse to guess, so the caller hears about it straight away.
    durations = data["durations"]
    distances = data["distances"]
    for i, row in enumerate(durations):
        for j, value in enumerate(row):
            if value is None or distances[i][j] is None:
                raise TravelMatrixError(f"No route between location {i} and location {j}")

    # The solver works with whole numbers, so round here once.
    time_matrix = [[round(v) for v in row] for row in durations]
    distance_matrix = [[round(v) for v in row] for row in distances]
    return time_matrix, distance_matrix
