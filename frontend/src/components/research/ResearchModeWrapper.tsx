"use client";

import { useState } from "react";
import { Panel, Group, Separator } from "react-resizable-panels";
import { Sparkles, BookOpen, FileText, Download, Search, Boxes } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import PaperLibrary from "./PaperLibrary";
import ResearchEditor from "./ResearchEditor";
import ResearchChat from "./ResearchChat";
import ReadMode from "./ReadMode";
import PaperSearchPanel from "./PaperSearchPanel";
import PaperGraph from "./PaperGraph";

interface Props {
  projectId: string;
}

export default function ResearchModeWrapper({ projectId }: Props) {
  const [subMode, setSubMode] = useState<"research" | "search" | "read" | "visualize">("research");
  const [readingPaperId, setReadingPaperId] = useState<string | null>(null);
  const [highlightPaperId, setHighlightPaperId] = useState<string | null>(null);
  const { currentProjectName, researchPapers } = useEditorStore();

  const paperCount = researchPapers.length;

  return (
    <div style={{ display: "flex", flexDirection: "column", width: "100%", height: "100%", overflow: "hidden" }}>
      {/* Research TopBar — breadcrumb + Research|Read toggle */}
      <header style={{
        height: 44, display: "flex", alignItems: "center", padding: "0 16px",
        borderBottom: "1px solid var(--rule)", background: "var(--bg-2)", gap: 14, flexShrink: 0,
      }}>
        {/* Breadcrumb */}
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ color: "var(--ink-4)", fontSize: 13 }}>Research</span>
          <span style={{ color: "var(--ink-4)" }}>/</span>
          <span style={{ fontSize: 13, fontWeight: 600, color: "var(--ink)" }}>
            {currentProjectName || "Untitled"}
          </span>
        </div>

        <div style={{ flex: 1 }} />

        {/* Research | Read toggle */}
        <div style={{
          display: "inline-flex", padding: 3, gap: 2,
          border: "1px solid var(--rule)", background: "var(--bg-2)", borderRadius: 9,
        }}>
          <button
            onClick={() => setSubMode("research")}
            style={{
              appearance: "none", border: "none", cursor: "pointer",
              padding: "5px 11px", borderRadius: 6, fontSize: 11.5, fontWeight: 600,
              display: "inline-flex", alignItems: "center", gap: 5,
              background: subMode === "research" ? "var(--paper)" : "transparent",
              color: subMode === "research" ? "var(--ink)" : "var(--ink-3)",
              boxShadow: subMode === "research" ? "var(--shadow-1)" : "none",
              transition: "all .15s",
            }}
          >
            <Sparkles size={12} /> Research
          </button>
          <button
            onClick={() => setSubMode("read")}
            style={{
              appearance: "none", border: "none", cursor: "pointer",
              padding: "5px 11px", borderRadius: 6, fontSize: 11.5, fontWeight: 600,
              display: "inline-flex", alignItems: "center", gap: 5,
              background: subMode === "read" ? "var(--paper)" : "transparent",
              color: subMode === "read" ? "var(--ink)" : "var(--ink-3)",
              boxShadow: subMode === "read" ? "var(--shadow-1)" : "none",
              transition: "all .15s",
            }}
          >
            <BookOpen size={12} /> Read
          </button>
          <button
            onClick={() => setSubMode("search")}
            style={{
              appearance: "none", border: "none", cursor: "pointer",
              padding: "5px 11px", borderRadius: 6, fontSize: 11.5, fontWeight: 600,
              display: "inline-flex", alignItems: "center", gap: 5,
              background: subMode === "search" ? "var(--paper)" : "transparent",
              color: subMode === "search" ? "var(--ink)" : "var(--ink-3)",
              boxShadow: subMode === "search" ? "var(--shadow-1)" : "none",
              transition: "all .15s",
            }}
          >
            <Search size={12} /> Search
          </button>
          <button
            onClick={() => setSubMode("visualize")}
            style={{
              appearance: "none", border: "none", cursor: "pointer",
              padding: "5px 11px", borderRadius: 6, fontSize: 11.5, fontWeight: 600,
              display: "inline-flex", alignItems: "center", gap: 5,
              background: subMode === "visualize" ? "var(--paper)" : "transparent",
              color: subMode === "visualize" ? "var(--ink)" : "var(--ink-3)",
              boxShadow: subMode === "visualize" ? "var(--shadow-1)" : "none",
              transition: "all .15s",
            }}
          >
            <Boxes size={12} /> Visualize
          </button>
        </div>

        <div style={{ flex: 1 }} />

        {/* Paper count + export */}
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{
            display: "inline-flex", alignItems: "center", gap: 5,
            padding: "2px 8px", borderRadius: 99, fontSize: 11, fontWeight: 500,
            background: "color-mix(in oklab, var(--accent) 8%, transparent)",
            border: "1px solid color-mix(in oklab, var(--accent) 25%, var(--rule))",
            color: "var(--accent)", fontFamily: "var(--font-mono)",
          }}>
            <FileText size={11} /> {paperCount} papers
          </span>
          <button className="btn ghost icon" title="Export"><Download size={14} /></button>
        </div>
      </header>

      {/* Content area */}
      {subMode === "read" ? (
        <div className="flex-1 flex overflow-hidden">

          <ReadMode
            paperId={readingPaperId}
            projectId={projectId}
            onBack={() => setSubMode("research")}
            onSelectPaper={(id) => setReadingPaperId(id)}
          />
        </div>
      ) : subMode === "search" ? (
        <div className="flex-1 overflow-hidden">
          <PaperSearchPanel projectId={projectId} />
        </div>
      ) : subMode === "visualize" ? (
        <div className="flex-1 overflow-hidden">
          <PaperGraph projectId={projectId} />
        </div>
      ) : (
        <div className="flex-1 overflow-hidden">
          <Group orientation="horizontal">
            <Panel defaultSize={25} minSize={15}>
              <PaperLibrary projectId={projectId} highlightPaperId={highlightPaperId} />
            </Panel>

            <Separator
              className="w-1 transition-colors hover:bg-[var(--accent-2)]"
              style={{ backgroundColor: "var(--rule)" }}
            />

            <Panel defaultSize={50} minSize={25}>
              <ResearchEditor projectId={projectId} />
            </Panel>

            <Separator
              className="w-1 transition-colors hover:bg-[var(--accent-2)]"
              style={{ backgroundColor: "var(--rule)" }}
            />

            <Panel defaultSize={25} minSize={18}>
              <ResearchChat
                projectId={projectId}
                onCitationClick={(paperId) => {
                  setHighlightPaperId(paperId);
                  // Reset after a tick so clicking the same paper again re-triggers the effect
                  setTimeout(() => setHighlightPaperId(null), 100);
                }}
              />
            </Panel>
          </Group>
        </div>
      )}
    </div>
  );
}
