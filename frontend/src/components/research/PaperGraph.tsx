"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { Boxes, RefreshCw, Sparkles, X, Network, GitBranch, ListTree, AlertTriangle } from "lucide-react";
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
  const [size, setSize] = useState({ w: 800, h: 600 });

  // ── Data load ──────────────────────────────────────────────────────────────
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    fetchPaperGraph(projectId)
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
      const g = await buildPaperGraph(projectId);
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
      const text = await explainGraphEdge(projectId, srcId, tgtId);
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
    setOutlineLoading(true);
    try {
      const text = await buildGraphOutline(projectId);
      setOutline(text);
    } catch (e: any) {
      setOutline(`⚠ ${e.message}`);
    } finally {
      setOutlineLoading(false);
    }
  }, [projectId]);

  const nodeLabel = useCallback((n: any) => {
    const c = clusterById.get(n.cluster);
    return `<div style="max-width:260px"><b>${escapeHtml(n.title)}</b><br/>${n.year || "n.d."} · ${n.citations} cites${c ? ` · ${escapeHtml(c.label)}` : ""}</div>`;
  }, [clusterById]);

  const nodeColor = useCallback((n: any) => (n.has_abstract ? n.color : "#9ca3af"), []);
  const nodeVal = useCallback((n: any) => 1 + Math.log10(1 + (n.citations || 0)) * 2 + (n.hub ? 3 : 0), []);
  const linkColor = useCallback((l: any) => (l.type === "citation" ? "#f59e0b" : "rgba(120,120,140,0.35)"), []);
  const linkWidth = useCallback((l: any) => (l.type === "citation" ? 1.5 : 0.4 + (l.weight - 0.6) * 4), []);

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
      <aside style={{ width: 230, flexShrink: 0, borderRight: "1px solid var(--rule)", background: "var(--bg-2)", padding: 12, overflowY: "auto", display: "flex", flexDirection: "column", gap: 14 }}>
        <ToolbarRow>
          <SegBtn active={dims === "3d"} onClick={() => setDims("3d")}><Network size={12} /> 3D</SegBtn>
          <SegBtn active={dims === "2d"} onClick={() => setDims("2d")}><GitBranch size={12} /> 2D</SegBtn>
        </ToolbarRow>

        <div>
          <Label>Edges</Label>
          <Check checked={edgeToggle.similarity} onChange={(v) => setEdgeToggle((t) => ({ ...t, similarity: v }))}>
            Similarity {edgeCounts ? `(${edgeCounts.similarity})` : ""}
          </Check>
          <Check checked={edgeToggle.citation} onChange={(v) => setEdgeToggle((t) => ({ ...t, citation: v }))}>
            Citations {edgeCounts ? `(${edgeCounts.citation})` : ""}
          </Check>
        </div>

        <div>
          <Label>Similarity ≥ {threshold.toFixed(2)}</Label>
          <input type="range" min={0.5} max={0.95} step={0.01} value={threshold}
            onChange={(e) => setThreshold(parseFloat(e.target.value))} style={{ width: "100%" }} />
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
          <ListTree size={13} /> {outlineLoading ? "Drafting…" : "Draft lit-review outline"}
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
        {dims === "3d" ? (
          <ForceGraph3D
            graphData={graphData} width={size.w} height={size.h}
            backgroundColor="rgba(0,0,0,0)"
            nodeLabel={nodeLabel} nodeColor={nodeColor} nodeVal={nodeVal}
            nodeOpacity={0.95} onNodeClick={onNodeClick} onLinkClick={onLinkClick}
            linkColor={linkColor} linkWidth={linkWidth}
            linkDirectionalArrowLength={(l: any) => (l.type === "citation" ? 3 : 0)}
            linkDirectionalArrowRelPos={1}
          />
        ) : (
          <ForceGraph2D
            graphData={graphData} width={size.w} height={size.h}
            nodeLabel={nodeLabel} nodeColor={nodeColor} nodeVal={nodeVal}
            onNodeClick={onNodeClick} onLinkClick={onLinkClick}
            linkColor={linkColor} linkWidth={linkWidth}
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
