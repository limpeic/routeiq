// Runs before every test file: adds matchers like toBeInTheDocument(), and
// cleans up the pretend page and the browser storage between tests.
import "@testing-library/jest-dom/vitest";
import { afterEach } from "vitest";
import { cleanup } from "@testing-library/react";

afterEach(() => {
  cleanup();
  localStorage.clear();
});
