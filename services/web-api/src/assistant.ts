import { readFileSync } from "node:fs";

import { config } from "./config.js";

/** Calls the assistant service (services/router). Its token is read each time,
 * because that service creates it when it first starts. */
export async function callAssistant(path: string, init: RequestInit = {}): Promise<Response> {
  const token = readFileSync(config.assistantTokenPath, "utf8").trim();
  return fetch(`${config.assistantUrl}${path}`, {
    ...init,
    headers: { "content-type": "application/json", authorization: `Bearer ${token}` },
  });
}
