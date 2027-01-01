"use client";

import { useState, useRef, useEffect, useCallback, useMemo } from "react";
import { Send, X, Code, Square, Paperclip, FileText, Image as ImageIcon, Loader2, BookOpen, Library, SlidersHorizontal, Sparkles } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { useEntitlements } from "@/hooks/useEntitlements";
import {
  uploadChatAttachment,
  MAX_CHAT_ATTACHMENTS,
  fetchResearchProjects,
  fetchAllResearchPapers,
  getSkills,
  type ResearchProjectSummary,
} from "@/lib/api";
import type { ChatAttachment, ResearchPaperData, Skill } from "@/lib/types";
import { slugify } from "@/lib/slug";
import { ConfigSection, Segmented, footerBtnStyle, insertBtnStyle } from "@/components/chat/ChatConfigControls";
import VoiceInputButton from "@/components/chat/VoiceInputButton";

// Wire shape shared by every chat's attachment flow — see lib/types.ts.
type AttachmentData = ChatAttachment;

export interface CollectionRef {
  token: string;       // the literal /research/... text in the message
  project_id: string;
  paper_id?: string;
}

// Available tools that can be triggered with @ mention
const AVAILABLE_TOOLS = [
  {
    id: "scholar",
    label: "Scholar Search",
    description: "Search academic papers (Semantic Scholar) to cite",
    icon: "🔍",
    placeholder: "search query...",
  },
  // Future tools can be added here:
  // { id: "grammar_check", label: "Grammar Check", description: "Check grammar and style", icon: "✏️" },
  // { id: "translate", label: "Translate", description: "Translate section to another language", icon: "🌐" },
];

// Matches a partial slash command at the cursor. Fires as soon as the user types `/`
// so the autocomplete can suggest /research itself.
//   Group 1: command-name fragment (could be "", "r", "rese", "research").
//   Group 2: project-slug fragment (defined only once the user has typed the second `/`).
//   Group 3: paper-slug fragment (defined only once the user has typed the third `/`).
// Anchored to start-of-input or preceding whitespace so a slash mid-word doesn't fire.
const RESEARCH_RE = /(?:^|\s)\/([a-z]*)(?:\/([^/\s]*)(?:\/([^\s]*))?)?$/;
const RESEARCH_CMD = "research";

// `/skills <name>` command — a quick way to switch the active writing skill without
// opening the modal. Claims the `/s…` prefix namespace (research owns `/r…`). Group 1
// is the skill-name fragment typed after the command. The whole matched command is
// removed from the input on pick — it never becomes a chat message.
const SKILLS_CMD_RE = /(?:^|\s)\/(s(?:k(?:i(?:l(?:l(?:s)?)?)?)?)?)(?:[ \t]+([^\n]*))?$/i;

interface ChatInputProps {
  onSend: (content: string, attachments?: AttachmentData[], mentions?: CollectionRef[]) => void;
  onStop?: () => void;
  // External gate (role/plan/credits). When true, the input + send + attach
  // buttons go disabled and the placeholder/tooltip show `disabledReason`.
  // useEntitlements supplies both — see ChatPanel.tsx.
  disabled?: boolean;
  disabledReason?: string;
}

export default function ChatInput({ onSend, onStop, disabled = false, disabledReason }: ChatInputProps) {
  const [input, setInput] = useState("");
  const [showTools, setShowTools] = useState(false);
  const [toolFilter, setToolFilter] = useState("");
  const [selectedToolIdx, setSelectedToolIdx] = useState(0);
  const [attachments, setAttachments] = useState<AttachmentData[]>([]);
  const [uploading, setUploading] = useState(false);
  const [uploadErrors, setUploadErrors] = useState<string[]>([]);
  // /research/... autocomplete state. Three stages: "root" shows just the /research hint,
  // "projects" lists research-mode projects, "papers" lists papers in the active project.
  const [researchStage, setResearchStage] = useState<"root" | "projects" | "papers" | null>(null);
  const [researchFilter, setResearchFilter] = useState("");
  const [researchIdx, setResearchIdx] = useState(0);
  const [researchProjects, setResearchProjects] = useState<ResearchProjectSummary[]>([]);
  const [activeProject, setActiveProject] = useState<ResearchProjectSummary | null>(null);
  const [activePapers, setActivePapers] = useState<ResearchPaperData[]>([]);
  const papersCache = useRef<Map<string, ResearchPaperData[]>>(new Map());
  // Pending /research/... mentions for this draft. Pre-resolved on selection so the WS
  // payload carries IDs (the textarea text stays human-readable).
  const [mentions, setMentions] = useState<CollectionRef[]>([]);
  // /skills command state — a typeahead to switch the active writing skill inline.
  const [showSkills, setShowSkills] = useState(false);
  const [skillsFilter, setSkillsFilter] = useState("");
  const [skillsIdx, setSkillsIdx] = useState(0);
  const [skillList, setSkillList] = useState<Skill[]>([]);
  const skillsLoaded = useRef(false);
  // Brief confirmation shown after CLEARING a skill (auto-clears). Setting a skill
  // needs no toast — the persistent chip below the composer is the confirmation.
  const [skillNotice, setSkillNotice] = useState<string | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const { selectedText, selectionRange, isAgentProcessing, setSelectedText, currentProjectId, reasoningMode, setReasoningMode, editMode, setEditMode, planMode, setPlanMode, writingEffort, setWritingEffort,
    activeSkill, applyActiveSkill, refreshActiveSkill, skillError, setSkillError } =
    useEditorStore();

  // The active skill is account-wide and sticky server-side, so hydrate it on mount:
  // the chip must show a selection made in a previous session/tab, not just this one.
  // The store dedupes concurrent reads, so this shares the toolbar menu's request.
  useEffect(() => { refreshActiveSkill(); }, [refreshActiveSkill]);

  // Load the skill catalog once, lazily, the first time the user reaches for /skills.
  const ensureSkillsLoaded = useCallback(() => {
    if (skillsLoaded.current) return;
    skillsLoaded.current = true;
    getSkills("writing")
      .then((d) => setSkillList([...d.globals, ...d.user]))
      .catch((err) => {
        skillsLoaded.current = false; // allow a retry on the next trigger
        console.warn("getSkills failed:", err);
      });
  }, []);
  // Collections (/research mentions) are editor+ only — commenters/viewers can't cite them.
  const { canUseCollections } = useEntitlements();

  // Config popover (consolidates reasoning + edit mode + @/​/ inserts).
  const [configOpen, setConfigOpen] = useState(false);
  const configRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!configOpen) return;
    const onDown = (e: MouseEvent) => {
      if (configRef.current && !configRef.current.contains(e.target as Node)) setConfigOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [configOpen]);

  // Insert text (e.g. "@scholar ", "/research/") at the textarea cursor.
  const insertAtCursor = useCallback((text: string) => {
    const ta = textareaRef.current;
    const cursor = ta?.selectionStart ?? input.length;
    const before = input.slice(0, cursor);
    const sep = before && !before.endsWith(" ") && !before.endsWith("\n") ? " " : "";
    setInput(before + sep + text + input.slice(cursor));
    setConfigOpen(false);
    setTimeout(() => ta?.focus(), 0);
  }, [input]);

  // Insert "/skills " and open the skill typeahead. Unlike insertAtCursor, plain
  // text insertion wouldn't re-run handleInputChange's match, so we open the
  // dropdown explicitly (mirrors the /skills branch of handleInputChange).
  const insertSkillsCommand = useCallback(() => {
    const ta = textareaRef.current;
    const cursor = ta?.selectionStart ?? input.length;
    const before = input.slice(0, cursor);
    const sep = before && !before.endsWith(" ") && !before.endsWith("\n") ? " " : "";
    setInput(before + sep + "/skills " + input.slice(cursor));
    setConfigOpen(false);
    ensureSkillsLoaded();
    setShowSkills(true);
    setSkillsFilter("");
    setSkillsIdx(0);
    setShowTools(false);
    setResearchStage(null);
    setTimeout(() => ta?.focus(), 0);
  }, [input, ensureSkillsLoaded]);

  // Fetch the user's research projects once. The list rarely changes between sends,
  // and reloading on every keystroke would thrash the API. Skip entirely for roles
  // that can't use collections — they never see the /research autocomplete.
  useEffect(() => {
    if (!canUseCollections) return;
    let cancelled = false;
    fetchResearchProjects()
      .then((data) => {
        if (!cancelled) setResearchProjects(data.projects);
      })
      .catch((err) => {
        // Non-fatal — slash autocomplete just won't show projects. Console for debugging.
        console.warn("fetchResearchProjects failed:", err);
      });
    return () => {
      cancelled = true;
    };
  }, [canUseCollections]);

  // Auto-resize textarea
  useEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    textarea.style.height = "auto";
    textarea.style.height = Math.min(textarea.scrollHeight, 150) + "px";
  }, [input]);

  // Listen for "focus-chat" events from editor
  useEffect(() => {
    const handler = () => {
      textareaRef.current?.focus();
    };
    window.addEventListener("focus-chat", handler);
    return () => window.removeEventListener("focus-chat", handler);
  }, []);

  // Listen for "chat-prefill" events (starter-prompt chips in ChatPanel)
  useEffect(() => {
    const handler = (e: Event) => {
      const { text } = (e as CustomEvent).detail as { text: string };
      setInput(text);
      textareaRef.current?.focus();
    };
    window.addEventListener("chat-prefill", handler);
    return () => window.removeEventListener("chat-prefill", handler);
  }, []);

  // Filter tools based on what user typed after @
  const filteredTools = useMemo(() => {
    if (!showTools) return [];
    const q = toolFilter.toLowerCase();
    return AVAILABLE_TOOLS.filter(
      (t) => t.id.toLowerCase().includes(q) || t.label.toLowerCase().includes(q)
    );
  }, [showTools, toolFilter]);

  // Skill options matching what the user typed after /skills. A leading "Off" entry
  // (id "") clears the active skill. Filtering is case-insensitive on the name.
  const filteredSkills = useMemo<Skill[]>(() => {
    if (!showSkills) return [];
    const off: Skill = { id: "", name: "Off — no skill", description: "Clear the active skill", prompt: "", kind: "user" };
    const q = skillsFilter.trim().toLowerCase();
    const matched = q
      ? skillList.filter((s) => s.name.toLowerCase().includes(q) || (s.description ?? "").toLowerCase().includes(q))
      : skillList;
    // Show "Off" only when it's relevant (no filter, or it matches, or a skill is active).
    const showOff = !q || "off none clear".includes(q) || !!activeSkill;
    return showOff ? [off, ...matched] : matched;
  }, [showSkills, skillsFilter, skillList, activeSkill]);

  const pickSkill = useCallback((skill: Skill) => {
    // Strip the whole `/skills …` command from the input — it never gets sent.
    const cursor = textareaRef.current?.selectionStart ?? input.length;
    const before = input.slice(0, cursor);
    const after = input.slice(cursor);
    const cleaned = before.replace(SKILLS_CMD_RE, (m) => (m.startsWith(" ") || m.startsWith("\n") ? m[0] : "")) + after;
    setInput(cleaned);
    setShowSkills(false);
    setSkillsFilter("");
    const target = skill.id ? { id: skill.id, name: skill.name } : null;
    // Fire-and-forget; the store records skillError and rolls back on rejection.
    applyActiveSkill(target).catch(() => {});
    // Only clearing needs a toast — a set skill stays visible as the chip.
    setSkillNotice(null);
    if (!target) {
      setSkillNotice("Skill cleared");
      setTimeout(() => setSkillNotice(null), 2600);
    }
    setTimeout(() => textareaRef.current?.focus(), 0);
  }, [input, applyActiveSkill]);

  // Turn the active skill off from the chip's × (same path as picking "Off").
  const clearActiveSkill = useCallback(() => {
    applyActiveSkill(null).catch(() => {});
    setSkillNotice("Skill cleared");
    setTimeout(() => setSkillNotice(null), 2600);
  }, [applyActiveSkill]);

  // Fetch papers for a project on demand, caching per projectId so re-opening the
  // dropdown for the same project is instant.
  const loadPapersForProject = useCallback(async (projectId: string) => {
    const cached = papersCache.current.get(projectId);
    if (cached) {
      setActivePapers(cached);
      return;
    }
    try {
      const { papers } = await fetchAllResearchPapers(projectId);
      papersCache.current.set(projectId, papers);
      setActivePapers(papers);
    } catch (err) {
      console.warn("fetchAllResearchPapers failed:", err);
      setActivePapers([]);
    }
  }, []);

  const handleInputChange = useCallback((e: React.ChangeEvent<HTMLTextAreaElement>) => {
    const value = e.target.value;
    setInput(value);

    const cursor = e.target.selectionStart ?? value.length;
    const textUpToCursor = value.slice(0, cursor);

    // /skills <name> — claims the `/s…` prefix. Handle before /research (which owns
    // `/r…`) and @ tools so it wins its namespace unambiguously.
    const skillsMatch = textUpToCursor.match(SKILLS_CMD_RE);
    if (skillsMatch) {
      ensureSkillsLoaded();
      setShowSkills(true);
      setSkillsFilter(skillsMatch[2] ?? "");
      setSkillsIdx(0);
      setShowTools(false);
      setResearchStage(null);
      return;
    }
    setShowSkills(false);

    // /research/... slash mention takes priority over @ since both could match at the
    // same cursor in pathological inputs. Only editors can cite collections, so for
    // other roles we skip the mention entirely (it's treated as plain text).
    const slashMatch = canUseCollections ? textUpToCursor.match(RESEARCH_RE) : null;
    if (slashMatch) {
      const cmdPart = slashMatch[1] ?? "";
      const projPart = slashMatch[2];
      const paperPart = slashMatch[3];
      setShowTools(false);
      setToolFilter("");
      setResearchIdx(0);

      if (projPart === undefined) {
        // No second slash yet — user is still typing the command. Show the root
        // suggestion as long as what they've typed is a prefix of "research" (so
        // "/", "/r", "/res", "/research" all match; "/foo" bails out).
        if (RESEARCH_CMD.startsWith(cmdPart)) {
          setResearchStage("root");
          setResearchFilter(cmdPart);
          setActiveProject(null);
        } else {
          setResearchStage(null);
          setResearchFilter("");
        }
      } else if (cmdPart === RESEARCH_CMD) {
        if (paperPart === undefined) {
          // "/research/<partial>"
          setResearchStage("projects");
          setResearchFilter(projPart);
          setActiveProject(null);
        } else {
          // "/research/<projSlug>/<paperPartial>"
          const proj = researchProjects.find((p) => p.slug === projPart);
          setResearchStage("papers");
          setResearchFilter(paperPart);
          if (proj && (!activeProject || activeProject.id !== proj.id)) {
            setActiveProject(proj);
            loadPapersForProject(proj.id);
          } else if (!proj) {
            setActiveProject(null);
            setActivePapers([]);
          }
        }
      } else {
        // /something-else/...  — not our command.
        setResearchStage(null);
        setResearchFilter("");
      }
      return;
    }

    // @ tool mention (existing behavior)
    const atMatch = textUpToCursor.match(/(?:^|\s)@(\w*)$/);
    setResearchStage(null);
    setResearchFilter("");
    if (atMatch) {
      setShowTools(true);
      setToolFilter(atMatch[1]);
      setSelectedToolIdx(0);
    } else {
      setShowTools(false);
      setToolFilter("");
    }
  }, [researchProjects, activeProject, loadPapersForProject, canUseCollections]);

  const insertTool = useCallback((tool: typeof AVAILABLE_TOOLS[0]) => {
    const cursor = textareaRef.current?.selectionStart ?? input.length;
    const textBefore = input.slice(0, cursor);
    const textAfter = input.slice(cursor);
    // Replace @partial with @tool_id
    const replaced = textBefore.replace(/(?:^|\s)@\w*$/, (match) => {
      const prefix = match.startsWith(" ") ? " " : "";
      return `${prefix}@${tool.id} `;
    });
    setInput(replaced + textAfter);
    setShowTools(false);
    setToolFilter("");
    setTimeout(() => textareaRef.current?.focus(), 0);
  }, [input]);

  // Filter research projects by what the user typed after "/research/".
  const filteredResearchProjects = useMemo(() => {
    if (researchStage !== "projects") return [];
    const q = researchFilter.toLowerCase();
    if (!q) return researchProjects;
    return researchProjects.filter(
      (p) => p.slug.includes(q) || p.name.toLowerCase().includes(q),
    );
  }, [researchStage, researchFilter, researchProjects]);

  const filteredPapers = useMemo(() => {
    if (researchStage !== "papers") return [];
    const q = researchFilter.toLowerCase();
    if (!q) return activePapers.slice(0, 25);
    return activePapers
      .filter((p) => p.title.toLowerCase().includes(q) || slugify(p.title).includes(q))
      .slice(0, 25);
  }, [researchStage, researchFilter, activePapers]);

  // Replace the trailing /research/... fragment with a finalized token. The token is
  // what the user (and the message renderer) sees; the resolved IDs are tracked
  // separately in `mentions` so the WS payload can authorize them server-side.
  const insertResearchToken = useCallback(
    (token: string, ref: { project_id: string; paper_id?: string }, addTrailingSpace: boolean) => {
      const cursor = textareaRef.current?.selectionStart ?? input.length;
      const textBefore = input.slice(0, cursor);
      const textAfter = input.slice(cursor);
      const replaced = textBefore.replace(RESEARCH_RE, (match) => {
        const prefix = match.startsWith(" ") ? " " : "";
        return `${prefix}${token}${addTrailingSpace ? " " : ""}`;
      });
      const newInput = replaced + textAfter;
      setInput(newInput);
      if (addTrailingSpace) {
        // Finalized — stash the mention. We track every selection rather than parsing
        // the input on send because two papers can share a slugified title and we'd
        // lose the disambiguation.
        setMentions((prev) => [
          ...prev.filter((m) => m.token !== token),
          { token, ...ref },
        ]);
        setResearchStage(null);
        setResearchFilter("");
        setActiveProject(null);
      }
      setTimeout(() => textareaRef.current?.focus(), 0);
    },
    [input],
  );

  // Expand the typed prefix (e.g. "/", "/r", "/research") into "/research/" and
  // advance the dropdown to the projects stage.
  const expandResearchRoot = useCallback(() => {
    const cursor = textareaRef.current?.selectionStart ?? input.length;
    const textBefore = input.slice(0, cursor);
    const textAfter = input.slice(cursor);
    const replaced = textBefore.replace(RESEARCH_RE, (match) => {
      const prefix = match.startsWith(" ") ? " " : "";
      return `${prefix}/research/`;
    });
    setInput(replaced + textAfter);
    setResearchStage("projects");
    setResearchFilter("");
    setResearchIdx(0);
    setActiveProject(null);
    setTimeout(() => textareaRef.current?.focus(), 0);
  }, [input]);

  const pickResearchProject = useCallback(
    (proj: ResearchProjectSummary, finalize: boolean) => {
      const token = `/research/${proj.slug}`;
      if (finalize) {
        insertResearchToken(token, { project_id: proj.id }, true);
      } else {
        // Drill down: insert "/research/<slug>/" so the next keystroke filters papers.
        insertResearchToken(`${token}/`, { project_id: proj.id }, false);
        // Stash the whole-collection ref now, not only on finalize: a user who drills
        // in and then types their instruction without picking a paper still means
        // "cite from this collection". Without it the turn carries no collection_refs
        // and the agent reads "/research/<slug>/" as a file path.
        setMentions((prev) => [
          ...prev.filter((m) => m.token !== token),
          { token, project_id: proj.id },
        ]);
        setActiveProject(proj);
        loadPapersForProject(proj.id);
        setResearchStage("papers");
        setResearchFilter("");
        setResearchIdx(0);
      }
    },
    [insertResearchToken, loadPapersForProject],
  );

  const pickResearchPaper = useCallback(
    (paper: ResearchPaperData) => {
      if (!activeProject) return;
      const token = `/research/${activeProject.slug}/${slugify(paper.title)}`;
      // Picking a paper supersedes the drill-down collection ref: the collection token
      // is a substring of this one, so handleSend's containment check would otherwise
      // forward both and widen a pinned citation back to the whole collection.
      setMentions((prev) =>
        prev.filter((m) => !(m.project_id === activeProject.id && !m.paper_id)),
      );
      insertResearchToken(token, { project_id: activeProject.id, paper_id: paper.id }, true);
    },
    [activeProject, insertResearchToken],
  );

  const handleFileUpload = useCallback(async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    if (!files.length || !currentProjectId) return;
    setUploadErrors([]);
    // Cap per message; extras are reported, not silently dropped. Uploads run
    // sequentially (each triggers PDF extraction + an embed job server-side) and
    // chips appear one-by-one as they land — that IS the progress indicator.
    const room = Math.max(0, MAX_CHAT_ATTACHMENTS - attachments.length);
    const toUpload = files.slice(0, room);
    const errors: string[] = files.slice(room).map(
      (f) => `${f.name}: limit of ${MAX_CHAT_ATTACHMENTS} files per message`,
    );
    setUploading(true);
    try {
      for (const file of toUpload) {
        try {
          const result = await uploadChatAttachment(currentProjectId, file);
          setAttachments(prev => [...prev, result]);
        } catch (err) {
          console.error("Failed to upload attachment:", err);
          errors.push(`${file.name}: ${err instanceof Error ? err.message : "upload failed"}`);
        }
      }
    } finally {
      setUploading(false);
      setUploadErrors(errors);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }, [currentProjectId, attachments.length]);

  const removeAttachment = useCallback((id: string) => {
    setAttachments(prev => prev.filter(a => a.attachment_id !== id));
  }, []);

  const handleSend = useCallback(() => {
    const trimmed = input.trim();
    if (!trimmed || isAgentProcessing) return;
    // Only forward mentions whose token still appears in the message — if the user
    // deleted the slash-mention text by hand, the resolved ID shouldn't tag along.
    const usedMentions = mentions.filter((m) => trimmed.includes(m.token));
    onSend(
      trimmed,
      attachments.length > 0 ? attachments : undefined,
      usedMentions.length > 0 ? usedMentions : undefined,
    );
    setInput("");
    setAttachments([]);
    setUploadErrors([]);
    setMentions([]);
    setShowTools(false);
    setShowSkills(false);
    setResearchStage(null);
    setResearchFilter("");
    setActiveProject(null);
  }, [input, isAgentProcessing, onSend, attachments, mentions]);

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      // /skills dropdown gets the key events first when it's open.
      if (showSkills && filteredSkills.length > 0) {
        if (e.key === "ArrowDown") {
          e.preventDefault();
          setSkillsIdx((i) => Math.min(i + 1, filteredSkills.length - 1));
          return;
        }
        if (e.key === "ArrowUp") {
          e.preventDefault();
          setSkillsIdx((i) => Math.max(i - 1, 0));
          return;
        }
        if (e.key === "Tab" || e.key === "Enter") {
          e.preventDefault();
          pickSkill(filteredSkills[skillsIdx]);
          return;
        }
        if (e.key === "Escape") {
          e.preventDefault();
          setShowSkills(false);
          return;
        }
      }

      // /research/... dropdown gets the key events first when it's open.
      if (researchStage) {
        const list =
          researchStage === "projects"
            ? filteredResearchProjects
            : researchStage === "papers"
              ? filteredPapers
              : [];
        const canPick = researchStage !== "root" && list.length > 0;
        if (e.key === "ArrowDown" && canPick) {
          e.preventDefault();
          setResearchIdx((i) => Math.min(i + 1, list.length - 1));
          return;
        }
        if (e.key === "ArrowUp" && canPick) {
          e.preventDefault();
          setResearchIdx((i) => Math.max(i - 1, 0));
          return;
        }
        if (researchStage === "root" && (e.key === "Tab" || e.key === "Enter")) {
          e.preventDefault();
          expandResearchRoot();
          return;
        }
        if (researchStage === "projects" && (e.key === "Tab" || e.key === "Enter")) {
          if (!filteredResearchProjects.length) {
            if (e.key === "Enter") {
              e.preventDefault();
              return;
            }
            return;
          }
          e.preventDefault();
          // Tab drills deeper (into papers); Enter finalizes a whole-collection mention.
          pickResearchProject(filteredResearchProjects[researchIdx], e.key === "Enter");
          return;
        }
        if (researchStage === "papers" && (e.key === "Tab" || e.key === "Enter") && filteredPapers.length > 0) {
          e.preventDefault();
          pickResearchPaper(filteredPapers[researchIdx]);
          return;
        }
        if (e.key === "Escape") {
          e.preventDefault();
          setResearchStage(null);
          setResearchFilter("");
          return;
        }
        // Otherwise fall through — typing more characters narrows the filter.
      }

      if (showTools && filteredTools.length > 0) {
        if (e.key === "ArrowDown") {
          e.preventDefault();
          setSelectedToolIdx((i) => Math.min(i + 1, filteredTools.length - 1));
          return;
        }
        if (e.key === "ArrowUp") {
          e.preventDefault();
          setSelectedToolIdx((i) => Math.max(i - 1, 0));
          return;
        }
        if (e.key === "Tab" || e.key === "Enter") {
          e.preventDefault();
          insertTool(filteredTools[selectedToolIdx]);
          return;
        }
        if (e.key === "Escape") {
          e.preventDefault();
          setShowTools(false);
          return;
        }
      }

      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        handleSend();
      }
    },
    [handleSend, showTools, filteredTools, selectedToolIdx, insertTool, showSkills, filteredSkills, skillsIdx, pickSkill]
  );

  return (
    <div
      className="border-t p-3"
      style={{
        backgroundColor: "var(--bg-2)",
        borderColor: "var(--rule)",
        position: "relative",
      }}
    >
      {/* /research/... autocomplete dropdown */}
      {researchStage && (
        <div
          className="fadein"
          style={{
            position: "absolute",
            left: 12,
            right: 12,
            bottom: "calc(100% - 2px)",
            background: "var(--bg)",
            border: "1px solid var(--rule)",
            borderRadius: 10,
            boxShadow: "0 8px 24px rgba(0,0,0,.12)",
            padding: 4,
            zIndex: 10,
            maxHeight: 280,
            overflowY: "auto",
          }}
        >
          <div
            style={{
              fontSize: 10,
              color: "var(--ink-4)",
              fontFamily: "var(--font-mono)",
              padding: "4px 8px",
              letterSpacing: ".06em",
              textTransform: "uppercase",
            }}
          >
            {researchStage === "root" && "Research Collections"}
            {researchStage === "projects" && "Research Projects"}
            {researchStage === "papers" && `Papers in "${activeProject?.name ?? ""}"`}
          </div>

          {researchStage === "root" && (
            <button
              onClick={() => expandResearchRoot()}
              style={{
                width: "100%",
                padding: "8px 10px",
                borderRadius: 8,
                border: "none",
                background: "color-mix(in oklab, var(--accent) 10%, transparent)",
                cursor: "pointer",
                display: "flex",
                alignItems: "center",
                gap: 10,
                textAlign: "left",
              }}
            >
              <Library size={14} style={{ color: "var(--accent)" }} />
              <div style={{ flex: 1 }}>
                <div style={{ display: "flex", alignItems: "baseline", gap: 6 }}>
                  <span style={{ fontFamily: "var(--font-mono)", fontSize: 12, fontWeight: 700, color: "var(--accent)" }}>
                    /research
                  </span>
                  <span style={{ fontSize: 12, color: "var(--ink-2)" }}>
                    Cite from a research collection
                  </span>
                </div>
                <div style={{ fontSize: 11, color: "var(--ink-4)", marginTop: 1 }}>
                  Press <span className="kbd" style={{ fontSize: 9 }}>Enter</span> or{" "}
                  <span className="kbd" style={{ fontSize: 9 }}>Tab</span> to pick a project
                </div>
              </div>
            </button>
          )}

          {researchStage === "projects" && filteredResearchProjects.length === 0 && (
            <div style={{ padding: "8px 10px", fontSize: 11, color: "var(--ink-4)" }}>
              {researchProjects.length === 0
                ? "No research projects yet. Create one in research mode to add papers."
                : "No projects match."}
            </div>
          )}

          {researchStage === "projects" &&
            filteredResearchProjects.map((proj, i) => (
              <button
                key={proj.id}
                onClick={() => pickResearchProject(proj, false)}
                onMouseEnter={() => setResearchIdx(i)}
                style={{
                  width: "100%",
                  padding: "8px 10px",
                  borderRadius: 8,
                  border: "none",
                  background: i === researchIdx ? "color-mix(in oklab, var(--accent) 10%, transparent)" : "transparent",
                  cursor: "pointer",
                  display: "flex",
                  alignItems: "center",
                  gap: 10,
                  textAlign: "left",
                }}
              >
                <Library size={14} style={{ color: "var(--accent)" }} />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ display: "flex", alignItems: "baseline", gap: 6 }}>
                    <span style={{ fontFamily: "var(--font-mono)", fontSize: 12, fontWeight: 700, color: "var(--accent)" }}>
                      /research/{proj.slug}
                    </span>
                    <span style={{ fontSize: 12, color: "var(--ink-2)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {proj.name}
                    </span>
                  </div>
                  <div style={{ fontSize: 11, color: "var(--ink-4)", marginTop: 1 }}>
                    {proj.paper_count} paper{proj.paper_count === 1 ? "" : "s"} · Enter to cite whole collection · Tab to pick a specific paper
                  </div>
                </div>
              </button>
            ))}

          {researchStage === "papers" && filteredPapers.length === 0 && (
            <div style={{ padding: "8px 10px", fontSize: 11, color: "var(--ink-4)" }}>
              {activePapers.length === 0 ? "Loading…" : "No papers match."}
            </div>
          )}

          {researchStage === "papers" &&
            filteredPapers.map((paper, i) => (
              <button
                key={paper.id}
                onClick={() => pickResearchPaper(paper)}
                onMouseEnter={() => setResearchIdx(i)}
                style={{
                  width: "100%",
                  padding: "8px 10px",
                  borderRadius: 8,
                  border: "none",
                  background: i === researchIdx ? "color-mix(in oklab, var(--accent) 10%, transparent)" : "transparent",
                  cursor: "pointer",
                  display: "flex",
                  alignItems: "flex-start",
                  gap: 10,
                  textAlign: "left",
                }}
              >
                <BookOpen size={14} style={{ color: "var(--accent-2)", marginTop: 2 }} />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: 12, fontWeight: 600, color: "var(--ink)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {paper.title}
                  </div>
                  <div style={{ fontSize: 11, color: "var(--ink-4)", marginTop: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {paper.authors || "Unknown authors"}{paper.year ? ` · ${paper.year}` : ""}{paper.venue ? ` · ${paper.venue}` : ""}
                  </div>
                </div>
              </button>
            ))}
        </div>
      )}

      {/* /skills autocomplete dropdown */}
      {showSkills && filteredSkills.length > 0 && (
        <div
          className="fadein"
          style={{
            position: "absolute", left: 12, right: 12, bottom: "calc(100% - 2px)",
            background: "var(--bg)", border: "1px solid var(--rule)", borderRadius: 10,
            boxShadow: "0 8px 24px rgba(0,0,0,.12)", padding: 4, zIndex: 10,
            maxHeight: 280, overflowY: "auto",
          }}
        >
          <div style={{ fontSize: 10, color: "var(--ink-4)", fontFamily: "var(--font-mono)", padding: "4px 8px", letterSpacing: ".06em", textTransform: "uppercase" }}>
            Skills · switch active
          </div>
          {filteredSkills.map((s, i) => {
            const isOff = s.id === "";
            const isActive = !isOff && activeSkill?.id === s.id;
            return (
              <button
                key={s.id || "__off__"}
                onClick={() => pickSkill(s)}
                onMouseEnter={() => setSkillsIdx(i)}
                style={{
                  width: "100%", padding: "8px 10px", borderRadius: 8, border: "none",
                  background: i === skillsIdx ? "color-mix(in oklab, var(--accent) 10%, transparent)" : "transparent",
                  cursor: "pointer", display: "flex", alignItems: "center", gap: 10, textAlign: "left",
                }}
              >
                {isOff
                  ? <X size={14} style={{ color: "var(--ink-3)" }} />
                  : <Sparkles size={14} style={{ color: s.kind === "global" ? "var(--accent)" : "var(--accent-2)" }} />}
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    <span style={{ fontSize: 12, fontWeight: 600, color: "var(--ink)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {s.name}
                    </span>
                    {isActive && <span style={{ fontSize: 9, color: "var(--accent)", fontFamily: "var(--font-mono)", textTransform: "uppercase" }}>active</span>}
                    {!isOff && <span style={{ fontSize: 9, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>{s.kind === "global" ? "built-in" : "yours"}</span>}
                  </div>
                  {s.description && (
                    <div style={{ fontSize: 11, color: "var(--ink-4)", marginTop: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {s.description}
                    </div>
                  )}
                </div>
              </button>
            );
          })}
        </div>
      )}

      {/* Tool autocomplete dropdown */}
      {showTools && filteredTools.length > 0 && (
        <div
          className="fadein"
          style={{
            position: "absolute",
            left: 12,
            right: 12,
            bottom: "calc(100% - 2px)",
            background: "var(--bg)",
            border: "1px solid var(--rule)",
            borderRadius: 10,
            boxShadow: "0 8px 24px rgba(0,0,0,.12)",
            padding: 4,
            zIndex: 10,
          }}
        >
          <div
            style={{
              fontSize: 10,
              color: "var(--ink-4)",
              fontFamily: "var(--font-mono)",
              padding: "4px 8px",
              letterSpacing: ".06em",
              textTransform: "uppercase",
            }}
          >
            Tools
          </div>
          {filteredTools.map((tool, i) => (
            <button
              key={tool.id}
              onClick={() => insertTool(tool)}
              style={{
                width: "100%",
                padding: "8px 10px",
                borderRadius: 8,
                border: "none",
                background: i === selectedToolIdx ? "color-mix(in oklab, var(--accent) 10%, transparent)" : "transparent",
                cursor: "pointer",
                display: "flex",
                alignItems: "center",
                gap: 10,
                textAlign: "left",
              }}
              onMouseEnter={() => setSelectedToolIdx(i)}
            >
              <span style={{ fontSize: 16 }}>{tool.icon}</span>
              <div style={{ flex: 1 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                  <span
                    style={{
                      fontFamily: "var(--font-mono)",
                      fontSize: 12,
                      fontWeight: 700,
                      color: "var(--accent)",
                    }}
                  >
                    @{tool.id}
                  </span>
                  <span style={{ fontSize: 12, color: "var(--ink-2)" }}>{tool.label}</span>
                </div>
                <div style={{ fontSize: 11, color: "var(--ink-4)", marginTop: 1 }}>
                  {tool.description}
                </div>
              </div>
            </button>
          ))}
        </div>
      )}

      {/* Hidden file input */}
      <input
        ref={fileInputRef}
        type="file"
        accept=".pdf,.png,.jpg,.jpeg,.webp"
        multiple
        onChange={handleFileUpload}
        style={{ display: "none" }}
      />

      {/* Attachment previews */}
      {attachments.length > 0 && (
        <div style={{ display: "flex", gap: 6, marginBottom: 8, flexWrap: "wrap" }}>
          {attachments.map(a => (
            <div
              key={a.attachment_id}
              className="flex items-center gap-1.5 px-2 py-1 rounded text-xs border"
              style={{
                backgroundColor: "var(--bg-3)",
                borderColor: a.file_type === "pdf" ? "var(--accent)" : "var(--accent-2)",
                color: "var(--ink-2)",
              }}
            >
              {a.file_type === "pdf" ? <FileText size={11} style={{ color: "var(--accent)" }} /> : <ImageIcon size={11} style={{ color: "var(--accent-2)" }} />}
              <span
                style={{ maxWidth: 120, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
                title={a.paper_id ? `In your collection as "${a.paper_title}" — the assistant can read inside it` : a.filename}
              >
                {a.filename}
              </span>
              {/* An ingested PDF is readable in depth rather than skimmed, which
                  is worth telling the user before they send. */}
              {a.paper_id && (
                <span style={{ fontSize: 9.5, color: "var(--ok)", fontFamily: "var(--font-mono)", letterSpacing: ".02em" }}>
                  in library
                </span>
              )}
              <button onClick={() => removeAttachment(a.attachment_id)} className="hover:opacity-80">
                <X size={10} style={{ color: "var(--ink-3)" }} />
              </button>
            </div>
          ))}
        </div>
      )}

      {/* Uploading indicator */}
      {uploading && (
        <div className="flex items-center gap-2 mb-2 text-xs" style={{ color: "var(--ink-3)" }}>
          <Loader2 size={12} className="animate-spin" /> Uploading attachment…
        </div>
      )}

      {/* Per-file upload failures — one bad file never blocks the rest */}
      {uploadErrors.length > 0 && (
        <div className="flex items-start gap-2 mb-2 text-xs" style={{ color: "var(--err)" }}>
          <span style={{ flex: 1 }}>Couldn&apos;t attach: {uploadErrors.join("; ")}</span>
          <button onClick={() => setUploadErrors([])} className="hover:opacity-80" aria-label="Dismiss upload errors">
            <X size={10} style={{ color: "var(--ink-3)" }} />
          </button>
        </div>
      )}

      {/* Show selected text indicator */}
      {selectedText && (
        <div
          className="flex items-center justify-between mb-2 p-2 rounded text-xs border"
          style={{
            backgroundColor: "var(--bg-3)",
            borderColor: "var(--accent)",
          }}
        >
          <div className="flex items-center gap-1.5">
            <Code size={12} style={{ color: "var(--accent)" }} />
            <span style={{ color: "var(--accent)" }}>
              {selectionRange
                ? `Selection attached (lines ${selectionRange.startLine}-${selectionRange.endLine})`
                : "Selection attached"}
            </span>
          </div>
          <button
            onClick={() => setSelectedText(null, null)}
            className="hover:opacity-80"
          >
            <X size={12} style={{ color: "var(--ink-3)" }} />
          </button>
        </div>
      )}

      {/* A rejected save used to be invisible here — the chip just reverted, which
          reads as "the app dropped my skill". Say so instead. Cleared on the next pick. */}
      {skillError && (
        <div
          className="flex items-center justify-between mb-2 p-2 rounded text-xs border"
          style={{ backgroundColor: "var(--bg-3)", borderColor: "var(--err, #ef4444)", color: "var(--err, #ef4444)" }}
        >
          <span className="truncate">{skillError}</span>
          <button onClick={() => setSkillError(null)} title="Dismiss" className="hover:opacity-80" style={{ flexShrink: 0 }}>
            <X size={12} />
          </button>
        </div>
      )}

      {/* Active skill — persists for as long as the skill is selected. The selection
          is account-wide and sticky (the backend re-resolves + injects it into the
          system prompt on every message), so the composer must keep showing it. */}
      {activeSkill && (
        <div
          className="flex items-center justify-between mb-2 p-2 rounded text-xs border"
          style={{
            backgroundColor: "color-mix(in oklab, var(--accent) 8%, var(--bg-3))",
            borderColor: "var(--accent)",
          }}
        >
          <div className="flex items-center gap-1.5 min-w-0">
            <Sparkles size={12} style={{ color: "var(--accent)", flexShrink: 0 }} />
            <span className="truncate" style={{ color: "var(--accent)" }}>
              Skill: {activeSkill.name}
            </span>
          </div>
          <button
            onClick={clearActiveSkill}
            title="Turn off this skill"
            className="hover:opacity-80"
            style={{ flexShrink: 0 }}
          >
            <X size={12} style={{ color: "var(--ink-3)" }} />
          </button>
        </div>
      )}

      {/* Skill-cleared confirmation (auto-clears) */}
      {skillNotice && (
        <div
          className="flex items-center gap-1.5 mb-2 p-2 rounded text-xs border animate-fadeIn"
          style={{ backgroundColor: "color-mix(in oklab, var(--accent) 8%, var(--bg-3))", borderColor: "var(--accent)", color: "var(--accent)" }}
        >
          <Sparkles size={12} /> {skillNotice}
        </div>
      )}

      <div className="flex items-end gap-2">
        <textarea
          ref={textareaRef}
          value={input}
          onChange={handleInputChange}
          onKeyDown={handleKeyDown}
          placeholder={
            disabled
              ? (disabledReason || "AI is not available")
              : isAgentProcessing
                ? "AI is processing..."
                : "Ask AI to modify your LaTeX... (@ tools · / research · /skills)"
          }
          disabled={isAgentProcessing || disabled}
          title={disabled ? disabledReason : undefined}
          rows={1}
          className="textarea flex-1 resize-none text-sm disabled:opacity-50"
          style={{ fontSize: 13, minHeight: 36, padding: "8px 12px" }}
        />
        {isAgentProcessing && onStop ? (
          <button
            onClick={onStop}
            className="btn icon sm animate-fadeIn"
            style={{ background: "var(--err)", borderColor: "var(--err)", color: "white" }}
            title="Stop generating"
          >
            <Square size={14} fill="white" />
          </button>
        ) : (
          <button
            onClick={handleSend}
            disabled={!input.trim() || isAgentProcessing || disabled}
            className="btn accent icon sm"
            title={disabled ? disabledReason : "Send (Enter)"}
          >
            <Send size={14} />
          </button>
        )}
      </div>

      {/* Footer: attach + a single Config popover (reasoning · edit mode · @/ inserts) */}
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginTop: 6, fontSize: 10, color: "var(--ink-4)", fontFamily: "var(--font-mono)" }}>
        <button
          onClick={() => fileInputRef.current?.click()}
          disabled={uploading || isAgentProcessing || disabled}
          title={disabled ? (disabledReason || "AI is not available") : "Attach PDF or image"}
          className="hover:opacity-80 disabled:opacity-40"
          style={footerBtnStyle}
        >
          <Paperclip size={13} style={{ color: "var(--ink-1)" }} />
          <span>Attach</span>
        </button>

        <VoiceInputButton
          inputRef={textareaRef}
          value={input}
          onChange={setInput}
          disabled={isAgentProcessing || disabled}
        />

        <div ref={configRef} style={{ position: "relative" }}>
          <button
            onClick={() => setConfigOpen((o) => !o)}
            title="Config — reasoning, edit mode, and tools"
            className="hover:opacity-80"
            style={{ ...footerBtnStyle, background: configOpen ? "color-mix(in oklab, var(--accent) 12%, var(--bg-3))" : "var(--bg-3)" }}
          >
            <SlidersHorizontal size={13} style={{ color: "var(--accent)" }} />
            <span>Config</span>
          </button>

          {configOpen && (
            <div
              className="card menu-pop from-bottom-right"
              style={{ position: "absolute", right: 0, bottom: "calc(100% + 6px)", width: 250, padding: 0, zIndex: 50, overflow: "hidden", fontFamily: "var(--font-ui)" }}
            >
              <ConfigSection label="Edit mode">
                <Segmented
                  options={[
                    { v: "manual", label: "Manual" },
                    { v: "plan", label: "Plan" },
                    { v: "autonomous", label: "Auto", badge: "beta" },
                  ]}
                  value={planMode ? "plan" : editMode}
                  onChange={(v) => {
                    // One control for three mutually exclusive behaviours, because
                    // they ARE mutually exclusive: plan mode binds no edit tool,
                    // autonomous applies without asking, manual asks each time.
                    // Two independent toggles would let the user express
                    // "plan + autonomous", which the server has to silently
                    // resolve — better not to offer it.
                    if (v === "plan") setPlanMode(true);
                    else {
                      setPlanMode(false);
                      setEditMode(v as "manual" | "autonomous");
                    }
                  }}
                />
                <div style={{ fontSize: 10, color: "var(--ink-3)", marginTop: 6, lineHeight: 1.4 }}>
                  {planMode
                    ? "Investigates and proposes a plan. Changes nothing — no edit tools are given to the AI."
                    : editMode === "autonomous"
                      ? "Applies its edits with NO review step. Faster, but nothing pauses for you — use Rewind on the message to undo the whole turn."
                      : "Proposes each edit and waits for you to Accept or Reject it."}
                </div>
              </ConfigSection>
              <ConfigSection label="Reasoning">
                <Segmented
                  options={[{ v: "off", label: "Off" }, { v: "hybrid", label: "Hybrid" }, { v: "on", label: "On" }]}
                  value={reasoningMode}
                  onChange={(v) => setReasoningMode(v as "on" | "off" | "hybrid")}
                />
              </ConfigSection>
              <ConfigSection label="Depth">
                <Segmented
                  options={[{ v: "min", label: "Min" }, { v: "medium", label: "Medium" }, { v: "max", label: "Max" }]}
                  value={writingEffort}
                  onChange={(v) => setWritingEffort(v as "min" | "medium" | "max")}
                />
                <div style={{ fontSize: 10, color: "var(--ink-3)", marginTop: 6, lineHeight: 1.4 }}>
                  {writingEffort === "max"
                    ? "Reads inside your papers' PDFs — real method, results and numbers. Slower on first read of each paper."
                    : writingEffort === "min"
                      ? "Chat and LaTeX editing only. No paper search and no collection — it can cite only keys already in your .bib."
                      : "Cites from abstracts (default). Switch to Max when you need method or results detail."}
                </div>
              </ConfigSection>
              <ConfigSection label="Insert" last>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  <button onClick={() => insertAtCursor("@scholar ")} className="hover:opacity-80" style={insertBtnStyle} title="Search papers to cite (Semantic Scholar)">
                    <BookOpen size={12} style={{ color: "var(--accent)" }} /> @ Scholar
                  </button>
                  {canUseCollections && (
                    <button onClick={() => insertAtCursor("/research/")} className="hover:opacity-80" style={insertBtnStyle} title="Cite from a saved research collection">
                      <Library size={12} style={{ color: "var(--accent)" }} /> / Research
                    </button>
                  )}
                  <button onClick={insertSkillsCommand} className="hover:opacity-80" style={insertBtnStyle} title="Switch the active writing skill">
                    <Sparkles size={12} style={{ color: "var(--accent)" }} /> / Skills
                  </button>
                </div>
              </ConfigSection>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

