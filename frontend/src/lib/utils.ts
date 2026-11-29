import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatNumber(n: number | null | undefined): string {
  if (n === null || n === undefined || Number.isNaN(n)) return "—";
  if (Math.abs(n) >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (Math.abs(n) >= 10_000) return `${(n / 1000).toFixed(1)}k`;
  return n.toLocaleString();
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let v = n / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i++;
  }
  return `${v.toFixed(v >= 100 ? 0 : 1)} ${units[i]}`;
}

export function timeAgo(iso: string | null | undefined): string {
  if (!iso) return "never";
  const t = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`).getTime();
  const s = Math.round((Date.now() - t) / 1000);
  if (s < 45) return "just now";
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  if (s < 86400 * 30) return `${Math.round(s / 86400)}d ago`;
  return new Date(t).toLocaleDateString();
}

export function pct(v: number | null | undefined, digits = 0): string {
  if (v === null || v === undefined) return "—";
  return `${(v * 100).toFixed(digits)}%`;
}

/** Split "[S1] text [F2, S3]" style markers for rendering. */
export const MARKER_RE = /\[((?:\s*[SF]\d+\s*[,;]?)+)\]/g;

export function extractMarkers(text: string): string[] {
  const out: string[] = [];
  for (const m of text.matchAll(MARKER_RE)) {
    for (const tok of m[1].match(/[SF]\d+/g) ?? []) if (!out.includes(tok)) out.push(tok);
  }
  return out;
}

export function fileName(path: string | null | undefined): string {
  if (!path) return "";
  const i = path.lastIndexOf("/");
  return i >= 0 ? path.slice(i + 1) : path;
}

export function monacoLanguage(lang: string | null | undefined, path?: string): string {
  const map: Record<string, string> = {
    python: "python", javascript: "javascript", typescript: "typescript", tsx: "typescript", java: "java",
    c: "c", cpp: "cpp", csharp: "csharp", go: "go", rust: "rust", php: "php", ruby: "ruby", html: "html",
    css: "css", json: "json", yaml: "yaml", sql: "sql", markdown: "markdown", toml: "ini",
  };
  if (lang && map[lang]) return map[lang];
  if (path?.endsWith(".jsx")) return "javascript";
  return "plaintext";
}
