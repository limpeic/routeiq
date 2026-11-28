// Shared steps for the checks: open the page with a pretend server, choose a
// file, pick an objective, press Plan.
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import App from "../App.jsx";

// Open the page with this pretend server, and wait until it has loaded the
// options (the objective buttons appear).
export async function openPage(server) {
  vi.stubGlobal("fetch", server.fetch);
  const user = userEvent.setup();
  render(<App />);
  await screen.findByRole("radio", { name: "Cheapest" });
  return user;
}

export function ordersFile() {
  return new File(["order_id,customer,lat,lng,quantity\n"], "orders.csv", { type: "text/csv" });
}

// Choose an orders file, pick an objective (by its label) and press Plan.
export async function plan(user, objective) {
  await user.upload(screen.getByLabelText("Orders file"), ordersFile());
  if (objective) {
    await user.click(screen.getByRole("radio", { name: objective }));
  }
  await user.click(screen.getByRole("button", { name: "Plan routes" }));
}

// The options the page sent with its last plan request (a JSON text field).
export function sentOptions(server) {
  const sent = server.requests("/api/plan/upload");
  return JSON.parse(sent[sent.length - 1].init.body.get("options"));
}

// A copy of a fixture to change in one test, so the fixture itself stays untouched.
export const copy = (value) => JSON.parse(JSON.stringify(value));
