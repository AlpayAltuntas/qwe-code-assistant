import type { FastifyInstance } from "fastify";
import { z } from "zod";

import { audit, type Deps } from "../deps.js";
import { formatSchema } from "../formats.js";

const buildSchema = z.object({
  header: z.record(z.string(), z.string()),
  lines: z.array(z.record(z.string(), z.string())),
  toFormat: formatSchema,
});

interface BuildDocumentResult {
  format?: string;
  content?: string;
  encoding?: "base64";
  cii_xml?: string;
  notes?: string[];
  validation?: { level: string; code: string; message: string }[];
  error?: string;
}

export function registerDocumentsRoute(app: FastifyInstance, deps: Deps) {
  app.post("/api/documents", async (request, reply) => {
    const parsed = buildSchema.safeParse(request.body);
    if (!parsed.success) return reply.status(400).send({ error: z.flattenError(parsed.error) });

    const { header, lines, toFormat } = parsed.data;

    const result = await deps.callTool<BuildDocumentResult>("build_document", {
      header,
      lines,
      to_format: toFormat,
    });

    await audit(deps, {
      tool: "build_document",
      format: toFormat,
      summary: result.error ? `document build failed` : `built a ${toFormat} document`,
    });

    return result;
  });
}
