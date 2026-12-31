import { expect, it } from "vitest";
import { splitLive } from "@/lib/liveThinking";

it("streams a plain answer as an answer", () => {
  for (const text of ["Use \\texttt{booktabs}.", "Let me know which one you want.", "## Fix\n\nAdd a brace."])
    expect(splitLive(text, false)).toEqual({ thinking: "", answer: text });
});

it("recognises a model talking to itself before any tool call", () => {
  const text = "The user is saying I plotted Table VII instead of Table IX.\n\nLet me verify.";
  expect(splitLive(text, false)).toEqual({ thinking: text, answer: "" });
});

it("takes text between tool calls for working-out until the summary starts", () => {
  expect(splitLive("The figure floated to page 8.", true).answer).toBe("");
  expect(splitLive("Fixed equation 1 on line 17.", true).answer).toBe("Fixed equation 1 on line 17.");
  expect(splitLive("I've checked it.\n\n## Summary\n\nDone.", true)).toEqual({
    thinking: "I've checked it.\n\n", answer: "## Summary\n\nDone.",
  });
});
