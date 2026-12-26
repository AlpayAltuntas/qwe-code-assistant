import { Readable } from "node:stream";
import type { ReadableStream } from "node:stream/web";

import type { FastifyInstance } from "fastify";
import { z } from "zod";

import type { Deps } from "../deps.js";

const MAX_CHAT_BYTES = 6 * 1024 * 1024; // the whole conversation, with its documents

// The assistant service checks the messages themselves.
const bodySchema = z.object({
  model: z.string().max(100),
  messages: z.array(z.unknown()).min(1),
});

const UNAVAILABLE = { error: "the assistant service isn't running (start it with scripts/dev-up.sh)" };

/** Passes chats through to the assistant service, so the browser needs only
 * this API's token. Nothing of a chat is stored or logged here. */
export function registerAssistantRoutes(app: FastifyInstance, deps: Deps) {
  app.get("/api/assistant/models", async (_request, reply) => {
    try {
      const response = await deps.callAssistant("/v1/models");
      return reply.status(response.status).send(await response.json());
    } catch {
      return reply.status(502).send(UNAVAILABLE);
    }
  });

  app.post("/api/assistant/chat", { bodyLimit: MAX_CHAT_BYTES }, async (request, reply) => {
    const parsed = bodySchema.safeParse(request.body);
    if (!parsed.success) return reply.status(400).send({ error: z.flattenError(parsed.error) });

    // Closing the page or pressing stop also stops the model.
    const abort = new AbortController();
    reply.raw.on("close", () => abort.abort());

    let response: Response;
    try {
      response = await deps.callAssistant("/v1/chat/completions", {
        method: "POST",
        body: JSON.stringify({ ...parsed.data, stream: true }),
        signal: abort.signal,
      });
    } catch {
      return reply.status(502).send(UNAVAILABLE);
    }
    if (!response.ok || !response.body) {
      return reply.status(response.status).send({ error: await response.text() });
    }
    return reply
      .header("content-type", "text/event-stream; charset=utf-8")
      .header("cache-control", "no-store")
      .send(Readable.fromWeb(response.body as ReadableStream));
  });
}
