import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const transcribe = vi.hoisted(() => vi.fn());
vi.mock("@/lib/localApi", () => ({ transcribe }));

import { downsample, Phrase, useLocalSpeech } from "@/lib/hooks/useLocalSpeech";

const RATE = 16_000;
const tone = (seconds: number, level = 0.3) =>
  Int16Array.from({ length: RATE * seconds }, (_, i) => Math.sin(i / 8) * level * 32767);
const quiet = (seconds: number) => new Int16Array(RATE * seconds);

describe("downsample", () => {
  it("keeps the length in seconds and never overflows", () => {
    const out = downsample(new Float32Array(48_000).fill(1.5), 48_000);
    expect(out.length).toBe(RATE);
    expect(out[100]).toBe(32767);
  });
  it("handles rates that are not a multiple of 16 kHz", () => {
    expect(downsample(new Float32Array(44_100), 44_100).length).toBe(RATE);
  });
});

describe("Phrase", () => {
  const add = (p: Phrase, all: Int16Array) => {
    for (let i = 0; i < all.length; i += 1600) p.add(all.slice(i, i + 1600));
  };
  it("does not grow while nobody speaks", () => {
    const p = new Phrase();
    add(p, quiet(10));
    expect(p.spoken).toBe(false);
    expect(p.finished).toBe(false);
    expect(p.length).toBeLessThanOrEqual(RATE / 2);
  });
  it("ends at a pause, not at a short gap between words", () => {
    const p = new Phrase();
    add(p, tone(1));
    add(p, quiet(0.4));
    expect(p.finished).toBe(false);
    add(p, tone(1));
    add(p, quiet(0.8));
    expect(p.finished).toBe(true);
    expect(p.samples().length).toBe(p.length);
  });
  it("is cut when someone never pauses", () => {
    const p = new Phrase();
    add(p, tone(21));
    expect(p.finished).toBe(true);
  });
});

describe("useLocalSpeech", () => {
  afterEach(() => vi.unstubAllGlobals());

  function microphone(getUserMedia: () => Promise<unknown>) {
    const stopped = vi.fn();
    let hear: (e: { data: Float32Array }) => void = () => {};
    vi.stubGlobal("navigator", { language: "en-GB", mediaDevices: { getUserMedia } });
    vi.stubGlobal("AudioContext", class {
      sampleRate = RATE;
      audioWorklet = { addModule: async () => {} };
      createMediaStreamSource = () => ({ connect: () => {} });
      close = async () => {};
    });
    vi.stubGlobal("AudioWorkletNode", class {
      port = { set onmessage(f: typeof hear) { hear = f; } };
    });
    return { stopped, stream: { getTracks: () => [{ stop: stopped }] }, say: (s: Int16Array) => hear({ data: Float32Array.from(s, (x) => x / 32768) }) };
  }

  it("still delivers what was said just before Stop, then lets the microphone go", async () => {
    let answer: (text: string) => void = () => {};
    transcribe.mockImplementation(() => new Promise((r) => { answer = r; }));
    const mic = microphone(async () => mic.stream);
    const { result } = renderHook(() => useLocalSpeech());
    await act(async () => { void result.current.start(); });
    expect(result.current.isListening).toBe(true);
    await act(async () => { mic.say(tone(0.3)); result.current.stop(); });
    await waitFor(() => expect(transcribe).toHaveBeenCalledWith(expect.any(Int16Array), "en"));
    expect(mic.stopped).toHaveBeenCalled();
    expect(result.current.isListening).toBe(true); // the button's last text waits for this
    await act(async () => answer("hello there"));
    await waitFor(() => expect(result.current.isListening).toBe(false));
    expect(result.current.transcript).toBe("hello there");
  });

  it("reports a refused microphone", async () => {
    microphone(async () => { throw new DOMException("no", "NotAllowedError"); });
    const { result } = renderHook(() => useLocalSpeech());
    await act(async () => { await result.current.start(); });
    expect(result.current.permissionState).toBe("denied");
    expect(result.current.isListening).toBe(false);
  });
});
