"use client";

import { useState, useEffect, useRef, useCallback } from "react";
import type { ComponentType, ReactNode } from "react";
import { useRouter } from "next/navigation";
import {
  ChevronRight, Check, Loader2, Download, FileArchive, FileText, Share2,
  LayoutDashboard, PanelLeft, Palette, BookOpen, LifeBuoy,
} from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { fetchProjectZipBlob, fetchPdfBlobUrl } from "@/lib/api";
import SupportModal from "@/components/SupportModal";
import { LOCAL_MODE } from "@/lib/env";

// ── Menu model ───────────────────────────────────────────────────────────────
// The whole menubar is data-driven: to add a future feature, drop another node
// into the `menus` array built inside MenuBar(). Wiring an action is just giving
// it an `onSelect` (see `downloadZip` below for the pattern). A node is one of:
//   • separator — a horizontal rule between groups
//   • action    — a clickable row (icon? hint? disabled? danger? active-check?)
//   • submenu   — a row that opens a nested panel (`children`)
type IconType = ComponentType<{ size?: number; className?: string; style?: React.CSSProperties }>;

type MenuNode =
  | { kind: "separator" }
  | {
      kind: "action";
      id: string;
      label: string;
      icon?: IconType;
      hint?: string;        // right-aligned shortcut / status (e.g. "⌘S")
      disabled?: boolean;
      danger?: boolean;     // red text for destructive actions
      active?: boolean;     // show a trailing check (e.g. the current theme)
      busy?: boolean;       // swap icon for a spinner and block clicks while running
      keepOpen?: boolean;   // keep the menu open & spinning until onSelect settles
      onSelect?: () => void | Promise<void>;
    }
  | {
      kind: "submenu";
      id: string;
      label: string;
      icon?: IconType;
      children: MenuNode[];
    };

interface TopMenu {
  id: string;
  label: string;
  items: MenuNode[];
}

// One row inside a dropdown panel. Owns its own hover state so highlighting is
// declarative (no manual DOM style mutation). `forceHover` keeps a submenu's
// parent row lit while its child panel is open.
function MenuRow({
  icon, label, hint, trailing, disabled, danger, busy, forceHover, onClick,
}: {
  icon?: IconType;
  label: string;
  hint?: string;
  trailing?: ReactNode;
  disabled?: boolean;
  danger?: boolean;
  busy?: boolean;
  forceHover?: boolean;
  onClick?: () => void;
}) {
  const [hover, setHover] = useState(false);
  // A busy row is non-clickable like a disabled one, but it stays fully opaque
  // and shows a spinner instead of being dimmed — it's working, not unavailable.
  const inert = disabled || busy;
  const lit = (hover || forceHover) && !inert;
  const color = disabled ? "var(--ink-4)" : danger ? "var(--err)" : "var(--ink)";
  const Icon = busy ? Loader2 : icon;
  return (
    <button
      type="button"
      disabled={inert}
      onClick={onClick}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      className="w-full flex items-center gap-2"
      style={{
        background: lit ? "color-mix(in oklab, var(--ink) 7%, transparent)" : "transparent",
        border: "none", borderRadius: 5, color,
        cursor: busy ? "progress" : disabled ? "not-allowed" : "pointer",
        textAlign: "left", whiteSpace: "nowrap", padding: "5px 8px",
        fontSize: 12, opacity: disabled ? 0.5 : 1, transition: "background .1s",
      }}
    >
      {Icon
        ? <Icon size={14} className={busy ? "animate-spin" : undefined} style={{ color: busy ? "var(--accent)" : danger ? "var(--err)" : "var(--ink-3)", flexShrink: 0 }} />
        : <span style={{ width: 14, flexShrink: 0 }} />}
      <span style={{ flex: 1 }}>{label}</span>
      {hint && (
        <span style={{ fontSize: 10, color: "var(--ink-4)", fontFamily: "var(--font-mono)", marginLeft: 14 }}>
          {hint}
        </span>
      )}
      {trailing}
    </button>
  );
}

// A dropdown panel. Recurses for submenus. `onClose` tears the whole menubar
// down after an action is chosen.
function MenuPanel({ items, onSelect }: { items: MenuNode[]; onSelect: (node: MenuNode) => void }) {
  const [openSub, setOpenSub] = useState<string | null>(null);
  return (
    <div className="card animate-fadeIn" style={{ minWidth: 190, padding: 4 }}>
      {items.map((node, i) => {
        if (node.kind === "separator") {
          return <div key={`sep-${i}`} style={{ height: 1, background: "var(--rule)", margin: "4px 6px" }} />;
        }
        if (node.kind === "submenu") {
          // Open on hover, or pinned open while one of its children is mid-run —
          // so the spinner stays visible even if the mouse drifts off the row.
          const childBusy = node.children.some((c) => c.kind === "action" && c.busy);
          const open = openSub === node.id || childBusy;
          return (
            <div key={node.id} style={{ position: "relative" }} onMouseEnter={() => setOpenSub(node.id)}>
              <MenuRow
                icon={node.icon}
                label={node.label}
                forceHover={open}
                trailing={<ChevronRight size={13} style={{ color: "var(--ink-3)", marginLeft: 14 }} />}
              />
              {open && (
                <div style={{ position: "absolute", top: -5, left: "100%", paddingLeft: 4, zIndex: 70 }}>
                  <MenuPanel items={node.children} onSelect={onSelect} />
                </div>
              )}
            </div>
          );
        }
        // action
        return (
          <div key={node.id} onMouseEnter={() => { if (!node.busy) setOpenSub(null); }}>
            <MenuRow
              icon={node.icon}
              label={node.label}
              hint={node.hint}
              disabled={node.disabled}
              danger={node.danger}
              busy={node.busy}
              trailing={node.active ? <Check size={13} style={{ color: "var(--accent)", marginLeft: 14 }} /> : undefined}
              onClick={() => onSelect(node)}
            />
          </div>
        );
      })}
    </div>
  );
}

export default function MenuBar() {
  const router = useRouter();
  const {
    currentProjectId, theme, setTheme, toggleSidebar, setShowShareModal, myRole,
  } = useEditorStore();

  const [openMenu, setOpenMenu] = useState<string | null>(null);
  const [hoverMenu, setHoverMenu] = useState<string | null>(null);
  const [supportOpen, setSupportOpen] = useState(false);
  const [toast, setToast] = useState<string | null>(null);
  // id of the action whose async work is in flight (e.g. "dl-zip"). Drives the
  // inline spinner + the click block on that row.
  const [busyId, setBusyId] = useState<string | null>(null);
  const barRef = useRef<HTMLDivElement>(null);

  const showToast = useCallback((msg: string | null) => {
    setToast(msg);
    if (msg) window.setTimeout(() => setToast((t) => (t === msg ? null : t)), 3000);
  }, []);

  // Close the open menu on outside click or Escape.
  useEffect(() => {
    if (!openMenu) return;
    const onDown = (e: MouseEvent) => {
      if (barRef.current && !barRef.current.contains(e.target as Node)) setOpenMenu(null);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpenMenu(null); };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [openMenu]);

  const canShare = myRole === "owner" || myRole === "editor";

  // Central dispatch for a chosen row. Plain actions fire and the menu closes.
  // A `keepOpen` action (the downloads) instead keeps the menu open, marks the
  // row busy so it spins and can't be re-clicked, and only closes once its
  // promise settles — so the user always sees that something is happening.
  const runAction = useCallback((node: MenuNode) => {
    if (node.kind !== "action" || !node.onSelect) { setOpenMenu(null); return; }
    if (node.busy) return; // already running — ignore repeat clicks
    if (node.keepOpen) {
      if (busyId) return; // one managed download at a time
      setBusyId(node.id);
      Promise.resolve(node.onSelect()).finally(() => {
        setBusyId(null);
        setOpenMenu(null);
      });
    } else {
      setOpenMenu(null);
      void node.onSelect();
    }
  }, [busyId]);

  // Download the whole project as a .zip. Read live state at click time so the
  // handler isn't stale, fetch with the auth header (a plain <a> can't), then
  // trigger a browser download via a throwaway anchor.
  const downloadZip = useCallback(async () => {
    const pid = useEditorStore.getState().currentProjectId;
    if (!pid) return;
    showToast("Preparing .zip…");
    try {
      const blob = await fetchProjectZipBlob(pid);
      const raw = useEditorStore.getState().currentProjectName || "project";
      const fname = raw.replace(/[^\w.-]+/g, "_").replace(/^[._]+|[._]+$/g, "") || "project";
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${fname}.zip`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      // Blob URLs leak until revoked; 60s is plenty for the download to start.
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
      showToast(null);
    } catch (err) {
      const status = (err as { status?: number })?.status;
      showToast(status === 404 ? "Nothing to export yet." : "Couldn't export project.");
      console.error("ZIP export failed:", err);
    }
  }, [showToast]);

  // Open the compiled PDF for the active .tex tab in a new tab (mirrors the
  // toolbar's PDF button).
  const downloadPdf = useCallback(async () => {
    const pid = useEditorStore.getState().currentProjectId;
    if (!pid) return;
    showToast("Opening PDF…");
    try {
      const activeFilePath = useEditorStore.getState().activeFilePath;
      const url = await fetchPdfBlobUrl(pid, activeFilePath);
      window.open(url, "_blank", "noopener,noreferrer");
      window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
      showToast(null);
    } catch (err) {
      const status = (err as { status?: number })?.status;
      showToast(status === 404 ? "Compile this file first." : "Couldn't open the PDF.");
      console.error("PDF open failed:", err);
    }
  }, [showToast]);

  const THEMES: { id: typeof theme; label: string }[] = [
    { id: "light", label: "Light" },
    { id: "obsidian", label: "Obsidian" },
    { id: "parchment", label: "Parchment" },
    { id: "slate", label: "Slate" },
    { id: "dusk", label: "Dusk" },
  ];

  const menus: TopMenu[] = [
    {
      id: "file",
      label: "File",
      items: [
        {
          kind: "submenu", id: "download", label: "Download", icon: Download,
          children: [
            { kind: "action", id: "dl-zip", label: "Download as .zip", icon: FileArchive, keepOpen: true, busy: busyId === "dl-zip", disabled: !currentProjectId || busyId === "dl-zip", onSelect: downloadZip },
            { kind: "action", id: "dl-pdf", label: "Download PDF", icon: FileText, keepOpen: true, busy: busyId === "dl-pdf", disabled: !currentProjectId || busyId === "dl-pdf", onSelect: downloadPdf },
          ],
        },
        { kind: "separator" },
        ...(LOCAL_MODE ? [] : [
          { kind: "action" as const, id: "share", label: "Share…", icon: Share2, disabled: !canShare, onSelect: () => setShowShareModal(true) },
          { kind: "separator" as const },
        ]),
        { kind: "action", id: "dashboard", label: "Back to Projects", icon: LayoutDashboard, onSelect: () => router.push("/dashboard") },
      ],
    },
    {
      id: "edit",
      label: "Edit",
      // Scaffolded for upcoming editor commands. Wire each up by giving it an
      // `onSelect` (and dropping `disabled`) once the editor command exists.
      items: [
        { kind: "action", id: "undo", label: "Undo", hint: "⌘Z", disabled: true },
        { kind: "action", id: "redo", label: "Redo", hint: "⇧⌘Z", disabled: true },
        { kind: "separator" },
        { kind: "action", id: "find", label: "Find…", hint: "⌘F", disabled: true },
      ],
    },
    {
      id: "view",
      label: "View",
      items: [
        { kind: "action", id: "toggle-sidebar", label: "Toggle File Sidebar", icon: PanelLeft, onSelect: toggleSidebar },
        {
          kind: "submenu", id: "theme", label: "Theme", icon: Palette,
          children: THEMES.map((t) => ({
            kind: "action" as const, id: `theme-${t.id}`, label: t.label,
            active: theme === t.id, onSelect: () => setTheme(t.id),
          })),
        },
      ],
    },
    {
      id: "help",
      label: "Help",
      items: [
        { kind: "action", id: "docs", label: "Documentation", icon: BookOpen, onSelect: () => router.push("/docs") },
        ...(LOCAL_MODE ? [] : [
          { kind: "action" as const, id: "support", label: "Contact Support", icon: LifeBuoy, onSelect: () => setSupportOpen(true) },
        ]),
      ],
    },
  ];

  return (
    <>
      <div ref={barRef} style={{ display: "flex", alignItems: "center", gap: 1 }}>
        {menus.map((menu) => {
          const open = openMenu === menu.id;
          const hovered = hoverMenu === menu.id;
          const bg = open
            ? "color-mix(in oklab, var(--ink) 9%, transparent)"
            : hovered
              ? "color-mix(in oklab, var(--ink) 6%, transparent)"
              : "transparent";
          return (
            <div key={menu.id} style={{ position: "relative" }}>
              <button
                type="button"
                onClick={() => setOpenMenu(open ? null : menu.id)}
                // Classic menubar behaviour: once a menu is open, hovering a
                // sibling switches to it without another click.
                onMouseEnter={() => { setHoverMenu(menu.id); if (openMenu) setOpenMenu(menu.id); }}
                onMouseLeave={() => setHoverMenu((h) => (h === menu.id ? null : h))}
                style={{
                  appearance: "none", border: "none", cursor: "pointer",
                  background: bg,
                  color: open || hovered ? "var(--ink)" : "var(--ink-2)",
                  fontSize: 12.5, fontWeight: 500, padding: "4px 9px",
                  borderRadius: 6, lineHeight: 1.4, transition: "background .12s, color .12s",
                }}
              >
                {menu.label}
              </button>
              {open && (
                <div style={{ position: "absolute", top: "calc(100% + 5px)", left: 0, zIndex: 60 }}>
                  <MenuPanel items={menu.items} onSelect={runAction} />
                </div>
              )}
            </div>
          );
        })}
      </div>

      {supportOpen && <SupportModal onClose={() => setSupportOpen(false)} />}
      {toast && <div className="toast animate-fadeIn">{toast}</div>}
    </>
  );
}
