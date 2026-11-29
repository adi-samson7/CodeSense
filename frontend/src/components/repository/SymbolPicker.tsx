import * as Popover from "@radix-ui/react-popover";
import { Search } from "lucide-react";
import { useEffect, useState } from "react";
import { KIND_STYLE } from "@/components/graph/graphStyle";
import { Input, Spinner } from "@/components/ui/primitives";
import { useGraphSearch } from "@/hooks/queries";
import { cn } from "@/lib/utils";

export interface PickedNode {
  id: string;
  name: string;
  kind: string;
  file_path: string | null;
  props: Record<string, any>;
}

function useDebounced<T>(value: T, ms = 200) {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

export function SymbolPicker({ repoId, kinds, placeholder = "Search a function, class, file or endpoint…", onPick, className, autoFocus }: {
  repoId: string;
  kinds?: string[];
  placeholder?: string;
  onPick: (n: PickedNode) => void;
  className?: string;
  autoFocus?: boolean;
}) {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const dq = useDebounced(q);
  const { data, isFetching } = useGraphSearch(repoId, dq, kinds);

  return (
    <Popover.Root open={open && q.length > 0} onOpenChange={setOpen}>
      <Popover.Anchor asChild>
        <div className={cn("relative", className)}>
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
          <Input
            autoFocus={autoFocus}
            value={q}
            onChange={(e) => {
              setQ(e.target.value);
              setOpen(true);
            }}
            onFocus={() => setOpen(true)}
            placeholder={placeholder}
            className="pl-8"
            aria-label="Search symbols"
          />
          {isFetching && <Spinner className="absolute right-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2" />}
        </div>
      </Popover.Anchor>
      <Popover.Portal>
        <Popover.Content
          align="start"
          sideOffset={4}
          onOpenAutoFocus={(e) => e.preventDefault()}
          className="z-50 max-h-80 w-[var(--radix-popover-trigger-width)] min-w-[360px] overflow-auto rounded-md border border-border bg-panel p-1 shadow-xl"
        >
          {(data ?? []).length === 0 && !isFetching && <div className="px-2 py-2 text-xs text-muted">No matches</div>}
          {(data ?? []).map((n: PickedNode) => (
            <button
              key={n.id}
              onClick={() => {
                onPick(n);
                setOpen(false);
                setQ("");
              }}
              className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-[13px] hover:bg-panel-2"
            >
              <span className="h-2 w-2 shrink-0 rounded-sm" style={{ background: KIND_STYLE[n.kind]?.color }} />
              <span className="truncate font-mono text-[12.5px]">{n.props?.qualified_name ?? n.name}</span>
              <span className="ml-auto shrink-0 text-[11px] text-muted">{n.kind}</span>
              {n.file_path && <span className="max-w-[40%] shrink-0 truncate text-[11px] text-muted/70">{n.file_path}</span>}
            </button>
          ))}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}
