// What the map draws, worked out from a plan (plain JavaScript, no React or
// Leaflet, so it is easy to check).

// One colour per van, by its place in the vans file (so Van 2 keeps its
// colour on a day Van 1 stays home). Dark enough for white stop numbers.
export const VAN_COLOURS = ["#1f6fb4", "#c62828", "#2e7d32", "#7b3fa0", "#c45a00", "#0f7f8c", "#8c564b", "#b8338f"];

export function vanColour(index) {
  return VAN_COLOURS[index % VAN_COLOURS.length]; // after 8 vans the colours start again
}

const point = (place) => [place.lat, place.lng];

// {
//   vans:   one per USED van: { index, name, colour, line, straight, note,
//           stops: [{ number, lat, lng, stop }] }
//   places: start and end markers, one per place and kind, listing the vans
//           that start or end there: { kind: "start" | "end", lat, lng, vans }
// }
export function mapLayers(plan) {
  const vans = [];
  const places = [];

  plan.routes.forEach((route, index) => {
    if (!route.used) return; // an unused van stays off the map
    const stops = route.stops.map((stop, i) => ({ number: i + 1, lat: stop.lat, lng: stop.lng, stop }));
    // The road shape, or (when OSRM couldn't give one) straight lines through every place.
    const straight = !route.line;
    const line = straight ? [point(route.start), ...stops.map((s) => [s.lat, s.lng]), point(route.end)] : route.line;
    const note = straight ? `${route.name}: road shape unavailable, showing straight lines between stops` : null;
    vans.push({ index, name: route.name, colour: vanColour(index), line, straight, note, stops });

    for (const kind of ["start", "end"]) {
      const { lat, lng } = route[kind];
      const same = places.find((p) => p.kind === kind && p.lat === lat && p.lng === lng);
      if (same) same.vans.push(route.name);
      else places.push({ kind, lat, lng, vans: [route.name] });
    }
  });
  return { vans, places };
}

// Every point on the map, so it can zoom to show them all.
export function allPoints({ vans, places }) {
  return [...vans.flatMap((v) => v.line), ...places.map((p) => [p.lat, p.lng])];
}
