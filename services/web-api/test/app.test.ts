import assert from "node:assert/strict";
import { mkdtempSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, beforeEach, describe, it } from "node:test";

import { PGlite } from "@electric-sql/pglite";
import { drizzle } from "drizzle-orm/pglite";
import { migrate } from "drizzle-orm/pglite/migrator";
import type { FastifyInstance, InjectOptions } from "fastify";

import { buildApp } from "../src/app.js";
import * as schema from "../src/db/schema.js";
import type { Deps } from "../src/deps.js";
import { ensureToken } from "../src/token.js";

const TOKEN = "test-token";
const ORIGIN = "http://127.0.0.1:5173";

const pg = new PGlite(); // real Postgres, in memory
const db = drizzle(pg, { schema });
let toolCalls: { name: string; args: Record<string, unknown> }[] = [];
let toolResult: unknown = {};
let assistantCalls: { path: string; init: RequestInit | undefined }[] = [];
let assistantReply: () => Response = () => new Response();
const deps: Deps = {
  db,
  callTool: async <T>(name: string, args: Record<string, unknown>) => {
    toolCalls.push({ name, args });
    return toolResult as T;
  },
  callAssistant: async (path, init) => {
    assistantCalls.push({ path, init });
    return assistantReply();
  },
};
let app: FastifyInstance;

function call(method: "GET" | "POST" | "PUT" | "DELETE", url: string, payload?: object, headers = {}) {
  const options: InjectOptions = {
    method,
    url,
    headers: { host: "127.0.0.1:8788", authorization: `Bearer ${TOKEN}`, ...headers },
  };
  if (payload) options.payload = payload;
  return app.inject(options);
}

before(async () => {
  await migrate(db, { migrationsFolder: "./drizzle" });
  app = await buildApp(deps, { token: TOKEN, corsOrigin: ORIGIN, rateLimitMax: 10_000 });
});
beforeEach(async () => {
  toolCalls = [];
  assistantCalls = [];
  toolResult = {};
  await pg.exec("TRUNCATE tool_invocations, mapping_profiles");
});
after(async () => {
  await app.close();
  await pg.close();
});

describe("security", () => {
  it("requires the token on every API route, but not for health", async () => {
    for (const [method, url] of [
      ["POST", "/api/generate"],
      ["POST", "/api/parse"],
      ["POST", "/api/validate"],
      ["POST", "/api/documents"],
      ["POST", "/api/mapping-fields/source"],
      ["GET", "/api/mapping-fields/target"],
      ["GET", "/api/mapping-profiles"],
      ["DELETE", "/api/mapping-profiles/1"],
      ["GET", "/api/history"],
      ["GET", "/api/history/summary"],
      ["GET", "/api/assistant/models"],
      ["POST", "/api/assistant/chat"],
    ] as const) {
      assert.equal((await call(method, url, undefined, { authorization: "Bearer wrong" })).statusCode, 401, url);
    }
    assert.equal(toolCalls.length, 0);
    assert.equal((await call("GET", "/health", undefined, { authorization: "" })).statusCode, 200);
  });

  it("rejects foreign Host headers (DNS rebinding)", async () => {
    assert.equal((await call("GET", "/api/history", undefined, { host: "evil.example:8788" })).statusCode, 403);
    assert.equal((await call("GET", "/api/history", undefined, { host: "localhost:8788" })).statusCode, 200);
  });

  it("only allows the web app's origin", async () => {
    const allowed = async (origin: string) =>
      (await call("GET", "/health", undefined, { origin })).headers["access-control-allow-origin"];
    assert.equal(await allowed(ORIGIN), ORIGIN);
    assert.equal(await allowed("http://localhost:5173"), "http://localhost:5173");
    assert.equal(await allowed("https://evil.example"), undefined);
  });

  it("limits the request rate and body size", async () => {
    const limited = await buildApp(deps, { token: TOKEN, corsOrigin: ORIGIN, rateLimitMax: 1 });
    const headers = { host: "localhost", authorization: `Bearer ${TOKEN}` };
    assert.equal((await limited.inject({ url: "/api/history", headers })).statusCode, 200);
    assert.equal((await limited.inject({ url: "/api/history", headers })).statusCode, 429);
    await limited.close();
    const large = await call("POST", "/api/parse", { format: "ubl", content: "x".repeat(1024 * 1024) });
    assert.equal(large.statusCode, 413);
  });

  it("creates a private token once", () => {
    const path = join(mkdtempSync(join(tmpdir(), "api-token-")), "token");
    const token = ensureToken(path);
    assert.ok(token.length >= 40);
    assert.equal(ensureToken(path), token);
    assert.equal(statSync(path).mode & 0o777, 0o600);
  });
});

describe("tool routes", () => {
  it("passes requests on and records them", async () => {
    toolResult = { format: "x12", verdict: "invalid", findings: [{}], citations: [] };
    const response = await call("POST", "/api/validate", { format: "x12", content: "ISA" });
    assert.deepEqual(response.json(), toolResult);
    assert.deepEqual(toolCalls, [{ name: "validate_with_citation", args: { format: "x12", content: "ISA" } }]);
    const [entry] = (await call("GET", "/api/history")).json().entries;
    assert.equal(entry.verdict, "invalid");
    assert.equal(entry.summary, "1 finding(s), 0 citation(s)");
  });

  it("rejects unknown formats before calling a tool", async () => {
    assert.equal((await call("POST", "/api/parse", { format: "docx", content: "x" })).statusCode, 400);
    assert.equal((await call("POST", "/api/generate", { format: "ubl", numLines: 99 })).statusCode, 400);
    assert.equal(toolCalls.length, 0);
  });

  it("never stores document content, not even through error messages", async () => {
    toolResult = { error: "bad value SECRET-IBAN" };
    await call("POST", "/api/parse", { format: "ubl", content: "SECRET-IBAN" });
    await call("POST", "/api/validate", { format: "ubl", content: "SECRET-IBAN" });
    await call("POST", "/api/documents", { header: { payment_id: "SECRET-IBAN" }, lines: [], toFormat: "ubl" });
    const { rows } = await pg.query("SELECT * FROM tool_invocations");
    assert.equal(rows.length, 3);
    assert.ok(!JSON.stringify(rows).includes("SECRET"));
  });
});

describe("mapping profiles", () => {
  const profile = {
    name: "Supplier A",
    fromFormat: "edifact",
    toFormat: "ubl-tr",
    fieldMappings: [{ target_field: "currency", source: { kind: "constant", value: "TRY" } }],
  };

  it("can be created, renamed, applied and deleted", async () => {
    const created = await call("POST", "/api/mapping-profiles", profile);
    assert.equal(created.statusCode, 201);
    const url = `/api/mapping-profiles/${created.json().id}`;
    assert.equal((await call("PUT", url, { name: "Supplier B" })).json().name, "Supplier B");

    toolResult = { format: "ubl-tr", content: "<x/>" };
    assert.deepEqual((await call("POST", `${url}/apply`, { content: "UNH" })).json(), toolResult);
    assert.deepEqual(toolCalls[0], {
      name: "apply_mapping_profile",
      args: { content: "UNH", field_mappings: profile.fieldMappings, from_format: "edifact", to_format: "ubl-tr" },
    });

    assert.equal((await call("DELETE", url)).statusCode, 200);
    assert.equal((await call("GET", url)).statusCode, 404);
  });

  it("rejects malformed mappings and ids", async () => {
    const bad = { ...profile, fieldMappings: [{ target_field: "x", source: { kind: "script" } }] };
    assert.equal((await call("POST", "/api/mapping-profiles", bad)).statusCode, 400);
    assert.equal((await call("GET", "/api/mapping-profiles/abc")).statusCode, 404);
  });
});

describe("history", () => {
  beforeEach(async () => {
    await db.insert(schema.toolInvocations).values(
      Array.from({ length: 5 }, (_, i) => ({
        tool: i % 2 ? "parse_edi" : "validate_with_citation",
        format: "ubl",
        verdict: i % 2 ? null : "valid",
        summary: `entry ${i}`,
      })),
    );
  });

  it("pages newest first", async () => {
    const first = (await call("GET", "/api/history?limit=3")).json();
    assert.deepEqual(first.entries.map((e: { summary: string }) => e.summary), ["entry 4", "entry 3", "entry 2"]);
    assert.deepEqual([first.total, first.hasMore], [5, true]);
    const next = (await call("GET", `/api/history?limit=3&before=${first.entries[2].id}`)).json();
    assert.deepEqual(next.entries.map((e: { summary: string }) => e.summary), ["entry 1", "entry 0"]);
    assert.equal(next.hasMore, false);
  });

  it("filters and summarises", async () => {
    assert.equal((await call("GET", "/api/history?tool=parse_edi")).json().total, 2);
    assert.equal((await call("GET", "/api/history?verdict=valid")).json().total, 3);
    assert.equal((await call("GET", "/api/history?verdict=maybe")).statusCode, 400);
    const { counts } = (await call("GET", "/api/history/summary")).json();
    assert.equal(counts.length, 2);
  });
});

describe("assistant", () => {
  const chat = { model: "assistant", messages: [{ role: "user", content: "SECRET" }] };

  it("streams the answer through and stores nothing", async () => {
    assistantReply = () => new Response('data: {"a":1}\n\ndata: [DONE]\n\n');
    const res = await call("POST", "/api/assistant/chat", chat, { origin: ORIGIN });
    assert.equal(res.body, 'data: {"a":1}\n\ndata: [DONE]\n\n');
    assert.match(String(res.headers["content-type"]), /event-stream/);
    assert.equal(res.headers["access-control-allow-origin"], ORIGIN);
    assert.equal(assistantCalls[0]?.path, "/v1/chat/completions");
    assert.deepEqual(JSON.parse(String(assistantCalls[0]?.init?.body)), { ...chat, stream: true });
    assert.equal((await pg.query("SELECT * FROM tool_invocations")).rows.length, 0);
  });

  it("accepts documents larger than the other routes do, up to a limit", async () => {
    assistantReply = () => new Response("ok");
    const sized = (mb: number) => ({ ...chat, messages: ["x".repeat(mb * 1024 * 1024)] });
    assert.equal((await call("POST", "/api/assistant/chat", sized(3))).statusCode, 200);
    assert.equal((await call("POST", "/api/assistant/chat", sized(7))).statusCode, 413);
  });

  it("reports problems", async () => {
    assert.equal((await call("POST", "/api/assistant/chat", { messages: [] })).statusCode, 400);
    assistantReply = () => new Response("no such model", { status: 404 });
    assert.equal((await call("POST", "/api/assistant/chat", chat)).statusCode, 404);
    assistantReply = () => {
      throw new TypeError("fetch failed");
    };
    for (const res of [await call("POST", "/api/assistant/chat", chat), await call("GET", "/api/assistant/models")]) {
      assert.equal(res.statusCode, 502);
      assert.match(res.json().error, /isn't running/);
    }
  });
});
