"use client";

// Shared microphone / speech-to-text button for the chat composers (writing,
// research, and review modes). Streams speech into the textarea LIVE — interim
// (not-yet-finalized) words appear as you speak and are rewritten in place as the
// recognizer firms them up, then committed on finalization. Styled to match the
// other footer buttons (footerBtnStyle).
//
// Why not useSpeechInputWithCursor: that helper only inserts on isFinal, so you'd
// see nothing until Chrome finalizes a phrase after a pause — no live feedback.
// We use the base useSpeechInput hook (which exposes transcript + interimTranscript)
// and compose the value ourselves so words show up token by token.
//
// The hook is SSR-safe (the Web Speech API is only touched on the client) and
// reports isSupported=false in browsers without it (e.g. Firefox) — we render
// nothing in that case so the footer stays clean.

import { useCallback, useEffect, useRef, type RefObject } from "react";
import { Mic, MicOff, Lock } from "lucide-react";
import { useSpeechInput } from "@syntropy-labs/react-web-speech";
import { footerBtnStyle } from "@/components/chat/ChatConfigControls";
import { useEntitlements } from "@/hooks/useEntitlements";
import { useLocalSpeech } from "@/lib/hooks/useLocalSpeech";
import { LOCAL_MODE } from "@/lib/env";

// Browsers send the sound to their own cloud to recognise it. The local edition
// recognises it on this computer. Fixed at build time, so the hook never changes.
const useSpeech: (options: Parameters<typeof useSpeechInput>[0]) => Pick<
  ReturnType<typeof useSpeechInput>,
  "isListening" | "isSupported" | "transcript" | "interimTranscript" | "start" | "stop" | "clear"
> & { permissionState: string; error: { message: string } | null } = LOCAL_MODE ? useLocalSpeech : useSpeechInput;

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
    transcript,
    interimTranscript,
    start,
    stop,
    clear,
    error,
  } = useSpeech({
    lang,
    // Keep the mic open through natural pauses so a dictated sentence isn't cut
    // off mid-thought; the user stops it explicitly by clicking again.
    continuous: true,
    // Stream partial results so words render as they're spoken (the whole point).
    interimResults: true,
    // Resilient to the transient network blips Chrome's cloud recognizer hits.
    autoRestart: true,
  });

  // The text on either side of the caret, frozen at the moment dictation starts.
  // Dictated words are spliced between them; the recognizer's growing transcript
  // is recomposed against this anchor on every update rather than appended, so
  // rewrites of interim words don't duplicate text. Null when not dictating.
  const anchorRef = useRef<{ before: string; after: string } | null>(null);
  // Latest value/onChange for the finalize step, without making the stream effect
  // depend on `value` (which would refire it on every recomposition).
  const onChangeRef = useRef(onChange);
  useEffect(() => { onChangeRef.current = onChange; }, [onChange]);

  const beginDictation = useCallback(() => {
    const ta = inputRef.current;
    const cursor = ta?.selectionStart ?? value.length;
    const rawBefore = value.slice(0, cursor);
    // Separate dictation from preceding text with a space unless we're at a
    // boundary already (start of input or right after whitespace).
    const before = rawBefore && !/\s$/.test(rawBefore) ? rawBefore + " " : rawBefore;
    anchorRef.current = { before, after: value.slice(cursor) };
    clear();      // reset any transcript left over from a prior session
    start();
  }, [inputRef, value, clear, start]);

  // Live stream: while listening, rebuild the textarea from the anchor + the
  // recognizer's current text (finalized transcript + the in-flight interim).
  useEffect(() => {
    const anchor = anchorRef.current;
    if (!isListening || !anchor) return;
    const dictated = [transcript, interimTranscript].filter(Boolean).join(" ");
    const caret = anchor.before.length + dictated.length;
    onChangeRef.current(anchor.before + dictated + anchor.after);
    // Keep the caret at the end of the dictated region so the user sees the live
    // text and can keep typing there once they stop. rAF so it lands after React
    // has flushed the new value into the DOM.
    const ta = inputRef.current;
    if (ta) requestAnimationFrame(() => { try { ta.setSelectionRange(caret, caret); } catch {} });
  }, [transcript, interimTranscript, isListening, inputRef]);

  // Finalize when listening ends: leave a clean value (trailing space after the
  // dictated text) and drop the anchor so later typing isn't overwritten.
  const wasListening = useRef(false);
  useEffect(() => {
    if (wasListening.current && !isListening && anchorRef.current) {
      const { before, after } = anchorRef.current;
      const finalText = transcript.trim();
      onChangeRef.current(before + finalText + (finalText ? " " : "") + after);
      anchorRef.current = null;
      clear();
    }
    wasListening.current = isListening;
  }, [isListening, transcript, clear]);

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
  const label = denied ? "Mic blocked" : isListening ? "Listening…" : LOCAL_MODE && error ? "Dictate (failed)" : "Dictate";
  const title = denied
    ? "Microphone access is blocked. Enable it in your browser's site settings, then reload."
    : isListening
      ? "Stop dictation"
      : LOCAL_MODE && error
        ? error.message
      : "Dictate — speak and your words stream in live at the cursor";

  return (
    <button
      type="button"
      onClick={() => { if (denied) return; if (isListening) stop(); else beginDictation(); }}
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
