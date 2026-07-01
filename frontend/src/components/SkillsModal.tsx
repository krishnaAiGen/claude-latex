"use client";

import { useEffect, useState } from "react";
import { X, Sparkles, Plus, Pencil, Copy, Trash2, Loader2, Check, RotateCcw, Wand2 } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import {
  getSkills,
  createSkill,
  updateSkill,
  deleteSkill,
  generateSkill,
} from "@/lib/api";
import type { Skill } from "@/lib/types";

interface Props {
  onClose: () => void;
}

type Panel =
  | { mode: "none" }
  | { mode: "create" }
  | { mode: "edit"; skill: Skill }
  | { mode: "ai" };

const labelStyle: React.CSSProperties = {
  fontSize: 11,
  color: "var(--ink-3)",
  fontFamily: "var(--font-mono)",
  letterSpacing: ".08em",
  textTransform: "uppercase",
};

export default function SkillsModal({ onClose }: Props) {
  const { activeSkill, applyActiveSkill } = useEditorStore();
  const [globals, setGlobals] = useState<Skill[]>([]);
  const [userSkills, setUserSkills] = useState<Skill[]>([]);
  const [activeId, setActiveId] = useState<string | null>(activeSkill?.id ?? null);
  const [loading, setLoading] = useState(true);
  const [panel, setPanel] = useState<Panel>({ mode: "none" });

  // Draft form fields (shared by create / edit / ai-review).
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [prompt, setPrompt] = useState("");
  const [saving, setSaving] = useState(false);
  // AI-generation sub-state.
  const [aiPrompt, setAiPrompt] = useState("");
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = async () => {
    try {
      const data = await getSkills();
      setGlobals(data.globals);
      setUserSkills(data.user);
      setActiveId(data.active_skill_id);
    } catch (e) {
      console.error(e);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const select = async (skill: Skill | null) => {
    setActiveId(skill?.id ?? null);
    await applyActiveSkill(skill ? { id: skill.id, name: skill.name } : null);
  };

  const openCreate = () => {
    setName(""); setDescription(""); setPrompt(""); setError(null);
    setPanel({ mode: "create" });
  };
  const openEdit = (skill: Skill) => {
    setName(skill.name); setDescription(skill.description ?? ""); setPrompt(skill.prompt); setError(null);
    setPanel({ mode: "edit", skill });
  };
  const openAi = () => {
    setAiPrompt(""); setName(""); setDescription(""); setPrompt(""); setError(null);
    setPanel({ mode: "ai" });
  };
  const closePanel = () => setPanel({ mode: "none" });

  const handleGenerate = async () => {
    if (!aiPrompt.trim()) return;
    setGenerating(true); setError(null);
    try {
      const draft = await generateSkill(aiPrompt.trim());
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
      if (panel.mode === "edit") {
        const s = panel.skill;
        if (s.kind === "global") {
          // Editing a global forks a private copy (never mutates the shared default).
          await createSkill({ name, description, prompt, base_skill_id: s.id });
        } else {
          await updateSkill(s.id, { name, description, prompt });
        }
      } else {
        // create or ai
        await createSkill({ name, description, prompt });
      }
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
      await createSkill({ name: `${skill.name} (copy)`, description: skill.description, prompt: skill.prompt });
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
      if (skill.kind !== "global" && activeId === skill.id) await applyActiveSkill(null);
      await refresh();
    } catch (e) { console.error(e); }
  };

  const editingDraft = panel.mode === "create" || panel.mode === "edit" || panel.mode === "ai";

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
              A selected skill adds constraints to how the AI writes, generates & searches. One active at a time.
            </div>
          </div>
          <button className="btn icon ghost" onClick={onClose}><X size={15} /></button>
        </div>

        {editingDraft ? (
          /* ── Draft editor (create / edit / AI) ── */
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
                subtitle="Default — the AI writes without extra constraints"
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
                      title={s.name}
                      subtitle={s.description ?? ""}
                      badge={s.is_edited ? "edited" : undefined}
                      onSelect={() => select(s)}
                      onEdit={() => openEdit(s)}
                      onDuplicate={() => handleDuplicate(s)}
                      onDelete={s.is_edited ? () => handleDelete(s) : undefined}
                      deleteIsReset
                    />
                  ))}

                  {userSkills.length > 0 && <div style={{ ...labelStyle, padding: "10px 12px 4px" }}>Your skills</div>}
                  {userSkills.map((s) => (
                    <SkillRow
                      key={s.id}
                      selected={activeId === s.id}
                      title={s.name}
                      subtitle={s.description ?? ""}
                      onSelect={() => select(s)}
                      onEdit={() => openEdit(s)}
                      onDuplicate={() => handleDuplicate(s)}
                      onDelete={() => handleDelete(s)}
                    />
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
  selected, title, subtitle, badge, onSelect, onEdit, onDuplicate, onDelete, deleteIsReset,
}: {
  selected: boolean;
  title: string;
  subtitle: string;
  badge?: string;
  onSelect: () => void;
  onEdit?: () => void;
  onDuplicate?: () => void;
  onDelete?: () => void;
  deleteIsReset?: boolean;
}) {
  return (
    <div
      style={{
        display: "flex", alignItems: "center", gap: 12, padding: "10px 12px", borderRadius: 8,
        cursor: "pointer", transition: "background .12s var(--ease)",
        background: selected ? "color-mix(in oklab, var(--accent) 10%, transparent)" : "transparent",
      }}
      onClick={onSelect}
      onMouseEnter={(e) => { if (!selected) e.currentTarget.style.background = "color-mix(in oklab, var(--ink) 5%, transparent)"; }}
      onMouseLeave={(e) => { if (!selected) e.currentTarget.style.background = "transparent"; }}
    >
      {/* Radio */}
      <div style={{ width: 16, height: 16, borderRadius: "50%", border: `2px solid ${selected ? "var(--accent)" : "var(--rule)"}`, display: "grid", placeItems: "center", flexShrink: 0 }}>
        {selected && <div style={{ width: 8, height: 8, borderRadius: "50%", background: "var(--accent)" }} />}
      </div>
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ fontSize: 13, fontWeight: 600, color: "var(--ink)", display: "flex", alignItems: "center", gap: 6 }}>
          {title}
          {badge && <span style={{ fontSize: 9, color: "var(--accent)", fontFamily: "var(--font-mono)", textTransform: "uppercase", border: "1px solid var(--accent)", borderRadius: 4, padding: "0 4px" }}>{badge}</span>}
        </div>
        {subtitle && <div style={{ fontSize: 11, color: "var(--ink-4)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{subtitle}</div>}
      </div>
      {/* Row actions */}
      <div style={{ display: "flex", gap: 2 }} onClick={(e) => e.stopPropagation()}>
        {onEdit && <button className="btn icon ghost sm" title="Edit" onClick={onEdit}><Pencil size={13} /></button>}
        {onDuplicate && <button className="btn icon ghost sm" title="Duplicate" onClick={onDuplicate}><Copy size={13} /></button>}
        {onDelete && (
          <button className="btn icon ghost sm" title={deleteIsReset ? "Reset to default" : "Delete"} onClick={onDelete} style={{ color: "var(--err)" }}>
            {deleteIsReset ? <RotateCcw size={13} /> : <Trash2 size={13} />}
          </button>
        )}
      </div>
    </div>
  );
}
