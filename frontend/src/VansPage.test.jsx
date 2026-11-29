// Checks for "My vans": vans entered once (add, edit, remove, import), an
// "available today" switch, and the plan form using them (or, under Advanced,
// a vans file for one plan only).
import { describe, expect, test } from "vitest";
import { screen, within } from "@testing-library/react";
import { fakeServer } from "./test/fakeServer.js";
import { copy, openPage, plan, sentOptions } from "./test/page.jsx";
import vansFixture from "./test/fixtures/vans.json";
import vansImport from "./test/fixtures/vans_import.json";
import vanProblems from "./test/fixtures/van_problems_400.json";
import noVans from "./test/fixtures/no_vans_400.json";
import planCost from "./test/fixtures/plan_cost_sample.json";

const NO_VANS = noVans.problems[0];
const NONE_AVAILABLE = "No vans are available today. Switch on at least one van on My vans.";

// A pretend server that remembers My vans changes, like the real one.
function vansServer(start = vansFixture.vans) {
  const vans = copy(start);
  const routes = {
    "GET /api/vans": () => ({ vans: copy(vans) }),
    "POST /api/vans": ({ body }) => {
      const van = { ...body, available: body.available ?? true };
      vans.push(van);
      return { status: 201, body: van };
    },
    "/api/plan/upload": planCost,
  };
  for (const van of start) {
    routes[`PUT /api/vans/${van.vehicle_id}`] = ({ body }) => {
      const i = vans.findIndex((v) => v.vehicle_id === van.vehicle_id);
      vans[i] = { ...body };
      return vans[i];
    };
    routes[`DELETE /api/vans/${van.vehicle_id}`] = () => {
      vans.splice(vans.findIndex((v) => v.vehicle_id === van.vehicle_id), 1);
      return { deleted: van.vehicle_id };
    };
  }
  return { server: fakeServer(routes), vans };
}

async function openVans(server) {
  const user = await openPage(server);
  await user.click(screen.getByRole("tab", { name: "My vans" }));
  return user;
}

const vanItem = (name) => screen.getByRole("listitem", { name });
const vansLine = () => screen.getByTestId("vans-line");

describe("my vans", () => {
  test("1. normal: two tabs; My vans lists the saved vans with capacity and shift", async () => {
    const { server } = vansServer();
    const user = await openPage(server);
    expect(screen.getByRole("tab", { name: "Plan" })).toHaveAttribute("aria-selected", "true");
    await user.click(screen.getByRole("tab", { name: "My vans" }));
    expect(screen.getByRole("tab", { name: "My vans" })).toHaveAttribute("aria-selected", "true");
    const page = screen.getByRole("region", { name: "My vans" });
    const items = within(page).getAllByRole("listitem");
    expect(items.map((li) => li.getAttribute("aria-label"))).toEqual(["Van 1 (petrol)", "Van 2 (EV)", "Van 3 (spare)"]);
    expect(vanItem("Van 1 (petrol)")).toHaveTextContent("V1");
    expect(vanItem("Van 1 (petrol)")).toHaveTextContent("40 boxes");
    expect(vanItem("Van 1 (petrol)")).toHaveTextContent("07:00-17:00");
  });

  test("2. normal: the plan form says how many vans are available, with a link to My vans", async () => {
    const { server } = vansServer();
    const user = await openPage(server);
    expect(await screen.findByText("Vans: 2 of 3 available today")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Manage vans" }));
    expect(screen.getByRole("region", { name: "My vans" })).toBeInTheDocument();
  });

  test("3. normal: switching a van off saves it and updates the count", async () => {
    const { server } = vansServer();
    const user = await openVans(server);
    const toggle = within(vanItem("Van 2 (EV)")).getByRole("switch", { name: "Available today" });
    expect(toggle).toBeChecked();
    await user.click(toggle);
    const sent = server.requests("/api/vans/V2", "PUT");
    expect(sent).toHaveLength(1);
    expect(JSON.parse(sent[0].init.body)).toMatchObject({ vehicle_id: "V2", name: "Van 2 (EV)", available: false });
    expect(within(vanItem("Van 2 (EV)")).getByRole("switch", { name: "Available today" })).not.toBeChecked();
    await user.click(screen.getByRole("tab", { name: "Plan" }));
    expect(vansLine()).toHaveTextContent("Vans: 1 of 3 available today");
  });

  test("4. normal: add a van with the form; it appears in the list", async () => {
    const { server } = vansServer();
    const user = await openVans(server);
    await user.click(screen.getByRole("button", { name: "Add a van" }));
    const form = screen.getByRole("form", { name: "Van details" });
    const fill = async (label, value) => { await user.clear(within(form).getByLabelText(label)); await user.type(within(form).getByLabelText(label), value); };
    await fill("Van ID", "V4");
    await fill("Name", "Van 4 (scooter)");
    await fill("Capacity (boxes)", "6");
    await fill("Start latitude", "-6.2443");
    await fill("Start longitude", "106.798");
    await fill("Cost per km (Rp)", "800");
    await user.selectOptions(within(form).getByLabelText("Driver pay"), "daily");
    await fill("Day rate (Rp)", "150000");
    await user.click(within(form).getByRole("button", { name: "Save van" }));
    const body = JSON.parse(server.requests("/api/vans", "POST")[0].init.body);
    expect(body).toMatchObject({ vehicle_id: "V4", name: "Van 4 (scooter)", capacity: "6", start_lat: "-6.2443",
                                 end_lat: "-6.2443", end_lng: "106.798",   // ticked: end = start
                                 cost_per_km: "800", pay_mode: "daily", driver_cost_per_day: "150000",
                                 shift_start: "07:00", shift_end: "17:00", available: true });
    expect(await screen.findByRole("listitem", { name: "Van 4 (scooter)" })).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Van details" })).not.toBeInTheDocument();
  });

  test("5. invalid input: the server's problems show in the form, which keeps what was typed", async () => {
    const { server } = vansServer();
    server.answer("POST /api/vans", { status: 400, body: vanProblems });
    const user = await openVans(server);
    await user.click(screen.getByRole("button", { name: "Add a van" }));
    const form = screen.getByRole("form", { name: "Van details" });
    await user.type(within(form).getByLabelText("Van ID"), "V9");
    await user.click(within(form).getByRole("button", { name: "Save van" }));
    const alert = await within(form).findByRole("alert");
    expect(alert).toHaveTextContent("capacity must be a whole number of boxes above 0, not 0");
    expect(within(form).getByLabelText("Van ID")).toHaveValue("V9");
  });

  test("6. normal: edit a van: the form is filled in; saving sends the change", async () => {
    const { server } = vansServer();
    const user = await openVans(server);
    await user.click(within(vanItem("Van 1 (petrol)")).getByRole("button", { name: "Edit" }));
    const form = screen.getByRole("form", { name: "Van details" });
    expect(within(form).getByLabelText("Name")).toHaveValue("Van 1 (petrol)");
    expect(within(form).getByLabelText("Cost per km (Rp)")).toHaveValue("2500");
    await user.clear(within(form).getByLabelText("Cost per km (Rp)"));
    await user.type(within(form).getByLabelText("Cost per km (Rp)"), "3000");
    await user.click(within(form).getByRole("button", { name: "Save van" }));
    const body = JSON.parse(server.requests("/api/vans/V1", "PUT")[0].init.body);
    expect(body).toMatchObject({ vehicle_id: "V1", cost_per_km: "3000", available: true });
  });

  test("7. normal: remove asks first; Keep does nothing, Remove deletes", async () => {
    const { server } = vansServer();
    const user = await openVans(server);
    await user.click(within(vanItem("Van 3 (spare)")).getByRole("button", { name: "Remove" }));
    expect(screen.getByText("Remove Van 3 (spare)?")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Keep" }));
    expect(server.requests("/api/vans/V3", "DELETE")).toHaveLength(0);
    await user.click(within(vanItem("Van 3 (spare)")).getByRole("button", { name: "Remove" }));
    await user.click(screen.getByRole("button", { name: "Yes, remove" }));
    expect(server.requests("/api/vans/V3", "DELETE")).toHaveLength(1);
    expect(screen.queryByRole("listitem", { name: "Van 3 (spare)" })).not.toBeInTheDocument();
  });

  test("8. normal: import a vans file; the page says what was added and updated", async () => {
    const server = fakeServer({ "GET /api/vans": { vans: [] }, "POST /api/vans/import": vansImport });
    const user = await openVans(server);
    await user.upload(screen.getByLabelText("Vans file (CSV or Excel)"), new File(["x"], "vehicles.csv"));
    await user.click(screen.getByRole("button", { name: "Import" }));
    expect(await screen.findByText("Imported: added V1, V2.")).toBeInTheDocument();
    expect(server.requests("/api/vans/import", "POST")[0].init.body.get("vans_file").name).toBe("vehicles.csv");
    expect(screen.getAllByRole("listitem").map((li) => li.getAttribute("aria-label")))
      .toEqual(["Van 1 (petrol)", "Van 2 (EV)"]);                 // the list comes from the answer
  });
});

describe("end point same as start", () => {
  const SAME = "End point same as start";

  async function newVanForm(user) {
    await user.click(screen.getByRole("button", { name: "Add a van" }));
    const form = screen.getByRole("form", { name: "Van details" });
    const fill = async (label, value) => { await user.clear(within(form).getByLabelText(label)); await user.type(within(form).getByLabelText(label), value); };
    await fill("Van ID", "V4");
    await fill("Name", "Van 4");
    await fill("Capacity (boxes)", "6");
    await fill("Cost per km (Rp)", "800");
    await fill("Driver cost per hour (Rp)", "30000");
    return { form, fill };
  }
  const sentVan = (server, method, path) => JSON.parse(server.requests(path, method).at(-1).init.body);

  test("14. normal: a new van starts ticked with the end fields hidden; unticking shows them and sends the typed end", async () => {
    const { server } = vansServer();
    const user = await openVans(server);
    const { form, fill } = await newVanForm(user);
    expect(within(form).getByLabelText(SAME)).toBeChecked();
    expect(within(form).queryByLabelText("End latitude")).not.toBeInTheDocument();
    await fill("Start latitude", "-6.2443");
    await fill("Start longitude", "106.798");
    await user.click(within(form).getByLabelText(SAME));
    await fill("End latitude", "-6.1786");
    await fill("End longitude", "106.8686");
    await user.click(within(form).getByRole("button", { name: "Save van" }));
    expect(sentVan(server, "POST", "/api/vans")).toMatchObject({ start_lat: "-6.2443", end_lat: "-6.1786", end_lng: "106.8686" });
  });

  test("15. normal: a start given as a Google Maps link is also the end", async () => {
    const { server } = vansServer();
    const user = await openVans(server);
    const { form, fill } = await newVanForm(user);
    const link = "https://www.google.com/maps/place/Blok+M/@-6.2443,106.798,17z";
    await fill("Start: or a Google Maps link", link);
    await user.click(within(form).getByRole("button", { name: "Save van" }));
    expect(sentVan(server, "POST", "/api/vans")).toMatchObject({ start_maps_link: link, end_maps_link: link,
                                                                 end_lat: null, end_lng: null });
  });

  test("16. normal: editing a van that ends elsewhere opens unticked with its end shown", async () => {
    const { server } = vansServer();
    const user = await openVans(server);
    await user.click(within(vanItem("Van 1 (petrol)")).getByRole("button", { name: "Edit" }));
    const form = screen.getByRole("form", { name: "Van details" });
    expect(within(form).getByLabelText(SAME)).not.toBeChecked();
    expect(within(form).getByLabelText("End latitude")).toHaveValue("-6.1786");
  });

  test("17. normal: editing a van that ends at its start opens ticked; a new start moves the end too", async () => {
    const home = copy(vansFixture.vans).map((v) => ({ ...v, end_lat: v.start_lat, end_lng: v.start_lng }));
    const { server } = vansServer(home);
    const user = await openVans(server);
    await user.click(within(vanItem("Van 1 (petrol)")).getByRole("button", { name: "Edit" }));
    const form = screen.getByRole("form", { name: "Van details" });
    expect(within(form).getByLabelText(SAME)).toBeChecked();
    await user.clear(within(form).getByLabelText("Start latitude"));
    await user.type(within(form).getByLabelText("Start latitude"), "-6.25");
    await user.click(within(form).getByRole("button", { name: "Save van" }));
    expect(sentVan(server, "PUT", "/api/vans/V1")).toMatchObject({ start_lat: "-6.25", end_lat: "-6.25", end_lng: "106.798" });
  });

  test("18. edge: ticking after typing an end sends the start; unticking again keeps what was typed", async () => {
    const { server } = vansServer();
    const user = await openVans(server);
    await user.click(within(vanItem("Van 1 (petrol)")).getByRole("button", { name: "Edit" }));
    const form = screen.getByRole("form", { name: "Van details" });
    await user.click(within(form).getByLabelText(SAME));                 // tick
    expect(within(form).queryByLabelText("End latitude")).not.toBeInTheDocument();
    await user.click(within(form).getByLabelText(SAME));                 // untick: the end is still there
    expect(within(form).getByLabelText("End latitude")).toHaveValue("-6.1786");
    await user.click(within(form).getByLabelText(SAME));                 // tick again and save
    await user.click(within(form).getByRole("button", { name: "Save van" }));
    expect(sentVan(server, "PUT", "/api/vans/V1")).toMatchObject({ end_lat: "-6.2443", end_lng: "106.798" });
  });
});

describe("planning with saved vans", () => {
  test("9. edge: no vans saved: the plan form says how to add them, and Plan sends nothing", async () => {
    const server = fakeServer({ "GET /api/vans": { vans: [] }, "/api/plan/upload": planCost });
    const user = await openPage(server);
    expect(await screen.findByText(NO_VANS)).toBeInTheDocument();
    await plan(user);
    expect(screen.getByRole("alert")).toHaveTextContent(NO_VANS);
    expect(server.requests("/api/plan/upload")).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Go to My vans" }));
    expect(screen.getByRole("region", { name: "My vans" })).toBeInTheDocument();
  });

  test("10. edge: every van switched off says so", async () => {
    const off = copy(vansFixture.vans).map((v) => ({ ...v, available: false }));
    await openPage(fakeServer({ "GET /api/vans": { vans: off } }));
    expect(await screen.findByText(NONE_AVAILABLE)).toBeInTheDocument();
  });

  test("11. normal: a plan with saved vans sends no vans file", async () => {
    const server = fakeServer({ "/api/plan/upload": planCost });
    const user = await openPage(server);
    await plan(user);
    await screen.findByRole("region", { name: "Cheapest plan" });
    expect(server.requests("/api/plan/upload")[0].init.body.get("vehicles_file")).toBeNull();
  });

  test("12. normal: under Advanced, a vans file for this plan only is sent with the plan", async () => {
    const server = fakeServer({ "GET /api/vans": { vans: [] }, "/api/plan/upload": planCost });
    const user = await openPage(server);
    await user.click(screen.getByRole("button", { name: "Advanced" }));
    await user.upload(screen.getByLabelText("Use a different vans file for this plan only"),
                      new File(["x"], "vehicles_labels.csv", { type: "text/csv" }));
    expect(vansLine()).toHaveTextContent("Vans: from vehicles_labels.csv, for this plan only (not saved)");
    await plan(user);                                   // no saved vans, but the file is enough
    await screen.findByRole("region", { name: "Cheapest plan" });
    const body = server.requests("/api/plan/upload")[0].init.body;
    expect(body.get("vehicles_file").name).toBe("vehicles_labels.csv");
    expect(sentOptions(server)).toMatchObject({ objective: "cost" });
  });

  test("13. failure: if the server finds no vans after all, its message is shown", async () => {
    const user = await openPage(fakeServer({ "/api/plan/upload": { status: 400, body: noVans } }));
    await plan(user);
    expect(await screen.findByRole("alert")).toHaveTextContent(NO_VANS);
  });
});
