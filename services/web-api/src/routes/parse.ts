import type { FastifyInstance } from "fastify";
import { z } from "zod";

import { audit, type Deps } from "../deps.js";
import { formatSchema } from "../formats.js";

const bodySchema = z.object({
  content: z.string().min(1),
  format: formatSchema,
});

export function registerParseRoute(app: FastifyInstance, deps: Deps) {
  app.post("/api/parse", async (request, reply) => {
    const parsed = bodySchema.safeParse(request.body);
    if (!parsed.success) {
      return reply.status(400).send({ error: z.flattenError(parsed.error) });
    }
    const { content, format } = parsed.data;

    const result = await deps.callTool<Record<string, unknown>>("parse_edi", { content, format });

    // Metadata only — never the submitted content itself (docs/threat-model.md I1).
    const itemCount =
      (result.segments as unknown[] | undefined)?.length ??
      (result.elements as unknown[] | undefined)?.length ??
      0;
    await audit(deps, {
      tool: "parse_edi",
      format,
      summary: result.error ? `parse failed` : `parsed ${itemCount} items`,
    });

    return result;
  });
}
