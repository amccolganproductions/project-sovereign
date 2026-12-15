import type {
  BackendAPI,
  GarmentCard,
  WardrobePlace,
  WardrobeView,
  WardrobeNote,
  WardrobeHair,
} from '../net/BackendAPI';
import { iconSvg } from './icons';
import { garmentSvg } from './garmentShapes';
import { zFloat, type ZHandle } from './zorder';
import { peopleOn } from '../render/people/host';

/**
 * THE WARDROBE (clothes-values phase 2; docs/clothes_values_plan.md surface
 * A, and surface C's "Dress" over a parley). The folio's own look — its gilt
 * frame, Cormorant SC heading, leather ground and right-edge dock — reused
 * from theme.css's `.folio` rules, never a new style.
 *
 *   Dress | Pack for the road        (Pack is phase 3: disabled, "soon")
 *   On you now: one row per place     the owned list for the chosen place
 *   As others will see you            (POST /api/wardrobe/preview, notes)
 *   Undress · Dress again · Put these on
 *
 * CHAMBER mode fires the deeds at once (the /api/wardrobe endpoints). PARLEY
 * mode lists only what is within reach and "Put these on" ARMS the dress
 * chip instead — the deed rides the next line like any other (the folio's
 * Do drawer holds Undress and Dress again as tiles of their own there).
 */

type Mode = 'chamber' | 'parley';
/** The hair row's place key (no garment slot is named so). */
const HAIR_KEY = '__hair';

/** A slot that holds another slot's garments (db/outfit_catalogue.SLOT_ACCEPTS): the second
 *  ring is a ring. A card always names its own slot ("ring"); either ring slot may wear it. */
const SLOT_ACCEPTS: Record<string, string> = { ring_2: 'ring' };

/** The slots a card of `slot` may be worn in: its own first, then those that accept it. */
function slotsFor(slot: string): string[] {
  return [slot, ...Object.keys(SLOT_ACCEPTS).filter((s) => SLOT_ACCEPTS[s] === slot)];
}
type Tab = 'dress' | 'pack';

/**
 * UI COPY — orchestrator owns wording. The client-side labels of phase 3
 * (surface B, the Pack tab, and surface D, ui/ChestPanel): the approved
 * mockup's words where it had them, neutral placeholders otherwise. The
 * lines that carry names (the roll's title and note, the chest's title,
 * warning and watchers, the known-anywhere tags) come from the server
 * (db/dressing.phase3_copy).
 */
export const WARDROBE_COPY = {
  inTheChest: 'In the chest',
  chestEmpty: 'Nothing left in the chest here.',
  rollEmpty: 'Nothing packed yet.',
  pack: (name: string) => `Pack the ${name}`,
  unpack: (name: string) => `Unpack the ${name}`,
  done: 'Done',
  packFailed: 'It stays where it is.',
  take: 'Take',
  closeLid: 'Close the lid',
  chestFoot: 'What you take is yours to carry, wear, or plant.',
  chestOpening: 'Opening the chest…',
  chestWontOpen: 'The chest will not open here.',
  chestNothing: 'Nothing in it.',
} as const;

interface OpenOpts {
  mode: Mode;
  /** Chamber: the narration of a deed done ("You change your clothes."). */
  onNarration?: (text: string) => void;
  /** Parley: the chosen change, to arm as the `dress` chip. */
  onArm?: (worn: Record<string, string | null>, label: string) => void;
  /** Dock on the left (the parley's own side, when it is docked there). */
  left?: boolean;
}

/** The singleton: one wardrobe, whoever opens it. */
let instance: WardrobePanel | null = null;
export function wardrobePanel(): WardrobePanel {
  instance ??= new WardrobePanel();
  return instance;
}

/** The talk closed: a wardrobe opened over it goes with it (never made
 *  just to be closed). */
export function closeParleyWardrobe(): void {
  if (instance?.isOpen && instance.mode === 'parley') instance.close();
}

// ---------------------------------------------------------------------------
// THE DRESSING CUE (bugs 20261115-000244 and -000348, 2026-11-15). A change of
// clothes is done on the server at once, but the lord's 3D body is RE-BAKED
// (a new garment is a new body: seconds to a minute), and until it lands he
// stands in the old clothes. The player read that as "nothing happened". So a
// deed that changed what he wears starts a watch on his own body's bake
// (GET /api/body/status), and while it is pending a calm "Dressing…" shows:
// on the wardrobe when it is open, else as a small pill where it docks. A
// second change before the first lands restarts the watch (the newest key is
// the one waited for); a change that needs no bake (worn before, a dye only,
// the 3D people off or the bake service off) shows nothing at all. When the
// bake lands `sovereign:body-ready` asks the tier to re-read the room, so the
// new body is fetched now rather than at the next refresh.
// ---------------------------------------------------------------------------

const DRESS_POLL_MS = 2000;
/** Past this the cue gives up quietly (a dead worker must not leave it up). */
const DRESS_GIVE_UP_MS = 4 * 60_000;
/** After the server says ready: the room re-read and the body's download. */
const DRESS_LAND_MS = 1500;
let dressSeq = 0;
let dressPending = false;
let dressPill: HTMLElement | null = null;
const DRESSING_TEXT = 'Dressing…';

function syncDressingCue(): void {
  instance?.showDressing(dressPending);
  if (!dressPill) {
    if (!dressPending) return;
    const parent = document.getElementById('ui') ?? document.body;
    dressPill = el('div', 'wd-dressing-pill');
    dressPill.setAttribute('role', 'status');
    dressPill.setAttribute('aria-live', 'polite');
    dressPill.innerHTML = `<span class="wd-dressing-ico" aria-hidden="true">${iconSvg('wait')}</span><span>${DRESSING_TEXT}</span>`;
    parent.appendChild(dressPill);
  }
  dressPill.style.display = dressPending && !instance?.isOpen ? '' : 'none';
}

const pause = (ms: number): Promise<void> => new Promise((r) => window.setTimeout(r, ms));

/** A deed changed what the player wears: watch his body's re-bake. */
export function watchDressing(api: BackendAPI): void {
  const seq = ++dressSeq;
  if (!peopleOn()) {
    dressPending = false;
    syncDressingCue();
    return;
  }
  void (async () => {
    const until = Date.now() + DRESS_GIVE_UP_MS;
    const stale = (): boolean => seq !== dressSeq;
    // Asked each time, never cached: a succession or another save is another lord.
    let pid: string;
    try {
      pid = (await api.playerHud()).player.id;
    } catch {
      return; // no HUD, no cue: the clothes still change
    }
    while (!stale() && Date.now() < until) {
      let b: { key: string; ready: boolean } | null | undefined;
      try {
        b = (await api.bodyStatus([pid])).bodies[pid];
      } catch {
        b = undefined; // the backend napping: ask again
      }
      if (stale()) return;
      if (b === null) break; // no body will come: nothing to wait on
      if (b?.ready) {
        const waited = dressPending;
        window.dispatchEvent(new CustomEvent('sovereign:body-ready', { detail: { cid: pid, key: b.key } }));
        if (waited) await pause(DRESS_LAND_MS);
        break;
      }
      if (b && !dressPending) {
        dressPending = true;
        syncDressingCue();
      }
      await pause(DRESS_POLL_MS);
    }
    if (stale()) return;
    dressPending = false;
    syncDressingCue();
  })();
}

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K, cls?: string, text?: string,
): HTMLElementTagNameMap[K] {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

export class WardrobePanel {
  readonly root: HTMLElement;
  private readonly sub: HTMLElement;
  private readonly placesCol: HTMLElement;
  private readonly owned: HTMLElement;
  private readonly seeText: HTMLElement;
  private readonly seeNotes: HTMLElement;
  private readonly undressBtn: HTMLButtonElement;
  private readonly redressBtn: HTMLButtonElement;
  private readonly putOnBtn: HTMLButtonElement;
  private readonly status: HTMLElement;
  private readonly dressTab: HTMLButtonElement;
  private readonly packTab: HTMLButtonElement;
  private readonly body: HTMLElement;
  private readonly see: HTMLElement;
  private readonly foot: HTMLElement;
  private readonly packBox: HTMLElement;
  private readonly packChest: HTMLElement;
  private readonly packRoll: HTMLElement;
  private readonly packFoot: HTMLElement;
  private tab: Tab = 'dress';
  private readonly z: ZHandle;
  private api: BackendAPI | null = null;
  private opts: OpenOpts = { mode: 'chamber' };
  private view: WardrobeView | null = null;
  /** The set being chosen: slot -> item id (absent = nothing there). */
  private chosen: Record<string, string> = {};
  private activePlace: string | null = null;
  private previewSeq = 0;
  private previewTimer: number | null = null;
  private busy = false;

  constructor(parent: HTMLElement = document.getElementById('ui') ?? document.body) {
    this.root = el('div', 'folio wardrobe-panel');
    this.root.style.display = 'none';
    this.root.setAttribute('role', 'dialog');
    this.root.setAttribute('aria-label', 'Wardrobe');
    this.root.innerHTML = `
      <span class="folio-corner folio-corner-l" aria-hidden="true">${iconSvg('flourish')}</span>
      <span class="folio-corner folio-corner-r" aria-hidden="true">${iconSvg('flourish')}</span>
      <div class="dlg-header">
        <span class="dlg-actions">
          <button class="dlg-btn wd-close" type="button" style="margin-left:auto"
                  title="Close the wardrobe (Esc)" aria-label="Close the wardrobe">Close</button>
        </span>
        <div class="dlg-kicker">Wardrobe</div>
        <div class="dlg-divider" aria-hidden="true"><span class="dlg-rule"></span><span class="dlg-divider-glyph">${iconSvg('lozenge')}</span><span class="dlg-rule"></span></div>
        <div class="dlg-sub wd-sub"></div>
      </div>
      <div class="wd-switch" role="tablist" aria-label="Wardrobe mode">
        <button type="button" class="wd-switch-on wd-tab-dress" role="tab" aria-selected="true">Dress</button>
        <button type="button" class="wd-tab-pack" role="tab" aria-selected="false" disabled>Pack for the road</button>
      </div>
      <div class="wd-body">
        <div class="wd-places"></div>
        <div class="wd-owned"></div>
      </div>
      <div class="wd-pack" style="display:none">
        <div class="wd-pack-col wd-pack-chest"></div>
        <div class="wd-pack-col wd-pack-roll"></div>
      </div>
      <div class="wd-see">
        <span class="wd-see-head">As others will see you</span>
        <span class="wd-see-text"></span>
        <span class="wd-notes"></span>
      </div>
      <div class="wd-status" aria-live="polite"></div>
      <div class="wd-dressing" role="status" aria-live="polite" style="display:none"><span class="wd-dressing-ico" aria-hidden="true">${iconSvg('wait')}</span><span>${DRESSING_TEXT}</span></div>
      <div class="wd-foot">
        <button type="button" class="wd-btn wd-undress">Undress</button>
        <button type="button" class="wd-btn wd-redress">Dress again</button>
        <button type="button" class="wd-put-on">Put these on</button>
      </div>
      <div class="wd-foot wd-pack-foot" style="display:none">
        <button type="button" class="wd-put-on wd-pack-done">${WARDROBE_COPY.done}</button>
      </div>`;
    parent.appendChild(this.root);
    const q = <T extends HTMLElement>(s: string): T => this.root.querySelector(s) as T;
    this.sub = q('.wd-sub');
    this.placesCol = q('.wd-places');
    this.owned = q('.wd-owned');
    this.seeText = q('.wd-see-text');
    this.seeNotes = q('.wd-notes');
    this.status = q('.wd-status');
    this.undressBtn = q('.wd-undress');
    this.redressBtn = q('.wd-redress');
    this.putOnBtn = q('.wd-foot:not(.wd-pack-foot) .wd-put-on');
    this.dressTab = q('.wd-tab-dress');
    this.packTab = q('.wd-tab-pack');
    this.body = q('.wd-body');
    this.see = q('.wd-see');
    this.foot = q('.wd-foot:not(.wd-pack-foot)');
    this.packBox = q('.wd-pack');
    this.packChest = q('.wd-pack-chest');
    this.packRoll = q('.wd-pack-roll');
    this.packFoot = q('.wd-pack-foot');
    this.dressTab.addEventListener('click', () => this.setTab('dress'));
    this.packTab.addEventListener('click', () => this.setTab('pack'));
    q<HTMLButtonElement>('.wd-pack-done').addEventListener('click', () => this.close());
    q<HTMLButtonElement>('.wd-close').addEventListener('click', () => this.close());
    this.undressBtn.addEventListener('click', () => this.deed('undress'));
    this.redressBtn.addEventListener('click', () => this.deed('redress'));
    this.putOnBtn.addEventListener('click', () => this.putOn());
    this.root.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        this.close();
      }
    });
    // Esc from anywhere closes the wardrobe first (MenuManager lists it as
    // a transient layer, so the pause menu waits).
    window.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && this.isOpen && !document.body.classList.contains('map-overlay-open')) this.close();
    }, true);
    this.z = zFloat(this.root);
  }

  get isOpen(): boolean {
    return this.root.style.display !== 'none';
  }

  /** The dressing cue's line on the panel (syncDressingCue drives it). */
  showDressing(on: boolean): void {
    const cue = this.root.querySelector<HTMLElement>('.wd-dressing');
    if (cue) cue.style.display = on ? '' : 'none';
  }

  get mode(): Mode {
    return this.opts.mode;
  }

  open(api: BackendAPI, opts: OpenOpts): void {
    this.api = api;
    this.opts = opts;
    this.root.classList.toggle('wd-parley', opts.mode === 'parley');
    this.root.classList.toggle('dock-left', !!opts.left);
    // (on-foot P3.10, G#29) out of his chamber the chest is not at hand: the view says where he is
    // (setView), so the panel claims nothing before it lands
    this.sub.textContent = opts.mode === 'parley'
      ? 'Only what you wear, carry, or can reach here'
      : 'Checking what is at hand…';
    this.undressBtn.style.display = opts.mode === 'parley' ? 'none' : '';
    this.redressBtn.style.display = opts.mode === 'parley' ? 'none' : '';
    this.putOnBtn.title = opts.mode === 'parley'
      ? 'Arm the change: it happens with your next line'
      : 'Change into the chosen set';
    this.root.style.display = '';
    this.z.raise();
    this.setTab('dress');
    this.packTab.disabled = true;
    this.view = null;
    this.status.textContent = '';
    this.placesCol.replaceChildren(el('div', 'wd-col-head', 'On you now'));
    this.owned.replaceChildren(el('div', 'wd-empty', 'Opening the chest…'));
    this.seeText.textContent = '';
    this.seeNotes.replaceChildren();
    syncDressingCue(); // a bake still pending shows here, not as the pill
    void this.load();
  }

  close(): void {
    if (!this.isOpen) return;
    this.root.style.display = 'none';
    if (this.previewTimer !== null) window.clearTimeout(this.previewTimer);
    this.previewTimer = null;
    syncDressingCue(); // a bake still pending moves to the pill
  }

  private async load(): Promise<void> {
    const api = this.api;
    if (!api) return;
    try {
      const v = await api.getWardrobe();
      this.setView(v, true);
    } catch {
      this.owned.replaceChildren(el('div', 'wd-empty', 'The wardrobe will not open here.'));
    }
  }

  private setView(v: WardrobeView, resetChoice: boolean): void {
    this.view = v;
    if (resetChoice) this.chosen = { ...v.worn };
    const places = this.visiblePlaces();
    if (this.activePlace === HAIR_KEY && this.hairShown()) {
      /* the hair row stays chosen */
    } else if (!this.activePlace || !places.some((p) => p.key === this.activePlace)) {
      this.activePlace = (places.find((p) => p.key === 'outer')
        ?? places.find((p) => p.key === 'body') ?? places[0])?.key ?? null;
    }
    this.render();
    this.seeText.textContent = v.sentence;
    this.renderNotes(v.notes);
    // (P3.10, G#29) the chamber only where its chest is (the parley's subtitle is its own)
    if (this.opts.mode !== 'parley') {
      this.sub.textContent = v.pack?.at_chest
        ? 'Your chamber · the chest at hand'
        : 'Only what you wear, carry, or can reach here';
    }
    // PACK FOR THE ROAD (phase 3): open only with a page or valet beside him.
    const page = v.pack?.page ?? null;
    this.packTab.disabled = !page;
    this.packTab.title = page ? '' : (v.pack?.no_page ?? '');
    if (!page && this.tab === 'pack') this.setTab('dress');
    else if (this.tab === 'pack') this.renderPack();
  }

  // --- the Pack tab (clothes-values phase 3, surface B) --------------------

  private setTab(tab: Tab): void {
    if (tab === 'pack' && this.packTab.disabled) return;
    this.tab = tab;
    const pack = tab === 'pack';
    this.dressTab.classList.toggle('wd-switch-on', !pack);
    this.packTab.classList.toggle('wd-switch-on', pack);
    this.dressTab.setAttribute('aria-selected', String(!pack));
    this.packTab.setAttribute('aria-selected', String(pack));
    this.body.style.display = pack ? 'none' : '';
    this.see.style.display = pack ? 'none' : '';
    this.foot.style.display = pack ? 'none' : '';
    this.packBox.style.display = pack ? '' : 'none';
    this.packFoot.style.display = pack ? '' : 'none';
    this.status.textContent = '';
    if (pack) this.renderPack();
  }

  private placeLabel(slot: string): string {
    const p = this.view?.places.find((x) => x.slots.includes(slot));
    if (!p) return slot;
    return p.slots.length > 1 ? (p.slot_labels[slot] ?? p.label) : p.label;
  }

  private packRow(c: GarmentCard, dir: 'in' | 'out', disabled: boolean): HTMLElement {
    const row = el('div', 'wd-pack-row');
    const sil = el('span', 'wd-card-sil');
    sil.innerHTML = garmentSvg({ shape: c.shape, slot: c.slot, hex: c.hex, hex2: c.hex2, size: 30 });
    const words = el('span', 'wd-card-words');
    words.appendChild(el('span', 'wd-card-name', c.name));
    if (c.gloss) words.appendChild(el('span', 'wd-card-gloss', c.gloss));
    words.appendChild(el('span', 'wd-card-detail', this.placeLabel(c.slot)));
    const btn = el('button', 'wd-pack-move', dir === 'in' ? '→' : '←');
    btn.type = 'button';
    btn.disabled = disabled;
    const noun = c.name.toLowerCase();
    btn.setAttribute('aria-label', dir === 'in' ? WARDROBE_COPY.pack(noun) : WARDROBE_COPY.unpack(noun));
    btn.title = btn.getAttribute('aria-label') ?? '';
    btn.addEventListener('click', () => {
      const api = this.api;
      if (!api) return;
      void this.run(() => (dir === 'in' ? api.packWardrobe(c.item_id) : api.unpackWardrobe(c.item_id)));
    });
    if (dir === 'in') row.append(sil, words, btn);
    else row.append(btn, sil, words);
    return row;
  }

  private renderPack(): void {
    const v = this.view;
    const p = v?.pack;
    if (!v || !p) return;
    const byId = new Map(v.items.map((c) => [c.item_id, c] as const));
    const full = p.roll.length >= p.capacity;
    // The chest here.
    const chest = this.packChest;
    chest.replaceChildren(el('div', 'wd-pack-head', WARDROBE_COPY.inTheChest));
    const inChest = p.chest.map((id) => byId.get(id)).filter(Boolean) as GarmentCard[];
    if (!inChest.length) chest.appendChild(el('div', 'wd-empty', WARDROBE_COPY.chestEmpty));
    // (P3.10, G#29) packing FROM the chest only at the chest; the roll is shown wherever he is
    for (const c of inChest) chest.appendChild(this.packRow(c, 'in', full || !p.at_chest));
    // The saddle-roll.
    const roll = this.packRoll;
    const head = el('div', 'wd-pack-roll-head');
    head.append(el('span', 'wd-pack-head', p.roll_title ?? ''),
      el('span', 'wd-owned-count', p.roll_count ?? ''));
    const pips = el('div', 'wd-pips');
    pips.setAttribute('aria-hidden', 'true');
    for (let i = 0; i < p.capacity; i++) {
      pips.appendChild(el('span', 'wd-pip' + (i < p.roll.length ? ' on' : '')));
    }
    roll.replaceChildren(head, pips);
    const inRoll = p.roll.map((id) => byId.get(id)).filter(Boolean) as GarmentCard[];
    if (!inRoll.length) roll.appendChild(el('div', 'wd-empty', WARDROBE_COPY.rollEmpty));
    for (const c of inRoll) roll.appendChild(this.packRow(c, 'out', !p.at_chest));
    if (p.roll_note) roll.appendChild(el('div', 'wd-pack-note', p.roll_note));
  }

  // --- what is shown -------------------------------------------------------

  /** The cards the list may show: in a parley, only what is within reach. */
  private items(): GarmentCard[] {
    const all = this.view?.items ?? [];
    return this.opts.mode === 'parley' ? all.filter((c) => c.selectable) : all;
  }

  /** A place is shown when the player owns (or wears) anything for it. */
  private visiblePlaces(): WardrobePlace[] {
    const v = this.view;
    if (!v) return [];
    const items = this.items();
    return v.places.filter((p) => p.slots.some((s) =>
      !!v.worn[s] || items.some((c) => c.slot === s)));
  }

  private card(id: string | undefined): GarmentCard | undefined {
    return id ? this.view?.items.find((c) => c.item_id === id) : undefined;
  }

  /** The slot `id` is in, among the slots a card of `slot` may be worn in, in `set`. */
  private slotIn(set: Record<string, string>, slot: string, id: string): string | null {
    return slotsFor(slot).find((s) => set[s] === id) ?? null;
  }

  private changed(): Record<string, string | null> {
    const v = this.view;
    const out: Record<string, string | null> = {};
    if (!v) return out;
    const slots = new Set([...Object.keys(v.worn), ...Object.keys(this.chosen)]);
    for (const s of slots) {
      const was = v.worn[s] ?? null;
      const now = this.chosen[s] ?? null;
      if (was !== now) out[s] = now;
    }
    return out;
  }

  private render(): void {
    const v = this.view;
    if (!v) return;
    // ---- the left column: on you now -------------------------------------
    const col = this.placesCol;
    col.replaceChildren(el('div', 'wd-col-head', 'On you now'));
    for (const p of this.visiblePlaces()) {
      const b = el('button', 'wd-place' + (p.key === this.activePlace ? ' active' : ''));
      b.type = 'button';
      const wornCards = p.slots.map((s) => this.card(v.worn[s])).filter(Boolean) as GarmentCard[];
      const first = wornCards[0];
      const sw = el('span', 'wd-sil');
      sw.innerHTML = first
        ? garmentSvg({ shape: first.shape, slot: first.slot, hex: first.hex, hex2: first.hex2 })
        : garmentSvg({ slot: p.slots[0], empty: true });
      const txt = el('span', 'wd-place-text');
      const lab = el('span', 'wd-place-label', p.label);
      const what = el('span', 'wd-place-what');
      if (wornCards.length) {
        what.textContent = wornCards.map((c) => c.noun).join(', ');
      } else {
        what.textContent = p.key === this.activePlace ? 'nothing yet' : 'nothing';
        what.classList.add('wd-nothing');
      }
      const moving = p.slots.some((s) => (v.worn[s] ?? null) !== (this.chosen[s] ?? null));
      if (moving) {
        const m = el('span', 'wd-place-moving', '·');
        m.title = 'You have chosen a change here';
        lab.appendChild(m);
      }
      txt.append(lab, what);
      b.append(sw, txt);
      b.addEventListener('click', () => {
        this.activePlace = p.key;
        this.render();
      });
      col.appendChild(b);
    }
    if (this.hairShown()) col.appendChild(this.hairPlace(v.hair!));

    // ---- the right column: what you own for the place ---------------------
    const place = v.places.find((p) => p.key === this.activePlace);
    const own = this.owned;
    own.replaceChildren();
    if (this.activePlace === HAIR_KEY && this.hairShown()) {
      this.renderHair(v.hair!);
      this.syncButtons();
      return;
    }
    if (!place) {
      own.appendChild(el('div', 'wd-empty', 'You own nothing to wear.'));
      this.syncButtons();
      return;
    }
    const cards = this.items().filter((c) => slotsFor(c.slot).some((s) => place.slots.includes(s)));
    const head = el('div', 'wd-owned-head');
    head.append(el('span', 'wd-owned-title', `${place.label} · yours`),
      el('span', 'wd-owned-count', `${cards.length} ${cards.length === 1 ? 'piece' : 'pieces'}`));
    own.append(head, el('div', 'wd-owned-explain', place.explain));
    const multi = place.slots.length > 1;
    // Each card under ONE sub-slot: the one it is chosen for (a ring chosen as the second ring
    // stands under "Second ring"), else its own.
    const sectionOf = (c: GarmentCard): string => {
      const at = this.slotIn(this.chosen, c.slot, c.item_id);
      return at && place.slots.includes(at) ? at : c.slot;
    };
    const rank = (c: GarmentCard): number =>
      this.slotIn(this.chosen, c.slot, c.item_id) !== null ? 0
      : this.slotIn(this.view?.worn ?? {}, c.slot, c.item_id) !== null ? 1 : 2;
    for (const slot of place.slots) {
      const here = cards.filter((c) => sectionOf(c) === slot)
        .sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }));
      if (multi) {
        if (!here.length) continue;
        own.appendChild(el('div', 'wd-sub-slot', place.slot_labels[slot] ?? slot));
      }
      for (const c of here) own.appendChild(this.cardEl(c, multi));
    }
    // "No <place>": everything in it off.
    const none = el('button', 'wd-card wd-none');
    none.type = 'button';
    const noneOn = place.slots.every((s) => !this.chosen[s]);
    none.classList.toggle('chosen', noneOn);
    const dash = el('span', 'wd-none-mark', '—');
    none.append(dash, el('span', 'wd-none-text', `No ${place.label.toLowerCase()}`));
    none.addEventListener('click', () => {
      for (const s of place.slots) delete this.chosen[s];
      this.choiceChanged();
    });
    own.appendChild(none);
    this.syncButtons();
  }

  // --- the hair (bugs/triaged/20261120-220110-i-would-like-to-be-able-to-change-my-hai) ---------
  // Any style his hair's LENGTH allows, worn at once from the chamber (never armed in a talk: it
  // is no garment). Its length is the barber's to cut; it grows back by itself.

  private hairShown(): boolean {
    return this.opts.mode === 'chamber' && !!this.view?.hair;
  }

  private hairPlace(h: WardrobeHair): HTMLElement {
    const b = el('button', 'wd-place' + (this.activePlace === HAIR_KEY ? ' active' : ''));
    b.type = 'button';
    const sw = el('span', 'wd-sil');
    sw.innerHTML = garmentSvg({ slot: 'head', empty: true });
    const txt = el('span', 'wd-place-text');
    const chosen = h.options.find((o) => o.id === h.chosen);
    txt.append(el('span', 'wd-place-label', 'Hair'),
      el('span', 'wd-place-what', `${chosen ? chosen.label.toLowerCase() : 'your own way'}, ${h.length_words}`));
    b.append(sw, txt);
    b.addEventListener('click', () => {
      this.activePlace = HAIR_KEY;
      this.render();
    });
    return b;
  }

  private renderHair(h: WardrobeHair): void {
    const own = this.owned;
    const head = el('div', 'wd-owned-head');
    head.append(el('span', 'wd-owned-title', 'Hair · how it is worn'),
      el('span', 'wd-owned-count', h.length_words));
    own.append(head, el('div', 'wd-owned-explain', h.locked
      ?? 'Any way its length allows. A barber in town cuts it shorter; it grows back in a few months.'));
    if (h.locked) return;
    if (h.options.length <= 1) {
      // One style at this length (shorn, to the collar): "your own way" and it are the same
      // head, so no choice is offered (diff review C18) - only a quiet note.
      own.appendChild(el('div', 'wd-owned-explain', 'At this length it is worn only one way.'));
      if (h.covered) own.appendChild(el('div', 'wd-owned-explain', 'What you wear on your head may hide some of it.'));
      return;
    }
    // Up to a dozen ways at a long length (wardrobe variety 2026-12-10): a compact two-column list,
    // the covering note ABOVE it so it never scrolls out of sight below the last row.
    if (h.covered) own.appendChild(el('div', 'wd-owned-explain', 'What you wear on your head may hide some of it.'));
    const list = el('div', 'wd-hair-list');
    const rows: { id: string | null; label: string }[] = [{ id: null, label: 'Your own way' }, ...h.options];
    for (const o of rows) {
      const on = (h.chosen ?? null) === o.id;
      const b = el('button', 'wd-card wd-none wd-hair-opt' + (on ? ' chosen' : ''));
      b.type = 'button';
      b.disabled = this.busy;
      b.append(el('span', 'wd-none-mark', on ? '●' : '○'), el('span', 'wd-none-text', o.label));
      // (the hair is not the clothes: a set chosen but not yet put on stays chosen)
      if (!on) b.addEventListener('click', () => void this.run(() => this.api!.setWardrobeHair(o.id), false));
      list.appendChild(b);
    }
    own.appendChild(list);
  }

  private cardEl(c: GarmentCard, toggles: boolean): HTMLElement {
    const chosenAt = this.slotIn(this.chosen, c.slot, c.item_id);
    const wornAt = this.slotIn(this.view?.worn ?? {}, c.slot, c.item_id);
    const chosen = chosenAt !== null;
    const wornNow = wornAt !== null && wornAt === chosenAt;
    const b = el('button', 'wd-card' + (chosen ? ' chosen' : '') + (c.selectable ? '' : ' away'));
    b.type = 'button';
    if (!c.selectable) b.disabled = true;
    const sil = el('span', 'wd-card-sil');
    sil.innerHTML = garmentSvg({ shape: c.shape, slot: c.slot, hex: c.hex, hex2: c.hex2, size: 40 });
    const words = el('span', 'wd-card-words');
    words.appendChild(el('span', 'wd-card-name', c.name));
    if (c.gloss) words.appendChild(el('span', 'wd-card-gloss', c.gloss));
    const detail = [c.fabric, c.pattern, c.trim, ...(c.cut ?? [])].filter(Boolean).join(' · ');
    if (detail) words.appendChild(el('span', 'wd-card-detail', detail));
    const tagText = chosen && !wornNow ? 'chosen' : wornNow && chosen ? 'worn now' : c.reach_label;
    const tag = el('span', 'wd-tag' + (chosen && !wornNow ? ' wd-tag-chosen' : '')
      + (c.selectable ? '' : ' wd-tag-away'), tagText);
    b.append(sil, words, tag);
    b.title = c.phrase;
    if (c.selectable) {
      b.addEventListener('click', () => {
        const at = this.slotIn(this.chosen, c.slot, c.item_id);
        if (at) {
          if (toggles) delete this.chosen[at];
        } else {
          // A ring goes on the FREE one of the two ring slots; with both taken it replaces the
          // second.
          const slots = slotsFor(c.slot);
          const free = slots.find((s) => !this.chosen[s]) ?? slots[slots.length - 1];
          this.chosen[free] = c.item_id;
        }
        this.choiceChanged();
      });
    }
    return b;
  }

  private renderNotes(notes: WardrobeNote[] | undefined): void {
    this.seeNotes.replaceChildren();
    for (const n of notes ?? []) this.seeNotes.appendChild(el('span', 'wd-note', n.text));
  }

  private syncButtons(): void {
    const v = this.view;
    const anyWorn = !!v && Object.keys(v.worn).length > 0;
    const change = Object.keys(this.changed()).length > 0;
    if (this.busy) {
      for (const b of this.packBox.querySelectorAll<HTMLButtonElement>('.wd-pack-move')) b.disabled = true;
    }
    this.undressBtn.disabled = this.busy || !anyWorn;
    this.redressBtn.disabled = this.busy || !v?.has_last;
    this.redressBtn.title = v?.has_last ? 'Put back on what you took off'
      : 'Nothing has been taken off';
    this.putOnBtn.disabled = this.busy || !change;
  }

  private choiceChanged(): void {
    this.render();
    if (this.previewTimer !== null) window.clearTimeout(this.previewTimer);
    this.previewTimer = window.setTimeout(() => void this.preview(), 180);
  }

  private async preview(): Promise<void> {
    const api = this.api;
    if (!api || !this.view) return;
    const seq = ++this.previewSeq;
    const worn: Record<string, string | null> = {};
    for (const s of new Set([...Object.keys(this.view.worn), ...Object.keys(this.chosen)])) {
      worn[s] = this.chosen[s] ?? null;
    }
    try {
      const r = await api.previewWardrobe(worn);
      if (seq !== this.previewSeq) return;
      if (r.ok && r.sentence) {
        this.seeText.textContent = r.sentence;
        this.renderNotes(r.notes);
        if (this.status.dataset.from === 'preview') this.status.textContent = '';
      } else if (!r.ok && r.line) {
        // The set cannot be worn (a circlet under a helm: `clash`): said before Put these on.
        this.status.textContent = r.line.replace(/^\*|\*$/g, '');
        this.status.dataset.from = 'preview';
      }
    } catch {
      /* the last sentence stands */
    }
  }

  // --- the deeds ------------------------------------------------------------

  private putOn(): void {
    const worn = this.changed();
    if (!Object.keys(worn).length) return;
    if (this.opts.mode === 'parley') {
      const n = Object.values(worn).filter(Boolean).length;
      const off = Object.values(worn).filter((x) => !x).length;
      const bits = [n ? `${n} to put on` : '', off ? `${off} off` : ''].filter(Boolean).join(', ');
      this.opts.onArm?.(worn, `Dress${bits ? ` · ${bits}` : ''}`);
      this.close();
      return;
    }
    void this.run(() => this.api!.dressWardrobe(worn));
  }

  private deed(verb: 'undress' | 'redress'): void {
    const api = this.api;
    if (!api || this.opts.mode === 'parley') return;
    void this.run(() => (verb === 'undress' ? api.undressWardrobe() : api.redressWardrobe()));
  }

  private async run(call: () => Promise<WardrobeView & { narration?: string | null }>,
    resetChoice = true): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    this.syncButtons();
    this.status.textContent = '';
    this.status.dataset.from = '';
    try {
      const r = await call();
      this.setView(r, resetChoice);
      // a kept choice is still to be seen as others will see it (setView wrote the worn set's sentence)
      if (!resetChoice && Object.keys(this.changed()).length) void this.preview();
      if (r.narration) this.opts.onNarration?.(r.narration);
      // A changed set carries its narration (pack/unpack and a no-change
      // dress do not): only then is there a new body to wait for.
      if (r.narration && this.api) watchDressing(this.api);
      window.dispatchEvent(new Event('sovereign:tick')); // HUD / dossier repaint
    } catch (err) {
      const d = (err as { detail?: unknown }).detail;
      const said = typeof d === 'string' ? d
        : (d as { narration?: string } | null)?.narration ?? 'The clothes stay where they are.';
      this.status.textContent = said;
    } finally {
      this.busy = false;
      this.syncButtons();
      if (this.tab === 'pack') this.renderPack(); // its arrows, live again
    }
  }
}
