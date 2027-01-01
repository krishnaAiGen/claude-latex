/**
 * AI suggestions while typing: grey text at the cursor, taken with Tab.
 *
 * Asked for after a short pause, only where code can sensibly be continued, and
 * dropped the moment it no longer fits. Typing what it says keeps it.
 */
import { type Extension, Prec, StateEffect, StateField } from "@codemirror/state";
import { Decoration, EditorView, ViewPlugin, type ViewUpdate, WidgetType, keymap } from "@codemirror/view";

const PAUSE_MS = 300;
const BEFORE = 4000;
const AFTER = 1000;

export type Suggest = (before: string, after: string, signal: AbortSignal) => Promise<string>;

interface Ghost { pos: number; text: string }
const setGhost = StateEffect.define<Ghost | null>();

class GhostText extends WidgetType {
  constructor(readonly text: string) { super(); }
  eq(other: GhostText) { return other.text === this.text; }
  toDOM() {
    const box = document.createElement("span");
    box.className = "cm-ghost";
    box.setAttribute("aria-hidden", "true");
    box.append(this.text);
    const key = document.createElement("kbd");
    key.textContent = "Tab";
    box.append(key);
    return box;
  }
  ignoreEvent() { return true; }
}

const ghostField = StateField.define<Ghost | null>({
  create: () => null,
  update(ghost, tr) {
    for (const effect of tr.effects) if (effect.is(setGhost)) return effect.value;
    if (!ghost) return null;
    const head = tr.newSelection.main;
    if (!tr.docChanged) return head.empty && head.head === ghost.pos ? ghost : null;
    // Typing exactly what was suggested uses it up instead of losing it.
    let typed: string | null = null;
    let changes = 0;
    tr.changes.iterChanges((from, to, _a, _b, inserted) => {
      changes += 1;
      if (from === ghost.pos && to === from) typed = inserted.toString();
    });
    if (changes !== 1 || typed === null || !ghost.text.startsWith(typed)) return null;
    const left = ghost.text.slice((typed as string).length);
    return left ? { pos: ghost.pos + (typed as string).length, text: left } : null;
  },
  provide: (field) => EditorView.decorations.from(field, (ghost) => (ghost
    ? Decoration.set(Decoration.widget({ widget: new GhostText(ghost.text), side: 1 }).range(ghost.pos))
    : Decoration.none)),
});

/** Nothing but closing punctuation may follow: never suggest mid-word. */
const CAN_FOLLOW = /^[\s)\]}>"'`;:,]*$/;

export function suggestions(ask: () => Suggest | null): Extension {
  const asker = ViewPlugin.fromClass(class {
    timer: ReturnType<typeof setTimeout> | undefined;
    request: AbortController | undefined;

    constructor(readonly view: EditorView) {}

    update(u: ViewUpdate) {
      if (!u.docChanged && !u.selectionSet) return;
      this.cancel();
      const typing = u.transactions.some((tr) => tr.isUserEvent("input")
        && !tr.isUserEvent("input.complete") && !tr.isUserEvent("input.paste"));
      if (typing && !u.state.field(ghostField)) this.timer = setTimeout(() => void this.run(), PAUSE_MS);
    }

    async run() {
      const suggest = ask();
      const { state } = this.view;
      const { head, empty } = state.selection.main;
      const before = state.sliceDoc(Math.max(0, head - BEFORE), head);
      if (!suggest || !empty || this.view.composing || state.readOnly || before.trim().length < 3) return;
      if (!CAN_FOLLOW.test(state.sliceDoc(head, state.doc.lineAt(head).to))) return;
      const request = new AbortController();
      this.request = request;
      try {
        const text = await suggest(before, state.sliceDoc(head, head + AFTER), request.signal);
        if (!request.signal.aborted && text) {
          this.view.dispatch({ effects: setGhost.of({ pos: head, text }) });
        }
      } catch {
        /* a suggestion nobody asked for may fail quietly */
      }
    }

    cancel() {
      clearTimeout(this.timer);
      this.request?.abort();
    }

    destroy() { this.cancel(); }
  });

  return [
    ghostField,
    asker,
    Prec.highest(keymap.of([
      {
        key: "Tab",
        run: (view) => {
          const ghost = view.state.field(ghostField);
          if (!ghost) return false;
          view.dispatch({
            changes: { from: ghost.pos, insert: ghost.text },
            selection: { anchor: ghost.pos + ghost.text.length },
            effects: setGhost.of(null),
            userEvent: "input.complete",
            scrollIntoView: true,
          });
          return true;
        },
      },
      {
        key: "Escape",
        run: (view) => {
          if (!view.state.field(ghostField)) return false;
          view.dispatch({ effects: setGhost.of(null) });
          return true;
        },
      },
    ])),
  ];
}
