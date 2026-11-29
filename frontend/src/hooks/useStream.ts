import { useCallback, useRef, useState } from "react";
import { streamSSE } from "@/services/api";
import type { Citation, Validation } from "@/types";

export interface StreamState {
  text: string;
  running: boolean;
  error: string | null;
  meta: Record<string, any> | null;
  citations: Citation[];
  validation?: Validation;
  done: Record<string, any> | null;
}

const initial: StreamState = { text: "", running: false, error: null, meta: null, citations: [], done: null };

/** Generic grounded-LLM SSE stream (meta → token* → done | error). */
export function useStream() {
  const [state, setState] = useState<StreamState>(initial);
  const ctrl = useRef<AbortController | null>(null);

  const start = useCallback(async (path: string, body?: unknown, onDone?: (d: Record<string, any>) => void) => {
    ctrl.current?.abort();
    const ac = new AbortController();
    ctrl.current = ac;
    setState({ ...initial, running: true });
    try {
      await streamSSE(path, {
        body: body ?? {},
        signal: ac.signal,
        onEvent: (e) => {
          if (e.event === "meta") setState((s) => ({ ...s, meta: e.data }));
          else if (e.event === "token") setState((s) => ({ ...s, text: s.text + e.data.text }));
          else if (e.event === "error") setState((s) => ({ ...s, error: e.data.message, running: false }));
          else if (e.event === "done") {
            setState((s) => ({ ...s, text: e.data.answer, citations: e.data.citations, validation: e.data.validation, done: e.data, running: false }));
            onDone?.(e.data);
          }
        },
      });
    } catch (err) {
      setState((s) => ({ ...s, error: (err as Error).message, running: false }));
      return;
    }
    setState((s) => (s.running ? { ...s, running: false } : s));
  }, []);

  const stop = useCallback(() => {
    ctrl.current?.abort();
    setState((s) => ({ ...s, running: false }));
  }, []);

  const reset = useCallback(() => setState(initial), []);
  return { ...state, start, stop, reset, setState };
}
