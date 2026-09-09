"use client";

import { useState, useCallback } from "react";
import {
  ChevronRight,
  ChevronDown,
  FileText,
  Image,
  File,
  FolderOpen,
  Folder,
  Trash2,
  FilePlus,
  Upload,
  Pencil,
  Loader2,
} from "lucide-react";
import { useEditorStore } from "@/store/editorStore";
import { uploadFile, createFile } from "@/lib/api";
import { flushEditorSave } from "@/hooks/useDocument";
import type { FileNode } from "@/lib/types";

interface FileTreeItemProps {
  node: FileNode;
  depth: number;
  onDelete: (path: string) => void;
  onRename: (oldPath: string, newPath: string) => void | Promise<void>;
  onRefresh: () => void;
}

const TEXT_EXTENSIONS = new Set([".tex", ".bib", ".cls", ".sty", ".txt", ".md", ".csv", ".bst"]);
const IMAGE_EXTENSIONS = new Set([".png", ".jpg", ".jpeg", ".gif", ".svg", ".pdf", ".eps"]);
// What MediaViewer can actually render. EPS isn't browser-renderable so it
// stays out — clicking one is a no-op like before.
const PREVIEWABLE_MEDIA_EXTENSIONS = new Set([".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".bmp", ".ico", ".pdf"]);
export function isPreviewableMedia(path: string): boolean {
  const ext = "." + path.split(".").pop()?.toLowerCase();
  return PREVIEWABLE_MEDIA_EXTENSIONS.has(ext);
}
export function isOpenableTextFile(path: string): boolean {
  const ext = "." + path.split(".").pop()?.toLowerCase();
  return TEXT_EXTENSIONS.has(ext);
}

function getFileIcon(name: string) {
  const ext = "." + name.split(".").pop()?.toLowerCase();
  if (TEXT_EXTENSIONS.has(ext)) return <FileText size={14} style={{ color: "var(--accent)" }} />;
  if (IMAGE_EXTENSIONS.has(ext)) return <Image size={14} style={{ color: "var(--ok)" }} />;
  return <File size={14} style={{ color: "var(--ink-3)" }} />;
}

export default function FileTreeItem({ node, depth, onDelete, onRename, onRefresh }: FileTreeItemProps) {
  const [expanded, setExpanded] = useState(true);
  const [creatingFile, setCreatingFile] = useState(false);
  const [newFileName, setNewFileName] = useState("");
  const [renaming, setRenaming] = useState(false);
  const [renameName, setRenameName] = useState(node.name);
  const [renameInFlight, setRenameInFlight] = useState(false);
  const { activeFilePath, setActiveFile, currentProjectId } = useEditorStore();
  const isActive = node.type === "file" && node.path === activeFilePath;

  // Submit a rename: keep the file in its current folder, swap only the last
  // path segment. No-op if blank or unchanged. Shows a spinner until the rename
  // (network + S3 move) resolves.
  const submitRename = useCallback(async () => {
    const name = renameName.trim();
    setRenaming(false);
    if (!name || name === node.name) {
      setRenameName(node.name);
      return;
    }
    const slash = node.path.lastIndexOf("/");
    const parent = slash >= 0 ? node.path.slice(0, slash + 1) : "";
    setRenameInFlight(true);
    try {
      await onRename(node.path, parent + name);
    } finally {
      setRenameInFlight(false);
    }
  }, [renameName, node.name, node.path, onRename]);

  const handleClick = useCallback(() => {
    if (node.type === "folder") {
      setExpanded((e) => !e);
    } else {
      const ext = "." + node.name.split(".").pop()?.toLowerCase();
      if (TEXT_EXTENSIONS.has(ext)) {
        // Text file: flush any pending CodeMirror autosave on the file we're
        // leaving before swapping in the new active path.
        flushEditorSave();
        setActiveFile(node.path);
      } else if (PREVIEWABLE_MEDIA_EXTENSIONS.has(ext)) {
        // Media file: no editor state to flush — MediaViewer is read-only.
        setActiveFile(node.path);
      }
    }
  }, [node, setActiveFile]);

  const handleUploadToFolder = useCallback(() => {
    if (!currentProjectId) return;
    const input = document.createElement("input");
    input.type = "file";
    input.multiple = true;
    input.onchange = async () => {
      const files = input.files;
      if (!files) return;
      const failed: string[] = [];
      for (const file of Array.from(files)) {
        try {
          await uploadFile(currentProjectId, file, node.path);
        } catch (err) {
          console.error(err);
          failed.push(`${file.name}: ${err instanceof Error ? err.message : "upload failed"}`);
        }
      }
      onRefresh();
      // uploadFile now rejects on server errors — tell the user instead of
      // silently pretending the file made it into the folder.
      if (failed.length) alert(`Some uploads failed:\n${failed.join("\n")}`);
    };
    input.click();
  }, [currentProjectId, node.path, onRefresh]);

  const handleCreateInFolder = useCallback(async () => {
    const name = newFileName.trim();
    if (!name || !currentProjectId) {
      setCreatingFile(false);
      setNewFileName("");
      return;
    }
    try {
      await createFile(currentProjectId, name, node.path);
      onRefresh();
    } catch (err) {
      console.error(err);
    }
    setCreatingFile(false);
    setNewFileName("");
  }, [newFileName, currentProjectId, node.path, onRefresh]);

  return (
    <div>
      <div
        onClick={handleClick}
        data-testid={`file-tree-item-${node.path}`}
        className={`tree-row group${isActive ? " active" : ""}`}
        style={{ paddingLeft: `${depth * 16 + 8}px` }}
      >
        {/* Expand/collapse for folders */}
        {node.type === "folder" ? (
          expanded ? (
            <ChevronDown size={12} style={{ color: "var(--ink-3)" }} />
          ) : (
            <ChevronRight size={12} style={{ color: "var(--ink-3)" }} />
          )
        ) : (
          <span className="w-3" />
        )}

        {/* Icon */}
        {node.type === "folder" ? (
          expanded ? (
            <FolderOpen size={14} style={{ color: "var(--warn)" }} />
          ) : (
            <Folder size={14} style={{ color: "var(--warn)" }} />
          )
        ) : (
          getFileIcon(node.name)
        )}

        {/* Name (inline rename input when renaming) */}
        {renaming ? (
          <input
            autoFocus
            value={renameName}
            onClick={(e) => e.stopPropagation()}
            onChange={(e) => setRenameName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") submitRename();
              if (e.key === "Escape") {
                setRenaming(false);
                setRenameName(node.name);
              }
            }}
            onBlur={submitRename}
            className="flex-1 min-w-0 px-1 py-0 text-xs rounded border outline-none"
            style={{ backgroundColor: "var(--paper)", borderColor: "var(--accent)", color: "var(--ink)" }}
          />
        ) : (
          <span className="flex-1 truncate">{node.name}</span>
        )}

        {/* Folder actions: upload into, new file */}
        {node.type === "folder" && (
          <>
            <button
              onClick={(e) => {
                e.stopPropagation();
                handleUploadToFolder();
              }}
              className="opacity-0 group-hover:opacity-100 p-0.5 rounded transition-opacity duration-150"
              style={{ color: "var(--ink-3)" }}
              title={`Upload into ${node.name}`}
            >
              <Upload size={12} />
            </button>
            <button
              onClick={(e) => {
                e.stopPropagation();
                setExpanded(true);
                setCreatingFile(true);
              }}
              className="opacity-0 group-hover:opacity-100 p-0.5 rounded transition-opacity duration-150"
              style={{ color: "var(--ink-3)" }}
              title={`New file in ${node.name}`}
            >
              <FilePlus size={12} />
            </button>
          </>
        )}

        {/* Rename button (files and folders) — spinner while the rename is in flight */}
        <button
          onClick={(e) => {
            e.stopPropagation();
            setRenameName(node.name);
            setRenaming(true);
          }}
          disabled={renameInFlight}
          className={`${renameInFlight ? "opacity-100" : "opacity-0 group-hover:opacity-100"} p-0.5 rounded transition-opacity duration-150`}
          style={{ color: "var(--ink-3)" }}
          title="Rename"
        >
          {renameInFlight ? <Loader2 size={12} className="animate-spin" /> : <Pencil size={12} />}
        </button>

        {/* Delete button */}
        <button
          onClick={(e) => {
            e.stopPropagation();
            onDelete(node.path);
          }}
          data-testid={`file-delete-${node.path}`}
          title="Delete"
          className="opacity-0 group-hover:opacity-100 p-0.5 rounded transition-opacity duration-150"
          style={{ color: "var(--err)" }}
        >
          <Trash2 size={12} />
        </button>
      </div>

      {/* Children */}
      {node.type === "folder" && expanded && (
        <div>
          {/* Inline new file input */}
          {creatingFile && (
            <div style={{ paddingLeft: `${(depth + 1) * 16 + 8}px` }} className="py-0.5 pr-2">
              <input
                autoFocus
                value={newFileName}
                onChange={(e) => setNewFileName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") handleCreateInFolder();
                  if (e.key === "Escape") {
                    setCreatingFile(false);
                    setNewFileName("");
                  }
                }}
                onBlur={handleCreateInFolder}
                placeholder="filename.tex"
                className="w-full px-1.5 py-0.5 text-xs rounded border outline-none"
                style={{
                  backgroundColor: "var(--paper)",
                  borderColor: "var(--accent)",
                  color: "var(--ink)",
                }}
              />
            </div>
          )}

          {node.children?.map((child) => (
            <FileTreeItem
              key={child.path}
              node={child}
              depth={depth + 1}
              onDelete={onDelete}
              onRename={onRename}
              onRefresh={onRefresh}
            />
          ))}
        </div>
      )}
    </div>
  );
}
