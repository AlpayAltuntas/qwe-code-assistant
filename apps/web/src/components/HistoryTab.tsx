import { History, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { fetchHistory, fetchHistorySummary, type EdiFormat, type HistoryCount, type HistoryEntry } from "../api";
import { FORMAT_LABELS, FORMAT_OPTIONS } from "../formats";
import { Alert, Badge, Button, EmptyState, SelectField } from "./ui";

const TOOL_LABELS: Record<string, string> = {
  generate_synthetic_invoice: "Generate",
  parse_edi: "Parse",
  validate_with_citation: "Validate",
  apply_mapping_profile: "Map",
  build_document: "Create",
};

const TOOL_OPTIONS = [
  { value: "", label: "All actions" },
  ...Object.entries(TOOL_LABELS).map(([value, label]) => ({ value, label })),
];
const FORMAT_FILTER_OPTIONS = [{ value: "", label: "All formats" }, ...FORMAT_OPTIONS];
const VERDICT_OPTIONS = [
  { value: "", label: "Any verdict" },
  { value: "valid", label: "Valid" },
  { value: "invalid", label: "Invalid" },
];

const errorText = (err: unknown) => (err instanceof Error ? err.message : String(err));

export function HistoryTab() {
  const [tool, setTool] = useState("");
  const [format, setFormat] = useState("");
  const [verdict, setVerdict] = useState("");
  const [entries, setEntries] = useState<HistoryEntry[] | null>(null);
  const [total, setTotal] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [counts, setCounts] = useState<HistoryCount[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [refreshes, setRefreshes] = useState(0);

  const load = useCallback(
    (before?: number) => fetchHistory({ tool, format, verdict, before }),
    [tool, format, verdict],
  );

  useEffect(() => {
    let cancelled = false; // a slow answer for old filters must not replace a newer one
    Promise.all([load(), fetchHistorySummary()])
      .then(([page, summary]) => {
        if (cancelled) return;
        setEntries(page.entries);
        setTotal(page.total);
        setHasMore(page.hasMore);
        setCounts(summary.counts);
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) setError(errorText(err));
      });
    return () => {
      cancelled = true;
    };
  }, [load, refreshes]);

  async function loadMore() {
    if (!entries?.length) return;
    setLoading(true);
    try {
      const page = await load(entries[entries.length - 1].id);
      setEntries([...entries, ...page.entries]);
      setHasMore(page.hasMore);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setLoading(false);
    }
  }

  const sum = (matches: (c: HistoryCount) => boolean) =>
    counts.filter(matches).reduce((acc, c) => acc + c.count, 0);
  const stats = [
    { label: "Actions", value: sum(() => true) },
    { label: "Validations", value: sum((c) => c.tool === "validate_with_citation") },
    { label: "Valid", value: sum((c) => c.verdict === "valid") },
    { label: "Invalid", value: sum((c) => c.verdict === "invalid") },
  ];

  return (
    <div>
      <dl className="stat-row">
        {stats.map((s) => (
          <div key={s.label} className="stat">
            <dt>{s.label}</dt>
            <dd>{s.value.toLocaleString()}</dd>
          </div>
        ))}
      </dl>

      <div className="form-row">
        <SelectField label="Action" value={tool} onChange={(e) => setTool(e.target.value)} options={TOOL_OPTIONS} />
        <SelectField
          label="Format"
          value={format}
          onChange={(e) => setFormat(e.target.value)}
          options={FORMAT_FILTER_OPTIONS}
        />
        <SelectField
          label="Verdict"
          value={verdict}
          onChange={(e) => setVerdict(e.target.value)}
          options={VERDICT_OPTIONS}
        />
      </div>

      {error && <Alert variant="danger">{error}</Alert>}

      {entries && entries.length === 0 && !error && (
        <EmptyState
          icon={<History size={28} strokeWidth={1.5} />}
          title={tool || format || verdict ? "Nothing matches these filters" : "No activity yet"}
          description="Every generate, parse, validate, map and create action is listed here. Document content is never stored."
        />
      )}

      {entries && entries.length > 0 && (
        <>
          <div className="result-header">
            <span className="hint history-count">
              Showing {entries.length.toLocaleString()} of {total.toLocaleString()}
            </span>
            <Button size="sm" icon={<RefreshCw size={14} />} onClick={() => setRefreshes((n) => n + 1)}>
              Refresh
            </Button>
          </div>
          <div className="table-scroll">
            <table className="table">
              <thead>
                <tr>
                  <th>Time</th>
                  <th>Action</th>
                  <th>Format</th>
                  <th>Result</th>
                </tr>
              </thead>
              <tbody>
                {entries.map((e) => (
                  <tr key={e.id}>
                    <td className="history-time">{new Date(e.createdAt).toLocaleString()}</td>
                    <td>{TOOL_LABELS[e.tool] ?? e.tool}</td>
                    <td>{FORMAT_LABELS[e.format as EdiFormat] ?? e.format}</td>
                    <td>
                      {e.verdict && (
                        <Badge variant={e.verdict === "valid" ? "success" : "danger"} icon>
                          {e.verdict}
                        </Badge>
                      )}{" "}
                      {e.summary}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {hasMore && (
            <div className="form-actions">
              <Button size="sm" loading={loading} onClick={loadMore}>
                Load more
              </Button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
