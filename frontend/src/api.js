// Talking to the RouteIQ server (FastAPI). Every request goes through call(),
// which turns the server's error answers into one kind of error with a
// message a person can read (and, for bad input, the list of problems).

export class ApiError extends Error {
  constructor(message, problems = []) {
    super(message);
    this.problems = problems;
  }
}

const NO_SERVER = "Could not reach the RouteIQ server. Check that it is running, then try again.";

// "the server did not answer." -> "the server did not answer" (to end a sentence once).
const clause = (text) => String(text ?? "").replace(/\.$/, "");

async function call(path, init) {
  let response;
  try {
    // fetch() is the browser's way to send a request. `await` waits for the
    // answer without freezing the page.
    response = await fetch(path, init);
  } catch {
    throw new ApiError(NO_SERVER); // no answer at all: server down, no network
  }
  let body = null;
  try {
    body = await response.json();
  } catch {
    // Not JSON (e.g. a proxy's error page): handled below by the status.
  }
  if (response.ok) return body;
  if (body?.problems?.length) throw new ApiError("Please fix these problems:", body.problems);
  if (response.status === 503) {
    throw new ApiError(`Travel times are unavailable right now: ${clause(body?.message)}. Try again in a minute.`);
  }
  if (response.status === 422) throw new ApiError(`No plan is possible for this day: ${clause(body?.message)}.`);
  throw new ApiError(`The server answered with an error (HTTP ${response.status}). Please try again.`);
}

// The objectives (labels, waiting messages) and the default options.
export function getOptions() {
  return call("/api/options");
}

// Plan from files: the orders file, the vans file (optional when the orders
// workbook has a vehicles sheet) and the options.
export function planUpload({ ordersFile, vansFile, options }) {
  const form = new FormData();
  form.append("orders_file", ordersFile);
  if (vansFile) form.append("vehicles_file", vansFile);
  form.append("options", JSON.stringify(options));
  return call("/api/plan/upload", { method: "POST", body: form });
}

// "Compare with other options" for the plan with this id.
export function compareChoices(planId) {
  return call("/api/plan/choices", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ plan_id: planId }),
  });
}
