import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { CitationList } from "@/components/chat/Citations";
import { linkifyMarkers, Markdown } from "@/components/chat/Markdown";
import { toElements } from "@/components/graph/CodeGraph";
import { extractMarkers, formatBytes, formatNumber, monacoLanguage, timeAgo } from "@/lib/utils";
import { buildUrl, parseSSE } from "@/services/api";

describe("parseSSE", () => {
  it("parses complete events and keeps the partial remainder", () => {
    const buf = 'event: meta\ndata: {"a":1}\n\nevent: token\ndata: {"text":"he"}\n\nevent: tok';
    const { events, rest } = parseSSE(buf);
    expect(events).toEqual([{ event: "meta", data: { a: 1 } }, { event: "token", data: { text: "he" } }]);
    expect(rest).toBe("event: tok");
  });
  it("handles CRLF, comments and multi-line data", () => {
    const { events } = parseSSE(": keep-alive\r\n\r\nevent: done\r\ndata: line1\r\ndata: line2\r\n\r\n");
    expect(events).toEqual([{ event: "done", data: "line1\nline2" }]);
  });
});

describe("utils", () => {
  it("extracts citation markers in order without duplicates", () => {
    expect(extractMarkers("a [S1] b [F2, S3] c [S1]")).toEqual(["S1", "F2", "S3"]);
  });
  it("formats numbers and bytes", () => {
    expect(formatNumber(12_345)).toBe("12.3k");
    expect(formatNumber(null)).toBe("—");
    expect(formatBytes(2048)).toBe("2.0 KB");
  });
  it("maps languages to monaco ids", () => {
    expect(monacoLanguage("tsx")).toBe("typescript");
    expect(monacoLanguage(null, "a.jsx")).toBe("javascript");
    expect(monacoLanguage("unknown")).toBe("plaintext");
  });
  it("renders relative times", () => {
    expect(timeAgo(new Date(Date.now() - 2 * 3600_000).toISOString())).toBe("2h ago");
    expect(timeAgo(null)).toBe("never");
  });
  it("builds urls with repeated array params", () => {
    expect(buildUrl("/api/x", { kind: ["A", "B"], q: "t", empty: "" })).toBe("/api/x?kind=A&kind=B&q=t");
  });
});

describe("Markdown citations", () => {
  it("links markers outside code only", () => {
    const out = linkifyMarkers("calls `f` [S1]\n```py\nx = [S2]\n```\nand [F1, S3]");
    expect(out).toContain("[S1](#cite-S1)");
    expect(out).toContain("x = [S2]");
    expect(out).toContain("[F1](#cite-F1)[S3](#cite-S3)");
  });
  it("renders clickable chips and flags invalid / suspect markers", () => {
    const onCite = vi.fn();
    render(<Markdown text="Uses decode [S1] and [S9] and [F1]." onCite={onCite} validMarkers={new Set(["S1", "F1"])} suspect={new Map([["F1", "wrong relation"]])} />);
    fireEvent.click(screen.getByRole("button", { name: "S1" }));
    expect(onCite).toHaveBeenCalledWith("S1");
    expect(screen.getByRole("button", { name: "S9" }).className).toContain("line-through");
    expect(screen.getByRole("button", { name: "F1" }).getAttribute("title")).toContain("wrong relation");
  });
});

describe("CitationList", () => {
  it("shows source locations and opens on click", () => {
    const onOpen = vi.fn();
    render(<CitationList onOpen={onOpen} citations={[
      { marker: "S1", kind: "source", file_path: "app/auth.py", start_line: 3, end_line: 9, symbol: "login", excerpt: "def login(): ..." },
      { marker: "F1", kind: "graph_fact", source: "login", target: "validate", type: "CALLS", resolution: "heuristic" },
    ]} />);
    expect(screen.getByText("app/auth.py:3-9")).toBeInTheDocument();
    expect(screen.getByText("heuristic")).toBeInTheDocument();
    fireEvent.click(screen.getByText("app/auth.py:3-9"));
    expect(onOpen).toHaveBeenCalledWith(expect.objectContaining({ marker: "S1" }));
  });
});

describe("graph elements", () => {
  it("drops edges with missing endpoints and styles by kind", () => {
    const els = toElements(
      [{ id: "a", kind: "Function", name: "f", file_path: null, props: {} }, { id: "b", kind: "Class", name: "C", file_path: null, props: {} }],
      [{ id: "e1", source: "a", target: "b", type: "CALLS" }, { id: "e2", source: "a", target: "zzz", type: "CALLS" }],
    );
    expect(els.filter((e) => e.group === "edges")).toHaveLength(1);
    expect(els[0].data.color).toBe("#8b93ff");
  });
});
