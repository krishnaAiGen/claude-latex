"use client";

/**
 * The one dialog code mode uses for names and confirmations.
 *
 * Replaces the browser's prompt/confirm boxes, which can't say why a name was
 * refused, look nothing like the app, and are blocked in some browsers. When
 * the action fails the dialog stays open with the reason, so a clashing file
 * name can be corrected instead of retyped.
 */
import { useEffect, useRef, useState } from "react";
import { Loader2 } from "lucide-react";

import { errorText } from "@/lib/codeApi";

export interface DialogRequest {
  title: string;
  body?: string;
  /** Present when the dialog asks for text rather than just a yes. */
  input?: { label: string; value?: string; placeholder?: string; hint?: string };
  confirmLabel: string;
  danger?: boolean;
  onConfirm: (value: string) => Promise<void> | void;
}

export default function CodeDialog({
  request, onClose,
}: { request: DialogRequest; onClose: () => void }) {
  const [value, setValue] = useState(request.input?.value ?? "");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const confirmRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const input = inputRef.current;
    if (input) {
      input.focus();
      // Select the name but not its folder or extension, ready to retype.
      const start = input.value.lastIndexOf("/") + 1;
      const dot = input.value.lastIndexOf(".");
      input.setSelectionRange(start, dot > start ? dot : input.value.length);
    } else confirmRef.current?.focus();
    return () => previous?.focus?.();
  }, []);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const text = value.trim();
    if (busy || (request.input && !text)) return;
    setBusy(true);
    setError(null);
    try {
      await request.onConfirm(text);
      onClose();
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
      inputRef.current?.focus();
    }
  };

  return (
    <div
      className="absolute inset-0 z-[70] flex items-start justify-center bg-black/50 px-4 pt-[18vh]"
      onMouseDown={(e) => { if (e.target === e.currentTarget && !busy) onClose(); }}
      onKeyDown={(e) => { if (e.key === "Escape" && !busy) { e.stopPropagation(); onClose(); } }}
    >
      <form
        role="dialog"
        aria-modal="true"
        aria-label={request.title}
        onSubmit={submit}
        className="w-full max-w-[400px] rounded-lg border p-4 shadow-2xl"
        style={{ background: "var(--c-elev)", borderColor: "var(--c-line-2)" }}
      >
        <h2 className="text-[14px] font-semibold">{request.title}</h2>
        {request.body && (
          <p className="mt-1.5 break-words text-[13px] leading-relaxed" style={{ color: "var(--c-dim)" }}>
            {request.body}
          </p>
        )}
        {request.input && (
          <>
            <input
              ref={inputRef}
              aria-label={request.input.label}
              aria-invalid={error != null}
              value={value}
              onChange={(e) => { setValue(e.target.value); setError(null); }}
              placeholder={request.input.placeholder}
              spellCheck={false}
              autoComplete="off"
              className="c-mono c-field mt-3 w-full rounded-md border px-2.5 py-2 text-[13px]"
            />
            {request.input.hint && !error && (
              <p className="mt-1.5 text-[12px]" style={{ color: "var(--c-faint)" }}>{request.input.hint}</p>
            )}
          </>
        )}
        {error && (
          <p role="alert" className="mt-2 text-[12.5px]" style={{ color: "var(--c-red)" }}>{error}</p>
        )}
        <div className="mt-4 flex justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            className="c-hover rounded-md border px-3 py-1.5 text-[13px]"
            style={{ borderColor: "var(--c-line-2)", color: "var(--c-ink)" }}
          >
            Cancel
          </button>
          <button
            ref={confirmRef}
            type="submit"
            disabled={busy || (request.input != null && !value.trim())}
            className="flex items-center gap-1.5 rounded-md px-3 py-1.5 text-[13px] font-semibold disabled:opacity-40"
            style={{ background: request.danger ? "var(--c-red)" : "var(--c-acc)", color: "var(--c-on-acc)" }}
          >
            {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {request.confirmLabel}
          </button>
        </div>
      </form>
    </div>
  );
}
