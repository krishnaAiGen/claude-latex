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

import { createPty, errorText, ptySocketUrl, resizePty } from "@/lib/codeApi";
import { CODE_THEME_ATTR } from "@/lib/codeTheme";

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
 * Resolve code mode's theme variables into the concrete values xterm needs.
 *
 * xterm paints to a canvas and cannot read CSS variables itself — neither for
 * colours nor for `fontFamily` (a `var(…)` string in a canvas font shorthand
 * fails to parse and silently falls back to the browser's default monospace,
 * which is exactly the "old terminal" look). The values are sampled from the
 * host element rather than `document.documentElement` because the `--c-*`
 * palette is scoped to `.code-root`, not `:root` — reading off the document
 * would silently return empty strings and fall back on every theme.
 */
const FALLBACK_MONO = '"IBM Plex Mono", "SF Mono", Menlo, Consolas, monospace';

function termFont(host: HTMLElement): string {
  if (typeof window === "undefined") return FALLBACK_MONO;
  // Computed custom properties have their inner var() references substituted,
  // so this yields the concrete stack, next/font's generated family included.
  return getComputedStyle(host).getPropertyValue("--c-mono").trim() || FALLBACK_MONO;
}

function termTheme(host: HTMLElement): Record<string, string> {
  const fallback: Record<string, string> = {
    background: "#16181c", foreground: "#e8eaed", cursor: "#e8eaed",
    selectionBackground: "#1a3550", brightBlack: "#828a95",
  };
  if (typeof window === "undefined") return fallback;
  const css = getComputedStyle(host);
  const read = (name: string, fb: string) => css.getPropertyValue(name).trim() || fb;
  const ink = read("--c-ink", fallback.foreground);
  // A full ANSI palette keyed to the theme — ls, git and npm output otherwise
  // render in xterm's stock palette, which clashes with everything around it.
  return {
    background: read("--c-bg", fallback.background),
    foreground: ink,
    cursor: ink,
    cursorAccent: read("--c-bg", fallback.background),
    selectionBackground: read("--c-acc-dim", fallback.selectionBackground),
    black: read("--c-elev-2", "#292929"),
    red: read("--c-red", "#d16969"),
    green: read("--c-green", "#6a9955"),
    yellow: read("--c-amber", "#dcdcaa"),
    blue: read("--c-acc", "#4a9eda"),
    magenta: read("--c-violet", "#c586c0"),
    cyan: read("--c-blue", "#9cdcfe"),
    white: ink,
    brightBlack: read("--c-faint", fallback.brightBlack),
    brightRed: read("--c-red", "#d16969"),
    brightGreen: read("--c-green", "#6a9955"),
    brightYellow: read("--c-amber", "#dcdcaa"),
    brightBlue: read("--c-acc", "#4a9eda"),
    brightMagenta: read("--c-violet", "#c586c0"),
    brightCyan: read("--c-blue", "#9cdcfe"),
    brightWhite: ink,
  };
}

export default function CodeTerminal({ projectId, active }: Props) {
  const hostRef = useRef<HTMLDivElement>(null);
  const cleanupRef = useRef<(() => void) | null>(null);
  const startedRef = useRef(false);
  const [error, setError] = useState<string | null>(null);
  // Bumped to open a new shell after the last one ended.
  const [attempt, setAttempt] = useState(0);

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
        hostRef.current.replaceChildren(); // left over if the last try failed

        const term = new Terminal({
          fontSize: 12.5,
          fontFamily: termFont(hostRef.current),
          fontWeight: "400",
          fontWeightBold: "600",
          lineHeight: 1.35,
          letterSpacing: 0,
          cursorBlink: true,
          // Thin, like the editor's. Drawn and faded by code-mode.css.
          cursorStyle: "bar",
          cursorWidth: 2,
          cursorInactiveStyle: "bar",
          convertEol: true,
          scrollback: 5000,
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
        let ended = false;
        socket.onclose = () => {
          if (disposed) return;
          ended = true;
          term.writeln("\r\n\x1b[90m[This shell has ended. Press Enter to open a new one.]\x1b[0m");
        };

        const dataSub = term.onData((chunk) => {
          if (socket.readyState === WebSocket.OPEN) socket.send(chunk);
          else if (ended && chunk === "\r") setAttempt((n) => n + 1);
        });

        let resizeTimer: ReturnType<typeof setTimeout> | undefined;
        const onResize = () => {
          // Hidden panels measure as zero; fitting to that would rewrap
          // everything in the shell to a couple of columns.
          if (!hostRef.current || hostRef.current.clientHeight < 20) return;
          fit.fit();
          // Dragging a divider fires this per frame; the shell needs the end.
          clearTimeout(resizeTimer);
          resizeTimer = setTimeout(
            () => void resizePty(projectId, ptyId, term.rows, term.cols), 150,
          );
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
        term.options.theme = termTheme(host); // it may have changed while this was starting
        themeObserver.observe(document.documentElement, {
          attributes: true,
          attributeFilter: [CODE_THEME_ATTR],
        });

        cleanupRef.current = () => {
          clearTimeout(resizeTimer);
          observer.disconnect();
          themeObserver.disconnect();
          dataSub.dispose();
          socket.close();
          term.dispose();
        };
      } catch (err) {
        if (!disposed) setError(errorText(err));
      }
    })();

    return () => {
      disposed = true;
      cleanupRef.current?.();
      cleanupRef.current = null;
      startedRef.current = false;
    };
  }, [projectId, active, attempt]);

  return (
    <div className="relative h-full w-full" style={{ background: "var(--c-bg)" }}>
      {error && (
        <div
          className="absolute inset-x-0 top-0 z-10 px-3.5 py-2 text-[12.5px]"
          style={{ background: "var(--c-del)" }}
        >
          Couldn&apos;t open a terminal. {error}{" "}
          <button
            className="font-medium underline"
            onClick={() => { setError(null); setAttempt((n) => n + 1); }}
          >
            Try again
          </button>
        </div>
      )}
      <div ref={hostRef} className="h-full w-full px-4 pb-3 pt-1" />
    </div>
  );
}
