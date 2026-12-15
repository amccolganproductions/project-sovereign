/**
 * Opt every text field out of the browser's writing assistants (Edge's
 * Copilot/Compose pop-up on typing, Microsoft Editor, spellcheck squiggles,
 * Grammarly-style extensions). User, 2026-11-03: Edge's Copilot popped up
 * while typing in the game, and it would do so on every machine the game is
 * played on — so the page opts out, rather than asking each player to change
 * a browser setting.
 *
 * `index.html` sets the attributes on <html> (they inherit), and this stamps
 * each input/textarea/contenteditable directly as it appears, because a field
 * may set its own value and an explicit attribute wins over an inherited one.
 */
const OPT_OUT: Record<string, string> = {
  writingsuggestions: 'false',
  spellcheck: 'false',
  'data-gramm': 'false',
  'data-gramm_editor': 'false',
  'data-enable-grammarly': 'false',
};

const FIELD = 'input, textarea, [contenteditable]';

function stamp(el: Element): void {
  for (const [k, v] of Object.entries(OPT_OUT)) {
    if (el.getAttribute(k) !== v) el.setAttribute(k, v);
  }
}

function stampTree(node: Node): void {
  if (!(node instanceof Element)) return;
  if (node.matches(FIELD)) stamp(node);
  node.querySelectorAll(FIELD).forEach(stamp);
}

export function installNoWritingAssist(root: HTMLElement = document.documentElement): void {
  for (const [k, v] of Object.entries(OPT_OUT)) root.setAttribute(k, v);
  stampTree(root);
  new MutationObserver((records) => {
    for (const r of records) r.addedNodes.forEach(stampTree);
  }).observe(root, { childList: true, subtree: true });
}
