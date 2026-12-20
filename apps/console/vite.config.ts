import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The dev server talks to a real API by default (compose's :8000); `npm run dev:mock` uses mocks.
// Inside a container, pass the address of the api service.
const api = process.env.SERGO_API_URL || "http://localhost:8000";
// For serving under a sub-path (for example /sergo-app/): the console and the API are both
// requested under it, and the proxy strips the prefix before passing requests to the API.
const base = process.env.SERGO_BASE_PATH || "/";
const toApi = { target: api, rewrite: (path: string) => path.slice(base.length - 1) };

export default defineConfig({
  base,
  plugins: [react()],
  server: {
    port: Number(process.env.PORT) || 5173,
    proxy: { [`${base}v1`]: toApi, [`${base}mcp`]: toApi },
    // Hostnames to accept when the dev server runs behind a reverse proxy, comma-separated.
    allowedHosts: (process.env.SERGO_DEV_HOSTS || "").split(",").filter(Boolean),
  },
});
