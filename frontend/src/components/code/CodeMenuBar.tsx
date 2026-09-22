"use client";

/**
 * The menu row under the top bar — File / View / Run, as in the mockup.
 *
 * Purely presentational: the workspace supplies the menu tree and the
 * handlers, so every item here is wired to something real. Menus open on
 * click and, once one is open, follow the pointer across headings the way
 * native menu bars do.
 */
import { useEffect, useRef, useState } from "react";

export interface MenuItem {
  label: string;
  /** Shortcut hint, display-only (the bindings live where the action does). */
  keys?: string;
  disabled?: boolean;
  onSelect: () => void;
}

export interface Menu {
  name: string;
  items: (MenuItem | "divider")[];
}

interface Props {
  menus: Menu[];
}

export default function CodeMenuBar({ menus }: Props) {
  const [open, setOpen] = useState<string | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(null);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(null);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div
      ref={rootRef}
      className="relative z-30 flex h-[30px] flex-none items-center border-b px-2"
      style={{ background: "var(--c-panel)", borderColor: "var(--c-line)" }}
    >
      {menus.map((menu) => {
        const isOpen = open === menu.name;
        return (
          <div key={menu.name} className="relative">
            <button
              onClick={() => setOpen((o) => (o === menu.name ? null : menu.name))}
              onMouseEnter={() => { if (open) setOpen(menu.name); }}
              className="rounded-[5px] px-2.5 py-1.5 text-[12px] leading-none"
              style={{
                color: isOpen ? "var(--c-ink)" : "var(--c-dim)",
                background: isOpen ? "var(--c-elev-2)" : "transparent",
              }}
            >
              {menu.name}
            </button>

            {isOpen && (
              <div
                className="absolute left-0 top-[calc(100%+2px)] flex w-[248px] flex-col gap-px rounded-[7px] border p-[5px] shadow-2xl"
                style={{ background: "var(--c-panel)", borderColor: "var(--c-line-2)" }}
              >
                {menu.items.map((item, i) =>
                  item === "divider" ? (
                    <div
                      key={`div-${i}`}
                      className="mx-1 my-1 h-px"
                      style={{ background: "var(--c-line)" }}
                    />
                  ) : (
                    <button
                      key={item.label}
                      disabled={item.disabled}
                      onClick={() => { setOpen(null); item.onSelect(); }}
                      className="flex items-center gap-2.5 rounded-[5px] px-2 py-[7px] text-left disabled:opacity-40 enabled:hover:bg-[var(--c-elev-2)]"
                    >
                      <span
                        className="whitespace-nowrap text-[12px] leading-none"
                        style={{ color: "var(--c-ink)" }}
                      >
                        {item.label}
                      </span>
                      {item.keys && (
                        <span
                          className="c-mono ml-auto text-[10.5px] leading-none"
                          style={{ color: "var(--c-faint)" }}
                        >
                          {item.keys}
                        </span>
                      )}
                    </button>
                  ),
                )}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
