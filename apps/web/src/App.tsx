import { useEffect, useState } from "react";
import { checkHealth } from "./api";
import { AppShell, type Tab } from "./components/AppShell";
import { PageHeader } from "./components/PageHeader";
import { ChatTab } from "./components/ChatTab";
import { CreateTab } from "./components/CreateTab";
import { GenerateTab } from "./components/GenerateTab";
import { HistoryTab } from "./components/HistoryTab";
import { InspectTab } from "./components/InspectTab";
import { MappingTab } from "./components/MappingTab";
import "./App.css";

const PAGE_COPY: Record<Exclude<Tab, "chat">, { title: string; description: string }> = {
  generate: {
    title: "Generate",
    description:
      "Create a synthetic, entirely fictional test invoice — never derived from real customer data.",
  },
  inspect: {
    title: "Inspect & Validate",
    description:
      "Paste or upload a message to see it explained segment-by-segment and validated against real spec rules.",
  },
  mapping: {
    title: "Mapping",
    description:
      "Build a reusable field mapping from a sample document, then apply it to others — from any supported format to any other.",
  },
  create: {
    title: "Create",
    description:
      "Build a document by entering field values directly — no source document required.",
  },
  history: {
    title: "History",
    description: "What was generated, checked and converted, and with what result. Document content is never stored.",
  },
};

function App() {
  const [tab, setTab] = useState<Tab>("chat");
  const [apiConnected, setApiConnected] = useState<boolean | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function poll() {
      const ok = await checkHealth();
      if (!cancelled) setApiConnected(ok);
    }
    poll();
    const interval = setInterval(poll, 15000);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, []);

  return (
    <AppShell activeTab={tab} onTabChange={setTab} apiConnected={apiConnected}>
      {/* Only hidden, so that the conversation survives a look at another page. */}
      <div hidden={tab !== "chat"}>
        <ChatTab />
      </div>
      {tab !== "chat" && (
        <div className="page">
          <PageHeader title={PAGE_COPY[tab].title} description={PAGE_COPY[tab].description} />
          {tab === "generate" && <GenerateTab />}
          {tab === "inspect" && <InspectTab />}
          {tab === "mapping" && <MappingTab />}
          {tab === "create" && <CreateTab />}
          {tab === "history" && <HistoryTab />}
        </div>
      )}
    </AppShell>
  );
}

export default App;
