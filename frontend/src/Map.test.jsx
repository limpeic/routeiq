// Checks for the map (item 6): one colour per van, numbered stops, start and
// end markers, popups with arrival, window and navigation links.
import { describe, expect, test } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { fakeServer } from "./test/fakeServer.js";
import { openPage, plan } from "./test/page.jsx";
import planCost from "./test/fixtures/plan_cost_sample.json";
import planSkipped from "./test/fixtures/plan_skipped.json";
import { VAN_COLOURS, mapLayers, vanColour } from "./mapData.js";
import RouteMap from "./components/RouteMap.jsx";
import StopPopup from "./components/StopPopup.jsx";

// A copy of a plan with some changes, so the fixture itself stays untouched.
const copy = (value) => JSON.parse(JSON.stringify(value));

describe("map data", () => {
  test("1. normal: one layer per used van, in van order, each with its own colour", () => {
    const { vans } = mapLayers(planCost);
    expect(vans.map((v) => v.name)).toEqual(["Van 1 (petrol)", "Van 2 (EV)"]);
    expect(vans.map((v) => v.colour)).toEqual([VAN_COLOURS[0], VAN_COLOURS[1]]);
  });

  test("2. normal: stops are numbered 1, 2, 3... in visiting order, at their places", () => {
    const [van1] = mapLayers(planCost).vans;
    const stops = planCost.routes[0].stops;
    expect(van1.stops.map((s) => s.number)).toEqual(stops.map((_, i) => i + 1));
    expect(van1.stops.map((s) => [s.lat, s.lng])).toEqual(stops.map((s) => [s.lat, s.lng]));
  });

  test("3. edge: vans starting at the same place share one start marker; different ends get one each", () => {
    const { places } = mapLayers(planCost);
    const starts = places.filter((p) => p.kind === "start");
    const ends = places.filter((p) => p.kind === "end");
    expect(starts).toHaveLength(1);
    expect(starts[0].vans).toEqual(["Van 1 (petrol)", "Van 2 (EV)"]);   // both load at the Blok M kitchen
    expect(ends.map((p) => p.vans)).toEqual([["Van 1 (petrol)"], ["Van 2 (EV)"]]);
  });

  test("4. edge: an unused van leaves no trace, and the others keep their colours", () => {
    const onlyVan2 = copy(planCost);
    onlyVan2.routes[0] = { ...onlyVan2.routes[0], used: false, stops: [], line: null };
    const { vans, places } = mapLayers(onlyVan2);
    expect(vans.map((v) => [v.name, v.colour])).toEqual([["Van 2 (EV)", VAN_COLOURS[1]]]);
    expect(places.flatMap((p) => p.vans)).not.toContain("Van 1 (petrol)");
  });

  test("5. boundary: the first 8 vans get different colours; the 9th starts again", () => {
    const eight = [0, 1, 2, 3, 4, 5, 6, 7].map(vanColour);
    expect(new Set(eight).size).toBe(8);
    expect(vanColour(8)).toBe(vanColour(0));
  });

  test("6. failure: without a road shape, a straight dashed line through the stops, with a note", () => {
    const noShape = copy(planCost);
    noShape.routes[0].line = null;
    noShape.routes[0].line_note = "road shape unavailable (test); showing straight lines between stops";
    const [van1, van2] = mapLayers(noShape).vans;
    const r = noShape.routes[0];
    expect(van1.straight).toBe(true);
    expect(van1.line).toEqual([[r.start.lat, r.start.lng], ...r.stops.map((s) => [s.lat, s.lng]),
                               [r.end.lat, r.end.lng]]);
    expect(van1.note).toBe("Van 1 (petrol): road shape unavailable, showing straight lines between stops");
    expect(van2.straight).toBe(false);
    expect(van2.note).toBeNull();
  });
});

describe("map", () => {
  test("7. normal: the map draws a line per used van, numbered stops, start and end markers", () => {
    const { container } = render(<RouteMap plan={planCost} />);
    const delivered = planCost.routes.reduce((n, r) => n + r.stops.length, 0);
    expect(container.querySelectorAll("path.van-line")).toHaveLength(2);
    const numbers = [...container.querySelectorAll(".stop-marker")].map((m) => m.textContent);
    expect(numbers).toHaveLength(delivered);
    expect(numbers.slice(0, planCost.routes[0].stops.length)).toEqual(
      planCost.routes[0].stops.map((_, i) => String(i + 1)));
    expect(container.querySelectorAll(".place-marker.start")).toHaveLength(1);
    expect(container.querySelectorAll(".place-marker.end")).toHaveLength(2);
    // Each line in its van's colour.
    const colours = [...container.querySelectorAll("path.van-line")].map((p) => p.getAttribute("stroke"));
    expect(colours).toEqual([VAN_COLOURS[0], VAN_COLOURS[1]]);
  });

  test("8. normal: OpenStreetMap is credited (its tiles require it)", () => {
    const { container } = render(<RouteMap plan={planCost} />);
    expect(container.querySelector(".leaflet-control-attribution")).toHaveTextContent("OpenStreetMap");
  });

  test("9. normal: a legend names each used van with its colour and number of stops", () => {
    render(<RouteMap plan={planCost} />);
    const legend = screen.getByRole("list", { name: "Vans on the map" });
    const items = within(legend).getAllByRole("listitem");
    expect(items.map((li) => li.textContent)).toEqual(
      planCost.routes.map((r) => `${r.name}: ${r.stops.length} stops`));
    expect(items[0].querySelector(".swatch")).toHaveStyle({ background: VAN_COLOURS[0] });
  });

  test("10. failure: the straight-line note is shown on the page", () => {
    const noShape = copy(planCost);
    noShape.routes[1].line = null;
    render(<RouteMap plan={noShape} />);
    expect(screen.getByText("Van 2 (EV): road shape unavailable, showing straight lines between stops"))
      .toBeInTheDocument();
  });

  test("11. edge: a day with no deliveries says so instead of drawing an empty map", () => {
    const empty = copy(planCost);
    empty.routes = empty.routes.map((r) => ({ ...r, used: false, stops: [], line: null }));
    const { container } = render(<RouteMap plan={empty} />);
    expect(screen.getByText("No deliveries to show on the map.")).toBeInTheDocument();
    expect(container.querySelector(".leaflet-container")).toBeNull();
  });
});

describe("stop popup", () => {
  const stop = planCost.routes[0].stops[0];

  test("12. normal: number, customer, van, arrival, window, and navigation links", () => {
    render(<StopPopup number={1} stop={stop} vanName="Van 1 (petrol)" />);
    expect(screen.getByText(`1. ${stop.customer}`)).toBeInTheDocument();
    expect(screen.getByText("Van 1 (petrol)")).toBeInTheDocument();
    expect(screen.getByText(`Arrives ${stop.arrival}`)).toBeInTheDocument();
    expect(screen.getByText(`Window ${stop.window}`)).toBeInTheDocument();
    const google = screen.getByRole("link", { name: "Google Maps" });
    const waze = screen.getByRole("link", { name: "Waze" });
    expect(google).toHaveAttribute("href", stop.google_maps);
    expect(waze).toHaveAttribute("href", stop.waze);
    for (const link of [google, waze]) {
      expect(link).toHaveAttribute("target", "_blank");               // a new tab, the plan stays open
      expect(link).toHaveAttribute("rel", "noopener noreferrer");
    }
  });

  test("13. edge: a van that arrives early shows the wait; no wait line otherwise", () => {
    const { unmount } = render(<StopPopup number={1} stop={stop} vanName="Van 1 (petrol)" />);
    expect(screen.queryByText(/Waits/)).not.toBeInTheDocument();
    unmount();
    render(<StopPopup number={1} stop={{ ...stop, arrived: "08:40", arrival: "09:00", wait_min: 20 }}
                      vanName="Van 1 (petrol)" />);
    expect(screen.getByText("Arrives 08:40, waits 20 min, unloads from 09:00")).toBeInTheDocument();
  });
});

describe("map on the page", () => {
  test("14. integration: after planning, the map shows the plan on screen", async () => {
    const user = await openPage(fakeServer({ "/api/plan/upload": planSkipped }));
    await plan(user);
    const map = await screen.findByRole("region", { name: "Map" });
    const delivered = planSkipped.routes.reduce((n, r) => n + r.stops.length, 0);
    expect(map.querySelectorAll(".stop-marker")).toHaveLength(delivered);
  });
});
