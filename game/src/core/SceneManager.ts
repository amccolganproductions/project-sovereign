import type { AbstractEngine, Observer, Scene } from '@babylonjs/core';
import type { PerfHUD } from './PerfHUD';
import type { CameraRig } from './CameraRig';
import type { UIOverlay } from '../ui/UIOverlay';
import type { BackendAPI } from '../net/BackendAPI';
import {
  closeActiveParley,
  hideParleyForMapOverlay,
  restoreParleyFromMapOverlay,
  suspendParleyForSwitch,
} from './parley';
import { resetPresence } from './presenceFeed';
import { installForcedRest } from './forcedRest';
import { settings } from './settings';
import { estimateEngineVramMB } from './vram';
import { worldDateKey, worldMinute } from './timeBus';
import { followMode } from './followMode';
import { herePlace } from './placeHere';
import { PICK_COUNTY_EVENT, mapPickSession, type MapPickRequest } from './mapPickSession';

export type TierName = 'overworld' | 'county' | 'settlement' | 'interior' | 'road';

export interface TierParams {
  /** Location id to focus/load (county id, settlement id, building id, …). */
  id?: string;
  /**
   * Land the camera zoomed on the player's wisp instead of the overhead
   * survey (stepping outside, find-me, journey arrival). Breadcrumb
   * navigation deliberately omits it — surveying is what it's for.
   */
  focusPlayer?: boolean;
  /** Interior spotlight: render this character's room, hide the player, and
   *  lock the camera on them (the new-game intro's character tour). */
  spotlightCid?: string;
  /** Interior only: the room the door-click move landed you in (travel's
   *  answer). Lets the tier stand your wisp there immediately instead of
   *  leaving you bodiless until the roster round-trip lands. */
  enteredRoomId?: string;
  /** The travel that brought him here answered parley_kept (core/tierCrossing): the talk
   *  walks through the door with him - suspended over the veil, resumed by the new tier. */
  keepParley?: boolean;
  /** Overworld only: the new-game intro's Realm slide — show these counties
   *  (LocationNode ids) in the counties map mode, named and outlined, and
   *  frame them. Applied at the END of create, after the default mode and
   *  camera; the live tier clears it (scene.metadata.introRealm). */
  introRealmFocus?: IntroRealmFocus;
  /** Force committing any frozen ground base instead of entering/keeping map overlay. */
  commitLeave?: boolean;
  /** Explicit non-destructive map overlay hint (default when rising from a ground tier). */
  mapOverlay?: boolean;
  /** Settlement only: focus the camera on this construction plot slot on arrival. */
  focusPlotSlot?: number;
}

export interface IntroRealmFocus {
  countyId: string;
  neighbourIds: string[];
  /** The fraction of the screen width, from the left, left clear by the
   *  docked parchment — the camera frames the counties there. Default 1. */
  viewFrac?: number;
}

export interface TierTransition {
  /** Dive the camera toward this world point before switching (descending). */
  descendTo?: [number, number];
  /** Pull the camera up and away before switching (surfacing). */
  ascend?: boolean;
}

export interface TierContext {
  engine: AbstractEngine;
  ui: UIOverlay;
  api: BackendAPI;
  /** Navigate to another tier (bound by SceneManager) — how pins/doors descend. */
  goto: (tier: TierName, params?: TierParams, transition?: TierTransition) => Promise<void>;
}

const wait = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

/** The app's switch counter (on-foot P3.9, R-W3 #5): SceneManager's gotoSeq, bumped at the top
 *  of EVERY goto - before the talk is closed and long before the new tier is named. A callback
 *  that outlives its scene (a talk's onEnded after an awaited server leave) records it and
 *  compares: changed = the lord has left, never paint over the new tier. Read-only. */
let readSwitchSeq: () => number = () => 0;
export function switchSeq(): number {
  return readSwitchSeq();
}

/** The longest the veil waits for a new scene's first frame from the render
 *  loop: a scene with no camera is never drawn, and a hidden window draws
 *  nothing, and neither may hold the veil up for good. */
const FIRST_FRAME_TIMEOUT_MS = 1000;

/** The tiers that can take a talk carried through a door (they call resumeParleyAfterSwitch
 *  once their bodies stand). Any other tier closes it properly. */
const TALKING_TIERS: ReadonlySet<TierName> = new Set(['interior', 'settlement']);
const GROUND_TIERS: ReadonlySet<TierName> = new Set(['interior', 'settlement']);
const MAP_OVERLAY_TIERS: ReadonlySet<TierName> = new Set(['overworld', 'county']);
const OVERLAY_HIDE_STYLE_ID = 'sovereign-map-overlay-style';
const OVERLAY_HIDE_CSS =
  'body.map-overlay-open :is(.dialogue-panel,.parley-chip,.parley-rail,.ccw-panel,'
  + '.mhw-panel,.pmw-docked,.speech-layer,.pip-layer,.floor-control,.floor-tab,'
  + '.wall-mode,.town-hud,.town-dir,.town-labels,.walk-haste,'
  + '.wardrobe-panel,.srch-panel,.body-search,.rest-pop){display:none!important;}';

export interface MapBaseInfo { tier: TierName; id: string | null; label: string; stale: boolean; }
interface MapBaseUIState { bannerTitle: string; bannerSub: string; crumbNodes: Node[]; }
interface MapBaseEntry {
  scene: Scene; name: TierName; id: string | null; key: string | null;
  settingsGen: number; label: string; timeStamp: number | null; dateKey: string | null;
  hadParley: boolean; uiState: MapBaseUIState;
}

export interface SceneLifecycle {
  park(): void;
  resume(ctx: TierContext, params: TierParams): Promise<boolean>;
  isValid(ctx: TierContext, params: TierParams): Promise<boolean>;
}

export interface RetainedCacheStats {
  count: number; max: number; keys: string[]; vramMB: number; vramCapMB: number; disabled: boolean;
}

interface RetainedEntry { scene: Scene; name: TierName; key: string; lastUsed: number; }

const MAX_RETAINED = 2;
const RETAIN_VRAM_CAP_MB = 760;
const NO_SCENE_CACHE = new URLSearchParams(location.search).get('nocache') === '1';

export interface Tier {
  readonly name: TierName;
  /** Build and return the tier's scene. Called fresh on every entry unless retained. */
  create(ctx: TierContext, params: TierParams): Promise<Scene>;
  /** Stable cache key for scene retention across switches, or null if not retainable. */
  retainKey?(params: TierParams): string | null;
}

/**
 * Frame pacing: a hard 60 by default. `?fps=N` overrides, `?fps=0` uncaps.
 *
 * 60 and not 30: a strategy camera panning at 30 does not feel good, and the
 * atmosphere work this cap was reconsidered for costs GPU milliseconds, not
 * frames — the whole programme adds ~66 MB against a 1.5 GB budget.
 *
 * 16.0 rather than 1000/60: the gate below is `now - last < FRAME_MS - 1`,
 * which beats badly against a refresh rate that is not a multiple of the
 * target (at 144 Hz a 33.33 target actually lands ~28.8 fps with ±6.9 ms of
 * jitter). A hair under the period keeps every display honest.
 */
const FPS_PARAM = new URLSearchParams(location.search).get('fps');
const FPS_OVERRIDE = FPS_PARAM === null ? 60 : Number(FPS_PARAM) || 0;
const FRAME_MS = FPS_OVERRIDE > 0 ? (FPS_OVERRIDE === 60 ? 16.0 : 1000 / FPS_OVERRIDE) : 0;

/** Veil status line while the destination tier builds. */
const VEIL_STATUS: Record<TierName, string> = {
  overworld: 'Surveying the known world…',
  county: 'Riding out…',
  settlement: 'Approaching the gates…',
  interior: 'Crossing the threshold…',
  road: 'Falling in with the column…',
};

export class SceneManager {
  private readonly tiers = new Map<TierName, Tier>();
  private readonly ctx: TierContext;
  private activeScene: Scene | null = null;
  private activeName: TierName | null = null;
  private activeRetainKey: string | null = null;
  private activePlaceId: string | null = null;
  private activeSettingsGen = 0;
  private activeSpotlight = false;
  /** Frozen ground base held live beneath an overworld/county map overlay. */
  private mapBase: MapBaseEntry | null = null;
  /** In-flight pop promise so rapid Tab/Return/Find-Me taps share one pop. */
  private activePop: Promise<boolean> | null = null;
  private pickHiddenPanels: Array<[HTMLElement, string]> = [];
  private pickReturn: { kind: 'overlay' } | { kind: 'tier'; name: TierName; id: string | null } | null = null;
  private veilOpaque = false;
  private readonly retained = new Map<string, RetainedEntry>();
  private readonly layersGuarded = new WeakSet<Scene>();
  private readonly pendingDispose: Scene[] = [];
  private rendering = false;
  private lastSettingsSig = '';
  private settingsGen = 0;
  private lastFrame = 0;
  private queue: Promise<unknown> = Promise.resolve();
  /** Bumped by every goto: a switch whose number is no longer the latest has
   *  been overtaken and builds nothing (perf-loading P3: the intro's fast
   *  clicks queued one full keep build each, six in 35 s). */
  private gotoSeq = 0;

  constructor(base: Omit<TierContext, 'goto'>, private readonly perf: PerfHUD) {
    this.ctx = { ...base, goto: (tier, params, transition) => this.goto(tier, params, transition) };
    readSwitchSeq = () => this.gotoSeq;
    // THE BODY TAKES ITS HOURS IN EVERY TIER (on-foot P2.2b, S3.3): one app service; the tier on
    // show lends its hooks (core/forcedRest).
    installForcedRest(this.ctx);
    this.lastSettingsSig = this.settingsSig();
    addEventListener('sovereign:settings', () => {
      const next = this.settingsSig();
      if (next !== this.lastSettingsSig) {
        this.lastSettingsSig = next;
        this.settingsGen++;
        this.evictRetained('settings');
      }
    });
    (window as unknown as { __sovereignSceneCache?: unknown }).__sovereignSceneCache = {
      stats: () => this.retainedStats(),
      evict: (reason?: string) => this.evictRetained(reason),
    };
    addEventListener(PICK_COUNTY_EVENT, ((e: CustomEvent<MapPickRequest>) => {
      if (e.detail) this.openCouncilMapPicker(e.detail);
    }) as EventListener);
  }

  private settingsSig(): string {
    const s = settings.current as typeof settings.current & { grounds?: unknown };
    return `${s.graphics}|${s.shadows}|${s.ambientEffects}|${s.grounds ?? ''}`;
  }

  private lifecycleOf(scene: Scene | null): SceneLifecycle | null {
    return (scene?.metadata as { lifecycle?: SceneLifecycle } | null)?.lifecycle ?? null;
  }

  /** Dispose all parked scenes immediately (or right after the active render). */
  evictRetained(reason = 'manual'): number {
    const n = this.retained.size;
    if (!n) return 0;
    const entries = [...this.retained.values()];
    this.retained.clear();
    for (const e of entries) this.disposeScene(e.scene);
    console.info(`[scene] evicted ${n} retained scene(s) (${reason})`);
    return n;
  }

  retainedStats(): RetainedCacheStats {
    return {
      count: this.retained.size, max: MAX_RETAINED, keys: [...this.retained.keys()],
      vramMB: Math.round(estimateEngineVramMB(this.ctx.engine)), vramCapMB: RETAIN_VRAM_CAP_MB, disabled: NO_SCENE_CACHE,
    };
  }

  private evictOldest(reason: string): boolean {
    let oldest: RetainedEntry | null = null;
    for (const e of this.retained.values()) if (!oldest || e.lastUsed < oldest.lastUsed) oldest = e;
    if (!oldest) return false;
    this.retained.delete(oldest.key);
    this.disposeScene(oldest.scene);
    console.info(`[scene] evicted LRU retained scene ${oldest.key} (${reason})`);
    return true;
  }

  private evictOverBudget(): void {
    while (this.retained.size > MAX_RETAINED && this.evictOldest('cap')) { /* empty */ }
    while (this.retained.size > 0 && estimateEngineVramMB(this.ctx.engine) > RETAIN_VRAM_CAP_MB && this.evictOldest('vram')) { /* empty */ }
  }

  private disposeScene(scene: Scene | null | undefined): void {
    if (!scene || scene.isDisposed) return;
    this.disposeLayersFirst(scene);
    if (this.rendering) { this.pendingDispose.push(scene); return; }
    try { scene.dispose(); } catch (err) { console.warn('[scene] dispose failed:', err); }
  }

  private drainPendingDispose(): void {
    while (this.pendingDispose.length > 0) {
      const s = this.pendingDispose.shift();
      if (s && !s.isDisposed) try { s.dispose(); } catch (err) { console.warn('[scene] deferred dispose failed:', err); }
    }
  }

  private parkOrDispose(
    scene: Scene | null | undefined, name: TierName | null, key: string | null, settingsGen: number,
  ): void {
    if (!scene || scene.isDisposed) return;
    const lc = !NO_SCENE_CACHE && key && name && settingsGen === this.settingsGen
      ? this.lifecycleOf(scene) : null;
    if (lc && key && name) {
      try {
        lc.park();
        scene.detachControl();
        const prev = this.retained.get(key);
        if (prev && prev.scene !== scene) this.disposeScene(prev.scene);
        this.retained.delete(key);
        this.retained.set(key, { scene, name, key, lastUsed: performance.now() });
      } catch (err) {
        console.warn(`[scene] park failed for ${key}; disposing:`, err);
        this.disposeScene(scene);
      }
    } else {
      this.disposeScene(scene);
    }
  }

  private ensureOverlayStyle(): void {
    if (typeof document === 'undefined' || document.getElementById(OVERLAY_HIDE_STYLE_ID)) return;
    const st = document.createElement('style');
    st.id = OVERLAY_HIDE_STYLE_ID;
    st.textContent = OVERLAY_HIDE_CSS;
    document.head.appendChild(st);
  }

  private isMapBaseFresh(): boolean {
    const b = this.mapBase;
    return !!b && !b.scene.isDisposed && b.settingsGen === this.settingsGen
      && worldMinute() === b.timeStamp && worldDateKey() === b.dateKey;
  }

  private dispatchMapOverlay(): void {
    window.dispatchEvent(new CustomEvent('sovereign:map-overlay', {
      detail: { active: this.hasMapBase(), info: this.mapBaseInfo() },
    }));
  }

  private snapshotGroundUI(fallbackTier: TierName): { label: string; uiState: MapBaseUIState } {
    const bannerEl = this.ctx.ui.root.querySelector<HTMLElement>(':scope > .tier-banner');
    const crumbEl = this.ctx.ui.root.querySelector<HTMLElement>(':scope > .breadcrumb');
    const bannerTitle = bannerEl?.querySelector('h1')?.textContent?.trim() ?? '';
    const bannerSub = bannerEl?.querySelector('.sub')?.textContent ?? '';
    const crumbNodes = crumbEl ? Array.from(crumbEl.childNodes) : [];
    const label = bannerTitle || (fallbackTier === 'interior' ? 'Building' : 'Settlement');
    return { label, uiState: { bannerTitle, bannerSub, crumbNodes } };
  }

  private restoreGroundUI(uiState: MapBaseUIState): void {
    if (uiState.bannerTitle || uiState.bannerSub) {
      this.ctx.ui.setBanner(uiState.bannerTitle, uiState.bannerSub || undefined);
    }
    const crumbEl = this.ctx.ui.root.querySelector<HTMLElement>(':scope > .breadcrumb');
    if (crumbEl && uiState.crumbNodes.length > 0) crumbEl.replaceChildren(...uiState.crumbNodes);
  }

  hasMapBase(): boolean { return this.mapBase !== null; }

  mapBaseInfo(): MapBaseInfo | null {
    const b = this.mapBase;
    return b ? { tier: b.name, id: b.id, label: b.label, stale: !this.isMapBaseFresh() } : null;
  }

  /** Commit and tear down the frozen ground base (real departure or stale invalidation). */
  commitMapBase(): void {
    const base = this.mapBase;
    if (!base) return;
    this.mapBase = null;
    base.uiState.crumbNodes.length = 0;
    document.body.classList.remove('map-overlay-open');
    if (!closeActiveParley()) this.ctx.ui.dialogue.close();
    followMode.stop('elsewhere');
    resetPresence();
    this.ctx.ui.bubbles.unbind();
    this.ctx.ui.pips.unbind();
    this.ctx.ui.floors.reset();
    this.ctx.ui.walls.reset();
    this.parkOrDispose(base.scene, base.name, base.key, base.settingsGen);
    this.evictOverBudget();
    this.dispatchMapOverlay();
    this.abortPick();
  }

  private abortPick(): void { if (mapPickSession.active) { this.pickReturn = null; mapPickSession.cancel(); } }

  /** Hide open modal books non-destructively, enter Overworld mapOverlay to pick a county/court,
   *  and pop straight back to the frozen scene with the book restored when done. */
  openCouncilMapPicker(req: MapPickRequest): void {
    if (mapPickSession.active) mapPickSession.cancel();
    const hidden: Array<[HTMLElement, string]> = [];
    for (const el of document.querySelectorAll<HTMLElement>('#ui > .trip-planner:not(.ccw-panel):not(.mhw-panel):not(.pmw-docked)')) {
      if (el.style.display !== 'none') { hidden.push([el, el.style.display]); el.style.display = 'none'; }
    }
    this.pickHiddenPanels = hidden;
    document.body.classList.add('council-map-pick');
    const cur = this.activeName;
    this.pickReturn = cur && GROUND_TIERS.has(cur) && !this.mapBase
      ? { kind: 'overlay' } : cur && cur !== 'overworld' ? { kind: 'tier', name: cur, id: this.activePlaceId } : null;
    let settled = false;
    const finish = (pickedId: string | null): void => {
      if (settled) return;
      settled = true;
      const ret = this.pickReturn;
      this.pickReturn = null;
      const restore = (): void => { this.restorePickPanels(); if (pickedId !== null) req.onPick(pickedId); else req.onCancel?.(); };
      if (ret?.kind === 'overlay' && this.hasMapBase()) void this.returnFromMapOverlay().finally(restore);
      else if (ret?.kind === 'tier') void this.goto(ret.name, ret.id ? { id: ret.id } : {}).finally(restore);
      else restore();
    };
    mapPickSession.start({ ...req, onPick: (id) => finish(id), onCancel: () => finish(null) });
    if (cur !== 'overworld') {
      void this.goto('overworld', { focusPlayer: true, mapOverlay: true })
        .then(() => { if (this.activeName !== 'overworld') this.abortPick(); })
        .catch((err) => { console.warn('[scene] council map picker failed:', err); this.abortPick(); });
    }
  }

  private restorePickPanels(): void {
    document.body.classList.remove('council-map-pick');
    for (const [el, prev] of this.pickHiddenPanels) if (el.isConnected) el.style.display = prev || 'flex';
    this.pickHiddenPanels = [];
    document.querySelector<HTMLElement>('.council-panel .fo-frame')?.focus({ preventScroll: true });
  }

  /** Pop back from the map overlay to the frozen ground scene with zero reload. */
  returnFromMapOverlay(): Promise<boolean> {
    if (this.activePop) return this.activePop;
    if (!this.mapBase) return Promise.resolve(false);
    const seq = ++this.gotoSeq;
    const run = this.queue
      .catch(() => {})
      .then(() => this.popMapBase(seq))
      .finally(() => {
        if (this.activePop === run) this.activePop = null;
      });
    this.activePop = run;
    this.queue = run;
    return run;
  }

  private restoreBaseScene(base: MapBaseEntry): void {
    document.body.classList.remove('map-overlay-open');
    this.ctx.ui.setMapTier(base.name);
    this.restoreGroundUI(base.uiState);
    this.ctx.ui.fight.returnFromMap();
    base.scene.attachControl();
    this.activeScene = base.scene;
    this.activeName = base.name;
    this.activeRetainKey = base.key;
    this.activePlaceId = base.id;
    this.activeSettingsGen = base.settingsGen;
    this.activeSpotlight = false;
    this.perf.watch(base.scene, base.name);
    restoreParleyFromMapOverlay();
  }

  private async popMapBase(seq: number): Promise<boolean> {
    if (seq !== this.gotoSeq) return false;
    const base = this.mapBase;
    const abortPop = async (): Promise<false> => {
      if (this.mapBase) this.commitMapBase();
      if (this.veilOpaque && seq === this.gotoSeq) {
        this.ctx.ui.setVeilStatus(null);
        await this.ctx.ui.fadeIn(100);
        this.veilOpaque = false;
      }
      this.abortPick();
      return false;
    };
    if (!base || !this.isMapBaseFresh()) return abortPop();
    this.ctx.ui.card.close();
    this.ctx.ui.contextMenu.hide();
    this.ctx.ui.radial.hide();
    this.ctx.ui.hud.setTravelTarget(null);
    if (!this.veilOpaque) {
      this.ctx.ui.setVeilStatus(null);
      await this.ctx.ui.fadeOut(60);
      this.veilOpaque = true;
    }
    if (seq !== this.gotoSeq) return false;
    if (this.mapBase !== base || !this.isMapBaseFresh()) return abortPop();
    this.mapBase = null;
    const mapScene = this.activeScene;
    this.activeScene = this.activeName = this.activeRetainKey = this.activePlaceId = null;
    this.activeSpotlight = false;
    if (mapScene && mapScene !== base.scene) this.disposeScene(mapScene);
    this.restoreBaseScene(base);
    await this.firstFrame(base.scene);
    if (seq !== this.gotoSeq) return false;
    this.ctx.ui.setVeilStatus(null);
    await this.ctx.ui.fadeIn(100);
    this.veilOpaque = false;
    if (followMode.target) followMode.carryThroughDoor();
    this.dispatchMapOverlay();
    window.dispatchEvent(new Event('sovereign:tier'));
    if (mapPickSession.active) mapPickSession.cancel();
    return true;
  }

  register(tier: Tier): void {
    this.tiers.set(tier.name, tier);
  }

  get current(): TierName | null {
    return this.activeName;
  }

  get api(): BackendAPI {
    return this.ctx.api;
  }

  get scene(): Scene | null {
    return this.activeScene;
  }

  /**
   * Switch tiers. Calls are serialized; the returned promise resolves after
   * the new tier's first frame is visible (so screenshots are stable).
   *
   * Only the latest target builds: a switch overtaken by a newer goto while
   * it waited its turn (or while the veil came down) is skipped before its
   * tier is created, and its promise then resolves when the switches queued
   * behind it have landed — never rejecting for a build that was not its own.
   * One overtaken while it built lands under the veil and is never faded in.
   */
  goto(name: TierName, params: TierParams = {}, transition?: TierTransition): Promise<void> {
    const seq = ++this.gotoSeq;
    const run = this.queue.catch(() => {}).then(() => this.switchTo(name, params, transition, seq));
    this.queue = run;
    return run.then((built) => (built ? undefined : this.settled()));
  }

  /** Resolves once the queue's tail stops moving (every queued switch landed). */
  private async settled(): Promise<void> {
    for (;;) {
      const tail = this.queue;
      await tail.catch(() => undefined);
      if (tail === this.queue) return;
    }
  }

  private rigOf(scene: Scene | null): CameraRig | undefined {
    return (scene?.metadata as { rig?: CameraRig } | null)?.rig;
  }

  /** False when a newer goto overtook this one: it built nothing, or nothing
   *  that is ever shown. */
  private async switchTo(name: TierName, params: TierParams, transition: TierTransition | undefined,
                         seq: number): Promise<boolean> {
    if (seq !== this.gotoSeq) return false; // overtaken while it queued
    const tier = this.tiers.get(name);
    if (!tier) throw new Error(`Unknown tier: ${name}`);

    // Returning to the exact same fresh ground base short-circuits to zero-reload pop.
    const targetId = params.id ?? null;
    if (
      this.mapBase
      && !params.commitLeave
      && !params.spotlightCid
      && !params.enteredRoomId
      && name === this.mapBase.name
      && targetId !== null
      && targetId === this.mapBase.id
      && this.isMapBaseFresh()
    ) {
      return this.popMapBase(seq);
    }

    const keepOverlay = this.mapBase !== null
      && MAP_OVERLAY_TIERS.has(name)
      && !params.commitLeave
      && !params.spotlightCid
      && !params.introRealmFocus;
    if (this.mapBase && !keepOverlay) {
      this.commitMapBase();
    }
    if (name !== 'overworld') this.abortPick();

    const freezingToOverlay = !this.mapBase
      && this.activeName !== null
      && GROUND_TIERS.has(this.activeName)
      && MAP_OVERLAY_TIERS.has(name)
      && !params.commitLeave
      && !params.spotlightCid
      && !params.introRealmFocus
      && !this.activeSpotlight
      && this.activeScene !== null
      && !this.activeScene.isDisposed;

    // Cinematic half: dive toward the destination (or pull away) while the
    // old scene still renders, then a quick veil for the actual swap.
    // Skipped when freezing to map overlay so the ground camera stays untouched.
    const rig = freezingToOverlay ? undefined : this.rigOf(this.activeScene);
    if (rig && transition?.descendTo) {
      rig.descendTo(transition.descendTo[0], transition.descendTo[1]);
      await wait(430);
    } else if (rig && transition?.ascend) {
      rig.ascend();
      await wait(300);
    }

    let carried = false;
    if (!freezingToOverlay && !keepOverlay) {
      // THE TALK AT THE DOOR (on-foot P1.3, R4; the player's 12-02 bug). This was a bare
      // dialogue.close(): the box shut while the server kept the talk (travel's parley_kept), and
      // his next hail ran /api/parley/leave, whose Law 7 dropped the arm he walked out on. A talk
      // the travel kept is SUSPENDED (before the old scene is disposed) for the new tier to
      // resume; every other switch closes the talk properly, the server told (never a silent
      // client close while the server keeps it). A box that is no parley (a choice) just shuts.
      carried = params.keepParley === true && TALKING_TIERS.has(name) && !params.spotlightCid
        && suspendParleyForSwitch();
      if (!carried && !closeActiveParley()) this.ctx.ui.dialogue.close();
      // Nobody of the last tier stands here, and his last posture is not his now: the state
      // strip and the HUD's follow pill wait for the new tier's own rows (core/presenceFeed).
      resetPresence();
      this.ctx.ui.bubbles.unbind(); // scene dies with the tier; bubbles go too
    }
    this.ctx.ui.card.close();
    this.ctx.ui.contextMenu.hide();
    this.ctx.ui.radial.hide();
    // A fight left by a breadcrumb up to a map (w3 review carbon-C05): the strip is put away,
    // not ended - a map view moves no one, so the server keeps the fight; coming back down to
    // any ground tier lets the HUD's read / the tier's sync restore it.
    if (name === 'county' || name === 'overworld') this.ctx.ui.fight.dismissForMap();
    else this.ctx.ui.fight.returnFromMap();
    this.ctx.ui.hud.setTravelTarget(null); // destination tiers re-offer it
    this.ctx.ui.setVeilStatus(VEIL_STATUS[name] ?? 'Travelling…');
    await this.ctx.ui.fadeOut(freezingToOverlay ? 140 : 180);
    this.veilOpaque = true;
    // Overtaken while the veil came down: the newer goto builds instead, and
    // finds the veil already up (the old scene lives on beneath it until then).
    if (seq !== this.gotoSeq) return false;
    // Freeze the ground base, or park/dispose the outgoing scene.
    const outgoing = this.activeScene;
    const outName = this.activeName;
    const outKey = this.activeRetainKey;
    const outPlaceId = this.activePlaceId;
    const outSettingsGen = this.activeSettingsGen;
    this.activeScene = null;
    this.activeName = null;
    this.activeRetainKey = null;
    this.activePlaceId = null;
    this.activeSettingsGen = this.settingsGen;
    this.activeSpotlight = false;
    let frozeNow = false;
    if (freezingToOverlay && outgoing && !outgoing.isDisposed && outName) {
      const snap = this.snapshotGroundUI(outName);
      const resolvedId = outPlaceId
        ?? (outName === 'interior' || outName === 'settlement' ? herePlace(outName) : null);
      outgoing.detachControl();
      this.ensureOverlayStyle();
      document.body.classList.add('map-overlay-open');
      const hadParley = hideParleyForMapOverlay();
      this.mapBase = {
        scene: outgoing,
        name: outName,
        id: resolvedId,
        key: outKey,
        settingsGen: outSettingsGen,
        label: snap.label,
        timeStamp: worldMinute(),
        dateKey: worldDateKey(),
        hadParley,
        uiState: snap.uiState,
      };
      frozeNow = true;
    } else {
      this.parkOrDispose(outgoing, outName, outKey, outSettingsGen);
    }
    this.ctx.ui.setMapTier(name);

    const nextKey = NO_SCENE_CACHE ? null : (tier.retainKey?.(params) ?? null);
    let scene: Scene | null = null;
    let sceneSettingsGen = this.settingsGen;
    if (nextKey) {
      const hit = this.retained.get(nextKey);
      if (hit) {
        this.retained.delete(nextKey);
        const sGen = this.settingsGen;
        const lc = !hit.scene.isDisposed ? this.lifecycleOf(hit.scene) : null;
        let valid = false;
        if (lc) {
          try { valid = await lc.isValid(this.ctx, params); } catch { valid = false; }
        }
        if (seq !== this.gotoSeq) {
          if (valid && !hit.scene.isDisposed && sGen === this.settingsGen) {
            this.retained.set(nextKey, hit);
            this.evictOverBudget();
          } else {
            this.disposeScene(hit.scene);
          }
          return false;
        }
        if (valid && lc && !hit.scene.isDisposed && sGen === this.settingsGen) {
          let resumed = false;
          try { resumed = await lc.resume(this.ctx, params); } catch (err) {
            console.warn(`[scene] resume failed for ${nextKey}; rebuilding:`, err);
            resumed = false;
          }
          if (resumed && !hit.scene.isDisposed && seq === this.gotoSeq && sGen === this.settingsGen) {
            hit.scene.attachControl();
            scene = hit.scene;
            sceneSettingsGen = sGen;
          } else {
            this.disposeScene(hit.scene);
            if (seq !== this.gotoSeq) return false;
          }
        } else {
          this.disposeScene(hit.scene);
        }
      }
    }

    this.evictOverBudget();
    if (!scene) {
      sceneSettingsGen = this.settingsGen;
      try {
        scene = await tier.create(this.ctx, params);
      } catch (err) {
        // The new tier failed: a talk waiting for it is closed properly, not left suspended.
        if (carried) closeActiveParley();
        if (frozeNow && this.mapBase && !this.mapBase.scene.isDisposed) {
          const b = this.mapBase;
          this.mapBase = null;
          this.restoreBaseScene(b);
          this.ctx.ui.setVeilStatus(null);
          if (this.veilOpaque) { void this.ctx.ui.fadeIn(120); this.veilOpaque = false; }
          this.dispatchMapOverlay();
        }
        throw err;
      }
      this.disposeLayersFirst(scene);
    }
    // Enter the new tier still moving — start high, glide down to rest.
    this.rigOf(scene)?.settleIn();
    // The first frame is the RENDER LOOP's, drawn while the veil is still
    // opaque. A hand-made scene.render() here ran outside the engine's frame
    // (WebGPU: "[webgpu] Destroyed texture ... used in a submit", and a
    // TypeError on postProcessManager, as a dispose raced the queued submit).
    this.activeScene = scene;
    this.activeName = name;
    this.activeRetainKey = nextKey;
    this.activePlaceId = params.id
      ?? (name === 'interior' || name === 'settlement' ? herePlace(name) : null);
    this.activeSettingsGen = sceneSettingsGen;
    this.activeSpotlight = !!params.spotlightCid;
    this.perf.watch(scene, name);
    await this.firstFrame(scene);
    // Overtaken while it built: the newer switch is queued right behind and
    // disposes this scene, so the veil stays up for it (a fade-in here showed,
    // for a moment, a scene nobody wanted any more: a slide clicked past, or
    // the intro's last room after "Enter the Realm").
    if (seq !== this.gotoSeq) return false;
    this.ctx.ui.setVeilStatus(null);
    await this.ctx.ui.fadeIn(frozeNow ? 220 : 320);
    this.veilOpaque = false;
    if (this.mapBase && followMode.target) followMode.carryThroughDoor();
    if (frozeNow) this.dispatchMapOverlay();
    // The HUD refreshes its identity/location line on every tier change.
    window.dispatchEvent(new Event('sovereign:tier'));
    return true;
  }

  /** One frame of `scene` from the running render loop — or the scene's
   *  disposal, or a short timeout, whichever comes first. */
  private firstFrame(scene: Scene): Promise<void> {
    if (scene.isDisposed) return Promise.resolve();
    return new Promise<void>((resolve) => {
      let drawn: Observer<Scene> | null = null;
      let gone: Observer<Scene> | null = null;
      let timer: ReturnType<typeof setTimeout> | undefined;
      const finish = (): void => {
        clearTimeout(timer);
        scene.onAfterRenderObservable.remove(drawn);
        scene.onDisposeObservable.remove(gone);
        resolve();
      };
      drawn = scene.onAfterRenderObservable.addOnce(finish);
      gone = scene.onDisposeObservable.addOnce(finish);
      timer = setTimeout(finish, FIRST_FRAME_TIMEOUT_MS);
    });
  }

  /**
   * At the scene's disposal, the highlight / glow layers and the render
   * targets' observers go FIRST — while every mesh and texture they read is
   * still whole. Babylon (9.14 Scene.dispose) disposes the effect-layer
   * component LAST, after the textures its main texture is one of; a layer or
   * render-target observer left to run against a half-disposed scene is the
   * likeliest reader of the postProcessManager TypeError (11-22 slow PC).
   */
  private disposeLayersFirst(scene: Scene): void {
    if (this.layersGuarded.has(scene)) return;
    this.layersGuarded.add(scene);
    scene.onDisposeObservable.add(() => {
      for (const layer of [...(scene.effectLayers ?? [])]) {
        try {
          layer.dispose();
        } catch (err) {
          console.warn('[scene] effect layer dispose failed:', err);
        }
      }
      // Only their observers: the lists stay whole, so Scene.dispose (its
      // textures) and each Camera.dispose (its own customRenderTargets) still
      // free every target. Emptied here, any target not also in
      // scene.textures was never freed: VRAM lost per switch (review 11-22).
      const targets = [scene.customRenderTargets ?? [], ...scene.cameras.map((c) => c.customRenderTargets ?? [])];
      for (const list of targets) {
        for (const rt of list) {
          rt.onBeforeRenderObservable.clear();
          rt.onAfterRenderObservable.clear();
          rt.onBeforeBindObservable.clear();
          rt.onAfterUnbindObservable.clear();
        }
      }
    }, undefined, true); // insertFirst: before the tier's own dispose observers
  }

  start(): void {
    this.ctx.engine.runRenderLoop(() => {
      const now = performance.now();
      if (FRAME_MS > 0 && now - this.lastFrame < FRAME_MS - 1) return;
      this.lastFrame = now;
      if (this.activeScene?.activeCamera) {
        this.rendering = true;
        try {
          this.activeScene.render();
        } finally {
          this.rendering = false;
          this.drainPendingDispose();
        }
        this.perf.markFrame();
      }
      this.perf.tick();
    });
    addEventListener('resize', () => this.ctx.engine.resize());
  }
}
