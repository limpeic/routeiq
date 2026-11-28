// Vite: the tool that runs the app while developing (npm run dev) and
// bundles it into plain files for FastAPI to serve (npm run build).
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    // While developing, the page runs on Vite's server (port 5173) and
    // passes every /api request on to FastAPI (uvicorn, port 8000).
    proxy: { "/api": "http://127.0.0.1:8000" },
  },
  test: {
    // Vitest: run the checks in jsdom, a pretend browser inside Node.
    environment: "jsdom",
    setupFiles: ["./src/test/setup.js"],
  },
});
