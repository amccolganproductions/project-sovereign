import type {
  BackendAPI,
  DebugBond,
  DebugBonds,
  DebugDump,
  DebugMemory,
  DebugMemoryAbout,
  DebugRel,
  DossierPayload,
  FaithSelfActs,
  FamilyTreePayload,
  HudNav,
  PortraitsStatus,
  TimelinePayload,
} from '../net/BackendAPI';
import { enableChartPan, fitChartToWidth, renderFamilyTree } from './FamilyTree';
import { settings } from '../core/settings';
import { sexedTraitName } from './traitNames';
import { fmtLSD } from '../core/money';
import { gotoNav } from './HUDBar';
import { herePlace, isHere, showHere } from '../core/placeHere';
import { SKILL_MID, renderRegardBars } from './regardBars';
import { ico } from './folioWindow';
import { isInfantAge } from '../core/ages';
import { watchPainters } from '../core/painters';
import { zFloat, type ZHandle } from './zorder';
import { shieldSvg } from './heraldry/index';
import { armsOf, armsTitle, houseLabel } from './heraldry/armsResolver';
import { personOrders, talkOrders, type PersonOrder } from './personOrders';
import { getSelectionText } from './textSelect';

/** The Deeds window's door (UIOverlay sets it): unfiltered, or on one soul,
 *  and on one deed. */
type DeedsDoor = Window & { __sovereignOpenDeeds?: (about?: string, deedId?: string) => void };

export interface DossierHooks {
  /** Open another character's dossier (family links are clickable). */
  onOpen?: (id: string) => void;
  /** The player's own cid, so his card is marked as HIS wherever it turns up
   *  on a family tree — on his brother's tree as surely as on his own. */
  youId?: string;
  /** bf1107 H-REQ-1 (user 11-06: "these faces need to open the dossier on the skills page"):
   *  the leaf to open on (the council's candidates open on 'standing', the skills). Taken
   *  once: a refresh of the same card keeps whatever leaf he turned to since. */
  tab?: DossierTab;
}

/** One row of the satchel's ordered view (showRows): a label, its value in
 *  words, and any small buttons of its own. */
export interface SheetRow {
  label: string;
  value: string;
  actions?: { label: string; title?: string; onClick: () => void }[];
}

/** The dossier's word when a paint is asked while the painters are already busy (neon #8). */
const AT_WORK = 'The painters are already at work. Try again once they have finished.';

const TIER_LABEL = ['Stranger', 'Acquaintance', 'Inner Circle'];

/** The sixteen things one soul can come to know of another (db/familiarity.py). */
const FACT_LABEL: Record<string, string> = {
  name: 'Their name',
  age: 'Their age',
  birthday: 'Their birthday',
  faith: 'Their faith',
  trade: 'Their trade',
  home: 'Where they live',
  kin: 'Their kin',
  trait: 'Their character',
  hidden_trait: 'What they keep hidden',
  goal: 'What they want',
  like: 'What pleases them',
  dislike: 'What vexes them',
  value: 'What they hold dear',
  never_would: 'What they would never do',
  wound: 'The old hurt',
  secret: 'Their secret',
  gold: 'Their coin',
  military_strength: 'Their levies',
  stress: 'Their bearing',
};

/** The five skills in the lord's words (skills.SKILLS). */
const SKILL_LABEL: Record<string, string> = {
  diplomacy: 'Diplomacy',
  martial: 'Martial',
  stewardship: 'Stewardship',
  intrigue: 'Intrigue',
  learning: 'Learning',
};

/** How it came to you. A thing you were TOLD is not a thing you know. */
const VIA_LABEL: Record<string, string> = {
  said: 'they told you',
  spoken: 'spoken aloud',
  known: 'you always knew',
  seeded: 'you always knew',
  gossip: 'by gossip',
  claimed: 'so you were told',
};

/**
 * The character card (M2, rebuilt for the HUD): a parchment modal over the
 * scene. All hidden information is masked SERVER-side (nulls arrive
 * pre-redacted from /api/character/{id}/dossier) — this component renders
 * whatever it is given and must never try to "unlock" anything client-side.
 * The legacy show() key/value view remains for the satchel.
 */
/** The dossier's four leaves (user, 2026-10-18). */
export type DossierTab = 'person' | 'look' | 'standing' | 'hearsay';
const TAB_META: Record<DossierTab, { label: string; icon: string }> = {
  person: { label: 'Person', icon: 'face' },
  look: { label: 'Look', icon: 'dress' },
  standing: { label: 'Standing', icon: 'sceptre' },
  hearsay: { label: 'Hearsay', icon: 'voice-whisper' },
};

export class CharacterCard {
  /** The leaf last opened, kept between cards: reading down a household you
   *  usually want the same leaf of each soul. */
  private static lastTab: DossierTab = 'person';
  private readonly root: HTMLElement;
  private readonly card: HTMLElement;
  private readonly body: HTMLElement;
  /** The portrait column. A SIBLING of the scrolling body, not a child of it, so
   *  the face stays put while the chronicle scrolls past it. */
  private readonly plateHost: HTMLElement;
  /** The favourite star, in the header: a control, not a label. */
  private readonly starHost: HTMLElement;
  private readonly title: HTMLElement;
  /** The portrait shown whole, over everything. Built on first use. */
  private lightbox: HTMLElement | null = null;
  private escLightbox: ((e: KeyboardEvent) => void) | null = null;
  /** The chronicler's intro sketch, shown on a scroll. Built on first use. */
  private introBox: HTMLElement | null = null;
  private escIntro: ((e: KeyboardEvent) => void) | null = null;
  private confirmBox: HTMLElement | null = null;
  private escConfirm: ((e: KeyboardEvent) => void) | null = null;
  private confirmResolve: ((v: 'yes' | 'alt' | 'cancel') => void) | null = null;
  private chooseBox: HTMLElement | null = null;
  private escChoose: ((e: KeyboardEvent) => void) | null = null;
  /** The pedigree chart, over the dossier. Built on first use. */
  private treeBox: HTMLElement | null = null;
  private escTree: ((e: KeyboardEvent) => void) | null = null;
  /** The years of one soul, over the dossier. Built on first use. */
  private timeBox: HTMLElement | null = null;
  private escTime: ((e: KeyboardEvent) => void) | null = null;
  /** The lord's own remembering, over his own dossier. Built on first use. */
  private memBox: HTMLElement | null = null;
  private escMem: ((e: KeyboardEvent) => void) | null = null;
  private introToken = 0;
  /** Bumped by every new dossier and every Back: a tree fetch that lands after
   *  the reader has moved on paints nothing. */
  private treeToken = 0;
  /** Bumped by every showDossier and close (neon #13, bugs-1121b D2): a reroll or
   *  painters' confirm begun on one soul never lands on another soul's card. */
  private dossierToken = 0;
  /** When the card last opened — the close() trace compares against it. */
  private openedAt = 0;
  /** The same guard for the timeline fetch. */
  private timeToken = 0;
  /** And for a Legitimise petition: a reply landing after the reader has
   *  moved to another soul must not redraw the wrong page. */
  private legitToken = 0;
  /** Set via connect(); enables the debug x-ray section when the toggle is on. */
  private api: BackendAPI | null = null;
  private readonly z: ZHandle;

  constructor(parent: HTMLElement) {
    this.root = document.createElement('div');
    this.root.className = 'char-card-veil';
    this.root.style.display = 'none';
    this.root.innerHTML = `
      <div class="char-card">
        <div class="cc-header">
          <span class="cc-title"></span>
          <span class="cc-header-tools"><span class="cc-star-host"></span><button class="cc-close">✕</button></span>
        </div>
        <div class="cc-columns">
          <div class="cc-plate-host"></div>
          <div class="cc-body"></div>
        </div>
      </div>`;
    parent.appendChild(this.root);
    this.z = zFloat(this.root);
    this.card = this.root.querySelector('.char-card') as HTMLElement;
    this.plateHost = this.root.querySelector('.cc-plate-host') as HTMLElement;
    this.starHost = this.root.querySelector('.cc-star-host') as HTMLElement;
    this.body = this.root.querySelector('.cc-body') as HTMLElement;
    this.title = this.root.querySelector('.cc-title') as HTMLElement;
    (this.root.querySelector('.cc-close') as HTMLButtonElement).addEventListener('click', () =>
      this.close(),
    );
    this.root.addEventListener('click', (e) => {
      if (e.target === this.root) this.close();
    });
    // Escape peels ONE layer, topmost first: an overlay (lightbox / scroll /
    // confirm — each closed by its own later-registered capture handler), then
    // the card itself. Never the HUD panel underneath: HUDBar defers while the
    // card is up, so cycling a family from the house panel costs no re-opening.
    window.addEventListener(
      'keydown',
      (e) => {
        if (e.key !== 'Escape' || !this.isOpen()) return;
        if (document.body.classList.contains('menu-open')) return;
        if (this.overlayOpen()) return; // the overlay's own handler takes it
        if ([...document.querySelectorAll<HTMLElement>('.ctx-menu, .radial-menu')].some((m) => m.style.display !== 'none')) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        this.close();
      },
      true,
    );
  }

  isOpen(): boolean {
    return this.root.style.display !== 'none';
  }

  /** The title of the card now showing ("Satchel", a soul's name), or null
   *  when none is up — so a caller can tell WHICH card is open before it
   *  re-reads one. */
  shownTitle(): string | null {
    return this.isOpen() ? (this.title.textContent ?? null) : null;
  }

  private overlayOpen(): boolean {
    const up = (box: HTMLElement | null): boolean => !!box && box.style.display !== 'none';
    return (
      up(this.lightbox) ||
      up(this.introBox) ||
      up(this.confirmBox) ||
      up(this.chooseBox) ||
      up(this.treeBox) ||
      up(this.timeBox) ||
      up(this.memBox)
    );
  }

  /**
   * Where an overlay hangs: the `#ui` root, the SAME host the card itself is
   * mounted in — never `document.body`.
   *
   * The HUD's zoom is `#ui { zoom: <uiScale> }` (theme.css). A box appended to
   * document.body sits OUTSIDE that box and is never zoomed, so at a 200%
   * display scale every lightbox — the pedigree, the years, the chronicler's
   * sketch, the portrait itself — drew at HALF the size of the card it opened
   * from. Inside `#ui` they inherit the zoom, and inherit the divided --vh/--vw
   * with it, so the `calc(N * var(--vh))` caps in theme.css stay honest.
   *
   * z-order still works: the lightboxes carry z-index 70 in theme.css and the
   * float band (ui/zorder) tops out below 60, so an overlay always sits above
   * the card it was opened from.
   */
  private overlayHost(): HTMLElement {
    return document.getElementById('ui') ?? this.root.parentElement ?? document.body;
  }

  /** A line-drawn icon for a header control, matching the ⓘ/↻ family. */
  /** The ledger behind the header pip, opened at the head of the page. */
  private toggleKnown(
    known: { key: string; via: string }[],
    missing: string[],
    soulRows?: DossierPayload['soul_rows'],
  ): void {
    const open = this.body.querySelector('.dossier-known');
    if (open) { open.remove(); return; }
    const add = (parent: HTMLElement, tag: 'div' | 'span', cls: string, text?: string): HTMLElement => {
      const el = document.createElement(tag);
      el.className = cls;
      if (text !== undefined) el.textContent = text;
      parent.appendChild(el);
      return el;
    };
    const box = document.createElement('div');
    box.className = 'dossier-known';
    const col = (title: string, rows: [string, string][]) => {
      const c = add(box, 'div', 'dossier-known-col');
      add(c, 'div', 'cc-section-title', title);
      if (!rows.length) add(c, 'div', 'dossier-dim', '—');
      for (const [k, v] of rows) {
        const r = add(c, 'div', 'dossier-fact');
        add(r, 'span', 'cc-key', k);
        if (v) add(r, 'span', 'cc-value dossier-dim', v);
      }
    };
    const secretRow = soulRows?.find((r) => r.key === 'secret');
    const secretText = secretRow?.text?.trim();
    col(
      'What you know',
      known.map((f) => {
        const label = FACT_LABEL[f.key] ?? f.key;
        const key = f.key === 'secret' && secretText ? `${label}: ${secretText}` : label;
        return [key, VIA_LABEL[f.via] ?? f.via];
      }),
    );
    col('Still to find out', missing.map((k) => [FACT_LABEL[k] ?? k, '']));
    // Just above the leaves, under the head (titles and traits stay on top).
    const tabs = this.body.querySelector('.dossier-tabrow, .dossier-leaves');
    if (tabs) this.body.insertBefore(box, tabs);
    else this.body.prepend(box);
  }

  /** Deal the leaves: a tab per leaf that holds anything, the remembered one open. */
  private wireTabs(row: HTMLElement, pane: Record<DossierTab, HTMLElement>): void {
    const order: DossierTab[] = ['person', 'look', 'standing', 'hearsay'];
    const live = order.filter((t) => pane[t].childElementCount > 0);
    for (const t of order) if (!live.includes(t)) pane[t].remove();
    if (live.length <= 1) {
      row.remove();
      return;
    }
    const btns = new Map<DossierTab, HTMLButtonElement>();
    const show = (t: DossierTab): void => {
      CharacterCard.lastTab = t;
      for (const o of live) {
        pane[o].hidden = o !== t;
        const b = btns.get(o)!;
        b.classList.toggle('active', o === t);
        b.setAttribute('aria-selected', String(o === t));
      }
    };
    for (const t of live) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'dossier-tab';
      b.setAttribute('role', 'tab');
      b.innerHTML = `${ico(TAB_META[t].icon)}<span>${TAB_META[t].label}</span>`;
      b.addEventListener('click', () => show(t));
      row.appendChild(b);
      btns.set(t, b);
    }
    show(live.includes(CharacterCard.lastTab) ? CharacterCard.lastTab : live[0]);
  }

  private static icon(paths: string): string {
    return (
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" ' +
      'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">' +
      paths +
      '</svg>'
    );
  }

  /**
   * The portrait, whole.
   *
   * The plate is `object-fit: cover` — it shows a CROP, because the card's column
   * is a different shape from the render. So clicking it is not a gimmick: it is
   * the only way to see the painting the world actually made, hem and all.
   *
   * Lives in the #ui root, above the card (which sits at z-index 40), so it is
   * not clipped by the card's `overflow: hidden`.
   */
  private openLightbox(src: string, alt: string): void {
    if (!this.lightbox) {
      this.lightbox = document.createElement('div');
      this.lightbox.className = 'cc-lightbox';
      this.lightbox.innerHTML = '<img alt="" /><div class="cc-lightbox-hint">Click anywhere to close</div>';
      this.lightbox.addEventListener('click', () => this.closeLightbox());
      this.overlayHost().appendChild(this.lightbox);
    }
    const img = this.lightbox.querySelector('img') as HTMLImageElement;
    img.src = src;
    img.alt = alt;
    this.lightbox.style.display = 'flex';

    // Escape must close the PORTRAIT, not the dossier under it — and must not
    // fall through to the tier/panel handlers either. Capture it, eat it, and
    // take the listener away again the moment the portrait is down.
    this.escLightbox = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopImmediatePropagation(); // no other window listener may also act
      this.closeLightbox();
    };
    window.addEventListener('keydown', this.escLightbox, true);
  }

  private closeLightbox(): void {
    if (this.lightbox) this.lightbox.style.display = 'none';
    if (this.escLightbox) {
      window.removeEventListener('keydown', this.escLightbox, true);
      this.escLightbox = null;
    }
  }

  /**
   * Reroll a soul's portrait: a new seed, a new face. This is not cheap — a
   * repaint hands the GPU to the painters, killing the dialogue model for a minute
   * or two — so it confirms first, then shows the same painters' veil a sleep-drain
   * shows, and swaps the new face in when the paint is done.
   */
  private async rerollPortrait(cid: string, name: string, btn: HTMLButtonElement): Promise<void> {
    if (!this.api || btn.disabled) return;
    const tok = this.dossierToken;
    const here = (): boolean => tok === this.dossierToken && this.isOpen();
    btn.disabled = true; // a second click while the status is asked is not a second reroll
    const only = await this.askPainters(
      name,
      'Their likeness will be thrown away and a new one painted. The painters ' +
        'need the GPU for a minute or two, and the world falls silent while ' +
        'they work.',
      'Paint anew',
      false,
    ).finally(() => { btn.disabled = false; });
    if (only === 'busy') return void this.painterNotice(AT_WORK);
    if (only === null) return;
    btn.disabled = true;
    const was = btn.textContent;
    btn.textContent = '…';
    try {
      const r = await this.api.rerollPortrait(cid, only);
      // neon #8: refused (the painters already at work) — say why, never wait on a veil
      // that is not painting this face.
      if (r.started === false) {
        if (here()) void this.painterNotice(r.painting ? AT_WORK : r.reason || 'The painters could not be started just now.');
        return;
      }
      // drain_async runs on a background slot, so `painting` flips true a beat
      // after the POST returns — wait for it before the veil, or watchPainters
      // would see "not painting" and return at once.
      for (let i = 0; i < 12; i++) {
        const s = await this.api.portraitsStatus().catch(() => null);
        if (s?.painting) break;
        await new Promise((r) => setTimeout(r, 800));
      }
      await watchPainters(this.api); // the veil, polled to completion
      // neon #13: another soul's card is up now - no chooser or face swap over it (the new
      // face stands; the archive lingers till this soul's next reroll).
      if (!here()) return;
      // Preflight the archive: the chooser is offered ONLY if the old likeness
      // truly exists. A missing archive (a failed rename — or a backend still
      // running pre-chooser code, which DELETED instead of archiving) must not
      // put a broken image and a button that cannot work in front of the player.
      const api = this.api; // the entry guard's narrowing dies inside the closure
      const hasPrev = await new Promise<boolean>((res) => {
        const probe = new Image();
        probe.onload = () => res(true);
        probe.onerror = () => res(false);
        probe.src = `${api.portraitUrl(cid, 'prev')}&v=${Date.now()}`;
      });
      if (hasPrev) {
        // Both likenesses, large, side by side — the player keeps one. 'new'
        // discards the archive; 'old' restores it (files and seed alike).
        const choice = await this.chooseLikeness(cid);
        await this.api.keepPortrait(cid, choice).catch((err) => {
          console.warn('[portrait] keep failed — the archive lingers till the next reroll:', err);
        });
      }
      // Swap the surviving face in (cache-bust — the URL is stable, the file changed).
      const img = this.plateHost.querySelector('img') as HTMLImageElement | null;
      if (img) img.src = `${this.api.portraitUrl(cid, 'full')}&v=${Date.now()}`;
    } catch (err) {
      // A refusal with a reason (NanoGPT: no portraits left today and paying
      // per portrait not allowed) is said; anything else stays queued quietly.
      const detail = (err as { detail?: unknown } | null)?.detail;
      if (typeof detail === 'string' && detail) btn.title = detail;
    } finally {
      btn.disabled = false;
      btn.textContent = was;
    }
  }

  /**
   * A first paint on demand — the dossier's empty plate, for a player who
   * will not wait for bedtime. Same confirm-and-veil ceremony as the reroll,
   * but nothing is thrown away and no chooser follows: when the painters
   * finish, the fresh likeness simply hangs where the note stood.
   */
  private async firstPaint(
    cid: string,
    name: string,
    plate: HTMLElement,
    btn: HTMLButtonElement,
  ): Promise<void> {
    if (!this.api || btn.disabled) return;
    btn.disabled = true; // a second click while the status is asked is not a second paint
    const only = await this.askPainters(
      name,
      'They will paint this likeness now, rather than at bedtime. The ' +
        'painters need the GPU for a minute or two, and the world falls ' +
        'silent while they work.',
      'Paint now',
      true,
    ).finally(() => { btn.disabled = false; });
    if (only === null) return;
    btn.disabled = true;
    btn.textContent = '…';
    // bf1107 H-UI-3 (user 11-06: "the paint button didn't work?"): the painters were refused a
    // start (tick_engine's background slot was busy with a model call) and the button quietly
    // came back as if never pressed. Now the plate's note SAYS when they cannot start.
    const note = plate.querySelector<HTMLElement>('.cc-plate-note');
    const noteWas = note?.textContent ?? '';
    const cannot = (why: string): void => {
      if (note) note.textContent = why;
      btn.disabled = false;
      btn.textContent = 'Try again';
    };
    const BUSY = 'The painters could not start just now - the house is busy. Try again in a moment; ' +
      'failing that, the likeness is painted when you next sleep.';
    // neon #8: a bedtime paint already running may not hold this face - say so, never wait on it
    const atWork = `${AT_WORK} If this face was among theirs, it will be here.`;
    if (only === 'busy') return cannot(atWork);
    try {
      // The reroll endpoint IS the paint-one-now endpoint for an unpainted
      // face: the backend skips the seed bump and the archive when there is
      // no face to set aside, then rides the painters' drain.
      let r: (PortraitsStatus & { started?: boolean }) | null;
      try {
        r = await this.api.rerollPortrait(cid, only);
      } catch (err) {
        const detail = (err as { detail?: unknown }).detail;
        cannot(typeof detail === 'string' && /switched off/i.test(detail)
          ? 'The painters are not at work: portraits are switched off.'
          : BUSY);
        return;
      }
      if (note) note.textContent = 'The painters are sent for…';
      // an honest "not started" (and no drain already running) is told at once
      let painting = !!r?.painting;
      if (r && r.started === false) {
        cannot(painting ? atWork : BUSY); // refused: never wait on a veil not painting this face
        return;
      }
      for (let i = 0; i < 12 && !painting; i++) {
        const s = await this.api.portraitsStatus().catch(() => null);
        if (s?.painting) painting = true;
        else await new Promise((res) => setTimeout(res, 800));
      }
      // never seen at work and never said to have started: they did not come. (Started but
      // never seen - a quick drain - falls through to the face itself.)
      if (!painting && r?.started !== true) {
        cannot(BUSY);
        return;
      }
      await watchPainters(this.api); // the veil, polled to completion
      if (note) note.textContent = noteWas;
      const src = `${this.api.portraitUrl(cid, 'full')}&v=${Date.now()}`;
      const img = document.createElement('img');
      img.alt = name;
      img.decoding = 'async';
      img.addEventListener('load', () => {
        plate.replaceChildren(img);
        plate.classList.remove('cc-plate-waiting');
        plate.classList.add('has-face', 'cc-plate-zoom');
        plate.title = `${name} — click to see the portrait whole`;
        plate.addEventListener('click', () => this.openLightbox(src, name));
        this.card.classList.add('has-plate');
      });
      img.addEventListener('error', () => {
        // the painters ran but this face did not come out (bf1107 H-UI-3: say so)
        cannot('The painters worked, but this likeness did not come out. Try again, or it is painted when you next sleep.');
      });
      img.src = src;
    } catch {
      cannot(BUSY);
    }
  }

  /**
   * The Legitimise button's petition: confirm the price, ask the clergy, and
   * on their yes redraw this same page from the server — the child is no
   * longer baseborn, so the button goes with it. A refusal is said beside the
   * button in the clergy's own words.
   */
  /** The faith acts row on the lord's own card (see the call site). */
  private faithActsToken = 0;
  private async drawFaithActs(d: DossierPayload, hooks: DossierHooks): Promise<void> {
    if (!this.api) return;
    const api = this.api;
    const token = ++this.faithActsToken;
    let acts: FaithSelfActs;
    try {
      acts = await api.faithSelfActs();
    } catch {
      return; // the row is simply absent: nothing is promised that cannot be read
    }
    if (token !== this.faithActsToken || !this.isOpen()) return;
    const items: { which: 'faith' | 'realm' | 'people' | 'seize'; label: string; ask: string; body: string }[] = [];
    const df = acts.declare_faith;
    if (df?.ok) {
      items.push({
        which: 'faith', label: 'Profess openly',
        ask: `Profess ${df.faith_name ?? 'your hidden faith'} openly?`,
        body: 'What you have kept hidden becomes known to all who know you. Every faith that holds it in contempt ' +
          'will think the less of you for it, and only a rite of another faith can take it back.',
      });
    }
    const dr = acts.declare_realm_faith;
    if (dr?.ok) {
      items.push({
        which: 'realm', label: 'Make it the realm’s faith',
        ask: `Make ${dr.faith_name ?? 'your faith'} the faith of your realm?`,
        body: 'Every title you hold takes your faith as its own. Your people will be drawn to it over the years, ' +
          'and the realms that keep another faith will mark it.',
      });
    }
    const tp = acts.take_people_faith;
    if (tp?.ok) {
      items.push({
        which: 'people', label: 'Take your people’s faith',
        ask: `Take ${tp.faith_name ?? 'the faith your people keep'} as your own?`,
        body: 'Most of your folk keep this faith. Taking it calms the counties that keep it; the faith you leave ' +
          'will think the less of you, and your standing before your new faith begins afresh.',
      });
    }
    const sz = acts.seize_church;
    if (sz?.ok) {
      const n = sz.counties?.length ?? 0;
      items.push({
        which: 'seize', label: 'Seize the church’s holdings',
        ask: `Seize the church’s holdings in ${n} ${n === 1 ? 'county' : 'counties'}?`,
        body: 'Your realm keeps no god, and the church’s coin and lands are yours to take. Your treasury fills; ' +
          'your counties will be in uproar, every neighbouring ruler of the faith you rob will despise you, and ' +
          'that faith will burn the hotter for a holy war against you. It cannot be undone.',
      });
    }
    if (!items.length) return;
    // the render's own `add`, as it builds a row (that one is local to showDossier)
    const add = <K extends keyof HTMLElementTagNameMap>(
      parent: HTMLElement, tag: K, cls: string, text?: string,
    ): HTMLElementTagNameMap[K] => {
      const el = document.createElement(tag);
      el.className = cls;
      if (text !== undefined) el.textContent = text;
      parent.appendChild(el);
      return el;
    };
    const row = add(add(this.body, 'div', 'dossier-section'), 'div', 'dossier-loc-row');
    const note = add(row, 'span', 'cc-value dossier-hidden');
    for (const it of items) {
      const btn = add(row, 'button', 'hud-action', it.label);
      btn.addEventListener('click', () => void (async () => {
        const ok = await this.askConfirm(it.ask, it.body, it.label);
        if (!ok || token !== this.faithActsToken || !this.isOpen()) return;
        btn.disabled = true;
        note.textContent = '';
        let r: { ok: boolean; reason?: string };
        try {
          r = it.which === 'seize' ? await api.seizeChurch() : await api.declareFaith(it.which);
        } catch {
          r = { ok: false, reason: 'the chronicles are out of reach — is the backend awake?' };
        }
        if (token !== this.faithActsToken || !this.isOpen()) return;
        if (!r.ok) {
          btn.disabled = false;
          const why = r.reason || 'it could not be done';
          note.textContent = why.charAt(0).toUpperCase() + why.slice(1);
          return;
        }
        try {
          const fresh = await api.dossier(d.id);
          if (token !== this.faithActsToken || !this.isOpen()) return;
          this.showDossier(fresh, hooks);
        } catch {
          btn.remove();
          note.textContent = 'Done.';
        }
      })());
    }
  }

  private async petitionLegitimise(
    d: DossierPayload,
    hooks: DossierHooks,
    btn: HTMLButtonElement,
    note: HTMLElement,
  ): Promise<void> {
    if (!this.api || !d.legitimize) return;
    const api = this.api; // the entry guard's narrowing dies across the awaits
    const token = ++this.legitToken;
    const ok = await this.askConfirm(
      'Petition the clergy?',
      `${d.name} will be declared trueborn before witnesses, and your heirs ` +
        `reckoned anew. The favour costs ${d.legitimize.cost} piety.`,
      'Legitimise',
    );
    if (!ok || token !== this.legitToken || !this.isOpen()) return;
    btn.disabled = true;
    const was = btn.textContent;
    btn.textContent = '…';
    note.textContent = '';
    let r: { ok: boolean; reason?: string };
    try {
      r = await api.petition('legitimize', d.id);
    } catch {
      r = { ok: false, reason: 'the chronicles are out of reach — is the backend awake?' };
    }
    // The reader moved on while the clergy deliberated.
    if (token !== this.legitToken || !this.isOpen()) return;
    if (!r.ok) {
      btn.disabled = false;
      btn.textContent = was;
      const why = r.reason || 'the clergy would not hear it';
      note.textContent = why.charAt(0).toUpperCase() + why.slice(1);
      return;
    }
    try {
      const fresh = await api.dossier(d.id);
      if (token !== this.legitToken || !this.isOpen()) return;
      this.showDossier(fresh, hooks);
    } catch {
      // Granted, but the page could not be fetched again: say so where the
      // button stood rather than offer a favour already given.
      if (token !== this.legitToken || !this.isOpen()) return;
      btn.remove();
      note.textContent = 'Declared trueborn.';
    }
  }

  /**
   * The chronicler's opening-slide sketch of one soul — the prose that scrolled
   * past on the intro, which the player never gets to re-read once the world
   * begins. This is that second reading.
   *
   * Fetched on demand: the LLM writes it, and after a restart the server's cache
   * is cold, so it may take a beat to regenerate. Shown in the same overlay the
   * portrait uses (so Escape and click-to-close behave identically), on a
   * parchment scroll rather than a black field.
   */
  private openIntroText(cid: string, name: string, aspect: 'kin' | 'council'): void {
    if (!this.introBox) {
      this.introBox = document.createElement('div');
      this.introBox.className = 'cc-lightbox cc-introbox';
      this.introBox.innerHTML =
        '<div class="cc-scroll"><div class="cc-scroll-name"></div>' +
        '<div class="cc-scroll-body"></div></div>' +
        '<div class="cc-lightbox-hint">Click anywhere to close</div>';
      this.introBox.addEventListener('click', () => this.closeIntroText());
      // Clicking the scroll itself should NOT close it (you want to read).
      (this.introBox.querySelector('.cc-scroll') as HTMLElement).addEventListener(
        'click', (e) => e.stopPropagation());
      this.overlayHost().appendChild(this.introBox);
    }
    const nameEl = this.introBox.querySelector('.cc-scroll-name') as HTMLElement;
    const bodyEl = this.introBox.querySelector('.cc-scroll-body') as HTMLElement;
    nameEl.textContent = name;
    bodyEl.textContent = 'Turning to the chronicle…';
    bodyEl.classList.add('cc-scroll-waiting');
    this.introBox.style.display = 'flex';

    this.escIntro = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopImmediatePropagation();
      this.closeIntroText();
    };
    window.addEventListener('keydown', this.escIntro, true);

    // A request in flight when the player clicks another soul must not land in
    // the new one's scroll: stamp the request and check it on return.
    const token = ++this.introToken;
    this.api
      ?.introSpotlight(cid, aspect)
      .then((r) => {
        if (token !== this.introToken) return;
        bodyEl.classList.remove('cc-scroll-waiting');
        bodyEl.textContent =
          r.body?.trim() || 'The chronicler set nothing down of them.';
      })
      .catch(() => {
        if (token !== this.introToken) return;
        bodyEl.classList.remove('cc-scroll-waiting');
        bodyEl.textContent = 'The chronicle will not open just now.';
      });
  }

  private closeIntroText(): void {
    this.introToken++;   // orphan any in-flight fetch
    if (this.introBox) this.introBox.style.display = 'none';
    if (this.escIntro) {
      window.removeEventListener('keydown', this.escIntro, true);
      this.escIntro = null;
    }
  }

  /** Give the card the API handle so the debug x-ray can fetch the raw record. */
  connect(api: BackendAPI, pushEvent?: (text: string) => void): void {
    this.api = api;
    if (pushEvent) this.pushEvent = pushEvent;
  }

  /** The chronicle (UIOverlay's push): where an order's word goes once the card has stepped
   *  aside for a form and no talk stands to hear it (FR3, Carbon C2). */
  private pushEvent: (text: string) => void = () => undefined;

  close(opts?: { handoff?: boolean }): void {
    // A card shut within moments of opening is a bug report: name the
    // closer. (Playtest 2026-09-22: "the dossier flashes up for a second
    // then closes" — and nothing in any log said who shut it.) A HANDOFF is
    // not one: the card's own Deeds button shuts it to open the Deeds window.
    if (this.isOpen() && !opts?.handoff && performance.now() - this.openedAt < 5_000) {
      console.warn('[card] closed within 5s of opening:', new Error().stack);
    }
    // No overlay may outlive the card it was opened from.
    this.dossierToken++;
    this.closeLightbox();
    this.closeIntroText();
    this.closeConfirm();
    this.closeChooser();
    this.closeTreeBox();
    this.closeTimeBox();
    this.closeMemBox();
    this.root.style.display = 'none';
  }

  /**
   * The keep-or-revert chooser: after a reroll paints, both likenesses hang
   * side by side, LARGE — the archived old on the left, the fresh one on the
   * right — and the player keeps one. Escape and the veil keep the NEW (the
   * state already on disk); "keep the old" restores the archive and steps the
   * seed back down server-side.
   */
  /** The dossier's match line and chip (statecraft kin_match): filled in when
   *  the read lands, and only if this dossier is still the one shown. */
  /** THE ORDERS SECTION (crime-flow G): each order a button with its plain line under it; an
   *  order with choices (a key, an offer) opens them beneath; a seizure on no proof asks first
   *  (the court will see tyranny); what came of it is said under the list. In a live talk with
   *  them an order that is the talk's (arrest, a key asked back, the justice) arms its chip over
   *  the pen and the card steps aside so the chip is seen. */
  private async drawOrders(cid: string, name: string, host: HTMLElement, last = ''): Promise<void> {
    const api = this.api;
    if (!api) return;
    const tok = this.dossierToken;
    const live = (): boolean => tok === this.dossierToken && this.isOpen() && host.isConnected;
    const said = document.createElement('p');
    said.className = 'dossier-orders-said';
    said.textContent = last;
    const say = (line: string): void => {
      const t = talkOrders.live;
      if (t?.inTalkWith(cid)) t.say(line);
      else if (line && !live()) this.pushEvent(line); // the card stepped aside for the form: the chronicle hears it
      if (live() && line) said.textContent = line;
    };
    let list: PersonOrder[];
    try {
      // `before` (Neon N2 / Carbon C2): a form or the Letters composer opens over the screen -
      // the card steps aside first, so its veil and its Escape never stand over that form
      list = await personOrders(api, cid, name, say, () => this.close({ handoff: true }));
    } catch {
      return;
    }
    if (!live()) return;
    if (!list.length) {
      // nothing left to order (the last key given away): only what came of it, if anything
      host.replaceChildren(said);
      host.style.display = last ? '' : 'none';
      return;
    }
    let open = '';      // the order whose choices or question stand open
    let busy = false;   // one order in flight at a time (a double click gives it once)
    const run = async (o: PersonOrder): Promise<void> => {
      if (!o.run || busy) return;
      busy = true;
      for (const b of host.querySelectorAll<HTMLButtonElement>('button')) b.disabled = true;
      let r: Awaited<ReturnType<NonNullable<PersonOrder['run']>>>;
      try {
        r = await o.run();
      } finally {
        busy = false;
      }
      if (!live()) return;
      if (r.talk || r.handoff) {
        // the chip stands over the pen (the talk is the thing now), or the Letters composer
        // took the order (G2: an appointment by letter) - the card steps aside either way
        this.close({ handoff: true });
        return;
      }
      open = '';
      if (r.line) said.textContent = r.line;
      // what may be ordered has changed (a key handed, a soul held): read again
      void this.drawOrders(cid, name, host, r.line || said.textContent || '');
    };
    const paint = (): void => {
      host.replaceChildren();
      const title = document.createElement('div');
      title.className = 'cc-section-title';
      title.textContent = 'Orders';
      host.appendChild(title);
      for (const o of list) {
        const row = document.createElement('div');
        row.className = 'dossier-order';
        const b = document.createElement('button');
        b.type = 'button';
        b.className = `hud-action dossier-order-btn${o.warn ? ' warn' : ''}${open === o.key ? ' on' : ''}`;
        b.textContent = o.label;
        b.disabled = !!o.disabled;
        b.addEventListener('click', () => {
          if (o.sub || o.confirm) {
            open = open === o.key ? '' : o.key;
            paint();
            return;
          }
          void run(o);
        });
        const hint = document.createElement('span');
        hint.className = 'dossier-order-hint';
        hint.textContent = o.hint;
        row.append(b, hint);
        if (open === o.key && o.confirm) {
          const q = document.createElement('div');
          q.className = 'dossier-order-ask';
          const t = document.createElement('span');
          t.textContent = o.confirm;
          const no = document.createElement('button');
          no.type = 'button';
          no.className = 'hud-action';
          no.textContent = 'Let it be';
          no.addEventListener('click', () => { open = ''; paint(); });
          const yes = document.createElement('button');
          yes.type = 'button';
          yes.className = 'hud-action warn';
          yes.textContent = o.confirmLabel ?? 'Do it';
          yes.addEventListener('click', () => { void run(o); });
          q.append(t, no, yes);
          row.appendChild(q);
        }
        if (open === o.key && o.sub) {
          const subs = document.createElement('div');
          subs.className = 'dossier-order-subs';
          for (const s of o.sub) {
            const sb = document.createElement('button');
            sb.type = 'button';
            sb.className = 'hud-action';
            sb.textContent = s.label;
            sb.title = s.hint;
            sb.disabled = !!s.disabled;
            sb.addEventListener('click', () => { void run(s); });
            subs.appendChild(sb);
          }
          row.appendChild(subs);
        }
        host.appendChild(row);
      }
      host.appendChild(said);
      host.style.display = '';
    };
    paint();
  }

  private async drawMatch(cid: string, host: HTMLElement): Promise<void> {
    const api = this.api;
    if (!api) return;
    let r: Awaited<ReturnType<BackendAPI['kinMatch']>>;
    try {
      r = await api.kinMatch(cid);
    } catch {
      return;
    }
    if (!host.isConnected || !r.ok) return;
    const row = document.createElement('div');
    row.className = 'dossier-loc-row dossier-match-row';
    if (r.promise) {
      const p = document.createElement('span');
      p.className = 'dossier-loc-text dossier-promise';
      p.textContent = `${r.promise.word} ${r.promise.name}.`;
      row.appendChild(p);
    }
    // The proposal itself is drawn up in the Rulers window's Diplomacy tab
    // (user, 2026-10-19): the dossier only says where a soul is promised.
    if (!row.childElementCount) return;
    host.appendChild(row);
    host.style.display = '';
  }

  private chooseLikeness(cid: string): Promise<'new' | 'old'> {
    return new Promise((resolve) => {
      if (!this.chooseBox) {
        this.chooseBox = document.createElement('div');
        this.chooseBox.className = 'cc-lightbox cc-choosebox';
        this.chooseBox.innerHTML =
          '<div class="cc-choose">' +
          '<div class="cc-choose-title">Which likeness shall stand?</div>' +
          '<div class="cc-choose-panes">' +
          '<div class="cc-choose-pane"><img class="cc-choose-old" alt="The old likeness" />' +
          '<button class="hud-action cc-choose-keep-old">Keep the old</button></div>' +
          '<div class="cc-choose-pane"><img class="cc-choose-new" alt="The new likeness" />' +
          '<button class="hud-action cc-choose-keep-new">Keep the new</button></div>' +
          '</div>' +
          '<div class="cc-choose-hint">Escape keeps the new likeness</div>' +
          '</div>';
        (this.chooseBox.querySelector('.cc-choose') as HTMLElement).addEventListener(
          'click',
          (e) => e.stopPropagation(),
        );
        this.overlayHost().appendChild(this.chooseBox);
      }
      const box = this.chooseBox;
      const bust = Date.now();
      (box.querySelector('.cc-choose-old') as HTMLImageElement).src =
        `${this.api!.portraitUrl(cid, 'prev')}&v=${bust}`;
      (box.querySelector('.cc-choose-new') as HTMLImageElement).src =
        `${this.api!.portraitUrl(cid, 'full')}&v=${bust}`;
      const done = (v: 'new' | 'old'): void => {
        this.closeChooser();
        resolve(v);
      };
      // `onclick =` assignment: a re-open replaces the old resolver.
      (box.querySelector('.cc-choose-keep-old') as HTMLButtonElement).onclick = () => done('old');
      (box.querySelector('.cc-choose-keep-new') as HTMLButtonElement).onclick = () => done('new');
      box.onclick = () => done('new'); // the veil keeps the new
      this.escChoose = (e: KeyboardEvent) => {
        if (e.key !== 'Escape') return;
        e.preventDefault();
        e.stopImmediatePropagation();
        done('new');
      };
      window.addEventListener('keydown', this.escChoose, true);
      box.style.display = 'flex';
    });
  }

  private closeChooser(): void {
    if (this.chooseBox) this.chooseBox.style.display = 'none';
    if (this.escChoose) {
      window.removeEventListener('keydown', this.escChoose, true);
      this.escChoose = null;
    }
  }

  /**
   * Who the painters paint (bugs/triaged/20261120-122437-can-i-have-an-option-to-only-paint-one-p:
   * "only paint one person rather than everyone in the queue"). Asks their status FIRST: already
   * at work => 'busy', no prompt. Others waiting => "Only <name>" / "Everyone waiting (N)" /
   * Cancel; alone in the queue => the plain two-button confirm, painting just them. Resolves
   * onlyOne (true/false), 'busy', or null for a cancel. `targetQueued`: this soul is already
   * among the `queued` count (a first paint), so is not one of the "others".
   */
  private async askPainters(
    name: string, body: string, yesLabel: string, targetQueued: boolean,
  ): Promise<boolean | 'busy' | null> {
    const tok = this.dossierToken;
    const s = await this.api?.portraitsStatus().catch(() => null);
    if (!this.isOpen() || tok !== this.dossierToken) return null; // the dossier shut while we asked: no confirm over nothing
    if (s?.painting) return 'busy';
    const others = Math.max(0, (s?.queued ?? 0) - (targetQueued ? 1 : 0));
    if (others === 0) return (await this.askConfirm('Summon the painters?', body, yesLabel)) ? true : null;
    const v = await this.askChoice(
      'Summon the painters?',
      `${body} ${others === 1 ? 'One other is' : `${others} others are`} also waiting for a ` +
        'likeness. Setting the painters up takes about a minute either way; each extra face adds ' +
        'only a few seconds. Whoever is not painted now is painted when you next sleep.',
      `Only ${name}`,
      `Everyone waiting (${others + 1})`,
    );
    return v === 'yes' ? true : v === 'alt' ? false : null;
  }

  /** A one-button word from the painters (why nothing started). */
  private painterNotice(text: string): Promise<void> {
    if (!this.isOpen()) return Promise.resolve(); // the dossier shut meanwhile: no box over nothing
    return this.askChoice('The painters', text, 'Very well', undefined, null).then(() => undefined);
  }

  /**
   * A small in-world confirm on the card's own dim veil — never the browser's
   * native dialog ("localhost:5173 says…" has no place in 1066). Same overlay
   * family as the lightbox and the chronicler's scroll: click the veil or press
   * Escape to refuse; the parchment box itself eats clicks.
   */
  private askConfirm(title: string, body: string, yesLabel: string): Promise<boolean> {
    return this.askChoice(title, body, yesLabel).then((v) => v === 'yes');
  }

  /** askConfirm with an optional third answer (`altLabel`, e.g. "Everyone waiting
   *  (N)" beside "Only <name>"), or a notice with one button (`noLabel` null). */
  private askChoice(
    title: string, body: string, yesLabel: string, altLabel?: string, noLabel: string | null = 'Cancel',
  ): Promise<'yes' | 'alt' | 'cancel'> {
    this.closeConfirm(); // a second opening refuses the first, never strands it
    return new Promise((resolve) => {
      this.confirmResolve = resolve;
      if (!this.confirmBox) {
        this.confirmBox = document.createElement('div');
        this.confirmBox.className = 'cc-lightbox cc-confirmbox';
        this.confirmBox.innerHTML =
          '<div class="cc-confirm">' +
          '<div class="cc-confirm-title"></div>' +
          '<p class="cc-confirm-body"></p>' +
          '<div class="cc-confirm-foot">' +
          '<button class="hud-action cc-confirm-no">Cancel</button>' +
          '<button class="hud-action cc-confirm-alt"></button>' +
          '<button class="hud-action cc-confirm-yes"></button>' +
          '</div></div>';
        (this.confirmBox.querySelector('.cc-confirm') as HTMLElement).addEventListener(
          'click',
          (e) => e.stopPropagation(),
        );
        this.overlayHost().appendChild(this.confirmBox);
      }
      const box = this.confirmBox;
      (box.querySelector('.cc-confirm-title') as HTMLElement).textContent = title;
      (box.querySelector('.cc-confirm-body') as HTMLElement).textContent = body;
      const yes = box.querySelector('.cc-confirm-yes') as HTMLButtonElement;
      const no = box.querySelector('.cc-confirm-no') as HTMLButtonElement;
      const alt = box.querySelector('.cc-confirm-alt') as HTMLButtonElement;
      yes.textContent = yesLabel;
      alt.textContent = altLabel ?? '';
      alt.style.display = altLabel ? '' : 'none';
      no.textContent = noLabel ?? '';
      no.style.display = noLabel === null ? 'none' : '';
      const done = (v: 'yes' | 'alt' | 'cancel'): void => {
        this.confirmResolve = null; // answered: closeConfirm must not resolve it again
        this.closeConfirm();
        resolve(v);
      };
      // `onclick =` assignment on purpose: a re-open replaces the old handlers
      // (addEventListener would stack a resolver per opening).
      yes.onclick = () => done('yes');
      alt.onclick = () => done('alt');
      no.onclick = () => done('cancel');
      box.onclick = () => done('cancel'); // the veil refuses
      this.escConfirm = (e: KeyboardEvent) => {
        if (e.key !== 'Escape') return;
        e.preventDefault();
        e.stopImmediatePropagation();
        done('cancel');
      };
      window.addEventListener('keydown', this.escConfirm, true);
      box.style.display = 'flex';
      yes.focus();
    });
  }

  private closeConfirm(): void {
    // neon #8: the dossier closing under an open confirm answers it 'cancel' (it
    // used to leave the awaiting paint flow hanging forever).
    const pend = this.confirmResolve;
    this.confirmResolve = null;
    pend?.('cancel');
    if (this.confirmBox) this.confirmBox.style.display = 'none';
    if (this.escConfirm) {
      window.removeEventListener('keydown', this.escConfirm, true);
      this.escConfirm = null;
    }
  }

  showLoading(name: string): void {
    this.title.textContent = name;
    // Drop the last soul's face and star, or they hang over the next one.
    this.plateHost.replaceChildren();
    delete this.plateHost.dataset.for;   // and its arms, still on their way
    this.plateHost.classList.remove('cc-left');
    this.starHost.replaceChildren();
    this.card.classList.remove('has-plate', 'has-left');
    this.body.innerHTML = '<div class="cc-loading">Consulting the chronicles…</div>';
    this.root.style.display = '';
    this.openedAt = performance.now();
    this.z.raise();
  }

  /** The rich, knowledge-masked character view ("what do I know about them"). */
  showDossier(d: DossierPayload, hooks: DossierHooks = {}): void {
    // bf1107 H-REQ-1: a door that names a leaf opens on it (wireTabs reads lastTab), once
    if (hooks.tab) {
      CharacterCard.lastTab = hooks.tab;
      hooks.tab = undefined;
    }
    this.title.textContent = d.name;
    this.openedAt = performance.now();
    this.treeToken++; // a tree still in flight for the last soul gives up here
    this.faithActsToken++; // likewise the lord's faith acts row, read after the page is drawn
    this.timeToken++; // and so does a timeline
    this.legitToken++; // and a petition still before the clergy
    // The book of memories carries a NAME in its heading, so it cannot be left
    // standing over somebody else's card. Every caller of showDossier is a
    // deliberate open, never a refresh, so nothing is shut under a reader.
    this.closeMemBox();
    // neon #13: nor the painters' confirm (it resolves 'cancel'), nor a reroll in flight
    this.dossierToken++;
    this.closeConfirm();

    this.z.raise();
    this.body.replaceChildren();
    const add = <K extends keyof HTMLElementTagNameMap>(
      parent: HTMLElement,
      tag: K,
      cls: string,
      text?: string,
    ): HTMLElementTagNameMap[K] => {
      const el = document.createElement(tag);
      el.className = cls;
      if (text !== undefined) el.textContent = text;
      parent.appendChild(el);
      return el;
    };

    // The face, when there is one — and when there isn't, why not. A stranger
    // shows nothing at all: a portrait is your memory of a face, and you have
    // never seen theirs. The plate lives in its own COLUMN beside the chronicle,
    // so it holds still while the text scrolls.
    //
    // That column is the LEFT PLATE: the face, the standing chips, the vital
    // facts and where they are — everything taken in at a glance. The chronicle
    // proper (titles, regard, prose, memories, the ledger) runs down the right
    // page, which is the only half that scrolls.
    this.plateHost.replaceChildren();
    this.plateHost.classList.add('cc-left');
    this.card.classList.add('has-left');
    // Whose card this is. The HUD's answer first; the 'Player' role on this very
    // dossier is the same answer for a card opened without one.
    const isOwn = (hooks.youId != null && hooks.youId === d.id) || d.roles.includes('Player');
    const p = d.portrait;
    this.card.classList.toggle('has-plate', !!p && p.state !== 'none');
    if (p && p.state !== 'none') {
      const plate = add(this.plateHost, 'div', 'cc-plate');
      if (p.state === 'ready') {
        const img = document.createElement('img');
        img.alt = d.name;
        img.decoding = 'async';
        img.addEventListener('load', () => plate.classList.add('has-face'));
        img.addEventListener('error', () => {
          plate.remove();
          this.card.classList.remove('has-plate');
        });
        // The FULL render (1024x1408), not the 256px avatar: the avatar is cut
        // for a 34px circle and blurs the moment it is shown at plate size.
        const src = this.api
          ? this.api.portraitUrl(d.id, 'full')
          : `${p.url ?? ''}?kind=full`;
        img.src = src;
        plate.appendChild(img);
        // The plate shows a crop; click it for the whole painting.
        plate.classList.add('cc-plate-zoom');
        plate.title = `${d.name} — click to see the portrait whole`;
        plate.addEventListener('click', () => this.openLightbox(src, d.name));
      } else {
        plate.classList.add('cc-plate-waiting');
        add(plate, 'div', 'cc-plate-note',
          p.state === 'painting'
            ? 'Sitting for their portrait…'
            : 'No likeness yet — one will be painted when you next sleep.');
        // A player who will not wait for bedtime: summon the painters now.
        // A FIRST paint, not a reroll — the seed stands and there is no
        // keep-or-revert chooser after; it rides the same drain.
        if (p.state === 'queued' && this.api) {
          const now = document.createElement('button');
          now.className = 'cc-paint-now';
          now.textContent = 'Paint their likeness now';
          now.title = 'Uses the GPU — the world falls silent for a minute or two';
          now.addEventListener('click', () => this.firstPaint(d.id, d.name, plate, now));
          plate.appendChild(now);
        }
      }
    }

    // HOUSE ARMS (heraldry P3): until a face is painted, the plate shows the
    // house's shield - and for a soul with no likeness coming at all (a
    // foreign ruler never met) the plate exists only for it. The server's
    // gate decides (named, not masked, noble or titled).
    // `for` names the soul this card is drawn for; a late answer for another
    // (the lord opened someone else meanwhile) is dropped. A ruler is named
    // on the roll, so his arms are DECLARED (no meeting needed).
    this.plateHost.dataset.for = d.id;
    const titled = (d.titles ?? []).length > 0;
    if (this.api && (!p || p.state !== 'ready') && (d.is_noble || titled)) {
      const host = this.plateHost;
      void armsOf(this.api.base, d.id, titled).then((e) => {
        if (!e || host.dataset.for !== d.id || !host.isConnected) return;
        if (host.querySelector('.cc-arms')) return;          // drawn already
        let plate = host.querySelector<HTMLElement>('.cc-plate');
        if (plate?.classList.contains('has-face')) return;     // a face came first
        if (!plate) {
          // at the head of the left column, above the chips and the facts
          plate = document.createElement('div');
          plate.className = 'cc-plate cc-plate-arms';
          host.prepend(plate);
          this.card.classList.add('has-plate');
        }
        const shield = document.createElement('div');
        shield.className = 'cc-arms';
        shield.title = armsTitle(e);
        shield.innerHTML = shieldSvg(e.arms, 150);
        add(shield, 'div', 'cc-arms-house', houseLabel(e.house));
        add(shield, 'div', 'cc-arms-blazon', e.blazon);
        plate.prepend(shield);
      });
    }

    // Favourite (★): the player's own mark, boosting this soul's idle-league
    // priority server-side. It is a CONTROL, and it was sitting in the chip row
    // among LABELS — shouting "★ FAVOURITE" louder than the facts. It lives in
    // the header now, beside the close button: a bare star, and nothing else.
    this.starHost.replaceChildren();
    if (d.starred !== undefined && d.starred !== null && !d.deceased) {
      const star = document.createElement('button');
      star.className = 'cc-star';
      let on = d.starred;
      const paint = () => {
        star.textContent = on ? '★' : '☆';
        star.classList.toggle('star-on', on);
        star.title = on
          ? 'A favourite — their story gets more of the world’s attention'
          : 'Mark as a favourite to follow their story more closely';
      };
      paint();
      star.addEventListener('click', () => {
        if (!this.api) return;
        on = !on;
        paint(); // optimistic; revert if the ledger refuses
        this.api.setStar(d.id, on).catch(() => {
          on = !on;
          paint();
        });
      });
      this.starHost.appendChild(star);
    }

    // ⓘ — the chronicler's opening-slide sketch. Only for the souls who had one
    // (kin and the lord's own council); the prose is fetched on click, since it
    // is written by the LLM and may need regenerating.
    if (d.intro_aspect) {
      const info = document.createElement('button');
      info.className = 'cc-info';
      info.textContent = 'ⓘ';
      info.title = 'What the chronicler wrote of them';
      info.addEventListener('click', () =>
        this.openIntroText(d.id, d.name, d.intro_aspect as 'kin' | 'council'));
      this.starHost.appendChild(info);
    }

    // ⟳ — reroll this face. A repaint costs a GPU model-swap (a minute or two, the
    // world silent while it runs), so it confirms first and rides the painters'
    // drain. Offered wherever there is a face to replace — the click handler
    // guards the API handle itself, so the control never silently vanishes.
    if (p && p.state === 'ready' && p.can_reroll !== false) {
      const rr = document.createElement('button');
      rr.className = 'cc-reroll';
      // U+21BB, not U+27F3: the wider-supported arrow — the fancy one fell back
      // to a serif glyph that read as a letter Q in the header.
      rr.textContent = '↻';
      rr.title = 'Paint a new likeness (uses the GPU — takes a minute)';
      rr.addEventListener('click', () => this.rerollPortrait(d.id, d.name, rr));
      this.starHost.appendChild(rr);
    }

    // Their kin, drawn as a tree rooted on THEM: two generations either side,
    // in-laws beside. What may be seen is the server's business (a soul whose
    // kin are closed to the player answers `veiled`), so the control is always
    // offered — the tree itself says "not known to you" when it must.
    //
    // A TREE — a real one: a leafy crown on a trunk, branches and roots. The
    // user asked for "an actual tree symbol" several times over; the ⚭
    // marriage knot and then a pedigree chart of circles were both read as
    // "not a tree". Do not swap it for a chart or a knot again.
    const fam = document.createElement('button');
    fam.className = 'cc-info cc-family';
    fam.innerHTML = CharacterCard.icon(
      '<path d="M12 2.8a3.8 3.8 0 0 0-3.7 2.9 3.5 3.5 0 0 0-3 5.4 3.3 3.3 0 0 0 2.4 5.1h8.6' +
        'a3.3 3.3 0 0 0 2.4-5.1 3.5 3.5 0 0 0-3-5.4A3.8 3.8 0 0 0 12 2.8z"/>' +
        '<path d="M12 21V11"/><path d="M12 14.2l-2.6-2.4"/><path d="M12 12.6l2.4-2.2"/>' +
        '<path d="M8.5 21.2c1.3-.2 2.5-.9 3.5-2 1 1.1 2.2 1.8 3.5 2"/>',
    );
    fam.title = 'Family tree';
    fam.addEventListener('click', () => void this.showFamilyTree(d, hooks));
    this.starHost.appendChild(fam);

    // ⧗ — their years, set down in order. Same bargain as the tree: what may be
    // seen is the server's business, so the control is always offered and the
    // page itself says when there is nothing to read.
    const years = document.createElement('button');
    years.className = 'cc-info cc-years';
    years.textContent = '⧗';
    years.title = 'Timeline';
    years.addEventListener('click', () => void this.showTimeline(d));
    this.starHost.appendChild(years);

    // DEEDS (bug inbox 2026-10-20): the dossier keeps no deeds block; this
    // opens the Deeds window filtered to them — every deed you know touching
    // them, and what they saw of you. It closes the card first (a handoff,
    // not a flash), and the window's names open dossiers again above it.
    // Always open (deeds book review): their file holds the orders on them even
    // when you know no deed of theirs. Your own card opens your own record.
    const deedsKnown = typeof d.deeds_known === 'number' ? Math.max(0, d.deeds_known) : null;
    const none = !isOwn && deedsKnown === 0;
    const deeds = document.createElement('button');
    deeds.type = 'button';
    deeds.className = 'cc-info cc-deeds';
    deeds.innerHTML = `${ico('scroll')}<span>${deedsKnown && !isOwn ? deedsKnown : 'Deeds'}</span>`;
    deeds.title = none
      ? 'Deeds — you know of no deed touching them'
      : isOwn
        ? 'Deeds — your own record'
        : `Deeds — ${deedsKnown ? `the ${deedsKnown === 1 ? 'deed' : `${deedsKnown} deeds`} you know touching them` : 'all you know of their deeds'}`;
    deeds.setAttribute('aria-label', deeds.title);
    const openFile = (): void => {
      const openDeeds = (window as DeedsDoor).__sovereignOpenDeeds;
      if (!openDeeds) return;
      this.close({ handoff: true });
      openDeeds(d.id);
    };
    deeds.addEventListener('click', openFile);
    this.starHost.appendChild(deeds);

    // SCHEME (C5): the Intrigue Book opened on this soul — the schemes he may
    // lay against them (each with its reason when he cannot), or, when he
    // leads one already, the way to draw them into it. The server decides
    // every option; the button is only the door. A handoff, as Deeds is.
    if (!isOwn && !d.deceased && !d.infant) {
      const sch = document.createElement('button');
      sch.type = 'button';
      sch.className = 'cc-info cc-deeds cc-intrigue';
      sch.innerHTML = `${ico('sneak')}<span>Scheme</span>`;
      sch.title = d.intrigue?.targeted_by_my_plot
        ? 'Scheme — your scheme is laid against them'
        : 'Scheme — against them, or draw them into your own';
      sch.setAttribute('aria-label', sch.title);
      sch.addEventListener('click', () => {
        this.close({ handoff: true });
        window.dispatchEvent(new CustomEvent('sovereign:open-intrigue', { detail: { target: d.id, name: d.name } }));
      });
      this.starHost.appendChild(sch);

      // bf1107 H-REQ-3 (user 11-06: "It would be nice to have a write letter button on a
      // dossier"): the Letters window's composer, addressed to them. A handoff, as Scheme is;
      // UIOverlay answers the event with letters.openCompose({ to }). Whether a letter can
      // reach them is the post's to say when it is sealed, as from the composer's own list.
      if (!d.infant) {
        const wr = document.createElement('button');
        wr.type = 'button';
        wr.className = 'cc-info cc-deeds cc-write';
        wr.innerHTML = `${ico('quill')}<span>Write</span>`;
        wr.title = 'Write — a letter to them';
        wr.setAttribute('aria-label', wr.title);
        wr.addEventListener('click', () => {
          this.close({ handoff: true });
          window.dispatchEvent(new CustomEvent('sovereign:open-letter', { detail: { to: d.id } }));
        });
        this.starHost.appendChild(wr);
      }
    }

    // WHAT YOU KNOW OF THEM, as a pip: "9/16". The list used to run down the
    // page as sixteen rows of bookkeeping; now it is one mark, and a click
    // opens it — what you know and how you came to know it, and, as much to
    // the point, what is still there to find out (user, 2026-10-18: "so
    // players know what to try and find out").
    if (!isOwn && (d.facts || d.facts_missing)) {
      const known = d.facts ?? [];
      const missing = d.facts_missing ?? [];
      const total = d.facts_total ?? known.length + missing.length;
      const pip = document.createElement('button');
      pip.className = 'cc-info cc-known';
      pip.textContent = `${known.length}/${total}`;
      pip.title = 'What you know of them, and what is still to find out';
      pip.addEventListener('click', () => this.toggleKnown(known, missing, d.soul_rows));
      this.starHost.appendChild(pip);
    }

    // The lord's own memories, on his own card only — and behind a button, not
    // down the page. A dossier is what you know of SOMEONE; on your own page
    // forty years of your own remembering pushed everything else below the
    // fold. It reads in the same lightbox the years do.
    const ownMem = d.own_memories ?? [];
    if (isOwn && ownMem.length > 0) {
      const book = document.createElement('button');
      book.className = 'cc-info cc-memories';
      book.innerHTML = CharacterCard.icon(
        '<path d="M12 6.6v13"/>' +
          '<path d="M12 6.6C10.6 5.2 8.8 4.5 6.5 4.5H3.5v13h3c2.3 0 4.1.7 5.5 2.1"/>' +
          '<path d="M12 6.6c1.4-1.4 3.2-2.1 5.5-2.1h3v13h-3c-2.3 0-4.1.7-5.5 2.1"/>',
      );
      book.title = 'Memories';
      book.addEventListener('click', () => this.openMemBox(d.name, ownMem));
      this.starHost.appendChild(book);
    }

    // A BABE IN ARMS: the server's flag first (it reckons the TRUE age, and
    // `d.age` on this page is deliberately fuzzed for anyone outside the
    // inner circle). The age is the fallback for a server too old to send
    // the flag — and only when it is a NUMBER, which is exactly the case
    // where it has not been blurred to a phrase.
    const isBabe = d.infant ?? isInfantAge(typeof d.age === 'number' ? d.age : null);

    // Standing chips — labels only, now that the control has left. They head the
    // LEFT plate, under the face: who this is at a glance.
    const head = add(this.plateHost, 'div', 'dossier-chips');
    add(head, 'span', 'hud-chip chip-tier', TIER_LABEL[d.tier] ?? 'Stranger');
    if (d.deceased) {
      add(head, 'span', 'hud-chip chip-dead', '† Deceased' + (d.died_on ? ` · ${d.died_on}` : ''));
      if (d.cause_of_death) add(head, 'span', 'hud-chip chip-dead', d.cause_of_death);
      this.body.classList.add('dossier-deceased');
    } else {
      this.body.classList.remove('dossier-deceased');
    }
    if (d.relation) add(head, 'span', 'hud-chip chip-rel', d.relation);
    if (d.is_noble) add(head, 'span', 'hud-chip chip-role', 'Noble');
    else if (d.gentle_born) add(head, 'span', 'hud-chip chip-role', 'Gentle-born');
    // Whose service they are in — a standing, so it stands among the standings.
    // Its own class because it is the one chip that can run long ("Serves Count
    // Hugh of Holloway"): `.hud-chip` is `flex: none`, so without a cap it ran
    // clean off the right edge of the 320px plate. `.chip-serves` lets it wrap.
    if (d.serves) add(head, 'span', 'hud-chip chip-role chip-serves', d.serves);
    if (d.badges.friend) add(head, 'span', 'hud-chip chip-good', 'Friend');
    if (d.badges.rival) add(head, 'span', 'hud-chip chip-bad', 'Rival');
    if (d.badges.lover) add(head, 'span', 'hud-chip chip-love', 'Lover');
    // The relation chip already says it (a concubine's role IS her relation
    // to you): not twice, as the HUD lists already know (HUDBar).
    const rel = (d.relation ?? '').toLowerCase();
    for (const r of d.roles.filter((x) => x !== 'Resident' && x !== 'Player'
                                  && x.toLowerCase() !== rel).slice(0, 3)) {
      add(head, 'span', 'hud-chip chip-role', r);
    }

    // Vital facts (nulls = the player simply doesn't know).
    const facts = add(this.plateHost, 'div', 'dossier-facts');
    const fact = (label: string, value: unknown, hiddenText = 'Unknown to you') => {
      const f = add(facts, 'div', 'dossier-fact');
      add(f, 'span', 'cc-key', label);
      add(f, 'span', 'cc-value' + (value == null ? ' dossier-hidden' : ''), value == null ? hiddenText : String(value));
    };
    const sire = d.sire_info ?? null;
    const ageVal =
      sire?.turned_age != null && d.age != null
        ? `${d.age} (turned at ${sire.turned_age})`
        : d.age;
    fact('Age', ageVal);
    // A BABE IN ARMS. Said once, plainly, straight under the age — and then
    // the page goes quiet: no traits (she has none yet — db/ages.py rolls
    // them on the day she turns two), and no regard bars, because a child
    // this young has no opinion of the lord to blur into a band. Read off
    // the server's flag, never off `d.age`: that number is deliberately
    // blurred for anyone outside the inner circle.
    if (isBabe) add(facts, 'div', 'dossier-fact cc-infant', 'A babe in arms.');
    if (sire) {
      const sireName = sire.sire_name || sire.turned_by || null;
      if (sireName) fact('Sire', sireName);
      else if (sire.inherited) fact('Bloodline', sire.dormant ? 'Inherited (dormant)' : 'Inherited');
      if (sire.childer?.length) {
        fact(sire.childer.length === 1 ? 'Childe' : 'Childer', sire.childer.map((c) => c.name).join(', '));
      }
    }
    // Sex is worn as plainly as a face — visible to anyone who has laid
    // eyes on them, stranger or friend.
    fact('Sex', d.gender);
    fact('Born', d.birthday);
    // The faith they own to — and, on the player's OWN card alone, the one they
    // keep. `secret_religion` is never sent for anybody else, so this line
    // cannot leak a stranger's hidden creed however it is rendered.
    fact(
      'Religion',
      d.secret_religion
        ? d.religion
          ? `${d.religion} · in secret, ${d.secret_religion}`
          : `In secret, ${d.secret_religion}`
        : d.religion,
    );
    // Jealousy J1: how jealous a heart, as a word, for one the lord knows well (the server gates it)
    if (d.jealousy) fact('Heart', d.jealousy.charAt(0).toUpperCase() + d.jealousy.slice(1));
    // Marital status (plans/the-span.md item 8): omitted for babes in arms or empty.
    if (!isBabe && d.marital) {
      const m = d.marital;
      const word = !m ? null
        : m.status === 'married'
          ? (m.to ? `Married to ${m.to}${m.more ? ` and ${m.more} other${m.more === 1 ? '' : 's'}` : ''}` : 'Married')
        : m.status === 'betrothed' ? (m.to ? `Betrothed to ${m.to}` : 'Betrothed')
        : m.status === 'widowed' ? (m.to ? `Widowed (${m.to})` : 'Widowed')
        : m.status === 'concubine' ? (m.to ? `Concubine of ${m.to}` : 'A concubine')
        : 'Unwed';
      fact('Marital status', word);
    }
    // His own purse is Coin; anyone else's is what their clothes look like they
    // cost (cases C2b-1, user 11-22: no one's real coin is read off a card).
    fact(isOwn ? 'Coin' : 'Dress', d.gold);
    fact('Levies', d.military_strength);
    fact('Health', d.health);
    // HIS OWN WOUNDS AND SICKNESS (Epic B): the honest line, on his own page
    // only (the server sends it for no one else) and only while he has one.
    if (isOwn && d.condition_line) fact('Condition', d.condition_line);
    fact('Stress', d.stress);
    if (d.piety !== undefined || d.piety_word !== undefined) {
      const rawPiety = d.piety_word ?? d.piety ?? null;
      const pietyText =
        typeof rawPiety === 'string' && rawPiety
          ? rawPiety.charAt(0).toUpperCase() + rawPiety.slice(1)
          : rawPiety;
      fact('Piety', pietyText);
    }
    // Mood is worn on the face — live when you share a room, remembered
    // from your last sighting otherwise, stranger or friend alike.
    fact(
      'Mood',
      d.mood?.word
        ? d.mood.word.charAt(0).toUpperCase() +
            d.mood.word.slice(1) +
            (d.mood.when === 'last_seen' ? ' (when last seen)' : '')
        : null,
      'Never seen by you',
    );
    // THEIR CONCERNS (scarcity v2.15 P5, user 10-25: "every person full of their own concerns and
    // wants and goals and needs"): what they are saving for, and what they went without. Drawn
    // only when the server sends them (it knows who may see), never as "Unknown to you".
    const conc = d.concerns;
    if (conc?.goal) fact(conc.goal.kind === 'hoard' ? 'Laying by' : 'Saving for', conc.goal.line.replace(/^(Saving for|Laying by) /, ''));
    if (conc?.unmet?.length) fact('Going without', conc.unmet.map((u, i) => (i ? u.charAt(0).toLowerCase() + u.slice(1) : u)).join('; '));
    if (d.manor?.name) fact('Holds', d.manor.style ? `${d.manor.name}, and is styled ${d.manor.style}` : d.manor.name);

    // With child. Absent from the page until it shows — before the quickening
    // she does not know it herself, and the ledger must never know first.
    if (d.pregnancy) {
      const m = d.pregnancy.months;
      const chips = add(this.plateHost, 'div', 'dossier-chips');
      add(chips, 'span', 'hud-chip chip-love',
        `With child — ${m} month${m === 1 ? '' : 's'} gone`);
    }

    // ON RECORD (deeds book S2): dooms spoken on them that the lord holds, as
    // the server's own finished lines, newest first - drawn verbatim, as text.
    // The rest wait in their file in the book: the Deeds button's own door.
    const rec = (d.public_record ?? []).filter((r) => r && r.line);
    if (rec.length) {
      const sec = add(this.plateHost, 'div', 'dossier-section dossier-record');
      add(sec, 'div', 'cc-section-title', 'On record');
      for (const r of rec.slice(0, 3)) add(sec, 'p', 'dossier-record-line', r.line);
      if (rec.length > 3) {
        const more = add(sec, 'button', 'dossier-record-more', `and ${rec.length - 3} more`) as HTMLButtonElement;
        more.type = 'button';
        more.title = 'Their file in the Deeds book';
        more.addEventListener('click', openFile);
      }
    }

    // Where they are, and the leg to get there — the last thing on the plate,
    // because it is the one line on it you can act on.
    if (d.location) {
      const sec = add(this.plateHost, 'div', 'dossier-section');
      add(sec, 'div', 'cc-section-title', 'Whereabouts');
      const row = add(sec, 'div', 'dossier-loc-row');
      add(row, 'span', 'dossier-loc-text', d.location.text);
      const nav = d.location.nav;
      const locText = d.location.text;
      const go = add(row, 'button', 'cc-goto-btn', 'Show') as HTMLButtonElement;
      go.type = 'button';
      this.whereBtn = go;
      this.whereNav = nav;
      this.lastDebugWhere = null;
      this.updateWhereButton();
      go.addEventListener('click', () => {
        const dbg = settings.current.debugDossier && this.lastDebugWhere?.live;
        const targetRoom = dbg ? this.lastDebugWhere!.live!.id : nav.room;
        const targetBuilding = dbg ? (this.lastDebugWhere!.live!.building_id ?? nav.interior) : nav.interior;
        const isCoarse = !dbg && nav.coarse === true;
        // (P3.10, S5.8) the place on screen (core/placeHere): the keep frames her room, the street
        // brings the eye to her - or to the door of the building she is in. Never a reload.
        const target: HudNav = { ...nav, room: targetRoom, interior: targetBuilding, coarse: isCoarse };
        if (isHere(target)) {
          // 2026-10-08: close card first so the framed room can be seen
          this.close();
          // Here, but not drawn (beyond the street's crowd, last seen on this ground): never a
          // reload of the scene he stands in - the line says where (w2+3 review carbon-C24).
          if (!showHere(target, d.id)) this.pushEvent(`(${locText}.)`);
        } else {
          // 2026-10-08: close card first before travelling
          this.close();
          gotoNav(nav);
        }
      });
      // DEBUG: the exact room, filled in by renderDebugDump when it lands.
      // 2026-10-08: styled host rather than debug-row grid so values don't squash.
      this.debugWhereHost = settings.current.debugDossier
        ? add(sec, 'div', 'dossier-where-debug') : null;
    } else {
      this.debugWhereHost = null;
      this.whereBtn = null;
      this.whereNav = null;
      this.lastDebugWhere = null;
    }

    // ORDERS (crime-flow G, PLAN §8 D6; the user 12-01 on the parley drawer's Arrest and Give a
    // key: "they shouldn't be here"): what the lord may order of this soul, on the plate under
    // where they are - read after the page is drawn (personOrders.ts, the wheel's own list).
    // Shown only when there is an order to give.
    if (!isOwn && this.api && !d.deceased && !isBabe) {
      const host = add(this.plateHost, 'div', 'dossier-section dossier-orders');
      host.style.display = 'none';
      void this.drawOrders(d.id, d.name, host);
    }

    // ---- the right-hand page: the chronicle proper ----------------------

    if (d.titles.length > 0 || d.heirships.length > 0) {
      const t = add(this.body, 'div', 'dossier-titles');
      if (d.titles.length > 0) t.textContent = d.titles.join(' · ');
      for (const h of d.heirships) {
        add(t, 'div', 'dossier-heir', `Heir to ${h.title} (${h.line === 1 ? '1st' : `${h.line}th`} in line)`);
      }
    }

    // LEGITIMISE — the clergy's favour, on the lord's own baseborn child
    // only (the server sends `legitimize` for nobody else). It sits by the
    // titles because what it changes is the succession. The refusal reason
    // is the petition's own, worked out server-side by the same gates
    // (religion_mechanics.legitimize_offer), so the tooltip never promises
    // what the clergy would then refuse.
    if (d.legitimize) {
      const lg = d.legitimize;
      const row = add(add(this.body, 'div', 'dossier-section'), 'div', 'dossier-loc-row');
      // Where a refusal is said, if one comes back from the clergy.
      const note = add(row, 'span', 'cc-value dossier-hidden');
      const btn = add(row, 'button', 'hud-action', 'Legitimise');
      if (lg.reason) {
        btn.disabled = true;
        // .hud-action has no disabled look; the hidden-fact dimming stands in.
        btn.classList.add('dossier-hidden');
        btn.title =
          `${lg.cost} piety (you have ${lg.piety}). ` +
          `${lg.reason.charAt(0).toUpperCase()}${lg.reason.slice(1)}.`;
      } else {
        btn.title =
          'Petition the clergy to declare this child trueborn — ' +
          `${lg.cost} piety (you have ${lg.piety})`;
      }
      btn.addEventListener('click', () => void this.petitionLegitimise(d, hooks, btn, note));
    }

    // THE FAITH ON HIS OWN WORD (marriage under strain P4/P6): on the lord's
    // own card, "Profess openly" (a faith kept in secret) and "Make it the
    // realm's faith". The server decides both; a button shows only when its
    // act is open. Read after the page is drawn, so the card never waits on it.
    if (isOwn && this.api) void this.drawFaithActs(d, hooks);

    // A MATCH (Realm Statecraft 3.4): on the lord's own unwed close kin a
    // "Seek a match" chip that opens the Rulers window's match form with this
    // soul chosen; on a promised soul the promise, in the minor fence's words
    // ("Promised by the houses to" a child, never "betrothed"). The server
    // decides both (statecraft kin_match); a babe in arms and the dead get
    // neither.
    if (this.api && !d.deceased && !isBabe) {
      const host = add(this.body, 'div', 'dossier-section dossier-match');
      host.style.display = 'none';
      void this.drawMatch(d.id, host);
    }

    // THE LORD'S SCHEMES AND THIS SOUL (C5, player_api page.intrigue — sent
    // only when there is something): one quiet line, the promise's twin.
    const intr = d.intrigue;
    if (!isOwn && intr && (intr.targeted_by_my_plot || (intr.in_my_plots ?? []).length)) {
      const host = add(this.body, 'div', 'dossier-section dossier-intrigue');
      const row = add(host, 'div', 'dossier-loc-row dossier-intrigue-row');
      const words = [
        intr.targeted_by_my_plot ? 'Your scheme is laid against them.' : '',
        (intr.in_my_plots ?? []).length ? 'They are in a scheme with you.' : '',
      ].filter(Boolean).join(' ');
      const t = add(row, 'button', 'dossier-loc-text dossier-intrigue-link', words) as HTMLButtonElement;
      t.type = 'button';
      t.title = 'Open the Intrigue Book on it';
      const plot = intr.targeted_by_my_plot || intr.in_my_plots[0];
      t.addEventListener('click', () => {
        this.close({ handoff: true });
        window.dispatchEvent(new CustomEvent('sovereign:open-intrigue', { detail: { plot } }));
      });
    }

    // WHO THEY ARE, straight under the titles: the character chips first, then
    // what the body shows. They used to sit BELOW the regard bars, jammed
    // against the last bar with no section of their own — a row of loose words
    // that read as a caption on the bars rather than a statement about the
    // soul. They belong at the head of the page, where they already sat on the
    // player's own card under his county.
    // HIDDEN TRAITS ride the same row, after the visible ones, drawn apart
    // (`.chip-hidden`): on another soul's card only what the player has been
    // positively told of them; on his OWN card every one of his, marked by who
    // has learned it of him. The server sends `hidden_traits` on his card alone.
    const hiddenChips = isOwn ? (d.hidden_traits ?? []) : (d.known_hidden_traits ?? []);
    // ONE ROW for nature and body alike (user, 2026-10-19): the body's marks on
    // a row of their own read as a stray second line under the traits.
    const physChips = d.physical_traits ?? [];
    const showNature = (d.traits.length > 0 || hiddenChips.length > 0) && !isBabe;
    const chipRow = showNature || physChips.length > 0
      ? add(this.body, 'div', 'dossier-chips dossier-chips-head') : null;
    if (showNature && chipRow) {
      const tr = chipRow;
      for (const t of d.traits) add(tr, 'span', 'hud-chip chip-trait', t);
      for (const t of hiddenChips) {
        if (!isOwn) {
          const chip = add(tr, 'span', 'hud-chip chip-trait chip-hidden', t);
          chip.title = 'A hidden trait you have learned';
          continue;
        }
        // His own: the ledger's answer for this trait. No answer at all (an
        // older server, or the ledger unreadable) claims nothing about who knows.
        const knownBy = d.hidden_traits_known_by ? (d.hidden_traits_known_by[t] ?? []) : null;
        const chip = add(tr, 'span', 'hud-chip chip-hidden', t);
        if (knownBy === null) {
          chip.title = 'A hidden trait of yours';
        } else if (knownBy.length > 0) {
          chip.classList.add('chip-hidden-known');
          const names = knownBy.slice(0, 6).map((k) => k.name).join(', ');
          chip.title = knownBy.length > 6
            ? `Known to: ${names} and ${knownBy.length - 6} more`
            : `Known to: ${names}`;
        } else {
          chip.title = 'Known to no one you know of';
        }
      }
    }
    // What the body shows — anyone who has laid eyes on them knows these.
    // A paired name ("Beautiful/Handsome") is said for THIS soul's sex.
    if (chipRow) for (const t of physChips) add(chipRow, 'span', 'hud-chip chip-phys', sexedTraitName(t, d.gender));

    // THE TABS (user, 2026-10-18). The page had grown into one long scroll of
    // a dozen sections, two stacks of bars running under each other. The head
    // above (titles, match, traits) stays; the rest is dealt into four leaves
    // the way the folio windows do it, on the dossier's own parchment:
    //   Person   — their regard, what you remember, deeds, bonds
    //   Look     — bearing today, appearance, attire
    //   Standing — skills, possessions
    //   Hearsay  — what you were told
    // An empty leaf wears no tab. The open leaf is remembered between cards.
    const tabRow = add(this.body, 'div', 'dossier-tabrow');
    tabRow.setAttribute('role', 'tablist');
    const leaves = add(this.body, 'div', 'dossier-leaves');
    const leaf = (id: DossierTab): HTMLElement => {
      const l = add(leaves, 'div', 'dossier-leaf');
      l.dataset.leaf = id;
      return l;
    };
    const pane = { person: leaf('person'), look: leaf('look'), standing: leaf('standing'), hearsay: leaf('hearsay') };

    // THE FIVE SKILLS — a FEELING, never a number (user, 2026-10-18: "I don't
    // want something like that defined by a number"). One fuzzy band each on
    // the regard grid, blurred server-side by how well the lord knows them:
    // tight with its word when known (kin, council, or seen at it), wide once
    // met, very wide for a stranger — a rough idea, never nothing.
    if (d.skills && d.skills.length && !isBabe) {
      const sec = add(pane.standing, 'div', 'dossier-section');
      renderRegardBars(sec, d.skills.map((k) => ({
        label: SKILL_LABEL[k.name] ?? k.name.charAt(0).toUpperCase() + k.name.slice(1),
        state: k.tier,
        band: k.band ? { lo: k.band[0], hi: k.band[1] } : null,
        word: k.word ?? (k.tier === 'stranger' ? 'A rough guess' : ''),
      })), { title: 'Skills', mid: SKILL_MID });
    }

    // KNOWN TO YOU ALONE (bug inbox 10-20): the lord's own Person leaf was
    // near empty — no regard for himself, no memories of himself. It shows
    // what every other page keeps from him: how he loves, how he speaks, his
    // nature, his ambitions and what he prizes. The server sends it on his
    // own page only.
    const ss = isOwn ? d.self_sheet : null;
    if (ss) {
      const rows: [string, string][] = [];
      if (ss.sexuality) rows.push(['Loves', ss.sexuality]);
      if (ss.values?.length) rows.push(['Prizes', ss.values.join(', ')]);
      if (ss.goals?.length) rows.push(['Ambitions', ss.goals.join('; ')]);
      if (rows.length || ss.personality || ss.voice) {
        const sec = add(pane.person, 'div', 'dossier-section');
        add(sec, 'div', 'cc-section-title', 'Known to you alone');
        for (const [k, v] of rows) {
          const row = add(sec, 'div', 'cc-row');
          add(row, 'span', 'cc-key', k);
          add(row, 'span', 'cc-value', v);
        }
        if (ss.personality) add(sec, 'p', 'dossier-prose dossier-dim', ss.personality);
        if (ss.voice) add(sec, 'p', 'dossier-prose dossier-dim', `Your voice: ${ss.voice}`);
      }
    }

    // Their regard for you — one FUZZY BAR per feeling, never a number
    // (shared renderer; the intro spotlight draws the same grid).
    if (d.their_regard_bars.length && !isBabe) {
      const sec = add(pane.person, 'div', 'dossier-section');
      renderRegardBars(sec, d.their_regard_bars, { title: 'Their regard for you' });
    }

    // How they are carrying themselves TODAY — drunk, wounded, grieving. These
    // pass; the trait chips above do not, which is why they are kept apart.
    const bearing = d.bearing ?? [];
    if (bearing.length > 0) {
      const sec = add(pane.look, 'div', 'dossier-section');
      add(sec, 'div', 'cc-section-title', 'Bearing');
      const row = add(sec, 'div', 'dossier-chips');
      for (const b of bearing) add(row, 'span', 'hud-chip chip-bearing', b);
    }

    // What you can see with your own eyes: the face, the body, then the dress.
    //
    // `d.physique` is the COMPLETE mechanical body line — build, height and
    // weight, shoulders and waist, bust, hair, eyes, face, hips, buttocks, legs —
    // and the written prose above it no longer names the bust or the seat (they
    // were taken out of the prose prompts on purpose). It is NOT drawn open:
    // three descriptions of one body running down the page (the chips, the
    // prose, the sheet) was two too many. It is drawn on a CLICK of the section
    // title or the prose, closed by default and closed again on every open.
    // The "in full" list is LABELLED ROWS (user, 2026-10-22: the run-on line
    // read as a wall), so it adds something even for a thin soul whose prose IS
    // the physique line, and every seen soul gets it. An older server sends no
    // rows: then the old sentence, and nothing at all when it matches the prose.
    if (d.appearance) {
      const sec = add(pane.look, 'div', 'dossier-section');
      const title = add(sec, 'div', 'cc-section-title', 'Appearance');
      const prose = add(sec, 'p', 'dossier-prose', d.appearance);
      const bodyRows = d.physique_rows ?? [];
      const bodyInFull = (d.physique ?? '').trim();
      if (bodyRows.length > 0
          || (bodyInFull && bodyInFull.toLowerCase() !== d.appearance.trim().toLowerCase())) {
        const caret = add(title, 'span', 'dossier-appearance-caret', '▸');
        caret.setAttribute('aria-hidden', 'true');
        const full = add(sec, 'div', 'dossier-appearance-full');
        full.style.display = 'none';
        add(full, 'div', 'hud-journal-head', 'The body, in full');
        if (bodyRows.length > 0) {
          const grid = add(full, 'dl', 'dossier-body-rows');
          for (const r of bodyRows) {
            add(grid, 'dt', 'dossier-body-label', r.label);
            add(grid, 'dd', 'dossier-body-value', r.value);
          }
        } else {
          add(full, 'p', 'dossier-prose dossier-dim', bodyInFull);
        }
        title.classList.add('dossier-appearance-toggle');
        title.setAttribute('role', 'button');
        title.tabIndex = 0;
        title.setAttribute('aria-expanded', 'false');
        title.title = 'Click for the body in full';
        prose.classList.add('dossier-appearance-toggle');
        prose.title = 'Click for the body in full';
        const toggle = (): void => {
          const opening = full.style.display === 'none';
          full.style.display = opening ? '' : 'none';
          caret.textContent = opening ? '▾' : '▸';
          title.setAttribute('aria-expanded', opening ? 'true' : 'false');
        };
        title.addEventListener('click', toggle);
        title.addEventListener('keydown', (e: KeyboardEvent) => {
          if (e.key !== 'Enter' && e.key !== ' ') return;
          e.preventDefault(); // Space would otherwise scroll the card
          toggle();
        });
        // The prose is a mouse target only (the title is the keyboard one), and
        // a drag-select across it must not fold the body away under the reader.
        prose.addEventListener('click', () => {
          if ((window.getSelection()?.toString() || getSelectionText()) !== '') return;
          toggle();
        });
      }
    }
    if (d.clothing) {
      const sec = add(pane.look, 'div', 'dossier-section');
      add(sec, 'div', 'cc-section-title', 'Attire');
      add(sec, 'p', 'dossier-prose dossier-dim', d.clothing);
    }

    // What YOU remember OF THEM — the one line each, in quotes, with the date
    // above it. The full prose is a click away on the rows that carry one: a
    // page of six whole memories was a wall, and the summary is the thing you
    // scan for. The player's OWN memories are not here at all — they read in
    // their own lightbox off the ✎ control in the header, since a man's forty
    // years of remembering is not a section of a dossier about him.
    if (!isOwn && d.memories.length > 0) {
      const sec = add(pane.person, 'div', 'dossier-section dossier-memory-prose');
      add(sec, 'div', 'cc-section-title', 'What you remember of them');
      this.renderMemoryProse(sec, d.memories);
    }

    // DEEDS live in the Deeds window now (bug inbox 2026-10-20): the header's
    // Deeds button opens it filtered to this soul — what you know of them,
    // their repute, and what they saw of you. No deeds block here.

    // The bonds that are not blood, as FACES. The kin LIST that used to stand
    // here is gone — the family tree control draws all of it and draws it
    // better; what a kin row could never show is the friend, the lover and the
    // rival, which is the half of a life a pedigree has no column for.
    const rels = d.relationships ?? [];
    if (rels.length > 0) {
      const sec = add(pane.person, 'div', 'dossier-section');
      add(sec, 'div', 'cc-section-title', 'Relationships');
      const row = add(sec, 'div', 'dossier-rels');
      const KIND_CHIP: Record<string, string> = {
        friend: 'chip-good',
        lover: 'chip-love',
        rival: 'chip-bad',
      };
      const KIND_LABEL: Record<string, string> = {
        friend: 'Friend',
        lover: 'Lover',
        rival: 'Rival',
      };
      for (const r of rels) {
        const tile = add(row, 'button', 'dossier-rel');
        tile.type = 'button';
        tile.title = `${r.name} — open their dossier`;
        const face = add(tile, 'span', 'dossier-rel-face');
        // OI-2580: show a relation's house arms on blank/unpainted tiles (and on
        // image load failure) instead of leaving an empty dashed frame.
        const fillBlank = () => {
          face.classList.add('dossier-rel-blank');
          const nm = (r.name ?? '').trim();
          if (!this.api || !r.id || !nm || nm === '?' || /^someone$/i.test(nm)) return;
          void armsOf(this.api.base, r.id, true).then((e) => {
            if (!e || !face.isConnected || face.querySelector('img')) return;
            face.classList.remove('dossier-rel-blank');
            Object.assign(face.style, { display: 'flex', alignItems: 'center', justifyContent: 'center' });
            face.innerHTML = shieldSvg(e.arms, 44);
            tile.title = `${r.name} (${armsTitle(e)}) — open their dossier`;
          });
        };
        if (r.portrait) {
          const img = document.createElement('img');
          img.alt = r.name;
          img.decoding = 'async';
          // A non-null `portrait` means a likeness EXISTS; the canonical URL
          // for it is the API's own, which carries the backend origin the
          // client is actually talking to.
          img.src = this.api ? this.api.portraitUrl(r.id, 'avatar') : r.portrait;
          // A face that will not load falls back cleanly to their house arms or
          // the dashed empty frame, rather than a broken-image glyph.
          img.addEventListener('error', () => { img.remove(); fillBlank(); });
          face.appendChild(img);
        } else {
          fillBlank();
        }
        add(tile, 'span', 'dossier-rel-name', r.name);
        add(tile, 'span', `hud-chip dossier-rel-kind ${KIND_CHIP[r.kind] ?? ''}`,
          KIND_LABEL[r.kind] ?? r.kind);
        if (hooks.onOpen) tile.addEventListener('click', () => hooks.onOpen?.(r.id));
      }
    }

    // TRUE FATHER (paternity): only what the lord knows - a named sire, or
    // that the child is not its legal father's and no more.
    if (d.true_father) {
      const tf = d.true_father;
      const sec = add(pane.standing, 'div', 'dossier-section');
      add(sec, 'div', 'cc-section-title', 'Their blood');
      const row = add(sec, 'div', 'dossier-fact');
      add(row, 'span', 'cc-key', tf.suspected ? 'True father (you suspect)' : 'True father');
      const val = add(row, 'span', tf.name ? 'cc-value' : 'cc-value dossier-dim',
        tf.name || (tf.named_father ? 'not the man named as father; whose, you cannot say'
                                    : 'unknown to you'));
      if (tf.cid && hooks.onOpen) {
        val.style.cursor = 'pointer';
        val.addEventListener('click', () => hooks.onOpen?.(tf.cid));
      }
    }

    // OI-1096: Godparents & Godchildren (recorded via `godparent` deeds).
    const gps = d.godparents ?? [];
    const gcs = d.godchildren ?? [];
    if (gps.length || gcs.length) {
      const sec = add(pane.standing, 'div', 'dossier-section');
      add(sec, 'div', 'cc-section-title', 'Sacred bonds');
      const addBondRow = (label: string, entries: { id: string; name: string }[]) => {
        for (const g of entries) {
          const row = add(sec, 'div', 'dossier-loc-row');
          add(row, 'span', 'cc-key', label);
          const nm = add(row, 'button', 'dossier-loc-text', g.name) as HTMLButtonElement;
          nm.type = 'button';
          nm.title = `Open ${g.name}'s dossier`;
          if (hooks.onOpen) nm.addEventListener('click', () => hooks.onOpen?.(g.id));
          if (g.id !== hooks.youId && !d.deceased) {
            const wr = add(row, 'button', 'hud-action', 'Write / Send for') as HTMLButtonElement;
            wr.type = 'button';
            wr.title = `Send word or a gift to ${g.name}`;
            wr.addEventListener('click', () => {
              this.close({ handoff: true });
              window.dispatchEvent(new CustomEvent('sovereign:open-letter', { detail: { to: g.id } }));
            });
          }
        }
      };
      addBondRow('Godparent', gps);
      addBondRow('Godchild', gcs);
    }

    if (d.items.length > 0) {
      const sec = add(pane.standing, 'div', 'dossier-section');
      add(sec, 'div', 'cc-section-title', 'Possessions you know of');
      for (const it of d.items) {
        const row = add(sec, 'div', 'dossier-kin-row');
        add(row, 'span', 'cc-value', it.name);
        add(row, 'span', 'cc-key', it.bonus || `worth ${fmtLSD(it.value)}`);
      }
    }

    // `d.soul_rows` — what they have TOLD you of themselves — is deliberately
    // not drawn as a section. Saying it twice on one page made the dossier
    // read as two dossiers. The ledger is the header pip (toggleKnown), and
    // since bug inbox 10-29 the pip's "Their secret" row carries the secret's
    // own words from soul_rows — knowing a secret means seeing it. The field
    // stays in the payload and the type (the parley writer and the prompts
    // still hang off it).

    // The ledger: what you know, how you came to know it. Collapsed — it is a
    // record to consult, not a thing to read every time. Unlearned facts are
    // deliberately NOT listed: sixteen "Unknown to you" rows is noise, and the
    // counter already tells you there is more of this person to find.
    // The ledger left the page for the header pip (see knownPip): a list of
    // sixteen rows was bookkeeping, not a portrait.

    // What you were TOLD — which is not the same as what is true.
    const claims = d.claims ?? [];
    if (claims.length > 0) {
      const sec = add(pane.hearsay, 'div', 'dossier-section');
      add(sec, 'div', 'cc-section-title', 'What you were told');
      for (const c of claims) {
        const row = add(sec, 'div', 'dossier-fact');
        add(row, 'span', 'cc-key', FACT_LABEL[c.key] ?? c.key);
        add(row, 'span', 'cc-value dossier-dim', String(c.claim));
      }
    }

    this.wireTabs(tabRow, pane);


    // Developer x-ray: the full unmasked graph record, when the debug toggle is on.
    if (settings.current.debugDossier && this.api) this.appendDebugSection(d.id);

    this.root.style.display = '';
  }

  /**
   * Memories, SHORT: the date as a small label, the one-line summary in quotes
   * under it, and nothing else until you ask. A row that carries a narrative of
   * its own wears a ▸ and unfolds it in place; a row whose narrative is only
   * the summary again wears nothing, because a caret that opens a repetition is
   * a lie about there being more.
   *
   * The long form came first and was the wrong call: six whole paragraphs made
   * the page a wall and buried the ledger under it. The summary is the thing a
   * reader scans; the prose is the thing they choose.
   *
   * Six show at once, and the rest wait behind "Show all".
   */
  private renderMemoryProse(
    sec: HTMLElement,
    rows: { summary: string; date: string | null; narrative?: string | null }[],
  ): void {
    const paint = (m: { summary: string; date: string | null; narrative?: string | null }) => {
      const entry = document.createElement('div');
      entry.className = 'dossier-memory';
      if (m.date) {
        const when = document.createElement('div');
        when.className = 'hud-journal-head';
        when.textContent = m.date;
        entry.appendChild(when);
      }
      // A memory row can arrive with no summary (the server's own_memories
      // loop skips those; the about-them loop did not) — never let one
      // null line throw the whole card away.
      const summary = (m.summary ?? '').trim();
      const isConv = summary.startsWith('Witnessed Conversation:') || summary.includes('\n- ');
      let quoted = `“${summary.replace(/^["“]|["”]$/g, '')}”`;
      if (isConv) {
        const lines = summary.split('\n');
        const firstLine = lines.find((l) => l.trim().startsWith('- '))
          ?? lines.find((l) => l.trim().length > 0 && !l.trim().startsWith('Witnessed Conversation:'))
          ?? summary;
        let spoken = firstLine.trim().replace(/^-\s*/, '');
        // when.render_line: `Name (to X, whispering, 10:14 AM): "text"` -
        // the bracketed label goes, the name and the words stay.
        spoken = spoken
          .replace(/^([^(:]+?)\s*\([^)]*\)\s*:/, '$1:')
          .replace(/^([^:]+:\s*)["“]/, '$1')
          .replace(/["”]$/, '')
          .trim();
        const ellipsis = spoken.endsWith('…') || spoken.endsWith('...') ? '' : '…';
        if (ellipsis && spoken.endsWith('.')) spoken = spoken.slice(0, -1);
        quoted = `“${spoken}${ellipsis}”`;
      }
      const narrative = (m.narrative ?? '').trim();
      const hasMore = isConv || (narrative.length > 0 && narrative !== summary);
      if (!hasMore) {
        const para = document.createElement('p');
        para.className = 'dossier-prose dossier-dim dossier-memory-line';
        para.textContent = quoted;
        entry.appendChild(para);
        return entry;
      }
      // A button, not a div with a click handler: the row is a real control and
      // must answer the keyboard the way every other one on this card does.
      const line = document.createElement('button');
      line.type = 'button';
      line.className = 'dossier-prose dossier-dim dossier-memory-line dossier-memory-toggle';
      const caret = document.createElement('span');
      caret.className = 'dossier-memory-caret';
      caret.textContent = '▸';
      line.append(caret, document.createTextNode(quoted));
      const full = document.createElement('p');
      full.className = 'dossier-prose dossier-memory-full';
      full.textContent = isConv ? summary : narrative;
      if (isConv) {
        full.style.whiteSpace = 'pre-wrap';
      }
      full.style.display = 'none';
      line.setAttribute('aria-expanded', 'false');
      line.title = 'Read it whole';
      line.addEventListener('click', () => {
        const opening = full.style.display === 'none';
        full.style.display = opening ? '' : 'none';
        caret.textContent = opening ? '▾' : '▸';
        line.setAttribute('aria-expanded', opening ? 'true' : 'false');
      });
      entry.append(line, full);
      return entry;
    };
    const SHOWN = 6;
    for (const m of rows.slice(0, SHOWN)) sec.appendChild(paint(m));
    if (rows.length <= SHOWN) return;
    const rest = document.createElement('div');
    rest.className = 'dossier-memory-rest';
    rest.style.display = 'none';
    for (const m of rows.slice(SHOWN)) rest.appendChild(paint(m));
    sec.appendChild(rest);
    const more = document.createElement('button');
    more.className = 'dossier-kin-link dossier-memory-more';
    const label = `Show all (${rows.length})`;
    more.textContent = label;
    more.addEventListener('click', () => {
      const opening = rest.style.display === 'none';
      rest.style.display = opening ? '' : 'none';
      more.textContent = opening ? 'Show fewer' : label;
    });
    sec.appendChild(more);
  }

  /**
   * The Years: everything this soul carries a date for, oldest first — births
   * and marriages and deaths, the long memories, what they did in play, the
   * turning points of a shared history, the year a friendship or a rivalry
   * began. A lightbox for the same reason the pedigree is one: the dossier's
   * column has no room for a chronicle, and the page underneath is left
   * standing so Back hands the reader straight back to it.
   */
  private async showTimeline(d: DossierPayload): Promise<void> {
    const api = this.api;
    if (!api) return;
    const token = ++this.timeToken;
    const { body } = this.openTimeBox(d.name);

    const loading = document.createElement('div');
    loading.className = 'cc-loading';
    loading.textContent = 'Consulting the chronicles…';
    body.replaceChildren(loading);

    let data: TimelinePayload | null = null;
    try {
      data = await api.characterTimeline(d.id);
    } catch (err) {
      console.error('[card] timeline failed:', err);
    }
    // The reader moved on while the chronicles were consulted.
    if (token !== this.timeToken || !this.isOpen()) {
      if (token !== this.timeToken) this.closeTimeBox();
      return;
    }

    body.replaceChildren();
    if (!data) {
      const err = document.createElement('div');
      err.className = 'cc-loading';
      err.textContent = 'The chronicles are out of reach — is the backend awake?';
      body.appendChild(err);
      return;
    }
    if (data.entries.length === 0) {
      const empty = document.createElement('div');
      empty.className = 'cc-loading';
      empty.textContent = 'Nothing is set down of these years.';
      body.appendChild(empty);
      return;
    }

    // The entries arrive sorted ascending, so a year heading is owed wherever
    // the year changes — no grouping pass, and no re-sorting of the server's
    // order (the date within a year is its tiebreak, and it knows it).
    const list = document.createElement('div');
    list.className = 'cc-timeline';
    let year: number | null = null;
    for (const e of data.entries) {
      if (e.year !== year) {
        year = e.year;
        const head = document.createElement('div');
        head.className = 'cc-tl-year';
        head.textContent = String(e.year);
        list.appendChild(head);
      }
      const row = document.createElement('div');
      row.className = `cc-tl-row tl-${e.kind}`;
      const dot = document.createElement('span');
      dot.className = 'cc-tl-dot';
      row.appendChild(dot);
      const when = document.createElement('div');
      when.className = 'cc-tl-when';
      when.textContent = e.label;
      row.appendChild(when);
      const main = document.createElement('div');
      main.className = 'cc-tl-main';
      const title = document.createElement('div');
      title.className = 'cc-tl-title';
      title.textContent = e.title;
      if (e.about) {
        const who = document.createElement('span');
        who.className = 'cc-tl-about';
        who.textContent = ` — with ${e.about.name}`;
        title.appendChild(who);
      }
      main.appendChild(title);
      if (e.body) {
        const prose = document.createElement('p');
        prose.className = 'dossier-prose dossier-dim cc-tl-body';
        prose.textContent = e.body;
        main.appendChild(prose);
      }
      row.appendChild(main);
      list.appendChild(row);
    }
    body.appendChild(list);
  }

  /** The veil, the parchment panel and its heading. Built once, reused after. */
  private openTimeBox(name: string): { body: HTMLElement; title: HTMLElement } {
    if (!this.timeBox) {
      const box = document.createElement('div');
      box.className = 'cc-lightbox cc-treebox cc-timebox';
      box.innerHTML =
        '<div class="hud-chart-panel">' +
        '<div class="hud-chart-head">' +
        '<span class="hud-chart-title"></span>' +
        '<button class="cc-paint-now cc-tree-back" type="button">← Back</button>' +
        '</div>' +
        '<div class="hud-chart-body hud-chart-scroll"></div>' +
        '</div>';
      // The veil closes; the panel does not.
      box.addEventListener('click', (e) => {
        if (e.target === box) this.closeTimeBox();
      });
      const back = box.querySelector('.cc-tree-back');
      if (back) back.addEventListener('click', () => this.closeTimeBox());
      this.overlayHost().appendChild(box);
      this.timeBox = box;
    }
    const title = this.timeBox.querySelector('.hud-chart-title') as HTMLElement;
    const body = this.timeBox.querySelector('.hud-chart-body') as HTMLElement;
    title.textContent = `The Years of ${name}`;
    body.scrollTop = 0;
    body.scrollLeft = 0;
    this.timeBox.style.display = 'flex';

    // Escape closes the CHRONICLE, not the dossier under it.
    if (this.escTime) window.removeEventListener('keydown', this.escTime, true);
    this.escTime = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopImmediatePropagation();
      this.closeTimeBox();
    };
    window.addEventListener('keydown', this.escTime, true);
    return { body, title };
  }

  private closeTimeBox(): void {
    if (this.timeBox) this.timeBox.style.display = 'none';
    if (this.escTime) {
      window.removeEventListener('keydown', this.escTime, true);
      this.escTime = null;
    }
  }

  /**
   * WHAT HE REMEMBERS — the lord's own long memories, on his own card alone.
   *
   * They used to run down the dossier body, which was the wrong place for them
   * twice over: a dossier answers "what do I know of this person", and on your
   * own page forty years of remembering pushed the standing, the regard and the
   * ledger below the fold. So they read here instead, in the same parchment
   * lightbox the years use, off the ✎ control in the header.
   *
   * No fetch: `own_memories` is already in the payload, newest first, and it is
   * shown whole rather than folded — a reader who opened this asked for it.
   */
  private openMemBox(
    name: string,
    rows: { summary: string; narrative: string | null; date: string | null }[],
  ): void {
    if (!this.memBox) {
      const box = document.createElement('div');
      box.className = 'cc-lightbox cc-treebox cc-timebox cc-membox';
      box.innerHTML =
        '<div class="hud-chart-panel">' +
        '<div class="hud-chart-head">' +
        '<span class="hud-chart-title"></span>' +
        '<button class="cc-paint-now cc-tree-back" type="button">← Back</button>' +
        '</div>' +
        '<div class="hud-chart-body hud-chart-scroll"></div>' +
        '</div>';
      // The veil closes; the panel does not.
      box.addEventListener('click', (e) => {
        if (e.target === box) this.closeMemBox();
      });
      const back = box.querySelector('.cc-tree-back');
      if (back) back.addEventListener('click', () => this.closeMemBox());
      this.overlayHost().appendChild(box);
      this.memBox = box;
    }
    const title = this.memBox.querySelector('.hud-chart-title') as HTMLElement;
    const body = this.memBox.querySelector('.hud-chart-body') as HTMLElement;
    title.textContent = `What ${name} remembers`;
    body.replaceChildren();
    if (rows.length === 0) {
      const empty = document.createElement('div');
      empty.className = 'cc-loading';
      empty.textContent = 'Nothing is set down of these years.';
      body.appendChild(empty);
    }
    for (const m of rows) {
      const entry = document.createElement('div');
      entry.className = 'dossier-memory';
      if (m.date) {
        const when = document.createElement('div');
        when.className = 'hud-journal-head';
        when.textContent = m.date;
        entry.appendChild(when);
      }
      const para = document.createElement('p');
      const narrative = (m.narrative ?? '').trim();
      // The narrative when there is one, else the summary in quotes — the SAME
      // fallback the opening chronicle uses, so a memory does not change its
      // wording between the intro and this page.
      if (narrative && narrative !== m.summary.trim()) {
        para.className = 'dossier-prose';
        para.textContent = narrative;
      } else {
        para.className = 'dossier-prose dossier-dim';
        para.textContent = `“${m.summary.replace(/^["“]|["”]$/g, '')}”`;
      }
      entry.appendChild(para);
      body.appendChild(entry);
    }
    body.scrollTop = 0;
    body.scrollLeft = 0;
    this.memBox.style.display = 'flex';

    // Escape closes the BOOK, not the dossier under it.
    if (this.escMem) window.removeEventListener('keydown', this.escMem, true);
    this.escMem = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopImmediatePropagation();
      this.closeMemBox();
    };
    window.addEventListener('keydown', this.escMem, true);
  }

  private closeMemBox(): void {
    if (this.memBox) this.memBox.style.display = 'none';
    if (this.escMem) {
      window.removeEventListener('keydown', this.escMem, true);
      this.escMem = null;
    }
  }

  /**
   * The Family view: this soul's kin, drawn as a pedigree chart OVER the dossier.
   *
   * It is a lightbox and not a page swap because the chart needs room the
   * dossier's ~520px column has not got: a lord with three wives and nine
   * children is two thousand pixels wide before it is anything. The dossier is
   * left standing underneath, untouched — Escape or a click on the veil hands
   * the reader back to the page they were on, with no refetch and no rebuild,
   * exactly as the portrait lightbox does.
   */
  private async showFamilyTree(d: DossierPayload, hooks: DossierHooks): Promise<void> {
    const api = this.api;
    if (!api) return;
    const token = ++this.treeToken;
    const { body, title } = this.openTreeBox(d.name);

    const loading = document.createElement('div');
    loading.className = 'cc-loading';
    loading.textContent = 'Consulting the chronicles…';
    body.replaceChildren(loading);

    let data: FamilyTreePayload | null = null;
    try {
      // Under the debug toggle the fog comes off, so a house whose every
      // member is an unenriched placeholder draws something instead of nothing.
      data = await api.characterTree(d.id, settings.current.debugDossier);
    } catch (err) {
      console.error('[card] family tree failed:', err);
    }
    // The reader moved on while the chronicles were consulted — whatever they
    // are looking at now, it is not this tree.
    if (token !== this.treeToken || !this.isOpen()) {
      if (token !== this.treeToken) this.closeTreeBox();
      return;
    }

    body.replaceChildren();
    if (!data) {
      const err = document.createElement('div');
      // NOT .hud-empty: that paints parchment text, which is the panel's own
      // background. The card's own quiet-note class instead.
      err.className = 'cc-loading';
      err.textContent = 'The chronicles are out of reach — is the backend awake?';
      body.appendChild(err);
      return;
    }

    title.textContent = `The House of ${data.root.house ?? data.root.name}`;

    // Whose face is the player's: the HUD tells us outright; failing that, the
    // 'Player' role on this very dossier is the same answer for its root.
    const youId = hooks.youId ?? (d.roles.includes('Player') ? d.id : undefined);
    renderFamilyTree(body, data, {
      onOpen: (id) => {
        // Walking to another soul closes the chart: the dossier beneath is
        // about to become somebody else's, and a pedigree left standing over it
        // would claim to be theirs.
        this.closeTreeBox();
        hooks.onOpen?.(id);
      },
      youId,
      // The lord's OWN face on someone else's tree is a face like any other:
      // it opens his card. Off by default in FamilyTree (a self-click is a dead
      // link on the intro slides, which have no dossier to show), so a host
      // that CAN show one must ask — the HUD's House panel already does
      // (HUDBar.ts:942, `selfOpens: true`), and this is the same fix in the
      // same words. `hooks.onOpen` draws exactly that dossier.
      selfOpens: true,
      focusId: d.id,
      portraitBase: api.base,
      emptyClass: 'cc-loading',
      mode: 'lightbox',
    });

    // clientWidth counts the body's own padding; the chart may not have it.
    const chart = body.querySelector('.hud-chart');
    if (chart instanceof HTMLElement) fitChartToWidth(chart, Math.max(0, body.clientWidth - 24));

    const scroller = body.querySelector<HTMLElement>('.hud-chart-scroll') ?? body;
    enableChartPan(scroller);
  }

  /** The veil, the parchment panel and its heading. Built once, reused after. */
  private openTreeBox(name: string): { body: HTMLElement; title: HTMLElement } {
    if (!this.treeBox) {
      const box = document.createElement('div');
      box.className = 'cc-lightbox cc-treebox';
      box.innerHTML =
        '<div class="hud-chart-panel">' +
        '<div class="hud-chart-head">' +
        '<span class="hud-chart-title"></span>' +
        '<button class="cc-paint-now cc-tree-back" type="button">← Back</button>' +
        '</div>' +
        '<div class="hud-chart-body hud-chart-scroll"></div>' +
        '</div>';
      // The veil closes; the panel does not. A click on a face must not fold
      // the chart away underneath the reader's own finger.
      box.addEventListener('click', (e) => {
        if (e.target === box) this.closeTreeBox();
      });
      const back = box.querySelector('.cc-tree-back');
      if (back) back.addEventListener('click', () => this.closeTreeBox());
      this.overlayHost().appendChild(box);
      this.treeBox = box;
    }
    const title = this.treeBox.querySelector('.hud-chart-title') as HTMLElement;
    const body = this.treeBox.querySelector('.hud-chart-body') as HTMLElement;
    title.textContent = `The House of ${name}`;
    body.scrollTop = 0;
    body.scrollLeft = 0;
    this.treeBox.style.display = 'flex';

    // Escape must close the CHART, not the dossier under it — capture it, eat
    // it, and take the listener away the moment the chart is down. Opening the
    // chart twice over must not leave the first listener hanging.
    if (this.escTree) window.removeEventListener('keydown', this.escTree, true);
    this.escTree = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopImmediatePropagation();
      this.closeTreeBox();
    };
    window.addEventListener('keydown', this.escTree, true);
    return { body, title };
  }

  private closeTreeBox(): void {
    if (this.treeBox) this.treeBox.style.display = 'none';
    if (this.escTree) {
      window.removeEventListener('keydown', this.escTree, true);
      this.escTree = null;
    }
  }

  /** DEV: the Whereabouts section's slot for the exact room (debug toggle). */
  private debugWhereHost: HTMLElement | null = null;
  private whereBtn: HTMLButtonElement | null = null;
  private whereNav: HudNav | null = null;
  private lastDebugWhere: DebugDump['where'] | null = null;

  private updateWhereButton(): void {
    if (!this.whereBtn || !this.whereNav) return;
    const nav = this.whereNav;
    const dbg = settings.current.debugDossier && this.lastDebugWhere?.live;
    const targetBuilding = dbg ? (this.lastDebugWhere!.live!.building_id ?? nav.interior) : nav.interior;
    // (P3.10) "Show" for anyone in the place on screen - the keep's building or the street's ground
    const inSameBuilding = isHere({ ...nav, interior: targetBuilding });
    // 2026-10-08: restyled parchment button instead of bottom-HUD hud-action
    if (inSameBuilding) {
      this.whereBtn.textContent = 'Show';
      this.whereBtn.title = herePlace('settlement') ? 'Show' : 'Show room';
      this.whereBtn.className = 'cc-goto-btn';
    } else {
      this.whereBtn.textContent = 'Travel';
      this.whereBtn.title = 'Travel there';
      this.whereBtn.className = 'cc-goto-btn cc-goto-btn--travel';
    }
  }

  /** DEV: append the raw graph record for this character (lazy-fetched). */
  private appendDebugSection(cid: string): void {
    const api = this.api;
    if (!api) return;
    const details = document.createElement('details');
    details.className = 'dossier-section dossier-debug';
    details.open = true;
    const summary = document.createElement('summary');
    summary.className = 'cc-section-title';
    summary.textContent = '⚙ Debug — full graph record';
    details.appendChild(summary);
    const box = document.createElement('div');
    box.className = 'debug-body';
    box.textContent = 'Loading raw record…';
    details.appendChild(box);
    this.body.appendChild(details);
    void api
      .debugDump(cid)
      .then((dump) => this.renderDebugDump(box, dump))
      .catch((e: unknown) => {
        const detail = (e as { detail?: unknown } | null)?.detail;
        box.textContent = `Debug fetch failed: ${typeof detail === 'string' ? detail : String(e)}`;
      });
  }

  private renderDebugDump(host: HTMLElement, dump: DebugDump): void {
    host.replaceChildren();
    const fmt = (v: unknown): string =>
      Array.isArray(v)
        ? v.length
          ? v.join(', ')
          : '[]'
        : v === null || v === undefined
          ? '—'
          : typeof v === 'object'
            ? JSON.stringify(v)
            : String(v);
    // heading()/line()/memGroup() append to whatever container is CURRENT, so
    // the collapsed folds at the bottom reuse them untouched.
    let cur: HTMLElement = host;
    const heading = (t: string): void => {
      const h = document.createElement('div');
      h.className = 'debug-head';
      h.textContent = t;
      cur.appendChild(h);
    };
    const line = (label: string, value: string): void => {
      const row = document.createElement('div');
      row.className = 'debug-row';
      const k = document.createElement('span');
      k.className = 'debug-key';
      k.textContent = label;
      const v = document.createElement('span');
      v.className = 'debug-val';
      v.textContent = value;
      row.append(k, v);
      cur.appendChild(row);
    };
    /** A collapsed dropdown whose summary carries what used to be a heading. */
    const fold = (title: string, fill: () => void): void => {
      const det = document.createElement('details');
      det.className = 'debug-raw';
      const sum = document.createElement('summary');
      sum.textContent = title;
      det.appendChild(sum);
      const inner = document.createElement('div');
      det.appendChild(inner);
      host.appendChild(det);
      const prev = cur;
      cur = inner;
      try {
        fill();
      } finally {
        cur = prev;
      }
    };

    // The exact room, in the Whereabouts section. Both books are named so a
    // disagreement (client body vs. server belief) shows at a glance.
    if (dump.where) {
      this.lastDebugWhere = dump.where;
      this.updateWhereButton();
      const nm = (r: { id: string; name: string | null; type: string | null } | null): string =>
        r ? `${r.name ?? '?'} [${r.type ?? '?'}] ${r.id}` : '—';
      // 2026-10-08: group whereabouts under its own debug heading and include room chain
      heading('Whereabouts');
      line('room (live)', nm(dump.where.live));
      line('room (edge)', nm(dump.where.edge));
      if (dump.where.chain.length) line('chain', dump.where.chain.join(' ← '));
      if (this.debugWhereHost) {
        this.debugWhereHost.replaceChildren();
        const w = this.debugWhereHost;
        const row = (k: string, v: string, mismatch = false): void => {
          const d = document.createElement('div');
          d.className = mismatch ? 'dossier-where-debug-row dossier-where-debug-mismatch' : 'dossier-where-debug-row';
          const ks = document.createElement('span');
          ks.className = 'dossier-where-debug-key';
          ks.textContent = k;
          const vs = document.createElement('span');
          vs.className = 'dossier-where-debug-val';
          vs.textContent = v;
          d.append(ks, vs);
          w.appendChild(d);
        };
        row('live', nm(dump.where.live));
        const edgeMismatch = !!(dump.where.edge && dump.where.live && dump.where.edge.id !== dump.where.live.id);
        row('edge', nm(dump.where.edge), edgeMismatch);
        if (dump.where.chain.length) row('chain', dump.where.chain.join(' ← '));
      }
    }
    // Live, computed state — the mood the wisp shows right now (it is
    // derived from traits/stress/overrides, so the raw node can't answer it).
    heading('Live state');
    line('mood', fmt(dump.mood ?? null));
    // Conception is otherwise invisible for months (user, 2026-11-03: "does
    // it say if she's pregnant anywhere?") - the debug card says at once.
    if (dump.pregnancy !== undefined) {
      if (dump.pregnancy) {
        for (const [k, v] of Object.entries(dump.pregnancy)) line(`pregnancy · ${k}`, fmt(v));
      } else {
        line('pregnancy', 'not with child');
      }
    }
    // Live vitals (Health, Energy, Stress, Piety, optional vampire Thirst, Conditions).
    if (dump.needs) {
      line('health', fmt(dump.needs.health ?? null));
      line('energy', fmt(dump.needs.energy ?? null));
      line('stress', fmt(dump.needs.stress ?? null));
      line('piety', fmt(dump.needs.piety ?? null));
      if (dump.needs.thirst != null) line('thirst', fmt(dump.needs.thirst));
      const conds = dump.needs.conditions;
      line('conditions', conds && conds.length ? conds.join(', ') : 'none');
      line('needs live', fmt(dump.needs.live ?? null));
    } else {
      line('vitals', 'not live — vitals run only for active souls');
    }

    // Their secrets, unmasked — Deeds since 10-11 (db/secret_store.read), not
    // the node's legacy `secret` column (bug inbox 11-30).
    if (dump.secrets) {
      heading(`Secrets (${dump.secrets.length})`);
      if (!dump.secrets.length) line('secrets', 'none');
      for (const s of dump.secrets) {
        const tags = [s.kind, s.with ? `with ${s.with}` : null, s.since ? `since ${s.since}` : null]
          .filter(Boolean)
          .join(' · ');
        const knowers = s.known_to?.length ? `  — known to ${s.known_to.join(', ')}` : '';
        line(tags || 'secret', `${s.text || '—'}${knowers}`);
      }
    }

    // Who they are bound to, first thing — a bond with no HAS_MET either way
    // is the tell for a lane that minted the edge and never introduced them.
    heading('Bonds');
    const bondLine = (label: string, outs: DebugBond[], ins: DebugBond[]): void => {
      const seen = new Map<string, { name: string | null; met: boolean; hasOut: boolean; hasIn: boolean }>();
      const soak = (list: DebugBond[], dir: 'out' | 'in'): void => {
        for (const b of list) {
          const e = seen.get(b.id) ?? { name: b.name, met: b.met, hasOut: false, hasIn: false };
          e.name = e.name ?? b.name;
          e.met = e.met || b.met;
          if (dir === 'out') e.hasOut = true;
          else e.hasIn = true;
          seen.set(b.id, e);
        }
      };
      soak(outs, 'out');
      soak(ins, 'in');
      const parts = [...seen.entries()].map(([id, e]) => {
        const arrow = e.hasOut && e.hasIn ? ' ⇄' : e.hasIn ? ' ←' : ' →';
        return `${e.name ?? id}${arrow}${e.met ? '' : ' (unmet)'}`;
      });
      line(label, parts.length ? parts.join(', ') : '—');
    };
    const bonds: DebugBonds | undefined = dump.bonds;
    bondLine('friends', bonds?.friends_out ?? [], bonds?.friends_in ?? []);
    bondLine('lovers', bonds?.lovers_out ?? [], bonds?.lovers_in ?? []);
    bondLine('rivals', bonds?.rivals_out ?? [], bonds?.rivals_in ?? []);

    // Their private romantic type (db/taste.py) — derived from the id, never
    // stored, shown nowhere but here. A thin or odd soul reads '—'.
    heading('Their type');
    const taste = dump.taste;
    // The PLAYER has no rolled type (bug inbox 10-20: the sheet read as a
    // contradiction of the wizard's Tastes page). Those tastes steered who the
    // forge made for them; they are not a sheet the engine scores against.
    if (taste?.player) {
      line('the lord', 'no rolled type — your Tastes in the wizard chose whom the forge made for you');
    } else {
      const ordinal = (n: number): string =>
        n === 1 ? '1st' : n === 2 ? '2nd' : n === 3 ? '3rd' : `${n}th`;
      if (taste?.axes?.length) {
        for (const a of taste.axes) {
          const parts = [`prefers ${a.prefers ?? '—'}`];
          if (a.loathes) parts.push(`loathes ${a.loathes}`);
          line(`${ordinal(a.rank)} · ${a.axis.replace(/_/g, ' ')}`, `${parts.join('; ')} (${a.weight})`);
        }
      } else {
        line('axes', '—');
      }
      const off = taste?.age_offset;
      line(
        'age',
        typeof off !== 'number'
          ? '—'
          : off === 0
            ? 'their own age'
            : `${Math.abs(off)} years ${off > 0 ? 'older' : 'younger'} than them`,
      );
      const fit = taste?.fit_to_player;
      line('fits the lord', typeof fit === 'number' ? `${fit >= 0 ? '+' : ''}${fit}` : '—');
    }

    // Memories, with their TEXT — edge memories first, grouped by the person
    // they are about, then the loose stores by type, each its own dropdown.
    // An edge memory's `text` is only a headline; the prose is `narrative`,
    // so those rows become dropdowns of their own.
    type MemItem = {
      text: string | null;
      date: string | null;
      type: string;
      narrative?: string | null;
    };
    const memRow = (parent: HTMLElement, m: MemItem): void => {
      const key = [m.date, m.type].filter(Boolean).join(' · ') || '—';
      const text = m.text ?? '—';
      const narr = (m.narrative ?? '').trim();
      if (narr && narr !== (m.text ?? '').trim()) {
        const det = document.createElement('details');
        det.className = 'debug-mem-group';
        const sum = document.createElement('summary');
        sum.textContent = `${key} — ${text}`;
        det.appendChild(sum);
        const full = document.createElement('div');
        full.className = 'hud-memory-full-narrative';
        full.textContent = narr;
        det.appendChild(full);
        parent.appendChild(det);
        return;
      }
      const row = document.createElement('div');
      row.className = 'debug-row';
      const k = document.createElement('span');
      k.className = 'debug-key';
      k.textContent = key;
      const v = document.createElement('span');
      v.className = 'debug-val';
      v.textContent = text;
      row.append(k, v);
      parent.appendChild(row);
    };
    const memGroup = (label: string, items: MemItem[]): void => {
      const det = document.createElement('details');
      det.className = 'debug-mem-group';
      const sum = document.createElement('summary');
      sum.textContent = `${label} (${items.length})`;
      det.appendChild(sum);
      for (const m of items) memRow(det, m);
      cur.appendChild(det);
    };
    const typeLabel: Record<string, string> = {
      long_term: 'Long term',
      short_term: 'Short term',
      plan: 'Plans (notes to self)',
      journal: 'Journal',
    };
    const memories = dump.memories ?? [];
    const edgeMems = memories.filter((m) => m.type === 'edge_history');
    const longMems = memories.filter((m) => m.type === 'long_term');
    const otherMems = memories.filter((m) => m.type !== 'edge_history' && m.type !== 'long_term');
    if (edgeMems.length) {
      heading(`Edge memories (${edgeMems.length})`);
      const byPerson = new Map<string, DebugMemory[]>();
      for (const m of edgeMems) {
        const key = m.about_name ?? m.about_id ?? '(no one)';
        byPerson.set(key, [...(byPerson.get(key) ?? []), m]);
      }
      for (const [who, items] of [...byPerson.entries()].sort((a, b) => a[0].localeCompare(b[0]))) {
        memGroup(`About ${who}`, items);
      }
    }
    if (longMems.length) memGroup('Long memories', longMems);
    if (otherMems.length) {
      const byType = new Map<string, DebugMemory[]>();
      for (const m of otherMems) byType.set(m.type, [...(byType.get(m.type) ?? []), m]);
      for (const [t, items] of [...byType.entries()].sort((a, b) => a[0].localeCompare(b[0]))) {
        memGroup(typeLabel[t] ?? t, items);
      }
    }
    const about = dump.memories_about_them ?? [];
    if (about.length) {
      heading(`What others remember of them (${about.length})`);
      const byHolder = new Map<string, DebugMemoryAbout[]>();
      for (const m of about) {
        const key = m.holder_name ?? m.holder_id;
        byHolder.set(key, [...(byHolder.get(key) ?? []), m]);
      }
      for (const [who, items] of [...byHolder.entries()].sort((a, b) => a[0].localeCompare(b[0]))) {
        memGroup(who, items);
      }
    }

    // Everything below is the bulk the dump used to open with: the raw scores,
    // the node, and hundreds of OPINION_OF / HAS_MET rows. Kept in full, but
    // folded away so the bonds and the memories are what you land on.
    if (dump.feelings_toward_player || dump.player_feelings_toward_them) {
      fold('Feelings — raw scores', () => {
        const them = dump.feelings_toward_player ?? {};
        const you = dump.player_feelings_toward_them ?? {};
        for (const k of ['opinion', 'trust', 'fear', 'attraction', 'esteem']) {
          line(k, `them→you ${fmt(them[k])}   ·   you→them ${fmt(you[k])}`);
        }
      });
    }
    // Every stored property of the character node (hidden traits, …). The
    // legacy `secret` column is empty since secrets became Deeds (10-11).
    fold('Character node', () => {
      for (const [k, v] of Object.entries(dump.node)) {
        line(k, k === 'secret' && !v ? '(legacy column, unused — see Secrets above)' : fmt(v));
      }
    });
    const relFold = (title: string, rels: DebugRel[]): void => {
      if (!rels.length) return;
      fold(`${title} (${rels.length})`, () => {
        for (const r of rels) {
          const who = r.other_name ?? r.other_id ?? r.other_label ?? '?';
          const props = Object.keys(r.props).length ? `  ${JSON.stringify(r.props)}` : '';
          line(r.type, `${who}${props}`);
        }
      });
    };
    relFold('Relationships out', dump.relationships_out);
    relFold('Relationships in', dump.relationships_in);

    // The complete JSON, collapsed, so absolutely nothing is hidden.
    const raw = document.createElement('details');
    raw.className = 'debug-raw';
    const rs = document.createElement('summary');
    rs.textContent = 'Raw JSON';
    raw.appendChild(rs);
    const pre = document.createElement('pre');
    pre.textContent = JSON.stringify(dump, null, 2);
    raw.appendChild(pre);
    host.appendChild(raw);
  }

  /** Append a full-width action button to the open card (e.g. the satchel's
   *  "Unfold the map"). Cleared by the next show()/showDossier(). */
  addAction(label: string, onClick: () => void): void {
    const btn = document.createElement('button');
    btn.className = 'hud-action cc-action';
    btn.textContent = label;
    btn.addEventListener('click', () => {
      this.close();
      onClick();
    });
    this.body.appendChild(btn);
  }

  /**
   * The satchel's view: label/value rows kept in ORDER (a keyed sheet cannot
   * hold two rows called "Tallow Candle"), each with its own small buttons —
   * the lord's lights' "Light it" / "Put it out". Unlike addAction's
   * full-width buttons these leave the card open: the caller re-renders it
   * with the item's new state.
   */
  showRows(name: string, rows: SheetRow[]): void {
    this.show(name, {});
    for (const r of rows) {
      const row = document.createElement('div');
      row.className = 'cc-row';
      const k = document.createElement('span');
      k.className = 'cc-key';
      k.textContent = r.label;
      const v = document.createElement('span');
      v.className = 'cc-value';
      v.textContent = r.value;
      row.append(k, v);
      if (r.actions && r.actions.length > 0) {
        const box = document.createElement('span');
        box.className = 'cc-row-actions';
        box.style.cssText = 'display:inline-flex;gap:4px;flex:0 1 auto;flex-wrap:wrap;align-items:center;justify-content:flex-end;';
        for (const a of r.actions) {
          const b = document.createElement('button');
          b.className = 'cc-row-btn';
          // Ink on parchment, like the card's own labels (the HUD's gold
          // chip style vanishes on the card's pale ground).
          b.style.cssText =
            'background:rgba(107,75,50,0.08);border:1px solid rgba(107,75,50,0.55);' +
            'border-radius:3px;color:#5a3e28;font-size:11px;line-height:1.2;' +
            'padding:2px 9px;cursor:pointer;white-space:nowrap;';
          b.textContent = a.label;
          if (a.title) b.title = a.title;
          b.addEventListener('click', (e) => {
            e.stopPropagation();
            a.onClick();
          });
          box.appendChild(b);
        }
        row.appendChild(box);
      }
      this.body.appendChild(row);
    }
  }

  /** Render a sheet as label/value rows; nested objects become sections. */
  show(name: string, sheet: Record<string, unknown>): void {
    this.title.textContent = name;
    this.z.raise();
    this.plateHost.replaceChildren();       // the satchel view has no portrait
    delete this.plateHost.dataset.for;
    this.plateHost.classList.remove('cc-left');
    this.starHost.replaceChildren();
    this.card.classList.remove('has-plate', 'has-left');
    this.body.replaceChildren();
    const skip = new Set(['id', 'name']);
    const addRow = (parent: HTMLElement, label: string, value: unknown) => {
      const row = document.createElement('div');
      row.className = 'cc-row';
      const k = document.createElement('span');
      k.className = 'cc-key';
      k.textContent = label.replace(/_/g, ' ');
      const v = document.createElement('span');
      v.className = 'cc-value';
      v.textContent = Array.isArray(value) ? value.join(', ') || '—' : String(value ?? '—');
      row.append(k, v);
      parent.appendChild(row);
    };
    for (const [key, value] of Object.entries(sheet)) {
      if (skip.has(key)) continue;
      if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
        const section = document.createElement('div');
        section.className = 'cc-section';
        const h = document.createElement('div');
        h.className = 'cc-section-title';
        h.textContent = key.replace(/_/g, ' ');
        section.appendChild(h);
        for (const [k2, v2] of Object.entries(value as Record<string, unknown>)) {
          addRow(section, k2, v2);
        }
        this.body.appendChild(section);
      } else {
        addRow(this.body, key, value);
      }
    }
    this.root.style.display = '';
  }
}
