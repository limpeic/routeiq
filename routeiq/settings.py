"""Default planning settings, all in one place.

Each one can be overridden for a single run (CLI flag or solve() argument),
and some can be overridden per order in orders.csv.
"""

# Minutes spent at each stop (parking, unloading, handover). An order's own
# service_min value in orders.csv wins over this; a blank cell uses this.
DEFAULT_UNLOAD_MIN = 10
