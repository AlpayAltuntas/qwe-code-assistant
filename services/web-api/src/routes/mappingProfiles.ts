import { eq } from "drizzle-orm";
import type { FastifyInstance } from "fastify";
import { z } from "zod";

import { mappingProfiles } from "../db/schema.js";
import { audit, type Deps } from "../deps.js";
import { formatSchema } from "../formats.js";

// One address shape for every source format — {parent_tag, tag,
// occurrence} — since the MCP server converts all of EDIFACT/UBL/CII
// into the same tree-shaped IR before addressing anything (see
// services/mcp-server/src/mcp_server/ir.py). For EDIFACT, parent_tag is
// the segment tag and tag is a synthesized "e<i>.c<j>" position label;
// for UBL/CII, both are real XML element names.
const refSchema = z.object({
  parent_tag: z.string(),
  tag: z.string().min(1),
  occurrence: z.number().int().min(1),
});

const sourceSchema = z.discriminatedUnion("kind", [
  z.object({
    kind: z.literal("field"),
    ref: refSchema,
  }),
  z.object({
    kind: z.literal("constant"),
    value: z.string(),
  }),
]);

const fieldMappingSchema = z.object({
  target_field: z.string().min(1),
  source: sourceSchema,
});

const createSchema = z.object({
  name: z.string().min(1),
  fromFormat: formatSchema,
  toFormat: formatSchema,
  fieldMappings: z.array(fieldMappingSchema),
});

const updateSchema = z.object({
  name: z.string().min(1).optional(),
  fieldMappings: z.array(fieldMappingSchema).optional(),
});

const applySchema = z.object({
  content: z.string().min(1),
});

export function registerMappingProfilesRoutes(app: FastifyInstance, deps: Deps) {
  const { db } = deps;

  app.get("/api/mapping-profiles", async () => {
    return db.select().from(mappingProfiles).orderBy(mappingProfiles.updatedAt);
  });

  app.get("/api/mapping-profiles/:id(^\\d{1,9}$)", async (request, reply) => {
    const id = Number((request.params as { id: string }).id);
    const [profile] = await db.select().from(mappingProfiles).where(eq(mappingProfiles.id, id));
    if (!profile) return reply.status(404).send({ error: "not found" });
    return profile;
  });

  app.post("/api/mapping-profiles", async (request, reply) => {
    const parsed = createSchema.safeParse(request.body);
    if (!parsed.success) return reply.status(400).send({ error: z.flattenError(parsed.error) });

    const [created] = await db
      .insert(mappingProfiles)
      .values({
        name: parsed.data.name,
        fromFormat: parsed.data.fromFormat,
        toFormat: parsed.data.toFormat,
        fieldMappings: parsed.data.fieldMappings,
      })
      .returning();
    return reply.status(201).send(created);
  });

  app.put("/api/mapping-profiles/:id(^\\d{1,9}$)", async (request, reply) => {
    const id = Number((request.params as { id: string }).id);
    const parsed = updateSchema.safeParse(request.body);
    if (!parsed.success) return reply.status(400).send({ error: z.flattenError(parsed.error) });

    const [updated] = await db
      .update(mappingProfiles)
      .set({ ...parsed.data, updatedAt: new Date() })
      .where(eq(mappingProfiles.id, id))
      .returning();
    if (!updated) return reply.status(404).send({ error: "not found" });
    return updated;
  });

  app.delete("/api/mapping-profiles/:id(^\\d{1,9}$)", async (request, reply) => {
    const id = Number((request.params as { id: string }).id);
    const deleted = await db.delete(mappingProfiles).where(eq(mappingProfiles.id, id)).returning();
    if (deleted.length === 0) return reply.status(404).send({ error: "not found" });
    return { deleted: id };
  });

  app.post("/api/mapping-profiles/:id(^\\d{1,9}$)/apply", async (request, reply) => {
    const id = Number((request.params as { id: string }).id);
    const parsed = applySchema.safeParse(request.body);
    if (!parsed.success) return reply.status(400).send({ error: z.flattenError(parsed.error) });

    const [profile] = await db.select().from(mappingProfiles).where(eq(mappingProfiles.id, id));
    if (!profile) return reply.status(404).send({ error: "not found" });

    const result = await deps.callTool<{
      format?: string;
      content?: string;
      encoding?: "base64";
      cii_xml?: string;
      notes?: string[];
      validation?: { level: string; code: string; message: string }[];
      error?: string;
    }>("apply_mapping_profile", {
      content: parsed.data.content,
      field_mappings: profile.fieldMappings,
      from_format: profile.fromFormat,
      to_format: profile.toFormat,
    });

    await audit(deps, {
      tool: "apply_mapping_profile",
      format: profile.toFormat,
      summary: result.error
        ? `mapping "${profile.name}" failed`
        : `applied mapping "${profile.name}"`,
    });

    return result;
  });
}
