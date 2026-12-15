import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Tauri expects a fixed dev server port; change freely if you're not using Tauri.
export default defineConfig({
  plugins: [react()],
  server: { port: 1420, strictPort: true },
});
