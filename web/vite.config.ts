import { defineConfig } from "vite";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
export default defineConfig(({ command }) => ({
  define: {
    __WEB_BUILD_TIME__: JSON.stringify(command === "build" ? new Date().toISOString() : null),
  },
  plugins: [react(), tailwindcss()],
  worker: { format: "es" },
  server: { proxy: { "/api": { target: "http://127.0.0.1:8765", ws: true } } },
}));
