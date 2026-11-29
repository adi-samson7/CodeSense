import { lazy, Suspense } from "react";
import { createBrowserRouter, Link, Navigate, RouterProvider } from "react-router-dom";
import { AppLayout } from "@/components/layout/AppLayout";
import { RepoGuard } from "@/components/repository/RepoGuard";
import { EmptyState, Spinner } from "@/components/ui/primitives";

const Dashboard = lazy(() => import("@/pages/Dashboard"));
const Repositories = lazy(() => import("@/pages/Repositories"));
const RepositoryOverview = lazy(() => import("@/pages/RepositoryOverview"));
const Files = lazy(() => import("@/pages/Files"));
const Chat = lazy(() => import("@/pages/Chat"));
const GraphExplorer = lazy(() => import("@/pages/GraphExplorer"));
const Dependencies = lazy(() => import("@/pages/Dependencies"));
const ExecutionFlow = lazy(() => import("@/pages/ExecutionFlow"));
const ImpactAnalysis = lazy(() => import("@/pages/ImpactAnalysis"));
const BugInvestigation = lazy(() => import("@/pages/BugInvestigation"));
const Documentation = lazy(() => import("@/pages/Documentation"));
const CodeMetrics = lazy(() => import("@/pages/CodeMetrics"));
const ArchitectureHealth = lazy(() => import("@/pages/ArchitectureHealth"));
const EvaluationLab = lazy(() => import("@/pages/EvaluationLab"));
const Settings = lazy(() => import("@/pages/Settings"));

const page = (el: React.ReactNode) => <Suspense fallback={<div className="p-8"><Spinner /></div>}>{el}</Suspense>;

const router = createBrowserRouter([
  {
    element: <AppLayout />,
    children: [
      { path: "/", element: page(<Dashboard />) },
      { path: "/repositories", element: page(<Repositories />) },
      {
        path: "/repos/:repoId",
        element: <RepoGuard />,
        children: [
          { index: true, element: page(<RepositoryOverview />) },
          { path: "files", element: page(<Files />) },
          { path: "chat", element: page(<Chat />) },
          { path: "graph", element: page(<GraphExplorer />) },
          { path: "dependencies", element: page(<Dependencies />) },
          { path: "flow", element: page(<ExecutionFlow />) },
          { path: "impact", element: page(<ImpactAnalysis />) },
          { path: "bugs", element: page(<BugInvestigation />) },
          { path: "docs", element: page(<Documentation />) },
          { path: "metrics", element: page(<CodeMetrics />) },
          { path: "health", element: page(<ArchitectureHealth />) },
          { path: "eval", element: page(<EvaluationLab />) },
        ],
      },
      { path: "/settings", element: <Navigate to="/settings/models" replace /> },
      { path: "/settings/:tab", element: page(<Settings />) },
      { path: "*", element: <div className="p-8"><EmptyState title="Page not found" action={<Link className="text-accent" to="/">Go home</Link>} /></div> },
    ],
  },
]);

export default function App() {
  return <RouterProvider router={router} />;
}
