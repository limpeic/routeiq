"""Default planning settings, all in one place.

Each one can be overridden for a single run (CLI flag or solve() argument),
and some can be overridden per order in orders.csv.
"""

# Minutes spent at each stop (parking, unloading, handover). An order's own
# service_min value in orders.csv wins over this; a blank cell uses this.
DEFAULT_UNLOAD_MIN = 10

# Safety buffer before a window closes, in minutes. The solver plans each
# arrival at least this long before the order's tw_end, so a little traffic
# or a slow stop earlier in the day doesn't make the van late. Orders with no
# tw_end have no deadline, so the buffer doesn't apply to them.
DEFAULT_SAFETY_BUFFER_MIN = 15

# Driver pay mode "daily": the driver earns the same whatever time the van gets
# back, so pay alone gives the solver no reason to finish early. This small
# cost per hour of working time breaks the tie in favour of finishing early.
# It is kept far below any real cost so it never changes a real trade-off, and
# it is never included in reported costs (internal to the solver).
DAILY_FINISH_TIEBREAK_RP_PER_HOUR = 100
