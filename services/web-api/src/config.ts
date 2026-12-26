import "dotenv/config";

import { fileURLToPath } from "node:url";

function required(name: string): string {
  const value = process.env[name];
  if (!value) throw new Error(`missing required env var: ${name}`);
  return value;
}

export const config = {
  databaseUrl: required("DATABASE_URL"),
  host: process.env.HOST ?? "127.0.0.1",
  port: Number(process.env.PORT ?? 8788),
  mcpServerDir: required("MCP_SERVER_DIR"),
  // "docker" runs every tool call in the locked-down container (scripts/sandbox-mcp.sh).
  mcpSandbox: process.env.MCP_SANDBOX === "docker",
  sandboxScript: fileURLToPath(new URL("../../../scripts/sandbox-mcp.sh", import.meta.url)),
  tokenPath: fileURLToPath(new URL("../.api-token", import.meta.url)),
  assistantUrl: process.env.ASSISTANT_URL ?? "http://127.0.0.1:8787",
  assistantTokenPath: fileURLToPath(new URL("../../router/.router-token", import.meta.url)),
  corsOrigin: process.env.CORS_ORIGIN ?? "http://127.0.0.1:5173",
};

if (new URL(config.assistantUrl).hostname !== "127.0.0.1") {
  // Chats and the assistant's token must not leave this machine.
  throw new Error(`refusing to start: ASSISTANT_URL must be on 127.0.0.1, got ${config.assistantUrl}`);
}

if (config.host !== "127.0.0.1" && config.host !== "localhost") {
  // See docs/threat-model.md S1 — this service must never bind wider than loopback.
  throw new Error(`refusing to start: HOST must be loopback, got ${config.host}`);
}
