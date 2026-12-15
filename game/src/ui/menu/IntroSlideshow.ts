/**
 * IntroSlideshow — the new-game chronicle.
 *
 * A full-screen parchment slideshow narrated by the server (the LLM in the
 * warm-but-idle window right after a world is forged, or a grounded template
 * when the model is absent). It plays ONCE over the freshly-entered world —
 * which sits dimmed behind it, already framed on the player's home county —
 * then hands control back. It never throws: any failure just ends the show and
 * drops the player into the game.
 *
 * Advance with click / Space / Enter / →, step back with ←, leave with Esc or
 * "Skip". Body text types itself in; the first advance completes the reveal,
 * the next moves on — so eager readers are never made to wait.
 */
import { el, btn } from './dom';
import { renderRegardBars } from '../regardBars';
import { initialsOf } from '../portrait';
import { sexedTraitName } from '../traitNames';
import { enableChartPan, fitChartToWidth, renderFamilyTree } from '../FamilyTree';
import { introWarm, type SpotlightRoom } from '../../core/introWarm';
import type { BackendAPI, IntroSlide, DossierPayload, FamilyTreePayload, RoomPayload } from '../../net/BackendAPI';
import { registerZoomedLayer, settings, unregisterZoomedLayer } from '../../core/settings';
import { prefetchCastleBackdrop } from '../../render/castleBackdrop';
import { isInfantAge } from '../../core/ages';
import type { IntroRealmFocus, TierParams } from '../../core/SceneManager';

/** The live overworld's Realm-slide hook (OverworldTier, scene.metadata.introRealm). */
interface IntroRealmControl {
  apply(focus: IntroRealmFocus): void;
  clear(): void;
}

/** The live spotlight interior's hook (InteriorTier, scene.metadata.spotlight). */
interface SpotlightControl {
  /** The building on show. */
  structureId: string;
  /** Re-aim the lens at a soul already in the room on show; false if not there. */
  focus(cid: string): boolean;
  /** Show another room of this building from that soul's peek; false if not this building's. */
  showRoom(cid: string, roster: RoomPayload): boolean;
  /** Resolves when the lens may move: the castle's backdrop built (at once for a room
   *  with none), or the tier's bound gone. A fresh scene holds its lens until then. */
  backdropSettled(): Promise<void>;
}

const ROMAN = ['I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX', 'X'];
/** A slide that needs a whole new scene waits this long after it is shown
 *  (what is left of it once the soul's room has answered): a reader clicking
 *  straight past it never pays for a build he will not see. Short, as the
 *  veil's own fade gives a later goto the chance to overtake it as well. */
const SWITCH_SETTLE_MS = 120;
const wait = (ms: number): Promise<void> => new Promise((r) => setTimeout(r, ms));
const REVEAL_MS = 18;
const BLOOD_KIN = new Set(['Parent', 'Child', 'Sibling']);
/** How long a dip's camera move is watched for long tasks (watchDip): the rig
 *  eases at 5.2/s (CameraRig.update), so it is 99% there in ~0.9 s. */
const DIP_MOVE_MS = 1200;

export class IntroSlideshow {
  private readonly root = el('div', 'intro-layer');
  private slides: IntroSlide[] = [];
  private idx = 0;
  private heading!: HTMLElement;
  private body!: HTMLElement;
  private frame!: HTMLElement;
  private portraitCol!: HTMLElement;
  private main!: HTMLElement;
  private scroll!: HTMLElement;
  private backBtn!: HTMLButtonElement;
  private nextBtn!: HTMLButtonElement;
  private revealTimer: number | undefined;
  private revealing = false;
  /** Set while the chronicle plays; called with whether it leaves the world
   *  on a scene of its own (a soul's room) for the caller to leave. */
  private done: ((leftScene: boolean) => void) | undefined;
  private api!: BackendAPI;
  private spot!: HTMLElement;
  /** The full-width band beneath both columns: the house chart lives here,
   *  never in the dossier column — a pedigree squeezed into a 400px column
   *  scales to fitChartToWidth's 0.6 floor and the captions go unreadable. */
  private house!: HTMLElement;
  private renderToken = 0;
  /** The chronicle's last tier switch went into a spotlight interior (set
   *  when the switch is ASKED, so a switch still building counts). */
  private inInterior = false;
  /** The Realm slide's map focus is up (or riding a goto to the overworld). */
  private realmFocused = false;
  /** The chronicle's tier switches and live map calls, in order: a focus or
   *  clear on the overworld waits for any switch asked before it, so it lands
   *  on the scene that switch builds rather than the one it tears down. */
  private worldOps: Promise<void> = Promise.resolve();
  /** When the slide on show was rendered (its settle counts from here). */
  private renderedAt = 0;
  /** Resolves when the reader leaves the slide on show, or the chronicle
   *  closes: a world step stops waiting on a switch then, so the next slide
   *  decides at once and its own goto can overtake that switch. */
  private slideGone: Promise<void> = Promise.resolve();
  private leaveSlide: () => void = () => undefined;
  /** The last tier switch asked that has not landed yet: the scene on show
   *  is about to go, so no step may act on it in place. */
  private flight: { tier: 'interior' | 'overworld'; building: string | null; landed: Promise<void> } | null = null;
  /** The lord, for the portrait on narrative (non-character) slides. */
  private player: { id: string; name: string; noble: boolean } | null = null;
  /** Whether kin/council slides dip the camera into the 3D world: the
   *  parchment docks to one side and the lens locks on the soul being
   *  described, in their own room.
   *
   *  BACK ON. It was switched off while the kin slides were stalling ~30s —
   *  but that stall was a cold `scipy` import on the dossier route, not the
   *  dip, and it is fixed. Off, every slide wore the same two-column plate
   *  and the chronicle never once looked at the world it was describing,
   *  which is the whole point of playing it over the live scene. */
  private readonly use3DDip = true;
  /** Whether the server has been told the slides are loaded (playerIntroReady): sent once. */
  private readySent = false;
  /** Each soul's dossier, asked once (a slide ahead, by warmSlide). */
  private readonly dossierAsk = new Map<string, Promise<DossierPayload>>();
  private readonly narrationCache = new Map<string, string>();
  /** Keys whose prose came back empty twice: the grounded template stands. */
  private readonly narrationFailed = new Set<string>();
  /** Keys the server has named in a batch answer (written, pending or failed).
   *  A slide whose key is in NONE of them will never be written — it must not
   *  sit "pending" forever on a key the two sides spell differently. */
  private readonly narrationKnown = new Set<string>();
  /** The batch poll: the server writes in slide order and answers at once, so
   *  each slide's prose is filled in the moment it lands. */
  private spotTimer: number | undefined;
  private spotAsked = false;
  private spotInFlight = false;
  private spotErrors = 0;
  /** The lord's own pedigree, fetched once and drawn on every kin slide. */
  private houseTree: FamilyTreePayload | null = null;
  private writingPopup!: HTMLElement;
  private popupTimeoutTimer: number | undefined;
  /** Closes the long-task watch on the dip's camera move now running (watchDip). */
  private dipEnd: (() => void) | null = null;
  private readonly keyHandler = (e: KeyboardEvent): void => this.onKey(e);

  /** Play the chronicle over the entered world. Resolves on finish/skip/failure:
   *  true when it ends on a soul's room (or a switch to one), which is a peek,
   *  never a live visit, so the caller must take the world out of it. */
  static play(api: BackendAPI): Promise<boolean> {
    return new IntroSlideshow().run(api);
  }

  private run(api: BackendAPI): Promise<boolean> {
    return new Promise<boolean>((resolve) => {
      this.done = resolve;
      this.api = api;
      introWarm.start(); // the fetch-ahead cache lives exactly as long as the chronicle
      document.body.classList.add('menu-open'); // freeze HUD hotkeys / idle pulse
      document.body.append(this.root);
      // The chronicle hangs off body, not #ui, so nothing had ever zoomed it:
      // at 200% the whole world doubled around a parchment that stayed its
      // original size, because this one sizes itself in pixels.
      registerZoomedLayer(this.root);
      window.addEventListener('keydown', this.keyHandler, true);
      this.showLoading();
      api
        .playerIntro()
        .then((payload) => {
          const slides = (payload?.slides ?? []).filter((s) => s && s.body);
          if (slides.length === 0) {
            this.finish();
            return;
          }
          // The lord's portrait rides the narrative slides. Prefer the payload's
          // player; fall back to the "You" slide's own char_id.
          const pid = payload?.player?.id ?? slides.find((s) => s.self && s.char_id)?.char_id ?? null;
          if (pid) this.player = { id: pid, name: payload?.player?.name ?? 'You', noble: true };
          this.slides = slides;
          this.buildFrame();
          this.renderSlide(0);
          this.warmSpotlights(slides);
          if (this.use3DDip) this.warmKeep(slides);
          this.warmHome();
          this.warmAllThenReady(slides);
        })
        .catch((err) => {
          console.warn('[intro] chronicle unavailable — skipping:', err);
          this.finish();
        });
    });
  }

  private showLoading(): void {
    const wrap = el('div', 'mm-home intro-loading');
    wrap.append(el('div', 'mm-title mm-title-small', 'The Chronicle'));
    wrap.append(el('div', 'mm-rule'));
    wrap.append(el('div', 'gen-hint-line gen-hint-live', 'The chronicler takes up the quill…'));
    this.root.append(wrap);
  }

  private buildFrame(): void {
    this.root.replaceChildren();
    this.frame = el('div', 'intro-frame');
    this.heading = el('div', 'intro-heading');
    this.body = el('div', 'intro-body');
    this.spot = el('div', 'intro-spot');
    // Two columns beneath the heading: the portrait on the LEFT (like the
    // dossier), the chronicle text — and any dossier detail — on the RIGHT.
    this.portraitCol = el('div', 'intro-portrait-col');
    this.main = el('div', 'intro-main');
    this.main.append(this.body, this.spot);
    const cols = el('div', 'intro-cols');
    cols.append(this.portraitCol, this.main);
    // The house band: full frame width, below both columns, above the footer.
    this.house = el('div', 'intro-house');
    this.house.style.display = 'none';
    this.scroll = el('div', 'intro-scroll');
    this.scroll.append(cols, this.house);
    const foot = el('div', 'intro-foot');
    const skip = btn('mm-btn mm-btn-ghost intro-skip', 'Skip');
    skip.addEventListener('click', () => this.finish());
    const nav = el('div', 'intro-nav');
    this.backBtn = btn('mm-btn mm-btn-ghost', 'Back');
    this.backBtn.addEventListener('click', () => this.back());
    this.nextBtn = btn('mm-btn', 'Next ›');
    this.nextBtn.addEventListener('click', () => this.advance());
    nav.append(this.backBtn, this.nextBtn);
    foot.append(skip, nav);
    this.writingPopup = el('div', 'intro-writing-popup');
    const spinner = el('div', 'intro-writing-spinner');
    const text = el('span', 'intro-writing-text', 'The chronicler is still writing…');
    this.writingPopup.append(spinner, text);
    this.writingPopup.style.display = 'none';
    this.frame.append(this.heading, el('div', 'mm-rule'), this.scroll, foot, this.writingPopup);
    this.root.append(this.frame);
  }

  /** The slide's portrait: the character on a spotlight/"You" slide, else the
   *  lord themselves on the narrative slides — a painted plate like the dossier. */
  private renderPortrait(): void {
    const s = this.slides[this.idx];
    this.portraitCol.replaceChildren();
    // The Faith slide wears its faith's sigil, not a face.
    if (s.faith_symbol) {
      const plate = el('div', 'intro-plate intro-plate-faith');
      plate.appendChild(el('div', 'intro-faith-sigil', s.faith_symbol));
      this.portraitCol.appendChild(plate);
      return;
    }
    const subj = s.char_id
      ? { id: s.char_id, name: s.heading || '', noble: true }
      : this.player;
    if (subj?.id) this.portraitCol.appendChild(this.buildPlate(subj.id, subj.name, subj.noble));
  }

  /** A rectangular painted portrait (the dossier's "plate"), initials beneath
   *  until — and unless — the face loads. */
  private buildPlate(id: string, name: string, noble: boolean): HTMLElement {
    const plate = el('div', noble ? 'intro-plate intro-plate-noble' : 'intro-plate');
    plate.appendChild(el('div', 'intro-plate-ini', initialsOf(name)));
    const img = document.createElement('img');
    img.alt = '';
    img.decoding = 'async';
    img.addEventListener('load', () => plate.classList.add('has-face'));
    img.addEventListener('error', () => img.remove());
    img.src = this.api.portraitUrl(id, 'full');
    plate.appendChild(img);
    return plate;
  }

  private renderSlide(i: number): void {
    if (this.closing) return;             // the closing wait's panel stands; no slide over it
    this.idx = i;
    this.renderToken += 1;
    this.renderedAt = performance.now();
    this.leaveSlide();
    this.slideGone = new Promise<void>((r) => {
      this.leaveSlide = () => r();
    });
    const s = this.slides[i];
    this.heading.textContent = `${ROMAN[i] ?? String(i + 1)} · ${s.heading}`;
    this.backBtn.style.visibility = i === 0 ? 'hidden' : 'visible';
    this.setNextLabel(i === this.slides.length - 1 ? 'Enter the Realm' : 'Next ›');
    // Restart the per-slide fade-in.
    this.frame.classList.remove('intro-fade');
    void this.frame.offsetWidth;
    this.frame.classList.add('intro-fade');
    // The portrait on the left: this soul, or the lord on a narrative slide.
    this.renderPortrait();
    // A slide whose prose is already written is simply READ — the typewriter
    // plays the real text, not the grounded template it would then replace.
    const ready = s.char_id ? this.narrationCache.get(this.narrationKey(s.char_id, this.aspectOf(s))) : '';
    if (ready && ready.trim()) s.body = ready;
    // A soul's own page shows only the dossier: the paragraph that stood atop
    // it was skipped by most testers (user, 2026-10-19), and the server no
    // longer writes it. The lord's own page and the narrative slides keep prose.
    const prose = this.hasProse(s);
    this.frame.classList.toggle('intro-no-prose', !prose);
    this.reveal(prose ? s.body : '');
    // A character spotlight can step into the world: the parchment slides aside
    // and the camera locks on them in their room (use3DDip). The Realm slide
    // docks aside the same way, with no room to enter: the county it speaks of
    // is the map behind it, and a centred sheet under the scrim hid it.
    const goInterior = this.use3DDip && !!s.char_id && !s.self;
    this.root.classList.toggle('intro-layer-spot', goInterior || s.key === 'realm');
    // This slide's room peek is asked FIRST, ahead of the next slide's warm
    // below: the server answers peeks one at a time.
    if (goInterior) void this.roomOf(s.char_id!).catch(() => undefined);
    // The world follows the slide once every switch asked before it has
    // landed, and only while the reader is still on it (syncWorld).
    const token = this.renderToken;
    this.worldOps = this.worldOps
      .catch(() => undefined)
      .then(() => this.syncWorld(token))
      .catch((err) => console.warn('[intro] world step failed:', err));
    // The dossier, and — for kin — the family tree.
    this.spot.replaceChildren();
    this.spot.style.display = 'none';
    this.house.replaceChildren();
    this.house.style.display = 'none';
    this.scroll.scrollTop = 0; // the whole slide scrolls; reset it per slide
    this.main.scrollTop = 0;
    if (s.char_id) void this.renderSpotlight(this.renderToken, s.char_id, s.kin === true);

    // Chronicler writing indicator. The server writes every soul's prose in the
    // background in SLIDE ORDER and the batch poll below fills each slide the
    // moment its body lands: a slide whose prose is ready is simply shown, a
    // slide still pending wears the grounded template under "The chronicler is
    // still writing…" until the prose swaps in place, and a slide that FAILED
    // (empty twice) keeps the template with no popup. A soul can hold TWO slides
    // (kin and officer) — the aspect keeps their prose apart. The lord's own
    // "You" page rides the same lane (aspect 'self').
    this.syncNarration(true);
    if (s.char_id) this.ensureSpotlightPoll();
    // Fetch ahead for the slide after this one while this one is read.
    this.warmSlide(i + 1);
  }

  /** The reader is still on the slide rendered under `token`, and the
   *  chronicle is open: anything that answers late checks this first. */
  private isCurrent(token: number): boolean {
    return token === this.renderToken && this.isOpen();
  }

  /** Live: opened and not closing. During the closing wait `done` is still set (teardown has
   *  not run), so every late answer and every warm step checks THIS, never `done` alone. */
  private isOpen(): boolean {
    return !!this.done && !this.closing;
  }

  /**
   * Bring the world in line with the slide rendered under `token` — run in
   * order on `worldOps`, so it sees the scene every earlier switch built. A
   * slide the reader has already left does nothing at all: clicking fast
   * through five slides builds, at most, the fifth. A step never sits on a
   * switch the next slide would overtake (switchWorld); it waits on one only
   * to act on the scene that switch builds.
   */
  private async syncWorld(token: number): Promise<void> {
    if (!this.isCurrent(token)) return;
    const s = this.slides[this.idx];
    const goInterior = this.use3DDip && !!s.char_id && !s.self;
    // The Realm slide shows the counties it names (wg-tweaks T1). Measured
    // AFTER the dock class, so the camera frames the part left clear.
    const realm = this.realmFocusOf(s);
    if (goInterior && (await this.showSoul(token, s.char_id!))) return;
    if (!this.isCurrent(token)) return;
    if (this.inInterior) {
      // Back up from the spotlights: the focus rides the switch, and the
      // overworld applies it at the end of its own build.
      if (!(await this.settle(token))) return;
      this.realmFocused = !!realm;
      await this.switchWorld('overworld', realm ? { focusPlayer: true, introRealmFocus: realm } : { focusPlayer: true });
      return;
    }
    // On the map, or on a switch to it: the focus goes on (or comes off) the
    // map that switch builds, never the scene it is tearing down.
    if (!realm && !this.realmFocused) return;
    if (this.flight) await Promise.race([this.flight.landed, this.slideGone]);
    if (!this.isCurrent(token)) return;
    this.realmFocused = !!realm;
    if (realm) this.liveRealm()?.apply(realm);
    else this.liveRealm()?.clear();
  }

  /**
   * Lock the lens on a soul, in their own room. In the room on show (the
   * intro's kin share the breakfast hall): just pan. In another room of the
   * building on show: change rooms in place, as a walk through a door does.
   * Another building: a new scene. No building at all (on the road, the peek
   * a 404): nothing to show, and no empty void built for it — the world stays
   * as it is behind the card. False only then, with the map on show.
   */
  private async showSoul(token: number, cid: string): Promise<boolean> {
    // (Never on a scene a switch still on its way is about to replace.)
    if (!this.flight && this.liveSpotlight()?.focus(cid)) {
      this.watchLens(token);
      return true;
    }
    const sp = await this.roomOf(cid).catch(() => null);
    if (!this.isCurrent(token)) return true; // a late answer for a slide left behind moves nothing
    const sid = sp?.structure_id;
    if (!sp || !sid) return this.inInterior;
    // A switch already on its way to this building: let it land and change
    // rooms in what it builds, rather than build the building twice.
    const f = this.flight;
    if (f && f.tier === 'interior' && f.building === sid) {
      await Promise.race([f.landed, this.slideGone]);
      if (!this.isCurrent(token)) return true;
    }
    const hook = this.flight ? null : this.liveSpotlight(); // asked now: the scene that stands
    if (hook && hook.structureId === sid) {
      if (!hook.focus(cid) && sp.roster) hook.showRoom(cid, sp.roster);
      // (A room this scene cannot show, the same building rebuilt from the
      // same cached payload could not show either: the keep stays.)
      this.watchLens(token);
      return true;
    }
    if (!(await this.settle(token))) return true;
    this.realmFocused = false; // the map, and its focus, go with this switch
    await this.switchWorld('interior', { spotlightCid: cid }, sid);
    this.watchLens(token);
    return true;
  }

  /** Watch the lens's move on the scene on show once it starts: a spotlight
   *  scene pins its camera until its grounds have settled (InteriorTier), so
   *  a move asked of it — the first framing, a focus, a room — begins then
   *  (at once on a settled scene). Nothing here waits on it. */
  private watchLens(token: number): void {
    const hook = this.isCurrent(token) ? this.liveSpotlight() : null;
    if (!hook) return;
    void hook.backdropSettled().then(() => {
      if (this.isCurrent(token) && this.liveSpotlight() === hook) this.watchDip();
    });
  }

  /** Log every long task while the dip's camera move runs (bug inbox 11-23, a
   *  lag spike on the zoom into Griffith), so a playtest log says whether the
   *  zoom was clean: `[intro] long task during the dip: N ms` per task, then
   *  one line for the move with its longest frame too (a shader compiling in
   *  the GPU process stalls frames without any long task on this thread). A
   *  newer move, or the close, ends the watch. */
  private watchDip(): void {
    this.dipEnd?.();
    if (typeof PerformanceObserver === 'undefined' || !PerformanceObserver.supportedEntryTypes?.includes('longtask')) return;
    const t0 = performance.now();
    const seen: number[] = [];
    let frame = 0;
    let prev = t0;
    const tick = (now: number): void => {
      frame = Math.max(frame, now - prev);
      prev = now;
      raf = requestAnimationFrame(tick);
    };
    let raf = requestAnimationFrame(tick);
    const take = (list: PerformanceEntryList): void => {
      for (const e of list) {
        if (e.startTime > t0 + DIP_MOVE_MS) continue;
        seen.push(Math.round(e.duration));
        console.info(`[intro] long task during the dip: ${Math.round(e.duration)} ms`);
      }
    };
    const obs = new PerformanceObserver((l) => take(l.getEntries()));
    obs.observe({ type: 'longtask' });
    let timer = 0;
    const end = (): void => {
      window.clearTimeout(timer);
      cancelAnimationFrame(raf);
      take(obs.takeRecords());
      obs.disconnect();
      if (this.dipEnd === end) this.dipEnd = null;
      const tasks = seen.length ? `${seen.length} long task(s), the longest ${Math.max(...seen)} ms` : 'no long task';
      const clean = !seen.length && frame < 50 ? 'clean, ' : '';
      console.info(`[intro] the dip's camera move: ${clean}${tasks}, the longest frame ${Math.round(frame)} ms`);
    };
    timer = window.setTimeout(end, DIP_MOVE_MS);
    this.dipEnd = end;
  }

  /** Wait out what is left of SWITCH_SETTLE_MS since the slide was shown;
   *  true if the reader is still on it. */
  private async settle(token: number): Promise<boolean> {
    const left = SWITCH_SETTLE_MS - (performance.now() - this.renderedAt);
    if (left > 0) await wait(left);
    return this.isCurrent(token);
  }

  /**
   * A tier switch from a world step. Resolves when it has landed — or the
   * moment the reader leaves the slide, so the next slide's step runs at once
   * and its own goto overtakes this one while it has not begun to build
   * (SceneManager.goto). Until it lands, `flight` names it.
   */
  private switchWorld(tier: 'interior' | 'overworld', params: TierParams, building: string | null = null): Promise<void> {
    this.inInterior = tier === 'interior';
    const landed = (window.__sovereign?.goto(tier, params) ?? Promise.resolve()).catch(() => undefined);
    const flight = { tier, building, landed };
    this.flight = flight;
    void landed.then(() => {
      if (this.flight === flight) this.flight = null;
    });
    return Promise.race([landed, this.slideGone]);
  }

  /** The live spotlight interior's hook, or null (another tier, a scene
   *  with no soul's room, or one already torn down). */
  private liveSpotlight(): SpotlightControl | null {
    if (window.__sovereign?.tier?.() !== 'interior') return null;
    const scene = window.__sovereign?.scene?.() as { metadata?: { spotlight?: SpotlightControl } | null } | null;
    return scene?.metadata?.spotlight ?? null;
  }

  /** A soul's room peek, asked once (the cache InteriorTier reads too). */
  private roomOf(cid: string): Promise<SpotlightRoom> {
    return introWarm.room(cid, () => this.api.characterRoom(cid));
  }

  /** A soul's dossier, asked once; a failure is asked again next time. */
  private dossierOf(cid: string): Promise<DossierPayload> {
    let p = this.dossierAsk.get(cid);
    if (!p) {
      const asked = this.api.dossier(cid);
      asked.catch(() => {
        if (this.dossierAsk.get(cid) === asked) this.dossierAsk.delete(cid);
      });
      this.dossierAsk.set(cid, asked);
      p = asked;
    }
    return p;
  }

  /** Fetch ahead for slide `i`: the soul's dossier, and for a soul the camera
   *  goes to, their room and then their building. Nothing once closed. */
  private warmSlide(i: number): void {
    const s = this.slides[i];
    if (!s?.char_id || !this.isOpen()) return;
    void this.dossierOf(s.char_id).catch(() => undefined);
    if (this.use3DDip && !s.self) this.warmBuildingOf(s.char_id);
  }

  /** A soul's room peek, then the building it names (each asked once), then
   *  that keep's castle backdrop: its data and ground tiles, while the reader
   *  is still on a still slide (bug inbox 11-23). */
  private warmBuildingOf(cid: string): void {
    void this.loadBuildingOf(cid);
  }

  /** warmBuildingOf as a promise that settles when the room peek and its building are in
   *  the cache (never rejects). The backdrop prefetch rides along and is not waited on. */
  private loadBuildingOf(cid: string, backdrop = true): Promise<void> {
    return this.roomOf(cid)
      .then((sp) => {
        const sid = sp.structure_id;
        if (!sid || !this.isOpen()) return;
        return introWarm.building(sid, () => this.api.building(sid))
          .then((b) => {
            if (backdrop && this.isOpen() && settings.current.ambientEffects) prefetchCastleBackdrop(this.api, b);
          })
          .catch(() => undefined);
      })
      .catch(() => undefined);
  }

  /** Load EVERY slide up front - each soul's dossier and, where the camera dips, their room
   *  and building, plus the lord's own keep - and only then tell the server it may strike the
   *  opening day's accounts (bug 20261125-180309: the strike ran beside the slides' loading
   *  and both crawled; room peeks took 28-58 s). The slides are then served from these caches
   *  while the strike runs behind them. A limit keeps one stuck request from holding the
   *  strike back for ever; skipping the intro (finish) sends it too. */
  private warmAllThenReady(slides: IntroSlide[]): void {
    const cids: { cid: string; peek: boolean }[] = [];
    for (const s of slides) {
      if (s.char_id) cids.push({ cid: s.char_id, peek: this.use3DDip && !s.self });
    }
    const pid = this.player?.id;
    const LIMIT_MS = 45_000;
    let timer: number | undefined;
    const limit = new Promise<void>((resolve) => {
      timer = window.setTimeout(resolve, LIMIT_MS);
    });
    const queue = (async () => {
      // The lord's own keep first (the chronicle ends there), then each slide in order.
      if (pid && this.isOpen()) await this.loadBuildingOf(pid, false);
      for (const { cid, peek } of cids) {
        // closed or closing, or the limit already let the strike go: stop warming at once
        if (!this.isOpen() || this.readySent) return;
        await this.dossierOf(cid).catch(() => undefined);
        if (peek && this.isOpen()) await this.loadBuildingOf(cid, false);
      }
    })();
    void Promise.race([queue, limit]).then(() => {
      window.clearTimeout(timer);
      this.sendReady();
    });
  }

  /** Tell the server the slides are loaded (once). Never throws. */
  private sendReady(): void {
    if (this.readySent) return;
    this.readySent = true;
    void this.api.playerIntroReady().catch(() => undefined);   // the first pulse is the fallback
  }

  /** Where the current slide's prose stands: written, failed (the template
   *  stands), or still on its way. A slide with no soul has nothing to wait on. */
  private narrationState(s: IntroSlide | undefined): 'none' | 'ready' | 'failed' | 'pending' {
    if (!s?.char_id || !this.hasProse(s)) return 'none';
    const key = this.narrationKey(s.char_id, this.aspectOf(s));
    if (this.narrationCache.get(key)) return 'ready';
    if (this.narrationFailed.has(key)) return 'failed';
    // Answered at least once and never named: the server has no prose to write
    // for this slide, so the template is final.
    if (this.spotAsked && !this.narrationKnown.has(key)) return 'failed';
    return 'pending';
  }

  /** Bring the current slide in line with what the server has said so far:
   *  swap the prose in place (no slide reset, no typewriter replay) and show or
   *  drop the writing popup. Safe to call as often as needed; only ENTERING a
   *  slide raises the popup (its own 45s timeout must not be restarted by every
   *  poll). */
  private syncNarration(entering = false): void {
    const s = this.slides[this.idx];
    const state = this.narrationState(s);
    if (state === 'ready' && s?.char_id) {
      this.swapNarration(s.char_id, this.aspectOf(s), s.body);
      this.hideWritingPopup();
    } else if (state === 'pending') {
      if (entering) this.showWritingPopup();
    } else {
      this.hideWritingPopup();
    }
  }

  /** The Realm slide's map focus, or null: any other slide, or a frozen
   *  payload from an older world that carries no ids (today's view). */
  private realmFocusOf(s: IntroSlide): IntroRealmFocus | null {
    if (s.key !== 'realm' || !s.county_id) return null;
    // The docked parchment covers the right of the screen; the map is framed
    // in what it leaves clear, measured rather than assumed (the UI zoom).
    let viewFrac = 1;
    const w = window.innerWidth;
    const r = this.frame?.getBoundingClientRect();
    if (r && r.width > 0 && w > 0) viewFrac = Math.min(1, Math.max(0, r.left / w));
    return { countyId: s.county_id, neighbourIds: s.neighbour_ids ?? [], viewFrac };
  }

  /** Run `fn` on the live overworld's Realm hook once every switch asked
   *  before it has landed. No overworld (or no hook) — nothing happens. */
  private onLiveOverworld(fn: (c: IntroRealmControl) => void): void {
    this.worldOps = this.worldOps
      .catch(() => undefined)
      .then(() => this.flight?.landed)
      .then(() => {
        const ctl = this.liveRealm();
        if (ctl) fn(ctl);
      })
      .catch((err) => console.warn('[intro] realm map focus failed:', err));
  }

  /** The live overworld's Realm hook, or null (another tier, or no hook). */
  private liveRealm(): IntroRealmControl | null {
    if (window.__sovereign?.tier?.() !== 'overworld') return null;
    const scene = window.__sovereign?.scene?.() as { metadata?: { introRealm?: IntroRealmControl } | null } | null;
    return scene?.metadata?.introRealm ?? null;
  }

  /** Leaving the Realm slide (next, back, skip, finish): the map mode and
   *  every county label come back and the slide's outlines go. */
  private leaveRealm(): void {
    if (!this.realmFocused) return;
    this.realmFocused = false;
    this.onLiveOverworld((c) => c.clear());
  }

  /** Which spotlight portrait a slide wants: the lord's own page, the blood
   *  portrait, or the officer's. */
  private aspectOf(s: IntroSlide): 'kin' | 'council' | 'self' | 'bond' {
    // Mirrors player_api._spotlight_aspect_of exactly: the server keys its
    // prose by this, and a slide the client spells differently is never found.
    if (s.self) return 'self';
    if (s.group === 'bond') return 'bond';
    if (/ · Your (Lover|Rival|Friend)$/.test(s.heading ?? '')) return 'bond';
    return s.kin ? 'kin' : 'council';
  }

  /** Whether a slide carries chronicle prose: every slide but a soul's own page. */
  private hasProse(s: IntroSlide): boolean {
    return !s.char_id || this.aspectOf(s) === 'self';
  }

  /** Narration cache key: per soul and aspect (kin, council, self, bond). */
  private narrationKey(cid: string, aspect: 'kin' | 'council' | 'self' | 'bond'): string {
    return `${cid}|${aspect}`;
  }

  private showWritingPopup(): void {
    if (!this.writingPopup) return;
    this.writingPopup.style.display = 'flex';
    if (this.popupTimeoutTimer != null) {
      window.clearTimeout(this.popupTimeoutTimer);
    }
    this.popupTimeoutTimer = window.setTimeout(() => {
      this.hideWritingPopup();
    }, 45_000);
  }

  private hideWritingPopup(): void {
    if (!this.writingPopup) return;
    this.writingPopup.style.display = 'none';
    if (this.popupTimeoutTimer != null) {
      window.clearTimeout(this.popupTimeoutTimer);
      this.popupTimeoutTimer = undefined;
    }
  }

  private stopPolling(): void {
    if (this.spotTimer != null) {
      window.clearTimeout(this.spotTimer);
      this.spotTimer = undefined;
    }
  }

  /** Make sure the batch poll is running (idempotent). It asks at once, then
   *  every 1.5 s while any slide's prose is still pending, and stops by itself
   *  when nothing is — or when the slideshow closes. */
  private ensureSpotlightPoll(): void {
    if (!this.isOpen() || this.spotTimer != null || this.spotInFlight) return;
    void this.pollSpotlights();
  }

  private async pollSpotlights(): Promise<void> {
    this.spotInFlight = true;
    let keepGoing = false;
    try {
      const r = await this.api.playerIntroSpotlights();
      this.spotErrors = 0;
      this.spotAsked = true;
      // Batch keys are already "cid|aspect" — same scheme as narrationKey.
      for (const [key, b] of Object.entries(r.bodies ?? {})) {
        this.narrationKnown.add(key);
        if (b && b.trim()) this.narrationCache.set(key, b);
      }
      for (const key of r.pending ?? []) this.narrationKnown.add(key);
      for (const key of r.failed ?? []) {
        this.narrationKnown.add(key);
        if (!this.narrationCache.get(key)) this.narrationFailed.add(key);
      }
      keepGoing = (r.pending ?? []).length > 0;
    } catch (err) {
      console.warn('[intro] spotlight poll failed:', err);
      // A dead endpoint must not leave the popup up for good: after a few misses
      // every unwritten slide keeps its grounded template.
      this.spotErrors += 1;
      if (this.spotErrors >= 3) {
        this.spotAsked = true;
      } else {
        keepGoing = true;
      }
    } finally {
      this.spotInFlight = false;
    }
    if (!this.isOpen()) return; // the slideshow closed while the request was out
    this.syncNarration();
    if (keepGoing) {
      this.spotTimer = window.setTimeout(() => {
        this.spotTimer = undefined;
        void this.pollSpotlights();
      }, 1500);
    }
  }

  /** Materialize the home keep on the server while the reader is still on the
   *  first parchment slides — the first spotlight dip then opens without the
   *  long castle-generation stall. The payload promises are STASHED so the
   *  interior tier reuses them instead of asking twice, and the prop models
   *  are pulled into the browser cache. Failures just mean the old lazy
   *  build happens at the dip as before. */
  /**
   * The chronicle now ends INSIDE the lord's own keep, so materialize it while
   * he is still reading rather than making him wait at his own door. Deliberately
   * separate from warmKeep below and NOT gated on use3DDip: warmKeep follows the
   * first spotlight character, who may well be in somebody else's castle.
   */
  private warmHome(): void {
    const pid = this.player?.id;
    // The same cache as the spotlights: a home keep the first spotlight also
    // stands in is fetched once, not twice.
    if (pid) this.warmBuildingOf(pid);
  }

  private warmKeep(slides: IntroSlide[]): void {
    const first = slides.find((s) => s.char_id && !s.self);
    if (!first?.char_id) return;
    this.warmBuildingOf(first.char_id);
    // Prop GLBs into the HTTP cache while the reader reads slide I.
    void fetch('/props/manifest.json')
      .then(async (r) => {
        if (!r.ok) return;
        const manifest = (await r.json()) as Record<string, { file: string }>;
        for (const cfg of Object.values(manifest)) {
          if (cfg?.file) void fetch(`/props/${cfg.file}`).catch(() => undefined);
        }
      })
      .catch(() => undefined);
  }

  /** Start the spotlight poll the moment the intro opens: the server has been
   *  writing the prose in slide order since the world loaded, so the first
   *  slides are usually already there. */
  private warmSpotlights(slides: IntroSlide[]): void {
    if (!slides.some((s) => s.char_id)) return;
    this.ensureSpotlightPoll();
  }

  /** Silently replace the template narration with the richer LLM prose (no
   *  second typewriter), if the reader is CURRENTLY on this soul's page —
   *  checked by slide IDENTITY (char_id + aspect), not by render-generation
   *  token. A late resolution used to compare `token` against the CURRENT
   *  `this.renderToken`, which a reader who stepped away and came straight
   *  back to this same slide had already invalidated: the cache filled in
   *  correctly (nothing here re-fetches once cached) but the on-screen text
   *  never swapped, because the fetch that had the data was tied to a
   *  render generation that no longer matched — only a FRESH renderSlide
   *  call's own cache-hit fast path could pick it back up. Reading the
   *  cache fresh and matching on identity means any settle that finds the
   *  reader on the right page — first time or on return — lands in place. */
  private swapNarration(cid: string, aspect: 'kin' | 'council' | 'self' | 'bond', template: string): void {
    const current = this.slides[this.idx];
    if (!current || current.char_id !== cid || this.aspectOf(current) !== aspect) return;
    const body = this.narrationCache.get(this.narrationKey(cid, aspect));
    if (body && body.trim() && body !== template) {
      window.clearInterval(this.revealTimer);
      this.revealing = false;
      this.body.textContent = body;
      current.body = body; // Back/Next keeps the rich version
      this.hideWritingPopup();
    }
  }

  private async renderSpotlight(token: number, cid: string, isKin: boolean): Promise<void> {
    try {
      const d = await this.dossierOf(cid);
      // The pedigree is always the LORD'S — his own page and every kin page
      // alike show the one house, rooted on him, from the same endpoint the
      // HUD and the dossiers draw.
      const pid = this.player?.id ?? null;
      let tree: FamilyTreePayload | null = null;
      if (isKin && pid) {
        if (!this.houseTree) this.houseTree = await this.api.characterTree(pid);
        tree = this.houseTree;
      }
      if (!this.isCurrent(token)) return; // the reader moved on (or closed the chronicle)
      this.spot.replaceChildren();
      this.spot.style.display = 'flex';
      this.spot.appendChild(this.buildDossierPanel(d));
      this.house.replaceChildren();
      if (tree && pid) {
        // The chart goes into the BAND under both columns, not beside the
        // dossier: it wants the frame's whole width, and gets it there.
        this.house.style.display = 'flex'; // NOT 'block' — .intro-house is a column flex
        this.house.appendChild(this.buildFamilyTree(tree, pid, cid, cid === pid));
      } else {
        this.house.style.display = 'none';
      }
    } catch (err) {
      console.warn('[intro] spotlight detail unavailable:', err);
    }
  }

  private buildDossierPanel(d: DossierPayload): HTMLElement {
    // The server's flag first; the exact age only as the fallback for an
    // older server (a blurred age arrives as a phrase, never a number).
    const isBabe = d.infant ?? isInfantAge(typeof d.age === 'number' ? d.age : null);
    const panel = el('div', 'intro-dossier');
    // No mini portrait here — the painted plate on the left already carries the
    // face; this column is the name and the detail beside it.
    const idbox = el('div', 'intro-dossier-id');
    idbox.appendChild(el('div', 'intro-dossier-name', d.name));
    if (d.age != null) idbox.appendChild(el('div', 'intro-dossier-where', `Aged ${d.age}`));
    panel.appendChild(idbox);
    // A babe in arms is named and shown and nothing more — the server's own
    // flag, not a sum done on `d.age` (which is blurred outside the inner
    // circle). Her memories section stays: it carries the LORD'S standing of
    // her, which is the only regard in the room that exists yet.
    if (isBabe) idbox.appendChild(el('div', 'intro-dossier-where', 'A babe in arms.'));
    // No appearance prose on the chronicle's cards (user, 2026-10-22): the
    // painted plate beside it already shows the look. The dossier keeps it.
    const own = !!this.player?.id && d.id === this.player.id;
    const chips = el('div', 'dossier-chips');
    if (d.badges?.lover) chips.appendChild(el('span', 'hud-chip chip-love', 'Lover'));
    if (d.badges?.rival) chips.appendChild(el('span', 'hud-chip chip-bad', 'Rival'));
    if (d.badges?.friend) chips.appendChild(el('span', 'hud-chip chip-good', 'Friend'));
    // Station and office, as the dossier shows them (CharacterCard): without
    // these a chambermaid lover read as a lady (10-18 bug inbox). The slide's
    // heading already names the relation, so a role that IS it is not repeated.
    if (d.is_noble) chips.appendChild(el('span', 'hud-chip chip-role', 'Noble'));
    else if (d.gentle_born) chips.appendChild(el('span', 'hud-chip chip-role', 'Gentle-born'));
    const rel = (d.relation ?? '').toLowerCase();
    for (const r of (d.roles ?? []).filter((x) => x !== 'Resident' && x !== 'Player' && x !== 'Household'
                                            && x.toLowerCase() !== rel).slice(0, 3)) {
      chips.appendChild(el('span', 'hud-chip chip-role', r));
    }
    // Nature, then the HIDDEN traits drawn apart, as the dossier does
    // (CharacterCard): his own card shows all of his; another's only what he
    // has learned (told, or named by a deed he knows). None for a babe.
    if (!isBabe) {
      for (const t of d.traits) chips.appendChild(el('span', 'hud-chip chip-trait', t));
      for (const t of (own ? d.hidden_traits : d.known_hidden_traits) ?? []) {
        const chip = el('span', own ? 'hud-chip chip-hidden' : 'hud-chip chip-trait chip-hidden', t);
        chip.title = own ? 'A hidden trait of yours' : 'A hidden trait you have learned';
        chips.appendChild(chip);
      }
    }
    for (const t of d.physical_traits ?? []) chips.appendChild(el('span', 'hud-chip chip-phys', sexedTraitName(t, d.gender)));
    if (chips.childElementCount) panel.appendChild(chips);
    // The dossier shows a blood relative's attraction; the opening chronicle does
    // not — meeting your mother's row on slide three is not the note to start on.
    const bars = isBabe
      ? []
      : BLOOD_KIN.has(d.relation ?? '')
        ? d.their_regard_bars.filter((b) => b.key !== 'attraction')
        : d.their_regard_bars;
    if (bars.length) {
      const sec = el('div', 'dossier-section');
      renderRegardBars(sec, bars, { title: 'Their regard for you' });
      panel.appendChild(sec);
    }
    // The lord's own slide reads `own_memories`: `memories` is what he holds
    // ABOUT the slide's soul, and nobody holds memories about himself, so on
    // his own slide it is always empty and the section never showed. Journal
    // rows (things done in play, such as a servant presenting herself) are not
    // memories and stay off the slide.
    const mems = own ? (d.own_memories ?? []).filter((m) => (m.type ?? 'long_term') === 'long_term') : d.memories;
    if (mems.length) {
      const sec = el('div', 'dossier-section');
      sec.appendChild(el('div', 'cc-section-title', own ? 'What you remember' : 'What you recall of them'));
      for (const m of mems.slice(0, 3)) {
        if (m.narrative && m.narrative.trim() && m.narrative !== m.summary) {
          sec.appendChild(el('p', 'dossier-prose', m.narrative));
        } else {
          const clean = m.summary.replace(/^["“]|["”]$/g, '');
          sec.appendChild(el('p', 'dossier-prose dossier-dim', `“${clean}”`));
        }
      }
      panel.appendChild(sec);
    }
    return panel;
  }

  /**
   * The lord's house, drawn as the pedigree CHART every other panel draws —
   * one renderer, one payload (`/api/character/{cid}/tree`), rooted on the
   * player himself. It replaced a stack of labelled cards this slide built by
   * hand from the family circle, which knew nothing of marriages, in-laws or
   * grandparents and could not be told.
   *
   * It is drawn into the slide's own full-width band (`.intro-house`), under
   * both columns and above the footer, because a pedigree three generations
   * wide does not fit a dossier-sized column at any readable scale.
   *
   * Two things are the chronicle's own. The relation is CAPTIONED under every
   * face rather than left on hover: this page is read once, by a reader who
   * is meeting his own kin for the first time and will not think to hover a
   * portrait. And nothing here opens: there is no dossier to open one over
   * during the intro, so the faces are inert and lose the affordance the
   * shared renderer hangs on them — a button that does nothing reads as a
   * broken one.
   */
  private buildFamilyTree(
    data: FamilyTreePayload,
    playerId: string,
    cid: string,
    isSelf: boolean,
  ): HTMLElement {
    const wrap = el('div', 'intro-tree');
    wrap.appendChild(
      el('div', 'cc-section-title', isSelf ? 'Your house' : 'Their place in your house'),
    );
    const host = el('div', 'intro-chart');
    renderFamilyTree(host, data, {
      onOpen: () => undefined,
      youId: playerId,
      focusId: cid,
      portraitBase: this.api.base,
      mode: 'inline',
      captions: true,
    });
    for (const face of host.querySelectorAll<HTMLElement>('.hud-face')) {
      face.removeAttribute('role');
      face.removeAttribute('tabindex');
    }
    const scroll = host.querySelector<HTMLElement>('.hud-chart-scroll');
    if (scroll) enableChartPan(scroll);
    wrap.appendChild(host);
    // The chart sizes itself in its own pixels and only ever shrinks to fit.
    // The width it is measured against must be the BAND'S — `host` sits in
    // `.intro-tree` in `.intro-house`, both stretched to the band's full inner
    // width, so its clientWidth IS that width.
    // Measured on the NEXT frame: the caller appends this block to the band
    // after we return, so nothing has a width yet (a 0 means "leave it").
    const chart = host.querySelector('.hud-chart');
    if (chart instanceof HTMLElement) {
      requestAnimationFrame(() => {
        const avail = host.clientWidth;
        if (!avail) return;
        fitChartToWidth(chart, avail, undefined, 0.8);
      });
    }
    return wrap;
  }

  private setNextLabel(label: string): void {
    this.nextBtn.replaceChildren(el('span', 'mm-btn-label', label));
  }

  private reveal(text: string): void {
    window.clearInterval(this.revealTimer);
    if (!text) {
      // Nothing to type (a soul's page): not "revealing", or the first Next
      // would be swallowed finishing an empty reveal.
      this.revealing = false;
      this.body.textContent = '';
      return;
    }
    this.revealing = true;
    let n = 0;
    const step = Math.max(2, Math.round(text.length / 90));
    this.revealTimer = window.setInterval(() => {
      n = Math.min(text.length, n + step);
      this.body.textContent = text.slice(0, n);
      if (n >= text.length) {
        window.clearInterval(this.revealTimer);
        this.revealing = false;
      }
    }, REVEAL_MS);
  }

  private finishReveal(): void {
    window.clearInterval(this.revealTimer);
    this.revealing = false;
    const s = this.slides[this.idx];
    this.body.textContent = s && this.hasProse(s) ? s.body : '';
  }

  private advance(): void {
    if (this.revealing) {
      this.finishReveal();
      return;
    }
    if (this.idx >= this.slides.length - 1) {
      this.finish();
      return;
    }
    this.renderSlide(this.idx + 1);
  }

  private back(): void {
    if (this.idx > 0) this.renderSlide(this.idx - 1);
  }

  private onKey(e: KeyboardEvent): void {
    if (this.closing) {                   // closing (waiting on the opening day): keys do nothing
      e.preventDefault();
      e.stopPropagation();
      return;
    }
    if (this.slides.length === 0) return; // still loading
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      this.finish();
    } else if (e.key === 'ArrowRight' || e.key === ' ' || e.key === 'Enter') {
      e.preventDefault();
      e.stopPropagation();
      this.advance();
    } else if (e.key === 'ArrowLeft') {
      e.preventDefault();
      e.stopPropagation();
      this.back();
    }
  }

  private finish(): void {
    const done = this.done;
    if (!done || this.closing) return; // guard against double-finish (and a key mid-wait)
    this.closing = true;
    this.renderToken += 1;        // every in-flight slide step is now stale
    this.revealing = false;
    this.sendReady(); // skipped or finished before the slides were all loaded: strike it now
    this.leaveSlide(); // no world step waits on a switch past the close
    this.dipEnd?.();
    this.stopPolling();
    this.hideWritingPopup();
    // Left on the Realm slide? Put the map's mode and labels back.
    this.leaveRealm();
    window.clearInterval(this.revealTimer);
    // The opening day's accounts may still be being struck (skipped early, or read quickly):
    // a short loading panel until they stand, so the first moments of play never wait on
    // them (user 11-25). body.menu-open stays on meanwhile: no pulse races the strike.
    // The chronicle never loaded (no slides): nothing was shown to wait behind - close at once.
    const wait = this.slides.length === 0 ? Promise.resolve() : this.awaitOpening();
    void wait.catch(() => undefined).finally(() => this.teardown(done));
  }

  /** Set by finish(): the slideshow is closing (maybe waiting on the opening day). */
  private closing = false;

  /** Resolve once the server reports the opening day struck - at once when it already is.
   *  Shows a small loading panel only if it has to wait. Never rejects; 60 s at most. */
  private async awaitOpening(): Promise<void> {
    const waiting = (st: string | undefined) => st === 'running' || st === 'started';
    const t0 = performance.now();
    let shown = false;
    let errors = 0;
    const show = () => {
      if (shown) return;
      shown = true;
      this.root.classList.remove('intro-layer-spot');   // centred, with its scrim
      const wrap = el('div', 'mm-home intro-loading');
      wrap.append(el('div', 'mm-title mm-title-small', 'The Chronicle'));
      wrap.append(el('div', 'mm-rule'));
      wrap.append(el('div', 'gen-hint-line gen-hint-live', 'The steward closes the first accounts of the year…'));
      this.root.replaceChildren(wrap);
    };
    // Show it only if the first answer is slow or says "wait": a done strike closes at once.
    const slow = window.setTimeout(show, 250);
    for (;;) {
      let st: string | undefined;
      try {
        st = (await this.api.playerIntroOpening()).status;
      } catch {
        if (++errors >= 2) {            // the server cannot say: never hold the player
          window.clearTimeout(slow);
          return;
        }
        continue;
      }
      if (!waiting(st) || performance.now() - t0 > 60_000) {
        window.clearTimeout(slow);
        return;
      }
      show();
      await new Promise<void>((r) => window.setTimeout(r, 1000));
    }
  }

  private teardown(done: (leftScene: boolean) => void): void {
    this.done = undefined;
    this.stopPolling();
    this.dipEnd?.();
    introWarm.clear();
    window.removeEventListener('keydown', this.keyHandler, true);
    document.body.classList.remove('menu-open');
    unregisterZoomedLayer(this.root);
    this.root.remove();
    // Left mid-tour (a soul's room on show, or a switch to one on its way)?
    // The CALLER takes the world out of it, in the one switch that wakes him
    // where he stands (MenuManager.enterHome). A map goto fired here raced
    // it; with the peek passing for a visit, the map was the only switch
    // made, and the lord woke on the overworld (review 11-22).
    done(this.inInterior);
  }
}
