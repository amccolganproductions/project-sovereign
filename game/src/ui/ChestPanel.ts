import type {
  BackendAPI, ChestCard, ChestView, EntryEvent, RoomItemPile,
  StainedGarment, StationView,
} from '../net/BackendAPI';
import { fmtLSD } from '../core/money';
import { fetchTreasuryChest, type TreasuryChestInfo } from '../net/officerProposals';
import { fetchTreasuryChestCount, type ChestCompare, type TreasuryChestWithCompare } from '../net/statecraftBooksApi';
import { iconSvg } from './icons';
import { garmentSvg } from './garmentShapes';
import { zFloat, type ZHandle } from './zorder';
import { WARDROBE_COPY } from './WardrobePanel';

interface OpenOpts {
  onNarration?: (text: string) => void;
  onEvent?: (text: string) => void;
}
export interface PileOpenOpts extends OpenOpts {
  lit?: boolean;
  playerCid?: string;
  onCaught?: (ev: EntryEvent) => void;
  onChanged?: () => void;
}
export interface StationOpenOpts extends PileOpenOpts {
  title?: string;
  carriedStains?: readonly StainedGarment[];
}
type PanelMode = 'chest' | 'station' | 'pile' | 'treasury';

const stationHeading = (k: string): string => k === 'laundry' ? 'Laundry Basket' : `${k[0].toUpperCase()}${k.slice(1)} Station`;
const stallLabel = (k: string, r?: string): string =>
  !r || r === 'no_worker' ? (k === 'laundry' ? 'Stalled — no laundress' : 'Stalled — no worker') : `Stalled — ${r.replace(/_/g, ' ')}`;
const cleanDarkTitle = (s: string, lit: boolean): string => lit ? s : s.replace(/^(bloodstained|soiled)\s+/i, '');

let instance: ChestPanel | null = null;
export function chestPanel(): ChestPanel {
  instance ??= new ChestPanel();
  return instance;
}

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K, cls?: string, text?: string,
): HTMLElementTagNameMap[K] {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

const EYE =
  '<svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12 C5 6 19 6 22 12 C19 18 5 18 2 12 Z M12 9.5 A2.5 2.5 0 1 1 12 14.5 A2.5 2.5 0 1 1 12 9.5" fill="none" stroke="currentColor" stroke-width="1.5"></path></svg>';

export class ChestPanel {
  readonly root: HTMLElement;
  private readonly title: HTMLElement;
  private readonly sub: HTMLElement;
  private readonly warnBox: HTMLElement;
  private readonly warnText: HTMLElement;
  private readonly watchRow: HTMLElement;
  private readonly watchText: HTMLElement;
  private readonly list: HTMLElement;
  private readonly status: HTMLElement;
  private readonly footText: HTMLElement;
  private readonly footAction: HTMLButtonElement;
  private readonly closeBtn: HTMLButtonElement;
  private readonly z: ZHandle;
  private api: BackendAPI | null = null;
  private mode: PanelMode = 'chest';
  private opts: OpenOpts = {};
  private extOpts: PileOpenOpts = {};
  private view: ChestView | null = null;
  private stationRoomId: string | null = null;
  private stationView: StationView | null = null;
  private carriedStains: StainedGarment[] = [];
  private pileItems: { item_id: string; name: string; stain_kind?: string | null; owner_cid?: string }[] = [];
  private pileKind = '';
  private treasuryInfo: TreasuryChestWithCompare | null = null;
  private treasuryCompare: ChestCompare | null = null;
  private treasuryNotified = false;
  private treasuryAmt = '';
  private busy = false;

  constructor(parent: HTMLElement = document.getElementById('ui') ?? document.body) {
    this.root = el('div', 'folio wardrobe-panel wd-chest');
    this.root.style.display = 'none';
    this.root.setAttribute('role', 'dialog');
    this.root.innerHTML = `
      <div class="dlg-header">
        <div class="dlg-kicker wd-chest-title"></div>
        <div class="dlg-divider" aria-hidden="true"><span class="dlg-rule"></span><span class="dlg-divider-glyph">${iconSvg('lozenge')}</span><span class="dlg-rule"></span></div>
        <div class="dlg-sub wd-sub wd-chest-sub"></div>
      </div>
      <div class="wd-chest-warn">
        <span class="wd-chest-warn-text"></span>
        <span class="wd-chest-watch">${EYE}<span class="wd-chest-watch-text"></span></span>
      </div>
      <div class="wd-chest-list"></div>
      <div class="wd-status" aria-live="polite"></div>
      <div class="wd-foot">
        <span class="wd-chest-foot">${WARDROBE_COPY.chestFoot}</span>
        <button type="button" class="wd-btn wd-station-drop" style="display:none"></button>
        <button type="button" class="wd-btn wd-chest-close">${WARDROBE_COPY.closeLid}</button>
      </div>`;
    parent.appendChild(this.root);
    const q = <T extends HTMLElement>(s: string): T => this.root.querySelector(s) as T;
    this.title = q('.wd-chest-title');
    this.sub = q('.wd-chest-sub');
    this.warnBox = q('.wd-chest-warn');
    this.warnText = q('.wd-chest-warn-text');
    this.watchRow = q('.wd-chest-watch');
    this.watchText = q('.wd-chest-watch-text');
    this.list = q('.wd-chest-list');
    this.status = q('.wd-status');
    this.footText = q('.wd-chest-foot');
    this.footAction = q<HTMLButtonElement>('.wd-station-drop');
    this.closeBtn = q<HTMLButtonElement>('.wd-chest-close');
    this.closeBtn.addEventListener('click', () => this.close());
    this.footAction.addEventListener('click', () => void this.onFootAction());
    this.root.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        this.close();
      }
    });
    window.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && this.isOpen) this.close();
    }, true);
    this.z = zFloat(this.root);
  }

  get isOpen(): boolean {
    return this.root.style.display !== 'none';
  }

  private openFrame(mode: PanelMode, heading: string, sub = ''): void {
    this.mode = mode;
    this.root.classList.toggle('wd-station', mode === 'station');
    this.root.classList.toggle('wd-pile', mode === 'pile');
    this.root.classList.toggle('wd-treasury', mode === 'treasury');
    this.warnBox.classList.remove('is-working', 'is-stalled');
    this.warnBox.style.display = mode === 'pile' || mode === 'treasury' ? 'none' : '';
    this.watchRow.style.display = mode === 'chest' ? '' : 'none';
    this.footAction.style.display = 'none';
    this.closeBtn.textContent = mode === 'chest' ? WARDROBE_COPY.closeLid : 'Close';
    this.footText.textContent = mode === 'chest' ? WARDROBE_COPY.chestFoot : '';
    this.root.style.display = '';
    this.z.raise();
    this.title.textContent = heading;
    this.root.setAttribute('aria-label', heading);
    this.sub.textContent = sub;
    this.status.textContent = '';
  }

  open(api: BackendAPI, title: string, opts: OpenOpts = {}): void {
    this.api = api; this.opts = opts; this.view = null;
    this.openFrame('chest', title);
    this.warnText.textContent = ''; this.watchText.textContent = '';
    this.list.replaceChildren(el('div', 'wd-empty', WARDROBE_COPY.chestOpening));
    void this.load();
  }

  openStation(api: BackendAPI, roomId: string, opts: StationOpenOpts = {}): void {
    this.api = api; this.stationRoomId = roomId; this.extOpts = opts;
    this.carriedStains = [...(opts.carriedStains ?? [])]; this.stationView = null;
    this.openFrame('station', opts.title || 'Laundry Basket');
    this.warnText.textContent = 'Checking station…';
    this.list.replaceChildren(el('div', 'wd-empty', 'Looking into the basket…'));
    void this.loadStation(roomId);
  }

  openPile(api: BackendAPI, pile: RoomItemPile, opts: PileOpenOpts = {}): void {
    this.api = api; this.extOpts = opts; this.pileKind = pile.visual_kind || '';
    this.pileItems = pile.items?.length
      ? pile.items.map((it) => ({ ...it }))
      : pile.item_ids.map((item_id) => ({ item_id, name: pile.label || 'Item', stain_kind: pile.stain_kind, owner_cid: pile.owner_cid }));
    this.openFrame('pile', cleanDarkTitle(pile.label || 'Bundle', opts.lit !== false),
      pile.owner_name ? `Belongs to ${pile.owner_name}` : 'Left in the room');
    this.renderPile();
  }

  openTreasury(api: BackendAPI, info: TreasuryChestInfo, opts: OpenOpts = {}): void {
    const ext = info as TreasuryChestWithCompare;
    this.api = api; this.opts = opts; this.treasuryInfo = { ...ext }; this.treasuryAmt = '';
    this.treasuryCompare = ext.chest_compare ?? ext.chest_count ?? null;
    this.treasuryNotified = false;
    this.openFrame('treasury', info.title_name ? `${info.title_name} — Realm Treasury` : 'Realm Treasury Chest',
      [info.room_name, info.fort_name].filter(Boolean).join(' · '));
    this.footText.textContent = 'Move coin directly between your purse and your realm treasury.';
    this.renderTreasury();
    if (info.room_id) void this.loadTreasury(info.room_id, true);
  }

  private async loadTreasury(roomId: string, count = false): Promise<void> {
    if (!this.api) return;
    const tc: TreasuryChestWithCompare = count ? await fetchTreasuryChestCount(this.api, roomId) : await fetchTreasuryChest(this.api, roomId);
    if (this.mode !== 'treasury' || !tc.has_treasury_chest) return;
    this.treasuryInfo = tc;
    const cc = tc.chest_compare ?? tc.chest_count;
    if (cc) {
      const keepPrev = this.treasuryCompare?.discovered_now && !cc.discovered_now && cc.shortfall_d === 0 && cc.actual_d === this.treasuryCompare.book_d_after;
      if (!keepPrev) this.treasuryCompare = cc;
      if (cc.discovered_now && !this.treasuryNotified) {
        this.treasuryNotified = true; this.opts.onEvent?.(`(${cc.summary})`); window.dispatchEvent(new Event('sovereign:tick'));
      }
    }
    this.renderTreasury();
  }

  private renderTreasury(): void {
    const tc = this.treasuryInfo;
    this.list.replaceChildren();
    if (!tc?.has_treasury_chest || !tc.title_id) {
      this.list.appendChild(el('div', 'wd-empty', 'No treasury chest stands in this room.'));
      return;
    }
    this.sub.textContent = [tc.room_name, tc.fort_name].filter(Boolean).join(' · ');
    const wrap = el('div', 'wd-treasury-box');
    const bal = el('div', 'wd-treasury-bals');
    for (const [k, v] of [['Your purse', fmtLSD(tc.purse_d ?? 0)], ['Realm Treasury', fmtLSD(tc.treasury_d ?? 0)]] as const) {
      const box = el('div', 'wd-tbal');
      box.append(el('span', '', k), el('b', '', v));
      bal.appendChild(box);
    }
    const row = el('div', 'wd-treasury-ctl');
    const inp = el('input', 'ew-input wd-tamt');
    inp.type = 'number'; inp.min = '1'; inp.step = '1'; inp.placeholder = 'pence'; inp.value = this.treasuryAmt;
    const echo = el('span', 'ew-echo', Number(this.treasuryAmt) > 0 ? `= ${fmtLSD(Number(this.treasuryAmt))}` : '');
    inp.addEventListener('input', () => {
      this.treasuryAmt = inp.value;
      const n = Math.max(0, Math.trunc(Number(inp.value || 0)));
      echo.textContent = n > 0 ? `= ${fmtLSD(n)}` : '';
    });
    const quicks = el('div', 'wd-tquicks');
    for (const [lab, val] of [['1s', '12'], ['5s', '60'], ['£1', '240'], ['£5', '1200']] as const) {
      const q = el('button', 'wd-chest-take', lab);
      q.type = 'button'; q.disabled = this.busy;
      q.addEventListener('click', () => { inp.value = val; inp.dispatchEvent(new Event('input')); });
      quicks.appendChild(q);
    }
    const acts = el('div', 'wd-tacts');
    const draw = el('button', 'wd-btn', '← Draw to purse');
    const dep = el('button', 'wd-btn', 'Pay into chest →');
    draw.type = 'button'; dep.type = 'button'; draw.disabled = this.busy; dep.disabled = this.busy;
    draw.addEventListener('click', () => void this.moveTreasury('draw'));
    dep.addEventListener('click', () => void this.moveTreasury('deposit'));
    row.append(inp, echo);
    acts.append(draw, dep);
    wrap.append(bal);
    const cc = this.treasuryCompare ?? tc.chest_compare ?? tc.chest_count;
    if (cc) {
      const short = cc.shortfall_d > 0 || cc.discovered_now;
      const cmp = el('div', `wd-chest-compare${short ? ' is-shortfall' : ' is-reconciled'}`);
      const head = el('div', 'wd-cc-head'); const grid = el('div', 'wd-cc-grid');
      head.append(el('span', '', 'Physical Silver vs. Steward’s Books'), el('b', 'wd-cc-badge', short ? `Shortfall: ${fmtLSD(cc.shortfall_d)}` : 'Tallied'));
      grid.append(el('span', '', `Actual counted: ${fmtLSD(cc.actual_d)}`), el('span', '', `Steward’s books: ${fmtLSD(cc.book_d_before)}`));
      cmp.append(head, grid, el('div', 'wd-cc-sum', cc.summary));
      if (cc.shortfall_d > 0) {
        const inquiryRow = el('div', 'wd-tacts');
        const inquiryBtn = el('button', 'wd-btn', 'Inspect inquiry (L)');
        inquiryBtn.type = 'button';
        inquiryBtn.addEventListener('click', () => {
          this.close();
          (window as Window & { __sovereignOpenDeeds?: (about?: string, deedId?: string) => void }).__sovereignOpenDeeds?.();
        });
        inquiryRow.appendChild(inquiryBtn);
        cmp.appendChild(inquiryRow);
      }
      wrap.append(cmp);
    }
    wrap.append(row, quicks, acts);
    this.list.appendChild(wrap);
  }

  private async moveTreasury(op: 'draw' | 'deposit'): Promise<void> {
    const api = this.api; const tc = this.treasuryInfo;
    const n = Math.max(0, Math.trunc(Number(this.treasuryAmt || 0)));
    if (!api || !tc?.title_id || this.busy) return;
    if (n <= 0) { this.status.textContent = 'Enter an amount in pence first.'; return; }
    this.busy = true; this.status.textContent = ''; this.renderTreasury();
    try {
      const r = await api.treasuryMove(tc.title_id, op, n) as { ok: boolean; reason?: string; error?: string; purse?: number; treasury?: number; noticed?: string; shortfall_discovered?: boolean };
      this.busy = false;
      if (!r.ok) {
        const msg = r.error || r.reason || 'Could not move coin.';
        this.status.textContent = msg;
        if (r.shortfall_discovered) {
          this.opts.onEvent?.(`(${msg})`);
          window.dispatchEvent(new Event('sovereign:tick'));
          if (tc.room_id) void this.loadTreasury(tc.room_id, false);
        }
      }
      else {
        if (typeof r.purse === 'number') tc.purse_d = r.purse;
        if (typeof r.treasury === 'number') tc.treasury_d = r.treasury;
        this.treasuryCompare = null;
        this.treasuryAmt = '';
        this.status.textContent = op === 'draw' ? `Drew ${fmtLSD(n)} into your purse.` : `Paid ${fmtLSD(n)} into the chest.`;
        this.opts.onEvent?.(`(${op === 'draw' ? `${fmtLSD(n)} drawn from` : `${fmtLSD(n)} paid into`} the realm treasury chest.)`);
        if (r.noticed) this.opts.onEvent?.(`(${r.noticed})`);
        window.dispatchEvent(new CustomEvent('sovereign:coin'));
        window.dispatchEvent(new Event('sovereign:tick'));
        if (tc.room_id) void this.loadTreasury(tc.room_id, false);
      }
    } catch { this.busy = false; this.status.textContent = 'Could not reach the treasury chest.'; }
    this.renderTreasury();
  }

  close(): void {
    if (!this.isOpen) return;
    this.root.style.display = 'none';
  }

  private async load(): Promise<void> {
    const api = this.api;
    if (!api) return;
    try {
      this.setView(await api.getChest());
    } catch (err) {
      const d = (err as { detail?: { narration?: string } | string }).detail;
      const said = typeof d === 'string' ? d : d?.narration;
      this.list.replaceChildren(el('div', 'wd-empty', said || WARDROBE_COPY.chestWontOpen));
    }
  }

  private setView(v: ChestView): void {
    this.view = v;
    this.title.textContent = v.title;
    this.root.setAttribute('aria-label', v.title);
    this.sub.textContent = v.sub;
    this.warnText.textContent = v.warning;
    this.watchText.textContent = v.watch_line;
    this.render();
  }

  private render(): void {
    const v = this.view;
    if (!v) return;
    const list = this.list;
    list.replaceChildren();
    const grouped = v.groups.length > 1;
    let any = false;
    for (const g of v.groups) {
      if (grouped) list.appendChild(el('div', 'wd-sub-slot', g.owner.possessive));
      for (const c of g.items) {
        list.appendChild(this.row(c));
        any = true;
      }
    }
    if (!any) list.appendChild(el('div', 'wd-empty', WARDROBE_COPY.chestNothing));
  }

  private row(c: ChestCard): HTMLElement {
    const row = el('div', 'wd-chest-row');
    const sil = el('span', 'wd-card-sil');
    sil.innerHTML = garmentSvg({ shape: c.shape, slot: c.slot, hex: c.hex, hex2: c.hex2, size: 40 });
    const words = el('span', 'wd-card-words');
    words.appendChild(el('span', 'wd-card-name', c.name));
    if (c.gloss) words.appendChild(el('span', 'wd-card-gloss', c.gloss));
    const tag = el('span', 'wd-chest-tag' + (c.distinctive ? ' known' : ''));
    if (c.distinctive) tag.innerHTML = EYE;
    tag.appendChild(document.createTextNode(c.known_tag));
    words.appendChild(tag);
    const take = el('button', 'wd-chest-take', WARDROBE_COPY.take);
    take.type = 'button';
    take.disabled = this.busy;
    take.title = c.phrase;
    take.addEventListener('click', () => void this.take(c.item_id));
    row.append(sil, words, take);
    return row;
  }

  private async take(itemId: string): Promise<void> {
    const api = this.api;
    if (!api || this.busy) return;
    this.busy = true;
    this.status.textContent = '';
    for (const b of this.list.querySelectorAll<HTMLButtonElement>('.wd-chest-take')) b.disabled = true;
    try {
      const r = await api.takeFromChest(itemId);
      this.busy = false;
      this.setView(r);
      // The narration already opens with the witness's glance when there
      // was one (the take_item shape); any further feed lines follow it.
      if (r.narration) this.opts.onNarration?.(r.narration);
      for (const line of (r.events ?? []).slice(r.seen ? 1 : 0)) this.opts.onEvent?.(line);
      window.dispatchEvent(new Event('sovereign:tick')); // HUD / dossier repaint
    } catch (err) {
      this.busy = false;
      const d = (err as { detail?: { narration?: string } | string }).detail;
      this.status.textContent = (typeof d === 'string' ? d : d?.narration) || WARDROBE_COPY.packFailed;
      this.render();
    }
  }

  private async loadStation(roomId: string): Promise<void> {
    if (!this.api) return;
    try {
      const v = await this.api.getStation(roomId);
      if (this.mode !== 'station' || this.stationRoomId !== roomId) return;
      this.stationView = v;
      this.renderStation();
    } catch {
      if (this.mode !== 'station') return;
      this.warnText.textContent = 'No active station here.';
      this.list.replaceChildren(el('div', 'wd-empty', 'The basket stands empty.'));
    }
  }

  private itemRow(
    name: string, stain: string | null | undefined, lit: boolean,
    btnText: string, onClick: () => void, detail?: string, prog?: { pct: number; stalled: boolean },
  ): HTMLElement {
    const row = el('div', 'wd-chest-row wd-station-row');
    const words = el('span', 'wd-card-words');
    const head = el('span', 'wd-station-head');
    head.appendChild(el('span', 'wd-card-name', name));
    if (lit && stain) head.appendChild(el('span', `wd-stain-tag ${stain === 'blood' ? 'blood' : 'soiled'}`, stain === 'blood' ? 'Bloodstained' : 'Soiled'));
    words.appendChild(head);
    if (detail) words.appendChild(el('span', 'wd-card-detail', detail));
    if (prog) {
      const bar = el('span', `wd-prog${prog.stalled ? ' is-stalled' : ''}`);
      const fill = el('span', 'wd-prog-fill');
      fill.style.width = `${prog.pct}%`;
      bar.appendChild(fill);
      words.appendChild(bar);
    }
    const btn = el('button', 'wd-chest-take', btnText);
    btn.type = 'button'; btn.disabled = this.busy;
    btn.addEventListener('click', onClick);
    row.append(words, btn);
    return row;
  }

  private renderStation(): void {
    const v = this.stationView;
    if (!v) return;
    const heading = v.room_name ? `${v.room_name} — ${stationHeading(v.kind)}` : stationHeading(v.kind);
    this.title.textContent = heading; this.root.setAttribute('aria-label', heading);
    this.sub.textContent = v.items.length ? `${v.items.length} ${v.items.length === 1 ? 'item' : 'items'} in the basket` : 'Empty';
    this.warnBox.classList.toggle('is-stalled', !!v.stalled);
    this.warnBox.classList.toggle('is-working', !v.stalled && v.workers.length > 0);
    this.warnText.textContent = v.stalled ? stallLabel(v.kind, v.stall_reason)
      : v.workers.length ? `Working: ${v.workers.map((w) => w.name).join(', ')}` : 'Idle — awaiting garments';
    const lit = this.extOpts.lit !== false; const me = this.extOpts.playerCid;
    this.list.replaceChildren();
    if (!v.items.length) this.list.appendChild(el('div', 'wd-empty', 'Nothing waits in the basket.'));
    for (const it of v.items) {
      const work = Math.max(1, it.work_min || 10);
      const done = Math.min(work, Math.max(0, it.done_min || 0));
      const st = it.state === 'stalled' ? 'Stalled' : it.state === 'working' ? 'Washing' : 'Queued';
      const who = it.owner_name && it.owner_cid !== me ? `${it.owner_name} · ` : '';
      const own = !it.owner_cid || it.owner_cid === me;
      this.list.appendChild(this.itemRow(
        it.name || it.item_id || 'Garment', it.stain_kind, lit, own ? 'Reclaim' : 'Take',
        () => void this.runExt(() => this.api!.takeFromStation(this.stationRoomId!, [it.item_id || it.id]),
          WARDROBE_COPY.packFailed, () => this.loadStation(this.stationRoomId!)),
        `${who}${st} · ${done} / ${work} min`, { pct: Math.round((done / work) * 100), stalled: it.state === 'stalled' },
      ));
    }
    this.footAction.style.display = this.carriedStains.length ? '' : 'none';
    this.footAction.disabled = this.busy;
    this.footAction.textContent = `Drop stained clothes (${this.carriedStains.length})`;
    this.footText.textContent = this.carriedStains.length ? '' : 'Carry or strip stained clothes to leave them here.';
  }

  private renderPile(): void {
    const lit = this.extOpts.lit !== false; const me = this.extOpts.playerCid;
    this.list.replaceChildren();
    if (!this.pileItems.length) {
      this.list.appendChild(el('div', 'wd-empty', 'Nothing remains here.'));
      this.footAction.style.display = 'none';
      return;
    }
    const isWitch = this.pileKind === 'hex_poppet' || this.pileKind === 'ward_charm' || this.pileKind === 'witch_phial';
    for (const it of this.pileItems) {
      const own = !it.owner_cid || it.owner_cid === me;
      const row = this.itemRow(it.name, it.stain_kind, lit, own ? 'Pick up' : 'Take',
        () => void this.pickupPile([it.item_id]));
      if (isWitch) {
        const dBtn = el('button', 'wd-chest-take sp-cancel', this.pileKind === 'hex_poppet' ? 'Burn' : 'Destroy');
        dBtn.type = 'button'; dBtn.disabled = this.busy;
        dBtn.addEventListener('click', () => void this.runExt(
          () => this.api!.destroyWitchItem(it.item_id).then((r) => ({ ok: r.ok, reason: r.reason, narration: r.ok ? `You destroy ${it.name}.${r.hex_cleared ? ' The hex lifts at once.' : ''}` : undefined })),
          'It resists your hand.', () => { this.pileItems = this.pileItems.filter((x) => x.item_id !== it.item_id); if (!this.pileItems.length) this.close(); else this.renderPile(); }));
        row.appendChild(dBtn);
      }
      this.list.appendChild(row);
    }
    this.footAction.style.display = this.pileItems.length > 1 ? '' : 'none';
    this.footAction.disabled = this.busy;
    this.footAction.textContent = this.pileItems.every((it) => !it.owner_cid || it.owner_cid === me) ? 'Pick up all' : 'Take all';
  }

  private async runExt(
    req: () => Promise<{ ok: boolean; reason?: string; narration?: string; caught?: EntryEvent | null }>,
    fallback: string,
    onOk: () => Promise<void> | void,
  ): Promise<void> {
    if (!this.api || this.busy) return;
    this.busy = true; this.status.textContent = '';
    if (this.mode === 'station') this.renderStation(); else this.renderPile();
    try {
      const r = await req();
      this.busy = false;
      if (!r.ok) { this.status.textContent = r.reason || fallback; }
      else {
        if (r.narration) this.extOpts.onNarration?.(r.narration);
        if (r.caught) this.extOpts.onCaught?.(r.caught);
        window.dispatchEvent(new Event('sovereign:tick'));
        this.extOpts.onChanged?.();
        await onOk();
        return;
      }
    } catch { this.busy = false; this.status.textContent = fallback; }
    if (this.mode === 'station') this.renderStation(); else this.renderPile();
  }

  private pickupPile(ids: string[]): Promise<void> {
    return this.runExt(() => this.api!.pickupRoomItems(ids), WARDROBE_COPY.packFailed, () => {
      const gone = new Set(ids);
      this.pileItems = this.pileItems.filter((it) => !gone.has(it.item_id));
      if (!this.pileItems.length) this.close(); else this.renderPile();
    });
  }

  private async onFootAction(): Promise<void> {
    if (this.mode === 'pile') return this.pickupPile(this.pileItems.map((it) => it.item_id));
    if (this.mode !== 'station' || !this.stationRoomId || !this.carriedStains.length) return;
    const ids = this.carriedStains.map((s) => s.item_id);
    await this.runExt(() => this.api!.dropInStation(this.stationRoomId!, ids), 'They stay in your hands.', async () => {
      this.carriedStains = [];
      await this.loadStation(this.stationRoomId!);
    });
  }
}
