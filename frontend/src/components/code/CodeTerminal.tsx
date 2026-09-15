"use client";

/**
 * A real terminal in the sandbox, over xterm.js.
 *
 * The socket is a bridge: browser -> backend -> orchestrator -> the sandbox's
 * PTY. The browser holds no sandbox address and no orchestrator credential;
 * the backend re-checks the caller's project role on the handshake.
 */
import { useEffect, useRef, useState } from "react";

// Static: a dynamic import() of a stylesheet wedges the Turbopack dev server.
// The JS half is still loaded lazily below — that is what needs `window`.
import "@xterm/xterm/css/xterm.css";

import { createPty, ptySocketUrl, resizePty } from "@/lib/codeApi";

interface Props {
  projectId: string;
  /** Terminals are created lazily — opening a shell in a sandbox costs. */
  active: boolean;
}

/**
 * opencode's PTY socket splits the two kinds of traffic by frame type, which
 * is worth stating plainly because it is the reverse of the obvious guess:
 *
 *   * TEXT frames are terminal output — escape sequences and all.
 *   * BINARY frames are protocol control messages, tagged with a leading NUL
 *     byte followed by JSON, e.g. `\x00{"cursor":104}`.
 *
 * Observed directly off the wire. Writing binary frames to the terminal prints
 * `{"cursor":104}` into the user's shell.
 */
const CONTROL_FRAME_TAG = 0x00;

/**
 * Resolve code mode's theme variables into the concrete colours xterm needs.
 *
 * xterm paints to a canvas and cannot read CSS variables itself. The values are
 * sampled from the host element rather than `document.documentElement` because
 * the `--c-*` palette is scoped to `.code-root`, not `:root` — reading off the
 * document would silently return empty strings and fall back on every theme.
 */
function termTheme(host: HTMLElement): {
  background: string; foreground: string; cursor: string;
  selectionBackground: string; brightBlack: string;
} {
  const fallback = {
    background: "#1e1e1e", foreground: "#d4d4d4", cursor: "#d4d4d4",
    selectionBackground: "#1d3a52", brightBlack: "#7d7d7d",
  };
  if (typeof window === "undefined") return fallback;
  const css = getComputedStyle(host);
  const read = (name: string, fb: string) => css.getPropertyValue(name).trim() || fb;
  return {
    background: read("--c-bg", fallback.background),
    foreground: read("--c-ink", fallback.foreground),
    cursor: read("--c-ink", fallback.cursor),
    selectionBackground: read("--c-acc-dim", fallback.selectionBackground),
    brightBlack: read("--c-faint", fallback.brightBlack),
  };
}

export default function CodeTerminal({ projectId, active }: Props) {
  const hostRef = useRef<HTMLDivElement>(null);
  const cleanupRef = useRef<(() => void) | null>(null);
  const startedRef = useRef(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!active || startedRef.current || !hostRef.current) return;
    startedRef.current = true;
    let disposed = false;

    (async () => {
      try {
        // xterm touches `window` at import time, so it cannot be imported at
        // module scope in a Next.js app that server-renders this tree.
        const [{ Terminal }, { FitAddon }] = await Promise.all([
          import("@xterm/xterm"),
          import("@xterm/addon-fit"),
        ]);
        if (disposed || !hostRef.current) return;

        const term = new Terminal({
          fontSize: 12.5,
          fontFamily: "var(--c-mono, ui-monospace, SFMono-Regular, Menlo, monospace)",
          cursorBlink: true,
          convertEol: true,
          theme: termTheme(hostRef.current),
        });
        const fit = new FitAddon();
        term.loadAddon(fit);
        term.open(hostRef.current);
        fit.fit();

        term.writeln("\x1b[90mconnecting to sandbox…\x1b[0m");

        const ptyId = await createPty(projectId);
        if (disposed) return;

        const socket = new WebSocket(ptySocketUrl(projectId, ptyId));
        socket.binaryType = "arraybuffer";

        socket.onopen = () => {
          term.clear();
          fit.fit();
          void resizePty(projectId, ptyId, term.rows, term.cols);
        };
        socket.onmessage = (event) => {
          if (typeof event.data === "string") {
            term.write(event.data);
            return;
          }
          const bytes = new Uint8Array(event.data);
          // NUL-tagged binary is a control message, not output.
          if (bytes.length > 0 && bytes[0] === CONTROL_FRAME_TAG) return;
          term.write(bytes);
        };
        socket.onerror = () => setError("Terminal connection failed.");
        socket.onclose = () => {
          if (!disposed) term.writeln("\r\n\x1b[90m[session ended]\x1b[0m");
        };

        const dataSub = term.onData((chunk) => {
          if (socket.readyState === WebSocket.OPEN) socket.send(chunk);
        });

        const onResize = () => {
          fit.fit();
          void resizePty(projectId, ptyId, term.rows, term.cols);
        };
        const observer = new ResizeObserver(onResize);
        observer.observe(hostRef.current);

        // xterm resolves its palette once, into a canvas. Without re-reading it
        // on a theme change the terminal keeps dark colours on a light page —
        // green-on-white, effectively unreadable.
        const host = hostRef.current;
        const themeObserver = new MutationObserver(() => {
          term.options.theme = termTheme(host);
        });
        themeObserver.observe(document.documentElement, {
          attributes: true,
          attributeFilter: ["data-theme"],
        });

        cleanupRef.current = () => {
          observer.disconnect();
          themeObserver.disconnect();
          dataSub.dispose();
          socket.close();
          term.dispose();
        };
      } catch (err) {
        if (!disposed) setError((err as Error).message);
      }
    })();

    return () => {
      disposed = true;
      cleanupRef.current?.();
      cleanupRef.current = null;
      startedRef.current = false;
    };
  }, [projectId, active]);

  return (
    <div className="relative h-full w-full" style={{ background: "var(--c-bg)" }}>
      {error && (
        <div className="absolute inset-x-0 top-0 z-10 bg-red-950/80 px-3 py-1.5 text-xs text-red-200">
          {error}
        </div>
      )}
      <div ref={hostRef} className="h-full w-full px-2 py-1.5" />
    </div>
  );
}
