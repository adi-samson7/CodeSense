import { History } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuTrigger } from "@/components/ui/overlays";
import { useReports } from "@/hooks/queries";
import { timeAgo } from "@/lib/utils";

export function ReportHistory({ repoId, kind, onOpen }: { repoId: string; kind: string; onOpen: (id: string) => void }) {
  const { data } = useReports(repoId, kind);
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild><Button variant="secondary"><History /> History</Button></DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-80">
        <DropdownMenuLabel>Saved reports</DropdownMenuLabel>
        {!data?.length && <div className="px-2 py-1.5 text-xs text-muted">No reports yet</div>}
        {data?.map((r) => (
          <DropdownMenuItem key={r.id} onSelect={() => onOpen(r.id)}>
            <span className="truncate">{r.title}</span>
            <span className="ml-auto shrink-0 text-[11px] text-muted">{timeAgo(r.created_at)}</span>
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
