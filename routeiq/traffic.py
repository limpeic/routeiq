"""Traffic factors: how much slower than OSRM's times Jakarta really is.

OSRM has no traffic and drives at roughly free-flow speed, so its times are
multiplied by a factor from a user-editable table (data/traffic.csv), keyed by
area, day type (weekday/weekend) and time slot.

This module only answers "what factor applies here and now". The solver
decides how to use it (see solve() in solver.py).
"""

import math

import pandas as pd

# Each location belongs to the area whose centre point is nearest.
# Rough centres of Jakarta's five cities. An order's own "area" column in
# orders.csv wins over this (useful near borders, e.g. Kota Kasablanka).
AREA_CENTRES = {
    "Pusat": (-6.1805, 106.8284),
    "Utara": (-6.1214, 106.8770),
    "Barat": (-6.1674, 106.7637),
    "Selatan": (-6.2615, 106.8106),
    "Timur": (-6.2250, 106.9004),
}

# A table row with this area applies everywhere, unless a row for the
# specific area covers the same time.
ALL_AREAS = "all"


def area_of(lat, lng):
    """Name of the area whose centre is nearest to (lat, lng).

    Longitude degrees are narrower than latitude degrees away from the
    equator, so they are scaled by cos(latitude). (At Jakarta this barely
    matters, but it keeps the distance honest.)
    """
    def dist(centre):
        c_lat, c_lng = centre
        return math.hypot(lat - c_lat, (lng - c_lng) * math.cos(math.radians(lat)))

    return min(AREA_CENTRES, key=lambda name: dist(AREA_CENTRES[name]))


def normalise_area(name):
    """'selatan ' -> 'Selatan'. Rejects names we don't know, to catch typos."""
    for known in AREA_CENTRES:
        if str(name).strip().lower() == known.lower():
            return known
    raise ValueError(f"Unknown area '{name}'. Use one of: {', '.join(AREA_CENTRES)}")


def day_type_of(date):
    """'weekday' or 'weekend' for a datetime.date. (Public holidays: later.)"""
    return "weekend" if date.weekday() >= 5 else "weekday"


def _hhmm(text):
    hours, minutes = str(text).strip().split(":")
    return int(hours) * 3600 + int(minutes) * 60


class TrafficTable:
    """The factor table, ready for quick lookups.

    rows: DataFrame with columns area, day_type, from, to, factor.
    Times are 'HH:MM'; 'to' may be '24:00'. A slot covers from <= t < to.
    Any time with no matching row gets factor 1.0 (plain OSRM time).
    """

    def __init__(self, rows, day_type):
        self.day_type = day_type
        self.rows = []
        for r in rows.to_dict("records"):
            area = ALL_AREAS if str(r["area"]).strip().lower() == ALL_AREAS else normalise_area(r["area"])
            start, end, factor = _hhmm(r["from"]), _hhmm(r["to"]), float(r["factor"])
            if start >= end:
                raise ValueError(f"Traffic row {r}: 'from' must be before 'to'")
            if factor <= 0:
                raise ValueError(f"Traffic row {r}: factor must be more than 0")
            if str(r["day_type"]).strip().lower() == day_type:
                self.rows.append((area, start, end, factor))

    @classmethod
    def from_csv(cls, path, date):
        # Lines starting with # are notes for people, not data.
        return cls(pd.read_csv(path, comment="#"), day_type_of(date))

    def factor(self, area, t):
        """Factor for one area at t seconds since midnight.

        A row for this exact area beats an 'all' row; no row at all -> 1.0.
        """
        t = t % (24 * 3600)
        general = None
        for row_area, start, end, factor in self.rows:
            if start <= t < end:
                if row_area == area:
                    return factor
                if row_area == ALL_AREAS and general is None:
                    general = factor
        return 1.0 if general is None else general

    def leg_factor(self, from_area, to_area, t):
        """Factor for a drive from one area to another, leaving at t.

        A trip crosses both areas, so use the average of the two. The slot is
        the one the van LEAVES in, even if it arrives in the next slot.
        """
        return (self.factor(from_area, t) + self.factor(to_area, t)) / 2
