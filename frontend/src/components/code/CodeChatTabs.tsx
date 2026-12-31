"use client";

/**
 * The agent column's tabs. Each is a separate conversation with its own agent,
 * working on the same files at the same time as the others.
 */
import { useEffect, useRef } from "react";
import { Plus, X } from "lucide-react";

export interface ChatTab {
  id: string;
  name: string;
  running: boolean;
  /** Waiting for an approval or an answer from the user. */
  asking: boolean;
}

interface Props {
  chats: ChatTab[];
  activeId: string;
  /** False while nothing can be opened or closed. */
  ready: boolean;
  onSelect: (id: string) => void;
  onNew: () => void;
  onClose: (id: string) => void;
}

export default function CodeChatTabs({ chats, activeId, ready, onSelect, onNew, onClose }: Props) {
  const activeRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    activeRef.current?.scrollIntoView({ inline: "nearest", block: "nearest" });
  }, [activeId, chats.length]);

  return (
    <div
      className="flex h-11 flex-none items-stretch border-b"
      style={{ borderColor: "var(--c-line)" }}
    >
      <div role="tablist" aria-label="Agent chats" className="c-noscroll flex min-w-0 items-stretch overflow-x-auto">
        {chats.map((chat) => {
          const active = chat.id === activeId;
          const color = chat.asking ? "var(--c-amber)" : chat.running ? "var(--c-acc)" : "var(--c-faint)";
          return (
            <div
              key={chat.id}
              ref={active ? activeRef : undefined}
              className="c-hover flex max-w-[190px] flex-none items-center border-r"
              style={{
                borderColor: "var(--c-line)",
                background: active ? "var(--c-elev)" : "transparent",
                boxShadow: active ? "inset 0 2px 0 var(--c-acc)" : "none",
              }}
            >
              <button
                role="tab"
                aria-selected={active}
                title={chat.name}
                onClick={() => onSelect(chat.id)}
                className={`flex h-full min-w-0 items-center gap-2 pl-3 ${chats.length > 1 ? "pr-1" : "pr-3"}`}
              >
                <span
                  className={`h-1.5 w-1.5 flex-none rounded-full ${chat.running && !chat.asking ? "c-pulse" : ""}`}
                  style={{ background: color }}
                />
                <span
                  className="truncate text-[13px]"
                  style={{ color: active ? "var(--c-ink)" : "var(--c-dim)", fontWeight: active ? 600 : 400 }}
                >
                  {chat.name}
                </span>
                {chat.asking && (
                  <span className="flex-none text-[11.5px]" style={{ color: "var(--c-amber)" }}>needs you</span>
                )}
              </button>
              {chats.length > 1 && (
                <button
                  onClick={() => onClose(chat.id)}
                  disabled={!ready}
                  aria-label={`Close ${chat.name}`}
                  title="Close chat"
                  className="mr-1.5 flex-none rounded p-1"
                  style={{ color: "var(--c-faint)" }}
                >
                  <X className="h-3 w-3" />
                </button>
              )}
            </div>
          );
        })}
      </div>
      <button
        onClick={onNew}
        disabled={!ready}
        aria-label="New agent chat"
        title="New agent chat"
        className="c-hover flex flex-none items-center px-3 disabled:opacity-40"
        style={{ color: "var(--c-dim)" }}
      >
        <Plus className="h-3.5 w-3.5" />
      </button>
    </div>
  );
}
