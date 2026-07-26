"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { Boxes, RefreshCw, Sparkles, X, Network, GitBranch, ListTree, AlertTriangle, Info, ZoomIn, ZoomOut } from "lucide-react";
import SpriteText from "three-spritetext";
import { useEditorStore } from "@/store/editorStore";
import {
  fetchPaperGraph, buildPaperGraph, explainGraphEdge, buildGraphOutline,
} from "@/lib/api";
import type { PaperGraph as PaperGraphData, GraphNode, GraphEdge } from "@/lib/types";

// react-force-graph touches `window`/WebGL at import time, so it must be loaded
// client-only. Both renderers share the same {nodes, links} data shape.
const ForceGraph3D = dynamic(() => import("react-force-graph-3d"), { ssr: false }) as any;
const ForceGraph2D = dynamic(() => import("react-force-graph-2d"), { ssr: false }) as any;

interface Props {
  projectId: string;
}

type EdgeToggle = { similarity: boolean; citation: boolean };

export default function PaperGraph({ projectId }: Props) {
  const researchPapers = useEditorStore((s) => s.researchPapers);
  // Each chat has its own paper set, so each has its own cached graph.
  const activeConversationId = useEditorStore((s) => s.activeResearchConversationId);
  const abstractById = useMemo(
    () => new Map(researchPapers.map((p) => [p.id, p])),
    [researchPapers],
  );

  const [graph, setGraph] = useState<PaperGraphData | null>(null);
  const [exists, setExists] = useState(false);
  const [stale, setStale] = useState(false);
  const [loading, setLoading] = useState(true);
  const [building, setBuilding] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [dims, setDims] = useState<"3d" | "2d">("3d");
  const [edgeToggle, setEdgeToggle] = useState<EdgeToggle>({ similarity: true, citation: true });
  const [threshold, setThreshold] = useState(0.62);

  const [selectedNode, setSelectedNode] = useState<GraphNode | null>(null);
  const [showFullAbstract, setShowFullAbstract] = useState(false);
  const [selectedEdge, setSelectedEdge] = useState<GraphEdge | null>(null);
  const [edgeExplaining, setEdgeExplaining] = useState(false);

  const [outline, setOutline] = useState<string | null>(null);
  const [outlineLoading, setOutlineLoading] = useState(false);

  const containerRef = useRef<HTMLDivElement | null>(null);
  const fgRef = useRef<any>(null);
  const [size, setSize] = useState({ w: 800, h: 600 });
  // Edge base colour tracks the theme's text colour (--ink), so edges stay dark
  // on light themes and light/white on dark themes. Recomputed on theme change.
  const [edgeInk, setEdgeInk] = useState("rgba(24,24,30,0.55)");

  // ── Data load ──────────────────────────────────────────────────────────────
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    fetchPaperGraph(projectId, activeConversationId)
      .then((r) => {
        if (cancelled) return;
        setGraph(r.graph);
        setExists(r.exists);
        setStale(r.stale);
      })
      .catch((e) => !cancelled && setError(e.message))
      .finally(() => !cancelled && setLoading(false));
    return () => { cancelled = true; };
  }, [projectId]);

  // ── Theme-aware edge colour ──────────────────────────────────────────────────
  useEffect(() => {
    const recompute = () => {
      const ink = getComputedStyle(document.documentElement).getPropertyValue("--ink").trim();
      const rgb = hexToRgb(ink);
      if (rgb) setEdgeInk(`rgba(${rgb.r},${rgb.g},${rgb.b},0.5)`);
    };
    recompute();
    const mo = new MutationObserver(recompute);
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "class"] });
    mo.observe(document.body, { attributes: true, attributeFilter: ["data-theme", "class"] });
    return () => mo.disconnect();
  }, []);

  // ── Container sizing ─────────────────────────────────────────────────────────
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => {
      setSize({ w: el.clientWidth, h: el.clientHeight });
    });
    ro.observe(el);
    setSize({ w: el.clientWidth, h: el.clientHeight });
    return () => ro.disconnect();
  }, [graph]);

  const doBuild = useCallback(async () => {
    setBuilding(true);
    setError(null);
    try {
      const g = await buildPaperGraph(projectId, activeConversationId);
      setGraph(g);
      setExists(true);
      setStale(false);
      setSelectedNode(null);
      setSelectedEdge(null);
      setOutline(null);
    } catch (e: any) {
      setError(e.message || "Build failed");
    } finally {
      setBuilding(false);
    }
  }, [projectId]);

  // ── Graph data for the renderer (filtered by toggles + threshold) ────────────
  const graphData = useMemo(() => {
    if (!graph) return { nodes: [], links: [] };
    const nodes = graph.nodes.map((n) => ({ ...n }));
    const links = graph.edges
      .filter((e) =>
        (e.type === "similarity" && edgeToggle.similarity && e.weight >= threshold) ||
        (e.type === "citation" && edgeToggle.citation),
      )
      .map((e) => ({ ...e }));
    return { nodes, links };
  }, [graph, edgeToggle, threshold]);

  const clusterById = useMemo(
    () => new Map((graph?.clusters || []).map((c) => [c.id, c])),
    [graph],
  );

  const onNodeClick = useCallback((node: any) => {
    setSelectedEdge(null);
    setShowFullAbstract(false);
    setSelectedNode(node as GraphNode);
  }, []);

  const onLinkClick = useCallback(async (link: any) => {
    setSelectedNode(null);
    const srcId = typeof link.source === "object" ? link.source.id : link.source;
    const tgtId = typeof link.target === "object" ? link.target.id : link.target;
    const edge: GraphEdge = { ...link, source: srcId, target: tgtId };
    setSelectedEdge(edge);
    if (edge.explanation) return;
    setEdgeExplaining(true);
    try {
      const text = await explainGraphEdge(projectId, srcId, tgtId, activeConversationId);
      setSelectedEdge((prev) => (prev ? { ...prev, explanation: text } : prev));
      // Cache back into the graph so re-clicks are free.
      setGraph((g) => {
        if (!g) return g;
        const edges = g.edges.map((e) =>
          ({ e, hit: (e.source === srcId && e.target === tgtId) || (e.source === tgtId && e.target === srcId) })
        ).map(({ e, hit }) => (hit ? { ...e, explanation: text } : e));
        return { ...g, edges };
      });
    } catch (e: any) {
      setSelectedEdge((prev) => (prev ? { ...prev, explanation: `⚠ ${e.message}` } : prev));
    } finally {
      setEdgeExplaining(false);
    }
  }, [projectId]);

  const doOutline = useCallback(async () => {
    // Draft once, then reuse. The cached outline lives in the graph JSON and is
    // wiped only when the graph is rebuilt (i.e. when papers change).
    if (graph?.meta?.outline) { setOutline(graph.meta.outline); return; }
    setOutlineLoading(true);
    try {
      const text = await buildGraphOutline(projectId, activeConversationId);
      setOutline(text);
      setGraph((g) => (g ? { ...g, meta: { ...g.meta, outline: text } } : g));
    } catch (e: any) {
      setOutline(`⚠ ${e.message}`);
    } finally {
      setOutlineLoading(false);
    }
  }, [projectId, graph]);

  const doZoom = useCallback((factor: number) => {
    const fg = fgRef.current;
    if (!fg) return;
    if (dims === "2d") {
      fg.zoom(fg.zoom() * factor, 300);
    } else {
      const p = fg.cameraPosition();
      fg.cameraPosition({ x: p.x / factor, y: p.y / factor, z: p.z / factor }, undefined, 300);
    }
  }, [dims]);

  const nodeLabel = useCallback((n: any) => {
    const c = clusterById.get(n.cluster);
    return `<div style="max-width:260px"><b>${escapeHtml(n.title)}</b><br/>${n.year || "n.d."} · ${n.citations} cites${c ? ` · ${escapeHtml(c.label)}` : ""}</div>`;
  }, [clusterById]);

  const nodeColor = useCallback((n: any) => (n.has_abstract ? n.color : "#9ca3af"), []);
  const nodeVal = useCallback((n: any) => 1 + Math.log10(1 + (n.citations || 0)) * 2 + (n.hub ? 3 : 0), []);
  // Citations amber; similarity uses the theme text colour (dark on light themes,
  // light on dark themes) so edges are always visible against the background.
  const linkColor = useCallback((l: any) => (l.type === "citation" ? "#d97706" : edgeInk), [edgeInk]);
  const linkWidth = useCallback((l: any) => (l.type === "citation" ? 2.5 : 1 + (l.weight - 0.6) * 6), []);
  // Hover tooltip on an edge shows the similarity score (or that it's a citation).
  const linkLabel = useCallback((l: any) => (l.type === "citation" ? "citation" : `similarity ${Number(l.weight).toFixed(2)}`), []);

  const shortLabel = (t: string) => { const s = (t || "").trim(); return s.length > 34 ? s.slice(0, 34) + "…" : s; };
  // 3D: a text sprite floating just under each node sphere.
  const nodeThreeObject = useCallback((n: any) => {
    const sprite: any = new SpriteText(shortLabel(n.title));
    sprite.color = "rgba(28,28,34,0.92)";
    sprite.textHeight = 2.6;
    sprite.backgroundColor = "rgba(255,255,255,0.6)";
    sprite.padding = 0.6;
    sprite.position.set(0, -(Math.cbrt(nodeVal(n)) * 3 + 4), 0);
    return sprite;
  }, [nodeVal]);
  // 2D: draw the title under the node after the default circle.
  const nodeCanvasObject = useCallback((n: any, ctx: any, globalScale: number) => {
    const fontSize = 11 / globalScale;
    ctx.font = `${fontSize}px Sans-Serif`;
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.fillStyle = "rgba(28,28,34,0.9)";
    ctx.fillText(shortLabel(n.title), n.x, n.y + 6);
  }, []);

  // ── Render states ────────────────────────────────────────────────────────────
  if (loading) return <Centered>Loading graph…</Centered>;

  if (!exists) {
    return (
      <Centered>
        <div style={{ textAlign: "center", maxWidth: 420 }}>
          <Boxes size={40} style={{ color: "var(--accent)", marginBottom: 12 }} />
          <h3 style={{ fontSize: 16, fontWeight: 700, color: "var(--ink)", marginBottom: 6 }}>
            Visualize your papers as a 3D graph
          </h3>
          <p style={{ fontSize: 13, color: "var(--ink-3)", marginBottom: 18, lineHeight: 1.5 }}>
            Build a connected map of your {researchPapers.length} papers — grouped into
            themes, linked by similarity and citations. One click, one LLM call.
          </p>
          <button className="btn primary" onClick={doBuild} disabled={building || researchPapers.length < 2}>
            {building ? "Building…" : <><Sparkles size={14} /> Build knowledge graph</>}
          </button>
          {researchPapers.length < 2 && (
            <p style={{ fontSize: 12, color: "var(--ink-4)", marginTop: 10 }}>Add at least 2 papers first.</p>
          )}
          {error && <p style={{ color: "var(--danger,#ef4444)", fontSize: 12, marginTop: 10 }}>{error}</p>}
        </div>
      </Centered>
    );
  }

  const gaps = graph?.meta?.gaps || [];
  const edgeCounts = graph?.meta?.edge_counts;

  return (
    <div style={{ display: "flex", width: "100%", height: "100%", overflow: "hidden" }}>
      {/* ── Left: controls ── */}
      <aside style={{ width: 250, flexShrink: 0, borderRight: "1px solid var(--rule)", background: "var(--bg-2)", padding: 12, overflowY: "auto", display: "flex", flexDirection: "column", gap: 14 }}>
        {graph?.meta?.analysis && (
          <div style={{ padding: 10, borderRadius: 8, background: "color-mix(in oklab, var(--accent) 6%, var(--paper))", border: "1px solid color-mix(in oklab, var(--accent) 22%, var(--rule))" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 5, marginBottom: 6 }}>
              <Info size={12} style={{ color: "var(--accent)" }} />
              <span style={{ fontSize: 10.5, fontWeight: 700, letterSpacing: 0.4, textTransform: "uppercase", color: "var(--accent)" }}>How these papers connect</span>
            </div>
            <p style={{ fontSize: 11.5, color: "var(--ink-2)", lineHeight: 1.55, margin: 0 }}>{graph.meta.analysis}</p>
          </div>
        )}
        <ToolbarRow>
          <SegBtn active={dims === "3d"} onClick={() => setDims("3d")}><Network size={12} /> 3D</SegBtn>
          <SegBtn active={dims === "2d"} onClick={() => setDims("2d")}><GitBranch size={12} /> 2D</SegBtn>
        </ToolbarRow>

        <div>
          <Label>Edges</Label>
          <Check checked={edgeToggle.similarity} onChange={(v) => setEdgeToggle((t) => ({ ...t, similarity: v }))}>
            <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
              <span style={{ width: 14, height: 2, background: edgeInk, borderRadius: 2 }} />
              Similarity {edgeCounts ? `(${edgeCounts.similarity})` : ""}
            </span>
          </Check>
          <p style={{ fontSize: 10.5, color: "var(--ink-4)", lineHeight: 1.4, margin: "1px 0 7px 22px" }}>
            Papers with closely related abstracts — a content/topic overlap the model measures. Not a real-world link.
          </p>
          <Check checked={edgeToggle.citation} onChange={(v) => setEdgeToggle((t) => ({ ...t, citation: v }))}>
            <span style={{ display: "inline-flex", alignItems: "center", gap: 5 }}>
              <span style={{ width: 14, height: 2, background: "#d97706", borderRadius: 2 }} />
              Citations {edgeCounts ? `(${edgeCounts.citation})` : ""}
            </span>
          </Check>
          <p style={{ fontSize: 10.5, color: "var(--ink-4)", lineHeight: 1.4, margin: "1px 0 0 22px" }}>
            One paper directly references (cites) the other — a factual link from its bibliography. Arrow points to the cited paper.
          </p>
        </div>

        <div>
          <Label>Similarity ≥ {threshold.toFixed(2)}</Label>
          <input type="range" min={0.5} max={0.95} step={0.01} value={threshold}
            onChange={(e) => setThreshold(parseFloat(e.target.value))} style={{ width: "100%" }} />
          <p style={{ fontSize: 10.5, color: "var(--ink-4)", lineHeight: 1.4, margin: "5px 0 0" }}>
            Higher = fewer, stronger links (only closely-related papers connect). Lower = more, looser links.
          </p>
        </div>

        <div>
          <Label>Themes</Label>
          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            {(graph?.clusters || []).map((c) => (
              <div key={c.id} title={c.summary} style={{ display: "flex", alignItems: "center", gap: 7, fontSize: 11.5, color: "var(--ink-2)" }}>
                <span style={{ width: 10, height: 10, borderRadius: 3, background: c.color, flexShrink: 0 }} />
                <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{c.label} · {c.size}</span>
              </div>
            ))}
          </div>
        </div>

        {gaps.length > 0 && (
          <div>
            <Label><AlertTriangle size={11} style={{ display: "inline", verticalAlign: "-1px" }} /> Possible gaps</Label>
            <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
              {gaps.slice(0, 4).map((g, i) => (
                <div key={i} style={{ fontSize: 11, color: "var(--ink-3)", lineHeight: 1.35 }}>
                  “{g.a_label}” ↔ “{g.b_label}” — no direct links
                </div>
              ))}
            </div>
          </div>
        )}

        <button className="btn ghost" onClick={doOutline} disabled={outlineLoading} style={{ justifyContent: "center", fontSize: 12 }}>
          <ListTree size={13} /> {outlineLoading ? "Drafting…" : graph?.meta?.outline ? "View lit-review outline" : "Draft lit-review outline"}
        </button>

        <button className="btn ghost" onClick={doBuild} disabled={building} style={{ justifyContent: "center", fontSize: 12 }}>
          <RefreshCw size={13} /> {building ? "Rebuilding…" : "Rebuild"}
        </button>
      </aside>

      {/* ── Center: the graph ── */}
      <div ref={containerRef} style={{ flex: 1, position: "relative", overflow: "hidden", background: "var(--paper)" }}>
        {stale && (
          <div style={{ position: "absolute", top: 10, left: "50%", transform: "translateX(-50%)", zIndex: 5, display: "flex", alignItems: "center", gap: 10, padding: "6px 12px", borderRadius: 8, background: "color-mix(in oklab, var(--accent) 12%, var(--paper))", border: "1px solid color-mix(in oklab, var(--accent) 30%, var(--rule))", fontSize: 12, color: "var(--ink-2)", boxShadow: "var(--shadow-1)" }}>
            Papers changed since this graph was built.
            <button className="btn primary sm" onClick={doBuild} disabled={building}>{building ? "…" : "Rebuild"}</button>
          </div>
        )}
        {/* Zoom controls */}
        <div style={{ position: "absolute", right: 12, bottom: 12, zIndex: 5, display: "flex", flexDirection: "column", gap: 6 }}>
          <button className="btn ghost icon" title="Zoom in" onClick={() => doZoom(1.3)}
            style={{ background: "var(--paper)", border: "1px solid var(--rule)", boxShadow: "var(--shadow-1)" }}>
            <ZoomIn size={16} />
          </button>
          <button className="btn ghost icon" title="Zoom out" onClick={() => doZoom(1 / 1.3)}
            style={{ background: "var(--paper)", border: "1px solid var(--rule)", boxShadow: "var(--shadow-1)" }}>
            <ZoomOut size={16} />
          </button>
        </div>
        {dims === "3d" ? (
          <ForceGraph3D
            ref={fgRef}
            graphData={graphData} width={size.w} height={size.h}
            backgroundColor="rgba(0,0,0,0)"
            nodeLabel={nodeLabel} nodeColor={nodeColor} nodeVal={nodeVal}
            nodeOpacity={0.95} nodeThreeObject={nodeThreeObject} nodeThreeObjectExtend={true}
            onNodeClick={onNodeClick} onLinkClick={onLinkClick}
            linkColor={linkColor} linkWidth={linkWidth} linkLabel={linkLabel}
            linkOpacity={0.7} linkHoverPrecision={8}
            linkDirectionalArrowLength={(l: any) => (l.type === "citation" ? 3 : 0)}
            linkDirectionalArrowRelPos={1}
          />
        ) : (
          <ForceGraph2D
            ref={fgRef}
            graphData={graphData} width={size.w} height={size.h}
            nodeLabel={nodeLabel} nodeColor={nodeColor} nodeVal={nodeVal}
            nodeCanvasObject={nodeCanvasObject} nodeCanvasObjectMode={() => "after"}
            onNodeClick={onNodeClick} onLinkClick={onLinkClick}
            linkColor={linkColor} linkWidth={linkWidth} linkLabel={linkLabel}
            linkHoverPrecision={8}
            linkDirectionalArrowLength={(l: any) => (l.type === "citation" ? 3 : 0)}
            linkDirectionalArrowRelPos={1}
          />
        )}
      </div>

      {/* ── Right: detail panel (node abstract or edge explanation) ── */}
      {(selectedNode || selectedEdge) && (
        <aside style={{ width: 320, flexShrink: 0, borderLeft: "1px solid var(--rule)", background: "var(--bg-2)", padding: 16, overflowY: "auto" }}>
          <button className="btn ghost icon" onClick={() => { setSelectedNode(null); setSelectedEdge(null); }} style={{ float: "right" }}><X size={14} /></button>

          {selectedNode && (() => {
            const paper = abstractById.get(selectedNode.id);
            const cluster = clusterById.get(selectedNode.cluster);
            const abstract = paper?.abstract || "";
            return (
              <div>
                {cluster && (
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 5, fontSize: 11, fontWeight: 600, color: cluster.color, marginBottom: 8 }}>
                    <span style={{ width: 8, height: 8, borderRadius: 2, background: cluster.color }} /> {cluster.label}
                  </span>
                )}
                <h3 style={{ fontSize: 14, fontWeight: 700, color: "var(--ink)", lineHeight: 1.35, marginBottom: 6 }}>{selectedNode.title}</h3>
                <p style={{ fontSize: 12, color: "var(--ink-3)", marginBottom: 4 }}>{selectedNode.authors || "Unknown authors"}</p>
                <p style={{ fontSize: 11.5, color: "var(--ink-4)", marginBottom: 12 }}>
                  {selectedNode.venue || "—"} · {selectedNode.year || "n.d."} · {selectedNode.citations} citations
                  {selectedNode.hub && <span style={{ color: "var(--accent)" }}> · hub</span>}
                  {selectedNode.isolated && <span style={{ color: "var(--ink-4)" }}> · isolated</span>}
                </p>
                <Label>Abstract</Label>
                {abstract ? (
                  <p style={{ fontSize: 12.5, color: "var(--ink-2)", lineHeight: 1.55, whiteSpace: "pre-wrap" }}>
                    {showFullAbstract || abstract.length <= 320 ? abstract : abstract.slice(0, 320) + "…"}
                    {abstract.length > 320 && (
                      <button onClick={() => setShowFullAbstract((v) => !v)} style={{ marginLeft: 6, color: "var(--accent)", background: "none", border: "none", cursor: "pointer", fontSize: 12 }}>
                        {showFullAbstract ? "less" : "more"}
                      </button>
                    )}
                  </p>
                ) : (
                  <p style={{ fontSize: 12, color: "var(--ink-4)", fontStyle: "italic" }}>No abstract available.</p>
                )}
              </div>
            );
          })()}

          {selectedEdge && (() => {
            const src = abstractById.get(selectedEdge.source);
            const tgt = abstractById.get(selectedEdge.target);
            return (
              <div>
                <Label>{selectedEdge.type === "citation" ? "Citation link" : `Similarity ${selectedEdge.weight.toFixed(2)}`}</Label>
                <p style={{ fontSize: 12.5, color: "var(--ink-2)", lineHeight: 1.4, marginBottom: 6 }}><b>A.</b> {src?.title || selectedEdge.source}</p>
                <p style={{ fontSize: 12.5, color: "var(--ink-2)", lineHeight: 1.4, marginBottom: 14 }}><b>B.</b> {tgt?.title || selectedEdge.target}</p>
                <Label>Why they're related</Label>
                {edgeExplaining ? (
                  <p style={{ fontSize: 12.5, color: "var(--ink-4)", fontStyle: "italic" }}>Analyzing…</p>
                ) : (
                  <p style={{ fontSize: 12.5, color: "var(--ink-2)", lineHeight: 1.55 }}>{selectedEdge.explanation || "—"}</p>
                )}
              </div>
            );
          })()}
        </aside>
      )}

      {/* ── Outline modal ── */}
      {outline !== null && (
        <div onClick={() => setOutline(null)} style={{ position: "fixed", inset: 0, background: "rgba(0,0,0,0.4)", zIndex: 50, display: "flex", alignItems: "center", justifyContent: "center", padding: 24 }}>
          <div onClick={(e) => e.stopPropagation()} style={{ width: "min(720px, 100%)", maxHeight: "80vh", overflow: "auto", background: "var(--paper)", border: "1px solid var(--rule)", borderRadius: 12, padding: 24, boxShadow: "var(--shadow-2)" }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 12 }}>
              <h3 style={{ fontSize: 15, fontWeight: 700, color: "var(--ink)" }}>Literature-review outline</h3>
              <button className="btn ghost icon" onClick={() => setOutline(null)}><X size={16} /></button>
            </div>
            <pre style={{ whiteSpace: "pre-wrap", fontFamily: "inherit", fontSize: 13, color: "var(--ink-2)", lineHeight: 1.6, margin: 0 }}>{outline}</pre>
          </div>
        </div>
      )}
    </div>
  );
}

// ── Small styling helpers (kept local; match inline-style conventions elsewhere) ──
function Centered({ children }: { children: React.ReactNode }) {
  return <div style={{ width: "100%", height: "100%", display: "flex", alignItems: "center", justifyContent: "center", color: "var(--ink-3)", fontSize: 13 }}>{children}</div>;
}
function Label({ children }: { children: React.ReactNode }) {
  return <div style={{ fontSize: 10.5, fontWeight: 700, letterSpacing: 0.4, textTransform: "uppercase", color: "var(--ink-4)", marginBottom: 6 }}>{children}</div>;
}
function ToolbarRow({ children }: { children: React.ReactNode }) {
  return <div style={{ display: "inline-flex", padding: 3, gap: 2, border: "1px solid var(--rule)", background: "var(--bg-2)", borderRadius: 9 }}>{children}</div>;
}
function SegBtn({ active, onClick, children }: { active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button onClick={onClick} style={{ appearance: "none", border: "none", cursor: "pointer", padding: "5px 11px", borderRadius: 6, fontSize: 11.5, fontWeight: 600, display: "inline-flex", alignItems: "center", gap: 5, background: active ? "var(--paper)" : "transparent", color: active ? "var(--ink)" : "var(--ink-3)", boxShadow: active ? "var(--shadow-1)" : "none", transition: "all .15s" }}>
      {children}
    </button>
  );
}
function Check({ checked, onChange, children }: { checked: boolean; onChange: (v: boolean) => void; children: React.ReactNode }) {
  return (
    <label style={{ display: "flex", alignItems: "center", gap: 7, fontSize: 12, color: "var(--ink-2)", cursor: "pointer", padding: "2px 0" }}>
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      {children}
    </label>
  );
}
function escapeHtml(s: string): string {
  return (s || "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c] as string));
}
function hexToRgb(hex: string): { r: number; g: number; b: number } | null {
  const m = hex.replace("#", "").trim();
  if (/^[0-9a-fA-F]{6}$/.test(m)) {
    return { r: parseInt(m.slice(0, 2), 16), g: parseInt(m.slice(2, 4), 16), b: parseInt(m.slice(4, 6), 16) };
  }
  if (/^[0-9a-fA-F]{3}$/.test(m)) {
    return { r: parseInt(m[0] + m[0], 16), g: parseInt(m[1] + m[1], 16), b: parseInt(m[2] + m[2], 16) };
  }
  return null;
}
