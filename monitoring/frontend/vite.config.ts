import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import path from "path";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  base: "/monitoring/",
  envDir: path.resolve(__dirname, "../.."),
  resolve: {
    dedupe: ["react", "react-dom"],
    alias: {
      "@": path.resolve(__dirname, "src"),
      "@ai-trust/react-hooks": path.resolve(__dirname, "../../libs/react-hooks/src"),
      "@ai-trust/ui": path.resolve(__dirname, "../../libs/ui/src"),
    },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
  },
  server: {
    port: 3002,
  },
});
