// A pretend RouteIQ server for the checks. The page talks to the server with
// fetch(); the checks replace fetch with this, which answers from the saved
// fixtures (real API answers, made by tests/make_ui_fixtures.py).
//
// Routes are keyed by path ("/api/vans": any method) or by method and path
// ("PUT /api/vans/V1"). Each route can answer with:
//   a fixture (JSON)             -> 200 with that JSON
//   a function (request)         -> called with { method, path, body }; returns
//                                   one of these answers (for a pretend server
//                                   that remembers changes, like My vans)
//   { status, body }             -> that status and JSON body
//   "network-error"              -> fetch fails, as when the server is down
//   "wait"                       -> no answer until release() is called, to
//                                   check what the page shows while waiting
import { vi } from "vitest";
import options from "./fixtures/options.json";
import vans from "./fixtures/vans.json";

export function fakeServer(routes = {}) {
  // By default: the options, and 3 saved vans of which 2 are available today.
  const answers = { "/api/options": options, "GET /api/vans": vans, ...routes };
  const waiting = [];

  const fetch = vi.fn((url, init = {}) => {
    const path = new URL(url, "http://localhost").pathname;
    const method = init.method ?? "GET";
    let answer = answers[`${method} ${path}`] ?? answers[path];
    if (typeof answer === "function") {
      const body = typeof init.body === "string" ? JSON.parse(init.body) : init.body;
      answer = answer({ method, path, body });
    }
    if (answer === undefined) {
      return Promise.resolve(reply(404, { error: "not_found", problems: [`no fake answer for ${path}`] }));
    }
    if (answer === "network-error") {
      return Promise.reject(new TypeError("Failed to fetch"));
    }
    if (answer === "wait") {
      return new Promise((resolve) => waiting.push(resolve));
    }
    if (answer.status !== undefined && answer.body !== undefined) {
      return Promise.resolve(reply(answer.status, answer.body));
    }
    return Promise.resolve(reply(200, answer));
  });

  return {
    fetch,
    // Change what a route answers from now on.
    answer(path, value) {
      answers[path] = value;
    },
    // Answer every request left waiting with this route's new answer.
    release(path, value) {
      answers[path] = value;
      waiting.splice(0).forEach((resolve) => resolve(reply(200, value)));
    },
    // The requests the page sent to one path (and method, if given): [{ url, init }].
    requests(path, method) {
      return fetch.mock.calls
        .filter(([url, init = {}]) => new URL(url, "http://localhost").pathname === path
                && (!method || (init.method ?? "GET") === method))
        .map(([url, init]) => ({ url, init }));
    },
  };
}

function reply(status, body) {
  return { ok: status >= 200 && status < 300, status, json: () => Promise.resolve(body) };
}
