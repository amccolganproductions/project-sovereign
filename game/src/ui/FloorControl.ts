import { iconSvg } from './icons';

/**
 * The storey switcher for the interior tier: a vertical capsule in the right
 * margin above the time cluster, a step-up arrow at its head and a step-down
 * arrow at its foot. Hotkeys PageUp/PageDown/1-9 stay wired by the tier; the
 * arrows here walk the same list. A fold button at the foot tucks the whole
 * capsule away into a small tab at the margin naming the floor you are on; the tab unfolds
 * it. Open or folded is remembered per browser (a convenience only, so every
 * storage touch is guarded). The keys work either way — they live in the tier.
 */
const FOLD_KEY = 'sovereign.floorsFolded';

function readFolded(): boolean {
  try {
    return localStorage.getItem(FOLD_KEY) === 'folded';
  } catch {
    return false;
  }
}

function writeFolded(folded: boolean): void {
  try {
    localStorage.setItem(FOLD_KEY, folded ? 'folded' : 'open');
  } catch {
    /* a denied storage just means the fold is not remembered */
  }
}


export interface FloorItem {
  key: string;
  label: string;
}

export class FloorControl {
  private readonly root: HTMLElement;
  private readonly buttons = new Map<string, HTMLButtonElement>();
  private listeners: ((key: string) => void)[] = [];
  private current: string | null = null;
  private items: FloorItem[] = [];
  /** The folded form: one small tab, the current floor and a chevron. */
  private readonly tab: HTMLButtonElement;
  private folded = readFolded();
  private shown = false;

  constructor(parent: HTMLElement) {
    this.root = document.createElement('div');
    this.root.className = 'floor-control fo-cap fo-cap-v';
    this.root.style.display = 'none';
    parent.appendChild(this.root);
    this.tab = document.createElement('button');
    this.tab.type = 'button';
    this.tab.className = 'floor-tab fo-pill';
    this.tab.title = 'Unfold the floors';
    this.tab.style.display = 'none';
    this.tab.addEventListener('click', () => this.setFolded(false));
    parent.appendChild(this.tab);
  }

  private setFolded(folded: boolean): void {
    this.folded = folded;
    writeFolded(folded);
    this.refresh();
  }

  /** Capsule or tab, whichever the fold says (neither when no floors are on). */
  private refresh(): void {
    this.root.style.display = this.shown && !this.folded ? '' : 'none';
    this.tab.style.display = this.shown && this.folded ? '' : 'none';
    const cur = this.items.find((it) => it.key === this.current);
    this.tab.innerHTML =
      `<span class="floor-tab-label"></span><span class="fo-ico">${iconSvg('chevron-left')}</span>`;
    (this.tab.firstElementChild as HTMLElement).textContent = cur ? (/^[0-9]+$/.test(cur.label) ? `Floor ${cur.label}` : cur.label) : 'Floors';
  }

  show(items: FloorItem[]): void {
    this.root.replaceChildren();
    this.buttons.clear();
    this.items = items;
    // Items arrive top storey first (roof … cellar), so "up" is the previous
    // item in the list and "down" the next.
    const arrow = (icon: string, title: string, dir: -1 | 1): HTMLButtonElement => {
      const b = document.createElement('button');
      b.className = 'floor-step fo-copt';
      b.innerHTML = `<span class="fo-ico">${iconSvg(icon)}</span>`;
      b.title = title;
      b.addEventListener('click', () => {
        const i = this.items.findIndex((it) => it.key === this.current);
        const next = this.items[i + dir];
        if (next) this.set(next.key);
      });
      return b;
    };
    this.root.appendChild(arrow('floor-up', 'The storey above (PageUp)', -1));
    for (const item of items) {
      const b = document.createElement('button');
      b.className = 'floor-chip fo-copt';
      b.textContent = item.label;
      b.addEventListener('click', () => this.set(item.key));
      this.root.appendChild(b);
      this.buttons.set(item.key, b);
    }
    this.root.appendChild(arrow('floor-down', 'The storey below (PageDown)', 1));
    const fold = document.createElement('button');
    fold.className = 'floor-fold fo-copt';
    fold.type = 'button';
    fold.title = 'Fold the floors away';
    fold.setAttribute('aria-label', 'Fold the floors away');
    fold.innerHTML = `<span class="fo-ico">${iconSvg('chevron-right')}</span>`;
    fold.addEventListener('click', () => this.setFolded(true));
    this.root.appendChild(fold);
    this.shown = true;
    this.applyActive();
  }

  set(key: string): void {
    this.current = key;
    this.applyActive();
    for (const cb of this.listeners) cb(key);
  }

  setActive(key: string): void {
    this.current = key;
    this.applyActive();
  }

  onChange(cb: (key: string) => void): void {
    this.listeners.push(cb);
  }

  reset(): void {
    this.shown = false;
    this.root.style.display = 'none';
    this.tab.style.display = 'none';
    this.root.replaceChildren();
    this.buttons.clear();
    this.items = [];
    this.listeners = [];
    this.current = null;
  }

  private applyActive(): void {
    for (const [key, b] of this.buttons) {
      b.classList.toggle('active', key === this.current);
    }
    this.refresh();
  }
}
