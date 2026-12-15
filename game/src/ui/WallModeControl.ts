import { iconSvg } from './icons';
import { settings, saveSettings, type WallMode } from '../core/settings';

/**
 * Walls Up / Cutaway / Walls Down (cutaway v2, P6): a small three-segment
 * capsule in the right margin above the time cluster, beside the storey
 * picker's foot. Its own control, not a segment of FloorControl: that one hides in a
 * single-storey building and folds away, and the walls are wanted in a
 * cottage as much as in a keep (R19).
 *
 * It holds the PREFERENCE (settings.wallMode). What the walls actually do is
 * the tier's: a conversation's cinematic shots use the cutaway whatever is
 * chosen here, and the roof view has no walls to choose for — the capsule is
 * disabled there, never firing a change. `U` cycles it (the tier's key).
 */
const MODES: { mode: WallMode; icon: string; title: string }[] = [
  { mode: 'up', icon: 'walls-up', title: 'Walls up' },
  { mode: 'cutaway', icon: 'walls-cut', title: 'Cutaway: the walls in the way open' },
  { mode: 'down', icon: 'walls-down', title: 'Walls down' },
];

export class WallModeControl {
  private readonly root: HTMLElement;
  private readonly buttons = new Map<WallMode, HTMLButtonElement>();
  private listeners: ((mode: WallMode) => void)[] = [];
  private disabled = false;
  private why = '';
  private held = false;

  constructor(parent: HTMLElement) {
    this.root = document.createElement('div');
    this.root.className = 'wall-mode fo-cap';
    this.root.style.display = 'none';
    this.root.setAttribute('role', 'group');
    this.root.setAttribute('aria-label', 'Walls');
    for (const m of MODES) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'fo-copt';
      b.innerHTML = `<span class="fo-ico">${iconSvg(m.icon)}</span>`;
      b.title = `${m.title} (U)`;
      b.setAttribute('aria-label', m.title);
      b.addEventListener('click', () => this.choose(m.mode));
      this.root.appendChild(b);
      this.buttons.set(m.mode, b);
    }
    parent.appendChild(this.root);
    // BESIDE THE FLOORS' FOOT, never under it (fix P5/6, F3): lifting the
    // storey picker a row put its foot over the parley chip, the dressing
    // pill and the talk panel. So the floors keep their place and this sits
    // to the left of whichever of them is showing (capsule or folded tab),
    // at the margin when neither is. Measured, since the floors' width is
    // their labels'; in #ui's own (zoomed) units, as `right` is.
    const floors = [...parent.querySelectorAll<HTMLElement>(':scope > .floor-control, :scope > .floor-tab')];
    const place = (): void => {
      const w = Math.max(0, ...floors.map((f) => f.offsetWidth));
      this.root.style.setProperty('--wm-beside', w > 0 ? `${w + 8}px` : '0px');
    };
    if (floors.length > 0 && typeof ResizeObserver !== 'undefined') {
      const ro = new ResizeObserver(place);
      for (const f of floors) ro.observe(f);
    }
  }

  /** Store a choice and tell the tier (no-op while disabled, or unchanged). */
  choose(mode: WallMode): void {
    if (this.disabled || mode === settings.current.wallMode) return;
    saveSettings({ wallMode: mode });
    this.paint();
    for (const cb of this.listeners) cb(mode);
  }

  /** The next mode round (the `U` key; nothing where the capsule is hidden). */
  cycle(): void {
    if (this.root.style.display === 'none') return;
    const i = MODES.findIndex((m) => m.mode === settings.current.wallMode);
    this.choose(MODES[(i + 1) % MODES.length].mode);
  }

  /** Shown in a building; hidden out of doors (a camp, an open-air scene). */
  show(on: boolean): void {
    this.root.style.display = on ? '' : 'none';
    document.body.classList.toggle('wall-mode-on', on);
    this.paint();
  }

  /** Greyed, no change fires: the roof view, a landmark seen whole from
   *  outside (`why` says which, on every segment's tooltip). */
  setDisabled(off: boolean, why = ''): void {
    this.disabled = off;
    this.why = why;
    this.paint();
  }

  /** A conversation's cinematic view holds the cutaway: the choice still
   *  stands (and can change) but waits for the talk to end. */
  setHeld(held: boolean): void {
    this.held = held;
    this.root.classList.toggle('held', held);
    this.paint();
  }

  onChange(cb: (mode: WallMode) => void): void {
    this.listeners.push(cb);
  }

  reset(): void {
    this.listeners = [];
    this.disabled = false;
    this.why = '';
    this.setHeld(false);
    this.show(false);
  }

  private paint(): void {
    // The state goes on each segment's own title: the tooltip layer reads the
    // nearest titled element, and the segments fill the capsule (F10).
    const note = this.disabled
      ? this.why || 'No walls to set here'
      : this.held ? 'the conversation camera keeps the cutaway until the talk ends' : '';
    for (const m of MODES) {
      const b = this.buttons.get(m.mode);
      if (!b) continue;
      const on = m.mode === settings.current.wallMode;
      b.classList.toggle('on', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      b.disabled = this.disabled;
      b.title = this.disabled ? note : note ? `${m.title} (U): ${note}` : `${m.title} (U)`;
      delete b.dataset.sovTip;
    }
  }
}
