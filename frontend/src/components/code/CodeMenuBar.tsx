"use client";

/**
 * The File / View / Run menus in the top bar.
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
      className="flex items-center"
    >
      {menus.map((menu) => {
        const isOpen = open === menu.name;
        return (
          <div key={menu.name} className="relative">
            <button
              onClick={() => setOpen((o) => (o === menu.name ? null : menu.name))}
              onMouseEnter={() => { if (open) setOpen(menu.name); }}
              className="c-hover rounded-lg px-2.5 py-2 text-[13px] leading-none"
              style={{
                color: isOpen ? "var(--c-ink)" : "var(--c-dim)",
                background: isOpen ? "var(--c-hover)" : undefined,
              }}
            >
              {menu.name}
            </button>

            {isOpen && (
              <div
                className="c-pop absolute left-0 top-[calc(100%+6px)] z-50 flex w-[248px] flex-col p-1.5"
              >
                {menu.items.map((item, i) =>
                  item === "divider" ? (
                    <div
                      key={`div-${i}`}
                      className="mx-2 my-1 h-px"
                      style={{ background: "var(--c-line-2)" }}
                    />
                  ) : (
                    <button
                      key={item.label}
                      disabled={item.disabled}
                      onClick={() => { setOpen(null); item.onSelect(); }}
                      className="c-item gap-2.5 px-2.5 py-2 disabled:opacity-40"
                    >
                      <span
                        className="whitespace-nowrap text-[13px] leading-none"
                        style={{ color: "var(--c-ink)" }}
                      >
                        {item.label}
                      </span>
                      {item.keys && (
                        <span
                          className="ml-auto text-[12px] leading-none"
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
