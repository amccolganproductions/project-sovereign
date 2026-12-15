import '../style/towns-drill.css';
import type {
  LayoutBuilding,
  PlayerWalkPeek,
  TownsBookCity,
  TownsBookHead,
  TownsBookPerson,
  TownsBookPlace,
  TownsBookReport,
  TownsBookView,
  TownsBuilding,
  TownsPlaceView,
  TownsSoul,
  TownsWorks,
} from '../net/BackendAPI';
import { fmtLSD } from '../core/money';
import { TOWN_GROUPS, townTradeOf, slotCalled, type TownGroup, type TownTrade } from '../render/townTrades';
import { tradeIcon } from '../render/townEmblems';
import { CalendarSheet } from './CalendarSheet';
import { goToWorkSite, workDoesHtml, workSiteBtnHtml, words as stewardWords, type ActiveWorkVisit } from './EconomyPanel';
import { FolioWindow, esc, faceSlot, ico } from './folioWindow';
import { ICONS } from './icons';
import { FORTUNE_WORD, fortuneNote, fortuneSentence } from './townFortune';
import { workArt } from './workArt';

/**
 * THE TOWNS BOOK (Living Towns; owner 2026-11-09: "top-level, closely linked to the other
 * books. Figures are REPORTED and DATED").
 *
 *   LEFT PAGE  — the towns and villages of the lord's seat county, the seat first: each one's
 *                kind, its head's style (and name, when the lord knows it), and a mark when the
 *                last account says its head was robbed on the road.
 *   RIGHT PAGE — the chosen place: its head (a door to his dossier) and since when; the render
 *                as its head accounted for it, the month before, a robbery; its market day; its
 *                liberties (the market, the fair, the choice of its reeve, the farm of its render:
 *                held by custom or by the lord's charter, or refused); and the doors out to the
 *                county's account and the calendar.
 *
 * THE LORD IS NOT OMNISCIENT. Every sum here is what a named head told him on a named day
 * (db/towns_book.py reads finance state["town_reports"]); what a reeve kept back is simply not
 * in his account, and never reaches this window. The book is an index, never a second store.
 *
 * THE DRILL-INS (Towns missing pieces B10, 2026-11-12). The right page is in LEAVES, one thing at a
 * time (the owner's folio bar: a calm page, never one long scroll): the town itself (above); its
 * people (the head's household and the town's notables, each face a door to the dossier, a soul
 * whose name he was never told drawn as a stranger in the street); its places (the signs over its
 * doors, the in-town directory's own groups and emblems, a keeper named only when known); its
 * matters (the docket's cards that belong to the place, each opening the Matters window on it);
 * and its works (the COUNTY's: one at a time, so the page says plainly when the builders are at
 * another; only this kind of place's works, never the castle's; ordered by the Economy book's own
 * call, a two-step chip with the first instalment on it). Read from GET /api/towns/place/<id>
 * when the place is chosen.
 */

export interface TownsLinks {
  dossier?: (cid: string) => void;
  economy?: () => void;
}

type Leaf = 'town' | 'people' | 'places' | 'matters' | 'works';

const LEAVES: { id: Leaf; label: string; icon: string }[] = [
  { id: 'town', label: 'The town', icon: 'town' },
  { id: 'people', label: 'People', icon: 'known' },
  { id: 'places', label: 'Places', icon: 'house' },
  { id: 'matters', label: 'Matters', icon: 'scroll' },
  { id: 'works', label: 'Works', icon: 'work' },
];

type FixtureHost = Window & {
  __townsFixture?: (view: TownsBookView, id?: string, drills?: Record<string, TownsPlaceView>, leaf?: Leaf) => void;
};

/** "Reeve Aldric", or "the Reeve" when the lord does not know his name. */
const headWords = (style: string, name: string): string => (name ? `${style} ${name}` : `the ${style}`);

/** What the page calls the place in a sentence. */
const placeWord = (kind: string): string => (kind === 'Village' ? 'village' : kind === 'City' ? 'city' : 'town');

const cap = (s: string): string => (s ? s[0].toUpperCase() + s.slice(1) : s);

/** The drill-ins are refetched at most this often while the clock runs (ms of real time). */
const DRILL_STALE_MS = 15_000;

export class TownsPanel extends FolioWindow {
  links: TownsLinks = {};

  private view: TownsBookView | null = null;
  private failed = false;
  private pick = '';
  private fixtureMode = false;
  private leaf: Leaf = 'town';
  /** The drill-ins read per place, and when (performance.now()). */
  private readonly drills = new Map<string, { v: TownsPlaceView; at: number }>();
  private drillFailed = '';
  private drillLoading = '';
  /** Bumped on every drill read: only the newest read's answer is painted. */
  private drillReq = 0;
  private walkPeeks = new Map<string, PlayerWalkPeek | null>();
  private walkPending = new Set<string>();

  constructor(parent: HTMLElement) {
    super(parent, { cls: 'towns-panel', prefix: 'tw', label: 'The Towns', kicker: 'The Towns' });
    // The live smoke's door: feed a captured /api/towns/book payload (and, for the leaves, captured
    // /api/towns/place/<id> payloads) and the book draws it.
    (window as FixtureHost).__townsFixture = (view, id, drills, leaf) => {
      this.show();
      this.seq++;
      this.fixtureMode = true;
      this.view = view;
      this.failed = false;
      this.drills.clear();
      for (const [k, v] of Object.entries(drills ?? {})) this.drills.set(k, { v, at: Number.POSITIVE_INFINITY });
      if (id) this.pick = id;
      if (leaf) this.leaf = leaf;
      this.settlePick();
      this.paint();
    };
    // The clock moved: an account day may have come, or a head been lost.
    window.addEventListener('sovereign:tick', () => {
      if (!this.isOpen() || this.fixtureMode) return;
      void this.load();
      const d = this.drills.get(this.pick);
      if (d && performance.now() - d.at > DRILL_STALE_MS) void this.loadDrill(this.pick);
    });
  }

  toggle(): void {
    if (this.isOpen()) this.close();
    else this.open();
  }

  open(id?: string): void {
    if (!this.api) return;
    this.fixtureMode = false;
    this.show();
    if (id) this.pick = id;
    // a book opened afresh reads its places afresh
    this.drills.clear();
    this.walkPeeks.clear();
    this.walkPending.clear();
    this.drillFailed = '';
    this.drillLoading = '';
    const mine = ++this.seq;
    this.paint();
    void this.load(mine);
  }

  /** Read the chosen place's drill-ins (one in flight per place unless `force`; a late answer for a
   *  place no longer chosen is kept for when it is chosen again). `force` (after a work order) reads
   *  again even with a read in flight, and that older read's answer - taken before the order - is
   *  then dropped (the bench caught a clock tick's read repainting the page as if nothing was begun). */
  private async loadDrill(id: string, force = false): Promise<void> {
    if (!this.api || !id || this.fixtureMode || (!force && this.drillLoading === id)) return;
    this.drillLoading = id;
    const mine = this.seq;
    const req = ++this.drillReq;
    try {
      const v = await this.api.townsPlace(id);
      if (mine !== this.seq || req !== this.drillReq) return;
      this.drills.set(id, { v, at: performance.now() });
      if (this.drillFailed === id) this.drillFailed = '';
    } catch (err) {
      console.warn('[towns] the place unread:', err);
      if (mine !== this.seq || req !== this.drillReq) return;
      if (!this.drills.has(id)) this.drillFailed = id;
    } finally {
      if (req === this.drillReq && this.drillLoading === id) this.drillLoading = '';
    }
    if (id === this.pick) this.paint();
  }

  private drill(): TownsPlaceView | null {
    return this.drills.get(this.pick)?.v ?? null;
  }

  private ensureWalkPeek(visitId: string | null | undefined): void {
    if (!visitId || visitId.startsWith('xing:') || !this.api || this.fixtureMode || this.walkPeeks.has(visitId) || this.walkPending.has(visitId)) return;
    const mine = this.seq;
    this.walkPending.add(visitId);
    void this.api.playerWalk(visitId)
      .then((peek) => {
        if (mine !== this.seq) return;
        this.walkPeeks.set(visitId, peek);
        if (this.isOpen() && this.leaf === 'works') this.paint();
      })
      .catch(() => {
        if (mine !== this.seq) return;
        this.walkPeeks.set(visitId, null);
      })
      .finally(() => {
        this.walkPending.delete(visitId);
      });
  }

  private async load(mine = this.seq): Promise<void> {
    if (!this.api) return;
    try {
      const v = await this.api.townsBook();
      if (mine !== this.seq) return;
      this.view = v;
      this.failed = false;
    } catch (err) {
      console.warn('[towns] the book unread:', err);
      if (mine !== this.seq) return;
      this.failed = !this.view;
    }
    this.settlePick();
    this.paint();
    if (this.pick && !this.drills.has(this.pick)) void this.loadDrill(this.pick);
  }

  /** The seat when nothing is chosen, or when the chosen place has left the county. */
  private settlePick(): void {
    const places = this.view?.places ?? [];
    if (!places.some((p) => p.id === this.pick)) this.pick = places[0]?.id ?? '';
  }

  private place(): TownsBookPlace | null {
    return this.view?.places.find((p) => p.id === this.pick) ?? null;
  }

  // -------------------------------------------------------------------------
  // Drawing
  // -------------------------------------------------------------------------

  private paint(): void {
    if (!this.isOpen()) return;
    const v = this.view;
    if (!v) {
      const msg = this.failed ? 'The reeves’ accounts are not to hand.' : 'The steward brings the reeves’ accounts…';
      this.setSub(msg);
      this.paintPage('left', `<div class="lw-wait">${esc(msg)}</div>`, false);
      this.paintPage('right', `<div class="lw-blank">${ico('town')}<div>${esc(msg)}</div></div>`, false);
      return;
    }
    if (!v.county) {
      this.setSub('You hold no seat');
      this.paintPage('left', '<div class="lw-quiet">You hold no seat, and no town answers to you.</div>', false);
      this.paintPage('right', `<div class="lw-blank">${ico('town')}<div>The towns and villages of your seat county are kept here, and what their reeves account for at the keep.</div></div>`, false);
      return;
    }
    const n = v.places.length;
    this.setSub(`${v.county.name} · ${n} ${n === 1 ? 'town or village' : 'towns and villages'} · ${v.today_s}`);
    this.paintPage('left', this.leftPage(v));
    this.paintPage('right', this.rightPage(v));
  }

  private leftPage(v: TownsBookView): string {
    let html = `<section class="lw-sec">${this.head('town', v.county?.name ?? 'Your county', v.places.length ? String(v.places.length) : '')}`;
    if (!v.places.length) {
      html += '<div class="lw-quiet">No town or village stands in your seat county.</div>';
    }
    for (const p of v.places) {
      const on = p.id === this.pick;
      const bits = [p.seat ? `${p.kind}, the seat` : p.kind];
      bits.push(p.head ? headWords(p.head.style, p.head.name) : 'no head');
      const fw = p.fortune ? FORTUNE_WORD[p.fortune.state] : undefined;
      if (fw) bits.push(fw.list);
      const robbed = (p.report?.robbed_d ?? 0) > 0;
      html +=
        `<button type="button" class="lw-row tw-row${on ? ' on' : ''}" data-act="pick" data-id="${esc(p.id)}">` +
        `<span class="tw-glyph">${ico(p.kind === 'Village' ? 'hamlet' : 'town')}</span>` +
        `<span class="lw-rn"><span class="lw-name">${esc(p.name)}</span><span class="lw-role">${esc(bits.join(' · '))}</span></span>` +
        (robbed
          ? `<span class="lw-eta tw-robbed" title="Robbed on the road at the last account">${ico('swords')}</span>`
          : '') +
        '</button>';
    }
    html += '</section>';
    // Before the first account day nobody has ridden in: the caption must not speak of a last ride.
    const anyReport = v.places.some((p) => !!p.report);
    html +=
      '<p class="tw-cap">' +
      (anyReport
        ? 'What each head accounted for when the reeves last rode in to the keep. The next account is struck on '
        : 'No head has yet accounted. The reeves first ride in to the keep on ') +
      `${esc(v.next_account.date_s)}.</p>`;
    return html;
  }

  private rightPage(v: TownsBookView): string {
    const p = this.place();
    if (!p) {
      return `<div class="lw-blank">${ico('town')}<div>Choose a town or village on the left.</div></div>`;
    }
    const h = p.head;
    let html =
      '<div class="lw-thead tw-thead">' +
      (h ? faceSlot(h.cid, h.name, 'lg', false) : `<span class="tw-bigglyph">${ico(p.kind === 'Village' ? 'hamlet' : 'town')}</span>`) +
      `<div class="lw-tn"><div class="lw-tname">${esc(p.name)}</div>` +
      `<div class="lw-ttitle">${esc(p.seat ? `${p.kind} · the seat of ${v.county?.name ?? 'the county'}` : p.kind)}</div></div>` +
      '</div>' + this.tabsHtml(p) + '<div class="tw-leaf fw-scroll">';
    if (this.leaf !== 'town') return html + this.drillLeaf(v, p) + '</div>';

    html += `<section class="cw-sec">${this.head('known', 'Its head')}${this.headHtml(h)}</section>`;
    html += this.characterHtml(p);
    html += this.fortuneHtml(p);
    html += `<section class="cw-sec">${this.head('coffers', 'The render')}${this.renderHtml(v, p.report, p)}</section>`;
    if (p.city) html += `<section class="cw-sec">${this.head('work', 'Quarters and guilds')}${this.cityHtml(p.city)}</section>`;

    html += `<section class="cw-sec">${this.head('haggle', 'Market')}`;
    if (p.market) {
      html +=
        `<p class="tw-line">Its market is kept on ${esc(p.market.weekday_s)}s. ` +
        (p.market.today ? 'It is held ' : 'The next: ') +
        `<button type="button" class="tw-link" data-act="calendar" data-day="${esc(p.market.next_day_iso)}" title="Open the calendar at that day">${p.market.today ? 'today' : esc(p.market.next_date_s)}</button>.</p>`;
    } else {
      html += '<div class="lw-quiet">No market is kept here.</div>';
    }
    if (p.rest) {
      html +=
        `<p class="tw-line">Day of rest: ${esc(p.rest.weekday_s)}, ` +
        (p.rest.full ? 'the shops shut.' : `the office at ${String(p.rest.hour).padStart(2, '0')}:00.`) + '</p>';
    }
    html += '</section>';

    html += this.libertiesHtml(p);

    html +=
      '<div class="tw-foot">' +
      (this.links.economy
        ? `<button type="button" class="tw-link" data-act="economy">${ico('coffers')}<span>The county’s account</span></button>`
        : '') +
      `<button type="button" class="tw-link" data-act="calendar">${ico('sun')}<span>The calendar</span></button>` +
      '</div>';
    return html + '</div>';
  }

  /** ITS CHARACTER (Q5): what the town lives by, whom it keeps holy, its custom - the dealt
   *  character's plain facts (towns_book `character_lines`), one quiet section. Nothing at all
   *  when the place has none to tell (an older server, a town not yet dealt). */
  private characterHtml(p: TownsBookPlace): string {
    const lines = (p.character_lines ?? []).map((l) => (typeof l === 'string' ? l.trim() : '')).filter(Boolean);
    if (!lines.length) return '';
    return `<section class="cw-sec">${this.head('town', 'Its character')}` +
      lines.map((l) => `<p class="tw-line">${esc(l)}</p>`).join('') + '</section>';
  }

  /** ITS FORTUNE (user 11-15): how the town fares this month and why, in one calm line - the state
   *  as a plain word and its reasons as a short sentence (townFortune.ts). Nothing at all before
   *  town_growth has stamped one (an old world, the first month). */
  private fortuneHtml(p: TownsBookPlace): string {
    const f = p.fortune ?? this.drill()?.fortune ?? null;
    if (!f || !FORTUNE_WORD[f.state]) return '';
    const why = fortuneSentence(f);
    const note = fortuneNote(f);
    return `<section class="cw-sec">${this.head('sun', 'Its fortune')}` +
      `<p class="tw-line"><span class="tw-fort is-${f.state.toLowerCase()}">${esc(FORTUNE_WORD[f.state].page)}.</span>` +
      `${why ? ` ${esc(why)}` : ''}</p>` +
      (note ? `<p class="tw-note">${esc(note)}</p>` : '') +
      '</section>';
  }

  // -------------------------------------------------------------------------
  // The leaves (B10)
  // -------------------------------------------------------------------------

  /** The leaf row: the town itself, then its people, places, matters and works. A count rides on
   *  the leaves that have one, once the place is read. */
  private tabsHtml(p: TownsBookPlace): string {
    const d = this.drill();
    const count = (l: Leaf): string => {
      if (!d) return '';
      if (l === 'people') return String(d.circle.household.length + d.circle.notables.length + (p.head ? 1 : 0));
      if (l === 'matters') return d.matters.length ? String(d.matters.length) : '';
      return '';
    };
    return (
      '<div class="rw-tabs tw-tabs"><div class="fo-cap" role="tablist">' +
      LEAVES.map((l) => {
        const n = count(l.id);
        return `<button type="button" role="tab" aria-selected="${this.leaf === l.id}" class="fo-copt${this.leaf === l.id ? ' on' : ''}" data-act="leaf" data-leaf="${l.id}">` +
          `${ico(l.icon)}<span>${esc(l.label)}</span>${n ? `<em class="tw-tabn">${esc(n)}</em>` : ''}</button>`;
      }).join('') +
      '</div></div>'
    );
  }

  private drillLeaf(v: TownsBookView, p: TownsBookPlace): string {
    const d = this.drill();
    if (!d) {
      const msg = this.drillFailed === p.id
        ? `Nothing more of ${p.name} is to hand just now.`
        : `The clerk turns to ${p.name}…`;
      return `<div class="lw-wait">${esc(msg)}</div>`;
    }
    switch (this.leaf) {
      case 'people':
        return this.peopleLeaf(p, d);
      case 'places':
        return this.placesLeaf(p, d);
      case 'matters':
        return this.mattersLeaf(p, d);
      case 'works':
        return this.worksLeaf(v, p, d);
      default:
        return '';
    }
  }

  /** One face of the circle: a door to the dossier. A soul whose name the lord was never told is
   *  drawn as he would see her in the street ("A baker"): no portrait, no name. */
  private soulHtml(cid: string, name: string, label: string, what: string): string {
    const inner =
      faceSlot(cid, name, '', false) +
      `<span class="tw-soult"><span class="tw-souln${name ? '' : ' unk'}">${esc(name || label)}</span>` +
      (what ? `<span class="tw-soulw">${esc(what)}</span>` : '') + '</span>';
    return this.links.dossier
      ? `<button type="button" class="tw-soul" data-act="dossier" data-cid="${esc(cid)}" title="Open the dossier">${inner}</button>`
      : `<div class="tw-soul">${inner}</div>`;
  }

  private peopleLeaf(p: TownsBookPlace, d: TownsPlaceView): string {
    const h = p.head;
    const byName = (xs: TownsSoul[]): TownsSoul[] => [...xs].sort((a, b) =>
      Number(b.known) - Number(a.known) || a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }));
    const household = byName(d.circle.household);
    const notables = byName(d.circle.notables);
    let html = `<section class="cw-sec">${this.head('known', h ? `The ${h.style.toLowerCase()} and the household` : 'The household')}`;
    if (!h && !household.length) {
      html += '<div class="lw-quiet">No one heads it just now.</div>';
    } else {
      html += '<div class="tw-souls">';
      if (h) {
        html += this.soulHtml(h.cid, h.name, `The ${h.style}`, h.name ? `the ${h.style.toLowerCase()}${h.since_s ? `, ${h.since_s}` : ''}` : (h.since_s || ''));
      }
      for (const s of household) html += this.soulHtml(s.cid, s.name, s.label, s.what);
      html += '</div>';
    }
    html += '</section>';
    html += `<section class="cw-sec">${this.head('council', `The ${placeWord(p.kind)}’s notables`)}`;
    html += notables.length
      ? `<div class="tw-souls">${notables.map((s) => this.soulHtml(s.cid, s.name, s.label, s.what)).join('')}</div>`
      : `<div class="lw-quiet">No one of note is known in ${esc(p.name)} yet.</div>`;
    html += '</section>';
    const strangers = [...household, ...notables].some((s: TownsSoul) => !s.known) || (h ? !h.name : false);
    if (strangers) {
      html += '<p class="tw-note">Those whose names you have not been told are set down as you would see them in the street.</p>';
    }
    return html;
  }

  private placesLeaf(p: TownsBookPlace, d: TownsPlaceView): string {
    const byGroup = new Map<TownGroup, { b: TownsBuilding; t: TownTrade; called: string }[]>();
    for (const b of d.places) {
      // the directory's own classifier, on the same fields the town's layout carries
      const slot = { name: b.name, kind: b.kind, title: b.title, district: b.district } as unknown as LayoutBuilding;
      const t = townTradeOf(slot);
      if (!t.working || !t.group) continue;
      if (!byGroup.has(t.group)) byGroup.set(t.group, []);
      byGroup.get(t.group)!.push({ b, t, called: slotCalled(slot) });
    }
    let html = '';
    for (const g of TOWN_GROUPS) {
      const list = byGroup.get(g);
      if (!list?.length) continue;
      list.sort((a, b) => a.called.localeCompare(b.called) || a.b.id.localeCompare(b.b.id));
      html += `<section class="cw-sec tw-pgroup"><div class="tw-quarter">${esc(g)}</div>`;
      for (const { b, t, called } of list) {
        const k = b.keeper;
        const keeper = k && k.known && k.name
          ? (this.links.dossier
            ? `kept by <button type="button" class="tw-link" data-act="dossier" data-cid="${esc(k.cid)}" title="Open the dossier">${esc(k.name)}</button>`
            : `kept by ${esc(k.name)}`)
          : '';
        const kind = t.kind.toLowerCase() === called.toLowerCase() ? '' : t.kind;
        html +=
          '<div class="tw-place">' +
          `<img class="tw-picon" alt="" src="${tradeIcon(t, 24, p.id)}">` +
          `<span class="tw-pt"><span class="tw-pn">${esc(called)}</span>` +
          (kind || keeper ? `<span class="tw-pk">${esc(kind)}${kind && keeper ? ' · ' : ''}${keeper}</span>` : '') +
          '</span></div>';
      }
      html += '</section>';
    }
    if (!html) {
      return `<div class="lw-quiet">No shop, workshop or hall stands in ${esc(p.name)} — only homes.</div>`;
    }
    return `<div class="tw-pcols">${html}</div>` +
      `<p class="tw-note">The signs over the doors of ${esc(p.name)}. In the ${placeWord(p.kind)} itself, its places card shows the way to each.</p>`;
  }

  private mattersLeaf(p: TownsBookPlace, d: TownsPlaceView): string {
    if (!d.matters.length) {
      return `<div class="lw-quiet">Nothing of ${esc(p.name)}’s waits before you.</div>`;
    }
    let html = `<section class="cw-sec">${this.head('scroll', 'Before you', String(d.matters.length))}`;
    for (const m of d.matters) {
      const sub = [m.source_label, m.due_s ? `by ${m.due_s}` : ''].filter(Boolean).join(' · ');
      html +=
        `<button type="button" class="tw-matter" data-act="matter" data-id="${esc(m.id)}" title="Open it among your matters">` +
        // a docket glyph the folio's icon set lacks ('seal', 'scales') falls back to the scroll
        `<span class="tw-mglyph">${ico(m.glyph && ICONS[m.glyph] ? m.glyph : 'scroll')}</span>` +
        `<span class="tw-mt"><span class="tw-ml">${esc(m.line)}</span>${sub ? `<span class="tw-ms">${esc(sub)}</span>` : ''}</span>` +
        `<span class="tw-mgo">${ico('chevron-right')}</span></button>`;
    }
    return html + '</section><p class="tw-note">Each is answered among your matters, where the rest of your business waits.</p>';
  }

  private worksLeaf(v: TownsBookView, p: TownsBookPlace, d: TownsPlaceView): string {
    const w: TownsWorks = d.works;
    const county = v.county?.name ?? 'the county';
    const where = placeWord(p.kind);
    let html = `<p class="tw-note tw-wintro">Works are raised by the county’s builders, one at a time for all of ${esc(county)}. Here, the works of a ${where}.</p>`;

    if (w.active) {
      const a = w.active;
      const av = a as typeof a & ActiveWorkVisit;
      const visitId = av.visit_id ?? (a.key === 'toll_house' || av.place_id?.startsWith('xing:') ? null : (av.place_id || d.id));
      const placeName = av.place_name || d.name;
      this.ensureWalkPeek(visitId);
      const visitBtn = workSiteBtnHtml(visitId, placeName, av.slot_index, visitId ? this.walkPeeks.get(visitId) : undefined, this.busy);
      const pct = a.weeks > 0 ? Math.max(0, Math.min(100, Math.round((a.weeks_done / a.weeks) * 100))) : 0;
      html +=
        `<section class="cw-sec">${this.head('minute', `Building: the ${a.name}`, `${a.weeks_done} of ${a.weeks} weeks`)}` +
        `<div class="tw-wlive">${workArt(a.key) ? `<span class="tw-wart" aria-hidden="true">${workArt(a.key)}</span>` : ''}` +
        `<div class="tw-wlt"><div class="tw-bar"><span style="width:${pct}%"></span></div>` +
        (av.where_text ? `<p class="tw-line">Site: ${esc(cap(av.where_text))}.</p>` : '') +
        `<p class="tw-line">Paid ${esc(fmtLSD(a.paid_d))}; ${esc(fmtLSD(a.remaining_d))} still to pay.</p>` +
        workDoesHtml(a, a.key, 'tw-wd') +
        (a.stalled ? `<p class="tw-line tw-rob">${ico('warn')}<span>Idle: ${a.stalled} instalment${a.stalled > 1 ? 's' : ''} missed. Three in a row and it is abandoned.</span></p>` : '') +
        (visitBtn ? `<div class="tw-foot">${visitBtn}</div>` : '') +
        this.noteHtml(`work:${a.key}`) +
        '</div></div></section>';
    } else if (w.elsewhere) {
      const e = w.elsewhere as NonNullable<TownsWorks['elsewhere']> & ActiveWorkVisit;
      const eVisitId = e.visit_id ?? (e.key === 'toll_house' || e.place_id?.startsWith('xing:') ? null : (e.place_id ?? null));
      const ePlaceName = e.place_name || '';
      this.ensureWalkPeek(eVisitId);
      const eBtn = workSiteBtnHtml(eVisitId, ePlaceName, e.slot_index, eVisitId ? this.walkPeeks.get(eVisitId) : undefined, this.busy);
      html +=
        `<section class="cw-sec">${this.head('minute', 'The builders')}` +
        `<p class="tw-line">The county’s builders are at the ${esc(e.name)}${e.where_text ? ` (${esc(e.where_text)})` : ''}${e.weeks_left ? `, ${e.weeks_left} week${e.weeks_left === 1 ? '' : 's'} from done` : ''}. ` +
        `No other work can begin in ${esc(county)} until it is finished.</p>` +
        (eBtn ? `<div class="tw-foot">${eBtn}</div>` : '') +
        '</section>';
    }

    if (w.built.length) {
      html += `<section class="cw-sec">${this.head('keep', 'Standing')}`;
      for (const b of w.built) {
        // ruined (gives nothing) and in disrepair (gives half) are told apart, as the Economy book does (Neon #11)
        const worn = b.condition <= 0 ? ' <span class="tw-dim">(ruined: it gives nothing until mended)</span>'
          : b.effect_intact ? '' : ' <span class="tw-dim">(in disrepair: it gives half its worth)</span>';
        // a toll house stands at a crossing, not in the town: say which (WP-TOLL)
        const at = b.key === 'toll_house' && b.where_text ? ` <span class="tw-dim">${esc(b.where_text)}</span>` : '';
        html += `<p class="tw-line">The ${esc(b.name)}${at}${worn}</p>` + workDoesHtml(b, b.key, 'tw-wd', !b.effect_intact);
      }
      html += '</section>';
    }

    // the work in hand is not offered again; while the builders are busy, one line says so for all
    const offers = w.offers.filter((o) => o.key !== w.active?.key);
    const busy = !!(w.active || w.elsewhere);
    html += `<section class="cw-sec">${this.head('quill', busy ? 'Works to order when the builders are free' : 'Works you might order')}`;
    if (!offers.length) {
      html += `<div class="lw-quiet">No other work of a ${where} can be begun in ${esc(county)}.</div>`;
    } else if (w.active) {     // (builders elsewhere: their own section above says so)
      html += `<p class="tw-note">None can begin until work on the ${esc(w.active.name)} is done.</p>`;
    }
    for (const o of offers) {
      const k = `work:${o.key}`;
      const terms = [
        fmtLSD(o.cost_d),
        `${o.weeks} week${o.weeks === 1 ? '' : 's'}`,
        o.months > 1 ? `paid in ${o.months} instalments` : 'paid in full',
        o.corvee ? 'the villages’ labour' : '',
      ].filter(Boolean).join(' · ');
      // (the busy builders are said once, above; any other refusal is the row's own)
      const why = o.ok || (o.reason === 'already_active' && busy) ? '' : stewardWords(o.reason);
      html +=
        `<div class="tw-work${o.ok ? '' : ' off'}">` +
        (workArt(o.key) ? `<span class="tw-wart" aria-hidden="true">${workArt(o.key)}</span>` : `<span class="tw-wart"></span>`) +
        `<div class="tw-wt"><div class="tw-wn">The ${esc(o.name)}</div>` +
        (o.key === 'toll_house' && o.where_text ? `<div class="tw-wc">${esc(cap(o.where_text))}</div>` : '') +
        workDoesHtml(o, o.key, 'tw-wd') +
        `<div class="tw-wc">${esc(terms)}</div>` +
        (why ? `<div class="tw-wy">${esc(cap(why))}.</div>` : '') +
        this.noteHtml(k) +
        '</div>' +
        `<button type="button" class="tp-chip tw-wgo" data-act="work" data-key="${esc(o.key)}" data-first="${o.first_d}" ${o.ok && !this.busy && w.title_id ? '' : 'disabled'} ` +
        `title="${esc(o.months > 1 ? `Pay ${fmtLSD(o.first_d)} now, then an instalment each month as it rises` : `Pay ${fmtLSD(o.first_d)} now: the whole cost`)}">Order it · ${esc(fmtLSD(o.first_d))}</button>` +
        '</div>';
    }
    if (w.barred > 0) {
      html += `<p class="tw-note">${w.barred === 1 ? 'One other work' : `${w.barred} other works`} of a ${where} the land of ${esc(county)} does not allow.</p>`;
    }
    html += '</section>';
    if (this.links.economy) {
      html += `<div class="tw-foot"><button type="button" class="tw-link" data-act="economy">${ico('coffers')}<span>The county’s account</span></button></div>`;
    }
    return html;
  }

  /** A person of the city: a door to the dossier when the lord knows the name, else the office alone. */
  private personHtml(who: TownsBookPerson | null, office: string): string {
    if (!who) return `<span class="tw-dim">no ${esc(office)} stands</span>`;
    if (!who.known || !who.name) return `<span class="tw-dim">the ${esc(office)}, a name unknown to you</span>`;
    const name = esc(who.name);
    return this.links.dossier
      ? `<button type="button" class="tw-link" data-act="dossier" data-cid="${esc(who.cid)}" title="Open the dossier">${name}</button>`
      : name;
  }

  /** A city's quarters, each with the guilds that stand in it and the master of each; the Cathedral
   *  with its bishop in the Temple Quarter; the day the masters sit. */
  private cityHtml(c: TownsBookCity): string {
    let html = '';
    const bare: string[] = [];
    for (const q of c.quarters) {
      const temple = q.key === 'Temple' && c.cathedral;
      if (!q.guilds.length && !temple) {
        bare.push(q.name);
        continue;
      }
      html += `<div class="tw-quarter">${esc(q.name)}</div>`;
      if (temple && c.cathedral) {
        html += `<p class="tw-line tw-guild">${esc(c.cathedral.name)} · ${this.personHtml(c.cathedral.bishop, 'bishop')}</p>`;
      }
      for (const g of q.guilds) {
        html +=
          `<p class="tw-line tw-guild">The ${esc(g.name.toLowerCase())} · ` +
          `${g.master ? this.personHtml(g.master, 'master') : '<span class="tw-dim">no master yet</span>'}</p>`;
      }
    }
    if (bare.length) html += `<p class="tw-note">${esc(`${bare.join(' and ')}: houses and lanes.`.replace(/^the /, 'The '))}</p>`;
    if (c.sits) {
      html += `<p class="tw-note">${esc(`The masters sit in ${c.sits.hall} on ${c.sits.weekday_s}s.`)}</p>`;
    }
    return html || '<div class="lw-quiet">Nothing of its crafts is known yet.</div>';
  }

  /** The town's liberties: what the lord's charters (or old custom) give it, one line each. */
  private libertiesHtml(p: TownsBookPlace): string {
    const libs = p.liberties ?? [];
    if (!libs.length) return '';
    let html = `<section class="cw-sec">${this.head('scroll', 'Liberties')}`;
    for (const l of libs) {
      html +=
        `<p class="tw-lib${l.held ? '' : ' off'}"><span class="tw-libmark">${l.held ? '◆' : '◇'}</span>` +
        `<span class="tw-libname">${esc(l.label)}</span>` +
        (l.note ? `<span class="tw-libnote">${esc(l.note)}</span>` : '') +
        '</p>';
    }
    return html + '</section>';
  }

  private headHtml(h: TownsBookHead | null): string {
    if (!h) return '<div class="lw-quiet">No one heads it just now.</div>';
    const who = esc(headWords(h.style, h.name));
    const link = this.links.dossier
      ? `<button type="button" class="tw-link" data-act="dossier" data-cid="${esc(h.cid)}" title="Open the dossier">${who}</button>`
      : who;
    return `<p class="tw-line">${link}${h.since_s ? `, ${esc(h.since_s)}` : ''}.</p>` +
      (h.name ? '' : '<p class="tw-note">You do not know this one’s name.</p>');
  }

  private renderHtml(v: TownsBookView, r: TownsBookReport | null, p?: TownsBookPlace): string {
    if (!r) {
      return `<p class="tw-line">No account has been given yet. The reeves ride in on ${esc(v.next_account.date_s)}.</p>`;
    }
    const by = r.by_cid ? headWords(r.by_style, r.by_name) : '';
    const sum = r.render_d > 0 ? r.render_s : 'Nothing';
    let html =
      `<div class="tw-sum">${esc(sum)}</div>` +
      (r.by === 'seen'
        ? `<p class="tw-line">${esc(r.by_s || `seen with your own eyes, ${r.date_s}`)}.</p>`
        : `<p class="tw-line">${by ? `as ${esc(by)} accounted on ${esc(r.date_s)}` : `as accounted on ${esc(r.date_s)}`}.</p>`);
    // A head's account that is not what the lord saw: both, so the gap shows.
    const rep = p?.reported;
    if (r.by === 'seen' && rep && p?.seen) {
      const rb = rep.by_cid ? headWords(rep.by_style, rep.by_name) : '';
      html += `<p class="tw-line tw-rob"><span>${esc(rb ? `${rb} accounted` : 'The head accounted')} ` +
        `${esc(rep.render_d > 0 ? rep.render_s : 'nothing')} on ${esc(rep.date_s)}.</span></p>`;
    }
    if (r.prev_render_d != null) {
      const diff = r.render_d - r.prev_render_d;
      const change = diff > 0 ? `More by ${fmtLSD(diff)}.` : diff < 0 ? `Less by ${fmtLSD(-diff)}.` : 'The same as the month before.';
      html += `<p class="tw-line">The month before: ${esc(r.prev_render_s ?? '')}. ${esc(change)}</p>`;
    }
    if (r.robbed_d > 0) {
      html +=
        `<p class="tw-line tw-rob">${ico('swords')}<span>${esc(r.robbed_s)} was taken from ${esc(by || 'the carrier')} on the road.</span></p>`;
    }
    html += `<p class="tw-note">The reeves ride in again on ${esc(v.next_account.date_s)}.</p>`;
    return html;
  }

  // -------------------------------------------------------------------------
  // Acts — doors, and one order: a work, by the Economy book's own call
  // -------------------------------------------------------------------------

  protected onAct(el: HTMLElement, d: DOMStringMap): void {
    switch (d.act) {
      case 'pick':
        if (d.id && d.id !== this.pick) {
          this.pick = d.id;
          this.paint();
          if (!this.drills.has(d.id)) void this.loadDrill(d.id);
        }
        return;
      case 'leaf':
        if (d.leaf && d.leaf !== this.leaf) {
          this.leaf = d.leaf as Leaf;
          this.paint();
          const r = this.q<HTMLElement>('.tw-leaf');
          if (r) r.scrollTop = 0;
        }
        return;
      case 'matter':
        // the Matters window opens over the book, on that matter (UIOverlay's own door)
        if (d.id) window.dispatchEvent(new CustomEvent('sovereign:open-matters', { detail: { id: d.id } }));
        return;
      case 'work':
        void this.orderWork(el, d.key ?? '', Number(d.first) || 0);
        return;
      case 'work-visit':
      case 'work-plan': {
        if (!this.api) return;
        const visitId = d.visitId ?? '';
        const placeName = d.placeName ?? '';
        const slot = d.slot != null && d.slot !== '' ? Number(d.slot) : null;
        void goToWorkSite(this.api, this.pushEvent, () => this.close(), d.act === 'work-visit' ? 'visit' : 'plan', visitId, placeName, slot);
        return;
      }
      case 'dossier':
        if (d.cid) this.links.dossier?.(d.cid);
        return;
      case 'economy':
        this.links.economy?.();
        return;
      case 'calendar': {
        // The calendar sits below the books: this one steps aside for it (the appointment
        // composer's own door).
        const day = d.day;
        this.close();
        CalendarSheet.instance?.open(day ? { day } : {});
        return;
      }
      default:
        void el;
    }
  }

  /** Order a work of this place: a two-step chip (the first press arms it with the sum), then the
   *  Economy book's own POST /api/finance/work/start under the page's seal and county. The server
   *  checks it all again (the coin, the work in hand, the seal): the page is only a door. */
  private async orderWork(el: HTMLElement, key: string, first: number): Promise<void> {
    const d = this.drill();
    const id = this.pick;
    if (!this.api || !d || !key || this.busy || !d.works.title_id) return;
    if (!this.armed(el, `Again to pay ${fmtLSD(first)}`)) return;
    this.busy = true;
    const note = `work:${key}`;
    try {
      const offer = d.works.offers.find((o) => o.key === key);
      const r = await this.api.financeWorkStart(d.works.title_id, d.works.county_id, key, offer?.place_id ?? id);
      if (r.ok) {
        const paid = Number((r as { paid_d?: number }).paid_d ?? first);
        this.notes.set(note, { text: `Begun; ${fmtLSD(paid)} paid down.`, ok: true });
        window.dispatchEvent(new CustomEvent('sovereign:coin'));
      } else {
        this.notes.set(note, { text: `${cap(stewardWords(r.reason ?? r.error ?? 'failed'))}.`, ok: false });
      }
    } catch {
      this.notes.set(note, { text: 'The steward is not at the books.', ok: false });
    } finally {
      this.busy = false;
    }
    // works are the COUNTY's: every other place's page read before the order is stale now
    for (const k of [...this.drills.keys()]) if (k !== id) this.drills.delete(k);
    this.paint();
    await this.loadDrill(id, true);     // the work now in hand (or the page as it stands, on a refusal)
  }
}
