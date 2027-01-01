"use client";

import { useEffect, useState, useRef } from "react";
import { Play, Download, PanelLeft, LogOut, LayoutDashboard, Loader2, ChevronDown, Sparkles, Check, FlaskConical, Settings, Brain, Zap, Scale, FileText, Presentation, RotateCcw } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEditorStore } from "@/store/editorStore";
import { useCompilation } from "@/hooks/useCompilation";
import { useEntitlements } from "@/hooks/useEntitlements";
import { fetchPdfBlobUrl } from "@/lib/api";
// useCompilation now sends compile_request via WS; result arrives via
// compile_status broadcast handled in useWebSocket.ts.
import { AVAILABLE_MODELS } from "@/lib/types";
import { LOCAL_MODE } from "@/lib/env";
import { useLocalSettings } from "@/lib/localApi";
import { SOURCE_CONTROL_ENABLED } from "@/lib/features";
import DraftStatusChip from "@/components/DraftStatusChip";
import PeerCompileHint from "@/components/PeerCompileHint";
import PresenceStack from "@/components/PresenceStack";
import PushModal from "@/components/PushModal";
import ShareModal from "@/components/ShareModal";
import SkillsModal from "@/components/SkillsModal";
import TokenUsageDropdown from "@/components/TokenUsageDropdown";
import EditorSettingsMenu from "@/components/EditorSettingsMenu";
import MenuBar from "@/components/MenuBar";

// 3-bar network-strength indicator. Used twice per dropdown row (reasoning
// + speed) so users can pick by trade-off, not just by tier+price.
function SignalBar({ score, dim = false }: { score: 1 | 2 | 3; dim?: boolean }) {
  const lit = dim ? "var(--ink-4)" : "var(--ok)";
  const off = "color-mix(in oklab, var(--ink) 18%, transparent)";
  return (
    <span style={{ display: "inline-flex", alignItems: "flex-end", gap: 1.5, height: 10 }}>
      {[1, 2, 3].map(n => (
        <span key={n} style={{
          width: 2.5,
          height: n === 1 ? 4 : n === 2 ? 7 : 10,
          background: n <= score ? lit : off,
          borderRadius: 1,
        }} />
      ))}
    </span>
  );
}

// How the model dropdown orders its rows. "optimal" balances both axes
// (intelligence + speed), "intelligence" leads with reasoningScore, "latency"
// leads with speedScore (highest = fastest / lowest latency). Disabled models
// always sink to the bottom regardless of the chosen sort.
type ModelSort = "optimal" | "intelligence" | "latency";
// Under the "Optimal" sort this model is pinned to the very top as the
// recommended balanced pick (it's also the default selectedModel), ahead of
// what its raw intelligence+speed total would earn it.
const OPTIMAL_PIN_MODEL_ID = "deepseek/deepseek-v4-flash-0731";
// Plan-tier ranking for model gating. A model is locked when the user's tier
// rank is below the model's `minTier` rank. Mirrors backend entitlements
// _TIER_RANK / MODEL_MIN_TIER. Models without an explicit minTier default to
// "plus" (paid-only) — matching the backend's _DEFAULT_MODEL_MIN_TIER.
const TIER_RANK: Record<string, number> = { free: 0, plus: 1, pro: 2, unlimited: 3 };
// Human-readable plan label shown subtly near the user's avatar.
const PLAN_LABEL: Record<string, string> = { free: "Free", plus: "Plus", pro: "Pro", unlimited: "Dev" };
const SORT_OPTIONS: { key: ModelSort; label: string; Icon: typeof Brain; title: string }[] = [
  { key: "optimal", label: "Optimal", Icon: Scale, title: "Best balance of intelligence and speed" },
  { key: "intelligence", label: "Intelligence", Icon: Brain, title: "Smartest models first" },
  { key: "latency", label: "Latency", Icon: Zap, title: "Fastest (lowest-latency) models first" },
];

export default function Toolbar() {
  // Every request goes to the one Ollama model, so there is nothing to pick from.
  const { data: localSettings } = useLocalSettings();
  const localModel = localSettings?.provider === "ollama" ? localSettings.ollama_model : null;
  const {
    compilationStatus, isDirty, wsConnected, theme, setTheme,
    toggleSidebar, sidebarOpen, user, logout, currentProjectId, currentProjectName,
    selectedModel, setSelectedModel, isAgentProcessing,
    myRole, showPushModal, setShowPushModal, showShareModal, setShowShareModal,
    showSkillsModal, setShowSkillsModal,
    appMode, setAppMode, setReviewPhase, currentProjectKind,
  } = useEditorStore();
  // A deck and a paper share this whole editor, so the only thing telling them
  // apart is this chip and the compile-button label. Pre-ppt projects have no
  // kind — they're papers.
  const isDeck = currentProjectKind === "ppt";
  const [modelDropdownOpen, setModelDropdownOpen] = useState(false);
  const [modelSort, setModelSort] = useState<ModelSort>("optimal");
  const [userMenuOpen, setUserMenuOpen] = useState(false);
  const [pdfToast, setPdfToast] = useState<string | null>(null);
  const dropdownRef = useRef<HTMLDivElement>(null);
  const userMenuRef = useRef<HTMLDivElement>(null);

  // Close dropdowns on outside click
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(e.target as Node)) {
        setModelDropdownOpen(false);
      }
      if (userMenuRef.current && !userMenuRef.current.contains(e.target as Node)) {
        setUserMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, []);

  const router = useRouter();
  const { compile, stopCompile } = useCompilation();
  const remoteCompilerName = useEditorStore((s) => s.remoteCompilerName);
  const isCompiling = compilationStatus === "compiling";
  const isActive = isCompiling || isAgentProcessing;

  // Plan/role-derived flags. canUseAI gates the model selector (no point in
  // picking a model if AI is locked); canCompile already encodes role here
  // so we keep the existing variable name for the compile button.
  const { canUseAI, aiTooltip, plan } = useEntitlements();

  const canCompile = myRole === "owner" || myRole === "editor";

  // Cmd+S / Ctrl+S → compile (owners and editors only)
  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "s") {
        e.preventDefault();
        if (appMode === "writing" && !isCompiling && canCompile) compile();
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [compile, isCompiling, appMode, canCompile]);

  // Apply theme on mount and change
  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme === "light" ? "" : theme);
  }, [theme]);

  return (
    <>
    <div
      className="flex items-center justify-between px-3 py-2 border-b relative"
      style={{ backgroundColor: "var(--bg-2)", borderColor: "var(--rule)" }}
    >
      {/* Prism bar during active work */}
      {isActive && (
        <div className="prism-bar absolute bottom-0 left-0 right-0" style={{ borderRadius: 0 }} />
      )}

      <div className="flex items-center gap-2">
        <button
          onClick={() => router.push("/dashboard")}
          className="btn ghost icon"
          title="Back to projects"
        >
          <LayoutDashboard size={16} />
        </button>
        <button
          onClick={toggleSidebar}
          className="btn icon"
          style={{
            background: sidebarOpen ? "var(--accent)" : undefined,
            color: sidebarOpen ? "white" : undefined,
            borderColor: sidebarOpen ? "var(--accent)" : undefined,
          }}
          title="Toggle file sidebar"
        >
          <PanelLeft size={16} />
        </button>

        <div className="w-px h-4 mx-1" style={{ background: "var(--rule)" }} />

        {/* Brand mark */}
        <div className="mark">
          <div className="mark-glyph" style={{ width: 22, height: 22, borderRadius: 6, fontSize: 15 }}>
            <span>C</span>
          </div>
          <span style={{ fontFamily: "var(--font-serif)", fontSize: 15, color: "var(--ink-2)" }}>
            ai<em style={{ fontStyle: "italic", color: "var(--ink-3)" }}>·latex</em>
          </span>
        </div>

        <div className="w-px h-4 mx-1" style={{ background: "var(--rule)" }} />

        {/* App menu bar (File / Edit / View / Help) — data-driven, extensible */}
        <MenuBar />

        <div className="w-px h-4 mx-1" style={{ background: "var(--rule)" }} />

        {/* Writing / Review mode toggle (hidden in research mode) */}
        {appMode !== "research" && <div style={{ display: "flex", border: "1px solid var(--rule)", borderRadius: 8, overflow: "hidden", padding: 2, gap: 2, background: "var(--bg)" }}>
          <button
            onClick={() => setAppMode("writing")}
            style={{
              padding: "3px 10px", borderRadius: 6, border: "none", cursor: "pointer",
              fontSize: 12, fontWeight: 600,
              background: appMode !== "review" ? "var(--bg-2)" : "transparent",
              color: appMode !== "review" ? "var(--ink)" : "var(--ink-3)",
              boxShadow: appMode !== "review" ? "0 1px 2px rgba(0,0,0,.06)" : "none",
              transition: "all .12s",
            }}
          >
            Writing
          </button>
          <button
            onClick={() => setAppMode("review")}
            style={{
              padding: "3px 10px", borderRadius: 6, border: "none", cursor: "pointer",
              fontSize: 12, fontWeight: 600, display: "flex", alignItems: "center", gap: 5,
              background: appMode === "review" ? "color-mix(in oklab, var(--accent-3) 15%, var(--bg-2))" : "transparent",
              color: appMode === "review" ? "var(--accent-3)" : "var(--ink-3)",
              boxShadow: appMode === "review" ? "0 1px 2px rgba(0,0,0,.06)" : "none",
              transition: "all .12s",
            }}
          >
            <FlaskConical size={12} />
            Review
          </button>
        </div>}

        {/* Kind chip — the only thing distinguishing a deck from a paper at a
            glance, since both open into the identical editor. Writing mode only:
            in review mode the project is being read as a manuscript regardless. */}
        {appMode === "writing" && currentProjectKind && (
          <span
            className="chip"
            title={isDeck ? "Beamer slide deck" : "LaTeX paper"}
            style={{
              display: "inline-flex", alignItems: "center", gap: 4,
              color: isDeck ? "var(--accent-2)" : "var(--ink-3)",
              borderColor: isDeck
                ? "color-mix(in oklab, var(--accent-2) 35%, var(--rule))"
                : "var(--rule)",
            }}
          >
            {isDeck ? <Presentation size={11} /> : <FileText size={11} />}
            {isDeck ? "PPT" : "Paper"}
          </span>
        )}

        {isDirty && appMode !== "review" && (
          <span className="chip" style={{ color: "var(--warn)", borderColor: "color-mix(in oklab, var(--warn) 30%, var(--rule))" }}>
            unsaved
          </span>
        )}

        {SOURCE_CONTROL_ENABLED && currentProjectId && (
          <DraftStatusChip
            onPush={() => setShowPushModal(true)}
          />
        )}
      </div>

      <div className="flex items-center gap-2">
        {/* Connection status */}
        <div className="chip" style={{ gap: 6 }}>
          <span
            style={{
              width: 6, height: 6, borderRadius: "50%", display: "inline-block",
              background: wsConnected ? "var(--ok)" : "var(--err)",
              boxShadow: wsConnected ? "0 0 0 2px color-mix(in oklab, var(--ok) 25%, transparent)" : undefined,
            }}
          />
          <span>{wsConnected ? "Connected" : "Disconnected"}</span>
        </div>

        {/* Peer-compile hint — only renders when a collaborator just compiled. */}
        <PeerCompileHint />

        {/* Model selector (writing + research modes — hidden in review).
            Disabled — not hidden — when !canUseAI so non-paid users / wrong-role
            users see the affordance but get an upsell tooltip. Picking a model
            with AI locked would be useless, so we block opening the dropdown
            entirely. */}
        {appMode !== "review" && localModel && (
          <button className="btn sm" style={{ gap: 6 }} title="Runs in Ollama. Change it in Settings." onClick={() => router.push("/settings")}>
            <Sparkles size={13} style={{ color: "var(--accent)" }} />
            {localModel}
          </button>
        )}
        {appMode !== "review" && !localModel && <div className="relative" ref={dropdownRef}>
          <button
            onClick={() => { if (canUseAI) setModelDropdownOpen(!modelDropdownOpen); }}
            disabled={!canUseAI}
            title={!canUseAI ? aiTooltip : undefined}
            className="btn sm"
            style={{ gap: 6, opacity: canUseAI ? 1 : 0.5, cursor: canUseAI ? "pointer" : "not-allowed" }}
          >
            <Sparkles size={13} style={{ color: "var(--accent)" }} />
            {AVAILABLE_MODELS.find(m => m.id === selectedModel)?.name || "Select Model"}
            <ChevronDown size={12} style={{ color: "var(--ink-3)" }} />
          </button>

          {canUseAI && modelDropdownOpen && (
            <div
              className="card absolute right-0 top-full mt-1 w-96 z-50 animate-fadeIn overflow-hidden"
              style={{ padding: 0 }}
            >
              {/* Header: legend (what the two per-row gauges mean) + the sort
                  control. The Brain gauge reads intelligence, the Zap gauge
                  reads speed; the sort picks which axis orders the list. */}
              <div style={{ padding: "8px 10px", borderBottom: "1px solid var(--rule)", display: "flex", flexDirection: "column", gap: 7 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 14, fontSize: 10, color: "var(--ink-3)" }}>
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                    <Brain size={11} /> Intelligence
                  </span>
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                    <Zap size={11} /> Speed
                  </span>
                </div>
                <div style={{ display: "flex", border: "1px solid var(--rule)", borderRadius: 7, overflow: "hidden", padding: 2, gap: 2, background: "var(--bg)" }}>
                  {SORT_OPTIONS.map(({ key, label, Icon, title }) => {
                    const active = modelSort === key;
                    return (
                      <button
                        key={key}
                        type="button"
                        onClick={() => setModelSort(key)}
                        title={title}
                        style={{
                          flex: 1, display: "inline-flex", alignItems: "center", justifyContent: "center", gap: 4,
                          padding: "4px 6px", borderRadius: 5, border: "none", cursor: "pointer",
                          fontSize: 11, fontWeight: 600, whiteSpace: "nowrap",
                          background: active ? "var(--bg-2)" : "transparent",
                          color: active ? "var(--ink)" : "var(--ink-3)",
                          boxShadow: active ? "0 1px 2px rgba(0,0,0,.06)" : "none",
                          transition: "all .12s",
                        }}
                      >
                        <Icon size={11} /> {label}
                      </button>
                    );
                  })}
                </div>
              </div>
              {/* Enabled models first; within them, the chosen sort orders by
                  intelligence, latency (highest speedScore = fastest), or the
                  two combined. Disabled rows always sink to the bottom.
                  `hideInModes` entries are filtered out entirely so they don't
                  clutter the dropdown for a mode that doesn't support them. */}
              {AVAILABLE_MODELS
                .filter(model => !model.hideInModes?.includes(appMode))
                .map(model => {
                  const modeLocked = !!model.disabledInModes?.includes(appMode);
                  // Tier gate: lock when the user's plan rank is below the
                  // model's required minTier (defaults to "plus"). Mirrors the
                  // backend model→tier map; the backend re-checks server-side.
                  const minTier = model.minTier ?? "plus";
                  const planLocked = (TIER_RANK[plan] ?? 0) < (TIER_RANK[minTier] ?? 1);
                  const isDisabled = !!model.disabled || modeLocked || planLocked;
                  const disabledLabel = model.disabled
                    ? "Coming soon"
                    : modeLocked
                      ? "Unavailable in this mode"
                      : planLocked
                        ? (minTier === "pro" ? "Available in Pro" : "Available in Plus / Pro")
                        : null;
                  return { model, isDisabled, disabledLabel };
                })
                .sort((a, b) => {
                  if (a.isDisabled !== b.isDisabled) return a.isDisabled ? 1 : -1;
                  const ar = a.model.reasoningScore ?? 0, as_ = a.model.speedScore ?? 0;
                  const br = b.model.reasoningScore ?? 0, bs = b.model.speedScore ?? 0;
                  if (modelSort === "intelligence") return br - ar || bs - as_;
                  if (modelSort === "latency") return bs - as_ || br - ar;
                  // optimal: pin the recommended pick on top, then combined
                  // total with intelligence breaking ties.
                  const aPin = a.model.id === OPTIMAL_PIN_MODEL_ID, bPin = b.model.id === OPTIMAL_PIN_MODEL_ID;
                  if (aPin !== bPin) return aPin ? -1 : 1;
                  return (br + bs) - (ar + as_) || br - ar;
                })
                .map(({ model, isDisabled, disabledLabel }) => (
                    <button
                      key={model.id}
                      onClick={() => { if (!isDisabled) { setSelectedModel(model.id); setModelDropdownOpen(false); } }}
                      disabled={isDisabled}
                      className="w-full flex items-center gap-2 px-3 py-2 text-xs transition-colors"
                      style={{
                        background: selectedModel === model.id ? "color-mix(in oklab, var(--accent) 12%, transparent)" : "transparent",
                        color: isDisabled ? "var(--ink-4)" : "var(--ink)",
                        borderLeft: selectedModel === model.id ? "2px solid var(--accent)" : "2px solid transparent",
                        opacity: isDisabled ? 0.5 : 1,
                        cursor: isDisabled ? "not-allowed" : "pointer",
                      }}
                      onMouseEnter={e => {
                        if (selectedModel !== model.id && !isDisabled) e.currentTarget.style.background = "color-mix(in oklab, var(--ink) 5%, transparent)";
                      }}
                      onMouseLeave={e => {
                        if (selectedModel !== model.id) e.currentTarget.style.background = "transparent";
                      }}
                    >
                      <span style={{ display: "flex", flexDirection: "column", alignItems: "flex-start", flex: 1, minWidth: 0 }}>
                        <span style={{ fontWeight: 600 }}>{model.name} {isDisabled && disabledLabel && <span style={{ fontSize: 9, color: "var(--ink-4)", fontWeight: 400 }}>{disabledLabel}</span>}</span>
                        <span
                          title="Input / output price per 1M tokens"
                          style={{ fontSize: 10, color: "var(--ink-3)", fontFamily: "var(--font-mono)" }}
                        >
                          {model.inputPrice} / {model.outputPrice}
                          <span style={{ color: "var(--ink-4)" }}> /1M tokens</span>
                        </span>
                      </span>
                      {/* Two signal bars: reasoning (brain) + speed (lightning).
                          More green bars = stronger on that axis. Title attrs
                          surface the exact score on hover. */}
                      {(model.reasoningScore || model.speedScore) && (
                        <span style={{ display: "inline-flex", alignItems: "center", gap: 6, flexShrink: 0 }}>
                          <span
                            title={`Intelligence: ${model.reasoningScore ?? "?"}/3`}
                            style={{ display: "inline-flex", alignItems: "center", gap: 3, color: isDisabled ? "var(--ink-4)" : "var(--ink-3)" }}
                          >
                            <Brain size={11} />
                            <SignalBar score={(model.reasoningScore ?? 1) as 1 | 2 | 3} dim={isDisabled} />
                          </span>
                          <span
                            title={`Speed: ${model.speedScore ?? "?"}/3`}
                            style={{ display: "inline-flex", alignItems: "center", gap: 3, color: isDisabled ? "var(--ink-4)" : "var(--ink-3)" }}
                          >
                            <Zap size={11} />
                            <SignalBar score={(model.speedScore ?? 1) as 1 | 2 | 3} dim={isDisabled} />
                          </span>
                        </span>
                      )}
                      {selectedModel === model.id && (
                        <Check size={13} style={{ color: "var(--accent)", marginLeft: 4 }} />
                      )}
                    </button>
                ))}
            </div>
          )}
        </div>}

        {/* Credits, and the people sharing this project. Locally there is neither. */}
        {!LOCAL_MODE && (
          <>
            <TokenUsageDropdown />
            <PresenceStack onInvite={() => setShowShareModal(true)} />
          </>
        )}

        <div className="w-px h-4" style={{ background: "var(--rule)" }} />

        {/* Theme picker */}
        {(["light", "obsidian", "parchment", "slate", "dusk"] as const).map((t) => {
          const SWATCHES: Record<string, [string, string]> = {
            light:    ["#eef2f6", "#4a9e6b"],
            obsidian: ["#1a1815", "#7ecb98"],
            parchment:["#e8e1d4", "#b07d2a"],
            slate:    ["#eeecf5", "#7b4fc8"],
            dusk:     ["#0d0f1c", "#e0634a"],
          };
          const [bg, accent] = SWATCHES[t];
          return (
            <button
              key={t}
              onClick={() => setTheme(t)}
              title={t.charAt(0).toUpperCase() + t.slice(1)}
              style={{
                appearance: "none", border: "none", padding: 0, cursor: "pointer",
                width: 16, height: 16, borderRadius: "50%",
                background: `linear-gradient(135deg, ${bg} 50%, ${accent} 50%)`,
                outline: theme === t ? "2px solid var(--accent)" : "2px solid transparent",
                outlineOffset: 2,
                flexShrink: 0,
                transition: "outline .15s",
              }}
            />
          );
        })}

        {/* Machine-readable compile status for e2e (visually hidden). */}
        {appMode === "writing" && (
          <span data-testid="compile-status" className="sr-only" aria-hidden="true">
            {compilationStatus}
          </span>
        )}

        {/* Compile / Stop (owners and editors only) */}
        {appMode === "writing" && canCompile && (isCompiling ? (
          <button onClick={stopCompile} data-testid="compile-button" data-compile-status="compiling" className="btn sm" style={{ background: "var(--err)", color: "white", borderColor: "var(--err)" }}>
            <Loader2 size={13} className="animate-spin" />
            {remoteCompilerName ? `${remoteCompilerName} is compiling…` : "Stop"}
          </button>
        ) : (
          <span style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
            <button onClick={() => compile()} data-testid="compile-button" data-compile-status={compilationStatus} className="btn accent sm">
              <Play size={13} />
              {isDeck ? "Build slides" : "Compile"}
            </button>
            {/* Hard compile. Separate control rather than an automatic retry: it
                costs a full redownload and every pass from scratch, and the user
                is the one who can tell "the PDF is wrong" from "my LaTeX is
                wrong" — which is exactly when this is the fix. */}
            <button
              onClick={() => compile({ clean: true })}
              data-testid="hard-compile-button"
              className="btn ghost sm"
              title="Recompile from scratch — clears the build cache and redownloads every file. Use this when an edit isn't showing up, the bibliography won't update, or a file that exists is reported missing."
              aria-label="Recompile from scratch"
            >
              <RotateCcw size={13} />
            </button>
          </span>
        ))}

        {appMode === "writing" && (
          <button
            type="button"
            className="btn ghost sm"
            disabled={!currentProjectId}
            onClick={async () => {
              // We can't use a plain <a href=…?token=…> anymore because the
              // PDF endpoint moved auth into the Authorization header (audit C4
              // PDF leg). Fetch with the header, hand the user a blob URL.
              if (!currentProjectId) return;
              try {
                // Download the PDF for the file the user is actually viewing —
                // not always main.pdf. Read at click time (like the compile flow)
                // so it tracks whichever .tex tab is active.
                const activeFilePath = useEditorStore.getState().activeFilePath;
                const url = await fetchPdfBlobUrl(currentProjectId, activeFilePath);
                window.open(url, "_blank", "noopener,noreferrer");
                // Blob URLs leak memory if never revoked; 60s is plenty for the
                // new tab to load the bytes, after which the data has been
                // copied into the tab's own document.
                setTimeout(() => URL.revokeObjectURL(url), 60_000);
              } catch (err) {
                // 404 = this file hasn't been compiled yet (no PDF on disk/S3).
                const status = (err as { status?: number })?.status;
                setPdfToast(status === 404 ? "Compile this file first." : "Couldn't open the PDF.");
                setTimeout(() => setPdfToast(null), 3000);
                console.error("Failed to open PDF:", err);
              }
            }}
          >
            <Download size={13} />
            PDF
          </button>
        )}

        {appMode === "review" && (
          <button
            className="btn sm"
            onClick={() => setReviewPhase("setup")}
            style={{ background: "var(--accent-3)", color: "white", borderColor: "var(--accent-3)", gap: 5 }}
          >
            <FlaskConical size={13} />
            New Review
          </button>
        )}

        {/* Editor settings (AI Paraphraser + future editor settings) */}
        <EditorSettingsMenu />

        {/* User menu dropdown. Locally there is no account, only settings. */}
        {LOCAL_MODE && (
          <button className="btn sm" title="Settings" aria-label="Settings" onClick={() => router.push("/settings")}>
            <Settings size={13} />
          </button>
        )}
        {user && !LOCAL_MODE && (
          <div className="relative" ref={userMenuRef}>
            <button
              onClick={() => setUserMenuOpen(!userMenuOpen)}
              className="btn sm"
              style={{ gap: 5 }}
            >
              <span
                style={{
                  width: 22, height: 22, borderRadius: "50%",
                  background: "var(--accent)", color: "white",
                  display: "flex", alignItems: "center", justifyContent: "center",
                  fontSize: 10, fontWeight: 700, flexShrink: 0,
                }}
              >
                {(user.name || user.email || "?")[0].toUpperCase()}
              </span>
              <span
                style={{
                  fontSize: 9,
                  fontWeight: 700,
                  letterSpacing: ".04em",
                  textTransform: "uppercase",
                  fontFamily: "var(--font-mono)",
                  color: (user.plan ?? "free") === "free" ? "var(--ink-3)" : "var(--accent)",
                }}
              >
                {PLAN_LABEL[user.plan ?? "free"] ?? "Free"}
              </span>
              <ChevronDown size={12} style={{ color: "var(--ink-3)" }} />
            </button>

            {userMenuOpen && (
              <div
                className="card absolute right-0 top-full mt-1 z-50 animate-fadeIn"
                style={{ width: 220, padding: 0 }}
              >
                {/* User info */}
                <div style={{ padding: "10px 14px", borderBottom: "1px solid var(--rule)" }}>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                    <div style={{ fontSize: 13, fontWeight: 600, color: "var(--ink)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {user.name || "User"}
                    </div>
                    <span
                      style={{
                        fontSize: 9,
                        fontWeight: 700,
                        letterSpacing: ".04em",
                        textTransform: "uppercase",
                        fontFamily: "var(--font-mono)",
                        padding: "2px 6px",
                        borderRadius: 4,
                        flexShrink: 0,
                        color: (user.plan ?? "free") === "free" ? "var(--ink-3)" : "var(--accent)",
                        background: (user.plan ?? "free") === "free"
                          ? "color-mix(in oklab, var(--ink) 6%, transparent)"
                          : "color-mix(in oklab, var(--accent) 12%, transparent)",
                      }}
                    >
                      {PLAN_LABEL[user.plan ?? "free"] ?? "Free"}
                    </span>
                  </div>
                  <div style={{ fontSize: 11, color: "var(--ink-3)", marginTop: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {user.email}
                  </div>
                </div>

                {/* Credits section */}
                <div style={{ borderBottom: "1px solid var(--rule)" }}>
                  <button
                    onClick={() => { setUserMenuOpen(false); router.push("/settings"); }}
                    className="w-full flex items-center gap-2 px-3 py-2 text-xs transition-colors"
                    style={{ background: "transparent", border: "none", cursor: "pointer", color: "var(--ink)" }}
                    onMouseEnter={e => e.currentTarget.style.background = "color-mix(in oklab, var(--ink) 5%, transparent)"}
                    onMouseLeave={e => e.currentTarget.style.background = "transparent"}
                  >
                    <Sparkles size={13} style={{ color: "var(--accent)" }} />
                    <span style={{ flex: 1, textAlign: "left" }}>Credits & Coupon</span>
                    <span style={{ fontSize: 10, color: "var(--ink-3)", fontFamily: "var(--font-mono)" }}>
                      {useEditorStore.getState().usage
                        ? useEditorStore.getState().usage!.is_unlimited
                          ? "\u221E"
                          : `${Math.max(0, Math.round(useEditorStore.getState().usage!.credits_limit - useEditorStore.getState().usage!.credits_used))}c`
                        : "—"}
                    </span>
                  </button>
                </div>

                {/* Actions */}
                <div style={{ padding: 4 }}>
                  <button
                    onClick={() => { setUserMenuOpen(false); router.push("/settings"); }}
                    className="w-full flex items-center gap-2 px-3 py-2 text-xs rounded"
                    style={{ background: "transparent", border: "none", cursor: "pointer", color: "var(--ink)" }}
                    onMouseEnter={e => e.currentTarget.style.background = "color-mix(in oklab, var(--ink) 5%, transparent)"}
                    onMouseLeave={e => e.currentTarget.style.background = "transparent"}
                  >
                    <Settings size={13} style={{ color: "var(--ink-3)" }} />
                    Account Settings
                  </button>
                  <button
                    onClick={() => { setUserMenuOpen(false); logout(); router.push("/login"); }}
                    className="w-full flex items-center gap-2 px-3 py-2 text-xs rounded"
                    style={{ background: "transparent", border: "none", cursor: "pointer", color: "var(--err)" }}
                    onMouseEnter={e => e.currentTarget.style.background = "color-mix(in oklab, var(--err) 8%, transparent)"}
                    onMouseLeave={e => e.currentTarget.style.background = "transparent"}
                  >
                    <LogOut size={13} />
                    Sign Out
                  </button>
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </div>

    {/* Modals */}
    {SOURCE_CONTROL_ENABLED && showPushModal && currentProjectId && (
      <PushModal
        projectId={currentProjectId}
        onClose={() => setShowPushModal(false)}
        onPushed={() => setShowPushModal(false)}
      />
    )}
    {showShareModal && currentProjectId && (
      <ShareModal
        projectId={currentProjectId}
        projectName={currentProjectName || "this project"}
        onClose={() => setShowShareModal(false)}
      />
    )}
    {showSkillsModal && (
      <SkillsModal onClose={() => setShowSkillsModal(false)} />
    )}

    {pdfToast && <div className="toast animate-fadeIn">{pdfToast}</div>}
  </>
  );
}
