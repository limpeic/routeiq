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

# Two small internal costs that steer the solver. They are never included in
# reported costs, and they are kept well below real costs (km and driver pay)
# so they only decide between plans that cost about the same.
#
# Waiting: every hour a van spends waiting for a window to open. Makes the
# solver reorder stops or leave later instead of idling. Rp 3.000 per hour is
# about 1.2 km in a petrol van (Rp 2.500/km), 3.3 km in the EV (Rp 900/km),
# or 4.5 minutes of an hourly driver (Rp 40.000/h).
WAITING_COST_RP_PER_HOUR = 3000

# Finish early: every hour between shift start and reaching the end point.
# A tie-breaker only, 30 times smaller than the waiting cost: given two plans
# that are otherwise equal, prefer the one that finishes earlier.
FINISH_TIEBREAK_RP_PER_HOUR = 100

# Delivery confidence labels (checked after planning; they never change the plan).
#
# AT RISK: drive the final plan again with every traffic factor this much
# WORSE (25 -> x1.25). A stop that would then arrive after its window ends is
# flagged "AT RISK", with how late it would be.
AT_RISK_TRAFFIC_WORSE_PCT = 25
# MAYBE: plan again with every traffic factor this much LIGHTER (25 -> x0.75).
# A skipped order that would then fit is labelled "MAYBE (possible if traffic
# is light)" instead of plain skipped.
MAYBE_TRAFFIC_LIGHTER_PCT = 25

# How long each OR-Tools search runs.
#
# The app gives each search a time limit in seconds (time_limit_seconds), so a
# slow, busy or sleeping machine searches less and can find a different plan.
# The checks need the same plan on any machine, so they set this environment
# variable (tests/helpers.py sets 12000): each search then stops after a fixed
# amount of work, about what this Mac does in the same time. Solutions per
# second of time limit = this rate / the number of orders (OR-Tools finds
# about 13.000 per second on a 1-order day, 1.200 on the 11-order sample and
# 130 with 80 orders). Unset, empty or 0 = the app's time limit.
SEARCH_SOLUTION_RATE_ENV = "ROUTEIQ_SEARCH_SOLUTION_RATE"
# Searches that weigh or limit the finish time (fastest's two passes,
# balanced) are slower per solution: 1.5 to 2.5 times on the 80-order day,
# about 6 on the sample, up to 17 on the flexible demo. They get this many
# times fewer: like the app on big days, more than the app on small ones.
FINISH_WEIGHTED_SEARCH_DIVISOR = 3
# A search that finds no new solutions (a day where skipping an order is the
# only plan) would never reach its solution limit, so it also stops after this
# many search branches per allowed solution. Normal searches use about 7
# (6 to 25), so this mostly ends searches that are stuck; when it ends a
# normal one first, the work is still the same on any machine.
SEARCH_BRANCHES_PER_SOLUTION = 10
# In that mode the time limit becomes a safety cap this many times longer
# (room for a machine slowed down several times), so a search that can't do
# its work in time still ends. A search that stops at
# the cap depends on machine speed again; results count these (time_capped).
SEARCH_TIME_CAP_MULTIPLE = 100
