import { FolderGit2, Loader2 } from "lucide-react";
import { useEffect } from "react";
import { Link, Outlet, useParams } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { EmptyState, Progress } from "@/components/ui/primitives";
import { useIndexStatus, useRepository } from "@/hooks/queries";
import { useAppStore } from "@/stores/app";

/** Syncs the URL repo with the global selection and gates pages that need an index. */
export function RepoGuard() {
  const { repoId } = useParams();
  const { setRepo, currentRepoId } = useAppStore();
  const { data: repo, isLoading, error } = useRepository(repoId);
  const { data: status } = useIndexStatus(repo && repo.index_version === 0 ? repoId : undefined);

  useEffect(() => {
    if (repoId && repoId !== currentRepoId) setRepo(repoId);
  }, [repoId, currentRepoId, setRepo]);

  if (isLoading) return <div className="p-8"><Loader2 className="h-5 w-5 animate-spin text-muted" /></div>;
  if (error || !repo) {
    return (
      <div className="p-8">
        <EmptyState icon={FolderGit2} title="Repository not found" description="It may have been removed."
          action={<Button asChild variant="secondary"><Link to="/repositories">Go to repositories</Link></Button>} />
      </div>
    );
  }
  if (repo.index_version === 0) {
    const job = status?.job;
    return (
      <div className="mx-auto max-w-lg p-10">
        <EmptyState
          icon={Loader2}
          title={repo.status === "failed" ? "Indexing failed" : `Indexing ${repo.name}…`}
          description={repo.status === "failed" ? repo.error : job?.message ?? "Waiting for the indexing worker"}
          action={
            repo.status === "failed" ? (
              <Button asChild variant="secondary"><Link to="/repositories">Open repository settings</Link></Button>
            ) : (
              <div className="w-72"><Progress value={(job?.progress ?? 0) * 100} /><div className="mt-1 text-[11px] text-muted">{job?.phase}</div></div>
            )
          }
        />
      </div>
    );
  }
  return <Outlet context={{ repo }} />;
}
