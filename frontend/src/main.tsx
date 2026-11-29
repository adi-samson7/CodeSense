import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { Toaster } from "sonner";
import App from "@/App";
import { TooltipProvider } from "@/components/ui/primitives";
import { ApiError } from "@/services/api";
import { useAppStore } from "@/stores/app";
import "@/index.css";

document.documentElement.classList.toggle("dark", useAppStore.getState().theme === "dark");

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      refetchOnWindowFocus: false,
      retry: (count, err) => !(err instanceof ApiError && err.status >= 400 && err.status < 500) && count < 2,
    },
  },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <App />
        <Toaster theme="dark" position="bottom-right" toastOptions={{ className: "!bg-panel !border-border !text-foreground" }} />
      </TooltipProvider>
    </QueryClientProvider>
  </StrictMode>,
);
