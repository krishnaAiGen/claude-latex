"use client";

import { useEffect, useState, useRef } from "react";
import { Play, Download, PanelLeft, LogOut, LayoutDashboard, Loader2, ChevronDown, Sparkles, Check, FlaskConical, Settings, Brain, Zap, LifeBuoy } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEditorStore } from "@/store/editorStore";
import { useCompilation } from "@/hooks/useCompilation";
import { useEntitlements } from "@/hooks/useEntitlements";
import { fetchPdfBlobUrl } from "@/lib/api";
// useCompilation now sends compile_request via WS; result arrives via
// compile_status broadcast handled in useWebSocket.ts.
import { AVAILABLE_MODELS } from "@/lib/types";
import { SOURCE_CONTROL_ENABLED } from "@/lib/features";
import DraftStatusChip from "@/components/DraftStatusChip";
import PeerCompileHint from "@/components/PeerCompileHint";
import PresenceStack from "@/components/PresenceStack";
import PushModal from "@/components/PushModal";
import ShareModal from "@/components/ShareModal";
import SupportModal from "@/components/SupportModal";
import TokenUsageDropdown from "@/components/TokenUsageDropdown";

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

export default function Toolbar() {
  const {
    compilationStatus, isDirty, wsConnected, theme, setTheme,
    toggleSidebar, sidebarOpen, user, logout, currentProjectId, currentProjectName,
    selectedModel, setSelectedModel, isAgentProcessing,
    myRole, showPushModal, setShowPushModal, showShareModal, setShowShareModal,
    appMode, setAppMode, setReviewPhase,
  } = useEditorStore();
  const [modelDropdownOpen, setModelDropdownOpen] = useState(false);
  const [userMenuOpen, setUserMenuOpen] = useState(false);
  const [showSupport, setShowSupport] = useState(false);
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
  const { canUseAI, aiTooltip } = useEntitlements();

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

        {/* Model selector (writing mode only). Disabled — not hidden — when
            !canUseAI so non-paid users / wrong-role users see the affordance
            but get an upsell tooltip. Picking a model with AI locked would
            be useless, so we block opening the dropdown entirely. */}
        {appMode !== "review" && <div className="relative" ref={dropdownRef}>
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
              className="card absolute right-0 top-full mt-1 w-80 z-50 animate-fadeIn overflow-hidden"
              style={{ padding: 0 }}
            >
              {/* Sort: enabled first (by reasoning+speed total, then reasoning),
                  disabled at the bottom. `hideInModes` entries are filtered out
                  entirely so they don't clutter the dropdown for a mode that
                  doesn't support them. */}
              {AVAILABLE_MODELS
                .filter(model => !model.hideInModes?.includes(appMode))
                .map(model => ({
                  model,
                  isDisabled: !!model.disabled || !!model.disabledInModes?.includes(appMode),
                  totalScore: (model.reasoningScore ?? 0) + (model.speedScore ?? 0),
                }))
                .sort((a, b) => {
                  if (a.isDisabled !== b.isDisabled) return a.isDisabled ? 1 : -1;
                  if (a.totalScore !== b.totalScore) return b.totalScore - a.totalScore;
                  return (b.model.reasoningScore ?? 0) - (a.model.reasoningScore ?? 0);
                })
                .map(({ model, isDisabled }) => (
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
                        <span style={{ fontWeight: 600 }}>{model.name} {isDisabled && <span style={{ fontSize: 9, color: "var(--ink-4)", fontWeight: 400 }}>{model.disabled ? "Coming soon" : "Unavailable in this mode"}</span>}</span>
                        <span style={{ fontSize: 10, color: "var(--ink-3)", fontFamily: "var(--font-mono)" }}>
                          {model.inputPrice} / {model.outputPrice}
                        </span>
                      </span>
                      {/* Two signal bars: reasoning (brain) + speed (lightning).
                          More green bars = stronger on that axis. Title attrs
                          surface the exact score on hover. */}
                      {(model.reasoningScore || model.speedScore) && (
                        <span style={{ display: "inline-flex", alignItems: "center", gap: 6, flexShrink: 0 }}>
                          <span
                            title={`Reasoning: ${model.reasoningScore ?? "?"}/3`}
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

        {/* Token usage */}
        <TokenUsageDropdown />

        {/* Presence avatars + Invite */}
        <PresenceStack onInvite={() => setShowShareModal(true)} />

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

        {/* Compile / Stop (owners and editors only) */}
        {appMode === "writing" && canCompile && (isCompiling ? (
          <button onClick={stopCompile} className="btn sm" style={{ background: "var(--err)", color: "white", borderColor: "var(--err)" }}>
            <Loader2 size={13} className="animate-spin" />
            {remoteCompilerName ? `${remoteCompilerName} is compiling…` : "Stop"}
          </button>
        ) : (
          <button onClick={compile} className="btn accent sm">
            <Play size={13} />
            Compile
          </button>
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
                const url = await fetchPdfBlobUrl(currentProjectId);
                window.open(url, "_blank", "noopener,noreferrer");
                // Blob URLs leak memory if never revoked; 60s is plenty for the
                // new tab to load the bytes, after which the data has been
                // copied into the tab's own document.
                setTimeout(() => URL.revokeObjectURL(url), 60_000);
              } catch (err) {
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

        {/* User menu dropdown */}
        {user && (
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
              <ChevronDown size={12} style={{ color: "var(--ink-3)" }} />
            </button>

            {userMenuOpen && (
              <div
                className="card absolute right-0 top-full mt-1 z-50 animate-fadeIn"
                style={{ width: 220, padding: 0 }}
              >
                {/* User info */}
                <div style={{ padding: "10px 14px", borderBottom: "1px solid var(--rule)" }}>
                  <div style={{ fontSize: 13, fontWeight: 600, color: "var(--ink)" }}>
                    {user.name || "User"}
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
                    onClick={() => { setUserMenuOpen(false); setShowSupport(true); }}
                    className="w-full flex items-center gap-2 px-3 py-2 text-xs rounded"
                    style={{ background: "transparent", border: "none", cursor: "pointer", color: "var(--ink)" }}
                    onMouseEnter={e => e.currentTarget.style.background = "color-mix(in oklab, var(--ink) 5%, transparent)"}
                    onMouseLeave={e => e.currentTarget.style.background = "transparent"}
                  >
                    <LifeBuoy size={13} style={{ color: "var(--ink-3)" }} />
                    Support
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
    {showSupport && <SupportModal onClose={() => setShowSupport(false)} />}
  </>
  );
}
