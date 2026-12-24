import type { FastifyInstance } from "fastify";
import { z } from "zod";

import { audit, type Deps } from "../deps.js";
import { formatSchema } from "../formats.js";

const bodySchema = z.object({
  format: formatSchema,
  numLines: z.number().int().min(1).max(20).default(2),
  seed: z.number().int().optional(),
});

interface GenerateResult {
  format: string;
  content: string;
  encoding?: string;
  cii_xml?: string;
}

export function registerGenerateRoute(app: FastifyInstance, deps: Deps) {
  app.post("/api/generate", async (request, reply) => {
    const parsed = bodySchema.safeParse(request.body);
    if (!parsed.success) {
      return reply.status(400).send({ error: z.flattenError(parsed.error) });
    }
    const { format, numLines, seed } = parsed.data;

    const result = await deps.callTool<GenerateResult>("generate_synthetic_invoice", {
      format,
      num_lines: numLines,
      seed,
    });

    await audit(deps, {
      tool: "generate_synthetic_invoice",
      format,
      summary: `generated a ${numLines}-line synthetic ${format} invoice`,
    });

    return result;
  });
}
