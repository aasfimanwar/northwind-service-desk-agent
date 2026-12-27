import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  base: "/ui/",
  plugins: [react()],
  build: { outDir: "../src/northwind_agent/web/dist", emptyOutDir: true, assetsDir: "." },
});
