import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const server = "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  build: { chunkSizeWarningLimit: 1200, assetsInlineLimit: 0 },
  // The page shares its icon file with the server package.
  server: { fs: { allow: [".."] }, proxy: { "/api": server, "/tiles": server } },
});
