import { AlertTriangle, CheckCircle2, FileCode2, GitCommitHorizontal, Info } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { Badge, Tooltip } from "@/components/ui/primitives";
import { cn, pct } from "@/lib/utils";
import type { Citation, Validation } from "@/types";

export function useOpenCitation(repoId: string) {
  const navigate = useNavigate();
  return (c: Partial<Citation> | undefined) => {
    if (!c) return;
    const path = c.file_path;
    const line = c.start_line ?? c.line ?? 1;
    if (path) navigate(`/repos/${repoId}/files?path=${encodeURIComponent(path)}&line=${line}${c.end_line ? `&end=${c.end_line}` : ""}`);
  };
}

export function CitationList({ citations, onOpen, compact }: { citations: Citation[]; onOpen: (c: Citation) => void; compact?: boolean }) {
  if (!citations.length) return null;
  return (
    <div className="mt-3 space-y-1.5">
      <div className="text-[11px] font-medium uppercase tracking-wide text-muted">Sources</div>
      <div className={cn("grid gap-1.5", compact ? "grid-cols-1" : "grid-cols-1 xl:grid-cols-2")}>
        {citations.map((c) => (
          <button
            key={c.marker}
            onClick={() => onOpen(c)}
            className="group rounded-md border border-border bg-panel-2/40 px-2.5 py-2 text-left transition hover:border-accent/40 hover:bg-panel-2"
          >
            <div className="flex items-center gap-2 text-xs">
              <span className={cn("rounded px-1 font-mono text-[10.5px]", c.kind === "graph_fact" ? "bg-emerald-400/12 text-emerald-300" : "bg-accent/15 text-accent")}>{c.marker}</span>
              {c.kind === "graph_fact" ? (
                <>
                  <GitCommitHorizontal className="h-3.5 w-3.5 text-muted" />
                  <span className="truncate font-mono text-[11.5px]">{c.source} <span className="text-muted">—{c.type}→</span> {c.target}</span>
                  {c.resolution && <Badge variant={c.resolution === "heuristic" ? "warning" : "success"} className="ml-auto">{c.resolution}</Badge>}
                </>
              ) : (
                <>
                  <FileCode2 className="h-3.5 w-3.5 text-muted" />
                  <span className="truncate font-mono text-[11.5px]">{c.file_path}:{c.start_line}-{c.end_line}</span>
                  {c.symbol && <span className="ml-auto truncate text-[11px] text-muted">{c.symbol}</span>}
                </>
              )}
            </div>
            {c.kind !== "graph_fact" && c.excerpt && !compact && (
              <pre className="mt-1.5 max-h-20 overflow-hidden whitespace-pre font-mono text-[11px] leading-[1.45] text-muted">{c.excerpt}</pre>
            )}
          </button>
        ))}
      </div>
    </div>
  );
}

export function ValidationBar({ v }: { v?: Validation }) {
  if (!v) return null;
  const warnings = [
    ...(v.invalid_markers.length ? [`Unknown citation markers: ${v.invalid_markers.join(", ")}`] : []),
    ...(v.unknown_paths.length ? [`Paths not in the repository: ${v.unknown_paths.join(", ")}`] : []),
    ...(v.unverified_symbols.length ? [`Symbols not found in index or context: ${v.unverified_symbols.join(", ")}`] : []),
    ...(v.mismatched_citations ?? []).map((m) => `[${m.marker}] ${m.reason}: “${m.sentence.slice(0, 120)}…”`),
  ];
  return (
    <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[11px] text-muted">
      {v.status === "ok" ? (
        <Badge variant="success"><CheckCircle2 className="h-3 w-3" /> citations verified</Badge>
      ) : (
        <Tooltip content={<div className="space-y-1">{warnings.map((w) => <div key={w}>{w}</div>)}</div>}>
          <Badge variant="warning"><AlertTriangle className="h-3 w-3" /> {warnings.length} citation warning{warnings.length === 1 ? "" : "s"}</Badge>
        </Tooltip>
      )}
      {v.citation_coverage !== null && <Badge variant="outline">coverage {pct(v.citation_coverage)}</Badge>}
      {v.inferred_statements > 0 && <Badge variant="outline">{v.inferred_statements} inferred</Badge>}
      {v.speculative_statements > 0 && <Badge variant="warning">{v.speculative_statements} speculative</Badge>}
      {v.declared_insufficient && <Badge variant="outline"><Info className="h-3 w-3" /> model reported insufficient context</Badge>}
    </div>
  );
}
