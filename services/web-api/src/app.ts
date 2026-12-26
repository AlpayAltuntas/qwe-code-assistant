import { timingSafeEqual } from "node:crypto";

import cors from "@fastify/cors";
import rateLimit from "@fastify/rate-limit";
import Fastify, { type FastifyInstance, type FastifyServerOptions } from "fastify";

import type { Deps } from "./deps.js";
import { registerAssistantRoutes } from "./routes/assistant.js";
import { registerDocumentsRoute } from "./routes/documents.js";
import { registerGenerateRoute } from "./routes/generate.js";
import { registerHistoryRoute } from "./routes/history.js";
import { registerMappingFieldsRoute } from "./routes/mappingFields.js";
import { registerMappingProfilesRoutes } from "./routes/mappingProfiles.js";
import { registerParseRoute } from "./routes/parse.js";
import { registerValidateRoute } from "./routes/validate.js";

export interface AppOptions {
  token: string;
  corsOrigin: string;
  /** Requests per minute. Each tool call starts a Python process. */
  rateLimitMax?: number;
  logger?: FastifyServerOptions["logger"];
}

const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost"]);
const MAX_BODY_BYTES = 1024 * 1024; // the MCP server caps content at 512 KB itself

function sameSecret(presented: string | undefined, expected: string): boolean {
  const a = Buffer.from(presented ?? "");
  const b = Buffer.from(expected);
  return a.length === b.length && timingSafeEqual(a, b);
}

/** Browsers treat "localhost" and "127.0.0.1" as different origins even
 * though they're the same machine, so both spellings are allowed. */
function allowedOrigins(origin: string): string[] {
  const url = new URL(origin);
  if (!LOOPBACK_HOSTS.has(url.hostname)) return [origin];
  return [...LOOPBACK_HOSTS].map((host) => `${url.protocol}//${host}${url.port ? `:${url.port}` : ""}`);
}

export async function buildApp(deps: Deps, options: AppOptions): Promise<FastifyInstance> {
  const app = Fastify({ logger: options.logger ?? false, bodyLimit: MAX_BODY_BYTES });

  // DNS rebinding (docs/threat-model.md S3): a hostile page can point its own
  // domain at 127.0.0.1, but the browser still sends that domain as Host.
  app.addHook("onRequest", async (request, reply) => {
    if (!LOOPBACK_HOSTS.has(request.hostname)) return reply.status(403).send({ error: "forbidden host" });
  });

  // No wildcard — S3 (localhost drive-by from another tab). @fastify/cors
  // allows only GET/HEAD/POST by default; the mapping routes also need these.
  await app.register(cors, {
    origin: allowedOrigins(options.corsOrigin),
    methods: ["GET", "HEAD", "POST", "PUT", "DELETE"],
  });
  await app.register(rateLimit, { max: options.rateLimitMax ?? 120, timeWindow: "1 minute" });

  app.get("/health", { config: { rateLimit: false } }, async () => ({ status: "ok" }));

  await app.register(async (api) => {
    api.addHook("onRequest", async (request, reply) => {
      const presented = request.headers.authorization?.replace(/^Bearer /, "");
      if (!sameSecret(presented, options.token)) {
        return reply.status(401).send({ error: "invalid or missing token" });
      }
    });
    registerGenerateRoute(api, deps);
    registerParseRoute(api, deps);
    registerValidateRoute(api, deps);
    registerMappingFieldsRoute(api, deps);
    registerMappingProfilesRoutes(api, deps);
    registerDocumentsRoute(api, deps);
    registerHistoryRoute(api, deps);
    registerAssistantRoutes(api, deps);
  });

  return app;
}
