import type { ChatMessageData } from "@/lib/types";

const idsOf = (m: ChatMessageData) => [m.id, m.mid].filter(Boolean) as string[];

/**
 * Combine a transcript that was just fetched with what the chat is showing.
 *
 * Replacing one with the other loses whatever happened during the fetch: an answer
 * that streamed in, or a question sent a moment ago whose save hasn't landed yet.
 *
 * `before` is what the chat showed when the fetch started, `now` what it shows today.
 * `running` = a run is in progress, so its question must stay visible even if the
 * fetched copy predates it.
 */
export function mergeHistory(
  fetched: ChatMessageData[],
  before: ChatMessageData[],
  now: ChatMessageData[],
  running: boolean,
): ChatMessageData[] {
  const seen = new Set(before.map((m) => m.id));
  const known = new Set(fetched.flatMap(idsOf));
  const tail = fetched.slice(-2);
  const lastFetchedUser = fetched.findLast((m) => m.role === "user");
  const question = running ? now.findLast((m) => m.role === "user") : undefined;

  const extra = now.filter((m) => {
    if (idsOf(m).some((id) => known.has(id))) return false;
    if (m === question) return lastFetchedUser?.content !== m.content;
    return !seen.has(m.id) && !tail.some((t) => t.role === m.role && t.content === m.content);
  });
  return [...fetched, ...extra];
}
