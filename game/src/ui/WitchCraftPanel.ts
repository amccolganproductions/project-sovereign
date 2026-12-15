import type { BackendAPI, WitchCraftSpec, WitchStationView } from '../net/BackendAPI';
import { registerZoomedLayer } from '../core/settings';
import { iconSvg } from './icons';
import { visibleRoomLabel } from './witchItemActions';
import { zFloat, type ZHandle } from './zorder';

export interface WitchOpenOpts {
  roomName?: string; canClaimHideout?: boolean; structId?: string; playerCid?: string;
  roomNpcs?: readonly { id: string; name?: string | null; display_name?: string | null; unidentified?: boolean }[];
  onNarration?: (text: string) => void; onChanged?: () => void;
}
const KEY_LABEL: Record<string, string> = { wild_simples: 'Wild simples', fen_nightshade: 'Fen nightshade', grave_moss: 'Grave moss', herbs: 'Herbs' };
const fmtKey = (k: string): string => KEY_LABEL[k] ?? k.replace(/_/g, ' ');
const fmtIng = (gs: string[][]): string => gs.map((g) => g.map(fmtKey).join('/')).join(' + ');
const hasIng = (gs: string[][], simples: readonly { item_id: string; key: string }[]): boolean => {
  const used = new Set<string>();
  return gs.every((ch) => { const h = simples.find((s) => !used.has(s.item_id) && ch.includes(s.key)); return h ? (used.add(h.item_id), true) : false; });
};
const el = <K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] => {
  const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n;
};

let instance: WitchCraftPanel | null = null;
export const witchCraftPanel = (): WitchCraftPanel => (instance ??= new WitchCraftPanel());

export class WitchCraftPanel {
  readonly root: HTMLElement;
  private readonly titleEl: HTMLElement; private readonly subEl: HTMLElement; private readonly moonEl: HTMLElement;
  private readonly listEl: HTMLElement; private readonly statusEl: HTMLElement; private readonly claimBtn: HTMLButtonElement;
  private readonly z: ZHandle;
  private api: BackendAPI | null = null; private roomId = ''; private opts: WitchOpenOpts = {};
  private view: WitchStationView | null = null; private targets: { cid: string; name: string }[] = [];
  private targetCid = ''; private garmentId = ''; private busy = false; private seq = 0;

  constructor(parent?: HTMLElement) {
    const host = parent ?? document.getElementById('ui') ?? document.body;
    this.root = el('div', 'folio wardrobe-panel wd-chest wd-station wd-witch');
    this.root.style.display = 'none'; this.root.setAttribute('role', 'dialog');
    this.root.innerHTML = `<div class="dlg-header"><div class="dlg-kicker wd-chest-title"></div><div class="dlg-divider" aria-hidden="true"><span class="dlg-rule"></span><span class="dlg-divider-glyph">${iconSvg('lozenge')}</span><span class="dlg-rule"></span></div><div class="dlg-sub wd-sub wd-chest-sub"></div></div><div class="wd-chest-warn wd-witch-moon" style="display:none"><span class="wd-chest-warn-text">Full Moon — craft empowered</span></div><div class="wd-chest-list"></div><div class="wd-status" aria-live="polite"></div><div class="wd-foot"><button type="button" class="wd-btn wd-station-drop" style="display:none">Claim Hideout</button><button type="button" class="wd-btn wd-chest-close">Close</button></div>`;
    host.appendChild(this.root);
    if (host === document.body) registerZoomedLayer(this.root);
    const q = <T extends HTMLElement>(s: string): T => this.root.querySelector(s) as T;
    this.titleEl = q('.wd-chest-title'); this.subEl = q('.wd-chest-sub'); this.moonEl = q('.wd-witch-moon');
    this.listEl = q('.wd-chest-list'); this.statusEl = q('.wd-status'); this.claimBtn = q<HTMLButtonElement>('.wd-station-drop');
    q<HTMLButtonElement>('.wd-chest-close').addEventListener('click', () => this.close());
    this.claimBtn.addEventListener('click', () => void this.claimHideout());
    window.addEventListener('keydown', (e) => { if (e.key === 'Escape' && this.isOpen && !document.body.classList.contains('menu-open') && !document.body.classList.contains('map-overlay-open')) { e.preventDefault(); e.stopPropagation(); this.close(); } }, true);
    this.z = zFloat(this.root);
  }

  get isOpen(): boolean { return this.root.style.display !== 'none'; }

  open(api: BackendAPI, roomId: string, opts: WitchOpenOpts = {}): void {
    this.api = api; this.roomId = roomId; this.opts = opts; this.view = null; this.busy = false; this.statusEl.textContent = '';
    const h = opts.roomName ? `${opts.roomName} — Witch Craft` : 'Witch Craft';
    this.titleEl.textContent = h; this.root.setAttribute('aria-label', h);
    this.subEl.textContent = 'Inspecting hearth and simples…';
    this.moonEl.style.display = 'none'; this.claimBtn.style.display = 'none';
    this.listEl.replaceChildren(el('div', 'wd-empty', 'Tending the kettle…'));
    this.root.style.display = ''; this.z.raise(); void this.load(roomId);
  }

  close(): void { if (!this.isOpen) return; this.seq++; this.root.style.display = 'none'; }

  private async load(roomId: string): Promise<void> {
    if (!this.api) return;
    const mine = ++this.seq;
    const [stRes, knRes] = await Promise.allSettled([this.api.getWitchStation(roomId), this.api.playerCircle('known')]);
    if (mine !== this.seq || !this.isOpen) return;
    if (stRes.status !== 'fulfilled' || !stRes.value?.ok) {
      this.subEl.textContent = 'Unavailable'; this.listEl.replaceChildren(el('div', 'wd-empty', 'Nothing can be brewed here just now.')); return;
    }
    this.view = stRes.value;
    const byId = new Map<string, string>();
    if (knRes.status === 'fulfilled') for (const r of knRes.value?.rows ?? []) if (r.id && !r.deceased && r.id !== this.opts.playerCid) byId.set(r.id, r.name);
    for (const n of this.opts.roomNpcs ?? []) if (n.id && n.id !== this.opts.playerCid && !byId.has(n.id)) byId.set(n.id, visibleRoomLabel(n));
    for (const g of this.view.stolen_garments ?? []) if (g.taken_from && !byId.has(g.taken_from)) byId.set(g.taken_from, g.owner_label || 'Someone');
    this.targets = [...byId.entries()].map(([cid, name]) => ({ cid, name })).sort((a, b) => a.name.localeCompare(b.name));
    if (this.targetCid && !byId.has(this.targetCid)) this.targetCid = '';
    if (this.garmentId && !(this.view.stolen_garments ?? []).some((g) => g.item_id === this.garmentId)) this.garmentId = '';
    this.render();
  }

  private render(): void {
    const v = this.view; if (!v) return;
    const h = `${this.opts.roomName || 'Chamber'} — ${v.is_hideout ? 'Witch Hideout' : 'Witch Craft'}`;
    this.titleEl.textContent = h; this.root.setAttribute('aria-label', h);
    this.subEl.textContent = v.is_hideout ? 'Claimed hidden brew-house' : v.valid_room ? 'Active brewing hearth' : 'No brewing vessel here';
    this.moonEl.style.display = v.full_moon ? '' : 'none';
    this.claimBtn.style.display = (v.can_claim_hideout || this.opts.canClaimHideout) && (v.struct_id || this.opts.structId) ? '' : 'none';
    this.claimBtn.disabled = this.busy;
    this.listEl.replaceChildren();

    const cnt = new Map<string, number>();
    for (const s of v.inventory_simples ?? []) cnt.set(s.key, (cnt.get(s.key) ?? 0) + 1);
    this.listEl.appendChild(el('div', 'wd-witch-simples', `Satchel: ${cnt.size ? [...cnt.entries()].map(([k, n]) => `${fmtKey(k)} ×${n}`).join(' · ') : 'No witching simples carried'}`));

    if (v.is_witch) {
      const ctrls = el('div', 'wd-witch-ctrls');
      const tSel = el('select', 'wd-witch-sel'); tSel.setAttribute('aria-label', 'Target for hex or divination');
      tSel.appendChild(new Option('Target (hex / divination)…', ''));
      for (const t of this.targets) tSel.appendChild(new Option(t.name, t.cid, false, t.cid === this.targetCid));
      tSel.addEventListener('change', () => { this.targetCid = tSel.value; this.render(); });
      const gSel = el('select', 'wd-witch-sel'); gSel.setAttribute('aria-label', 'Stolen garment for hex poppet');
      gSel.appendChild(new Option('Bind stolen garment (optional, hex poppet)…', ''));
      for (const g of v.stolen_garments ?? []) gSel.appendChild(new Option(`${g.name} — ${g.owner_label}${g.unwashed ? ' (unwashed 2×)' : ''}`, g.item_id, false, g.item_id === this.garmentId));
      gSel.addEventListener('change', () => {
        this.garmentId = gSel.value;
        const g = (v.stolen_garments ?? []).find((x) => x.item_id === this.garmentId);
        if (g?.taken_from && !this.targetCid) this.targetCid = g.taken_from;
        this.render();
      });
      ctrls.append(tSel, gSel); this.listEl.appendChild(ctrls);
    }

    const addGroup = (title: string, items: WitchCraftSpec[]): void => {
      if (!items.length) return;
      this.listEl.appendChild(el('div', 'wd-sub-slot', title));
      for (const c of items) {
        const isDiv = c.id === 'moonlit_divination';
        const darkLocked = c.tier === 'dark' && !v.is_witch;
        const okIng = hasIng(c.ingredients, v.inventory_simples ?? []);
        const noTgt = isDiv && !this.targetCid;
        const row = el('div', `wd-chest-row wd-station-row${c.tier === 'dark' ? ' wd-witch-dark' : ''}${darkLocked ? ' wd-witch-locked' : ''}`);
        const words = el('span', 'wd-card-words');
        const head = el('span', 'wd-station-head');
        head.append(el('span', 'wd-card-name', c.name), el('span', 'wd-card-detail', `${c.work_min}m`));
        if (darkLocked) head.append(el('span', 'wd-witch-lock', 'Requires the craft'));
        const toll = [`E-${c.toll.energy}`, ...(c.toll.stress > 0 ? [`S+${c.toll.stress}`] : []), ...(c.toll.piety > 0 ? [`P-${c.toll.piety}`] : []), ...(c.toll.strict_faith ? ['strict faith'] : [])];
        words.append(head, el('span', 'wd-card-detail', `${fmtIng(c.ingredients)} · ${toll.join(' · ')}`));
        const btn = el('button', 'wd-chest-take', isDiv ? 'Divine' : 'Brew');
        btn.type = 'button'; btn.disabled = this.busy || darkLocked || noTgt || !okIng || (!isDiv && !v.valid_room);
        btn.title = darkLocked ? 'Requires the craft' : noTgt ? 'Select a target above' : !okIng ? 'Missing required simples' : !v.valid_room && !isDiv ? 'Requires a brewing station' : '';
        btn.addEventListener('click', () => void (isDiv ? this.divine() : this.brew(c)));
        row.append(words, btn); this.listEl.appendChild(row);
      }
    };
    addGroup('White & Grey Craft', (v.crafts ?? []).filter((c) => c.tier !== 'dark'));
    addGroup(v.is_witch ? 'Dark Craft (Maleficia)' : 'Dark Craft (Maleficia) — Requires the craft', (v.crafts ?? []).filter((c) => c.tier === 'dark'));

    this.listEl.appendChild(el('div', 'wd-sub-slot', 'Brewing Queue'));
    const qItems = v.queue?.items ?? [];
    if (!qItems.length) { this.listEl.appendChild(el('div', 'wd-empty', 'No brews steeping at this vessel.')); return; }
    for (const it of qItems) {
      const work = Math.max(1, it.work_min || 30), done = Math.min(work, Math.max(0, it.done_min || 0));
      const row = el('div', 'wd-chest-row wd-station-row'), words = el('span', 'wd-card-words');
      const bar = el('span', `wd-prog${it.state === 'stalled' ? ' is-stalled' : ''}`), fill = el('span', 'wd-prog-fill');
      fill.style.width = `${Math.round((done / work) * 100)}%`; bar.appendChild(fill);
      words.append(el('span', 'wd-card-name', it.name || String(it.meta?.name ?? it.item_id ?? 'Brew')), el('span', 'wd-card-detail', `${it.state} · ${done} / ${work} min`), bar);
      row.appendChild(words); this.listEl.appendChild(row);
    }
  }

  private async runAction<T extends { ok: boolean; reason?: string }>(fn: () => Promise<T>, onOk: (r: T) => void): Promise<void> {
    if (!this.api || this.busy) return;
    this.busy = true; this.statusEl.textContent = ''; this.render();
    try {
      const r = await fn(); this.busy = false;
      if (!r.ok) { this.statusEl.textContent = (r.reason || 'Nothing comes of it.').replace(/_/g, ' '); this.render(); return; }
      onOk(r); window.dispatchEvent(new Event('sovereign:tick')); window.dispatchEvent(new Event('sovereign:inventory')); this.opts.onChanged?.(); await this.load(this.roomId);
    } catch { this.busy = false; this.statusEl.textContent = 'The vessel will not answer just now.'; this.render(); }
  }

  private brew(c: WitchCraftSpec): Promise<void> {
    if (c.tier === 'dark' && !this.view?.is_witch) return Promise.resolve();
    const opts = c.id === 'hex_poppet' ? { room_id: this.roomId, ...(this.garmentId ? { bound_garment_id: this.garmentId } : {}), ...(this.targetCid ? { target_cid: this.targetCid } : {}) } : { room_id: this.roomId };
    return this.runAction(() => this.api!.startWitchCraft(c.id, opts), (r) => {
      const line = `Started ${c.name}${r.sympathetic ? ' (sympathetically bound)' : ''}${r.full_moon ? ' under the full moon' : ''}.`;
      this.statusEl.textContent = line; this.opts.onNarration?.(line); if (c.id === 'hex_poppet') this.garmentId = '';
    });
  }

  private divine(): Promise<void> {
    if (!this.targetCid || !this.view?.is_witch) return Promise.resolve();
    return this.runAction(() => this.api!.performWitchDivination(this.targetCid, this.roomId), (r) => {
      const line = r.clue || (r.job ? 'You set the dark water to steep for Moonlit Divination.' : 'The dark water stirs without a clear sign.');
      this.statusEl.textContent = line; this.opts.onNarration?.(line);
    });
  }

  private claimHideout(): Promise<void> {
    const sid = this.view?.struct_id || this.opts.structId || '';
    if (!sid) return Promise.resolve();
    return this.runAction(() => this.api!.claimWitchHideout(sid), (r) => {
      const line = `Claimed ${this.opts.roomName || 'this shelter'} as your secret hideout${r.cost ? ` (${r.cost}d)` : ''}.`;
      this.statusEl.textContent = line; this.opts.onNarration?.(line);
    });
  }
}
