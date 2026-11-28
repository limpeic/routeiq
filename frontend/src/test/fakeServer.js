// A pretend RouteIQ server for the checks. The page talks to the server with
// fetch(); the checks replace fetch with this, which answers from the saved
// fixtures (real API answers, made by tests/make_ui_fixtures.py).
//
// Each route can answer with:
//   a fixture (JSON)             -> 200 with that JSON
//   { status, body }             -> that status and JSON body
//   "network-error"              -> fetch fails, as when the server is down
//   "wait"                       -> no answer until release() is called, to
//                                   check what the page shows while waiting
import { vi } from "vitest";
import options from "./fixtures/options.json";

export function fakeServer(routes = {}) {
  const answers = { "/api/options": options, ...routes };
  const waiting = [];

  const fetch = vi.fn((url) => {
    const path = new URL(url, "http://localhost").pathname;
    const answer = answers[path];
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
    // The requests the page sent to one path: [{ url, init }].
    requests(path) {
      return fetch.mock.calls
        .filter(([url]) => new URL(url, "http://localhost").pathname === path)
        .map(([url, init]) => ({ url, init }));
    },
  };
}

function reply(status, body) {
  return { ok: status >= 200 && status < 300, status, json: () => Promise.resolve(body) };
}
