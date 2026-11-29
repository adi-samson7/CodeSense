export const KIND_STYLE: Record<string, { color: string; shape: string; size: number; label: string }> = {
  Repository: { color: "#e4e4e7", shape: "round-rectangle", size: 30, label: "Repository" },
  Directory: { color: "#52525b", shape: "round-rectangle", size: 18, label: "Directory" },
  Module: { color: "#a78bfa", shape: "round-hexagon", size: 28, label: "Module" },
  Package: { color: "#c084fc", shape: "round-hexagon", size: 26, label: "Package" },
  File: { color: "#94a3b8", shape: "round-rectangle", size: 22, label: "File" },
  Function: { color: "#8b93ff", shape: "ellipse", size: 18, label: "Function" },
  Method: { color: "#60a5fa", shape: "ellipse", size: 16, label: "Method" },
  Class: { color: "#f59e0b", shape: "round-diamond", size: 24, label: "Class" },
  Interface: { color: "#fcd34d", shape: "round-diamond", size: 22, label: "Interface" },
  ApiEndpoint: { color: "#34d399", shape: "round-tag", size: 24, label: "API endpoint" },
  DatabaseModel: { color: "#f472b6", shape: "barrel", size: 24, label: "DB model" },
  DatabaseTable: { color: "#fb7185", shape: "barrel", size: 22, label: "DB table" },
  Test: { color: "#2dd4bf", shape: "round-triangle", size: 16, label: "Test" },
  Variable: { color: "#a1a1aa", shape: "round-rectangle", size: 12, label: "Variable" },
  ExternalDependency: { color: "#71717a", shape: "octagon", size: 20, label: "External dep." },
  Import: { color: "#ef4444", shape: "vee", size: 14, label: "Unresolved import" },
};

export const EDGE_STYLE: Record<string, { color: string; style: "solid" | "dashed" | "dotted"; arrow: string }> = {
  CALLS: { color: "#8b93ff", style: "solid", arrow: "triangle" },
  IMPORTS: { color: "#64748b", style: "dashed", arrow: "triangle" },
  DEPENDS_ON: { color: "#a78bfa", style: "solid", arrow: "triangle" },
  HANDLES: { color: "#34d399", style: "solid", arrow: "triangle" },
  EXPOSES: { color: "#34d399", style: "dashed", arrow: "triangle" },
  REFERENCES: { color: "#22d3ee", style: "dashed", arrow: "triangle" },
  EXTENDS: { color: "#f59e0b", style: "solid", arrow: "triangle-backcurve" },
  IMPLEMENTS: { color: "#fcd34d", style: "dashed", arrow: "triangle-backcurve" },
  READS_FROM: { color: "#f472b6", style: "solid", arrow: "triangle" },
  WRITES_TO: { color: "#fb7185", style: "solid", arrow: "triangle" },
  TESTS: { color: "#2dd4bf", style: "dotted", arrow: "triangle" },
  USES: { color: "#a1a1aa", style: "dotted", arrow: "triangle" },
  DEFINES: { color: "#3f3f46", style: "solid", arrow: "none" },
  CONTAINS: { color: "#3f3f46", style: "solid", arrow: "none" },
  EXPORTS: { color: "#52525b", style: "dotted", arrow: "triangle" },
};

export function nodeLabel(n: { kind: string; name: string; props?: Record<string, any> }): string {
  if (n.kind === "Method" && n.props?.qualified_name) {
    const parts = String(n.props.qualified_name).split(".");
    return parts.slice(-2).join(".");
  }
  return n.name.length > 42 ? `${n.name.slice(0, 40)}…` : n.name;
}

export function graphStylesheet(): any[] {
  const base: any[] = [
    {
      selector: "node",
      style: {
        label: "data(label)",
        "font-size": 9,
        "font-family": "Inter, system-ui, sans-serif",
        color: "#d4d4d8",
        "text-valign": "bottom",
        "text-margin-y": 4,
        "text-outline-color": "#09090b",
        "text-outline-width": 2,
        "background-color": "data(color)",
        shape: "data(shape)",
        width: "data(size)",
        height: "data(size)",
        "border-width": 1,
        "border-color": "#09090b",
        "min-zoomed-font-size": 7,
      },
    },
    {
      selector: "edge",
      style: {
        width: 1.1,
        "curve-style": "bezier",
        "line-color": "data(color)",
        "target-arrow-color": "data(color)",
        "target-arrow-shape": "data(arrow)",
        "arrow-scale": 0.7,
        "line-style": "data(lineStyle)",
        opacity: 0.75,
      },
    },
    { selector: "edge[resolution = 'heuristic']", style: { "line-style": "dotted", opacity: 0.5 } },
    { selector: "edge.show-label", style: { label: "data(type)", "font-size": 7, color: "#a1a1aa", "text-rotation": "autorotate", "text-outline-color": "#09090b", "text-outline-width": 2 } },
    { selector: "node:selected", style: { "border-width": 3, "border-color": "#ffffff" } },
    { selector: ".faded", style: { opacity: 0.12 } },
    { selector: "node.highlight", style: { "border-width": 3, "border-color": "#fde68a" } },
    { selector: "edge.highlight", style: { width: 2.6, opacity: 1, "line-color": "#fde68a", "target-arrow-color": "#fde68a", "z-index": 10 } },
    { selector: "node.seed", style: { "border-width": 3, "border-color": "#8b93ff" } },
    { selector: "node.uncertain", style: { "border-style": "dashed", "border-width": 2, "border-color": "#fbbf24" } },
    { selector: "node.expandable", style: { "border-width": 2, "border-color": "#52525b", "border-style": "double" } },
  ];
  return base;
}
