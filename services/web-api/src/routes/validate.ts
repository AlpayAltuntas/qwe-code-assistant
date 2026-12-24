import type { FastifyInstance } from "fastify";
import { z } from "zod";

import { audit, type Deps } from "../deps.js";
import { formatSchema } from "../formats.js";

const bodySchema = z.object({
  content: z.string().min(1),
  format: formatSchema,
});

interface ValidateResult {
  format: string;
  verdict?: "valid" | "invalid";
  findings?: { level: string; code: string; message: string }[];
  citations?: unknown[];
  error?: string;
}

export function registerValidateRoute(app: FastifyInstance, deps: Deps) {
  app.post("/api/validate", async (request, reply) => {
    const parsed = bodySchema.safeParse(request.body);
    if (!parsed.success) {
      return reply.status(400).send({ error: z.flattenError(parsed.error) });
    }
    const { content, format } = parsed.data;

    const result = await deps.callTool<ValidateResult>("validate_with_citation", { content, format });

    // Metadata only — never the submitted content itself (docs/threat-model.md I1).
    await audit(deps, {
      tool: "validate_with_citation",
      format,
      verdict: result.verdict ?? null,
      summary: result.error
        ? `validation failed`
        : `${result.findings?.length ?? 0} finding(s), ${result.citations?.length ?? 0} citation(s)`,
    });

    return result;
  });
}
