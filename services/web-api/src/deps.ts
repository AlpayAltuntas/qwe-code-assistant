import type { PgDatabase, PgQueryResultHKT } from "drizzle-orm/pg-core";

import * as schema from "./db/schema.js";

/** What the routes need from the outside world, passed in so tests can
 * supply an in-memory database and a stand-in for the MCP server. */
export interface Deps {
  db: PgDatabase<PgQueryResultHKT, typeof schema>;
  callTool: <T>(name: string, args: Record<string, unknown>) => Promise<T>;
}

export type ToolInvocation = Omit<typeof schema.toolInvocations.$inferInsert, "id" | "createdAt">;

/** Metadata only (docs/threat-model.md I1): never pass payload content here,
 * and not error messages either, since parsers quote the value they reject. */
export async function audit(deps: Deps, entry: ToolInvocation): Promise<void> {
  await deps.db.insert(schema.toolInvocations).values(entry);
}
