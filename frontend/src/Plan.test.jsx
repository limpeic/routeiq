// Checks for planning: the upload form, the waiting message, the totals, and
// what the page says when something goes wrong.
import { describe, expect, test } from "vitest";
import { screen, within } from "@testing-library/react";
import { fakeServer } from "./test/fakeServer.js";
import { openPage, plan, sentOptions } from "./test/page.jsx";
import options from "./test/fixtures/options.json";
import planCost from "./test/fixtures/plan_cost_sample.json";
import planSkipped from "./test/fixtures/plan_skipped.json";
import problems from "./test/fixtures/problems_400.json";

const waitingFor = (name) => options.objectives.find((o) => o.name === name).waiting_message;

describe("planning", () => {
  test("1. invalid input: Plan without an orders file says so and sends nothing", async () => {
    const server = fakeServer({ "/api/plan/upload": planCost });
    const user = await openPage(server);
    await user.click(screen.getByRole("button", { name: "Plan routes" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Choose an orders file first.");
    expect(server.requests("/api/plan/upload")).toHaveLength(0);
  });

  test("2. normal: the files and options are sent (date and traffic from the form)", async () => {
    const server = fakeServer({ "/api/plan/upload": planCost });
    const user = await openPage(server);
    expect(screen.getByLabelText("Date")).toHaveValue("2026-11-25");      // the default from the server
    expect(screen.getByLabelText("Use traffic factors")).toBeChecked();
    await user.clear(screen.getByLabelText("Date"));
    await user.type(screen.getByLabelText("Date"), "2026-12-01");
    await user.click(screen.getByLabelText("Use traffic factors"));
    // A vans file for this plan only, under Advanced (otherwise the saved vans are used).
    await user.click(screen.getByRole("button", { name: "Advanced" }));
    await user.upload(screen.getByLabelText("Use a different vans file for this plan only"),
                      new File(["x"], "vans.csv", { type: "text/csv" }));
    await plan(user);
    const body = server.requests("/api/plan/upload")[0].init.body;
    expect(body.get("orders_file").name).toBe("orders.csv");
    expect(body.get("vehicles_file").name).toBe("vans.csv");
    expect(sentOptions(server)).toEqual({ objective: "cost", date: "2026-12-01", traffic: false });
  });

  test("3. normal: while planning, the chosen objective's waiting message shows and Plan is disabled", async () => {
    const server = fakeServer({ "/api/plan/upload": "wait" });
    const user = await openPage(server);
    await plan(user, "Fastest");
    expect(screen.getByRole("status")).toHaveTextContent(waitingFor("fastest"));
    expect(screen.getByRole("button", { name: "Plan routes" })).toBeDisabled();
    server.release("/api/plan/upload", planCost);
    await screen.findByRole("region", { name: /plan$/ });
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Plan routes" })).toBeEnabled();
  });

  test("4. normal: each choice has its own waiting message", async () => {
    for (const [label, name] of [["Cheapest", "cost"], ["Balanced", "balanced"]]) {
      const user = await openPage(fakeServer({ "/api/plan/upload": "wait" }));
      await plan(user, label);
      expect(screen.getByRole("status")).toHaveTextContent(waitingFor(name));
      document.body.innerHTML = "";
    }
  });

  test("5. normal: the plan's totals, in Indonesian number style", async () => {
    const user = await openPage(fakeServer({ "/api/plan/upload": planCost }));
    await plan(user);
    const result = await screen.findByRole("region", { name: "Cheapest plan" });
    const total = (label) => within(result).getByText(label).nextElementSibling;
    expect(total("Total cost")).toHaveTextContent("Rp 550.453");
    expect(total("Distance")).toHaveTextContent("82,4 km");
    expect(total("Last van back")).toHaveTextContent("12:11");
    expect(total("Delivered")).toHaveTextContent("11 of 11");
    expect(total("Skipped")).toHaveTextContent("0");
    expect(total("Not planned today")).toHaveTextContent("0");
  });

  test("6. edge: a day with skipped orders shows how many", async () => {
    const user = await openPage(fakeServer({ "/api/plan/upload": planSkipped }));
    await plan(user);
    const result = await screen.findByRole("region", { name: "Cheapest plan" });
    expect(within(result).getByText("Delivered").nextElementSibling).toHaveTextContent("8 of 11");
    expect(within(result).getByText("Skipped").nextElementSibling).toHaveTextContent("3");
  });

  test("7. invalid input: a 400 lists every problem", async () => {
    const user = await openPage(fakeServer({ "/api/plan/upload": { status: 400, body: problems } }));
    await plan(user);
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Please fix these problems:");
    // Grouped by order (see Messages.test.jsx): "Order O01" with its problem under it.
    for (const problem of problems.problems) {
      const [who, text] = problem.split(/: (.*)/s);
      expect(within(alert).getByText(who).closest("li")).toHaveTextContent(text);
    }
  });

  test("8. failure: OSRM down (503), no plan (422) and no server each give a plain message", async () => {
    const cases = [
      [{ status: 503, body: { error: "travel_unavailable", message: "the OSRM server did not answer" } },
        "Travel times are unavailable right now: the OSRM server did not answer. Try again in a minute."],
      [{ status: 422, body: { error: "no_plan", message: "no van can leave" } },
        "No plan is possible for this day: no van can leave."],
      ["network-error", "Could not reach the RouteIQ server. Check that it is running, then try again."],
    ];
    for (const [answer, message] of cases) {
      const user = await openPage(fakeServer({ "/api/plan/upload": answer }));
      await plan(user);
      expect(await screen.findByRole("alert")).toHaveTextContent(message);
      expect(screen.getByRole("button", { name: "Plan routes" })).toBeEnabled();   // the form stays usable
      document.body.innerHTML = "";
    }
  });

  test("9. failure: a failed new plan keeps the plan already on screen", async () => {
    const server = fakeServer({ "/api/plan/upload": planCost });
    const user = await openPage(server);
    await plan(user);
    await screen.findByRole("region", { name: "Cheapest plan" });
    server.answer("/api/plan/upload", "network-error");
    await user.click(screen.getByRole("button", { name: "Plan routes" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not reach the RouteIQ server");
    expect(screen.getByRole("region", { name: "Cheapest plan" })).toBeInTheDocument();
  });

  test("10. failure: when the options can't be loaded, the page says so and still offers the choices", async () => {
    await openPage(fakeServer({ "/api/options": "network-error" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not reach the RouteIQ server");
    expect(screen.getByRole("radio", { name: "Cheapest" })).toBeChecked();
  });
});
