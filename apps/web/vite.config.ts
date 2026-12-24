import { randomBytes } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv, type Plugin } from "vite";

const root = fileURLToPath(new URL(".", import.meta.url));

/** The API's per-machine token. Same logic as services/web-api/src/token.ts,
 * so either one can start first. */
function apiToken(): string {
  const path = fileURLToPath(new URL("../../services/web-api/.api-token", import.meta.url));
  try {
    writeFileSync(path, randomBytes(32).toString("base64url"), { flag: "wx", mode: 0o600 });
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code !== "EEXIST") throw err;
  }
  return readFileSync(path, "utf8").trim();
}

/** Strict CSP on the built app (docs/threat-model.md T4). Not in dev: Vite's
 * hot reload depends on inline scripts. */
function csp(apiUrl: string): Plugin {
  const policy = [
    "default-src 'none'",
    "script-src 'self'",
    "style-src 'self'",
    "img-src 'self' data:",
    `connect-src ${new URL(apiUrl).origin}`,
    "base-uri 'none'",
    "form-action 'none'",
  ].join("; ");
  return {
    name: "csp",
    apply: "build",
    transformIndexHtml: () => [
      { tag: "meta", attrs: { "http-equiv": "Content-Security-Policy", content: policy }, injectTo: "head-prepend" },
    ],
  };
}

export default defineConfig(({ mode }) => {
  const apiUrl = loadEnv(mode, root, "VITE_").VITE_API_BASE_URL || "http://127.0.0.1:8788";
  // Loopback only — see docs/threat-model.md S1. strictPort: fail instead of
  // moving to another port, which the API's CORS allowlist would reject.
  const server = { host: "127.0.0.1", port: 5173, strictPort: true };
  return {
    plugins: [react(), csp(apiUrl)],
    define: { "import.meta.env.VITE_API_TOKEN": JSON.stringify(apiToken()) },
    server,
    preview: server,
  };
});
