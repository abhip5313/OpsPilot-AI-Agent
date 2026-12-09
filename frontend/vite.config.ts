import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// strictPort: the API only allows the origin http://localhost:5173 (CORS), so a silent switch to 5174 would break every call.
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, strictPort: true },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: false,
  },
});