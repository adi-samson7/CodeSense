import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpen, Download, Sparkles } from "lucide-react";
import { useState } from "react";
import { CitationList, useOpenCitation, ValidationBar } from "@/components/chat/Citations";
import { Markdown } from "@/components/chat/Markdown";
import { Button } from "@/components/ui/button";
import { Badge, Card, CardContent, ErrorNote, PageHeader, Skeleton } from "@/components/ui/primitives";
import { useRepo } from "@/hooks/useRepo";
import { useStream } from "@/hooks/useStream";
import { cn } from "@/lib/utils";
import { api, buildUrl } from "@/services/api";
import type { Citation } from "@/types";

const LABELS: Record<string, string> = {
  overview: "Project overview", architecture: "Architecture", modules: "Modules", api: "API", database: "Database",
  dependencies: "Dependencies", setup: "Setup", symbols: "Function & class reference", flows: "Execution flows",
};

export default function Documentation() {
  const repo = useRepo();
  const qc = useQueryClient();
  const [section, setSection] = useState("overview");
  const [streamSection, setStreamSection] = useState<string | null>(null);
  const { data, isLoading, error } = useQuery({ queryKey: ["docs", repo.id], queryFn: () => api.get<any>(`/api/repositories/${repo.id}/documentation`) });
  const s = useStream();
  const open = useOpenCitation(repo.id);
  const order: string[] = data ? [...data.order, "flows"] : [];
  const canNarrate = data?.narrative_sections.includes(section);
  const narrative = s.text && streamSection === section ? s.text : data?.narratives?.[section];
  const pool: Citation[] = [...(s.meta?.sources ?? []).map((x: any) => ({ ...x, kind: "source" })), ...(s.meta?.facts ?? []).map((x: any) => ({ ...x, kind: "graph_fact" }))];
  const byMarker = new Map(pool.map((c) => [c.marker, c]));

  const generate = () => {
    setStreamSection(section);
    s.start(`/api/repositories/${repo.id}/documentation/narrative`, { section }, () => qc.invalidateQueries({ queryKey: ["docs", repo.id] }));
  };

  return (
    <div className="mx-auto max-w-7xl p-6">
      <PageHeader icon={BookOpen} title="Documentation" description="Reference sections are generated deterministically from the index; narrative sections are written by the model from cited sources."
        actions={<Button asChild variant="secondary"><a href={buildUrl(`/api/repositories/${repo.id}/documentation/export`)} download><Download /> Export Markdown</a></Button>} />
      <ErrorNote error={error} />
      <div className="grid gap-4 lg:grid-cols-[200px_1fr]">
        <nav className="space-y-px">
          {order.map((k) => (
            <button key={k} onClick={() => setSection(k)} className={cn("flex w-full items-center justify-between rounded-md px-2.5 py-1.5 text-left text-[13px] hover:bg-panel-2", section === k && "bg-panel-2")}>
              {LABELS[k] ?? k}
              {data?.narratives?.[k] && <Sparkles className="h-3 w-3 text-accent" />}
            </button>
          ))}
        </nav>
        <div className="space-y-4">
          {canNarrate && (
            <Card>
              <CardContent className="pt-4">
                <div className="mb-2 flex items-center justify-between">
                  <div className="flex items-center gap-2 text-[13px] font-medium"><Sparkles className="h-3.5 w-3.5 text-accent" /> Narrative {narrative && <Badge variant="outline">saved</Badge>}</div>
                  <Button size="sm" variant={narrative ? "secondary" : "default"} disabled={s.running} onClick={generate}>{narrative ? "Regenerate" : "Generate with AI"}</Button>
                </div>
                <ErrorNote error={s.error} className="mb-2" />
                {narrative ? (
                  <Markdown text={narrative} streaming={s.running && streamSection === section} onCite={(m) => open(byMarker.get(m))} />
                ) : !s.running && <p className="text-xs text-muted">Not generated yet. The model will only document what the retrieved sources show.</p>}
                {s.done && streamSection === section && <><ValidationBar v={s.validation} /><CitationList citations={s.citations} onOpen={open} compact /></>}
              </CardContent>
            </Card>
          )}
          <Card>
            <CardContent className="pt-4">
              {isLoading ? <Skeleton className="h-64" /> : section === "flows" ? (
                <p className="text-xs text-muted">Generate a narrative above to document the main execution flows, or use the Execution Flow explorer for a traced view.</p>
              ) : (
                <Markdown text={data?.sections?.[section] ?? ""} />
              )}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
