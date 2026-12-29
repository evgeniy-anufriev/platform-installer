import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { resolve } from "node:path";

const builtAt = new Date().toISOString();
const uiVersion =
  process.env.UI_VERSION?.trim() ||
  `local-${builtAt.slice(0, 19).replace(/\D/g, "")}`;

export default defineConfig(({ command }) => ({
  define: {
    "import.meta.env.UI_VERSION": JSON.stringify(uiVersion),
    "import.meta.env.UI_BUILT_AT": JSON.stringify(builtAt),
  },
  build: {
    rollupOptions: {
      input: {
        desktop: resolve(import.meta.dirname, "index.html"),
        browser: resolve(import.meta.dirname, "browser.html"),
      },
    },
  },
  plugins: [
    react(),
    ...(command === "serve"
      ? [
          {
            name: "wails-dev-inline-style-csp",
            transformIndexHtml(html: string) {
              return html.replace(
                "style-src 'self';",
                "style-src 'self' 'unsafe-inline';",
              );
            },
          },
        ]
      : []),
  ],
}));
