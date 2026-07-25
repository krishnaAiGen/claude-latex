"use client";

// Shared microphone / speech-to-text button for the chat composers (writing-mode
// ChatInput and research-mode ResearchChat). Wraps @syntropy-labs/react-web-speech's
// cursor-aware hook so dictated text lands at the textarea caret instead of being
// appended blindly. Styled to match the other footer buttons (footerBtnStyle).
//
// The hook is SSR-safe (the Web Speech API is only touched on the client) and
// reports isSupported=false in browsers without it (e.g. Firefox) — we render
// nothing in that case so the footer stays clean.

import { useEffect, useRef, type RefObject } from "react";
import { Mic, MicOff, Lock } from "lucide-react";
import { useSpeechInputWithCursor } from "@syntropy-labs/react-web-speech";
import { footerBtnStyle } from "@/components/chat/ChatConfigControls";
import { useEntitlements } from "@/hooks/useEntitlements";

interface VoiceInputButtonProps {
  /** Ref to the composer's textarea — the caret position drives insertion. */
  inputRef: RefObject<HTMLTextAreaElement | null>;
  /** Current controlled value of the textarea. */
  value: string;
  /** Setter for the controlled value. */
  onChange: (value: string) => void;
  /** External gate (agent busy, role/plan lock). Stops listening when it flips true. */
  disabled?: boolean;
  /** Recognition language. Defaults to the browser locale inside the hook. */
  lang?: string;
}

export default function VoiceInputButton({
  inputRef,
  value,
  onChange,
  disabled = false,
  lang,
}: VoiceInputButtonProps) {
  // Voice dictation is a paid feature (Plus / Pro / Unlimited), gated on the
  // caller's own plan. Mirrors backend entitlements PAID_FEATURES "voice_dictation".
  const { hasFeature } = useEntitlements();
  const canDictate = hasFeature("voice_dictation");

  const {
    isListening,
    isSupported,
    permissionState,
    toggle,
    stop,
  } = useSpeechInputWithCursor({
    inputRef,
    value,
    onChange,
    lang,
    appendSpace: true,
    // Keep the mic open through natural pauses so a dictated sentence isn't cut
    // off mid-thought; the user stops it explicitly by clicking again.
    continuous: true,
    interimResults: true,
    // Resilient to the transient network blips Chrome's cloud recognizer hits.
    autoRestart: true,
  });

  // If the composer gets externally disabled mid-dictation (agent starts, plan
  // lock), stop listening so the mic indicator doesn't linger on a dead input.
  const wasDisabled = useRef(disabled);
  useEffect(() => {
    if (disabled && !wasDisabled.current && isListening) stop();
    wasDisabled.current = disabled;
  }, [disabled, isListening, stop]);

  // Browser can't do speech recognition (Firefox, older Safari) — hide entirely.
  // No point upselling a capability the browser can't run either way.
  if (!isSupported) return null;

  // Free tier: show a locked pill that routes to billing (mirrors the "Visualize"
  // / advanced-filters upsell pattern in PaperLibrary). Advertised alongside on
  // the pricing feature cards.
  if (!canDictate) {
    return (
      <button
        type="button"
        onClick={() => { window.location.href = "/billing"; }}
        title="Voice dictation is a Plus feature. Upgrade to Plus or Pro to dictate with your microphone."
        className="hover:opacity-80"
        style={{ ...footerBtnStyle, opacity: 0.7 }}
      >
        <Lock size={12} style={{ color: "var(--ink-3)" }} />
        <span>Dictate</span>
      </button>
    );
  }

  const denied = permissionState === "denied";
  const label = denied ? "Mic blocked" : isListening ? "Listening…" : "Dictate";
  const title = denied
    ? "Microphone access is blocked. Enable it in your browser's site settings, then reload."
    : isListening
      ? "Stop dictation"
      : "Dictate — insert speech at the cursor";

  return (
    <button
      type="button"
      onClick={() => { if (!denied) toggle(); }}
      disabled={disabled || denied}
      title={title}
      aria-pressed={isListening}
      className="hover:opacity-80 disabled:opacity-40"
      style={{
        ...footerBtnStyle,
        ...(isListening
          ? { background: "color-mix(in oklab, var(--err) 14%, var(--bg-3))", borderColor: "var(--err)", color: "var(--err)" }
          : {}),
      }}
    >
      {isListening ? (
        <Mic size={13} style={{ color: "var(--err)", animation: "pulse 1.2s ease-in-out infinite" }} />
      ) : denied ? (
        <MicOff size={13} style={{ color: "var(--ink-3)" }} />
      ) : (
        <Mic size={13} style={{ color: "var(--accent)" }} />
      )}
      <span>{label}</span>
    </button>
  );
}
