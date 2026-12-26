import { FileText, MessageSquare, Paperclip, Plus, Send, Square, X } from "lucide-react";
import { type DragEvent, type KeyboardEvent, useEffect, useRef, useState } from "react";
import {
  type AssistantModel,
  type ChatDetails,
  type ChatPart,
  type ChatRequestMessage,
  fetchAssistantModels,
  streamChat,
} from "../api";
import { fileToBase64 } from "../files";
import { ChatAnswer } from "./ChatAnswer";
import { Alert, Button, EmptyState } from "./ui";

export interface Attachment {
  name: string;
  content: string;
  base64: boolean;
}

/** A stretch of the model's text, or what a tool returned. */
export type Block = { kind: "text"; text: string } | { kind: "tool"; text: string; details: ChatDetails };

export type ChatMessage =
  | { role: "user"; text: string; files: Attachment[] }
  | { role: "assistant"; agent?: string; blocks: Block[]; error?: string };

const AUTOMATIC = "assistant";
const MAX_FILE_BYTES = 512 * 1024; // the EDI tools accept no more

const EXAMPLES = [
  "Create a UBL test invoice with two lines and check it",
  "Which fields are mandatory in an e-invoice under EN 16931?",
  "Write a Python function that removes duplicates from a list",
];

function filePart(file: Attachment): ChatPart {
  const data = file.base64 ? `data:application/octet-stream;base64,${file.content}` : file.content;
  return { type: "file", file: { filename: file.name, file_data: data } };
}

function toRequest(message: ChatMessage): ChatRequestMessage {
  if (message.role === "user") {
    return { role: "user", content: [{ type: "text", text: message.text }, ...message.files.map(filePart)] };
  }
  // Created text documents are part of the text already; PDFs go along as files.
  const pdfs = message.blocks.flatMap((b) => (b.kind === "tool" && b.details.document?.base64 ? [b.details.document] : []));
  const text = message.blocks.map((b) => b.text).join("");
  return { role: "assistant", content: [{ type: "text", text }, ...pdfs.map(filePart)] };
}

function addPiece(message: ChatMessage, text: string, details?: ChatDetails): ChatMessage {
  if (message.role !== "assistant") return message;
  if (details?.error) return { ...message, error: details.error };
  if (details?.agent) return { ...message, agent: details.agent.name };
  if (details?.tool) return { ...message, blocks: [...message.blocks, { kind: "tool", text, details }] };
  if (!text) return message;
  const last = message.blocks.at(-1);
  if (last?.kind !== "text") return { ...message, blocks: [...message.blocks, { kind: "text", text }] };
  return { ...message, blocks: [...message.blocks.slice(0, -1), { kind: "text", text: last.text + text }] };
}

export function ChatTab() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [files, setFiles] = useState<Attachment[]>([]);
  const [models, setModels] = useState<AssistantModel[]>([]);
  const [model, setModel] = useState(AUTOMATIC);
  const [running, setRunning] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const abort = useRef<AbortController | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const follow = useRef(true); // scroll along, unless the user scrolled up

  useEffect(() => {
    fetchAssistantModels()
      .then(setModels)
      .catch(() => setNotice("The assistant service can't be reached. Start it with scripts/dev-up.sh and reload."));
    const onScroll = () => {
      follow.current = window.innerHeight + window.scrollY >= document.body.scrollHeight - 80;
    };
    window.addEventListener("scroll", onScroll);
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  useEffect(() => {
    if (follow.current && messages.length > 0) window.scrollTo(0, document.body.scrollHeight);
  }, [messages]);

  function updateLast(change: (message: ChatMessage) => ChatMessage) {
    setMessages((all) => [...all.slice(0, -1), change(all[all.length - 1])]);
  }

  async function handleSend() {
    const text = draft.trim();
    if (running || (!text && files.length === 0)) return;
    const conversation: ChatMessage[] = [...messages, { role: "user", text, files }];
    setMessages([...conversation, { role: "assistant", blocks: [] }]);
    setDraft("");
    setFiles([]);
    setNotice(null);
    setRunning(true);
    follow.current = true;
    const controller = new AbortController();
    abort.current = controller;
    try {
      const history = conversation.filter((m) => m.role === "user" || m.blocks.length > 0).map(toRequest);
      await streamChat(model, history, (piece, details) => updateLast((m) => addPiece(m, piece, details)), controller.signal);
    } catch (err) {
      const error = controller.signal.aborted ? "Stopped." : err instanceof Error ? err.message : String(err);
      updateLast((m) => (m.role === "assistant" ? { ...m, error } : m));
    } finally {
      setRunning(false);
      input.current?.focus();
    }
  }

  async function addFiles(list: FileList | null) {
    setNotice(null);
    for (const file of list ?? []) {
      if (file.size > MAX_FILE_BYTES) {
        setNotice(`${file.name} is too large (at most 512 KB).`);
        continue;
      }
      const base64 = file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf");
      const content = base64 ? await fileToBase64(file) : await file.text();
      if (!base64 && content.includes("\0")) {
        setNotice(`${file.name} can't be read. Only text files and PDFs can be attached.`);
        continue;
      }
      setFiles((all) => [...all, { name: file.name, content, base64 }]);
    }
  }

  function handleDrop(e: DragEvent) {
    e.preventDefault();
    addFiles(e.dataTransfer.files);
  }

  function handleKeyDown(e: KeyboardEvent) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      handleSend();
    }
  }

  return (
    <div className="chat" onDragOver={(e) => e.preventDefault()} onDrop={handleDrop}>
      <div className="chat-messages" aria-live="polite">
        {messages.length === 0 && (
          <EmptyState
            icon={<MessageSquare size={20} />}
            title="Ask anything"
            description="Questions about e-invoices go to the e-invoicing agent, which can check, explain and create them. Everything stays on this computer, and chats aren't saved."
          />
        )}
        {messages.length === 0 && (
          <div className="chat-examples">
            {EXAMPLES.map((example) => (
              <button key={example} type="button" onClick={() => { setDraft(example); input.current?.focus(); }}>
                {example}
              </button>
            ))}
          </div>
        )}
        {messages.map((message, i) =>
          message.role === "user" ? (
            <div key={i} className="chat-user">
              {message.text}
              {message.files.length > 0 && (
                <div>
                  {message.files.map((f, n) => (
                    <span key={n} className="chat-file"><FileText size={13} /> {f.name}</span>
                  ))}
                </div>
              )}
            </div>
          ) : (
            <ChatAnswer key={i} message={message} running={running && i === messages.length - 1} />
          ),
        )}
      </div>

      <div className="chat-composer">
        {notice && <Alert variant="warning">{notice}</Alert>}
        <div className="chat-box">
          {files.length > 0 && (
            <div className="chat-files">
              {files.map((f, n) => (
                <span key={n} className="chat-file">
                  <FileText size={13} /> {f.name}
                  <button type="button" aria-label={`Remove ${f.name}`} onClick={() => setFiles((all) => all.filter((_, x) => x !== n))}>
                    <X size={12} />
                  </button>
                </span>
              ))}
            </div>
          )}
          <textarea
            ref={input}
            aria-label="Message"
            placeholder="Ask something, or paste or drop an invoice"
            rows={Math.min(8, Math.max(2, draft.split("\n").length))}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={handleKeyDown}
          />
          <div className="chat-actions">
            <input
              ref={fileInput}
              type="file"
              multiple
              hidden
              onChange={(e) => {
                addFiles(e.target.files);
                e.target.value = "";
              }}
            />
            <Button size="sm" variant="ghost" icon={<Paperclip size={14} />} onClick={() => fileInput.current?.click()}>
              Attach
            </Button>
            <select aria-label="Agent" value={model} onChange={(e) => setModel(e.target.value)}>
              {(models.length > 0 ? models : [{ id: AUTOMATIC, name: "Automatic", description: "" }]).map((m) => (
                <option key={m.id} value={m.id} title={m.description}>{m.name}</option>
              ))}
            </select>
            <span className="chat-actions-end">
              {messages.length > 0 && !running && (
                <Button size="sm" variant="ghost" icon={<Plus size={14} />} onClick={() => setMessages([])}>
                  New chat
                </Button>
              )}
              {running ? (
                <Button size="sm" icon={<Square size={12} />} onClick={() => abort.current?.abort()}>Stop</Button>
              ) : (
                <Button size="sm" variant="primary" icon={<Send size={14} />} onClick={handleSend} disabled={!draft.trim() && files.length === 0}>
                  Send
                </Button>
              )}
            </span>
          </div>
        </div>
      </div>
    </div>
  );
}
