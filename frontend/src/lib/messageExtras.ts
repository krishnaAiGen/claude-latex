import type { ChatMessageData } from "@/lib/types";

/** What travels beside an answer's text: in the event that delivers it, and in the
 *  saved message's `context`. Undefined when there is nothing. */
export function messageExtras(from: unknown): Pick<ChatMessageData, "reasoning" | "previews"> | undefined {
  const d = (from ?? {}) as { reasoning?: unknown; previews?: unknown };
  const reasoning = typeof d.reasoning === "string" && d.reasoning ? d.reasoning : undefined;
  const previews = Array.isArray(d.previews) && d.previews.length
    ? d.previews.filter((p): p is string => typeof p === "string" && p.startsWith("data:image/"))
    : undefined;
  return reasoning || previews ? { ...(reasoning && { reasoning }), ...(previews && { previews }) } : undefined;
}
