// API of the local edition: its automatic session and its model settings.
import useSWR from "swr";
import { getToken } from "@/lib/auth";
import { API_BASE, LOCAL_MODE } from "@/lib/env";

export type Provider = "openrouter" | "ollama";
/** What code in a sandbox may reach. */
export type SandboxInternet = "off" | "packages" | "all";
export type SecretName =
  | "openrouter_api_key"
  | "semantic_scholar_api_key"
  | "openalex_api_key"
  | "scholar_serp_api_key"
  | "firecrawl_api_key";

export interface LocalSettings {
  provider: Provider | "";
  configured: boolean;
  zero_retention: boolean;
  ollama_url: string;
  ollama_model: string;
  ollama_embed_model: string;
  ollama_context: number;
  sandbox_internet: SandboxInternet;
  /** Last characters of each saved key. A key that is not saved is absent. */
  saved_keys: Partial<Record<SecretName, string>>;
}

export type LocalSettingsUpdate = Omit<LocalSettings, "configured" | "saved_keys"> &
  Partial<Record<SecretName, string>>;

export interface OllamaModel {
  name: string;
  size: number;
  capabilities: string[];
}

async function call(path: string, method: string, body?: unknown): Promise<Response> {
  const res = await fetch(`${API_BASE}/api/local${path}`, {
    method,
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${getToken() ?? ""}` },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    const detail = (await res.json().catch(() => null))?.detail;
    throw new Error(typeof detail === "string" ? detail : "Something went wrong. Please try again.");
  }
  return res;
}

export async function openLocalSession(): Promise<{
  token: string;
  user: { id: string; email: string; name: string };
}> {
  return (await call("/session", "POST")).json();
}

export async function fetchLocalSettings(): Promise<LocalSettings> {
  return (await call("/settings", "GET")).json();
}

export async function saveLocalSettings(body: LocalSettingsUpdate): Promise<LocalSettings> {
  return (await call("/settings", "PUT", body)).json();
}

export async function fetchOllamaModels(url: string): Promise<OllamaModel[]> {
  return (await (await call("/ollama/models", "POST", { url })).json()).models;
}

/** Download a model into Ollama, reporting 0–100 for the file in progress. */
export async function pullOllamaModel(
  url: string,
  model: string,
  onProgress: (percent: number | null, status: string) => void,
): Promise<void> {
  const res = await call("/ollama/pull", "POST", { url, model });
  const reader = res.body!.pipeThrough(new TextDecoderStream()).getReader();
  let rest = "";
  let finished = false;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    const lines = (rest + value).split("\n");
    rest = lines.pop() ?? "";
    for (const line of lines) {
      if (!line.trim()) continue;
      const step = JSON.parse(line) as { status?: string; error?: string; total?: number; completed?: number };
      if (step.error) throw new Error(step.error);
      finished = step.status === "success";
      onProgress(step.total ? Math.round(((step.completed ?? 0) / step.total) * 100) : null, step.status ?? "");
    }
  }
  if (!finished) throw new Error("The download stopped early. Start it again to continue.");
}

/** Speech to text on this computer. `pcm` is 16 kHz mono. */
export async function transcribe(pcm: Int16Array, language: string): Promise<string> {
  const res = await fetch(`${API_BASE}/api/local/transcribe?language=${encodeURIComponent(language)}`, {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream", Authorization: `Bearer ${getToken() ?? ""}` },
    body: pcm.buffer as ArrayBuffer,
  });
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new Error(typeof body?.detail === "string" ? body.detail : "Dictation is not working right now.");
  return body.text;
}

/** Saved settings, shared by every component that asks. Undefined when hosted. */
export function useLocalSettings(ready = true) {
  return useSWR(LOCAL_MODE && ready ? "local-settings" : null, fetchLocalSettings, { revalidateOnFocus: false });
}
