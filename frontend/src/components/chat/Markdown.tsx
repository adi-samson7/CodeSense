import { Check, Copy } from "lucide-react";
import { memo, useState } from "react";
import ReactMarkdown from "react-markdown";
import rehypeHighlight from "rehype-highlight";
import remarkGfm from "remark-gfm";
import { cn, MARKER_RE } from "@/lib/utils";

/** Turn [S1] / [F2, S3] markers into links (outside code fences) so they render as chips. */
export function linkifyMarkers(text: string): string {
  const parts = text.split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`)/g);
  return parts
    .map((p) => {
      if (p.startsWith("`")) return p;
      return p.replace(MARKER_RE, (_m, inner: string) =>
        (inner.match(/[SF]\d+/g) ?? []).map((tok) => `[${tok}](#cite-${tok})`).join(""),
      );
    })
    .join("");
}

function CopyButton({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      className="absolute right-2 top-2 rounded border border-border bg-panel px-1.5 py-1 text-muted opacity-0 transition group-hover:opacity-100 hover:text-foreground"
      onClick={() => {
        navigator.clipboard.writeText(text);
        setDone(true);
        setTimeout(() => setDone(false), 1200);
      }}
      aria-label="Copy code"
    >
      {done ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
    </button>
  );
}

function textOf(node: any): string {
  if (typeof node === "string") return node;
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (node?.props?.children) return textOf(node.props.children);
  return "";
}

export const Markdown = memo(function Markdown({ text, onCite, validMarkers, suspect, className, streaming }: {
  text: string;
  onCite?: (marker: string) => void;
  validMarkers?: Set<string>;
  suspect?: Map<string, string>;
  className?: string;
  streaming?: boolean;
}) {
  return (
    <div className={cn("prose-cs text-[13.5px]", streaming && "cs-caret", className)}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[[rehypeHighlight, { detect: true, ignoreMissing: true }]]}
        components={{
          a({ href, children }) {
            if (href?.startsWith("#cite-")) {
              const marker = href.slice(6);
              const valid = !validMarkers || validMarkers.has(marker);
              const warn = suspect?.get(marker);
              return (
                <button
                  type="button"
                  onClick={() => onCite?.(marker)}
                  title={!valid ? `${marker} does not match a retrieved source` : warn ? `Possible mismatch: ${warn}` : `Open source ${marker}`}
                  className={cn(
                    "mx-0.5 inline-flex h-[18px] items-center rounded px-1 align-[1px] font-mono text-[10.5px] font-medium",
                    valid && warn ? "bg-warning/15 text-warning ring-1 ring-warning/40 hover:bg-warning/25" : valid
                      ? marker.startsWith("F") ? "bg-emerald-400/12 text-emerald-300 hover:bg-emerald-400/25" : "bg-accent/15 text-accent hover:bg-accent/25"
                      : "bg-danger/15 text-danger line-through",
                  )}
                >
                  {marker}
                </button>
              );
            }
            return <a href={href} target="_blank" rel="noreferrer">{children}</a>;
          },
          pre({ children }) {
            return (
              <div className="group relative">
                <pre>{children}</pre>
                <CopyButton text={textOf(children)} />
              </div>
            );
          },
        }}
      >
        {linkifyMarkers(text)}
      </ReactMarkdown>
    </div>
  );
});
