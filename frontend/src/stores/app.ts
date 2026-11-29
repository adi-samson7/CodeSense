import { create } from "zustand";
import { persist } from "zustand/middleware";

interface AppState {
  sidebarCollapsed: boolean;
  currentRepoId: string | null;
  theme: "dark" | "light";
  toggleSidebar: () => void;
  setRepo: (id: string | null) => void;
  setTheme: (t: "dark" | "light") => void;
}

export const useAppStore = create<AppState>()(
  persist(
    (set) => ({
      sidebarCollapsed: false,
      currentRepoId: null,
      theme: "dark",
      toggleSidebar: () => set((s) => ({ sidebarCollapsed: !s.sidebarCollapsed })),
      setRepo: (id) => set({ currentRepoId: id }),
      setTheme: (theme) => {
        document.documentElement.classList.toggle("dark", theme === "dark");
        set({ theme });
      },
    }),
    { name: "codesense-app" },
  ),
);

/** Per-repository chat UI state (active session). */
interface ChatState {
  activeSession: Record<string, string | null>;
  setActive: (repoId: string, sessionId: string | null) => void;
}

export const useChatStore = create<ChatState>()(
  persist(
    (set) => ({
      activeSession: {},
      setActive: (repoId, sessionId) => set((s) => ({ activeSession: { ...s.activeSession, [repoId]: sessionId } })),
    }),
    { name: "codesense-chat" },
  ),
);
