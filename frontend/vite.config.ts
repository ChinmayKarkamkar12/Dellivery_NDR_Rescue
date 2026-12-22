import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const api = process.env.API_PROXY_TARGET ?? "http://127.0.0.1:8000";
const proxy = { "/api": api, "/readyz": api };

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { port: 5173, strictPort: true, proxy },
  preview: { host: "127.0.0.1", port: 4173, strictPort: true, proxy },
  test: { environment: "jsdom", include: ["src/**/*.test.{ts,tsx}"] },
});
