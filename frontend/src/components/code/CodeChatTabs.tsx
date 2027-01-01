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
    <div className="flex h-11 flex-none items-center gap-1 pr-1">
      <div role="tablist" aria-label="Agent chats" className="c-noscroll flex min-w-0 items-center gap-1 overflow-x-auto">
        {chats.map((chat) => (
          <div
            key={chat.id}
            ref={chat.id === activeId ? activeRef : undefined}
            data-on={chat.id === activeId}
            className="c-tab group flex h-8 max-w-[190px] flex-none items-center"
          >
            <button
              role="tab"
              aria-selected={chat.id === activeId}
              title={chat.name}
              onClick={() => onSelect(chat.id)}
              className={`flex h-full min-w-0 items-center gap-2 rounded-lg pl-3 ${chats.length > 1 ? "pr-1" : "pr-3"}`}
            >
              {(chat.running || chat.asking) && (
                <span
                  className={`h-1.5 w-1.5 flex-none rounded-full ${chat.asking ? "" : "c-pulse"}`}
                  style={{ background: chat.asking ? "var(--c-amber)" : "var(--c-acc)" }}
                />
              )}
              <span className="truncate text-[13px] font-medium">{chat.name}</span>
              {chat.asking && (
                <span className="flex-none text-[12px]" style={{ color: "var(--c-amber)" }}>needs you</span>
              )}
            </button>
            {chats.length > 1 && (
              <button
                onClick={() => onClose(chat.id)}
                disabled={!ready}
                aria-label={`Close ${chat.name}`}
                title="Close chat"
                className="c-hover mr-1.5 flex-none rounded-md p-1 opacity-60 hover:opacity-100"
              >
                <X className="h-3 w-3" />
              </button>
            )}
          </div>
        ))}
      </div>
      <button onClick={onNew} disabled={!ready} aria-label="New agent chat" title="New agent chat" className="c-icon">
        <Plus className="h-4 w-4" />
      </button>
    </div>
  );
}
