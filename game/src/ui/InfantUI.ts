import type { BackendAPI, DossierPayload, InfantCarryRequest, InfantMood, PendingNaming, RoomInfant } from '../net/BackendAPI';
import type { InfantVisualInfo } from '../render/infantMesh';
import type { MenuItem } from './ContextMenu';
import { ModalFrame } from './ModalFrame';
import { esc, ico } from './folioWindow';
import { iconSvg } from './icons';

const SWADDLE_PATH = 'M12 3 C15 3 16.5 5 16.5 8 L16 19 C16 20.5 14.5 21.5 12 21.5 C9.5 21.5 8 20.5 8 19 L7.5 8 C7.5 5 9 3 12 3 Z';
const MALE_POOL = ['Alfred', 'Aethelred', 'Edmund', 'Edward', 'Godwin', 'Harold', 'Leofric', 'Osric', 'Wulfric', 'Hugh', 'Robert', 'Richard', 'William', 'Geoffrey', 'Henry', 'Roger'];
const FEMALE_POOL = ['Aelfgifu', 'Edith', 'Ealdgyth', 'Godiva', 'Hilda', 'Wynflaed', 'Aethelflaed', 'Matilda', 'Adela', 'Alice', 'Beatrice', 'Cecily', 'Eleanor', 'Emma', 'Hawise', 'Isabel'];
const CSS_ID = 'sovereign-infant-ui-css';
const INFANT_CSS =
  '.inf-dock{position:absolute;left:50%;transform:translateX(-50%);bottom:68px;display:flex;flex-direction:column;align-items:center;gap:6px;pointer-events:none;z-index:32;}' +
  '.inf-pill{pointer-events:auto;display:inline-flex;align-items:center;gap:8px;padding:5px 10px 5px 11px;border-radius:15px;background:var(--fo-tile,#241e18);border:1px solid var(--fo-gilt-in,#6e5627);color:var(--fo-ink,#ece2cc);font:500 13px/1.2 var(--fo-sans,sans-serif);box-shadow:0 4px 16px rgba(0,0,0,.5);}' +
  '.inf-pill-ico{width:15px;height:15px;flex:none;fill:var(--fo-gold,#d6ab52);}' +
  '.inf-pill-name{font-weight:700;color:var(--fo-gold,#d6ab52);}' +
  '.inf-mood{font:600 11px/1.15 var(--fo-sans,sans-serif);padding:2px 7px;border-radius:10px;border:1px solid var(--fo-line,#3b3128);background:var(--fo-well,#1f1a15);color:var(--fo-muted,#b3a48a);text-transform:lowercase;}' +
  '.inf-mood-fussing{border-color:var(--fo-rubric,#d9725a);color:var(--fo-rubric,#d9725a);background:rgba(217,114,90,.12);}' +
  '.inf-mood-sleeping{border-color:var(--fo-you,#93b6cc);color:var(--fo-you,#93b6cc);background:var(--fo-you-bg,#232c33);}' +
  '.inf-btn{padding:3px 9px;background:transparent;border:1px solid var(--fo-edge,#574d42);border-radius:11px;color:var(--fo-ink,#ece2cc);font:700 12px/1.15 var(--fo-sc,serif);letter-spacing:.04em;cursor:pointer;white-space:nowrap;}' +
  '.inf-btn:hover{border-color:var(--fo-gilt,#c99a3b);color:var(--fo-gold,#d6ab52);}' +
  '.inf-btn-gold{background:var(--fo-gold,#d6ab52);border-color:var(--fo-gold,#d6ab52);color:var(--fo-bg,#1a1612);}' +
  '.inf-btn-gold:hover{background:var(--fo-gold-hi,#f0c86e);border-color:var(--fo-gold-hi,#f0c86e);color:var(--fo-bg,#1a1612);}' +
  '.fw-panel.inf-name-modal .tp-frame.lw.inf-frame{width:min(450px,calc(92 * var(--vw)));height:auto;max-height:calc(92 * var(--vh));padding:16px 0 0;overflow-y:auto;scrollbar-width:thin;scrollbar-color:var(--fo-gilt-in) transparent;}' +
  '.inf-frame .inf-title{padding:0 54px 8px;gap:3px;}' +
  '.inf-frame .inf-title .fo-kicker{font-size:20px;}' +
  '.inf-frame .inf-title .fo-div{width:46%;}' +
  '.inf-frame .inf-title .fo-sub{font-size:14px;text-align:center;}' +
  '.inf-frame .inf-x{top:12px;right:34px;color:var(--fo-dim,#8a7a5c);font-size:16px;cursor:pointer;}' +
  '.inf-name-body{padding:8px 22px 16px;display:flex;flex-direction:column;gap:9px;color:var(--fo-ink,#ece2cc);font-family:var(--fo-sans,sans-serif);}' +
  '.inf-field{display:flex;flex-direction:column;gap:4px;}' +
  '.inf-label{font:700 12px/1.15 var(--fo-sc,serif);letter-spacing:.08em;color:var(--fo-muted,#b3a48a);}' +
  '.inf-opt{font:italic 400 12.5px/1 var(--fo-serif,serif);letter-spacing:0;color:var(--fo-dim,#8a7a5c);}' +
  '.inf-name-row{display:flex;gap:8px;align-items:stretch;}' +
  '.inf-name-input,.inf-name-select{box-sizing:border-box;flex:1;min-width:0;padding:6px 10px;background:var(--fo-input,#211b16);border:1px solid var(--fo-edge,#574d42);border-radius:5px;color:var(--fo-ink,#ece2cc);font:500 15.5px/1.25 var(--fo-serif,serif);outline:none;}' +
  '.inf-name-select{font-family:var(--fo-sans,sans-serif);font-size:14px;}' +
  '.inf-name-input:focus,.inf-name-select:focus{border-color:var(--fo-gilt,#c99a3b);}' +
  '.inf-reroll{padding:0 12px;font-size:16px;}' +
  '.inf-preview-card{display:flex;flex-direction:column;align-items:center;gap:1px;padding:6px 12px;background:var(--fo-well,#1f1a15);border:1px solid var(--fo-line,#3b3128);border-radius:5px;}' +
  '.inf-preview-lbl{font:700 10.5px/1.1 var(--fo-sc,serif);letter-spacing:.1em;color:var(--fo-dim,#8a7a5c);}' +
  '.inf-name-preview{font:700 18px/1.2 var(--fo-serif,serif);color:var(--fo-gold,#d6ab52);letter-spacing:.02em;text-align:center;}' +
  '.inf-name-err{color:var(--fo-rubric,#d9725a);font:500 12.5px/1.25 var(--fo-sans,sans-serif);min-height:14px;}' +
  '.inf-name-err:empty{display:none;}' +
  '.inf-name-foot{display:flex;justify-content:flex-end;gap:10px;padding-top:8px;border-top:1px solid var(--fo-rule,#2e261f);}';

function ensureStyles(): void {
  if (document.getElementById(CSS_ID)) return;
  const st = document.createElement('style');
  st.id = CSS_ID;
  st.textContent = INFANT_CSS;
  document.head.appendChild(st);
}

export function toInfantVisual(b: RoomInfant): InfantVisualInfo {
  return {
    id: b.id, name: b.name, complexion: b.complexion, hair_colour: b.hair_colour,
    swaddle_hex: b.swaddle_hex, band_hex: b.band_hex, bonnet_hex: b.bonnet_hex,
    is_noble: b.is_noble, mood: b.mood,
  };
}

export function infantStub(id: string, name: string | null | undefined, carrierId: string): RoomInfant {
  return { id, name: name || 'a babe', age: 0, gender: null, sleeps_at: null, mother_id: null, carrier_id: carrierId };
}

export function openInfantCard(
  ui: { card: { showLoading(n: string): void; showDossier(d: DossierPayload): void; close(): void } },
  api: BackendAPI, babe: { id: string; name: string }, isDisposed: () => boolean,
): void {
  ui.card.showLoading(babe.name);
  void api.dossier(babe.id).then((d) => { if (!isDisposed()) ui.card.showDossier(d); })
    .catch(() => { if (!isDisposed()) ui.card.close(); });
}

export async function runInfantCarry(
  ui: { dialogue: { isOpen: boolean; addDeed(t: string): void }; pushEvent(t: string): void },
  api: BackendAPI, req: InfantCarryRequest, onOk: () => void,
): Promise<void> {
  try {
    const res = await api.infantCarry(req);
    const line = res.message || res.error;
    if (line) { if (ui.dialogue.isOpen) ui.dialogue.addDeed(line); else ui.pushEvent(`(${line})`); }
    if (res.ok) onOk();
  } catch { ui.pushEvent('(Nothing comes of it.)'); }
}

export function infantPersonMenu(
  npc: { id: string; name: string }, playerCarried: RoomInfant | null, npcCarried: RoomInfant | null,
  onCarry: (req: InfantCarryRequest) => void, onInspect: (b: RoomInfant) => void,
): MenuItem[] {
  const out: MenuItem[] = [];
  if (playerCarried && (!playerCarried.carer_options || playerCarried.carer_options.some((o) => o.id === npc.id))) {
    out.push({
      label: `Hand ${playerCarried.name} to ${npc.name}`, icon: 'hand', group: 'talk',
      action: () => onCarry({ action: 'hand_over', infant_id: playerCarried.id, target_id: npc.id }),
    });
  }
  if (npcCarried) {
    out.push({
      label: `Take ${npcCarried.name}`, icon: 'hand', group: 'talk',
      disabled: !!playerCarried, hint: playerCarried ? 'your arms are full' : undefined,
      action: () => onCarry({ action: 'take_from', infant_id: npcCarried.id, target_id: npc.id }),
    }, {
      label: `View ${npcCarried.name}'s card`, icon: 'scroll', group: 'card',
      action: () => onInspect(npcCarried),
    });
  }
  return out;
}

const formatFullName = (first: string, suffix: string): string => {
  const f = first.trim(), s = suffix.trim();
  return !f ? (s || 'Unnamed') : !s ? f : `${f} ${s}`;
};

export interface InfantUIHooks {
  onInspect: (cid: string) => void;
  onLayDown: (infantId: string) => void;
  onNamed?: (childId: string, fullName: string) => void;
  isBusy?: () => boolean;
}

/** Mounted inside `#ui` (`parent`) — inherits CSS zoom, zero raw vh/vw or window.innerWidth. */
export class InfantUI {
  private readonly dock: HTMLElement;
  private readonly carryPill: HTMLElement;
  private readonly namePill: HTMLElement;
  private readonly modal: ModalFrame;
  private carried: { id: string; name: string; mood?: InfantMood } | null = null;
  private pending: PendingNaming[] = [];
  private lastPendingFetch = 0;
  private prompted = new Set<string>();
  private disposed = false;

  constructor(parent: HTMLElement, private readonly api: BackendAPI, private readonly hooks: InfantUIHooks) {
    ensureStyles();
    this.dock = document.createElement('div');
    this.dock.className = 'inf-dock';
    this.carryPill = document.createElement('div');
    this.carryPill.className = 'inf-pill inf-carry';
    this.carryPill.style.display = 'none';
    this.namePill = document.createElement('div');
    this.namePill.className = 'inf-pill inf-naming';
    this.namePill.style.display = 'none';
    this.dock.append(this.namePill, this.carryPill);
    parent.appendChild(this.dock);
    this.modal = new ModalFrame(parent, { extraClass: 'fw-panel inf-name-modal', maxWidth: 460, escClose: true });
    this.modal.frame.classList.add('fo-frame', 'lw', 'inf-frame');
    this.modal.frame.setAttribute('role', 'dialog');
    this.modal.frame.setAttribute('aria-label', 'Name Your Child');
  }

  setCarried(babe: { id: string; name: string; mood?: InfantMood } | null): void {
    if (this.disposed) return;
    const key = (b: { id: string; name: string; mood?: InfantMood } | null) => b ? `${b.id}|${b.name}|${b.mood ?? ''}` : '';
    const same = key(this.carried) === key(babe);
    this.carried = babe;
    if (same) return;
    if (!babe) { this.carryPill.style.display = 'none'; this.carryPill.replaceChildren(); return; }
    const mood = babe.mood ?? 'awake';
    this.carryPill.innerHTML =
      `<svg class="inf-pill-ico" viewBox="0 0 24 24" aria-hidden="true"><path d="${SWADDLE_PATH}"/></svg>` +
      `<span>Carrying <span class="inf-pill-name">${esc(babe.name)}</span></span>` +
      `<span class="inf-mood inf-mood-${esc(mood)}">${esc(mood)}</span>` +
      `<button type="button" class="inf-btn inf-act-inspect">Inspect</button>` +
      `<button type="button" class="inf-btn inf-act-lay">Lay down</button>`;
    this.carryPill.querySelector('.inf-act-inspect')?.addEventListener('click', (e) => { e.stopPropagation(); this.hooks.onInspect(babe.id); });
    this.carryPill.querySelector('.inf-act-lay')?.addEventListener('click', (e) => { e.stopPropagation(); this.hooks.onLayDown(babe.id); });
    this.carryPill.style.display = '';
  }

  refreshPendingNamings(force = false): void {
    if (this.disposed) return;
    const now = performance.now();
    if (!force && now - this.lastPendingFetch < 4000) return;
    this.lastPendingFetch = now;
    void this.api.getPendingNamings().then((res) => {
      if (this.disposed || !res?.ok) return;
      this.pending = res.items ?? [];
      this.renderNamePill();
      const fresh = this.pending.find((it) => !this.prompted.has(it.child_id));
      if (fresh && !this.modal.isOpen() && !this.hooks.isBusy?.()) { this.prompted.add(fresh.child_id); this.showNamingModal(fresh); }
    }).catch(() => undefined);
  }

  async openNamingFor(childId?: string): Promise<void> {
    if (this.disposed) return;
    const pick = () => (childId ? this.pending.find((p) => p.child_id === childId) : this.pending[0]);
    let item = pick();
    if (!item) {
      try {
        const res = await this.api.getPendingNamings();
        if (this.disposed) return;
        this.pending = res.items ?? [];
        this.renderNamePill();
        item = pick();
      } catch { return; }
    }
    if (item) { this.prompted.add(item.child_id); this.showNamingModal(item); }
  }

  private renderNamePill(): void {
    if (!this.pending.length) { this.namePill.style.display = 'none'; this.namePill.replaceChildren(); return; }
    const label = this.pending.length === 1 ? 'A newborn awaits a name' : `${this.pending.length} newborns await names`;
    this.namePill.innerHTML =
      `<svg class="inf-pill-ico" viewBox="0 0 24 24" aria-hidden="true"><path d="${SWADDLE_PATH}"/></svg>` +
      `<span>${esc(label)}</span><button type="button" class="inf-btn inf-btn-gold inf-act-name">Name…</button>`;
    this.namePill.querySelector('.inf-act-name')?.addEventListener('click', (e) => {
      e.stopPropagation(); if (this.pending[0]) this.showNamingModal(this.pending[0]);
    });
    this.namePill.style.display = '';
  }

  private showNamingModal(item: PendingNaming): void {
    const fem = /^f/i.test(item.gender ?? '');
    const pool = fem ? FEMALE_POOL : MALE_POOL;
    let rollIdx = Math.max(0, pool.indexOf(item.suggested_first));
    const sub = `${fem ? 'A daughter' : 'A son'} born to ${item.mother_name || 'your house'}${item.dob ? ` · ${item.dob}` : ''}`;
    const gpOpts = (item.godparent_options ?? [])
      .map((g) => `<option value="${esc(g.id)}">${esc(g.name)}${g.role ? ` (${esc(g.role)})` : ''}</option>`).join('');
    this.modal.frame.innerHTML =
      `<span class="fo-corner fo-corner-l" aria-hidden="true">${iconSvg('flourish')}</span>` +
      `<span class="fo-corner fo-corner-r" aria-hidden="true">${iconSvg('flourish')}</span>` +
      `<button type="button" class="lw-close inf-x" title="Close" aria-label="Close">✕</button>` +
      `<header class="lw-title inf-title"><div class="fo-kicker">Name Your Child</div>` +
      `<div class="fo-div">${ico('lozenge')}</div><div class="fo-sub">${esc(sub)}</div></header>` +
      `<div class="inf-name-body">` +
      `<div class="inf-field"><label class="inf-label" for="inf-given-in">Given name</label>` +
      `<div class="inf-name-row"><input id="inf-given-in" type="text" class="inf-name-input" maxlength="28" value="${esc(item.suggested_first || pool[0])}" />` +
      `<button type="button" class="fo-btn inf-reroll" title="Suggest another name" aria-label="Suggest another name">↻</button></div></div>` +
      `<div class="inf-preview-card"><span class="inf-preview-lbl">In the Chronicle</span><span class="inf-name-preview"></span></div>` +
      (gpOpts ? `<div class="inf-field"><label class="inf-label" for="inf-gp-sel">Godparent for the christening <span class="inf-opt">(optional)</span></label>` +
        `<select id="inf-gp-sel" class="inf-name-select"><option value="">— Decide later in person —</option>${gpOpts}</select></div>` : '') +
      `<div class="inf-name-err" role="alert"></div>` +
      `<footer class="inf-name-foot"><button type="button" class="fo-btn inf-cancel">Later</button>` +
      `<button type="button" class="fo-btn fo-btn-gold inf-submit">Bestow Name</button></footer></div>`;
    const input = this.modal.frame.querySelector('.inf-name-input') as HTMLInputElement;
    const preview = this.modal.frame.querySelector('.inf-name-preview') as HTMLElement;
    const select = this.modal.frame.querySelector('.inf-name-select') as HTMLSelectElement | null;
    const errEl = this.modal.frame.querySelector('.inf-name-err') as HTMLElement;
    const submitBtn = this.modal.frame.querySelector('.inf-submit') as HTMLButtonElement;
    const syncPreview = (): void => { preview.textContent = formatFullName(input.value, item.house_suffix); };
    syncPreview();
    input.addEventListener('input', syncPreview);
    this.modal.frame.querySelector('.inf-reroll')?.addEventListener('click', () => {
      rollIdx = (rollIdx + 1) % pool.length;
      if (pool[rollIdx] === input.value.trim()) rollIdx = (rollIdx + 1) % pool.length;
      input.value = pool[rollIdx]; syncPreview();
    });
    this.modal.frame.querySelector('.inf-x')?.addEventListener('click', () => this.modal.close());
    this.modal.frame.querySelector('.inf-cancel')?.addEventListener('click', () => this.modal.close());
    const doSubmit = async (): Promise<void> => {
      const first = input.value.trim();
      if (!first) { errEl.textContent = 'Enter a given name for the child.'; return; }
      submitBtn.disabled = true; errEl.textContent = '';
      try {
        const res = await this.api.infantName({ child_id: item.child_id, first_name: first, ...(select?.value ? { godparent_id: select.value } : {}) });
        if (!res.ok) { errEl.textContent = res.error || 'Could not bestow that name.'; submitBtn.disabled = false; return; }
        this.pending = this.pending.filter((p) => p.child_id !== item.child_id);
        this.renderNamePill(); this.modal.close();
        this.hooks.onNamed?.(item.child_id, res.name || formatFullName(first, item.house_suffix));
      } catch { errEl.textContent = 'The chronicle could not be updated — try again.'; submitBtn.disabled = false; }
    };
    submitBtn.addEventListener('click', () => void doSubmit());
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); void doSubmit(); } });
    this.modal.show(); input.focus(); input.select();
  }

  dispose(): void { this.disposed = true; this.modal.close(); this.modal.root.remove(); this.dock.remove(); }
}
