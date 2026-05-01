import { diffLines as computeLineDiff, diffWords } from "diff";

export interface DiffSegment {
  text: string;
  highlighted: boolean;
}

export interface DiffLine {
  type: "add" | "remove" | "context";
  content: string;
  segments?: DiffSegment[];
}

export function computeDiff(oldText: string, newText: string): DiffLine[] {
  const changes = computeLineDiff(oldText, newText);
  const allLines: DiffLine[] = [];

  for (const change of changes) {
    const lines = change.value.replace(/\n$/, "").split("\n");
    const type: DiffLine["type"] = change.added ? "add" : change.removed ? "remove" : "context";
    for (const line of lines) {
      allLines.push({ type, content: line });
    }
  }

  // Word-level refinement: pair adjacent remove/add lines and highlight changed words
  for (let i = 0; i < allLines.length; i++) {
    if (allLines[i].type !== "remove") continue;
    let remEnd = i;
    while (remEnd < allLines.length && allLines[remEnd].type === "remove") remEnd++;
    let addEnd = remEnd;
    while (addEnd < allLines.length && allLines[addEnd].type === "add") addEnd++;

    const remCount = remEnd - i;
    const addCount = addEnd - remEnd;
    const pairs = Math.min(remCount, addCount);

    for (let p = 0; p < pairs; p++) {
      const remLine = allLines[i + p];
      const addLine = allLines[remEnd + p];
      const wordChanges = diffWords(remLine.content, addLine.content);

      const remSegments: DiffSegment[] = [];
      const addSegments: DiffSegment[] = [];
      for (const wc of wordChanges) {
        if (wc.removed) {
          remSegments.push({ text: wc.value, highlighted: true });
        } else if (wc.added) {
          addSegments.push({ text: wc.value, highlighted: true });
        } else {
          remSegments.push({ text: wc.value, highlighted: false });
          addSegments.push({ text: wc.value, highlighted: false });
        }
      }
      remLine.segments = remSegments;
      addLine.segments = addSegments;
    }
    i = addEnd - 1;
  }

  // Collapse long unchanged sections to ±3 context lines
  const result: DiffLine[] = [];
  let idx = 0;
  while (idx < allLines.length) {
    if (allLines[idx].type !== "context") {
      result.push(allLines[idx]);
      idx++;
      continue;
    }
    let j = idx;
    while (j < allLines.length && allLines[j].type === "context") j++;
    const span = j - idx;
    if (span <= 6) {
      for (let k = idx; k < j; k++) result.push(allLines[k]);
    } else {
      for (let k = idx; k < idx + 3; k++) result.push(allLines[k]);
      result.push({ type: "context", content: `··· ${span - 6} unchanged lines ···` });
      for (let k = j - 3; k < j; k++) result.push(allLines[k]);
    }
    idx = j;
  }
  return result;
}
