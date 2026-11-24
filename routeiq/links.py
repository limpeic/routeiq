"""Free navigation deep links for drivers. No API key needed."""


def google_maps_link(lat, lng):
    return f"https://www.google.com/maps/dir/?api=1&destination={lat},{lng}&travelmode=driving"


def waze_link(lat, lng):
    return f"https://waze.com/ul?ll={lat},{lng}&navigate=yes"
