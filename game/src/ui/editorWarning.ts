/**
 * A standing indication displayed before player text input when conditions
 * alter outgoing lines.
 */

export interface EditorWarningState {
  active: boolean;
  cards: string[];
}

const STYLE_ID = 'editor-warn-style';
const PHRASE = 'Your body will speak before you do:';

let currentState: EditorWarningState = { active: false, cards: [] };
const listeners = new Set<(s: EditorWarningState) => void>();

function ensureStyle(): void {
  if (typeof document === 'undefined') return;
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = `
.editor-warn[hidden] {
  display: none;
}
.editor-warn {
  font-family: var(--font-body);
  font-size: 11px;
  font-style: italic;
  color: var(--gold);
  border-left: 2px solid var(--gold);
  padding: 1px 0 1px 6px;
  margin-bottom: 4px;
  line-height: 1.35;
}
`;
  document.head.appendChild(style);
}

export function setEditorWarningState(s: EditorWarningState): void {
  currentState = s;
  for (const fn of listeners) {
    fn(s);
  }
}

export function subscribeEditorWarning(fn: (s: EditorWarningState) => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

export function mountEditorWarning(
  host: HTMLElement,
  opts?: { before?: HTMLElement },
): { update(s: EditorWarningState): void; destroy(): void } {
  ensureStyle();

  const el = document.createElement('div');
  el.className = 'editor-warn';
  el.hidden = true;

  if (opts?.before && opts.before.parentElement === host) {
    host.insertBefore(el, opts.before);
  } else {
    host.insertBefore(el, host.firstChild);
  }

  function update(s: EditorWarningState): void {
    if (!s.active) {
      el.hidden = true;
      el.textContent = '';
      return;
    }
    const joined = s.cards.map((c) => c.toLowerCase()).join(', ');
    el.textContent = joined ? `${PHRASE} ${joined}` : 'Your body will speak before you do';
    el.hidden = false;
  }

  const unsubscribe = subscribeEditorWarning(update);
  update(currentState);

  function destroy(): void {
    unsubscribe();
    el.remove();
  }

  return { update, destroy };
}
