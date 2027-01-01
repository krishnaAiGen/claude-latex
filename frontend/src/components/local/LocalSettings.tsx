"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowLeft, Cloud, Download, HardDrive, RefreshCw } from "lucide-react";
import {
  fetchOllamaModels, pullOllamaModel, saveLocalSettings, useLocalSettings,
  type LocalSettings as Saved, type OllamaModel, type Provider, type SandboxInternet, type SecretName,
} from "@/lib/localApi";

const SUGGESTED_MODEL = "qwen3:8b";

const SEARCH_KEYS: { name: SecretName; label: string; hint: string }[] = [
  { name: "semantic_scholar_api_key", label: "Semantic Scholar", hint: "Fewer rate limits when searching papers" },
  { name: "openalex_api_key", label: "OpenAlex", hint: "Fewer rate limits, and more PDFs" },
  { name: "scholar_serp_api_key", label: "SerpAPI", hint: "Adds Google Scholar and patents" },
  { name: "firecrawl_api_key", label: "Firecrawl", hint: "Reads the full text of patents" },
];

const CONTEXT_SIZES = [16384, 32768, 65536, 131072];

const field: React.CSSProperties = { width: "100%", fontSize: 14, padding: "8px 12px" };
const hint: React.CSSProperties = { fontSize: 12, color: "var(--ink-3)", lineHeight: 1.5 };

const sameModel = (a: string, b: string) => a.replace(/:latest$/, "") === b.replace(/:latest$/, "");

function Labelled({ label, note, children }: { label: string; note?: React.ReactNode; children: React.ReactNode }) {
  return (
    <label style={{ display: "block", marginTop: 14 }}>
      <div style={{ fontSize: 13, color: "var(--ink-2)", marginBottom: 6 }}>{label}</div>
      {children}
      {note && <div style={{ ...hint, marginTop: 5 }}>{note}</div>}
    </label>
  );
}

function ProviderCard({ active, onPick, icon, title, text }: {
  active: boolean; onPick: () => void; icon: React.ReactNode; title: string; text: string;
}) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={active}
      onClick={onPick}
      className="card"
      style={{
        flex: "1 1 220px", textAlign: "left", padding: "14px 16px", cursor: "pointer", color: "var(--ink)",
        borderColor: active ? "var(--accent)" : undefined,
        background: active ? "color-mix(in oklab, var(--accent) 8%, var(--bg-2))" : undefined,
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 14, fontWeight: 600 }}>{icon}{title}</div>
      <div style={{ ...hint, marginTop: 6 }}>{text}</div>
    </button>
  );
}

export default function LocalSettings() {
  const { data } = useLocalSettings();
  return data ? <SettingsForm saved={data} /> : null;
}

function SettingsForm({ saved }: { saved: Saved }) {
  const router = useRouter();
  const { mutate } = useLocalSettings();
  const [form, setForm] = useState({
    provider: (saved.provider || "openrouter") as Provider,
    zero_retention: saved.zero_retention,
    ollama_url: saved.ollama_url,
    ollama_model: saved.ollama_model,
    ollama_embed_model: saved.ollama_embed_model,
    ollama_context: saved.ollama_context,
    sandbox_internet: saved.sandbox_internet,
  });
  const set = <K extends keyof typeof form>(key: K, value: (typeof form)[K]) => setForm((f) => ({ ...f, [key]: value }));
  // Only what was typed is sent. A key left alone stays saved.
  const [keys, setKeys] = useState<Partial<Record<SecretName, string>>>({});
  const [models, setModels] = useState<OllamaModel[] | null>(null);
  const [ollamaError, setOllamaError] = useState("");
  const [toPull, setToPull] = useState(SUGGESTED_MODEL);
  const [pulling, setPulling] = useState<{ name: string; text: string } | null>(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null);

  const loadModels = useCallback(async (url: string) => {
    try {
      const found = await fetchOllamaModels(url);
      setModels(found);
      setOllamaError("");
      setForm((f) => (f.ollama_model ? f : {
        ...f, ollama_model: found.find((m) => m.capabilities.includes("tools"))?.name ?? "",
      }));
    } catch (err) {
      setModels(null);
      setOllamaError((err as Error).message);
    }
  }, []);

  useEffect(() => {
    // Checked when Ollama is chosen; the address field re-checks when you leave it.
    if (form.provider === "ollama") void loadModels(saved.ollama_url);
  }, [form.provider, saved.ollama_url, loadModels]);

  const pull = async (name: string) => {
    setMessage(null);
    setPulling({ name, text: "starting" });
    try {
      await pullOllamaModel(form.ollama_url, name, (percent, status) =>
        setPulling({ name, text: percent === null ? status : `${percent}%` }));
      await loadModels(form.ollama_url);
    } catch (err) {
      setMessage({ text: (err as Error).message, ok: false });
    } finally {
      setPulling(null);
    }
  };

  const save = async () => {
    setSaving(true);
    setMessage(null);
    try {
      const next = await saveLocalSettings({ ...form, ...keys });
      setKeys({});
      await mutate(next, { revalidate: false });
      if (!saved.configured) router.push("/dashboard");
      else setMessage({ text: "Saved. New requests use these settings.", ok: true });
    } catch (err) {
      setMessage({ text: (err as Error).message, ok: false });
    } finally {
      setSaving(false);
    }
  };

  const keyField = (name: SecretName, placeholder: string) => {
    const current = saved.saved_keys[name];
    const removed = keys[name] === "";
    return (
      <div style={{ display: "flex", gap: 8 }}>
        <input
          type="password"
          autoComplete="off"
          className="textarea"
          style={{ ...field, fontFamily: "var(--font-mono)" }}
          value={keys[name] ?? ""}
          placeholder={current && !removed ? `Saved (${current})` : placeholder}
          onChange={(e) => {
            const value = e.target.value;
            setKeys((k) => {
              const next = { ...k };
              delete next[name];
              return value ? { ...next, [name]: value } : next;
            });
          }}
        />
        {current && !removed && (
          <button type="button" className="btn sm" onClick={() => setKeys((k) => ({ ...k, [name]: "" }))}>Remove</button>
        )}
      </div>
    );
  };

  const usable = models?.filter((m) => m.capabilities.includes("tools")) ?? [];
  const embedReady = models?.some((m) => sameModel(m.name, form.ollama_embed_model));

  return (
    <div style={{ height: "100vh", overflowY: "auto", background: "var(--bg)", color: "var(--ink)", fontFamily: "var(--font-ui)" }}>
      <div style={{ padding: "16px 24px", borderBottom: "1px solid var(--rule)", display: "flex", alignItems: "center", gap: 12, background: "var(--bg-2)" }}>
        {saved.configured && (
          <button onClick={() => router.push("/dashboard")} className="btn sm" style={{ gap: 4 }}>
            <ArrowLeft size={14} /> Dashboard
          </button>
        )}
        <h1 style={{ fontSize: 16, fontWeight: 600, margin: 0 }}>{saved.configured ? "Settings" : "Set up Sagitra"}</h1>
      </div>

      <form
        onSubmit={(e) => { e.preventDefault(); void save(); }}
        style={{ maxWidth: 620, margin: "0 auto", padding: "28px 20px 60px" }}
      >
        <h2 style={{ fontSize: 15, fontWeight: 600, margin: "0 0 10px" }}>AI model</h2>
        <div role="radiogroup" aria-label="AI model" style={{ display: "flex", flexWrap: "wrap", gap: 12 }}>
          <ProviderCard
            active={form.provider === "openrouter"} onPick={() => set("provider", "openrouter")}
            icon={<Cloud size={15} />} title="OpenRouter"
            text="Best results. The text the AI works on is sent to OpenRouter under your own key."
          />
          <ProviderCard
            active={form.provider === "ollama"} onPick={() => set("provider", "ollama")}
            icon={<HardDrive size={15} />} title="Ollama"
            text="Runs on this computer, so AI text never leaves it. Slower, and weaker on long edits."
          />
        </div>

        {form.provider === "openrouter" ? (
          <>
            <Labelled label="OpenRouter API key" note={<>Create one at openrouter.ai/keys. It is stored on this computer only.</>}>
              {keyField("openrouter_api_key", "sk-or-…")}
            </Labelled>
            <label style={{ display: "flex", gap: 10, marginTop: 16, cursor: "pointer" }}>
              <input
                type="checkbox" checked={form.zero_retention} style={{ marginTop: 3 }}
                onChange={(e) => set("zero_retention", e.target.checked)}
              />
              <span>
                <span style={{ fontSize: 13 }}>Only use providers that don&apos;t keep my text</span>
                <span style={{ ...hint, display: "block", marginTop: 3 }}>
                  Skips any provider that stores prompts or trains on them. A few models may have fewer servers to choose from.
                </span>
              </span>
            </label>
          </>
        ) : (
          <>
            <Labelled label="Ollama address">
              <input
                className="textarea" style={{ ...field, fontFamily: "var(--font-mono)" }} value={form.ollama_url}
                onChange={(e) => set("ollama_url", e.target.value)} onBlur={() => void loadModels(form.ollama_url)}
              />
            </Labelled>
            {ollamaError && (
              <div role="alert" style={{ marginTop: 10, fontSize: 13, color: "var(--err)", lineHeight: 1.5 }}>
                {ollamaError} Install it from ollama.com and open it, then{" "}
                <button type="button" onClick={() => void loadModels(form.ollama_url)}
                  style={{ background: "none", border: "none", padding: 0, color: "var(--accent)", cursor: "pointer", textDecoration: "underline" }}>
                  try again
                </button>.
              </div>
            )}
            {models && (
              <>
                <Labelled label="Model" note={usable.length > 0
                  ? "Only models that can use tools are listed, because the assistant edits files with tools."
                  : "None of your models can use tools, which the assistant needs. Download one below."}>
                  <div style={{ display: "flex", gap: 8 }}>
                    <select className="textarea" style={field} value={form.ollama_model} onChange={(e) => set("ollama_model", e.target.value)}>
                      <option value="" disabled>Choose a model</option>
                      {usable.map((m) => (
                        <option key={m.name} value={m.name}>{m.name} ({(m.size / 1e9).toFixed(1)} GB)</option>
                      ))}
                    </select>
                    <button type="button" className="btn sm" title="Refresh the list" aria-label="Refresh the list" onClick={() => void loadModels(form.ollama_url)}>
                      <RefreshCw size={13} />
                    </button>
                  </div>
                </Labelled>
                <Labelled label="Download a model">
                  <div style={{ display: "flex", gap: 8 }}>
                    <input className="textarea" style={{ ...field, fontFamily: "var(--font-mono)" }} value={toPull} onChange={(e) => setToPull(e.target.value)} />
                    <button type="button" className="btn sm" disabled={!!pulling || !toPull.trim()} onClick={() => void pull(toPull.trim())} style={{ gap: 5, whiteSpace: "nowrap" }}>
                      <Download size={13} /> {pulling?.name === toPull.trim() ? pulling.text : "Download"}
                    </button>
                  </div>
                </Labelled>
                <Labelled label="Context size" note="How much the model can read at once. Larger needs more memory. Below 32K, long papers do not fit.">
                  <select className="textarea" style={field} value={form.ollama_context} onChange={(e) => set("ollama_context", Number(e.target.value))}>
                    {[...new Set([...CONTEXT_SIZES, form.ollama_context])].sort((a, b) => a - b).map((n) => (
                      <option key={n} value={n}>{n / 1024}K tokens</option>
                    ))}
                  </select>
                </Labelled>
                {!embedReady && (
                  <div className="card" style={{ marginTop: 16, padding: "12px 14px", display: "flex", alignItems: "center", gap: 12 }}>
                    <span style={{ ...hint, flex: 1 }}>
                      Searching inside your papers needs a second, small model: {form.ollama_embed_model} (about 0.3 GB).
                    </span>
                    <button type="button" className="btn accent sm" disabled={!!pulling} onClick={() => void pull(form.ollama_embed_model)} style={{ whiteSpace: "nowrap" }}>
                      {pulling?.name === form.ollama_embed_model ? pulling.text : "Download"}
                    </button>
                  </div>
                )}
              </>
            )}
          </>
        )}

        <h2 style={{ fontSize: 15, fontWeight: 600, margin: "28px 0 0" }}>Code and Python</h2>
        <Labelled
          label="Internet access for code"
          note="Code the AI writes runs in a closed container. It can never reach your home network or this computer's files."
        >
          <select className="textarea" style={field} value={form.sandbox_internet} onChange={(e) => set("sandbox_internet", e.target.value as SandboxInternet)}>
            <option value="packages">Package sites only (pip, npm and similar)</option>
            <option value="all">Any public site</option>
            <option value="off">None</option>
          </select>
        </Labelled>

        <details style={{ marginTop: 28 }}>
          <summary style={{ fontSize: 15, fontWeight: 600, cursor: "pointer" }}>Paper search keys (optional)</summary>
          <p style={{ ...hint, margin: "8px 0 0" }}>
            Search works without these. Your search words go to arXiv, OpenAlex, Semantic Scholar and Crossref, and to
            any service below that you add a key for.
          </p>
          {SEARCH_KEYS.map((k) => (
            <Labelled key={k.name} label={k.label} note={k.hint}>{keyField(k.name, "Not set")}</Labelled>
          ))}
        </details>

        <div style={{ marginTop: 28, display: "flex", alignItems: "center", gap: 12 }}>
          <button type="submit" className="btn accent" disabled={saving || !!pulling}>
            {saving ? "Checking…" : saved.configured ? "Save" : "Start using Sagitra"}
          </button>
          {message && (
            <span role="status" style={{ fontSize: 13, color: message.ok ? "var(--ok)" : "var(--err)", lineHeight: 1.5 }}>{message.text}</span>
          )}
        </div>
      </form>
    </div>
  );
}
