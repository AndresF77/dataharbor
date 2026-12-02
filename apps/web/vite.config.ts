/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

// The browser only talks to the dev server; `/v1` is forwarded to the API so
// the bearer token never needs CORS and the API stays the only authority.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".", "DATAHARBOR_");
  const apiUrl = env.DATAHARBOR_API_URL ?? "http://127.0.0.1:8000";
  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: { "/v1": { target: apiUrl, changeOrigin: true } },
    },
    preview: {
      proxy: { "/v1": { target: apiUrl, changeOrigin: true } },
    },
    test: {
      environment: "jsdom",
      globals: true,
      setupFiles: ["./src/test-setup.ts"],
    },
  };
});
