"use client";

// Dictation for the local edition. The browser's own speech recognition sends the
// sound to its maker's servers, so here the sound goes to Whisper running on this
// computer (/local/voice). Same shape as useSpeechInput, as far as we use it.
//
// Whisper turns a whole clip into text rather than a stream, so the phrase being
// spoken is sent again every moment as it grows. A pause settles it.

import { useCallback, useEffect, useRef, useState } from "react";
import { transcribe } from "@/lib/localApi";

const RATE = 16_000;
const MIN_NEW = RATE * 0.6; // new sound needed before asking again
const PAUSE = RATE * 0.7; // silence that ends a phrase
const MAX_PHRASE = RATE * 20;
const LEAD = RATE * 0.4; // silence kept in front of a phrase, so its start isn't clipped
const QUIET = 0.008; // loudness below this is silence

export type MicState = "prompt" | "granted" | "denied";

/** Average neighbouring samples down to 16 kHz. */
export function downsample(samples: Float32Array, from: number): Int16Array {
  const step = from / RATE;
  const out = new Int16Array(Math.floor(samples.length / step));
  for (let i = 0; i < out.length; i++) {
    const start = Math.floor(i * step);
    const end = Math.max(start + 1, Math.floor((i + 1) * step));
    let sum = 0;
    for (let j = start; j < end; j++) sum += samples[j];
    out[i] = Math.max(-1, Math.min(1, sum / (end - start))) * 32767;
  }
  return out;
}

function loudness(samples: Int16Array): number {
  let sum = 0;
  for (const s of samples) sum += (s / 32768) ** 2;
  return samples.length ? Math.sqrt(sum / samples.length) : 0;
}

/** The phrase being spoken, and whether it has any speech in it yet. */
export class Phrase {
  private parts: Int16Array[] = [];
  length = 0;
  /** Samples of silence at the end. */
  silence = 0;
  spoken = false;

  add(samples: Int16Array) {
    this.parts.push(samples);
    this.length += samples.length;
    if (loudness(samples) < QUIET) this.silence += samples.length;
    else {
      this.silence = 0;
      this.spoken = true;
    }
    while (!this.spoken && this.length - this.parts[0].length > LEAD) this.length -= this.parts.shift()!.length;
  }

  get finished() {
    return this.spoken && (this.silence >= PAUSE || this.length >= MAX_PHRASE);
  }

  samples(): Int16Array {
    const all = new Int16Array(this.length);
    let at = 0;
    for (const part of this.parts) {
      all.set(part, at);
      at += part.length;
    }
    return all;
  }
}

interface Mic {
  stream: MediaStream;
  context: AudioContext;
}

export function useLocalSpeech({ lang }: { lang?: string } = {}) {
  const [isListening, setListening] = useState(false);
  const [permissionState, setPermission] = useState<MicState>("prompt");
  const [transcript, setTranscript] = useState("");
  const [interimTranscript, setInterim] = useState("");
  const [error, setError] = useState<Error | null>(null);

  const mic = useRef<Mic | null>(null);
  const stopping = useRef(false);

  const release = useCallback(() => {
    mic.current?.stream.getTracks().forEach((t) => t.stop());
    void mic.current?.context.close();
    mic.current = null;
  }, []);
  useEffect(() => () => { stopping.current = true; release(); }, [release]);

  const start = useCallback(async () => {
    if (mic.current) return;
    setError(null);
    stopping.current = false;
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, noiseSuppression: true } });
    } catch (e) {
      if (e instanceof DOMException && e.name === "NotAllowedError") setPermission("denied");
      setError(e instanceof Error ? e : new Error("No microphone"));
      return;
    }
    setPermission("granted");
    const context = new AudioContext();
    mic.current = { stream, context };
    setListening(true);

    let phrase = new Phrase();
    const language = (lang ?? navigator.language).split("-")[0];
    try {
      await context.audioWorklet.addModule("/pcm-recorder.js");
      const recorder = new AudioWorkletNode(context, "pcm-recorder", { numberOfOutputs: 0 });
      // The recorder speaks up 375 times a second. Work in slices of a tenth.
      let slice: Float32Array[] = [];
      let sliceLength = 0;
      recorder.port.onmessage = ({ data }: MessageEvent<Float32Array>) => {
        slice.push(data);
        sliceLength += data.length;
        if (sliceLength < context.sampleRate / 10) return;
        const joined = new Float32Array(sliceLength);
        let at = 0;
        for (const s of slice) { joined.set(s, at); at += s.length; }
        slice = [];
        sliceLength = 0;
        phrase.add(downsample(joined, context.sampleRate));
      };
      context.createMediaStreamSource(stream).connect(recorder);

      let sent = 0;
      for (;;) {
        const last = stopping.current;
        if (last) release();
        const current = phrase;
        const settled = last || current.finished;
        if (current.spoken && (settled || current.length - sent >= MIN_NEW)) {
          sent = current.length;
          // What is said while we wait for the answer belongs to the next phrase.
          if (settled) { phrase = new Phrase(); sent = 0; }
          const text = await transcribe(current.samples(), language);
          if (settled) {
            setTranscript((t) => [t, text].filter(Boolean).join(" "));
            setInterim("");
          } else setInterim(text);
        } else await new Promise((resolve) => setTimeout(resolve, 100));
        if (last) break;
      }
    } catch (e) {
      setError(e instanceof Error ? e : new Error("Dictation stopped"));
      setInterim("");
    } finally {
      release();
      setListening(false);
    }
  }, [lang, release]);

  const stop = useCallback(() => { stopping.current = true; }, []);
  const clear = useCallback(() => { setTranscript(""); setInterim(""); }, []);

  const isSupported = typeof navigator !== "undefined" && !!navigator.mediaDevices && typeof AudioWorkletNode !== "undefined";
  return { isListening, isSupported, permissionState, transcript, interimTranscript, error, start, stop, clear };
}
