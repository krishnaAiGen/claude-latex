/** Which part of a reply that is still streaming is working-out, not answer.
 *
 * The server settles it when the step ends (`agent_working`) and again in the saved
 * message. Until then this guesses, so pages of deliberation don't fill the chat. */

// How a model opens when it talks to itself rather than to the reader.
const TALKING_TO_ITSELF =
  /^(?:the user\b|let me (?!know\b)|wait\b|hmm\b|ok(?:ay)?,|actually,|now (?:i|let)\b|i (?:need|have) to\b|i should\b|looking at\b)/i;

// How it reports the work.
const REPORTING = /^(?:done|fixed|added|updated|changed|created|removed|replaced)\b/i;

/** `worked`: a tool has been called this turn. From then on text is taken for
 *  working-out unless it opens like a report, or until a heading. */
export function splitLive(text: string, worked: boolean): { thinking: string; answer: string } {
  const start = text.trimStart();
  if (worked ? REPORTING.test(start) : !TALKING_TO_ITSELF.test(start)) return { thinking: "", answer: text };
  const heading = text.search(/^#{2,4} \S/m);
  return heading < 0
    ? { thinking: text, answer: "" }
    : { thinking: text.slice(0, heading), answer: text.slice(heading) };
}

export function joinThoughts(...parts: string[]): string {
  return parts.map((p) => p.trim()).filter(Boolean).join("\n\n");
}
