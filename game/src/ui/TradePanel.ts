import '../style/trade-clothes.css';
import type {
  BackendAPI,
  CommissionAnswer,
  CommissionKind,
  CommissionMenu,
  CommissionSpec,
  InspectMeasuresResult,
  TradeCounter,
  TradeStallRef,
} from '../net/BackendAPI';
import { fmtLSD } from '../core/money';
import { worldDateKey } from '../core/timeBus';
import { dateText, days, esc, ico } from './folioWindow';
import { shieldSvg } from './heraldry/index';
import { armsTitle, titleArmsOf } from './heraldry/armsResolver';
import { iconSvg } from './icons';
import { ModalFrame } from './ModalFrame';
import { zoomOf } from './uiZoom';

/** The lord's choices in the order picker; an axis left unset is the maker's choice. */
interface PickState {
  g: string;
  fabric?: string;
  pattern?: string;
  dye?: string;
  dye2?: string;
  trim?: string;
  params: Record<string, string>;
  /** A jeweller's order: the engraving chip (unset = none); a name by its soul's id. */
  engraving?: { kind: 'arms' | 'faith' } | { kind: 'name'; cid: string };
}

const QUOTE_DEBOUNCE_MS = 250;
/** The names the engraving's name chip shows before "All the names". */
const NAMES_SHOWN = 12;

/** A stall at the market: server-authored stall context (or legacy WP-M2 key filter). Kept across refresh(). */
export interface StallOpts {
  /** Legacy header override; `label` takes precedence when supplied. */
  title?: string;
  /** Legacy keeper display name; `keeperName` takes precedence when supplied. */
  keeperLabel?: string;
  /** Legacy Market counter keys filter (used only when `stallId` is absent). */
  only?: string[];
  stallId?: string;
  keeperCid?: string | null;
  label?: string;
  kind?: 'local' | 'visiting' | 'peddler' | 'warden';
  group?: string;
  keeperName?: string | null;
  keeperPronoun?: 'he' | 'she' | 'they' | 'his' | 'her' | 'their';
  originCounty?: string | null;
  originTitleId?: string | null;
  canHaggle?: boolean;
  canInspect?: boolean;
  onInspect?: (res: InspectMeasuresResult) => void;
  onHaggle?: (keeperCid: string, keeperName: string) => void;
}

type Tab = 'wares' | 'clothes' | 'make' | 'orders' | 'sell';
type Step = 'piece' | 'cloth' | 'colour' | 'finish' | 'engrave' | 'confirm';
type Kind = 'food' | 'goods' | 'clothes' | 'jewels' | 'lots';

/** One row of the one list of wares: a shelf good, a garment or a lot. */
interface WareRow {
  key: string;
  name: string;
  /** The whole of it (a garment's full phrase), shown on hover. */
  full: string;
  kind: Kind;
  qty: number | null;
  price_s: string;
  refused: string;
  verb: string;
}

const TAB_META: Record<Tab, { label: string; icon: string }> = {
  wares: { label: 'Wares', icon: 'satchel' },
  clothes: { label: 'Clothes', icon: 'dress' },
  make: { label: 'Made to measure', icon: 'dress' },
  orders: { label: 'Your orders', icon: 'scroll' },
  sell: { label: 'Sell', icon: 'coffers' },
};

const STEP_WORDS: Record<Step, string> = {
  piece: 'The piece',
  cloth: 'The cloth',
  colour: 'The colour',
  finish: 'The finish',
  engrave: 'The engraving',
  confirm: 'Confirm',
};
/** The jeweller's picker (the jeweller, 2026-11-12): the same steps, in metal and stone. */
const JEWEL_STEP_WORDS: Record<Step, string> = {
  ...STEP_WORDS,
  cloth: 'The metal',
  finish: 'The stone (optional)',
};
/** The Scribe's picker (towns M2/P2): the book, then confirm. */
const BOOK_STEP_WORDS: Record<Step, string> = {
  ...STEP_WORDS,
  piece: 'The book',
};
/** The Stables' picker (bespoke horse commissions): the mount, then confirm. */
const HORSE_STEP_WORDS: Record<Step, string> = {
  ...STEP_WORDS,
  piece: 'The mount',
};
/** A Scribe's bench copies books to order (db/commissions.menu `book: true`): a two-step picker,
 *  the book and confirm, priced outright as the smith's are; no cloth, no man/woman grouping. */
function isBookBench(cm: CommissionMenu | null | undefined): boolean {
  return Boolean(cm?.book);
}
/** A Stables counter finds fine mounts to order (db/commissions.menu `horse: true`): a two-step
 *  picker (breed, confirm) priced outright with no cloth or garment steps. */
function isHorseBench(cm: CommissionMenu | null | undefined): boolean {
  return Boolean(cm?.horse);
}
/** Where a jewel is worn (db/outfit_catalogue.ACCESSORY_SLOTS), and the Jeweler's old silver. */
const JEWEL_SLOTS = new Set(['circlet', 'neck', 'brooch', 'wrist', 'ring', 'ring_2']);
const JEWEL_GOODS = new Set(['silver_ring', 'arm_ring']);
/** The metals cheapest first, for the barred rungs (db/outfit_catalogue.METALS). */
const METAL_ORDER = ['iron', 'pewter', 'bronze', 'silver', 'gilt', 'gold'];

/** The shelf goods a body eats or drinks (the Food filter); the rest are Goods. */
const FOOD = new Set(['loaf', 'provisions_day', 'ale_gallon', 'cheese_wheel', 'salt_fish', 'hen', 'honey_pot']);
const CLOTH_GOODS = new Set(['tunic', 'cloak_wool', 'shoes']);
const KIND_WORDS: Record<Kind, string> = {
  food: 'Food', goods: 'Goods', clothes: 'Clothes', jewels: 'Jewellery', lots: 'By the lot',
};
/** The list grows a filter only when it is long. */
const FILTER_FROM = 9;
const LOT_NOTE =
  'Ten sacks or loads a lot, from the county store. Your party carries lots in wains: no more than four, at carriage pace, and no mountain passes. Another town’s market may pay more for them, if outlaws let you get there.';

/**
 * THE SHOP (user 11-11: "The shop menus look so bad … it's just really busy … how is this menu
 * even available from the world map view?"). Reached only INSIDE the shop — its counter, its
 * keeper's card, "Show me your wares" in a talk with him — or at a market stall in the street;
 * the server refuses the counter to anyone standing elsewhere (trade_api).
 *
 * In the folio windows' own language (the parley window, the Economy and Military books): the
 * gilt frame and its corners, the sign in small capitals over the lozenge rule, the icon tab row,
 * ruled rows, the ghost and gold buttons. One thing at a time:
 *
 *   Wares            — ONE list (shelf goods, the clothier's garments, a market's lots), each a
 *                      short name; the whole phrase, and why a piece is barred, on hover. A quiet
 *                      filter only when the list is long.
 *   Made to measure  — a maker's shop: a stepped picker (the piece, the cloth, the colour, the
 *                      finish, confirm), each step one short choice; what the law or the bench
 *                      bars behind one quiet line; the price and the day it is ready always in
 *                      view, every choice re-quoted by the server (`quote: true`) and nothing
 *                      moving until Place order.
 *   Your orders      — each order with its day; Collect when it is ready.
 *   Sell             — what of his this counter would take, at its offer.
 *
 * Haggling happens in DIALOGUE (the challenge system moves the day's factor); this panel is
 * where the moved numbers show.
 */
export class TradePanel {
  private readonly modal: ModalFrame;
  private readonly frame: HTMLElement;
  private readonly tip: HTMLElement;
  private api: BackendAPI | null = null;
  private pushEvent: (text: string) => void = () => undefined;
  private structureId: string | null = null;
  private title = '';
  private busy = false;
  /** The last counter view drawn (the picker is built from its menu). */
  private view: TradeCounter | null = null;
  private tab: Tab = 'wares';
  private filter: Kind | 'all' = 'all';
  /** The answer of the last act, written in the foot (kept across a repaint, cleared on a tab). */
  private note = '';
  private noteBad = false;
  /** Non-null while the order picker is in hand (kept across tabs and refreshes). */
  private pick: PickState | null = null;
  private step: Step = 'piece';
  /** The barred-choices line, opened. */
  private barredOpen = false;
  /** The engraving's name chip, opened (its list of names), and opened to every name. */
  private namesOpen = false;
  private namesAll = false;
  /** Bumped on every change of choice: an answer for an older seq is dropped. */
  private quoteSeq = 0;
  private quoteTimer: number | null = null;
  /** The server's answer for the CURRENT choices (null while one is being asked). */
  private quote: CommissionAnswer | null = null;
  private quoteKey = '';
  /** Non-null while the panel stands as a market stall rather than the whole counter. */
  private stall: StallOpts | null = null;
  /** Result of inspecting weights & measures during this visit (inline folio banner). */
  private inspectResult: InspectMeasuresResult | null = null;
  private openSeq = 0;

  constructor(parent: HTMLElement) {
    this.modal = new ModalFrame(parent, { extraClass: 'trade-panel shop-panel', maxWidth: 760, escClose: true });
    this.frame = this.modal.frame;
    this.frame.classList.add('fo-frame', 'sp');
    this.frame.setAttribute('role', 'dialog');
    // One floating card for the hovered row (the books' .fo-tip), beside the frame, not in it.
    this.tip = document.createElement('div');
    this.tip.className = 'fo-tip sp-tip';
    this.tip.setAttribute('role', 'tooltip');
    this.modal.root.appendChild(this.tip);
    this.modal.onClose(() => {
      this.openSeq++;
      this.structureId = null;
      this.view = null;
      this.stall = null;
      this.inspectResult = null;
      this.hideTip();
      this.resetPick();
    });
    this.frame.addEventListener('click', (e) => this.onClick(e));
    this.frame.addEventListener('mouseover', (e) => this.onHover(e));
    this.frame.addEventListener('mouseleave', () => this.hideTip());
    this.frame.addEventListener('scroll', () => this.hideTip(), true);
    // An order whose day comes while the counter stands open: read the counter
    // again so Collect appears (never under the picker, which would lose the
    // lord's choices; going back to the wares reads it afresh).
    window.addEventListener('sovereign:time', () => {
      const v = this.view;
      if (!this.modal.isOpen() || !v || this.pick || this.busy) return;
      const today = worldDateKey();
      if (today && (v.orders ?? []).some((o) => !o.ready && o.due_date <= today)) void this.refresh();
    });
  }

  connect(api: BackendAPI, pushEvent: (text: string) => void): void {
    this.api = api;
    this.pushEvent = pushEvent;
  }

  close(): void {
    this.modal.close();
  }

  /** The counter standing open (its Structure id), else null (MKT gate C3: the street shuts the market's). */
  get openOn(): string | null {
    return this.modal.isOpen() ? this.structureId : null;
  }

  open(structureId: string, title = 'The Counter', stall?: StallOpts): void {
    if (!this.api) return;
    this.openSeq++;
    this.structureId = structureId;
    this.view = null;
    this.inspectResult = null;
    this.stall = stall ? { ...stall, only: stall.only ? [...stall.only] : undefined } : null;
    const keeper = this.stall?.keeperName || this.stall?.keeperLabel || '';
    this.title = this.stall
      ? (this.stall.label || this.stall.title || (keeper ? `${keeper}'s stall` : 'Market stall'))
      : title.replace(/\s*\[\d+\]$/, '');
    this.tab = 'wares';
    this.filter = 'all';
    this.note = '';
    this.resetPick();
    this.modal.show();
    const waitSub = this.stall
      ? (keeper ? `${keeper} looks up from the stall…` : 'Looking over the stall…')
      : 'The keeper looks up…';
    const waitBody = this.stall
      ? `${possessive(this.stall.keeperPronoun)} wares are laid out…`
      : 'The shutters come down…';
    this.paintShell(this.title, waitSub);
    this.paintBody(`<div class="lw-wait">${esc(waitBody)}</div>`);
    void this.refresh(true);
  }

  /** Merged stall metadata from open() opts and authoritative server `v.stall`. */
  private stallMeta(v: TradeCounter | null = this.view) {
    const s = this.stall;
    const sv = v?.stall ?? null;
    if (!s && !sv) return null;
    const stallId = s?.stallId ?? sv?.id;
    const keeperCid = s?.keeperCid ?? sv?.keeper_cid ?? null;
    const kind = s?.kind ?? sv?.kind;
    const wardenFallback = kind === 'warden' ? (v?.merchant?.name || '') : '';
    const keeperName = sv?.keeper_name || s?.keeperName || s?.keeperLabel || wardenFallback;
    const label = s?.label || sv?.label || s?.title || (keeperName ? `${keeperName}'s stall` : 'Market stall');
    return {
      stallId,
      keeperCid,
      kind,
      label,
      keeperName,
      pronoun: s?.keeperPronoun ?? sv?.keeper_pronoun ?? 'they',
      originCounty: s?.originCounty ?? sv?.origin_county ?? null,
      originTitleId: s?.originTitleId ?? sv?.origin_title_id ?? null,
      canHaggle: sv?.can_haggle ?? s?.canHaggle ?? false,
      canInspect: sv?.can_inspect ?? s?.canInspect ?? false,
      only: !stallId && s?.only?.length ? s.only : null,
    };
  }

  private stallRef(): TradeStallRef | undefined {
    const m = this.stallMeta();
    if (!m?.stallId && !m?.keeperCid) return undefined;
    return {
      ...(m.stallId ? { stallId: m.stallId } : {}),
      ...(m.keeperCid ? { keeperCid: m.keeperCid } : {}),
    };
  }

  private resetPick(): void {
    this.pick = null;
    this.step = 'piece';
    this.barredOpen = false;
    this.namesOpen = false;
    this.namesAll = false;
    this.quote = null;
    this.quoteKey = '';
    this.quoteSeq++;
    if (this.quoteTimer != null) window.clearTimeout(this.quoteTimer);
    this.quoteTimer = null;
  }

  private async refresh(first = false): Promise<void> {
    if (!this.api || !this.structureId) return;
    const sid = this.structureId;
    let v: TradeCounter;
    try {
      v = await this.api.tradeShop(sid, this.stallRef());
    } catch {
      if (sid === this.structureId) this.paintRefusal('The counter will not open.');
      return;
    }
    if (sid !== this.structureId) return; // closed, or another counter opened meanwhile
    if (!v.ok) {
      this.view = null;
      this.paintRefusal(sentence(v.reason ?? 'No counter here.'));
      return;
    }
    this.view = v;
    const tabs = this.tabsOf(v);
    // He came to collect: a ready order opens the book at his orders.
    if (first && (v.orders ?? []).some((o) => o.ready) && tabs.includes('orders')) this.tab = 'orders';
    if (!tabs.includes(this.tab)) this.tab = 'wares';
    if (this.pick && !v.commission) this.resetPick();
    this.render();
  }

  // -------------------------------------------------------------------------
  // The frame
  // -------------------------------------------------------------------------

  private tabsOf(v: TradeCounter): Tab[] {
    const out: Tab[] = ['wares'];
    if (this.stall && (v.clothes ?? []).length) out.push('clothes');
    if (v.commission) out.push('make');
    if ((v.orders ?? []).length || (v.order_notes ?? []).length) out.push('orders');
    if (v.sellables.length) out.push('sell');
    return out;
  }

  /** The head, the (empty) body and the foot: drawn once per open and on every repaint. */
  private paintShell(title: string, sub: string, tabs = '', origin = ''): void {
    const keep = this.q('.sp-body')?.scrollTop ?? 0;
    this.frame.setAttribute('aria-label', title);
    this.frame.innerHTML =
      `<span class="fo-corner fo-corner-l" aria-hidden="true">${iconSvg('flourish')}</span>` +
      `<span class="fo-corner fo-corner-r" aria-hidden="true">${iconSvg('flourish')}</span>` +
      '<button class="lw-close sp-close" type="button" data-act="close" title="Close (Esc)" aria-label="Close">✕</button>' +
      `<header class="sp-head"><div class="fo-kicker sp-sign">${esc(title)}</div>` +
      `<div class="fo-div">${ico('lozenge')}</div>` +
      `<div class="fo-sub sp-sub">${sub}</div>${origin}</header>` +
      tabs +
      '<div class="sp-body"></div>' +
      '<div class="sp-quote" hidden></div>' +
      '<footer class="sp-foot"><span class="sp-purse"></span><span class="sp-note" aria-live="polite"></span><span class="sp-acts"></span></footer>';
    const body = this.q('.sp-body');
    if (body) body.scrollTop = keep;
  }

  private paintBody(html: string): void {
    const body = this.q('.sp-body');
    if (body) body.innerHTML = html;
  }

  private paintRefusal(text: string): void {
    const m = this.stallMeta(null);
    this.paintShell(this.title, esc(m ? (m.keeperName ? `${m.keeperName} keeps this stall` : 'The market stall') : 'The counter'));
    this.paintBody(`<div class="lw-blank">${ico('door')}<div>${esc(text)}</div></div>`);
  }

  private q<T extends HTMLElement = HTMLElement>(sel: string): T | null {
    return this.frame.querySelector(sel) as T | null;
  }

  private render(): void {
    const v = this.view;
    if (!v) return;
    this.hideTip();
    const keep = this.tab === this.q('.sp-body')?.dataset.tab ? this.q('.sp-body')?.scrollTop ?? 0 : 0;
    const tabs = this.tabsOf(v);
    const m = this.stallMeta(v);
    const sub = m
      ? [
          m.keeperName ? `${esc(m.keeperName)} keeps this stall` : 'The stallholder keeps this stall',
          v.shop.haggled ? '<em>a price was argued today</em>' : '',
        ].filter(Boolean).join(' · ')
      : [
          // Q6: the server's own name for him - "the smith" until the lord KNOWS his name. Never
          // rebuilt from anything else the client holds (a talk's roster, the house's occupants).
          v.merchant ? `Kept by ${esc(v.merchant.name || 'the keeper')}` : 'Nobody keeps the counter today',
          v.shop.haggled ? '<em>a price was argued today</em>' : '',
        ].filter(Boolean).join(' · ');
    // The painted sign when it has one, else the opener's name, else the building's kind; never
    // the generator's "Draper [1]" lot suffix.
    const shopTitle = m ? m.label
      : (v.shop.sign || (this.title && this.title !== 'The Counter' ? this.title : v.shop.name)).replace(/\s*\[\d+\]$/, '');
    this.title = shopTitle;
    const originHtml = m && (m.originCounty || m.originTitleId)
      ? `<div class="sp-origin">${m.originTitleId ? '<span class="sp-shield" aria-hidden="true"></span>' : ''}` +
        `<span>${esc(m.originCounty ? `Trader from ${m.originCounty}` : 'Visiting trader')}</span></div>`
      : '';
    let tabRow = '';
    if (tabs.length > 1) {
      const ready = (v.orders ?? []).filter((o) => o.ready).length;
      tabRow = '<nav class="fo-tabrow sp-tabs" role="tablist">' + tabs.map((t) => {
        const meta = t === 'make' && isBookBench(v.commission) ? { label: 'Copied to order', icon: 'scroll' }
          : t === 'make' && isHorseBench(v.commission) ? { label: 'Find a mount', icon: 'travel' }
          : TAB_META[t];
        const dot = t === 'orders' && ready ? `<span class="ew-dot" title="${ready} ready to collect">${ready}</span>` : '';
        return `<button type="button" class="fo-tab ew-tab sp-tab${t === this.tab ? ' active' : ''}" data-act="tab" data-tab="${t}" role="tab" aria-selected="${t === this.tab}">` +
          `${ico(meta.icon)}<span class="ew-tabl">${esc(meta.label)}</span>${dot}</button>`;
      }).join('') + '</nav>';
    }
    this.paintShell(shopTitle, sub, tabRow, originHtml);
    if (m?.originTitleId && this.api) {
      const seq = this.openSeq;
      const slot = this.q<HTMLElement>('.sp-shield');
      if (slot) {
        void titleArmsOf(this.api.base, m.originTitleId).then((arms) => {
          if (!arms || seq !== this.openSeq || !slot.isConnected) return;
          slot.innerHTML = shieldSvg(arms.arms, 32);
          slot.title = armsTitle(arms);
        }).catch(() => undefined);
      }
    }
    const body = this.q('.sp-body');
    if (body) body.dataset.tab = this.tab;
    let html = '';
    if (this.tab === 'wares') html = this.waresLeaf(v);
    else if (this.tab === 'clothes') html = this.clothesLeaf(v);
    else if (this.tab === 'make') html = this.makeLeaf(v);
    else if (this.tab === 'orders') html = this.ordersLeaf(v);
    else html = this.sellLeaf(v);
    this.paintBody(html);
    if (body) body.scrollTop = keep;
    this.paintFoot(v);
  }

  /** The purse (always), the last act's answer, and the leaf's own buttons. */
  private paintFoot(v: TradeCounter): void {
    const purse = this.q('.sp-purse');
    if (purse) purse.innerHTML = `${ico('purse')}<span>${esc(v.purse_s)}</span>`;
    if (purse) purse.title = 'Your purse';
    this.setNote(this.note, this.noteBad);
    const acts = this.q('.sp-acts');
    if (!acts) return;
    const m = this.stallMeta(v);
    if (this.tab === 'make' && this.pick && v.commission) {
      const steps = this.stepsOf(v.commission);
      const i = steps.indexOf(this.step);
      const back = i > 0 ? `<button type="button" class="fo-btn" data-act="step" data-step="${steps[i - 1]}">Back</button>` : '';
      const next = this.step === 'confirm'
        ? '<button type="button" class="fo-btn fo-btn-gold sp-place" data-act="place" disabled>Place order</button>'
        : `<button type="button" class="fo-btn fo-btn-gold" data-act="step" data-step="${steps[i + 1]}">Next: ${esc(this.stepWord(v.commission, steps[i + 1]).replace(/^The /, 'the '))}</button>`;
      acts.innerHTML = back + next;
      this.drawQuote();
    } else if (m) {
      const btns: string[] = [];
      if (m.canInspect && m.stallId) {
        const done = !!this.inspectResult?.ok;
        btns.push(`<button type="button" class="fo-btn" data-act="inspect"${done || this.busy ? ' disabled' : ''}>Inspect weights &amp; measures</button>`);
      }
      if (m.canHaggle && m.keeperCid) {
        const who = m.keeperName || 'the stallholder';
        btns.push(`<button type="button" class="fo-btn fo-btn-gold" data-act="haggle">${ico('haggle')}<span>Haggle with ${esc(who)}</span></button>`);
      }
      acts.innerHTML = btns.join('');
    } else if (v.shop.can_round && this.tab === 'wares') {
      acts.innerHTML = '<button type="button" class="fo-btn" data-act="round" title="A penny a head, a shilling at most — the room remembers">Stand a round</button>';
    } else {
      acts.innerHTML = '';
    }
    const quote = this.q('.sp-quote');
    if (quote && !(this.tab === 'make' && this.pick)) quote.hidden = true;
  }

  private setNote(text: string, bad = false): void {
    this.note = text;
    this.noteBad = bad;
    const n = this.q('.sp-note');
    if (!n) return;
    n.textContent = text;
    n.classList.toggle('bad', bad && !!text);
  }

  // -------------------------------------------------------------------------
  // Wares
  // -------------------------------------------------------------------------

  private wareRows(v: TradeCounter): WareRow[] {
    const m = this.stallMeta(v);
    const rows: WareRow[] = [];
    for (const g of v.goods) {
      if (g.bulk) {
        if (m && m.kind !== 'warden') continue; // only the market warden / cross sells wain lots
        rows.push({
          key: g.key, name: g.name, full: `${g.name}: a lot of ten. ${LOT_NOTE}`, kind: 'lots',
          qty: g.qty, price_s: g.price_s, refused: g.qty <= 0 ? 'None in the county store.' : '', verb: 'Buy a lot',
        });
        continue;
      }
      if (m?.only && !m.only.includes(g.key)) continue;
      rows.push({
        key: g.key, name: g.name, full: '',
        kind: FOOD.has(g.key) ? 'food' : CLOTH_GOODS.has(g.key) ? 'clothes' : JEWEL_GOODS.has(g.key) ? 'jewels' : 'goods',
        qty: g.qty, price_s: g.price_s,
        // the Jeweler's silver above his rank: the law's reason, shown as a refused garment is
        refused: g.refused ? sentence(g.refused) : g.qty <= 0 ? 'Sold out.' : '', verb: 'Buy',
      });
    }
    if (!m) {
      for (const c of v.clothes ?? []) {
        const name = cap(c.name || c.phrase);
        rows.push({
          key: c.id, name, full: cap(c.phrase), kind: JEWEL_SLOTS.has(c.slot) ? 'jewels' : 'clothes',
          qty: null, price_s: c.price_s,
          refused: c.refused ? sentence(c.refused) : '', verb: 'Buy',
        });
      }
    }
    return rows;
  }

  private inspectBannerHtml(): string {
    const r = this.inspectResult;
    if (!r) return '';
    const caught = !!(r.caught ?? r.found);
    const bad = !r.ok || caught;
    const body = r.narration || r.note || r.reason
      || (caught ? 'Short measure found at this stall.'
        : (r.already_inspected || r.already_checked) ? 'This stall’s weights were already inspected today.'
        : 'Weights and measures found true.');
    const fine = caught && r.fine_s ? ` — fine ${r.fine_s}` : '';
    return `<div class="sp-inspect${bad ? ' bad' : ''}">${ico(bad ? 'warn' : 'scroll')}<span>${esc(body + fine)}</span></div>`;
  }

  private waresLeaf(v: TradeCounter): string {
    const m = this.stallMeta(v);
    const all = this.wareRows(v);
    const kinds = (['food', 'goods', 'clothes', 'jewels', 'lots'] as Kind[]).filter((k) => all.some((r) => r.kind === k));
    const filtered = all.length >= FILTER_FROM && kinds.length > 1;
    if (!filtered || (this.filter !== 'all' && !kinds.includes(this.filter))) this.filter = 'all';
    const rows = this.filter === 'all' ? all : all.filter((r) => r.kind === this.filter);
    const intro = !m
      ? 'The day’s prices. Argue them with the keeper, in talk.'
      : m.kind === 'warden'
        ? 'The market’s own prices and county lots. Argue them with the warden, in talk.'
        : m.canHaggle
          ? 'The day’s prices. Argue them with the stallholder, in talk.'
          : 'The stall’s wares for the day.';
    let html = this.inspectBannerHtml() + `<p class="sp-intro">${esc(intro)}</p>`;
    if (filtered) {
      html += '<div class="fo-cap sp-filter" role="radiogroup" aria-label="Show">' +
        [['all', 'All'] as const, ...kinds.map((k) => [k, KIND_WORDS[k]] as const)].map(([k, w]) =>
          `<button type="button" class="fo-copt${this.filter === k ? ' on' : ''}" data-act="filter" data-kind="${k}" role="radio" aria-checked="${this.filter === k}">${esc(w)}</button>`,
        ).join('') + '</div>';
    }
    if (!rows.length) {
      html += `<div class="lw-quiet sp-empty">${esc(m ? 'Nothing is left on this stall today.' : 'The shelves are bare this week.')}</div>`;
      return html;
    }
    html += '<div class="sp-list">' + rows.map((r) => this.wareRowHtml(r)).join('') + '</div>';
    if (m && !rows.some((r) => !r.refused)) {
      html += '<div class="lw-quiet sp-empty">Nothing is left on this stall today.</div>';
    }
    return html;
  }

  private clothesLeaf(v: TradeCounter): string {
    const rows: WareRow[] = (v.clothes ?? []).map((c) => ({
      key: c.id,
      name: cap(c.name || c.phrase),
      full: cap(c.phrase),
      kind: JEWEL_SLOTS.has(c.slot) ? 'jewels' : 'clothes',
      qty: null,
      price_s: c.price_s,
      refused: c.refused ? sentence(c.refused) : '',
      verb: 'Buy',
    }));
    let html = this.inspectBannerHtml() + '<p class="sp-intro">Ready garments and curios laid out on this stall.</p>';
    if (!rows.length) return html + '<div class="lw-quiet sp-empty">No garments remain on this stall today.</div>';
    return html + '<div class="sp-list">' + rows.map((r) => this.wareRowHtml(r)).join('') + '</div>';
  }

  private wareRowHtml(r: WareRow): string {
    const tipped = !!(r.full || r.refused);
    const qty = r.qty == null ? ''
      : r.qty <= 0 ? `<span class="sp-qty">${r.kind === 'lots' ? 'none in store' : 'sold out'}</span>`
        : `<span class="sp-qty">×${r.qty}</span>`;
    return `<div class="sp-row${r.refused ? ' sp-off' : ''}"${tipped ? ` data-tip="1" data-full="${esc(r.full)}" data-why="${esc(r.refused)}"` : ''}>` +
      `<span class="sp-name">${esc(r.name)}${qty}</span>` +
      `<span class="sp-price">${esc(r.price_s)}</span>` +
      `<button type="button" class="fo-btn sp-buy" data-act="buy" data-k="${esc(r.key)}"${r.refused ? ' disabled' : ''}>${esc(r.verb)}</button>` +
      '</div>';
  }

  // -------------------------------------------------------------------------
  // Your orders
  // -------------------------------------------------------------------------

  private ordersLeaf(v: TradeCounter): string {
    const orders = v.orders ?? [];
    const notes = v.order_notes ?? [];
    let html = '<p class="sp-intro">Half was paid when each was ordered; the rest is owed when you collect it.</p>';
    if (orders.length) {
      html += '<div class="sp-list">' + orders.map((o) => {
        const stalled = !o.ready && (!!o.stalled || o.state === 'stalled');
        const hasProg = !o.ready && typeof o.work_min === 'number' && o.work_min > 0 && typeof o.done_min === 'number';
        const doneMin = hasProg ? Math.min(o.done_min!, o.work_min!) : 0;
        const pct = hasProg ? Math.max(0, Math.min(100, Math.round((doneMin / o.work_min!) * 100))) : 0;
        const when = o.ready
          ? 'Ready now'
          : stalled
            ? (hasProg ? `Progress: ${doneMin} / ${o.work_min} min` : 'Work halted until a craftsman returns')
            : o.kind === 'key_copy'
              ? `Ready ${o.minutes_left && o.minutes_left > 5 ? `in ${o.minutes_left} minutes` : 'any moment'}`
              : `Ready ${dateText(o.due_day)} · ${o.days_left <= 1 ? 'tomorrow' : `in ${days(o.days_left)}`}`
                + (hasProg ? ` · ${doneMin}/${o.work_min} min` : '');
        const badge = stalled
          ? `<span class="sp-stalled-badge">${esc(o.stall_reason && o.stall_reason !== 'no_worker' ? `Stalled — ${o.stall_reason.replace(/_/g, ' ')}` : 'Stalled — no craftsman')}</span>`
          : '';
        const progBar = stalled && hasProg
          ? `<span class="sp-prog"><span class="sp-prog-fill" style="width:${pct}%"></span></span>`
          : '';
        const dep = o.deposit ?? o.paid;
        const right = o.ready
          ? `<button type="button" class="fo-btn fo-btn-gold sp-collect" data-act="collect" data-o="${esc(o.id)}">Collect · ${esc(o.owed_s)}</button>`
          : stalled
            ? `<button type="button" class="fo-btn sp-cancel" data-act="cancel-order" data-o="${esc(o.id)}" title="${dep ? `Reclaim ${fmtLSD(dep)} deposit` : 'Cancel this commission'}">Cancel &amp; reclaim deposit</button>`
            : `<span class="sp-price sp-owed" title="Owed on collection">${esc(o.owed_s)} owed</span>`;
        return `<div class="sp-row sp-order${o.ready ? ' sp-ready' : ''}${stalled ? ' sp-stalled' : ''}" data-tip="1" data-full="${esc(cap(o.phrase))}" data-why="">` +
          `<span class="sp-name sp-two"><span>${esc(cap(o.short || o.phrase))}${badge}</span><span class="sp-when">${esc(when)}</span>${progBar}</span>` +
          `${right}</div>`;
      }).join('') + '</div>';
    }
    for (const n of notes) html += `<p class="sp-notice">${esc(n)}</p>`;
    return html;
  }

  // -------------------------------------------------------------------------
  // Sell
  // -------------------------------------------------------------------------

  private sellLeaf(v: TradeCounter): string {
    const m = this.stallMeta(v);
    const till = `${m ? possessive(m.pronoun) : v.merchant ? 'His' : 'The'} till is ${v.shop.till_band} this week.`;
    let html = this.inspectBannerHtml() + `<p class="sp-intro">${esc(sentence(v.buys_note))} ${esc(till)}</p>`;
    html += '<div class="sp-list">' + v.sellables.map((s) => {
      let price = s.offer_s ?? '';
      let why = s.refused ? sentence(s.refused) : '';
      let full = '';
      if (!s.refused && s.to_stores) {
        price = 'no coin';
        full = 'Your own county: the lot goes into its store, for no coin.';
      } else if (!s.refused && s.lot && s.lots_taken != null && s.lots_taken < s.lot.n) {
        full = `The coffers can take ${s.lots_taken} of the ${s.lot.n}.`;
      }
      if (s.refused) price = '';
      const tipped = !!(why || full);
      if (!tipped) why = '';
      return `<div class="sp-row${s.refused ? ' sp-off' : ''}"${tipped ? ` data-tip="1" data-full="${esc(full)}" data-why="${esc(why)}"` : ''}>` +
        `<span class="sp-name">${esc(s.name)}</span>` +
        `<span class="sp-price">${esc(price)}</span>` +
        `<button type="button" class="fo-btn sp-buy" data-act="sell" data-i="${esc(s.item_id)}" data-lot="${s.bulk ? '1' : ''}"${s.refused ? ' disabled' : ''}>${s.bulk ? 'Sell the lot' : 'Sell'}</button>` +
        '</div>';
    }).join('') + '</div>';
    return html;
  }

  // -------------------------------------------------------------------------
  // Made to measure: the stepped picker
  // -------------------------------------------------------------------------

  /** Why no order can be taken at this bench just now, or ''. */
  /** COPY A KEY (W2c, user 11-12 "cut a new one"): one line per live key he carries, the fee
   *  and the hour; the copy is collected from the order list like any commission. */
  private keyCopyLeaf(cm: CommissionMenu): string {
    const kc = cm.key_copy;
    const keys = (kc?.keys ?? []).filter((k) => k.live !== false);
    // (diff review 11-12) no copy offered when the bench cannot take an order
    if (!kc || !keys.length || !cm.maker || cm.orders_open >= cm.orders_max) return '';
    return `<p class="sp-intro">A key cut from one you carry: ${esc(kc.fee_s)}, ready within the hour.</p>` +
      keys.map((k) => `<div class="sp-row" style="display:flex;justify-content:space-between;align-items:center;gap:8px">` +
        `<span>${esc(k.label)}</span>` +
        `<button type="button" class="fo-btn sp-buy" data-act="copykey" data-key="${esc(k.key_id)}">Have it copied</button></div>`).join('');
  }

  private benchWhy(cm: CommissionMenu): string {
    if (!cm.maker) return 'Nobody keeps the bench today to take an order.';
    if (cm.orders_open >= cm.orders_max) return `The bench holds ${cm.orders_max} of your orders; collect one first.`;
    if (!cm.kinds.length) {
      return isBookBench(cm) ? 'There is no book here to be copied.'
        : isHorseBench(cm) ? 'No fine mounts are sought at these stables.'
        : 'Nothing here is made that you may wear.';
    }
    return '';
  }

  private kindOf(cm: CommissionMenu): CommissionKind | null {
    const p = this.pick;
    if (!p) return null;
    return cm.kinds.find((x) => x.g === p.g) ?? cm.kinds[0] ?? null;
  }

  private stepWord(cm: CommissionMenu | null | undefined, s: Step): string {
    return (cm?.jewel ? JEWEL_STEP_WORDS
      : isBookBench(cm) ? BOOK_STEP_WORDS
      : isHorseBench(cm) ? HORSE_STEP_WORDS
      : STEP_WORDS)[s];
  }

  private stepsOf(cm: CommissionMenu): Step[] {
    const k = this.kindOf(cm);
    if (cm.arms || isBookBench(cm) || isHorseBench(cm) || !k) return ['piece', 'confirm'];
    if (cm.jewel) {
      // the piece, the metal, the stone (when the piece takes one), the engraving, confirm
      const out: Step[] = ['piece', 'cloth'];
      if (k.trims.length || Object.keys(k.stone_price ?? {}).length) out.push('finish');
      if ((cm.engravings ?? []).some((e) => e.kind !== 'none')) out.push('engrave');
      out.push('confirm');
      return out;
    }
    const out: Step[] = ['piece', 'cloth'];
    const dyes = (this.pick?.fabric && k.dyes[this.pick.fabric]) || [];
    if (k.dyeable && dyes.length) out.push('colour');
    if (k.trims.length || Object.values(k.params).some((x) => x.length > 1)) out.push('finish');
    out.push('confirm');
    return out;
  }

  private makeLeaf(v: TradeCounter): string {
    const cm = v.commission;
    if (!cm) return '';
    const why = this.benchWhy(cm);
    const keyCopy = this.keyCopyLeaf(cm);
    const book = isBookBench(cm);
    const horse = isHorseBench(cm);
    const craft = cm.arms ? 'forges a better grade than the rack holds'
      : book ? 'copies a book to your order'
      : horse ? 'finds a finer mount than the stalls hold'
      : cm.jewel ? 'works metal and stone to your order' : 'cuts and sews to your measure';
    const who = cm.maker ? `${cm.maker.name} ${craft}: ${cm.deposit}.` : '';
    if (why) {
      return keyCopy + `${who ? `<p class="sp-intro">${esc(who)}</p>` : ''}<div class="lw-blank sp-blank">${ico(book ? 'scroll' : horse ? 'travel' : 'dress')}<div>${esc(why)}</div></div>`;
    }
    if (!this.pick) this.pick = this.freshPick(cm.kinds[0]);
    const k = this.kindOf(cm);
    if (!k) return '';
    const p = this.pick;
    p.g = k.g;
    this.normalise(p, k);
    const steps = this.stepsOf(cm);
    if (!steps.includes(this.step)) this.step = steps[steps.length - 1];
    const at = steps.indexOf(this.step);
    let html = keyCopy + '<nav class="sp-steps" aria-label="The order">' + steps.map((s, i) =>
      `<button type="button" class="sp-step${s === this.step ? ' on' : i < at ? ' done' : ''}" data-act="step" data-step="${s}"${s === this.step ? ' aria-current="step"' : ''}>` +
      `<span class="sp-stepn">${i + 1}</span><span>${esc(this.stepWord(cm, s))}</span></button>`,
    ).join('<span class="sp-stepsep" aria-hidden="true"></span>') + '</nav>';

    const opt = optHtml;
    const group = groupHtml;

    if (this.step === 'piece') {
      html += `<p class="sp-intro">${esc(who)}</p>`;
      const bySex = (want: (s: string) => boolean): CommissionKind[] => cm.kinds.filter((x) => want(x.sex));
      if (book) {
        // One list, cheapest first as the server sends it: the days of copying, the price, and
        // the half paid now (the deposit), so the choice is made with the terms in view.
        html += group('', cm.kinds.map((x) => opt('g', x.g, x.noun, x.g === k.g,
          [`copied in ${days(x.days)}`, x.price_s, x.deposit != null ? `${fmtLSD(x.deposit)} now` : '']
            .filter(Boolean).join(' · '))).join(''));
        if (k.gloss) html += `<p class="sp-intro">${esc(cap(k.gloss))}.</p>`;
        return html;
      }
      if (horse) {
        // Bespoke mounts (palfrey, courser, destrier): breed speed, search days, full price, deposit.
        html += group('', cm.kinds.map((x) => {
          const spd = typeof x.speed_mult === 'number' && Number.isFinite(x.speed_mult)
            ? Math.round((x.speed_mult - 1) * 100) : 0;
          return opt('g', x.g, x.noun, x.g === k.g,
            [spd > 0 ? `+${spd}% speed` : '', `found in ${days(x.days)}`, x.price_s,
              x.deposit != null ? `${fmtLSD(x.deposit)} now` : ''].filter(Boolean).join(' · '));
        }).join(''));
        if (k.gloss) html += `<p class="sp-intro">${esc(cap(k.gloss))}.</p>`;
        return html;
      }
      const groups: [string, CommissionKind[]][] = cm.arms
        ? [['', cm.kinds]]
        : [
            ['For a man', bySex((s) => s === 'm')],
            ['For a woman', bySex((s) => s === 'f')],
            ['For man or woman', bySex((s) => s !== 'm' && s !== 'f')],
          ];
      for (const [label, xs] of groups) {
        if (!xs.length) continue;
        html += group(label, xs.map((x) => opt('g', x.g, x.noun, x.g === k.g,
          `${days(x.days)}${x.price_s ? ` · ${x.price_s}` : cm.jewel ? this.fromPrice(cm, x) : ''}`)).join(''));
      }
    } else if (cm.jewel && this.step !== 'confirm') {
      html += this.jewelLeaf(cm, k);
    } else if (this.step === 'cloth') {
      html += group('Cloth', k.fabrics.map((f) => opt('fabric', f, f, p.fabric === f)).join(''));
      if (k.patterns.length > 1) html += group('Weave', k.patterns.map((x) => opt('pattern', x, x, p.pattern === x)).join(''));
      html += this.barredHtml(cm, ['fabric', 'pattern'], 'Some cloths are not to be had here');
    } else if (this.step === 'colour') {
      const dyes = (p.fabric && k.dyes[p.fabric]) || [];
      html += group(p.pattern === 'mi-parti' ? 'First colour' : 'Colour',
        opt('dye', '', 'The maker’s choice', !p.dye) + dyes.map((d) => opt('dye', d, d, p.dye === d)).join(''));
      if (p.pattern === 'mi-parti') {
        html += group('Second colour',
          opt('dye2', '', 'The maker’s choice', !p.dye2) + dyes.map((d) => opt('dye2', d, d, p.dye2 === d)).join(''));
      }
      html += this.barredHtml(cm, ['dye'], 'Some colours are not to be had here');
    } else if (this.step === 'finish') {
      if (k.trims.length) {
        html += group('Trim', opt('trim', '', 'None', !p.trim) + k.trims.map((t) => opt('trim', t, t, p.trim === t)).join(''));
      }
      for (const [name, values] of Object.entries(k.params)) {
        if (values.length < 2) continue;
        html += group(PARAM_WORDS[name] ?? cap(name),
          opt(`param:${name}`, '', 'The maker’s choice', !p.params[name])
            + values.map((x) => opt(`param:${name}`, x, x, p.params[name] === x)).join(''));
      }
      html += this.barredHtml(cm, ['trim'], 'Some trims are not to be had here');
    } else {
      html += this.confirmHtml(v, cm, k);
    }
    return html;
  }

  /** Pence before the maker's multiplier -> the rough price at this bench (the live quote, which
   *  also carries the day's haggling, is the true figure). */
  private benchPrice(cm: CommissionMenu, pence: number): string {
    return fmtLSD(Math.max(1, Math.round(pence * (cm.mult || 1))));
  }

  /** A jewel's cheapest metal, as the piece step's "from" price. */
  private fromPrice(cm: CommissionMenu, k: CommissionKind): string {
    const xs = Object.values(k.metal_price ?? {});
    return xs.length ? ` · from ${this.benchPrice(cm, Math.min(...xs))}` : '';
  }

  /** The jeweller's own steps: the metal, the stone, the engraving. A rung the law or the
   *  bench bars is SHOWN greyed with its reason, never hidden. */
  private jewelLeaf(cm: CommissionMenu, k: CommissionKind): string {
    const p = this.pick;
    if (!p) return '';
    const opt = optHtml;
    const group = groupHtml;
    const why = (axis: 'fabric' | 'trim', key: string): string => sentence(cm.forbidden[axis]?.[key] ?? '');
    let html = '';
    if (this.step === 'cloth') {
      const mp = k.metal_price ?? {};
      const barred = METAL_ORDER.filter((m) => !k.fabrics.includes(m) && cm.forbidden.fabric?.[m]);
      html += `<p class="sp-intro">${esc(cap(k.gloss ?? k.noun))}.</p>`;
      html += group('Metal',
        k.fabrics.map((m) => opt('fabric', m, m, p.fabric === m, mp[m] != null ? this.benchPrice(cm, mp[m]) : '')).join('')
        + barred.map((m) => opt('fabric', m, m, false, why('fabric', m), true)).join(''));
    } else if (this.step === 'finish') {
      const sp = k.stone_price ?? {};
      const barred = Object.keys(sp).filter((t) => !k.trims.includes(t));
      html += group('Stone',
        opt('trim', '', 'No stone', !p.trim)
        + k.trims.map((t) => opt('trim', t, t, p.trim === t, sp[t] != null ? `+ ${this.benchPrice(cm, sp[t])}` : '')).join('')
        + barred.map((t) => opt('trim', t, t, false, why('trim', t), true)).join(''));
    } else if (this.step === 'engrave') {
      const fee = cm.engraving_fee ? `+ ${this.benchPrice(cm, cm.engraving_fee)} · a day more` : '';
      const e = p.engraving;
      const chips = (cm.engravings ?? []).map((x) => {
        if (x.kind === 'none') return opt('engr', 'none', x.label, !e && !this.namesOpen);
        if (x.kind === 'name') {
          const chosen = e?.kind === 'name' ? x.names.find((n) => n.cid === e.cid)?.name : undefined;
          return opt('engr', 'name', chosen ? `The name ${chosen}` : x.label, e?.kind === 'name' || this.namesOpen,
            chosen ? fee : 'Choose whose name');
        }
        return opt('engr', x.kind, x.label, e?.kind === x.kind && !this.namesOpen, fee);
      }).join('');
      html += group('Engraving', chips);
      const named = (cm.engravings ?? []).find((x) => x.kind === 'name');
      if (named && named.kind === 'name' && this.namesOpen) {
        // the souls he can put a name to, his own kin first (the server's order)
        const shown = this.namesAll ? named.names : named.names.slice(0, NAMES_SHOWN);
        const cur = e?.kind === 'name' ? e.cid : '';
        html += group('Whose name',
          shown.map((n) => opt('ename', n.cid, n.name, n.cid === cur)).join(''));
        if (!this.namesAll && named.names.length > NAMES_SHOWN) {
          html += `<button type="button" class="sp-more" data-act="names-all">All ${named.names.length} names you know</button>`;
        }
      }
    }
    return html;
  }

  /** What the law or this bench bars on these axes: one quiet line, opened on a click. */
  private barredHtml(cm: CommissionMenu, axes: ('fabric' | 'pattern' | 'dye' | 'trim')[], line: string): string {
    const lines: string[] = [];
    for (const axis of axes) {
      const byWhy = new Map<string, string[]>();
      for (const [key, why] of Object.entries(cm.forbidden[axis] ?? {})) byWhy.set(why, [...(byWhy.get(why) ?? []), key]);
      for (const [why, keys] of byWhy) {
        lines.push(`<div class="sp-barred-l"><span class="sp-barred-k">${esc(keys.join(', '))}</span><span class="sp-barred-w">${esc(sentence(why))}</span></div>`);
      }
    }
    if (!lines.length) return '';
    return `<div class="sp-barred${this.barredOpen ? ' open' : ''}">` +
      `<button type="button" class="sp-barred-t" data-act="barred" aria-expanded="${this.barredOpen}">${ico(this.barredOpen ? 'chevron-up' : 'chevron-down')}<span>${esc(line)}</span></button>` +
      (this.barredOpen ? `<div class="sp-barred-b">${lines.join('')}</div>` : '') + '</div>';
  }

  private confirmHtml(v: TradeCounter, cm: CommissionMenu, k: CommissionKind): string {
    const p = this.pick;
    if (!p) return '';
    const q = this.quote;
    const horse = isHorseBench(cm);
    const facts: [string, string][] = [[isBookBench(cm) ? 'The book' : horse ? 'Breed' : 'The piece', cap(horse && k.breed ? k.breed : k.noun)]];
    if (isBookBench(cm)) {
      if (k.gloss) facts.push(['What it is', cap(k.gloss)]);
      facts.push(['The copying', days(k.days)]);
    } else if (horse) {
      const spd = typeof k.speed_mult === 'number' && Number.isFinite(k.speed_mult) ? Math.round((k.speed_mult - 1) * 100) : 0;
      if (spd > 0) facts.push(['Speed', `+${spd}%`]);
      if (k.gloss) facts.push(['What it is', cap(k.gloss)]);
      facts.push(['Time to source', days(k.days)]);
      if (k.price_s) facts.push(['Price', k.price_s]);
    } else if (cm.jewel) {
      facts.push(['Metal', cap(p.fabric ?? '')]);
      if (k.trims.length || Object.keys(k.stone_price ?? {}).length) facts.push(['Stone', p.trim ? cap(p.trim) : 'None']);
      facts.push(['Engraving', this.engravingWords(cm)]);
    } else if (!cm.arms) {
      // What he chose, one line each; what he left to the maker, gathered in one line.
      const left: string[] = [];
      facts.push(['Cloth', cap([p.pattern && p.pattern !== 'plain' ? p.pattern : '', p.fabric ?? ''].filter(Boolean).join(' '))]);
      if (k.dyeable) {
        if (p.dye) facts.push(['Colour', cap(p.dye2 ? `${p.dye} and ${p.dye2}` : p.dye)]);
        else left.push('the colour');
      }
      if (p.trim) facts.push(['Trim', cap(p.trim)]);
      for (const [name, values] of Object.entries(k.params)) {
        if (values.length < 2) continue;
        const word = PARAM_WORDS[name] ?? cap(name);
        if (p.params[name]) facts.push([word, cap(p.params[name])]);
        else left.push(`the ${word.toLowerCase()}`);
      }
      if (left.length) {
        const list = left.length > 1 ? `${left.slice(0, -1).join(', ')} and ${left[left.length - 1]}` : left[0];
        facts.push(['Left to the maker', cap(list)]);
      }
    }
    const short = q && q.ok && v.purse_d < (q.paid ?? 0);
    return `<p class="sp-intro">${esc(q && q.ok ? cap(q.phrase ?? k.noun) : cap(k.noun))}</p>` +
      '<dl class="sp-facts">' + facts.map(([a, b]) => `<dt>${esc(a)}</dt><dd>${esc(b)}</dd>`).join('') + '</dl>' +
      (q && q.ok
        ? `<p class="sp-terms">Half now, <b>${esc(q.paid_s ?? fmtLSD(q.paid ?? 0))}</b>; half on collection, <b>${esc(fmtLSD(q.balance ?? 0))}</b>.` +
          `${short ? ' <span class="sp-warn">Your purse cannot meet the deposit.</span>' : ''}</p>`
        : '');
  }

  /** The engraving chosen, in words: the chip's label, or the name. */
  private engravingWords(cm: CommissionMenu): string {
    const e = this.pick?.engraving;
    if (!e) return 'None';
    for (const x of cm.engravings ?? []) {
      if (x.kind !== e.kind) continue;
      if (x.kind === 'name' && e.kind === 'name') return `The name ${x.names.find((n) => n.cid === e.cid)?.name ?? ''}`.trim();
      return cap(x.label);
    }
    return 'None';
  }

  /** A kind's opening choices: its first cloth and plain weave; colour, trim and cut the maker's. */
  private freshPick(k: CommissionKind): PickState {
    return {
      g: k.g,
      fabric: k.fabrics[0],
      pattern: k.patterns.includes('plain') ? 'plain' : k.patterns[0],
      params: {},
    };
  }

  private specOf(p: PickState, k: CommissionKind, arms: boolean): CommissionSpec {
    if (arms || k.book || k.horse) return { g: p.g };
    if (k.jewel) {
      // the piece, the metal, the stone (left out for none), the engraving chip: never its text
      const spec: CommissionSpec = { g: p.g };
      if (p.fabric) spec.fabric = p.fabric;
      if (p.trim) spec.trim = p.trim;
      if (p.engraving) spec.engraving = { ...p.engraving };
      return spec;
    }
    const spec: CommissionSpec = { g: p.g };
    if (p.fabric) spec.fabric = p.fabric;
    if (p.pattern) spec.pattern = p.pattern;
    if (k.dyeable && p.dye) spec.dye = p.dye;
    if (k.dyeable && p.pattern === 'mi-parti' && p.dye2) spec.dye2 = p.dye2;
    if (p.trim) spec.trim = p.trim;
    if (Object.keys(p.params).length) spec.params = { ...p.params };
    return spec;
  }

  /** Keep the choices consistent with the kind and the chosen cloth (a dye the new cloth
   *  does not take falls back to the maker's choice; a second colour only for mi-parti). */
  private normalise(p: PickState, k: CommissionKind): void {
    if (!p.fabric || !k.fabrics.includes(p.fabric)) p.fabric = k.fabrics[0];
    if (!p.pattern || !k.patterns.includes(p.pattern)) p.pattern = k.patterns.includes('plain') ? 'plain' : k.patterns[0];
    const dyes = (p.fabric && k.dyes[p.fabric]) || [];
    if (!k.dyeable || (p.dye && !dyes.includes(p.dye))) p.dye = undefined;
    if (!k.dyeable || p.pattern !== 'mi-parti' || (p.dye2 && !dyes.includes(p.dye2))) p.dye2 = undefined;
    if (p.trim && !k.trims.includes(p.trim)) p.trim = undefined;
    for (const name of Object.keys(p.params)) {
      if (!(k.params[name] ?? []).includes(p.params[name])) delete p.params[name];
    }
    // A jeweller's engraving stands while the bench still offers it (a name, while it is listed):
    // it rides across a change of piece or metal.
    const e = p.engraving;
    if (e) {
      const offer = (this.view?.commission?.engravings ?? []).find((x) => x.kind === e.kind);
      const ok = !!offer && (e.kind !== 'name' || (offer.kind === 'name' && offer.names.some((n) => n.cid === e.cid)));
      if (!k.jewel || !ok) p.engraving = undefined;
    }
  }

  /** Re-quote when the choices changed since the last answer; draw what is known meanwhile. */
  private requote(): void {
    const v = this.view;
    const cm = v?.commission;
    const p = this.pick;
    const k = cm ? this.kindOf(cm) : null;
    if (!v || !cm || !p || !k) return;
    const spec = this.specOf(p, k, cm.arms);
    const key = JSON.stringify(spec);
    if (key === this.quoteKey && this.quote) return;
    this.quote = null;
    this.quoteKey = key;
    const seq = ++this.quoteSeq;
    if (this.quoteTimer != null) window.clearTimeout(this.quoteTimer);
    this.quoteTimer = window.setTimeout(() => {
      this.quoteTimer = null;
      void (async () => {
        if (!this.api || !this.structureId) return;
        let ans: CommissionAnswer;
        try {
          ans = await this.api.tradeCommission(this.structureId, spec, true);
        } catch {
          ans = { ok: false, reason: 'the maker cannot reckon it just now' };
        }
        if (seq !== this.quoteSeq || key !== this.quoteKey || !this.pick) return;
        this.quote = ans;
        // the confirm leaf words its terms from the answer
        if (this.step === 'confirm' && this.tab === 'make') this.render();
        else this.drawQuote();
      })();
    }, QUOTE_DEBOUNCE_MS);
  }

  /** The fixed strip above the foot: the price and the day it is ready, always in view. */
  private drawQuote(): void {
    const box = this.q('.sp-quote');
    const v = this.view;
    const cm = v?.commission;
    const k = cm ? this.kindOf(cm) : null;
    if (!box || !v || !cm || !k || !this.pick || this.tab !== 'make') return;
    box.hidden = false;
    const q = this.quote;
    let why = '';
    // an inscription takes the engraver a day more (commissions.INSCRIBE_DAYS)
    const n = k.days + (k.jewel && this.pick.engraving ? 1 : 0);
    if (!q) {
      box.innerHTML = `<span class="sp-qprice sp-dim">…</span><span class="sp-qwhen">${esc(cap(k.noun))} · ready in ${esc(days(n))} · the maker reckons the price</span>`;
    } else if (!q.ok) {
      why = sentence(q.reason ?? 'It cannot be made so.');
      box.innerHTML = `<span class="sp-qwhen sp-warn">${esc(why)}</span>`;
    } else {
      if (v.purse_d < (q.paid ?? 0)) why = 'Your purse cannot meet the deposit.';
      box.innerHTML = `<span class="sp-qprice">${esc(q.price_s ?? '')}</span>` +
        `<span class="sp-qwhen">ready ${esc(dateText(q.due_day))}, in ${esc(days(n))} · half now, ${esc(q.paid_s ?? fmtLSD(q.paid ?? 0))}</span>`;
    }
    why = why || this.benchWhy(cm);
    const place = this.q<HTMLButtonElement>('.sp-place');
    if (place) {
      place.disabled = !q || !q.ok || !!why || this.busy;
      place.title = why;
    }
  }

  /** Place the order on the choices the shown quote was for: once, however often clicked. */
  private async place(): Promise<void> {
    const v = this.view;
    const cm = v?.commission;
    const p = this.pick;
    const q = this.quote;
    const k = cm ? this.kindOf(cm) : null;
    if (this.busy || !this.api || !this.structureId || !cm || !k || !p || !q || !q.ok) return;
    const spec = this.specOf(p, k, cm.arms);
    if (JSON.stringify(spec) !== this.quoteKey) return; // changed since the price was shown
    this.busy = true;
    const btn = this.q<HTMLButtonElement>('.sp-place');
    if (btn) {
      btn.disabled = true;
      btn.textContent = 'Placing…';
    }
    try {
      const r = await this.api.tradeCommission(this.structureId, spec, false);
      if (!r.ok) {
        this.note = sentence(r.reason ?? 'The maker will not take it.');
        this.noteBad = true;
        this.busy = false;
        // the bench may have filled, or the price moved: read the counter again
        this.quote = null;
        this.quoteKey = '';
        await this.refresh();
        this.requote();
        return;
      }
      this.pushEvent(`(You order ${r.phrase ?? k.noun} for ${r.price_s ?? ''}, paying half now, ${r.paid_s ?? ''}. It will be ready ${dateText(r.due_day)}.)`);
      window.dispatchEvent(new CustomEvent('sovereign:coin'));
      this.resetPick();
      this.note = `Ordered: ready ${dateText(r.due_day)}.`;
      this.noteBad = false;
      this.tab = 'orders';
      this.busy = false;
      await this.refresh();
    } catch {
      this.setNote('The maker cannot take the order just now.', true);
      if (btn) {
        btn.textContent = 'Place order';
        btn.disabled = false;
      }
    } finally {
      this.busy = false;
    }
  }

  // -------------------------------------------------------------------------
  // Acts
  // -------------------------------------------------------------------------

  private onClick(e: Event): void {
    const el = (e.target as HTMLElement | null)?.closest('[data-act]') as HTMLElement | null;
    if (!el || (el as HTMLButtonElement).disabled) return;
    const d = el.dataset;
    switch (d.act) {
      case 'close':
        this.close();
        return;
      case 'tab':
        if (d.tab && d.tab !== this.tab && !this.busy) {
          this.tab = d.tab as Tab;
          this.note = '';
          this.render();
          if (this.tab === 'make' && this.pick) this.requote();
        }
        return;
      case 'filter':
        this.filter = (d.kind as Kind | 'all') ?? 'all';
        this.render();
        return;
      case 'buy':
        void this.buy(el as HTMLButtonElement, d.k ?? '');
        return;
      case 'sell':
        void this.sell(el as HTMLButtonElement, d.i ?? '', d.lot === '1');
        return;
      case 'collect':
        void this.collect(el as HTMLButtonElement, d.o ?? '');
        return;
      case 'cancel-order':
        void this.cancelOrder(el as HTMLButtonElement, d.o ?? '');
        return;
      case 'copykey':
        void this.copyKey(el as HTMLButtonElement, d.key ?? '');
        return;
      case 'round':
        void this.round(el as HTMLButtonElement);
        return;
      case 'haggle': {
        const m = this.stallMeta();
        if (!m?.keeperCid) return;
        const who = m.keeperName || 'stallholder';
        const cb = this.stall?.onHaggle;
        const sid = this.structureId;
        this.close();
        if (cb) {
          cb(m.keeperCid, who);
        } else {
          window.dispatchEvent(new CustomEvent('sovereign:stall-haggle', {
            detail: { structureId: sid, stallId: m.stallId, keeperCid: m.keeperCid, keeperName: who },
          }));
        }
        return;
      }
      case 'inspect':
        void this.inspect(el as HTMLButtonElement);
        return;
      case 'step':
        if (d.step && !this.busy) {
          this.step = d.step as Step;
          this.barredOpen = false;
          this.render();
          this.requote();
        }
        return;
      case 'opt':
        this.choose(d.ax ?? '', d.v || undefined);
        return;
      case 'barred':
        this.barredOpen = !this.barredOpen;
        this.render();
        return;
      case 'names-all':
        this.namesAll = true;
        this.render();
        return;
      case 'place':
        void this.place();
        return;
      default:
    }
  }

  private choose(axis: string, val: string | undefined): void {
    const q = this.pick;
    const cm = this.view?.commission;
    if (!q || !cm || this.busy) return;
    if (axis === 'g') {
      const nk = cm.kinds.find((x) => x.g === val);
      if (!nk || nk.g === q.g) return;
      const fresh = this.freshPick(nk);
      if (nk.jewel) {
        // another piece keeps the metal (when it comes in it) and the engraving chosen
        if (q.fabric && nk.fabrics.includes(q.fabric)) fresh.fabric = q.fabric;
        fresh.engraving = q.engraving;
      }
      this.pick = fresh;
    } else if (axis === 'engr') {
      // the engraving chips: a name chip opens the list of names; the others choose at once
      if (val === 'name') {
        // the list opens; nothing is engraved until a name is chosen from it
        this.namesOpen = true;
        if (q.engraving?.kind !== 'name') q.engraving = undefined;
        this.requote();
        this.render();
        return;
      }
      this.namesOpen = false;
      q.engraving = val === 'arms' || val === 'faith' ? { kind: val } : undefined;
    } else if (axis === 'ename') {
      if (!val) return;
      q.engraving = { kind: 'name', cid: val };
    } else if (axis.startsWith('param:')) {
      const name = axis.slice(6);
      if (val) q.params[name] = val;
      else delete q.params[name];
    } else if (axis === 'fabric' || axis === 'pattern' || axis === 'dye' || axis === 'dye2' || axis === 'trim') {
      q[axis] = val;
    }
    this.note = '';
    // ask first (on the choices made consistent, as the leaf will draw them), so the strip
    // drawn now says "…" rather than the last choice's price
    const kNow = this.pick ? this.kindOf(cm) : null;
    if (this.pick && kNow) this.normalise(this.pick, kNow);
    this.requote();
    this.render();
  }

  private async buy(el: HTMLButtonElement, key: string): Promise<void> {
    if (this.busy || !this.api || !this.structureId) return;
    this.busy = true;
    el.disabled = true;
    try {
      const r = await this.api.tradeBuy(this.structureId, key, this.stallRef());
      if (!r.ok) {
        this.setNote(sentence(r.reason ?? 'It cannot be done.'), true);
        el.disabled = false;
      } else {
        this.pushEvent(`(Bought ${r.name ?? key} for ${r.paid_s ?? fmtLSD(r.paid_d ?? 0)}.${r.garment ? ' It is in your keeping, to wear when you will.' : ''}${r.note ? ` ${r.note}` : ''})`);
        window.dispatchEvent(new CustomEvent('sovereign:coin'));
        this.note = `Bought: ${r.name ?? key}, ${r.paid_s ?? fmtLSD(r.paid_d ?? 0)}.`;
        this.noteBad = false;
        await this.refresh();
      }
    } catch {
      this.setNote('The counter will not take the coin.', true);
      el.disabled = false;
    } finally {
      this.busy = false;
    }
  }

  private async copyKey(el: HTMLButtonElement, keyId: string): Promise<void> {
    if (this.busy || !this.api || !this.structureId || !keyId) return;
    this.busy = true;
    el.disabled = true;
    try {
      const r = await this.api.tradeCommission(this.structureId,
        { kind: 'key_copy', key_id: keyId } as unknown as CommissionSpec, false);
      if (!r.ok) {
        this.setNote(sentence((r as { reason?: string }).reason ?? 'The smith will not cut it.'), true);
        el.disabled = false;
      } else {
        this.pushEvent('(The smith takes the key to copy; the new one will be ready within the hour.)');
        window.dispatchEvent(new CustomEvent('sovereign:coin'));
        await this.refresh();
      }
    } catch {
      this.setNote('The smith cannot take the order just now.', true);
      el.disabled = false;
    } finally {
      this.busy = false;
    }
  }

  private async cancelOrder(el: HTMLButtonElement, orderId: string): Promise<void> {
    if (this.busy || !this.api || !orderId) return;
    this.busy = true;
    el.disabled = true;
    try {
      const r = await this.api.cancelCommission(orderId);
      if (!r.ok) {
        this.setNote(sentence(r.reason ?? 'The order cannot be cancelled just now.'), true);
        el.disabled = false;
      } else {
        const line = r.narration ?? (r.refunded ? `Order cancelled; ${fmtLSD(r.refunded)} deposit returned.` : 'Order cancelled.');
        this.pushEvent(`(${line})`);
        window.dispatchEvent(new CustomEvent('sovereign:coin'));
        this.note = line;
        this.noteBad = false;
        await this.refresh();
      }
    } catch {
      this.setNote('The counter cannot settle the cancellation just now.', true);
      el.disabled = false;
    } finally {
      this.busy = false;
    }
  }

  private async collect(el: HTMLButtonElement, orderId: string): Promise<void> {
    if (this.busy || !this.api || !this.structureId) return;
    this.busy = true;
    el.disabled = true;
    try {
      const r = await this.api.tradeCollect(this.structureId, orderId);
      if (!r.ok) {
        this.setNote(sentence(r.reason ?? 'It is not to be had today.'), true);
        el.disabled = false;
      } else {
        this.pushEvent(`(You collect your ${r.name ?? 'order'}, paying the rest: ${r.paid_s ?? fmtLSD(r.paid ?? 0)}. It is in your keeping.)`);
        window.dispatchEvent(new CustomEvent('sovereign:coin'));
        this.note = `Collected, for ${r.paid_s ?? fmtLSD(r.paid ?? 0)}: it is in your keeping.`;
        window.dispatchEvent(new CustomEvent('sovereign:keys-changed'));   // a key copy, perhaps
        if ((r as { kind?: string }).kind === 'horse') {
          window.dispatchEvent(new CustomEvent('sovereign:stables-changed'));
        }
        this.noteBad = false;
        await this.refresh();
      }
    } catch {
      this.setNote('The maker cannot find it just now.', true);
      el.disabled = false;
    } finally {
      this.busy = false;
    }
  }

  private async sell(el: HTMLButtonElement, itemId: string, lot: boolean): Promise<void> {
    if (this.busy || !this.api || !this.structureId) return;
    this.busy = true;
    el.disabled = true;
    try {
      if (lot) {
        // a carried lot sells to the market's wholesale buyers at the
        // county's own price (trade_engine.sell_lot), not over the counter
        const r = await this.api.financeLotSell(this.structureId, itemId);
        if (!r.ok) {
          this.setNote(sentence(String(r.reason ?? r.error ?? 'It cannot be done.')), true);
          el.disabled = false;
        } else {
          const paid = Number(r.paid_d ?? r.price_d ?? 0);
          const line = typeof r.note === 'string' ? r.note : `The lot is sold for ${fmtLSD(paid)}.`;
          this.pushEvent(`(${line})`);
          window.dispatchEvent(new CustomEvent('sovereign:coin'));
          this.note = line;
          this.noteBad = false;
          await this.refresh();
        }
        return;
      }
      const r = await this.api.tradeSell(this.structureId, itemId, this.stallRef());
      if (!r.ok) {
        this.setNote(sentence(r.reason ?? 'It cannot be done.'), true);
        el.disabled = false;
      } else {
        const line = r.note ?? `Sold for ${r.paid_s ?? fmtLSD(r.paid_d ?? 0)}.`;
        this.pushEvent(`(${line})`);
        window.dispatchEvent(new CustomEvent('sovereign:coin'));
        this.note = line;
        this.noteBad = false;
        await this.refresh();
      }
    } catch {
      this.setNote('The merchant says no.', true);
      el.disabled = false;
    } finally {
      this.busy = false;
    }
  }

  private async round(el: HTMLButtonElement): Promise<void> {
    if (this.busy || !this.api || !this.structureId) return;
    this.busy = true;
    el.disabled = true;
    try {
      const r = await this.api.tradeRound(this.structureId);
      if (!r.ok) {
        this.setNote(sentence(r.reason ?? 'Not tonight.'), true);
        el.disabled = false;
      } else {
        this.pushEvent(`(You stand the room a round — ${r.cost_s ?? ''} for ${r.heads ?? 0} heads. ${r.note ?? ''})`);
        window.dispatchEvent(new CustomEvent('sovereign:coin'));
        this.note = `A round for ${r.heads ?? 0}, ${r.cost_s ?? ''}.`;
        this.noteBad = false;
        await this.refresh();
      }
    } catch {
      this.setNote('The keeper is busy.', true);
      el.disabled = false;
    } finally {
      this.busy = false;
    }
  }

  private async inspect(el: HTMLButtonElement): Promise<void> {
    const m = this.stallMeta();
    if (this.busy || !this.api || !this.structureId || !m?.stallId) return;
    this.busy = true;
    el.disabled = true;
    try {
      const res = await this.api.inspectStallMeasures(this.structureId, m.stallId, m.keeperCid);
      this.inspectResult = res;
      if (res.fine_d) window.dispatchEvent(new CustomEvent('sovereign:coin'));
      this.stall?.onInspect?.(res);
    } catch {
      this.inspectResult = { ok: false, reason: 'The weights could not be inspected just now.' };
    } finally {
      this.busy = false;
      this.render();
    }
  }

  // -------------------------------------------------------------------------
  // The hover card: a garment's whole phrase, and why a piece is barred
  // -------------------------------------------------------------------------

  private onHover(e: Event): void {
    const row = (e.target as HTMLElement | null)?.closest('[data-tip]') as HTMLElement | null;
    if (!row) {
      this.hideTip();
      return;
    }
    if (this.tip.dataset.for === row.dataset.full + '|' + row.dataset.why && this.tip.classList.contains('on')) return;
    const full = row.dataset.full ?? '';
    const why = row.dataset.why ?? '';
    if (!full && !why) {
      this.hideTip();
      return;
    }
    this.tip.dataset.for = full + '|' + why;
    this.tip.innerHTML = (full ? `<p>${esc(full)}</p>` : '') + (why ? `<p class="sp-tip-why">${esc(why)}</p>` : '');
    this.tip.classList.add('on');
    // Below the row, else above it; #ui is zoomed by the UI scale, so screen pixels become the
    // box's own units (uiZoom).
    const r = row.getBoundingClientRect();
    const z = zoomOf(this.tip);
    const w = this.tip.offsetWidth;
    const h = this.tip.offsetHeight;
    const vw = window.innerWidth / z;
    const vh = window.innerHeight / z;
    let x = r.left / z + 8;
    let y = r.bottom / z + 4;
    if (y + h > vh - 8) y = r.top / z - h - 4;
    x = Math.max(8, Math.min(vw - w - 8, x));
    y = Math.max(8, Math.min(vh - h - 8, y));
    this.tip.style.left = `${x.toFixed(1)}px`;
    this.tip.style.top = `${y.toFixed(1)}px`;
  }

  private hideTip(): void {
    this.tip.classList.remove('on');
    this.tip.dataset.for = '';
  }
}

const PARAM_WORDS: Record<string, string> = {
  len: 'Length', neck: 'Neck', neckline: 'Neckline', fit: 'Fit', fitting: 'Fitting', collar: 'Collar',
};

/** One rung of the picker. `off`: barred (shown greyed, `sub` its reason, not clickable). */
function optHtml(axis: string, value: string, label: string, on: boolean, sub = '', off = false): string {
  return `<button type="button" class="sp-opt${on ? ' on' : ''}" data-act="opt" data-ax="${esc(axis)}" data-v="${esc(value)}" aria-pressed="${on}"${off ? ' disabled' : ''}>` +
    `<span class="sp-optl">${esc(cap(label))}</span>${sub ? `<span class="sp-opts">${esc(sub)}</span>` : ''}</button>`;
}

function groupHtml(label: string, inner: string): string {
  return `<section class="sp-group">${label ? `<div class="sp-gh">${esc(label)}</div>` : ''}<div class="sp-opts-grid">${inner}</div></section>`;
}

function possessive(p?: string | null): string {
  const k = (p ?? '').toLowerCase();
  if (k === 'he' || k === 'his') return 'His';
  if (k === 'she' || k === 'her') return 'Her';
  return 'Their';
}

function cap(s: string): string {
  const t = (s ?? '').trim();
  return t ? t[0].toUpperCase() + t.slice(1) : t;
}

function sentence(s: string): string {
  const t = cap(s);
  return t && !/[.!?…]$/.test(t) ? `${t}.` : t;
}
