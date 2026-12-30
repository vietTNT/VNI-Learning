import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { reactSourceLocator } from "vite-plugin-react-source-locator";
// https://vite.dev/config/
export default defineConfig(({ command }) => ({
  // Source locator is useful while developing, but it adds instrumentation that
  // visitors never need. Keep it out of the production bundle.
  plugins: [
    command === "serve" && reactSourceLocator({ includeComponents: true }),
    react(),
  ].filter(Boolean),
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes("node_modules")) {
            if (id.includes("react-icons") || id.includes("lucide-react")) {
              return "vendor-icons";
            }
            if (
              id.includes("react") ||
              id.includes("react-dom") ||
              id.includes("react-router-dom") ||
              id.includes("@radix-ui") ||
              id.includes("embla-carousel")
            ) {
              return "vendor-react-ui";
            }
          }
        },
      },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: "./src/test/setup.js",
  },
}));
