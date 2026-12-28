import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import { VitePWA } from "vite-plugin-pwa";
import { normalizePath, type Plugin } from "vite";
import { defineConfig } from "vitest/config";

import { parseLocale } from "./locale.ts";

const localeDirectory = normalizePath(fileURLToPath(new URL("../lang", import.meta.url)));

function isLocale(id: string): boolean {
  return id.endsWith(".xml") && path.posix.dirname(id) === localeDirectory;
}

function localeXmlPlugin(): Plugin {
  return {
    name: "cooperative-locale-xml",
    enforce: "pre",
    load(id) {
      if (!isLocale(id)) return null;
      const locale = parseLocale(fs.readFileSync(id, "utf8"), id);
      return `export default ${JSON.stringify(locale)};`;
    },
  };
}

export default defineConfig({
  plugins: [
    localeXmlPlugin(),
    react(),
    VitePWA({
      registerType: "autoUpdate",
      injectRegister: "auto",
      manifest: {
        name: "Cooperative Clearing",
        short_name: "Clearing",
        description: "Local cooperative clearing node",
        theme_color: "#16352d",
        background_color: "#f4f6f5",
        display: "standalone",
        start_url: "/",
        icons: [
          {
            src: "/mark.svg",
            sizes: "any",
            type: "image/svg+xml",
            purpose: "any",
          },
        ],
      },
      workbox: {
        clientsClaim: true,
        cleanupOutdatedCaches: true,
        skipWaiting: true,
        navigateFallback: "/index.html",
        runtimeCaching: [
          { urlPattern: /\/api\//, handler: "NetworkOnly" },
          { urlPattern: /\/health\//, handler: "NetworkOnly" },
        ],
      },
    }),
  ],
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [{
            debugName: "locales",
            name: (id) => isLocale(id) ? `locale-${path.parse(id).name}` : null,
          }],
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": "http://localhost:8000",
      "/health": "http://localhost:8000",
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    testTimeout: 15_000,
    coverage: {
      provider: "v8",
      reporter: ["text", "json-summary"],
      thresholds: {
        lines: 75,
        functions: 75,
        branches: 70,
        statements: 75,
      },
    },
  },
});
