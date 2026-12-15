/**
 * The painters.
 *
 * Portraits are painted in BATCHES, and only when the GPU is free — which in
 * practice means while the lord sleeps. The two models cannot share the card, so
 * a drain kills the dialogue model, paints, and brings it back: for a minute or
 * two the world genuinely cannot speak. That is not a thing to hide behind a
 * spinner, so we say it plainly and show the work being done.
 *
 * Nothing here fires on a night where the player met nobody: the queue is empty,
 * the backend takes no turn, and `painting` is never true.
 */
import type { BackendAPI } from '../net/BackendAPI';

let overlay: HTMLElement | null = null;
let watching = false;

function ensureOverlay(): HTMLElement {
  if (overlay) return overlay;
  const root = document.createElement('div');
  root.className = 'painters-veil';
  root.innerHTML = `
    <div class="painters-box">
      <div class="painters-title">The night passes</div>
      <div class="painters-note">The painters are at work.</div>
      <div class="painters-bar"><div class="painters-fill"></div></div>
      <div class="painters-count"></div>
    </div>`;
  // Inside #ui, which carries the UI-scale zoom: appended to <body> it stayed a
  // tiny fixed-size card at 5120x2160 (bug inbox 2026-10-20). PagePicker and
  // the dossier mount the same way.
  (document.getElementById('ui') ?? document.body).appendChild(root);
  overlay = root;
  return root;
}

function draw(done: number, total: number): void {
  const root = ensureOverlay();
  root.style.display = 'flex';
  const pct = total > 0 ? Math.round((done / total) * 100) : 0;
  (root.querySelector('.painters-fill') as HTMLElement).style.width = `${pct}%`;
  (root.querySelector('.painters-count') as HTMLElement).textContent =
    total > 0 ? `${done} of ${total}` : '';
}

function hide(): void {
  if (overlay) overlay.style.display = 'none';
}

/**
 * Called after any action that might have handed the GPU to the painters (a
 * sleep, a long wait). Cheap: one request, and it does nothing unless a drain is
 * actually running.
 *
 * While the drain runs the backend answers 503 to game routes — but NOT to
 * /api/portraits, which is exempted precisely so this poll survives the very
 * maintenance it is reporting on.
 */
export async function watchPainters(api: BackendAPI): Promise<void> {
  if (watching) return;
  try {
    const s = await api.portraitsStatus();
    if (!s.painting) return;
  } catch {
    return; // backend not answering — not our problem to report
  }

  watching = true;
  draw(0, 0);
  try {
    // Tolerant polling: the backend is mid-model-swap, so a few failed requests
    // are expected and mean nothing. Only sustained silence gives up.
    let misses = 0;
    for (;;) {
      await new Promise((r) => setTimeout(r, 1500));
      try {
        const s = await api.portraitsStatus();
        misses = 0;
        draw(s.done, s.total);
        if (!s.painting) break;
      } catch {
        if (++misses > 40) break; // ~60s of silence
      }
    }
  } finally {
    watching = false;
    hide();
    // Faces have appeared and the dialogue model is back: let the HUD redraw,
    // and tell every avatar on screen (the parley rail's mini-dossiers) to
    // shed its letter-disc fallback and try the walls again.
    window.dispatchEvent(new CustomEvent('sovereign:tick'));
    window.dispatchEvent(new CustomEvent('sovereign:portraits-changed'));
  }
}
