// Checks for "Compare with other options": the three cards after a plan.
import { describe, expect, test } from "vitest";
import { screen, within } from "@testing-library/react";
import { fakeServer } from "./test/fakeServer.js";
import { openPage, plan } from "./test/page.jsx";
import options from "./test/fixtures/options.json";
import planCost from "./test/fixtures/plan_cost_sample.json";
import choicesSample from "./test/fixtures/choices_sample.json";
import planFastest from "./test/fixtures/plan_fastest_flexible.json";
import choicesFlexible from "./test/fixtures/choices_flexible.json";
import planDistance from "./test/fixtures/plan_distance_flexible.json";
import choicesDistance from "./test/fixtures/choices_distance_flexible.json";

const compareButton = () => screen.queryByRole("button", { name: "Compare with other options" });
const card = (heading) => screen.getByRole("article", { name: heading });

async function planThenCompare(planAnswer, choicesAnswer, objective) {
  const server = fakeServer({ "/api/plan/upload": planAnswer, "/api/plan/choices": choicesAnswer });
  const user = await openPage(server);
  expect(compareButton()).not.toBeInTheDocument();          // nothing to compare before a plan
  await plan(user, objective);
  await screen.findByRole("region", { name: /plan$/ });
  await user.click(compareButton());
  return { server, user };
}

describe("compare with other options", () => {
  test("1. normal: Compare appears after a plan and sends that plan's id", async () => {
    const { server } = await planThenCompare(planCost, choicesSample);
    await screen.findByRole("region", { name: "Compare options" });
    const sent = server.requests("/api/plan/choices");
    expect(sent).toHaveLength(1);
    expect(JSON.parse(sent[0].init.body)).toEqual({ plan_id: planCost.plan_id });
  });

  test("2. normal: the waiting message depends on the first choice", async () => {
    for (const [answer, objective, key] of [[planCost, "Cheapest", "cost"], [planFastest, "Fastest", "fastest"],
                                            [planDistance, "Shortest distance", "other"]]) {
      const server = fakeServer({ "/api/plan/upload": answer, "/api/plan/choices": "wait" });
      const user = await openPage(server);
      if (objective === "Shortest distance") await user.click(screen.getByText("Advanced"));
      await plan(user, objective);
      await screen.findByRole("region", { name: /plan$/ });
      await user.click(compareButton());
      expect(screen.getByRole("status")).toHaveTextContent(options.compare_waiting_messages[key]);
      expect(compareButton()).toBeDisabled();
      document.body.innerHTML = "";
    }
  });

  test("3. normal: three cards with cost and finish time", async () => {
    await planThenCompare(planFastest, choicesFlexible, "Fastest");
    await screen.findByRole("region", { name: "Compare options" });
    expect(within(card("Cheapest")).getByText("Rp 553.893")).toBeInTheDocument();
    expect(within(card("Cheapest")).getByText("Back 11:59")).toBeInTheDocument();
    expect(within(card("Fastest")).getByText("Rp 580.916")).toBeInTheDocument();
    expect(within(card("Fastest")).getByText("Back 10:47")).toBeInTheDocument();
    expect(card("Balanced")).toBeInTheDocument();
  });

  test("4. normal: 'Same plan as ...' where two cards match (flexible demo: Fastest = Balanced)", async () => {
    await planThenCompare(planFastest, choicesFlexible, "Fastest");
    await screen.findByRole("region", { name: "Compare options" });
    expect(within(card("Fastest")).getByText("Same plan as Balanced")).toBeInTheDocument();
    expect(within(card("Cheapest")).queryByText(/Same plan as/)).not.toBeInTheDocument();
    expect(within(card("Balanced")).queryByText(/Same plan as/)).not.toBeInTheDocument();
  });

  test("5. edge: on the sample all three are the same plan", async () => {
    await planThenCompare(planCost, choicesSample);
    await screen.findByRole("region", { name: "Compare options" });
    expect(within(card("Balanced")).getByText("Same plan as Cheapest")).toBeInTheDocument();
    expect(within(card("Fastest")).getByText("Same plan as Cheapest")).toBeInTheDocument();
  });

  test("6. normal: the card of the plan on screen is marked; picking another card shows that plan", async () => {
    const { user } = await planThenCompare(planFastest, choicesFlexible, "Fastest");
    await screen.findByRole("region", { name: "Compare options" });
    const showing = (heading) => within(card(heading)).getByRole("button", { name: /this plan/ });
    expect(showing("Fastest")).toHaveAttribute("aria-pressed", "true");
    expect(showing("Cheapest")).toHaveAttribute("aria-pressed", "false");
    await user.click(showing("Cheapest"));
    const result = screen.getByRole("region", { name: "Cheapest plan" });
    expect(within(result).getByText("Total cost").nextElementSibling).toHaveTextContent("Rp 553.893");
    expect(showing("Cheapest")).toHaveAttribute("aria-pressed", "true");
    expect(showing("Fastest")).toHaveAttribute("aria-pressed", "false");
  });

  test("7. normal: an Advanced first choice gets its own 'Your plan' card", async () => {
    const server = fakeServer({ "/api/plan/upload": planDistance, "/api/plan/choices": choicesDistance });
    const user = await openPage(server);
    await user.click(screen.getByText("Advanced"));
    await plan(user, "Shortest distance");
    await screen.findByRole("region", { name: "Shortest distance plan" });
    await user.click(compareButton());
    await screen.findByRole("region", { name: "Compare options" });
    expect(within(card("Your plan (Shortest distance)")).getByText("Rp 638.137")).toBeInTheDocument();
    expect(screen.getAllByRole("article")).toHaveLength(4);
  });

  test("8. failure: when Compare fails, the plan stays on screen and Compare can be tried again", async () => {
    const server = fakeServer({ "/api/plan/upload": planCost, "/api/plan/choices": "network-error" });
    const user = await openPage(server);
    await plan(user);
    await screen.findByRole("region", { name: "Cheapest plan" });
    await user.click(compareButton());
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not reach the RouteIQ server");
    expect(screen.getByRole("region", { name: "Cheapest plan" })).toBeInTheDocument();
    server.answer("/api/plan/choices", choicesSample);
    await user.click(compareButton());
    await screen.findByRole("region", { name: "Compare options" });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  // Lim's exercise (decision H): show each card's distance under its cost.
  // 1. Change `test.skip` to `test` below, run `npm test` in frontend/, and see it fail.
  // 2. Make it pass by changing src/components/CompareCards.jsx (hint: the
  //    `km` function in src/format.js, and how the cost line is shown).
  test.skip("10. exercise: each card shows its distance", async () => {
    await planThenCompare(planFastest, choicesFlexible, "Fastest");
    await screen.findByRole("region", { name: "Compare options" });
    expect(within(card("Cheapest")).getByText("95,4 km")).toBeInTheDocument();
    expect(within(card("Fastest")).getByText("81,8 km")).toBeInTheDocument();
  });

  test("9. edge: a new plan clears the old cards", async () => {
    const { user } = await planThenCompare(planCost, choicesSample);
    await screen.findByRole("region", { name: "Compare options" });
    await user.click(screen.getByRole("button", { name: "Plan routes" }));
    await screen.findByRole("region", { name: "Cheapest plan" });
    expect(screen.queryByRole("region", { name: "Compare options" })).not.toBeInTheDocument();
  });
});
