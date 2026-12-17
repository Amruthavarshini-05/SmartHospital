import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In dev, /api is proxied to the gateway (docker: http://localhost:8800).
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": process.env.GATEWAY_URL || "http://localhost:8800" } },
  build: { outDir: "dist", chunkSizeWarningLimit: 900 },
});
