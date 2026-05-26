// Subtle latency badge for LLM responses. Sub-second → "840ms", multi-second
// → "1.4s", over a minute → "1m 12s". Used by both writing and research chat
// footers when benchmarking models.
export function formatDuration(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)}ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`;
  const m = Math.floor(ms / 60_000);
  const s = Math.round((ms % 60_000) / 1000);
  return `${m}m ${s}s`;
}
