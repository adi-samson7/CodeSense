import cytoscape, { type Core, type ElementDefinition } from "cytoscape";
import dagre from "cytoscape-dagre";
import { forwardRef, useEffect, useImperativeHandle, useRef } from "react";
import { cn } from "@/lib/utils";
import type { GraphEdge, GraphNode } from "@/types";
import { EDGE_STYLE, graphStylesheet, KIND_STYLE, nodeLabel } from "./graphStyle";

cytoscape.use(dagre);

export type LayoutName = "cose" | "dagre" | "concentric" | "breadthfirst" | "circle";

export interface CodeGraphHandle {
  fit: () => void;
  zoom: (factor: number) => void;
  exportPng: () => string | undefined;
  exportSvg: () => string | undefined;
  highlight: (nodeIds: string[], edgeIds?: string[]) => void;
  clearHighlight: () => void;
  focus: (nodeId: string) => void;
  relayout: () => void;
  cy: () => Core | null;
}

export function toElements(nodes: GraphNode[], edges: GraphEdge[], opts: { edgeLabels?: boolean; classes?: Record<string, string> } = {}): ElementDefinition[] {
  const ids = new Set(nodes.map((n) => n.id));
  const els: ElementDefinition[] = nodes.map((n) => {
    const st = KIND_STYLE[n.kind] ?? KIND_STYLE.Variable;
    return {
      group: "nodes",
      data: { id: n.id, label: nodeLabel(n), kind: n.kind, color: st.color, shape: st.shape, size: st.size, raw: n },
      classes: opts.classes?.[n.id],
    };
  });
  for (const e of edges) {
    if (!ids.has(e.source) || !ids.has(e.target)) continue;
    const st = EDGE_STYLE[e.type] ?? EDGE_STYLE.USES;
    els.push({
      group: "edges",
      data: { id: e.id ?? `${e.source}-${e.type}-${e.target}`, source: e.source, target: e.target, type: e.type, color: st.color,
              lineStyle: st.style, arrow: st.arrow, resolution: e.resolution ?? "exact", raw: e },
      classes: opts.edgeLabels ? "show-label" : undefined,
    });
  }
  return els;
}

function layoutOptions(name: LayoutName, count: number): any {
  switch (name) {
    case "dagre":
      return { name: "dagre", rankDir: "LR", nodeSep: 18, rankSep: 70, edgeSep: 8, animate: false, fit: true, padding: 30 };
    case "concentric":
      return { name: "concentric", concentric: (n: any) => n.degree(), levelWidth: () => 2, minNodeSpacing: 18, animate: false };
    case "breadthfirst":
      return { name: "breadthfirst", directed: true, spacingFactor: 1.1, animate: false };
    case "circle":
      return { name: "circle", animate: false };
    default:
      return {
        name: "cose", animate: false, nodeRepulsion: () => (count > 300 ? 9000 : 14000), idealEdgeLength: () => (count > 300 ? 50 : 80),
        gravity: 0.25, numIter: count > 600 ? 600 : 1200, padding: 30, randomize: true,
      };
  }
}

function escapeXml(s: string) {
  return s.replace(/[<>&"']/g, (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;", '"': "&quot;", "'": "&apos;" })[c]!);
}

interface Props {
  nodes: GraphNode[];
  edges: GraphEdge[];
  layout?: LayoutName;
  edgeLabels?: boolean;
  classes?: Record<string, string>;
  onSelect?: (node: GraphNode | null) => void;
  onOpen?: (node: GraphNode) => void;
  onEdgeSelect?: (edge: GraphEdge) => void;
  className?: string;
  minimap?: boolean;
}

export const CodeGraph = forwardRef<CodeGraphHandle, Props>(function CodeGraph(
  { nodes, edges, layout = "cose", edgeLabels, classes, onSelect, onOpen, onEdgeSelect, className, minimap = true },
  ref,
) {
  const container = useRef<HTMLDivElement>(null);
  const mini = useRef<HTMLCanvasElement>(null);
  const cyRef = useRef<Core | null>(null);
  const handlers = useRef({ onSelect, onOpen, onEdgeSelect });
  handlers.current = { onSelect, onOpen, onEdgeSelect };

  useEffect(() => {
    if (!container.current) return;
    const cy = cytoscape({
      container: container.current,
      elements: [],
      style: graphStylesheet(),
      wheelSensitivity: 0.25,
      minZoom: 0.05,
      maxZoom: 4,
      boxSelectionEnabled: false,
    });
    cyRef.current = cy;
    cy.on("tap", "node", (evt) => handlers.current.onSelect?.(evt.target.data("raw")));
    cy.on("dbltap", "node", (evt) => handlers.current.onOpen?.(evt.target.data("raw")));
    cy.on("tap", "edge", (evt) => handlers.current.onEdgeSelect?.(evt.target.data("raw")));
    cy.on("tap", (evt) => {
      if (evt.target === cy) handlers.current.onSelect?.(null);
    });
    return () => {
      cy.destroy();
      cyRef.current = null;
    };
  }, []);

  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    const els = toElements(nodes, edges, { edgeLabels, classes });
    cy.batch(() => {
      cy.elements().remove();
      cy.add(els);
    });
    if (nodes.length) cy.layout(layoutOptions(layout, nodes.length)).run();
    drawMinimap();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodes, edges, layout, edgeLabels]);

  useEffect(() => {
    const cy = cyRef.current;
    if (!cy || !classes) return;
    cy.batch(() => {
      cy.nodes().forEach((n) => {
        n.removeClass("seed uncertain expandable");
        const c = classes[n.id()];
        if (c) n.addClass(c);
      });
    });
  }, [classes]);

  // ---------------------------------------------------------------- minimap
  const raf = useRef<number | null>(null);
  function drawMinimap() {
    if (!minimap) return;
    if (raf.current) cancelAnimationFrame(raf.current);
    raf.current = requestAnimationFrame(() => {
      const cy = cyRef.current;
      const canvas = mini.current;
      if (!cy || !canvas) return;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      const W = canvas.width, H = canvas.height;
      ctx.clearRect(0, 0, W, H);
      if (!cy.nodes().length) return;
      const bb = cy.elements().boundingBox();
      const s = Math.min(W / (bb.w || 1), H / (bb.h || 1)) * 0.9;
      const ox = (W - bb.w * s) / 2 - bb.x1 * s, oy = (H - bb.h * s) / 2 - bb.y1 * s;
      ctx.strokeStyle = "rgba(113,113,122,0.35)";
      ctx.lineWidth = 0.5;
      ctx.beginPath();
      cy.edges().forEach((e) => {
        const a = e.source().position(), b = e.target().position();
        ctx.moveTo(a.x * s + ox, a.y * s + oy);
        ctx.lineTo(b.x * s + ox, b.y * s + oy);
      });
      ctx.stroke();
      cy.nodes().forEach((n) => {
        const p = n.position();
        ctx.fillStyle = n.data("color");
        ctx.fillRect(p.x * s + ox - 1.5, p.y * s + oy - 1.5, 3, 3);
      });
      const ext = cy.extent();
      ctx.strokeStyle = "#8b93ff";
      ctx.lineWidth = 1.2;
      ctx.strokeRect(ext.x1 * s + ox, ext.y1 * s + oy, ext.w * s, ext.h * s);
      (canvas as any)._map = { s, ox, oy };
    });
  }

  useEffect(() => {
    const cy = cyRef.current;
    if (!cy || !minimap) return;
    const fn = () => drawMinimap();
    cy.on("viewport layoutstop position", fn);
    return () => {
      cy.off("viewport layoutstop position", fn);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [minimap]);

  function onMiniClick(e: React.MouseEvent<HTMLCanvasElement>) {
    const cy = cyRef.current;
    const canvas = mini.current;
    const map = (canvas as any)?._map;
    if (!cy || !canvas || !map) return;
    const rect = canvas.getBoundingClientRect();
    const x = ((e.clientX - rect.left) * (canvas.width / rect.width) - map.ox) / map.s;
    const y = ((e.clientY - rect.top) * (canvas.height / rect.height) - map.oy) / map.s;
    const z = cy.zoom();
    cy.pan({ x: cy.width() / 2 - x * z, y: cy.height() / 2 - y * z });
  }

  useImperativeHandle(ref, () => ({
    fit: () => cyRef.current?.fit(undefined, 30),
    zoom: (f) => {
      const cy = cyRef.current;
      if (cy) cy.zoom({ level: cy.zoom() * f, renderedPosition: { x: cy.width() / 2, y: cy.height() / 2 } });
    },
    exportPng: () => cyRef.current?.png({ full: true, scale: 2, bg: "#09090b" }),
    exportSvg: () => {
      const cy = cyRef.current;
      if (!cy || !cy.nodes().length) return undefined;
      const bb = cy.elements().boundingBox();
      const pad = 40;
      const parts: string[] = [];
      cy.edges().forEach((e) => {
        const a = e.source().position(), b = e.target().position();
        parts.push(`<line x1="${a.x}" y1="${a.y}" x2="${b.x}" y2="${b.y}" stroke="${e.data("color")}" stroke-width="1" opacity="0.7"${e.data("lineStyle") !== "solid" ? ' stroke-dasharray="4 3"' : ""}/>`);
      });
      cy.nodes().forEach((n) => {
        const p = n.position();
        const r = n.data("size") / 2;
        parts.push(`<circle cx="${p.x}" cy="${p.y}" r="${r}" fill="${n.data("color")}"/>`);
        parts.push(`<text x="${p.x}" y="${p.y + r + 10}" font-size="9" font-family="Inter, sans-serif" fill="#d4d4d8" text-anchor="middle">${escapeXml(n.data("label"))}</text>`);
      });
      return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${bb.x1 - pad} ${bb.y1 - pad} ${bb.w + pad * 2} ${bb.h + pad * 2}" style="background:#09090b">${parts.join("")}</svg>`;
    },
    highlight: (nodeIds, edgeIds) => {
      const cy = cyRef.current;
      if (!cy) return;
      cy.batch(() => {
        cy.elements().removeClass("highlight faded");
        const ns = cy.nodes().filter((n) => nodeIds.includes(n.id()));
        const es = edgeIds ? cy.edges().filter((e) => edgeIds.includes(e.id())) : ns.edgesWith(ns);
        cy.elements().not(ns).not(es).addClass("faded");
        ns.addClass("highlight");
        es.addClass("highlight");
      });
    },
    clearHighlight: () => cyRef.current?.elements().removeClass("highlight faded"),
    focus: (id) => {
      const cy = cyRef.current;
      const n = cy?.getElementById(id);
      if (cy && n && n.length) {
        cy.animate({ center: { eles: n }, zoom: Math.max(cy.zoom(), 1.1) }, { duration: 250 });
        cy.nodes().unselect();
        n.select();
      }
    },
    relayout: () => {
      const cy = cyRef.current;
      if (cy) cy.layout(layoutOptions(layout, cy.nodes().length)).run();
    },
    cy: () => cyRef.current,
  }));

  return (
    <div className={cn("relative h-full w-full overflow-hidden", className)}>
      {/* Cytoscape forces `position: relative` on its container, so the container gets an explicit 100% size inside an
          absolutely-positioned wrapper. That pins the canvas size to the parent and avoids a resize/scrollbar feedback
          loop (the canvas growing the page, which re-fits the canvas, which toggles scrollbars → "jumping"). */}
      <div className="absolute inset-0 overflow-hidden">
        <div ref={container} className="h-full w-full overflow-hidden" data-testid="graph-canvas" />
      </div>
      {minimap && (
        <canvas ref={mini} width={180} height={120} onClick={onMiniClick}
          className="absolute bottom-3 right-3 h-[120px] w-[180px] cursor-pointer rounded-md border border-border bg-panel/90" />
      )}
    </div>
  );
});

export function GraphLegend({ kinds, edgeTypes }: { kinds: string[]; edgeTypes?: string[] }) {
  return (
    <div className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-muted">
      {kinds.map((k) => (
        <span key={k} className="inline-flex items-center gap-1.5">
          <span className="h-2.5 w-2.5 rounded-sm" style={{ background: KIND_STYLE[k]?.color ?? "#888" }} />
          {KIND_STYLE[k]?.label ?? k}
        </span>
      ))}
      {edgeTypes?.map((t) => (
        <span key={t} className="inline-flex items-center gap-1.5">
          <span className="h-px w-4" style={{ background: EDGE_STYLE[t]?.color ?? "#888", borderTop: EDGE_STYLE[t]?.style !== "solid" ? `1px dashed ${EDGE_STYLE[t]?.color}` : undefined }} />
          {t}
        </span>
      ))}
      <span className="inline-flex items-center gap-1.5"><span className="h-px w-4 border-t border-dotted border-muted" /> heuristic</span>
    </div>
  );
}
