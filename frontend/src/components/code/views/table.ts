/** Reading CSV: quoted fields, line breaks inside quotes, and , ; or tab between. */
export function parseTable(text: string, tabs = false): string[][] {
  const source = text.replace(/^\uFEFF/, "");
  const first = source.slice(0, /\r?\n/.exec(source)?.index ?? source.length).replace(/"[^"]*"/g, "");
  const count = (mark: string) => first.split(mark).length;
  const mark = tabs ? "\t" : [",", ";", "\t", "|"].reduce((best, m) => (count(m) > count(best) ? m : best));

  const rows: string[][] = [];
  let row: string[] = [];
  let at = 0;
  const endRow = () => { if (row.length > 1 || row[0] !== "") rows.push(row); row = []; };
  while (at <= source.length) {
    if (source[at] === '"') {
      let value = "";
      for (at += 1; at < source.length; at += 1) {
        const close = source.indexOf('"', at);
        if (close < 0) { value += source.slice(at); at = source.length; break; }
        value += source.slice(at, close);
        at = close;
        if (source[at + 1] !== '"') { at += 1; break; }
        value += '"';
        at += 1;
      }
      // Anything stray between the closing quote and the next mark is kept.
      const from = at;
      while (at < source.length && source[at] !== mark && source[at] !== "\n") at += 1;
      row.push(value + source.slice(from, at).replace(/\r$/, ""));
    } else {
      const from = at;
      while (at < source.length && source[at] !== mark && source[at] !== "\n") at += 1;
      row.push(source.slice(from, at).replace(/\r$/, ""));
    }
    if (at >= source.length) break;
    if (source[at] === "\n") endRow();
    at += 1;
  }
  endRow();
  return rows;
}

export const isNumber = (value: string) => /^\s*[-+]?(\d[\d,]*\.?\d*|\.\d+)(e[-+]?\d+)?\s*%?\s*$/i.test(value);
