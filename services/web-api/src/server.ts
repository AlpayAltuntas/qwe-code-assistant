import { buildApp } from "./app.js";
import { callAssistant } from "./assistant.js";
import { config } from "./config.js";
import { db } from "./db/client.js";
import { callMcpTool } from "./mcp/client.js";
import { ensureToken } from "./token.js";

const app = await buildApp(
  { db, callTool: callMcpTool, callAssistant },
  { token: ensureToken(config.tokenPath), corsOrigin: config.corsOrigin, logger: true },
);

try {
  await app.listen({ host: config.host, port: config.port });
} catch (err) {
  app.log.error(err);
  process.exit(1);
}
