"use client";

/**
 * Connecting a project to the user's own computer.
 *
 * The code goes from this page into the terminal, never the other way: the
 * program there then names the project and account and asks before connecting,
 * so a command pasted from a stranger can't quietly hand over a machine.
 */
import { useCallback, useEffect, useState } from "react";
import { Check, Copy, Loader2 } from "lucide-react";

import { CODE_API, errorText, getSandbox, requestComputerCode } from "@/lib/codeApi";

const POLL_MS = 2000;
// Fetches the program each time, so a reconnecting computer is never outdated.
export const RECONNECT_COMMAND =
  `mkdir -p ~/.sagitra && curl -fsSL "${CODE_API}/connector/app" -o ~/.sagitra/sagitra.pyz` +
  " && python3 ~/.sagitra/sagitra.pyz";
const CONNECT_COMMAND = `${RECONNECT_COMMAND} --server "${CODE_API.replace(/\/code$/, "")}"`;

export function CopyableCommand({ command, label }: { command: string; label: string }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(timer);
  }, [copied]);
  return (
    <div className="c-field flex items-start gap-2 rounded-md border p-2.5 text-left">
      <code className="c-mono min-w-0 flex-1 select-all text-[12px] leading-relaxed [overflow-wrap:anywhere]">
        {command}
      </code>
      <button
        type="button"
        aria-label={label}
        onClick={() => void navigator.clipboard?.writeText(command).then(() => setCopied(true))}
        className="c-hover flex flex-none items-center gap-1 rounded border px-2 py-1 text-[12px]"
        style={{ borderColor: "var(--c-line-2)", color: "var(--c-ink)" }}
      >
        {copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
        {copied ? "Copied" : "Copy"}
      </button>
    </div>
  );
}

interface Props {
  projectId: string;
  /** When the project's current computer was paired, if it has one. */
  pairedAt?: string | null;
  onConnected: () => void;
  onClose: () => void;
}

export default function CodeConnectDialog({ projectId, pairedAt, onConnected, onClose }: Props) {
  const [code, setCode] = useState<string | null>(null);
  const [expired, setExpired] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    requestComputerCode(projectId)
      .then((r) => {
        if (cancelled) return;
        setCode(r.code);
        timer = setTimeout(() => setExpired(true), r.expires_in * 1000);
      })
      .catch((err) => { if (!cancelled) setError(errorText(err)); });
    return () => { cancelled = true; clearTimeout(timer); };
  }, [projectId, attempt]);

  const newCode = useCallback(() => {
    setCode(null);
    setExpired(false);
    setError(null);
    setAttempt((n) => n + 1);
  }, []);

  // A new pairing time tells a newly connected computer from the current one.
  // The starting point is passed in, not fetched: asking about a cloud sandbox
  // fails when that service is down, which is when people come here.
  useEffect(() => {
    let cancelled = false;
    const check = async () => {
      try {
        const state = await getSandbox(projectId);
        if (cancelled) return;
        const paired = state.computer?.paired_at;
        if (state.status === "ready" && paired && paired !== pairedAt) onConnected();
      } catch {
        /* keep waiting */
      }
    };
    void check();
    const timer = setInterval(() => void check(), POLL_MS);
    return () => { cancelled = true; clearInterval(timer); };
  }, [projectId, pairedAt, onConnected]);

  return (
    <div
      className="absolute inset-0 z-[70] flex items-start justify-center overflow-y-auto bg-black/50 px-4 py-[8vh]"
      onKeyDown={(e) => { if (e.key === "Escape") onClose(); }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Connect your computer"
        className="w-full max-w-[520px] rounded-lg border p-5 text-left shadow-2xl"
        style={{ background: "var(--c-elev)", borderColor: "var(--c-line-2)" }}
      >
        <h2 className="text-[15px] font-semibold">Connect your computer</h2>
        <p className="mt-1.5 text-[13px] leading-relaxed" style={{ color: "var(--c-dim)" }}>
          The agent will work in a folder on your computer and use its processor, memory and GPU.
          Keep using this page as usual.
        </p>

        <ol className="mt-4 space-y-4 text-[13px]">
          <li>
            <p className="mb-1.5 font-medium">1. Run this in a terminal on that computer</p>
            <CopyableCommand command={CONNECT_COMMAND} label="Copy command" />
            <p className="mt-1.5 text-[12px]" style={{ color: "var(--c-faint)" }}>
              Works on Mac and Linux, and needs Python 3.9 or newer and Git.
            </p>
          </li>
          <li>
            <p className="mb-1.5 font-medium">2. When it asks, type this code</p>
            {error ? (
              <p role="alert" style={{ color: "var(--c-red)" }}>{error}</p>
            ) : (
              <div className="flex items-center gap-3">
                <span
                  data-testid="connect-code"
                  className={`c-mono select-all text-[22px] font-semibold tracking-[0.12em] ${expired ? "line-through opacity-50" : ""}`}
                >
                  {code ?? "····-····"}
                </span>
                {expired && (
                  <button type="button" onClick={newCode} className="underline">Get a new code</button>
                )}
              </div>
            )}
          </li>
          <li>
            <p className="font-medium">3. Choose a folder there and confirm</p>
          </li>
        </ol>

        <div
          className="mt-4 rounded-md border px-3 py-2.5 text-[12.5px] leading-relaxed"
          style={{ borderColor: "var(--c-line-2)", color: "var(--c-dim)" }}
        >
          <p>
            <b style={{ color: "var(--c-ink)" }}>Commands run on your real computer.</b> The agent asks
            before each change or command. A command you approve can reach files outside the folder.
          </p>
          <p className="mt-1.5">
            This project&apos;s files are copied to that folder, and changes there are copied back here,
            so you can still read your code when the computer is off. Very large files and secrets such
            as .env are not copied back. Only you can open a project that runs on your computer.
          </p>
        </div>

        <div className="mt-4 flex items-center justify-between gap-3">
          <span role="status" className="flex items-center gap-2 text-[12.5px]" style={{ color: "var(--c-dim)" }}>
            {code && !expired && (
              <><Loader2 className="h-3.5 w-3.5 animate-spin" /> Waiting for your computer…</>
            )}
          </span>
          <button
            type="button"
            autoFocus
            onClick={onClose}
            className="c-hover rounded-md border px-3 py-1.5 text-[13px]"
            style={{ borderColor: "var(--c-line-2)", color: "var(--c-ink)" }}
          >
            Cancel
          </button>
        </div>
      </div>
    </div>
  );
}
