"use client";

import { useEffect, useState } from "react";
import { X, Sparkles, Plus, Copy, Trash2, Loader2, Check, RotateCcw, Wand2, ChevronDown } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import {
  getSkills,
  createSkill,
  updateSkill,
  deleteSkill,
  generateSkill,
  setActiveSkill as setActiveSkillApi,
} from "@/lib/api";
import type { Skill } from "@/lib/types";

interface Props {
  onClose: () => void;
}

type Panel =
  | { mode: "none" }
  | { mode: "create" }
  | { mode: "ai" };

const labelStyle: React.CSSProperties = {
  fontSize: 11,
  color: "var(--ink-3)",
  fontFamily: "var(--font-mono)",
  letterSpacing: ".08em",
  textTransform: "uppercase",
};

export default function SkillsModal({ onClose }: Props) {
  const { activeSkill, applyActiveSkill, skillError, setSkillError } = useEditorStore();
  const [globals, setGlobals] = useState<Skill[]>([]);
  const [userSkills, setUserSkills] = useState<Skill[]>([]);
  const [activeId, setActiveId] = useState<string | null>(activeSkill?.id ?? null);
  const [loading, setLoading] = useState(true);
  const [panel, setPanel] = useState<Panel>({ mode: "none" });
  // Which catalog the modal shows. Writing skills go through the store's
  // race-hardened pointer plumbing; research skills use their own independent
  // account-wide pointer and are applied directly against the API.
  const [skillMode, setSkillMode] = useState<"writing" | "research">("writing");

  // Draft form fields (shared by create / ai-review).
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [prompt, setPrompt] = useState("");
  const [saving, setSaving] = useState(false);
  // AI-generation sub-state.
  const [aiPrompt, setAiPrompt] = useState("");
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Inline expand-to-edit — a single row is expanded at a time; edits save
  // user-locally (a fork for globals, an in-place update for user skills).
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [editDescription, setEditDescription] = useState("");
  const [editPrompt, setEditPrompt] = useState("");
  const [editSaving, setEditSaving] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);

  const refresh = async (mode: "writing" | "research" = skillMode) => {
    try {
      const data = await getSkills(mode);
      setGlobals(data.globals);
      setUserSkills(data.user);
      setActiveId(mode === "research" ? data.active_research_skill_id : data.active_skill_id);
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setLoading(true);
    setExpandedId(null);
    refresh(skillMode);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [skillMode]);

  // Keep the selected radio in lockstep with the store's account-wide truth so a
  // rollback (e.g. a rejected write) can't leave the modal showing a stale pick.
  // Writing tab only — the research pointer doesn't live in the store.
  useEffect(() => {
    if (skillMode === "writing") setActiveId(activeSkill?.id ?? null);
  }, [activeSkill, skillMode]);

  const select = async (skill: Skill | null) => {
    const prev = activeId;
    setActiveId(skill?.id ?? null);
    if (skillMode === "research") {
      try {
        await setActiveSkillApi(skill?.id ?? null, "research");
      } catch {
        setActiveId(prev); // roll back the radio on rejection
      }
      return;
    }
    try {
      await applyActiveSkill(skill ? { id: skill.id, name: skill.name } : null);
    } catch {
      // The store already recorded skillError and rolled back to server truth on
      // a genuine rejection; the activeSkill effect above re-syncs the radio.
    }
  };

  const openCreate = () => {
    setName(""); setDescription(""); setPrompt(""); setError(null);
    setPanel({ mode: "create" });
  };
  const openAi = () => {
    setAiPrompt(""); setName(""); setDescription(""); setPrompt(""); setError(null);
    setPanel({ mode: "ai" });
  };
  const closePanel = () => setPanel({ mode: "none" });

  // Expand a row for inline editing (or collapse it if already open), seeding the
  // draft from the skill's current values.
  const toggleExpand = (skill: Skill) => {
    if (expandedId === skill.id) { setExpandedId(null); return; }
    setExpandedId(skill.id);
    setEditName(skill.name);
    setEditDescription(skill.description ?? "");
    setEditPrompt(skill.prompt);
    setEditError(null);
  };

  const saveInline = async (skill: Skill) => {
    if (!editName.trim() || !editPrompt.trim()) {
      setEditError("Name and prompt are required.");
      return;
    }
    setEditSaving(true); setEditError(null);
    try {
      if (skill.kind === "global") {
        // Editing a global forks a private copy (never mutates the shared default).
        await createSkill({ name: editName, description: editDescription, prompt: editPrompt, base_skill_id: skill.id });
      } else {
        await updateSkill(skill.id, { name: editName, description: editDescription, prompt: editPrompt });
      }
      await refresh();
      setExpandedId(null);
    } catch (e) {
      setEditError(e instanceof Error ? e.message : "Save failed");
    } finally {
      setEditSaving(false);
    }
  };

  const handleGenerate = async () => {
    if (!aiPrompt.trim()) return;
    setGenerating(true); setError(null);
    try {
      const draft = await generateSkill(aiPrompt.trim(), skillMode);
      setName(draft.name);
      setDescription(draft.description ?? "");
      setPrompt(draft.prompt);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Generation failed");
    } finally {
      setGenerating(false);
    }
  };

  const handleSave = async () => {
    if (!name.trim() || !prompt.trim()) {
      setError("Name and prompt are required.");
      return;
    }
    setSaving(true); setError(null);
    try {
      // create or ai — both persist a from-scratch user skill in the active tab's mode.
      await createSkill({ name, description, prompt, mode: skillMode });
      await refresh();
      closePanel();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Save failed");
    } finally {
      setSaving(false);
    }
  };

  const handleDuplicate = async (skill: Skill) => {
    try {
      await createSkill({ name: `${skill.name} (copy)`, description: skill.description, prompt: skill.prompt, mode: skillMode });
      await refresh();
    } catch (e) { console.error(e); }
  };

  // Delete a user skill, or reset an edited global (delete its fork → back to default).
  const handleDelete = async (skill: Skill) => {
    const targetId = skill.kind === "global" ? skill.fork_id : skill.id;
    if (!targetId) return;
    const verb = skill.kind === "global" ? "Reset this skill to its default?" : "Delete this skill?";
    if (typeof window !== "undefined" && !window.confirm(verb)) return;
    try {
      await deleteSkill(targetId);
      // The server clears whichever active pointer referenced the deleted row;
      // the writing store additionally needs its local chip synced.
      if (skillMode === "writing" && skill.kind !== "global" && activeId === skill.id) {
        try { await applyActiveSkill(null); } catch { /* store surfaces the error */ }
      }
      if (expandedId === skill.id) setExpandedId(null);
      await refresh();
    } catch (e) { console.error(e); }
  };

  const editingDraft = panel.mode === "create" || panel.mode === "ai";

  const renderInlineEditor = (skill: Skill) => (
    <div style={{ padding: "2px 12px 12px 40px", display: "flex", flexDirection: "column", gap: 8 }}>
      {skill.kind === "global" && (
        <div style={{ fontSize: 11, color: "var(--ink-4)" }}>
          Editing a built-in skill saves a private copy for your account — the default is left unchanged.
        </div>
      )}
      <div>
        <div style={{ ...labelStyle, marginBottom: 5 }}>Name</div>
        <input className="input" value={editName} onChange={(e) => setEditName(e.target.value)} placeholder="Skill name" />
      </div>
      <div>
        <div style={{ ...labelStyle, marginBottom: 5 }}>Description</div>
        <input className="input" value={editDescription} onChange={(e) => setEditDescription(e.target.value)} placeholder="One-line summary (optional)" />
      </div>
      <div>
        <div style={{ ...labelStyle, marginBottom: 5 }}>Skill prompt</div>
        <textarea
          className="input"
          value={editPrompt}
          onChange={(e) => setEditPrompt(e.target.value)}
          rows={8}
          placeholder="The instructions to inject — describe the style, structure, and constraints the AI should follow."
          style={{ resize: "vertical", fontFamily: "var(--font-mono)", fontSize: 12, lineHeight: 1.5 }}
        />
      </div>
      {editError && <div style={{ fontSize: 12, color: "var(--err)" }}>{editError}</div>}
      <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
        <button className="btn ghost" onClick={() => setExpandedId(null)}>Cancel</button>
        <button className="btn accent" onClick={() => saveInline(skill)} disabled={editSaving || !editName.trim() || !editPrompt.trim()}>
          {editSaving ? <Loader2 size={13} className="animate-spin" /> : <Check size={13} />} Save
        </button>
      </div>
    </div>
  );

  return (
    <div
      onClick={(e) => e.target === e.currentTarget && onClose()}
      style={{
        position: "fixed", inset: 0,
        background: "color-mix(in oklab, var(--ink) 45%, transparent)",
        backdropFilter: "blur(4px)", zIndex: 100,
        display: "grid", placeItems: "center", padding: 20,
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        className="card"
        style={{
          width: "min(620px, 100%)", maxHeight: "88vh",
          display: "flex", flexDirection: "column",
          animation: "rise .28s var(--spring)", padding: 0, overflow: "hidden",
        }}
      >
        {/* Header */}
        <div style={{ padding: "18px 20px 14px", borderBottom: "1px solid var(--rule)", display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 12 }}>
          <div>
            <div style={{ fontFamily: "var(--font-serif)", fontSize: 22, letterSpacing: "-0.01em", display: "flex", alignItems: "center", gap: 8 }}>
              <Sparkles size={18} style={{ color: "var(--accent)" }} /> Skills
            </div>
            <div style={{ fontSize: 12, color: "var(--ink-3)", marginTop: 3 }}>
              {skillMode === "research"
                ? "A research skill sets the methodology the research agent follows — how it searches and how it structures the answer."
                : "A selected skill adds constraints to how the AI writes, generates & searches. One active at a time."}
            </div>
            <div style={{ display: "flex", gap: 4, marginTop: 10 }}>
              {(["writing", "research"] as const).map((m) => (
                <button
                  key={m}
                  onClick={() => setSkillMode(m)}
                  style={{
                    appearance: "none", cursor: "pointer", fontSize: 11.5, fontWeight: 600,
                    padding: "3px 12px", borderRadius: 999,
                    border: `1px solid ${skillMode === m ? "var(--accent)" : "var(--rule)"}`,
                    background: skillMode === m ? "color-mix(in oklab, var(--accent) 10%, transparent)" : "transparent",
                    color: skillMode === m ? "var(--accent)" : "var(--ink-3)",
                    textTransform: "capitalize",
                  }}
                >
                  {m}
                </button>
              ))}
            </div>
          </div>
          <button className="btn icon ghost" onClick={onClose}><X size={15} /></button>
        </div>

        {skillError && !editingDraft && (
          <div style={{ padding: "8px 20px", borderBottom: "1px solid var(--rule)", background: "color-mix(in oklab, var(--err) 8%, transparent)", display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
            <span style={{ fontSize: 12, color: "var(--err)" }}>{skillError}</span>
            <button className="btn icon ghost sm" onClick={() => setSkillError(null)}><X size={13} /></button>
          </div>
        )}

        {editingDraft ? (
          /* ── Draft editor (create / AI) ── */
          <div style={{ padding: "16px 20px", overflow: "auto", display: "flex", flexDirection: "column", gap: 12 }}>
            {panel.mode === "ai" && (
              <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <div style={labelStyle}>Describe the skill you want</div>
                <textarea
                  className="input"
                  placeholder='e.g. "Given a job description, write an ATS-optimized resume and a matching cover letter."'
                  value={aiPrompt}
                  onChange={(e) => setAiPrompt(e.target.value)}
                  rows={3}
                  style={{ resize: "vertical", fontFamily: "var(--font-ui)" }}
                />
                <button className="btn accent" onClick={handleGenerate} disabled={generating || !aiPrompt.trim()} style={{ alignSelf: "flex-start" }}>
                  {generating ? <><Loader2 size={13} className="animate-spin" /> Generating…</> : <><Wand2 size={13} /> Generate with AI</>}
                </button>
              </div>
            )}

            <div>
              <div style={{ ...labelStyle, marginBottom: 5 }}>Name</div>
              <input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="Skill name" />
            </div>
            <div>
              <div style={{ ...labelStyle, marginBottom: 5 }}>Description</div>
              <input className="input" value={description} onChange={(e) => setDescription(e.target.value)} placeholder="One-line summary (optional)" />
            </div>
            <div>
              <div style={{ ...labelStyle, marginBottom: 5 }}>Skill prompt</div>
              <textarea
                className="input"
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                rows={8}
                placeholder="The instructions to inject — describe the style, structure, and constraints the AI should follow."
                style={{ resize: "vertical", fontFamily: "var(--font-mono)", fontSize: 12, lineHeight: 1.5 }}
              />
            </div>

            {error && <div style={{ fontSize: 12, color: "var(--err)" }}>{error}</div>}

            <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
              <button className="btn ghost" onClick={closePanel}>Cancel</button>
              <button className="btn accent" onClick={handleSave} disabled={saving || !name.trim() || !prompt.trim()}>
                {saving ? <Loader2 size={13} className="animate-spin" /> : <Check size={13} />} Save
              </button>
            </div>
          </div>
        ) : (
          /* ── Skill list ── */
          <>
            <div style={{ flex: 1, overflow: "auto", padding: "8px 8px 4px" }}>
              {/* None option */}
              <SkillRow
                selected={!activeId}
                title="No skill"
                subtitle={skillMode === "research"
                  ? "Default — the agent plans each request's structure automatically"
                  : "Default — the AI writes without extra constraints"}
                onSelect={() => select(null)}
              />

              {loading ? (
                <div style={{ display: "flex", justifyContent: "center", padding: 20 }}>
                  <Loader2 size={18} className="animate-spin" style={{ color: "var(--accent)" }} />
                </div>
              ) : (
                <>
                  {globals.length > 0 && <div style={{ ...labelStyle, padding: "10px 12px 4px" }}>Built-in</div>}
                  {globals.map((s) => (
                    <SkillRow
                      key={s.id}
                      selected={activeId === s.id}
                      expanded={expandedId === s.id}
                      title={s.name}
                      subtitle={s.description ?? ""}
                      badge={s.is_edited ? "edited" : undefined}
                      onSelect={() => select(s)}
                      onToggleExpand={() => toggleExpand(s)}
                      onDuplicate={() => handleDuplicate(s)}
                      onDelete={s.is_edited ? () => handleDelete(s) : undefined}
                      deleteIsReset
                    >
                      {renderInlineEditor(s)}
                    </SkillRow>
                  ))}

                  {userSkills.length > 0 && <div style={{ ...labelStyle, padding: "10px 12px 4px" }}>Your skills</div>}
                  {userSkills.map((s) => (
                    <SkillRow
                      key={s.id}
                      selected={activeId === s.id}
                      expanded={expandedId === s.id}
                      title={s.name}
                      subtitle={s.description ?? ""}
                      onSelect={() => select(s)}
                      onToggleExpand={() => toggleExpand(s)}
                      onDuplicate={() => handleDuplicate(s)}
                      onDelete={() => handleDelete(s)}
                    >
                      {renderInlineEditor(s)}
                    </SkillRow>
                  ))}
                </>
              )}
            </div>

            {/* Footer actions */}
            <div style={{ padding: "12px 20px", borderTop: "1px solid var(--rule)", background: "var(--bg-2)", display: "flex", gap: 8 }}>
              <button className="btn" onClick={openCreate}><Plus size={13} /> Create manually</button>
              <button className="btn accent" onClick={openAi}><Sparkles size={13} /> Create with AI</button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

function SkillRow({
  selected, expanded, title, subtitle, badge, onSelect, onToggleExpand, onDuplicate, onDelete, deleteIsReset, children,
}: {
  selected: boolean;
  expanded?: boolean;
  title: string;
  subtitle: string;
  badge?: string;
  onSelect: () => void;
  onToggleExpand?: () => void;
  onDuplicate?: () => void;
  onDelete?: () => void;
  deleteIsReset?: boolean;
  children?: React.ReactNode;
}) {
  // Row body click expands (for editable rows); rows with no expander fall back to
  // selecting (e.g. the "No skill" entry). The radio always selects.
  const bodyClick = onToggleExpand ?? onSelect;
  return (
    <div style={{ borderRadius: 10, background: selected ? "color-mix(in oklab, var(--accent) 10%, transparent)" : "transparent" }}>
      <div
        style={{
          display: "flex", alignItems: "center", gap: 12, padding: "10px 12px", borderRadius: 10,
          cursor: "pointer", transition: "background .12s var(--ease)",
        }}
        onClick={bodyClick}
        onMouseEnter={(e) => { if (!selected) e.currentTarget.style.background = "color-mix(in oklab, var(--ink) 5%, transparent)"; }}
        onMouseLeave={(e) => { e.currentTarget.style.background = "transparent"; }}
      >
        {/* Radio — selects the active skill */}
        <div
          role="radio"
          aria-checked={selected}
          title="Set as active skill"
          onClick={(e) => { e.stopPropagation(); onSelect(); }}
          style={{ width: 16, height: 16, borderRadius: "50%", border: `2px solid ${selected ? "var(--accent)" : "var(--rule)"}`, display: "grid", placeItems: "center", flexShrink: 0 }}
        >
          {selected && <div style={{ width: 8, height: 8, borderRadius: "50%", background: "var(--accent)" }} />}
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontSize: 13, fontWeight: 600, color: "var(--ink)", display: "flex", alignItems: "center", gap: 6 }}>
            {title}
            {badge && <span style={{ fontSize: 9, color: "var(--accent)", fontFamily: "var(--font-mono)", textTransform: "uppercase", border: "1px solid var(--accent)", borderRadius: 6, padding: "0 4px" }}>{badge}</span>}
          </div>
          {subtitle && <div style={{ fontSize: 11, color: "var(--ink-4)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{subtitle}</div>}
        </div>
        {/* Row actions */}
        <div style={{ display: "flex", gap: 2 }} onClick={(e) => e.stopPropagation()}>
          {onToggleExpand && (
            <button className="btn icon ghost sm" title={expanded ? "Collapse" : "Edit"} onClick={onToggleExpand}>
              <ChevronDown size={14} style={{ transition: "transform .15s var(--ease)", transform: expanded ? "rotate(180deg)" : "none" }} />
            </button>
          )}
          {onDuplicate && <button className="btn icon ghost sm" title="Duplicate" onClick={onDuplicate}><Copy size={13} /></button>}
          {onDelete && (
            <button className="btn icon ghost sm" title={deleteIsReset ? "Reset to default" : "Delete"} onClick={onDelete} style={{ color: "var(--err)" }}>
              {deleteIsReset ? <RotateCcw size={13} /> : <Trash2 size={13} />}
            </button>
          )}
        </div>
      </div>
      {expanded && children}
    </div>
  );
}
