const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "http://127.0.0.1:8788";

export type EdiFormat = "edifact" | "x12" | "ubl" | "ubl-tr" | "cii" | "zugferd";

export interface GenerateResponse {
  format: EdiFormat;
  content: string;
  encoding?: "base64";
  cii_xml?: string;
}

export interface ParseResponse {
  format: EdiFormat;
  segments?: { tag: string; description: string; elements: string[][] }[];
  elements?: { path: string; text: string }[];
  error?: string;
}

export interface Citation {
  finding: string; // code of the error it belongs to
  doc_id: string;
  section: string;
  sha256: string;
  score: number;
}

export interface ValidateResponse {
  format: EdiFormat;
  verdict?: "valid" | "invalid";
  findings?: { level: string; code: string; message: string }[];
  citations?: Citation[];
  error?: string;
}

async function send(path: string, init?: RequestInit): Promise<Response> {
  const res = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: {
      Authorization: `Bearer ${import.meta.env.VITE_API_TOKEN}`,
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...init?.headers,
    },
  });
  if (!res.ok) {
    const detail = await res.text();
    throw new Error(`${path} failed (${res.status}): ${detail}`);
  }
  return res;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  return (await send(path, init)).json() as Promise<T>;
}

function postJson<T>(path: string, body: unknown): Promise<T> {
  return request(path, { method: "POST", body: JSON.stringify(body) });
}

export function generateInvoice(params: {
  format: EdiFormat;
  numLines: number;
  seed?: number;
}): Promise<GenerateResponse> {
  return postJson("/api/generate", params);
}

export function parseInvoice(params: { content: string; format: EdiFormat }): Promise<ParseResponse> {
  return postJson("/api/parse", params);
}

export function validateInvoice(params: { content: string; format: EdiFormat }): Promise<ValidateResponse> {
  return postJson("/api/validate", params);
}

// --- Mapping tool ---
//
// Any format can be a mapping's source or target. Source fields are
// addressed by {parent_tag, tag, occurrence}, not raw document position, so
// a mapping keeps working on documents where line counts differ. Line-item
// fields are a *template*: one relative address, applied to every line-item
// group found on whatever document the mapping gets applied to.

export type MappingFormat = EdiFormat;

// One address shape for every source format — see
// services/mcp-server/src/mcp_server/ir.py. For EDIFACT, parent_tag is
// the segment tag and tag is a synthesized "e<i>.c<j>" position label;
// for UBL/CII, both are real XML element names.
export interface SourceField {
  parent_tag: string;
  tag: string;
  occurrence: number;
  label: string;
  value: string;
}

export type FieldRef = {
  parent_tag: string;
  tag: string;
  occurrence: number;
};

export type FieldSource = { kind: "field"; ref: FieldRef } | { kind: "constant"; value: string };

export interface FieldMapping {
  target_field: string;
  source: FieldSource;
}

export interface TargetFieldDef {
  field: string;
  label: string;
  group: string;
}

export interface LineSubfieldDef {
  subfield: string;
  label: string;
}

export interface MappingProfile {
  id: number;
  name: string;
  fromFormat: MappingFormat;
  toFormat: MappingFormat;
  fieldMappings: FieldMapping[];
  createdAt: string;
  updatedAt: string;
}

export interface ApplyMappingResult {
  format?: MappingFormat;
  content?: string;
  encoding?: "base64";
  cii_xml?: string;
  notes?: string[];
  validation?: { level: string; code: string; message: string }[];
  error?: string;
}

export function fetchSourceFields(
  content: string,
  format: MappingFormat,
): Promise<{ header: SourceField[]; lineTemplate: SourceField[]; lineCount: number }> {
  return postJson("/api/mapping-fields/source", { content, format });
}

export function fetchTargetFields(): Promise<{ header: TargetFieldDef[]; lineSubfields: LineSubfieldDef[] }> {
  return request("/api/mapping-fields/target");
}

export function listMappingProfiles(): Promise<MappingProfile[]> {
  return request("/api/mapping-profiles");
}

export function createMappingProfile(params: {
  name: string;
  fromFormat: MappingFormat;
  toFormat: MappingFormat;
  fieldMappings: FieldMapping[];
}): Promise<MappingProfile> {
  return postJson("/api/mapping-profiles", params);
}

export function deleteMappingProfile(id: number): Promise<{ deleted: number }> {
  return request(`/api/mapping-profiles/${id}`, { method: "DELETE" });
}

export function applyMappingProfile(id: number, content: string): Promise<ApplyMappingResult> {
  return postJson(`/api/mapping-profiles/${id}/apply`, { content });
}

// --- Create tool ---
//
// Build a document directly from field values, with no source document
// to map from (that's the Mapping tab's job) — see build_document in
// services/mcp-server/src/mcp_server/server.py. Uses the same canonical
// header/line field vocabulary as the Mapping tab's target fields.

export interface BuildDocumentResult {
  format?: MappingFormat;
  content?: string;
  encoding?: "base64";
  cii_xml?: string;
  notes?: string[];
  validation?: { level: string; code: string; message: string }[];
  error?: string;
}

export function buildDocument(params: {
  header: Record<string, string>;
  lines: Record<string, string>[];
  toFormat: MappingFormat;
}): Promise<BuildDocumentResult> {
  return postJson("/api/documents", params);
}

// --- History ---

export interface HistoryEntry {
  id: number;
  tool: string;
  format: string;
  verdict: "valid" | "invalid" | null;
  summary: string;
  createdAt: string;
}

export interface HistoryCount {
  tool: string;
  verdict: "valid" | "invalid" | null;
  count: number;
}

export function fetchHistory(params: {
  tool?: string;
  format?: string;
  verdict?: string;
  before?: number;
}): Promise<{ entries: HistoryEntry[]; total: number; hasMore: boolean }> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value) query.set(key, String(value));
  }
  return request(`/api/history?${query}`);
}

export function fetchHistorySummary(): Promise<{ counts: HistoryCount[] }> {
  return request("/api/history/summary");
}

// --- Assistant ---

export interface AssistantModel {
  id: string;
  name: string;
  description: string;
}

export interface ChatDocument {
  id: string;
  name: string;
  content: string;
  base64: boolean;
}

/** What the service adds to a piece of the answer, see services/router/src/router/chat_api.py. */
export interface ChatDetails {
  agent?: { id: string; name: string };
  tool?: string;
  result?: Record<string, unknown> | null;
  document?: ChatDocument;
  error?: string;
}

export type ChatPart =
  | { type: "text"; text: string }
  | { type: "file"; file: { filename: string; file_data: string } };

export interface ChatRequestMessage {
  role: "user" | "assistant";
  content: string | ChatPart[];
}

export async function fetchAssistantModels(): Promise<AssistantModel[]> {
  return (await request<{ data: AssistantModel[] }>("/api/assistant/models")).data;
}

/** Streams one answer. The service keeps nothing, so `messages` is the whole conversation. */
export async function streamChat(
  model: string,
  messages: ChatRequestMessage[],
  onPiece: (text: string, details?: ChatDetails) => void,
  signal: AbortSignal,
): Promise<void> {
  const res = await send("/api/assistant/chat", {
    method: "POST",
    body: JSON.stringify({ model, messages }),
    signal,
  });
  const reader = res.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) throw new Error("the answer was cut off");
    buffer += value;
    const events = buffer.split("\n\n");
    buffer = events.pop() ?? "";
    for (const event of events) {
      const data = event.replace(/^data: /, "");
      if (data === "[DONE]") return;
      const chunk = JSON.parse(data);
      onPiece(chunk.choices[0].delta.content ?? "", chunk.assistant);
    }
  }
}

export async function checkHealth(): Promise<boolean> {
  try {
    const res = await fetch(`${API_BASE_URL}/health`);
    return res.ok;
  } catch {
    return false;
  }
}
