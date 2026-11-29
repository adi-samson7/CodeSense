import { Badge } from "@/components/ui/primitives";
import { cn } from "@/lib/utils";

const TONE: Record<string, "success" | "warning" | "danger" | "accent" | "default"> = {
  ready: "success", indexing: "accent", pending: "default", failed: "danger", cancelled: "warning",
  completed: "success", completed_with_warnings: "warning", running: "accent", queued: "default",
};

export function StatusBadge({ status }: { status: string }) {
  return <Badge variant={TONE[status] ?? "default"}>{status.replace(/_/g, " ")}</Badge>;
}

export function StatusDot({ status }: { status: string }) {
  const c = { ready: "bg-success", indexing: "bg-accent animate-pulse", pending: "bg-muted", failed: "bg-danger", cancelled: "bg-warning" }[status] ?? "bg-muted";
  return <span className={cn("inline-block h-1.5 w-1.5 shrink-0 rounded-full", c)} />;
}
