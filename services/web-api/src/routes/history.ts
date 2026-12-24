import { and, count, desc, eq, lt, type SQL } from "drizzle-orm";
import type { FastifyInstance } from "fastify";
import { z } from "zod";

import { toolInvocations } from "../db/schema.js";
import type { Deps } from "../deps.js";
import { formatSchema } from "../formats.js";

const querySchema = z.object({
  tool: z.string().optional(),
  format: formatSchema.optional(),
  verdict: z.enum(["valid", "invalid"]).optional(),
  before: z.coerce.number().int().positive().optional(), // id cursor, for "load more"
  limit: z.coerce.number().int().min(1).max(200).default(50),
});

export function registerHistoryRoute(app: FastifyInstance, { db }: Deps) {
  app.get("/api/history", async (request, reply) => {
    const parsed = querySchema.safeParse(request.query);
    if (!parsed.success) return reply.status(400).send({ error: z.flattenError(parsed.error) });
    const { tool, format, verdict, before, limit } = parsed.data;

    const filters: SQL[] = [];
    if (tool) filters.push(eq(toolInvocations.tool, tool));
    if (format) filters.push(eq(toolInvocations.format, format));
    if (verdict) filters.push(eq(toolInvocations.verdict, verdict));

    const [{ total }] = await db
      .select({ total: count() })
      .from(toolInvocations)
      .where(and(...filters));
    const rows = await db
      .select()
      .from(toolInvocations)
      .where(and(...filters, ...(before ? [lt(toolInvocations.id, before)] : [])))
      .orderBy(desc(toolInvocations.id))
      .limit(limit + 1);

    return { entries: rows.slice(0, limit), total, hasMore: rows.length > limit };
  });

  app.get("/api/history/summary", async () => {
    const rows = await db
      .select({ tool: toolInvocations.tool, verdict: toolInvocations.verdict, count: count() })
      .from(toolInvocations)
      .groupBy(toolInvocations.tool, toolInvocations.verdict);
    return { counts: rows };
  });
}
