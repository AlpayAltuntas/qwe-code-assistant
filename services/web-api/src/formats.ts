import { z } from "zod";

// Mirrors EdiFormat in services/mcp-server/src/mcp_server/server.py.
export const FORMATS = ["edifact", "x12", "ubl", "ubl-tr", "cii", "zugferd"] as const;
export const formatSchema = z.enum(FORMATS);
