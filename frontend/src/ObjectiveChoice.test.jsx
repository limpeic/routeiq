// Checks for choosing what to plan for (decision G in CLAUDE.md): three main
// buttons, Advanced choices, and remembering the last choice.
import { describe, expect, test } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { fakeServer } from "./test/fakeServer.js";
import { openPage, plan, sentOptions } from "./test/page.jsx";
import planCost from "./test/fixtures/plan_cost_sample.json";
import App from "./App.jsx";

describe("objective choice", () => {
  test("1. normal: three main choices, Cheapest picked on a first visit", async () => {
    await openPage(fakeServer());
    for (const name of ["Cheapest", "Balanced", "Fastest"]) {
      expect(screen.getByRole("radio", { name })).toBeVisible();
    }
    expect(screen.getByRole("radio", { name: "Cheapest" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "Balanced" })).not.toBeChecked();
  });

  test("2. normal: only the chosen objective is sent", async () => {
    const server = fakeServer({ "/api/plan/upload": planCost });
    const user = await openPage(server);
    await plan(user, "Fastest");
    await screen.findByRole("region", { name: /plan$/ });
    expect(sentOptions(server)).toMatchObject({ objective: "fastest" });
    expect(sentOptions(server)).not.toHaveProperty("balance");

    await plan(user, "Balanced");
    expect(sentOptions(server)).toMatchObject({ objective: "balanced", balance: 50 });
    expect(server.requests("/api/plan/upload")).toHaveLength(2);   // one request per plan, nothing else
  });

  test("3. normal: the last choice is remembered and picked next time", async () => {
    const server = fakeServer({ "/api/plan/upload": planCost });
    const user = await openPage(server);
    await plan(user, "Fastest");
    await screen.findByRole("region", { name: /plan$/ });

    // A new visit: the page is opened again from scratch.
    document.body.innerHTML = "";
    render(<App />);
    expect(await screen.findByRole("radio", { name: "Fastest" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "Cheapest" })).not.toBeChecked();
  });

  test("4. invalid input: a stored choice that isn't one falls back to Cheapest", async () => {
    for (const stored of ["banana", '{"choice": "teleport"}', '{"choice": "custom", "balance": 400}']) {
      localStorage.setItem("routeiq.choice", stored);
      await openPage(fakeServer());
      expect(screen.getByRole("radio", { name: "Cheapest" })).toBeChecked();
      document.body.innerHTML = "";
    }
  });

  test("5. edge: Shortest distance and the custom mix are hidden until Advanced is opened", async () => {
    const user = await openPage(fakeServer());
    // hidden: true also finds hidden elements (normally skipped), to check they are hidden.
    expect(screen.getByRole("radio", { name: "Shortest distance", hidden: true })).not.toBeVisible();
    expect(screen.getByRole("radio", { name: "Custom mix", hidden: true })).not.toBeVisible();
    await user.click(screen.getByText("Advanced"));
    expect(screen.getByRole("radio", { name: "Shortest distance" })).toBeVisible();
  });

  test("6. normal: a custom mix sends balanced with the slider's value", async () => {
    const server = fakeServer({ "/api/plan/upload": planCost });
    const user = await openPage(server);
    await user.click(screen.getByText("Advanced"));
    await user.click(screen.getByRole("radio", { name: "Custom mix" }));
    const slider = screen.getByRole("slider", { name: /Mix/ });
    // There is no mouse to drag in a pretend browser, so set the value the
    // way dragging would (a "change" event on the slider).
    fireEvent.change(slider, { target: { value: "60" } });
    expect(slider).toHaveValue("60");
    await plan(user);
    expect(sentOptions(server)).toMatchObject({ objective: "balanced", balance: 60 });
  });

  test("7. normal: an Advanced choice is remembered too, with Advanced open", async () => {
    localStorage.setItem("routeiq.choice", JSON.stringify({ choice: "custom", balance: 70 }));
    await openPage(fakeServer());
    expect(screen.getByRole("radio", { name: "Custom mix" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "Custom mix" })).toBeVisible();
    expect(screen.getByRole("slider", { name: /Mix/ })).toHaveValue("70");
  });
});
