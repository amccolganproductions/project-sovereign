import type { BackendAPI, ChamberSearch, FoundLetter, KnownCase, SearchFind } from '../net/BackendAPI';
import { cap, esc, ico } from './folioWindow';
import { clipLine } from './caseLines';
import { iconSvg } from './icons';
import { zFloat, type ZHandle } from './zorder';

/**
 * SEARCH THIS CHAMBER (cases C6b, plan §10p Client) - the lord, in another's
 * chamber of his keep, turns it over: what lies about and what they own (a
 * planted thing looks exactly as a kept one), the garments in their chest,
 * their newest letters, and the coin in their strongbox - counted, never
 * taken (strongbox coin does not move).
 *
 * THE MATTER IS CHOSEN FIRST, AND THE SEARCH RUNS ONCE: a search with no
 * cause is a wrong (C6c `unlawful_search`, unless something tied to the case
 * is found or an owner is accused / a suspect), so nothing is searched before
 * he says on which matter - his only open case is taken as said; with several
 * or none he is asked, and told a search without cause wrongs the owner. A
 * re-search under another matter could mint that wrong, so the matter then
 * stands for this open.
 *
 * POST /api/cases/search lists it. With a matter, a thing that bears on its
 * deed is marked so, and it and the strongbox's coin are set on the case by
 * the search itself. Per thing: "Put it on the case" (a finding by the lord)
 * and "Take it". A letter's "Read it" opens the Letters window on it as it
 * lies. Every answer's line is the panel's narration; a refusal (HTTP 400,
 * `detail` the reason) is shown as said.
 *
 * Mounted in #ui (the UI scale's zoom reaches it): px and var(--vw) / var(--vh)
 * sizes only. Esc closes it (MenuManager lists .srch-panel).
 */

interface OpenOpts {
  /** Open the Letters window on a found letter, read as it lies. */
  readLetter?: (r: FoundLetter) => void;
  /** A line for the chronicle (a thing taken). */
  onLine?: (text: string) => void;
}

/** The case states a search can still serve (a tried case is done). */
const OPEN_STATES = new Set(['inquiry', 'accused', 'bound_over']);
const NO_CAUSE = 'Without cause, a search wrongs the one whose chamber it is.';

/** The reason a refused POST carries (FastAPI `detail`: a string, or a narration). */
export function refusalOf(err: unknown, dflt: string): string {
  const d = (err as { detail?: unknown } | null)?.detail;
  if (typeof d === 'string' && d.trim()) return d.trim();
  const n = (d as { narration?: unknown } | null)?.narration;
  return typeof n === 'string' && n.trim() ? n.trim() : dflt;
}

const poss = (name: string): string => `${name || 'someone'}’s`;

let instance: SearchPanel | null = null;
export function searchPanel(): SearchPanel {
  instance ??= new SearchPanel();
  return instance;
}
/** Close the panel once the lord no longer stands in the chamber it shows. */
export function searchLeftUnless(roomId: string): void {
  if (instance?.isOpen && instance.roomId !== roomId) instance.close();
}

export class SearchPanel {
  readonly root: HTMLElement;
  private readonly title: HTMLElement;
  private readonly sub: HTMLElement;
  private readonly body: HTMLElement;
  private readonly said: HTMLElement;
  private readonly z: ZHandle;
  private api: BackendAPI | null = null;
  private opts: OpenOpts = {};
  roomId = '';
  private roomName = '';
  private caseId = '';
  private cases: KnownCase[] = [];
  /** Waiting for him to say on which matter he searches (nothing searched yet). */
  private asking = false;
  private view: ChamberSearch | null = null;
  private refusal = '';
  private lines: { text: string; ok: boolean }[] = [];
  /** `case|item` set on a case this open; things taken this open. */
  private readonly onCase = new Set<string>();
  private readonly taken = new Set<string>();
  private busy = false;
  private seq = 0;

  constructor(parent: HTMLElement = document.getElementById('ui') ?? document.body) {
    this.root = document.createElement('div');
    this.root.className = 'srch-panel fo-frame';
    this.root.style.display = 'none';
    this.root.setAttribute('role', 'dialog');
    this.root.innerHTML =
      `<span class="fo-corner fo-corner-l" aria-hidden="true">${iconSvg('flourish')}</span>` +
      `<span class="fo-corner fo-corner-r" aria-hidden="true">${iconSvg('flourish')}</span>` +
      `<div class="srch-head"><span class="srch-ico">${iconSvg('hand')}</span><span class="srch-ttl"></span></div>` +
      '<div class="srch-sub fo-sub"></div>' +
      `<div class="fo-div">${ico('lozenge')}</div>` +
      '<div class="srch-body"></div>' +
      '<div class="srch-said" aria-live="polite"></div>' +
      '<div class="srch-foot"><button type="button" class="fs-chip" data-act="close">Leave it be</button></div>';
    parent.appendChild(this.root);
    const q = (s: string): HTMLElement => this.root.querySelector(s) as HTMLElement;
    this.title = q('.srch-ttl');
    this.sub = q('.srch-sub');
    this.body = q('.srch-body');
    this.said = q('.srch-said');
    this.z = zFloat(this.root);
    this.root.addEventListener('click', (e) => {
      const el = (e.target as HTMLElement | null)?.closest<HTMLElement>('[data-act]');
      if (el && !(el as HTMLButtonElement).disabled) this.act(el.dataset);
    });
    window.addEventListener('keydown', (e) => {
      if (
        e.key !== 'Escape'
        || !this.isOpen
        || document.body.classList.contains('menu-open')
        || document.body.classList.contains('map-overlay-open')
      ) return;
      e.stopPropagation();
      this.close();
    }, true);
  }

  get isOpen(): boolean {
    return this.root.style.display !== 'none';
  }

  /** Search the chamber `roomId` (`name` as the room names it) the lord stands in. */
  open(api: BackendAPI, roomId: string, name: string, opts: OpenOpts = {}): void {
    this.api = api;
    this.opts = opts;
    this.roomId = roomId;
    this.roomName = name;
    this.asking = false;
    this.view = null;
    this.refusal = '';
    this.lines = [];
    this.onCase.clear();
    this.taken.clear();
    this.cases = [];
    this.caseId = '';
    this.busy = false;
    this.root.style.display = '';
    this.z.raise();
    this.paint();
    const mine = ++this.seq;
    void (async () => {
      try {
        const r = await api.casesKnown();
        this.cases = (r.cases ?? []).filter((c) => OPEN_STATES.has(c.state));
      } catch (err) {
        console.warn('[search] cases unread:', err);
      }
      if (mine !== this.seq) return;
      // His only open matter is the one he searches on; with several, or none, he says.
      if (this.cases.length === 1) {
        this.caseId = this.cases[0].case_id;
        await this.search(mine);
      } else {
        this.asking = true;
        this.paint();
      }
    })();
  }

  close(): void {
    if (!this.isOpen) return;
    this.root.style.display = 'none';
    this.seq++;
    this.busy = false;
  }

  private async search(mine: number): Promise<void> {
    const api = this.api;
    if (!api) return;
    this.busy = true;
    this.paint();
    try {
      const v = await api.searchChamber(this.roomId, this.caseId);
      if (mine !== this.seq) return;
      this.view = v;
      this.refusal = '';
      this.caseId = v.case_id || ''; // the server takes only a case he holds
      // What the search itself set on the case: every tied thing (not a letter).
      if (v.case_id && (v.found ?? []).includes('item')) {
        for (const it of v.items) if (it.tied && it.kind !== 'letter') this.onCase.add(`${v.case_id}|${it.id}`);
      }
    } catch (err) {
      if (mine !== this.seq) return;
      this.view = null;
      this.refusal = refusalOf(err, 'You cannot search here.');
    }
    this.busy = false;
    this.paint();
  }

  private say(text: string, ok: boolean): void {
    if (!text) return;
    this.lines = [...this.lines, { text, ok }].slice(-3);
  }

  private act(d: DOMStringMap): void {
    if (d.act === 'close') {
      this.close();
      return;
    }
    if (this.busy) return;
    if (d.act === 'case' || d.act === 'search') { // the matter said: the one search runs
      if (!this.asking) return;
      this.asking = false;
      this.caseId = d.act === 'case' ? d.case ?? '' : '';
      void this.search(++this.seq);
      return;
    }
    const it = this.view?.items.find((x) => x.id === d.id);
    if (!it) return;
    if (d.act === 'put') void this.run(() => this.put(it));
    else if (d.act === 'take') void this.run(() => this.take(it));
    else if (d.act === 'read') void this.run(() => this.read(it));
  }

  /** One act at a time; a late answer from a closed or re-opened panel is dropped. */
  private async run(fn: () => Promise<void>): Promise<void> {
    const mine = this.seq;
    this.busy = true;
    this.paint();
    try {
      await fn();
    } catch (err) {
      if (mine === this.seq) this.say(refusalOf(err, 'It cannot be done.'), false);
    }
    if (mine !== this.seq) return;
    this.busy = false;
    this.paint();
  }

  private async put(it: SearchFind): Promise<void> {
    const api = this.api;
    const k = `${this.caseId}|${it.id}`;
    if (!api || !this.caseId || this.onCase.has(k)) return;
    const r = await api.caseEvidence(this.caseId, it.id, this.roomId);
    this.onCase.add(k);
    this.say(r.line, true);
  }

  private async take(it: SearchFind): Promise<void> {
    const api = this.api;
    if (!api) return;
    const r = await api.searchTake(it.id, this.caseId, this.roomId);
    this.taken.add(it.id);
    this.say(r.line, true);
    if (r.line) this.opts.onLine?.(r.line);
    window.dispatchEvent(new Event('sovereign:tick')); // the pack and the HUD repaint
  }

  private async read(it: SearchFind): Promise<void> {
    const api = this.api;
    if (!api) return;
    const r = await api.searchLetter(it.id, this.roomId);
    if (r.refused) this.say(r.narration || 'You cannot make it out.', false);
    else this.opts.readLetter?.(r);
  }

  // ---- drawing --------------------------------------------------------------

  private paint(): void {
    const v = this.view;
    const name = cap(v?.room_name || this.roomName || 'the chamber');
    this.title.textContent = name;
    this.root.setAttribute('aria-label', `Search ${name}`);
    const names = (v?.owners ?? []).map((o) => o.name || 'someone');
    const and = (xs: string[]): string => (xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}`);
    this.sub.textContent = !names.length ? ''
      : names.length < 3 ? `${cap(and(names.map(poss)))} things are kept here.`
        : `The things of ${and(names)} are kept here.`;
    let html = this.matterHtml();
    if (this.refusal) {
      html += `<div class="srch-empty srch-no">${esc(this.refusal)}</div>`;
    } else if (this.asking) {
      // nothing searched yet: the ask above is the page
    } else if (!v) {
      html += '<div class="srch-empty">You turn the chamber over…</div>';
    } else {
      const many = v.owners.length > 1;
      const tiedFirst = (a: SearchFind, b: SearchFind): number => Number(b.tied) - Number(a.tied);
      const things = v.items.filter((x) => x.kind !== 'letter').sort(tiedFirst);
      const letters = v.items.filter((x) => x.kind === 'letter').sort(tiedFirst);
      if (things.length) {
        html += `<section class="srch-sec"><div class="srch-h">${ico('hand')}<span>Among their things</span></div>` +
          things.map((x) => this.rowHtml(x, many)).join('') + '</section>';
      }
      if (letters.length) {
        html += `<section class="srch-sec"><div class="srch-h">${ico('letter')}<span>Letters</span></div>` +
          letters.map((x) => this.rowHtml(x, many)).join('') + '</section>';
      }
      if (v.box) {
        const coin = v.box.coin > 0 ? `holds ${v.box.coin_words}` : 'is empty';
        const noted = v.case_id && (v.found ?? []).includes('box') ? ' It is noted on the case.' : '';
        html += `<section class="srch-sec"><div class="srch-h">${ico('purse')}<span>The strongbox</span></div>` +
          `<p class="srch-box">${esc(`${cap(poss(v.box.owner_name))} strongbox ${coin}.`)}</p>` +
          `<p class="srch-hint">${esc(`You count it and leave it where it lies.${noted}`)}</p></section>`;
      }
      if (!things.length && !letters.length && !v.box) {
        html += '<div class="srch-empty">Nothing here is worth the noting.</div>';
      }
    }
    const keep = this.body.scrollTop;
    this.body.innerHTML = html;
    this.body.scrollTop = keep;
    this.said.innerHTML = this.lines
      .map((l) => `<div class="srch-ln${l.ok ? '' : ' srch-no'}">${esc(l.text)}</div>`).join('');
  }

  /** Asking: on which of his open matters (or none) he searches. Searched: the matter it was. */
  private matterHtml(): string {
    if (this.refusal) return '';
    if (this.asking) {
      const dis = this.busy ? ' disabled' : '';
      const chips = this.cases.map((c) => `<button type="button" class="pmw-mark srch-case" data-act="case"` +
        ` data-case="${esc(c.case_id)}" title="${esc(cap(c.label || ''))}"${dis}>` +
        `${esc(clipLine(cap(c.label || 'a matter'), 40))}</button>`).join('');
      return '<div class="srch-ask">' +
        `<p class="srch-ask-h">${this.cases.length ? 'On which matter do you search?' : 'You hold no open matter.'}</p>` +
        (chips ? `<div class="srch-cases">${chips}</div>` : '') +
        `<p class="srch-hint">${esc(NO_CAUSE)}</p>` +
        `<button type="button" class="pmw-mark srch-case" data-act="search"${dis}>` +
        `${this.cases.length ? 'Search on no matter' : 'Search it all the same'}</button></div>`;
    }
    const c = this.cases.find((x) => x.case_id === this.caseId);
    if (!c || !this.view) return '';
    return '<div class="srch-cases"><span class="srch-cases-h">On the matter of</span>' +
      `<span class="srch-matter">${esc(cap(c.label || 'a matter'))}</span>` +
      '<span class="srch-hint">What bears on it is marked, and set on the case as you find it.</span></div>';
  }

  private rowHtml(x: SearchFind, many: boolean): string {
    const taken = this.taken.has(x.id);
    const on = !!this.caseId && this.onCase.has(`${this.caseId}|${x.id}`);
    const tied = !!this.caseId && x.tied;
    const meta = [many ? poss(x.owner_name) : '', x.kind === 'garment' ? 'kept in the chest' : ''].filter(Boolean).join(' · ');
    const dis = this.busy ? ' disabled' : '';
    const btn = (act: string, label: string, tip = ''): string =>
      `<button type="button" class="pmw-mark srch-btn" data-act="${act}" data-id="${esc(x.id)}"` +
      `${tip ? ` title="${esc(tip)}"` : ''}${dis}>${label}</button>`;
    let acts = '';
    if (x.kind === 'letter') acts += btn('read', 'Read it');
    if (this.caseId && !taken) acts += on ? '<span class="srch-done">On the case</span>' : btn('put', 'Put it on the case');
    acts += taken ? '<span class="srch-done">Taken</span>'
      : btn('take', 'Take it', this.caseId && !on ? 'Taken, it is no longer here to put on the case: put it there first if it bears on the matter.' : '');
    return `<div class="srch-row${tied ? ' srch-tied' : ''}${taken ? ' srch-gone' : ''}">` +
      `<div class="srch-words"><span class="srch-name">${esc(cap(x.name || 'A thing'))}</span>` +
      (x.kind === 'letter' && x.gist ? `<span class="srch-gist">${esc(x.gist)}</span>` : '') +
      (meta ? `<span class="srch-meta">${esc(cap(meta))}</span>` : '') +
      (tied ? '<span class="srch-tie">Touches the matter</span>' : '') +
      `</div><div class="srch-acts">${acts}</div></div>`;
  }
}
