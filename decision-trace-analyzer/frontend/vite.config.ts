import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import path from "path";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  base: "/dta/",
  resolve: {
    dedupe: ["react", "react-dom"],
    alias: {
      "@": path.resolve(__dirname, "src"),
      "@ai-trust/react-hooks": path.resolve(__dirname, "../../libs/react-hooks/src"),
      "@ai-trust/ui": path.resolve(__dirname, "../../libs/ui/src"),
    },
  },
  server: {
    port: 3005,
    proxy: {
      "/api": {
        target: "http://localhost:8006",
        changeOrigin: true,
      },
    },
  },
});
