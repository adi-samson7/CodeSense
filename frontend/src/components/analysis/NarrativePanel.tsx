import { Sparkles, Square } from "lucide-react";
import { useEffect } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle, ErrorNote } from "@/components/ui/primitives";
import { CitationList, useOpenCitation, ValidationBar } from "@/components/chat/Citations";
import { Markdown } from "@/components/chat/Markdown";
import { useStream } from "@/hooks/useStream";
import type { Citation } from "@/types";

/** Streams an LLM narrative for an analysis report and renders it with verifiable citations. */
export function NarrativePanel({ repoId, path, body, title = "AI explanation", saved, autoStart, buttonLabel = "Explain with AI" }: {
  repoId: string;
  path: string;
  body?: unknown;
  title?: string;
  saved?: { text: string; citations: Citation[]; validation?: any; provider?: string; model?: string } | null;
  autoStart?: boolean;
  buttonLabel?: string;
}) {
  const s = useStream();
  const open = useOpenCitation(repoId);
  useEffect(() => {
    s.reset();
    if (autoStart) s.start(path, body);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path]);

  const text = s.text || (!s.running && !s.error ? saved?.text ?? "" : "");
  const citations = s.done ? s.citations : s.text ? [] : saved?.citations ?? [];
  const validation = s.done ? s.validation : s.text ? undefined : saved?.validation;
  const all = [...(s.meta?.sources ?? []), ...(s.meta?.facts ?? [])];
  const byMarker = new Map<string, Citation>([...all, ...citations].map((c: Citation) => [c.marker, c]));
  const provider = s.meta?.provider ?? saved?.provider;
  const model = s.meta?.model ?? saved?.model;

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="flex items-center gap-1.5"><Sparkles className="h-3.5 w-3.5 text-accent" /> {title}</CardTitle>
          {provider && <p className="mt-0.5 text-[11px] text-muted">{provider} · {model} — grounded in retrieved sources; markers are verified after generation</p>}
        </div>
        {s.running ? (
          <Button size="sm" variant="secondary" onClick={s.stop}><Square /> Stop</Button>
        ) : (
          <Button size="sm" variant={text ? "secondary" : "default"} onClick={() => s.start(path, body)}><Sparkles /> {text ? "Regenerate" : buttonLabel}</Button>
        )}
      </CardHeader>
      <CardContent>
        <ErrorNote error={s.error} className="mb-2" />
        {!text && !s.running && !s.error && <p className="text-xs text-muted">Generate a narrative explanation from the structured results above. The model only sees the evidence listed below.</p>}
        {(text || s.running) && (
          <Markdown text={text || "…"} streaming={s.running} onCite={(m) => open(byMarker.get(m))} validMarkers={s.running ? undefined : new Set(citations.map((c) => c.marker))}
            suspect={new Map((validation?.mismatched_citations ?? []).map((x: any) => [x.marker, x.reason]))} />
        )}
        <ValidationBar v={validation} />
        <CitationList citations={citations} onOpen={open} compact />
      </CardContent>
    </Card>
  );
}
