import { BookOpen, Download, Wrench } from "lucide-react";
import type { ReactNode } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import type { ChatDetails, ChatDocument } from "../api";
import { downloadFile } from "../files";
import type { ChatMessage } from "./ChatTab";
import { Alert, Badge, Button, CodeBlock, Spinner } from "./ui";

const MARKDOWN: Components = {
  pre: ({ children }) => <>{children}</>,
  code: ({ className, children }) => {
    const text = String(children);
    // Inline code has neither a language nor a line break.
    if (!className && !text.includes("\n")) return <code>{children}</code>;
    return <CodeBlock content={text.replace(/\n$/, "")} label={className?.replace("language-", "")} />;
  },
  a: ({ href, children }) => <a href={href} target="_blank" rel="noreferrer">{children}</a>,
  // An image address could carry text of the chat to another server.
  img: ({ alt }) => <>{alt}</>,
};

function fileName(document: ChatDocument): string {
  if (document.base64) return `${document.id}.pdf`;
  return `${document.id}.${document.content.trimStart().startsWith("<") ? "xml" : "txt"}`;
}

interface Finding {
  level: string;
  code: string;
  message: string;
}

/** Shows a tool's result by what is in it, so it works for the tools of any agent. */
function ToolResult({ details }: { details: ChatDetails }) {
  const { tool, document } = details;
  const result = details.result ?? {};
  const parts: ReactNode[] = [];

  if (typeof result.error === "string") {
    parts.push(<Alert key="error" variant="warning">{result.error}</Alert>);
  }
  if (typeof result.verdict === "string") {
    const findings = Array.isArray(result.findings) ? (result.findings as Finding[]) : [];
    parts.push(
      <div key="verdict" className="chat-verdict">
        <Badge icon variant={result.verdict === "valid" ? "success" : "danger"}>
          {`${result.verdict}${typeof result.format === "string" ? ` · ${result.format}` : ""}`}
        </Badge>
        <span className="chat-note">decided by the validator, not the model</span>
        <ul>
          {findings.map((f, i) => (
            <li key={i} className={`chat-finding-${f.level}`}><code>{f.code}</code> {f.message}</li>
          ))}
        </ul>
      </div>,
    );
  }
  for (const [key, title] of [["not_carried_over", "Not carried over"], ["notes", "Notes"]]) {
    const items = result[key];
    if (Array.isArray(items) && items.length > 0) {
      parts.push(
        <Alert key={key} variant={key === "notes" ? "info" : "warning"}>{`${title}: ${items.join(", ")}`}</Alert>,
      );
    }
  }
  if (document) {
    parts.push(
      <div key="document" className="chat-document">
        {!document.base64 && <CodeBlock content={document.content} label={fileName(document)} maxHeight={320} />}
        <Button
          size="sm"
          icon={<Download size={14} />}
          onClick={() => downloadFile(fileName(document), document.content, document.base64)}
        >
          {`Download ${fileName(document)}`}
        </Button>
      </div>,
    );
  }
  if (Array.isArray(result.sources) && result.sources.length > 0) {
    parts.push(
      <div key="sources" className="chat-note"><BookOpen size={13} /> Looked up: {result.sources.join(", ")}</div>,
    );
  }
  if (parts.length === 0) {
    parts.push(<div key="tool" className="chat-note"><Wrench size={13} /> Used {tool?.replaceAll("_", " ")}</div>);
  }
  return <>{parts}</>;
}

export function ChatAnswer({ message, running }: { message: Extract<ChatMessage, { role: "assistant" }>; running: boolean }) {
  return (
    <div className="chat-answer">
      {message.agent && <div className="chat-agent">{message.agent}</div>}
      {message.blocks.map((block, i) =>
        block.kind === "tool" ? (
          <ToolResult key={i} details={block.details} />
        ) : (
          <div key={i} className="chat-text">
            <Markdown remarkPlugins={[remarkGfm]} components={MARKDOWN}>{block.text}</Markdown>
          </div>
        ),
      )}
      {running && message.blocks.at(-1)?.kind !== "text" && <Spinner label="Thinking…" />}
      {message.error && <Alert variant="warning">{message.error}</Alert>}
    </div>
  );
}
