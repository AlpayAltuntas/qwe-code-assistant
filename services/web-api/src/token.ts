import { randomBytes } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";

/** Reads the per-machine API token, creating it on first run. Readable by
 * the current user only. apps/web/vite.config.ts does the same, so it doesn't
 * matter which of the two starts first. */
export function ensureToken(path: string): string {
  try {
    writeFileSync(path, randomBytes(32).toString("base64url"), { flag: "wx", mode: 0o600 });
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code !== "EEXIST") throw err;
  }
  return readFileSync(path, "utf8").trim();
}
