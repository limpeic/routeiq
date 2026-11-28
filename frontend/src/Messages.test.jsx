// Checks for item 8 and the extras: the waiting message, a readable list of
// input problems, input warnings, and AT RISK in the map popup.
import { afterEach, describe, expect, test, vi } from "vitest";
import { act, render, screen, within } from "@testing-library/react";
import { fakeServer } from "./test/fakeServer.js";
import { openPage, plan } from "./test/page.jsx";
import planLabels from "./test/fixtures/plan_labels.json";
import planCost from "./test/fixtures/plan_cost_sample.json";
import { ApiError } from "./api.js";
import { ErrorMessage, Waiting } from "./components/Message.jsx";
import StopPopup from "./components/StopPopup.jsx";

describe("waiting", () => {
  afterEach(() => vi.useRealTimers());

  test("1. normal: the waiting message counts the seconds so far", () => {
    vi.useFakeTimers();   // pretend clocks: the test moves time forward itself
    render(<Waiting text="Planning routes, usually 5 to 40 seconds" />);
    expect(screen.getByRole("status")).toHaveTextContent("Planning routes, usually 5 to 40 seconds");
    act(() => vi.advanceTimersByTime(12_000));
    expect(screen.getByRole("status")).toHaveTextContent("12 s so far");
    act(() => vi.advanceTimersByTime(53_000));
    expect(screen.getByRole("status")).toHaveTextContent("1 min 5 s so far");
  });

  test("2. boundary: past the usual time it says it is still working", () => {
    vi.useFakeTimers();
    render(<Waiting text="Planning routes, usually 5 to 40 seconds" />);
    act(() => vi.advanceTimersByTime(40_000));
    expect(screen.getByRole("status")).not.toHaveTextContent("longer than usual");
    act(() => vi.advanceTimersByTime(1_000));
    expect(screen.getByRole("status")).toHaveTextContent("Taking longer than usual, still working.");
  });

  test("3. edge: a message without a usual time never says 'longer than usual'", () => {
    vi.useFakeTimers();
    render(<Waiting text="Loading the cheapest and fastest options (already planned)" />);
    act(() => vi.advanceTimersByTime(600_000));
    expect(screen.getByRole("status")).not.toHaveTextContent("longer than usual");
  });
});

describe("input problems", () => {
  const problems = [
    "Order O01: lat 106.8, lng -6.2 is outside Greater Jakarta (lat and lng look swapped)",
    "Order O02: quantity must be a whole number of boxes above 0, not -3",
    "Order O01: window 10:00-09:00 ends before it starts",
    "Van V1: capacity must be a whole number of boxes above 0, not 0",
    "order_id O03 is used by 2 orders (each must be unique)",
  ];

  test("4. normal: problems are grouped by file, then by order or van", () => {
    render(<ErrorMessage error={new ApiError("Please fix these problems:", problems)} />);
    const alert = screen.getByRole("alert");
    expect(within(alert).getAllByRole("heading").map((h) => h.textContent))
      .toEqual(["In the orders file", "In the vans file", "Other"]);
    const o01 = within(alert).getByText("Order O01").closest("li");
    expect(within(o01).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "lat 106.8, lng -6.2 is outside Greater Jakarta (lat and lng look swapped)",
      "window 10:00-09:00 ends before it starts",
    ]);
    const v1 = within(alert).getByText("Van V1").closest("li");
    expect(v1).toHaveTextContent("capacity must be a whole number of boxes above 0, not 0");
    expect(within(alert).getByText("order_id O03 is used by 2 orders (each must be unique)")).toBeInTheDocument();
  });

  test("5. edge: rows without an ID keep their row number; only groups with problems are shown", () => {
    render(<ErrorMessage error={new ApiError("Please fix these problems:", ["Order on row 4: order_id is blank"])} />);
    const alert = screen.getByRole("alert");
    expect(within(alert).getAllByRole("heading").map((h) => h.textContent)).toEqual(["In the orders file"]);
    expect(within(alert).getByText("Order on row 4")).toBeInTheDocument();
    expect(within(alert).getByText("order_id is blank")).toBeInTheDocument();
  });

  test("6. edge: a plain message (no list) is shown as it is", () => {
    render(<ErrorMessage error={new ApiError("Choose an orders file first.")} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Choose an orders file first.");
    expect(screen.queryByRole("heading")).not.toBeInTheDocument();
  });
});

describe("input warnings", () => {
  test("7. normal: warnings are shown next to the plan, grouped like problems, not as an error", async () => {
    const user = await openPage(fakeServer({ "/api/plan/upload": planLabels }));
    await plan(user);
    const box = await screen.findByRole("region", { name: "Please check" });
    expect(box).toHaveTextContent("The plan was made, but these look wrong in the files:");
    const o08 = within(box).getByText("Order O08").closest("li");
    expect(o08).toHaveTextContent("phone 81200000108 looks like it lost its leading 0");
    expect(screen.getByRole("region", { name: "Cheapest plan" })).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  test("8. edge: no warnings, no box", async () => {
    const user = await openPage(fakeServer({ "/api/plan/upload": planCost }));
    await plan(user);
    await screen.findByRole("region", { name: "Cheapest plan" });
    expect(screen.queryByRole("region", { name: "Please check" })).not.toBeInTheDocument();
  });
});

describe("map popup", () => {
  const stops = planLabels.routes[1].stops;
  const kelapa = stops.find((s) => s.order_id === "O08");
  const central = stops.find((s) => s.order_id === "O10");

  test("9. normal: an AT RISK stop's popup shows the label and how late, like the panel", () => {
    render(<StopPopup number={2} stop={kelapa} vanName="Van 2 (EV)" atRiskPct={25} />);
    expect(screen.getByRole("button", { name: "AT RISK" })).toBeInTheDocument();
    expect(screen.getByText("could be 2 min late if traffic is 25% worse (window ends 10:35)")).toBeInTheDocument();
  });

  test("10. edge: other stops' popups have no AT RISK", () => {
    render(<StopPopup number={3} stop={central} vanName="Van 2 (EV)" atRiskPct={25} />);
    expect(screen.queryByRole("button", { name: "AT RISK" })).not.toBeInTheDocument();
  });
});
