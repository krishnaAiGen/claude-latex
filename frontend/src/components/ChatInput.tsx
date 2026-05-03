"use client";

import { useState, useRef, useEffect, useCallback, useMemo } from "react";
import { Send, X, Code, Square, Search, Sparkles } from "lucide-react";
import { useEditorStore } from "@/store/editorStore";

// Available tools that can be triggered with @ mention
const AVAILABLE_TOOLS = [
  {
    id: "google_scholar",
    label: "Google Scholar",
    description: "Search for academic papers to cite",
    icon: "🔍",
    placeholder: "search query...",
  },
  // Future tools can be added here:
  // { id: "grammar_check", label: "Grammar Check", description: "Check grammar and style", icon: "✏️" },
  // { id: "translate", label: "Translate", description: "Translate section to another language", icon: "🌐" },
];

interface ChatInputProps {
  onSend: (content: string) => void;
  onStop?: () => void;
}

export default function ChatInput({ onSend, onStop }: ChatInputProps) {
  const [input, setInput] = useState("");
  const [showTools, setShowTools] = useState(false);
  const [toolFilter, setToolFilter] = useState("");
  const [selectedToolIdx, setSelectedToolIdx] = useState(0);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const { selectedText, selectionRange, isAgentProcessing, setSelectedText } =
    useEditorStore();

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

  // Filter tools based on what user typed after @
  const filteredTools = useMemo(() => {
    if (!showTools) return [];
    const q = toolFilter.toLowerCase();
    return AVAILABLE_TOOLS.filter(
      (t) => t.id.toLowerCase().includes(q) || t.label.toLowerCase().includes(q)
    );
  }, [showTools, toolFilter]);

  const handleInputChange = useCallback((e: React.ChangeEvent<HTMLTextAreaElement>) => {
    const value = e.target.value;
    setInput(value);

    // Detect @ at the start or after a space
    const cursor = e.target.selectionStart ?? value.length;
    const textUpToCursor = value.slice(0, cursor);
    const atMatch = textUpToCursor.match(/(?:^|\s)@(\w*)$/);

    if (atMatch) {
      setShowTools(true);
      setToolFilter(atMatch[1]);
      setSelectedToolIdx(0);
    } else {
      setShowTools(false);
      setToolFilter("");
    }
  }, []);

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

  const handleSend = useCallback(() => {
    const trimmed = input.trim();
    if (!trimmed || isAgentProcessing) return;
    onSend(trimmed);
    setInput("");
    setShowTools(false);
  }, [input, isAgentProcessing, onSend]);

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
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
    [handleSend, showTools, filteredTools, selectedToolIdx, insertTool]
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
            borderRadius: 8,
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
                borderRadius: 6,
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
              Selection attached (lines {selectionRange?.startLine}-
              {selectionRange?.endLine})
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

      <div className="flex items-end gap-2">
        <textarea
          ref={textareaRef}
          value={input}
          onChange={handleInputChange}
          onKeyDown={handleKeyDown}
          placeholder={
            isAgentProcessing
              ? "AI is processing..."
              : "Ask AI to modify your LaTeX... (type @ for tools)"
          }
          disabled={isAgentProcessing}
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
            disabled={!input.trim() || isAgentProcessing}
            className="btn accent icon sm"
            title="Send (Enter)"
          >
            <Send size={14} />
          </button>
        )}
      </div>

      {/* Hint */}
      <div style={{ fontSize: 10, color: "var(--ink-4)", marginTop: 4, fontFamily: "var(--font-mono)" }}>
        <span className="kbd" style={{ fontSize: 9 }}>@</span> tools
        {" · "}
        <span className="kbd" style={{ fontSize: 9 }}>Enter</span> send
        {" · "}
        <span className="kbd" style={{ fontSize: 9 }}>Shift+Enter</span> newline
      </div>
    </div>
  );
}
