import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import { methodsPlugin } from "./methods-page.ts";

export default defineConfig({
  plugins: [react(), methodsPlugin()],
  server: { proxy: { "/api": "http://127.0.0.1:8000" } },
  build: { outDir: "../src/riskonomix/web/static", emptyOutDir: true },
  test: {
    include: ["src/**/*.test.{ts,tsx}"],
    environment: "jsdom",
    setupFiles: ["./src/test-setup.ts"],
  },
});
