import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const api = { target: "http://localhost:8000" };

export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": api } },
});
