// Checks for the van panels (item 7): each van's stops with arrival, waits,
// buffer notes, AT RISK and contact details; capacity, cost, km and time;
// the skipped (MAYBE, flexible) and "Not planned today" lists; label
// explanations; and clicking a stop to highlight it on the map.
import { describe, expect, test } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { fakeServer } from "./test/fakeServer.js";
import { openPage, plan } from "./test/page.jsx";
import planLabels from "./test/fixtures/plan_labels.json";
import planCost from "./test/fixtures/plan_cost_sample.json";
import VanPanels from "./components/VanPanels.jsx";
import SkippedLists from "./components/SkippedLists.jsx";

const copy = (value) => JSON.parse(JSON.stringify(value));
const panel = (name) => screen.getByRole("article", { name });
// A stop's row in a panel, found by its "number. customer" button.
const stopRow = (name) => screen.getByRole("button", { name }).closest("li");

function panels(result = planLabels) {
  return render(<VanPanels plan={result} highlight={null} onHighlight={() => {}} />);
}

describe("van panels", () => {
  test("1. normal: one panel per van with departure, return, km, working time and cost", () => {
    panels();
    expect(screen.getAllByRole("article").map((a) => a.querySelector("h3").textContent))
      .toEqual(["Van 1 (petrol)", "Van 2 (EV)"]);
    const van1 = panel("Van 1 (petrol)");
    expect(within(van1).getByText("Leaves 07:00, back 09:55")).toBeInTheDocument();
    expect(within(van1).getByText("26,9 km")).toBeInTheDocument();
    expect(within(van1).getByText("2 h 55 min")).toBeInTheDocument();     // 175 min, waiting included
    expect(within(van1).getByText("Rp 183.824")).toBeInTheDocument();
  });

  test("2. normal: a capacity bar shows the load; a full van shows 100%", () => {
    panels();
    const bar1 = within(panel("Van 1 (petrol)")).getByRole("progressbar", { name: "Load" });
    expect(bar1).toHaveAttribute("aria-valuenow", "25");
    expect(bar1).toHaveAttribute("aria-valuemax", "40");
    expect(within(panel("Van 1 (petrol)")).getByText("25 of 40 boxes (63%)")).toBeInTheDocument();
    expect(within(panel("Van 2 (EV)")).getByText("35 of 35 boxes (100%)")).toBeInTheDocument();
  });

  test("3. normal: stops in visiting order, each with its arrival and window", () => {
    panels();
    const names = within(panel("Van 2 (EV)")).getAllByRole("button").map((b) => b.textContent)
      .filter((text) => /^\d+\. /.test(text));                  // the stop buttons, not the labels
    expect(names).toEqual(planLabels.routes[1].stops.map((s, i) => `${i + 1}. ${s.customer}`));
    const row = stopRow("3. Central Park Mall");
    expect(within(row).getByText("Arrives 11:09")).toBeInTheDocument();
    expect(within(row).getByText("Window any time")).toBeInTheDocument();
  });

  test("4. normal: a van that arrives early shows the wait and when the window opens", () => {
    panels();
    const row = stopRow("1. Gandaria City");
    expect(within(row).getByText("Arrives 07:19, wait 41 min (window opens 08:00)")).toBeInTheDocument();
    expect(within(stopRow("2. Pacific Place SCBD")).queryByText(/wait/)).not.toBeInTheDocument();
  });

  test("5. normal: a stop with less than the full safety buffer says so", () => {
    panels();
    expect(within(stopRow("1. Plaza Senayan")).getByText("buffer only 10 min (planned 15)")).toBeInTheDocument();
    expect(screen.getAllByText(/buffer only/)).toHaveLength(1);
  });

  test("6. normal: AT RISK with how late the stop could be", () => {
    panels();
    const row = stopRow("2. Mall Kelapa Gading");
    expect(within(row).getByRole("button", { name: "AT RISK" })).toBeInTheDocument();
    expect(within(row).getByText("could be 2 min late if traffic is 25% worse (window ends 10:35)"))
      .toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "AT RISK" })).toHaveLength(1);
  });

  test("7. normal: contact name, phone (tap to call), items and notes; blanks left out", () => {
    panels();
    const row = stopRow("2. Mall Kelapa Gading");
    expect(within(row).getByText("Dewi Lestari")).toBeInTheDocument();
    // This phone lost its leading 0 in the demo file: shown as given (the page warns about it, see Problems).
    expect(within(row).getByRole("link", { name: "81200000108" })).toHaveAttribute("href", "tel:81200000108");
    const budi = within(stopRow("3. Grand Indonesia")).getByRole("link", { name: "0812-0000-0101" });
    expect(budi).toHaveAttribute("href", "tel:081200000101");
    expect(within(row).getByText("Items: Bread loaves x90")).toBeInTheDocument();
    expect(within(row).getByText("Note: Call 10 min before arrival")).toBeInTheDocument();
    const intl = within(stopRow("2. Pacific Place SCBD")).getByRole("link", { name: "+62 812-0000-0103" });
    expect(intl).toHaveAttribute("href", "tel:+6281200000103");
    const bare = stopRow("3. Central Park Mall");          // no contact details at all
    expect(within(bare).queryByText(/Items:|Note:/)).not.toBeInTheDocument();
    expect(within(bare).queryByRole("link")).not.toBeInTheDocument();
  });

  test("8. normal: labels explain themselves on tap, and on hover", async () => {
    const user = userEvent.setup();
    panels();
    const label = screen.getByRole("button", { name: "AT RISK" });
    const explanation = /would arrive late if traffic were 25% worse/;
    expect(screen.queryByText(explanation)).not.toBeInTheDocument();
    await user.click(label);                                   // tap (phones have no hover)
    expect(screen.getByText(explanation)).toBeVisible();
    expect(label).toHaveAttribute("aria-expanded", "true");
    await user.click(label);
    await user.unhover(label);                                 // move the pointer away after the taps
    expect(screen.queryByText(explanation)).not.toBeInTheDocument();
    await user.hover(label);
    expect(screen.getByText(explanation)).toBeVisible();
    await user.unhover(label);
    expect(screen.queryByText(explanation)).not.toBeInTheDocument();
  });

  test("9. edge: the percentages come from the plan's own settings", () => {
    const thirty = copy(planLabels);
    thirty.confidence.at_risk_worse_pct = 30;
    panels(thirty);
    expect(screen.getByText("could be 2 min late if traffic is 30% worse (window ends 10:35)")).toBeInTheDocument();
  });

  test("10. edge: an unused van says so", () => {
    const oneVan = copy(planLabels);
    oneVan.routes[0] = { ...oneVan.routes[0], used: false, stops: [], load: 0 };
    panels(oneVan);
    expect(within(panel("Van 1 (petrol)")).getByText("Not used today")).toBeInTheDocument();
  });
});

describe("skipped and not planned", () => {
  test("11. normal: skipped orders with the reason, MAYBE and flexible labels, each explained", async () => {
    const user = userEvent.setup();
    render(<SkippedLists plan={planLabels} />);
    const list = screen.getByRole("region", { name: "Skipped orders" });
    const items = within(list).getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent("Kelapa Gading early drop (O12), 1 box, until 08:15");
    expect(items[0]).toHaveTextContent("no van can arrive by 08:00 with the safety buffer (window until 08:15)");
    expect(items[1]).toHaveTextContent("Grand Indonesia extra (O13), 20 boxes, any time");
    expect(items[1]).toHaveTextContent("20 boxes, but the most space left in any van is 15");
    await user.click(within(items[0]).getByRole("button", { name: "MAYBE" }));
    expect(screen.getByText(/would fit if traffic were 25% lighter/)).toBeVisible();
    await user.click(within(items[1]).getByRole("button", { name: "flexible" }));
    expect(screen.getByText(/dropped before any must order/)).toBeVisible();
    expect(within(items[0]).queryByRole("button", { name: "flexible" })).not.toBeInTheDocument();
    expect(within(items[1]).queryByRole("button", { name: "MAYBE" })).not.toBeInTheDocument();
  });

  test("12. normal: orders not planned today are listed separately", () => {
    render(<SkippedLists plan={planLabels} />);
    const list = screen.getByRole("region", { name: "Not planned today" });
    expect(within(list).getAllByRole("listitem").map((li) => li.textContent))
      .toEqual(["Pondok Indah Mall (O05), 4 boxes, any time"]);
  });

  test("13. edge: with nothing skipped or left out, neither list is shown", () => {
    render(<SkippedLists plan={planCost} />);
    expect(screen.queryByRole("region", { name: "Skipped orders" })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Not planned today" })).not.toBeInTheDocument();
  });
});

describe("panels and map together", () => {
  test("14. integration: clicking a stop highlights it on the map; another click moves or clears it", async () => {
    const user = await openPage(fakeServer({ "/api/plan/upload": planLabels }));
    await plan(user);
    const map = await screen.findByRole("region", { name: "Map" });
    const highlighted = () => [...map.querySelectorAll(".stop-marker.highlighted")];
    expect(highlighted()).toHaveLength(0);

    await user.click(screen.getByRole("button", { name: "2. Mall Kelapa Gading" }));
    expect(highlighted().map((m) => m.textContent)).toEqual(["2"]);
    expect(highlighted()[0].getAttribute("title")).toBe("2. Mall Kelapa Gading (Van 2 (EV))");
    expect(screen.getByRole("button", { name: "2. Mall Kelapa Gading" })).toHaveAttribute("aria-pressed", "true");

    await user.click(screen.getByRole("button", { name: "1. Gandaria City" }));
    expect(highlighted()[0].getAttribute("title")).toBe("1. Gandaria City (Van 1 (petrol))");
    expect(screen.getByRole("button", { name: "2. Mall Kelapa Gading" })).toHaveAttribute("aria-pressed", "false");

    await user.click(screen.getByRole("button", { name: "1. Gandaria City" }));
    expect(highlighted()).toHaveLength(0);
  });

  test("15. integration: the page shows the panels and lists for the plan on screen", async () => {
    const user = await openPage(fakeServer({ "/api/plan/upload": planLabels }));
    await plan(user);
    await screen.findByRole("region", { name: "Vans" });
    expect(screen.getByRole("region", { name: "Skipped orders" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Not planned today" })).toBeInTheDocument();
  });
});
