import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Dev server only on this PC (127.0.0.1:5180); requests to /api go to the FastAPI backend.
// AIRQ_API_URL points them at another API (e.g. a test server on port 8011).
const api = { "/api": process.env.AIRQ_API_URL ?? "http://127.0.0.1:8010" };

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { host: "127.0.0.1", port: 5180, strictPort: true, proxy: api },
  preview: { host: "127.0.0.1", port: 5181, strictPort: true, proxy: api },
});
