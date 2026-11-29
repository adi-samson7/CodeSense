import {
  Activity, BookOpen, Bot, Boxes, Bug, ChevronsLeft, ChevronsRight, Cpu, Database, FileCode2, FlaskConical, FolderGit2,
  GitBranch, HardDrive, LayoutDashboard, Network, Settings2, ShieldCheck, SlidersHorizontal, Waypoints, Zap,
} from "lucide-react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { Badge, Tooltip } from "@/components/ui/primitives";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/overlays";
import { useHealth, useModelSettings, useRepositories } from "@/hooks/queries";
import { cn } from "@/lib/utils";
import { useAppStore } from "@/stores/app";
import { StatusDot } from "@/components/repository/StatusBadge";

type Item = { to: string; label: string; icon: React.ComponentType<{ className?: string }>; repo?: boolean };

const SECTIONS: { title: string; items: Item[] }[] = [
  { title: "Workspace", items: [
    { to: "/", label: "Overview", icon: LayoutDashboard },
    { to: "/repositories", label: "Repositories", icon: FolderGit2 },
  ] },
  { title: "Repository", items: [
    { to: "files", label: "Files", icon: FileCode2, repo: true },
    { to: "chat", label: "AI Chat", icon: Bot, repo: true },
    { to: "graph", label: "Code Graph", icon: Network, repo: true },
    { to: "dependencies", label: "Dependencies", icon: Boxes, repo: true },
    { to: "flow", label: "Execution Flow", icon: Waypoints, repo: true },
    { to: "impact", label: "Impact Analysis", icon: Zap, repo: true },
    { to: "bugs", label: "Bug Investigation", icon: Bug, repo: true },
    { to: "docs", label: "Documentation", icon: BookOpen, repo: true },
  ] },
  { title: "Analytics", items: [
    { to: "metrics", label: "Code Metrics", icon: Activity, repo: true },
    { to: "health", label: "Architecture Health", icon: ShieldCheck, repo: true },
    { to: "eval", label: "RAG Evaluation", icon: FlaskConical, repo: true },
  ] },
  { title: "Settings", items: [
    { to: "/settings/models", label: "AI Models", icon: Cpu },
    { to: "/settings/indexing", label: "Indexing", icon: SlidersHorizontal },
    { to: "/settings/storage", label: "Storage", icon: HardDrive },
    { to: "/settings/general", label: "General", icon: Settings2 },
  ] },
];

function Logo({ collapsed }: { collapsed: boolean }) {
  return (
    <div className="flex h-12 items-center gap-2 px-3">
      <svg viewBox="0 0 32 32" className="h-6 w-6 shrink-0">
        <rect width="32" height="32" rx="7" fill="var(--panel-2)" />
        <circle cx="10" cy="11" r="3" fill="#8b93ff" />
        <circle cx="22" cy="11" r="3" fill="#5eead4" />
        <circle cx="16" cy="22" r="3" fill="currentColor" />
        <path d="M10 11 16 22 22 11" stroke="#8b93ff" strokeWidth="1.6" fill="none" strokeLinecap="round" />
      </svg>
      {!collapsed && <span className="text-[14px] font-semibold tracking-tight">CodeSense</span>}
    </div>
  );
}

function Sidebar() {
  const { sidebarCollapsed: collapsed, toggleSidebar, currentRepoId } = useAppStore();
  return (
    <aside className={cn("flex shrink-0 flex-col border-r border-border bg-panel transition-[width] duration-150", collapsed ? "w-[52px]" : "w-[220px]")}>
      <Logo collapsed={collapsed} />
      <nav className="flex-1 space-y-4 overflow-y-auto px-2 py-2">
        {SECTIONS.map((section) => (
          <div key={section.title}>
            {!collapsed && <div className="px-2 pb-1 text-[10.5px] font-medium uppercase tracking-wider text-muted/80">{section.title}</div>}
            <div className="space-y-px">
              {section.items.map((item) => {
                const disabled = item.repo && !currentRepoId;
                const to = item.repo ? (currentRepoId ? `/repos/${currentRepoId}/${item.to}` : "/repositories") : item.to;
                const link = (
                  <NavLink
                    key={item.label}
                    to={to}
                    end={item.to === "/"}
                    className={({ isActive }) =>
                      cn(
                        "flex h-7 items-center gap-2.5 rounded-md px-2 text-[13px] text-foreground/75 transition-colors hover:bg-panel-2 hover:text-foreground",
                        isActive && !disabled && "bg-panel-2 text-foreground",
                        disabled && "opacity-45",
                      )
                    }
                  >
                    <item.icon className="h-[15px] w-[15px] shrink-0" />
                    {!collapsed && <span className="truncate">{item.label}</span>}
                  </NavLink>
                );
                return collapsed ? <Tooltip key={item.label} content={item.label} side="right">{link}</Tooltip> : link;
              })}
            </div>
          </div>
        ))}
      </nav>
      <button onClick={toggleSidebar} className="flex h-9 items-center gap-2 border-t border-border px-4 text-xs text-muted hover:text-foreground" aria-label="Toggle sidebar">
        {collapsed ? <ChevronsRight className="h-4 w-4" /> : <><ChevronsLeft className="h-4 w-4" /> Collapse</>}
      </button>
    </aside>
  );
}

function RepoSwitcher() {
  const { data: repos } = useRepositories();
  const { currentRepoId, setRepo } = useAppStore();
  const navigate = useNavigate();
  const location = useLocation();
  const current = repos?.find((r) => r.id === currentRepoId);
  const switchTo = (id: string) => {
    setRepo(id);
    const m = location.pathname.match(/^\/repos\/[^/]+(\/.*)?$/);
    navigate(m ? `/repos/${id}${m[1] ?? ""}` : `/repos/${id}`);
  };
  return (
    <DropdownMenu>
      <DropdownMenuTrigger className="flex h-8 max-w-[320px] items-center gap-2 rounded-md border border-border bg-panel-2/50 px-2.5 text-[13px] hover:bg-panel-2">
        <GitBranch className="h-3.5 w-3.5 text-muted" />
        <span className="truncate">{current ? current.name : "Select repository"}</span>
        {current && <StatusDot status={current.status} />}
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-72">
        <DropdownMenuLabel>Repositories</DropdownMenuLabel>
        {(repos ?? []).map((r) => (
          <DropdownMenuItem key={r.id} onSelect={() => switchTo(r.id)}>
            <StatusDot status={r.status} />
            <span className="truncate">{r.name}</span>
            <span className="ml-auto text-[11px] text-muted">{r.file_count} files</span>
          </DropdownMenuItem>
        ))}
        {!repos?.length && <div className="px-2 py-1.5 text-xs text-muted">No repositories yet</div>}
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => navigate("/repositories?import=1")}>
          <FolderGit2 /> Import repository…
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function HealthIndicator() {
  const { data, error } = useHealth();
  const { data: settings } = useModelSettings();
  const comps = data?.components ?? {};
  const provider = settings?.ai.active_provider;
  const model = provider ? settings?.ai.providers[provider]?.model : undefined;
  const isCloud = provider ? settings?.ai.providers[provider]?.is_cloud : false;
  const tone = (s?: string) => (s === "ok" ? "bg-success" : s === "idle" ? "bg-muted" : s === "degraded" ? "bg-warning" : "bg-danger");
  return (
    <div className="flex items-center gap-2">
      {provider && (
        <NavLink to="/settings/models">
          <Badge variant={isCloud ? "warning" : "outline"} className="h-6 gap-1.5 px-2">
            <Cpu className="h-3 w-3" /> {provider}{model ? ` · ${model}` : ""}
          </Badge>
        </NavLink>
      )}
      <Tooltip
        side="bottom"
        content={
          error ? "Backend unreachable" : (
            <div className="space-y-1">
              {Object.entries(comps).map(([k, v]: [string, any]) => (
                <div key={k} className="flex items-center gap-2">
                  <span className={cn("h-1.5 w-1.5 rounded-full", tone(v.status))} />
                  <span className="w-20 capitalize">{k}</span>
                  <span className="text-muted">{v.status}{v.backend ? ` (${v.backend})` : v.mode ? ` (${v.mode})` : ""}</span>
                </div>
              ))}
              {Object.values(comps).some((v: any) => v.error) && (
                <div className="border-t border-border pt-1 text-[11px] text-muted">
                  {Object.entries(comps).filter(([, v]: any) => v.error).map(([k, v]: any) => <div key={k}>{k}: {v.error}</div>)}
                </div>
              )}
            </div>
          )
        }
      >
        <div className="flex h-7 items-center gap-1.5 rounded-md border border-border px-2 text-xs text-muted">
          <Database className="h-3 w-3" />
          {error ? <span className="h-1.5 w-1.5 rounded-full bg-danger" /> : ["sqlite", "graph", "vector", "llm"].map((k) => (
            <span key={k} className={cn("h-1.5 w-1.5 rounded-full", tone(comps[k]?.status))} />
          ))}
        </div>
      </Tooltip>
    </div>
  );
}

export function AppLayout() {
  return (
    <div className="flex h-full">
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center justify-between gap-3 border-b border-border px-4">
          <RepoSwitcher />
          <HealthIndicator />
        </header>
        <main className="min-h-0 flex-1 overflow-auto">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
