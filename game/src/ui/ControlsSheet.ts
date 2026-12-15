/**
 * THE CONTROLS PAGE — every key the game answers to, in one place.
 *
 * Two doors to the same leaf: a third tab in Settings (ui/menu/SettingsScreen)
 * and F1 or ? in play (this sheet, a folio card over the scene). The list is
 * written once, below, and both render it through `renderControls`.
 *
 * Every line names a binding that is actually wired — CameraRig (pan, turn,
 * zoom, Home), HUDBar (the panel letters, Space, V, Alt+C), CalendarSheet (H), OverworldTier
 * (1-4 map modes), InteriorTier (PageUp/PageDown, 1-9, 0), the tiers'
 * Backspace, DialoguePanel (Enter, Shift+Enter, Escape). Add a key there, add
 * its line here.
 */
import { iconSvg } from './icons';

const foIcon = (name: string, cls = ''): string =>
  `<span class="fo-ico${cls ? ` ${cls}` : ''}" aria-hidden="true">${iconSvg(name)}</span>`;

/** The folio's ornamental rule: hairline, lozenge, hairline. */
function foDivider(extra = ''): HTMLElement {
  const d = document.createElement('div');
  d.className = 'fo-div' + (extra ? ` ${extra}` : '');
  d.setAttribute('aria-hidden', 'true');
  d.innerHTML = foIcon('lozenge');
  return d;
}

/** The frame's two top corners, as the parley wears them. */
function foCorners(): string {
  return `<span class="fo-corner fo-corner-l" aria-hidden="true">${iconSvg('flourish')}</span>`
    + `<span class="fo-corner fo-corner-r" aria-hidden="true">${iconSvg('flourish')}</span>`;
}

interface KeyLine {
  /** A little notation: ' | ' between alternatives ("or"), a space between
   *  caps pressed apart, '+' inside a chord, '…' for a run. */
  keys: string;
  what: string;
}

interface KeySection {
  title: string;
  icon: string;
  lines: KeyLine[];
}

export const CONTROL_SECTIONS: KeySection[] = [
  {
    title: 'The camera',
    icon: 'gaze',
    lines: [
      { keys: 'W A S D | Arrows', what: 'Pan the view' },
      { keys: 'Q | E', what: 'Turn the view left or right' },
      { keys: 'Right-drag', what: 'Turn the view about its centre' },
      { keys: 'Left-drag', what: 'Pan the view' },
      { keys: 'Wheel', what: 'Draw near or stand back' },
      { keys: 'Home', what: 'Return the view to its rest' },
      { keys: 'Alt+C', what: 'Cinematic view, where one is offered' },
      { keys: 'Z', what: 'Hold, in a town: its shops and halls named over their roofs' },
    ],
  },
  {
    title: 'The world',
    icon: 'map',
    lines: [
      { keys: 'Right-click', what: 'Walk there, or open what a place or soul offers' },
      { keys: 'Middle-click', what: 'The gesture wheel' },
      { keys: 'Tab', what: 'Open or close the Map Overlay without leaving your place' },
      { keys: 'Backspace', what: 'Leave the talk; pressed again, step out a tier' },
      { keys: 'Esc', what: 'Close the open sheet; otherwise the pause menu' },
    ],
  },
  {
    title: 'The margins',
    icon: 'journal',
    lines: [
      { keys: 'C', what: 'Your own dossier' },
      { keys: 'F', what: 'My House' },
      { keys: 'T', what: 'The Court' },
      { keys: 'K', what: 'People I Know' },
      { keys: 'R', what: 'Realms & Rulers (the heralds’ roll)' },
      { keys: 'N', what: 'The Council (seats, errands abroad, envoys)' },
      { keys: 'G', what: 'The Economy book' },
      { keys: 'O', what: 'The Towns book — your county’s towns and their reeves’ accounts' },
      { keys: 'X', what: 'The Military book' },
      { keys: 'P', what: 'The Intrigue Book — your schemes, and those you know of' },
      { keys: 'B', what: 'Before You — every matter that waits on your word' },
      { keys: 'L', what: 'Deeds — every deed you know of' },
      { keys: 'J', what: 'Journal' },
      { keys: 'M', what: 'Deeds — court & cases in hand' },
      { keys: 'I', what: 'Satchel' },
      { keys: 'H', what: 'The calendar (or click the date)' },
      { keys: 'F1 | ?', what: 'The Royal Codex & controls' },
      { keys: 'F3', what: 'The performance readout' },
    ],
  },
  {
    title: 'The atlas',
    icon: 'map-key',
    lines: [
      { keys: '1', what: 'Terrain' },
      { keys: '2', what: 'Kingdoms' },
      { keys: '3', what: 'Duchies' },
      { keys: '4', what: 'Counties' },
      // OverworldTier binds 1-6; this sheet had stopped at 4 (found 11-21).
      { keys: '5', what: 'Economy (how fed each county is)' },
      { keys: '6', what: 'Faith' },
      { keys: '7', what: 'War (reported sightings)' },
      { keys: 'Click', what: 'Terrain: into the county · a realm map: its ruler' },
    ],
  },
  {
    title: 'Storeys',
    icon: 'floor-up',
    lines: [
      { keys: 'PgUp | PgDn', what: 'Up or down a storey' },
      { keys: '1 … 9', what: 'Show that floor, counted from the ground' },
      { keys: '0', what: 'The deepest cellar' },
      { keys: 'U', what: 'The walls: up, cut away, or down' },
    ],
  },
  {
    title: 'Time',
    icon: 'wait',
    lines: [
      { keys: 'Space', what: 'Let one minute pass (never mid-parley)' },
      { keys: 'V', what: 'Sneak, or stand tall again' },
    ],
  },
  {
    title: 'The parley',
    icon: 'quill',
    lines: [
      { keys: 'Enter', what: 'Send your words' },
      { keys: 'Shift+Enter', what: 'A new line in the pen' },
      { keys: 'Esc', what: 'Fold the open drawer, or set aside what is armed' },
      { keys: 'Alt+C', what: 'The conversation camera' },
    ],
  },
];

/** The list as DOM: section heads, then caps and words. Used by both doors. */
export function renderControls(): HTMLElement {
  const wrap = document.createElement('div');
  wrap.className = 'cm-keys';
  for (const sec of CONTROL_SECTIONS) {
    const s = document.createElement('section');
    s.className = 'cm-keys-sec';
    const h = document.createElement('h3');
    h.className = 'cm-keys-head';
    h.innerHTML = foIcon(sec.icon);
    const ht = document.createElement('span');
    ht.textContent = sec.title;
    h.appendChild(ht);
    s.appendChild(h);
    for (const line of sec.lines) {
      const row = document.createElement('div');
      row.className = 'cm-keys-row';
      const caps = document.createElement('span');
      caps.className = 'cm-keys-caps';
      const text = (cls: string, t: string): void => {
        const e = document.createElement('span');
        e.className = cls;
        e.textContent = t;
        caps.appendChild(e);
      };
      line.keys.split(' | ').forEach((alt, i) => {
        if (i > 0) text('cm-keys-or', 'or');
        for (const group of alt.split(' ')) {
          if (group === '…') {
            text('cm-keys-or', '…');
            continue;
          }
          group.split('+').forEach((k, j) => {
            if (j > 0) text('cm-keys-plus', '+');
            const kbd = document.createElement('kbd');
            kbd.className = 'cm-kbd';
            kbd.textContent = k;
            caps.appendChild(kbd);
          });
        }
      });
      const what = document.createElement('span');
      what.className = 'cm-keys-what';
      what.textContent = line.what;
      row.append(caps, what);
      s.appendChild(row);
    }
    wrap.appendChild(s);
  }
  return wrap;
}

/** F1 / ? in play: the same page as a folio sheet over the scene. */
export class ControlsSheet {
  private veil: HTMLElement | null = null;

  constructor(private readonly parent: HTMLElement) {
    window.addEventListener(
      'keydown',
      (e) => {
        const open = this.isOpen;
        if (open && e.key === 'Escape') {
          e.preventDefault();
          e.stopImmediatePropagation();
          this.close();
          return;
        }
        if (document.body.classList.contains('menu-open')) return;
        const t = e.target as HTMLElement | null;
        const typing = !!t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable);
        // F1 is not a typed character, so it works from a text box too; '?' is.
        const isHelp = e.key === 'F1' || (e.key === '?' && !typing);
        if (isHelp && !e.ctrlKey && !e.altKey && !e.metaKey) {
          e.preventDefault();
          e.stopImmediatePropagation();
          this.toggle();
          return;
        }
        // While the sheet is up it owns the keyboard: nothing fires beneath it.
        if (open && !typing) {
          e.stopImmediatePropagation();
        }
      },
      true,
    );
  }

  /** Built fresh on each open and removed on close, so the help text never
   *  sits hidden in the DOM beside the real controls it names. */
  private build(): HTMLElement {
    const veil = document.createElement('div');
    veil.className = 'cm-keys-veil';
    const sheet = document.createElement('div');
    sheet.className = 'cm-keys-sheet fo-frame';
    sheet.setAttribute('role', 'dialog');
    sheet.setAttribute('aria-label', 'Controls');
    sheet.innerHTML =
      foCorners() +
      `<button class="cm-keys-close" type="button" title="Close (Esc)" aria-label="Close">✕</button>` +
      '<header class="cm-keys-title"><div class="fo-kicker">Controls</div></header>';
    const head = sheet.querySelector('.cm-keys-title') as HTMLElement;
    head.appendChild(foDivider());
    const sub = document.createElement('div');
    sub.className = 'fo-sub';
    sub.textContent = 'Every key the game answers to';
    head.appendChild(sub);
    const body = document.createElement('div');
    body.className = 'cm-keys-body';
    body.appendChild(renderControls());
    sheet.appendChild(body);
    veil.appendChild(sheet);

    (sheet.querySelector('.cm-keys-close') as HTMLElement).addEventListener('click', () => this.close());
    veil.addEventListener('pointerdown', (e) => {
      if (e.target === veil) this.close();
    });
    return veil;
  }

  get isOpen(): boolean {
    return this.veil !== null;
  }

  toggle(): void {
    if (this.isOpen) this.close();
    else this.open();
  }

  open(): void {
    if (this.veil) return;
    this.veil = this.build();
    this.parent.appendChild(this.veil);
    document.body.classList.add('controls-open');
  }

  close(): void {
    this.veil?.remove();
    this.veil = null;
    document.body.classList.remove('controls-open');
  }
}
