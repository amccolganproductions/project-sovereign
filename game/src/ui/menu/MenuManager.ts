/**
 * MenuManager — the screen-flow state machine for every menu in the game:
 * start screen, world wizard, generation progress, world/save pickers,
 * settings, and the in-game pause menu.
 *
 * It owns a single full-screen layer (`div#menu.menu-layer`, z-index 100)
 * appended AFTER `#ui`, so menus stack above the HUD and the veil. One
 * screen is mounted at a time. While any screen is up, `body.menu-open` is
 * set — HUDBar hotkeys and the interior idle pulse check it — the layer
 * swallows pointer events, and focus moves into the layer so Babylon's
 * canvas hears no keys. Three independent fences; the world stays frozen.
 *
 * The Playwright contract is preserved: `window.__sovereign.ready` still
 * means "a world is on screen" — it flips inside enterWorld(), and under
 * navigator.webdriver the boot route auto-continues into the latest world,
 * so every existing probe boots exactly as before the menus existed.
 */
import type { SceneManager } from '../../core/SceneManager';
import type { UIOverlay } from '../UIOverlay';
import { closeTopModal } from '../ModalFrame';
import type { BackendAPI } from '../../net/BackendAPI';
import type { WorldsAPI } from '../../net/WorldsAPI';
import { el } from './dom';
import { StartScreen } from './StartScreen';
import { PauseMenu } from './PauseMenu';
import { SettingsScreen } from './SettingsScreen';
import { SavesScreen } from './SavesScreen';
import { WorldWizard } from './WorldWizard';
import { GenerationScreen } from './GenerationScreen';
import { LoadWorldScreen } from './LoadWorldScreen';
import { TutorialScreen } from './TutorialScreen';
import { IntroSlideshow } from './IntroSlideshow';
import { damageNotice } from './worldDamage';
import { gotoNav } from '../HUDBar';

export type MenuScreen =
  | 'start'
  | 'wizard'
  | 'generating'
  | 'worlds'
  | 'tutorials'
  | 'saves'
  | 'settings'
  | 'pause'
  | 'quit'
  | null;

export interface MenuContext {
  ui: UIOverlay;
  sm: SceneManager;
  api: BackendAPI;
  worlds: WorldsAPI;
}

export type BootRoute = { kind: 'menu' } | { kind: 'world'; worldId: string };

const BOOT_KEY = 'sovereign:boot';

/**
 * Where to land after page load. Precedence: an explicit one-shot handoff
 * (sessionStorage, set by snapshot-restore / exit-to-menu reloads) beats
 * query params beats the webdriver auto-continue beats the start screen.
 */
export function resolveBootRoute(): BootRoute {
  const stored = sessionStorage.getItem(BOOT_KEY);
  if (stored) {
    sessionStorage.removeItem(BOOT_KEY);
    if (stored === 'menu') return { kind: 'menu' };
    if (stored.startsWith('world:')) return { kind: 'world', worldId: stored.slice(6) };
  }
  const q = new URLSearchParams(location.search);
  if (q.get('menu') === '1' || q.get('boot') === 'menu') return { kind: 'menu' };
  if (q.get('boot') === 'world') return { kind: 'world', worldId: 'latest' };
  if (navigator.webdriver) return { kind: 'world', worldId: 'latest' };
  return { kind: 'menu' };
}

/** Set a one-shot boot route for the next page load, then reload. */
/** Set before a reload that must land the lord INSIDE where he stands (a
 *  succession, Epic A): enterWorld reads and clears it. */
export const ENTER_HOME_KEY = 'sovereign:enter_home';

export function reloadInto(route: 'menu' | `world:${string}`): void {
  sessionStorage.setItem(BOOT_KEY, route);
  location.reload();
}

export class MenuManager {
  readonly root: HTMLElement;
  /** Screens with a real implementation; buttons for absent ones render disabled. */
  readonly available = new Set<MenuScreen>([
    'start',
    'pause',
    'quit',
    'settings',
    'saves',
    'wizard',
    'generating',
    'worlds',
    'tutorials',
  ]);
  /** True when the backend predates the worlds API (404) — single-world mode. */
  legacyMode = false;

  private _screen: MenuScreen = null;
  private _inGame = false;
  /** The chronicle ended on a soul's room (IntroSlideshow.play): enterHome leaves it. */
  private introLeftScene = false;
  /** Screen mounts registered by later stages (wizard, pickers, settings). */
  private readonly mounts = new Map<MenuScreen, (host: HTMLElement, opts?: unknown) => void>();

  constructor(readonly ctx: MenuContext) {
    this.root = el('div', 'menu-layer');
    this.root.id = 'menu';
    this.root.hidden = true;
    this.root.tabIndex = -1;
    document.body.appendChild(this.root);
    window.addEventListener('keydown', (e) => this.onKeyDown(e), true);
  }

  get screen(): MenuScreen {
    return this._screen;
  }

  get inGame(): boolean {
    return this._inGame;
  }

  /** Later stages plug their screens in here (and into `available`). */
  registerScreen(screen: MenuScreen, mount: (host: HTMLElement, opts?: unknown) => void): void {
    this.mounts.set(screen, mount);
    this.available.add(screen);
  }

  show(screen: MenuScreen, opts?: unknown): void {
    if (screen === null) {
      this.close();
      return;
    }
    this._screen = screen;
    this.root.innerHTML = '';
    this.root.hidden = false;
    document.body.classList.add('menu-open');
    // Pause-family screens keep the frozen world visible behind a dim scrim.
    this.root.classList.toggle('mm-dim', this._inGame);
    this.mount(screen, opts);
    this.root.focus();
  }

  close(): void {
    this._screen = null;
    this.root.hidden = true;
    this.root.innerHTML = '';
    document.body.classList.remove('menu-open');
    document.getElementById('renderCanvas')?.focus();
  }

  private mount(screen: MenuScreen, opts?: unknown): void {
    switch (screen) {
      case 'start':
        new StartScreen(this).mount(this.root);
        return;
      case 'pause':
        new PauseMenu(this).mount(this.root);
        return;
      case 'settings':
        new SettingsScreen(this).mount(this.root, opts);
        return;
      case 'saves':
        new SavesScreen(this).mount(this.root, opts);
        return;
      case 'wizard':
        new WorldWizard(this).mount(this.root, opts);
        return;
      case 'generating':
        new GenerationScreen(this).mount(this.root, opts);
        return;
      case 'worlds':
        new LoadWorldScreen(this).mount(this.root);
        return;
      case 'tutorials':
        new TutorialScreen(this).mount(this.root);
        return;
      case 'quit':
        this.mountQuit();
        return;
      default: {
        const mounted = this.mounts.get(screen);
        if (mounted) mounted(this.root, opts);
        else this.show(this._inGame ? 'pause' : 'start');
      }
    }
  }

  async showStart(): Promise<void> {
    this.show('start');
  }

  /**
   * Enter a world. 'latest' = the active world (or the most recently ready
   * one); 'legacy' = skip the worlds API entirely. On ANY worlds-API failure
   * this falls through and boots the world exactly like the pre-menu client
   * did — a dead backend already has its own in-world offline banner.
   */
  async enterWorld(worldId: string): Promise<void> {
    let target = worldId;
    try {
      if (worldId !== 'legacy') {
        const list = await this.ctx.worlds.list();
        if (target === 'latest') {
          target =
            list.active_world_id ?? list.worlds.find((w) => w.status === 'ready')?.id ?? '';
        }
        if (target) {
          const r = await this.ctx.worlds.activate(target); // also stamps last_played
          if (r.restarting) await this.waitForWorld(target);
        }
      }
    } catch (err) {
      if ((err as { status?: number }).status === 404) this.legacyMode = true;
      console.warn('[menu] worlds api unavailable — entering world directly:', err);
    }
    if (this._inGame && target && target !== 'legacy') {
      reloadInto(`world:${target}`);
      return;
    }
    this.close();
    // Open the map on the player, not the whole world: home on a new game,
    // wherever they stand on continue. The survey is one breadcrumb-click away.
    await this.ctx.sm.goto('overworld', { focusPlayer: true });
    this._inGame = true;
    // Capture world template + freshness BEFORE maybePlayIntro clears markers,
    // so fresh Tutoria/Tutrix/custom worlds initialize the tutorial cleanly even
    // if the chronicle is skipped or empty.
    let tutorialOf: string | null = null;
    let activeWorldId: string | null = null;
    let forged = false;
    let shipped = false;
    try {
      forged = !!target && localStorage.getItem(`sovereign:fresh:${target}`) === '1';
    } catch {
      /* storage unavailable */
    }
    try {
      const active = await this.ctx.worlds.active();
      activeWorldId = active.world_id ?? null;
      if (!target || active.world_id === target) {
        tutorialOf = active.tutorial_of ?? null;
        shipped = !!target && active.world_id === target && !!active.intro_pending;
      }
    } catch {
      /* no word from the realm */
    }
    const isFresh = forged || shipped;
    // A freshly-forged world greets its lord with the chronicle, once. The
    // world stays "not ready" for its duration so entry beats (the page's
    // hello, an accost) cannot photobomb a spotlight slide.
    const played = await this.maybePlayIntro(target, { forged, shipped });
    // The chronicle is over: the world is live from here. This MUST be set
    // before enterHome — gotoNav reads `ready` and silently no-ops without it,
    // so raising the flag afterwards left the lord standing on the overworld
    // instead of waking inside his own keep.
    window.__sovereign.ready = true;
    void this.noteDamage();
    // A span outlives the client (plans/the-span.md §5): a reload, a crash or
    // a loaded save reopens the book on its Turning, its wake or its unread
    // Chronicle — never a half-stepped span left stranded.
    void this.ctx.ui.span.resume();
    // ...and then he opens his eyes INSIDE his own keep. Only on a fresh
    // world: continuing a save still lands on the map where you left off,
    // which is the behaviour the line above was written for.
    // A succession (Epic A) reloads the client for the new lord: he opens his
    // eyes where HE stands, not on the map where the old lord left it.
    let succeeded = false;
    try {
      succeeded = sessionStorage.getItem(ENTER_HOME_KEY) === '1';
      sessionStorage.removeItem(ENTER_HOME_KEY);
    } catch {
      /* storage blocked: land on the map as a continued save does */
    }
    if (played || succeeded) await this.enterHome();
    let playerName = this.ctx.ui.hud.playerName;
    let seatName = this.ctx.ui.hud.seatName;
    if (!playerName || !seatName) {
      try {
        const hud = await this.ctx.api.playerHud();
        playerName ??= hud.player?.name ?? null;
        seatName ??= hud.home?.name ?? null;
      } catch {
        /* fallback copy stands */
      }
    }
    this.ctx.ui.tutorial.controller.onWorldEntered({
      worldId: target || activeWorldId || 'legacy',
      isFresh,
      tutorialOf,
      playerName,
      seatName,
    });
    this.ctx.ui.syncWitchStatus(true);
    if (this.ctx.ui.tutorial.controller.snapshot.contextFlags.isVampire) {
      this.ctx.ui.tutorial.controller.triggerContextual('first_vampire');
    } else if (this.ctx.sm.current === 'settlement') {
      this.ctx.ui.tutorial.controller.triggerContextual('first_settlement');
    }
  }

  /**
   * A world the boot scan found damaged gets a standing notice in the corner on
   * entry — a toast that waits, dismissable, never a gate: the player may go on
   * playing (places may look wrong, the game may crash), and the start screen
   * already told them once. Never throws: a failed health call says nothing.
   */
  private async noteDamage(): Promise<void> {
    try {
      const notice = damageNotice(await this.ctx.api.health());
      if (notice) this.ctx.ui.pushPrompt(notice.text, [], 'world-damaged');
    } catch (err) {
      console.warn('[menu] damage notice skipped:', err);
    }
  }

  /**
   * Land the camera wherever the backend says the lord actually stands.
   * On a new game that is now his own solar (main's boot doctor seats him
   * there), so the game opens indoors instead of on the grass of his bailey —
   * which is also the difference between his page being able to walk up to him
   * and not, since a walk-in refuses to deliver on the fort grounds.
   */
  private async enterHome(): Promise<void> {
    // The chronicle may have ended on a soul's room — a peek, never a live
    // visit — and the world must not stay there, whatever happens below. The
    // veil comes down now; the map is asked in the SAME tick as the goto that
    // takes him home, so that goto overtakes it before it builds
    // (SceneManager.goto) and his is the one switch that lands. With nowhere
    // else to go, the map stands.
    let leave = this.introLeftScene;
    this.introLeftScene = false;
    if (leave) void this.ctx.ui.fadeOut(180);
    const leaveChronicle = (): void => {
      if (!leave) return;
      leave = false;
      void this.ctx.sm.goto('overworld', { focusPlayer: true });
    };
    try {
      // An heir who wakes ON THE ROAD (Epic A: riding home to his seat) stays
      // on the map with the journey bar, not in the grounds he rode out of.
      try {
        const t = await this.ctx.api.travelStatus();
        if (t.journey) {
          leaveChronicle();
          window.dispatchEvent(new CustomEvent('sovereign:journey'));
          return;
        }
      } catch {
        /* no travel status: land him where the HUD says he stands */
      }
      const hud = await this.ctx.api.playerHud();
      leaveChronicle();
      gotoNav(hud.location?.nav, { focusPlayer: true });
    } catch (err) {
      leaveChronicle();
      console.warn('[menu] indoor start skipped:', err);
    }
  }

  /** Play the new-game chronicle if this world was just forged (a per-world
   *  localStorage flag set by GenerationScreen, survives the reload path), or
   *  if it was shipped ready-made with an intro_pending marker (make_dist).
   *  Never in webdriver/probe runs — it would block the world-ready screenshot. */
  private async maybePlayIntro(
    worldId: string,
    fresh?: { forged: boolean; shipped: boolean },
  ): Promise<boolean> {
    try {
      if (!worldId || navigator.webdriver) return false;
      const key = `sovereign:fresh:${worldId}`;
      const forged = fresh ? fresh.forged : localStorage.getItem(key) === '1';
      let shipped = fresh ? fresh.shipped : false;
      if (!fresh && !forged) {
        try {
          const active = await this.ctx.worlds.active();
          shipped = active.world_id === worldId && !!active.intro_pending;
        } catch {
          /* no word from the realm: no chronicle */
        }
      }
      if (!forged && !shipped) return false;
      localStorage.removeItem(key);
      if (shipped) await this.ctx.worlds.introSeen().catch(() => undefined);
      this.introLeftScene = await IntroSlideshow.play(this.ctx.api);
      return true;
    } catch (err) {
      console.warn('[menu] intro skipped:', err);
      return false;
    }
  }

  /** Poll health then the active-world pointer while serve.py relaunches uvicorn. */
  private async waitForWorld(target: string): Promise<void> {
    this.ctx.ui.setVeilStatus('The realm stirs — the world is changing hands…');
    const deadline = Date.now() + 90_000;
    while (Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 1500));
      try {
        if (!(await this.ctx.api.available())) continue;
        const active = await this.ctx.worlds.active();
        // The pointer names the target from the moment of the switch, while
        // the OLD process may still be answering (it waits for running jobs
        // before it restarts): wait for the process that actually opened it.
        const opened = active.open_world_id !== undefined ? active.open_world_id : active.world_id;
        if (active.world_id === target && opened === target) {
          this.ctx.ui.setVeilStatus(null);
          return;
        }
      } catch {
        /* backend mid-restart — keep polling */
      }
    }
    throw new Error('The realm did not answer after the world switch (90s).');
  }

  openPause(): void {
    if (!this._inGame || this._screen !== null) return;
    this.show('pause');
  }

  resume(): void {
    if (this._inGame) this.close();
  }

  /** Leaving a loaded world always reloads the page — worldStore and friends
   *  cache world-shaped state with no invalidation path. */
  exitToMenu(): void {
    reloadInto('menu');
  }

  /**
   * SHUT THE SERVER DOWN, THEN THE WINDOW. Quit used to be a sentence and a
   * Return button, so the only way out was to kill the processes — and a
   * force-kill on Windows runs no atexit, which leaves Kuzu open and the whole
   * session stranded in world.kuzu.wal. The backend has to fold that in before
   * anything closes, so the window waits on the request.
   */
  private _quitting = false;

  async quit(): Promise<void> {
    if (this._quitting) return;
    this._quitting = true;
    this.show('quit');
    try {
      await this.ctx.worlds.quit();
    } catch {
      /* WorldsAPI.quit already swallows; belt and braces */
    }
    this.markQuitDone();
    // An app/kiosk window (and Electron) closes on request. A plain tab the
    // user opened themselves will refuse — window.close() is only allowed on
    // script-opened windows — so the screen behind this says what to do.
    window.close();
  }

  private markQuitDone(): void {
    const sub = this.root.querySelector('.mm-quit-sub');
    if (sub) {
      sub.textContent =
        'The chronicle is closed and the realm has stopped. ' +
        'You may close this window.';
    }
  }

  private mountQuit(): void {
    const wrap = el('div', 'mm-home');
    wrap.append(
      el('div', 'mm-title', 'Fare Thee Well'),
      el('div', 'mm-rule'),
      el('div', 'mm-sub mm-quit-sub', 'Closing the chronicle…'),
    );
    this.root.append(wrap);
  }

  private stepBack(): void {
    switch (this._screen) {
      case 'pause':
        this.resume();
        break;
      case 'start':
        break; // nowhere up from the title
      default:
        this.show(this._inGame ? 'pause' : 'start');
    }
  }

  private onKeyDown(e: KeyboardEvent): void {
    if (this._screen !== null) {
      // An open popover in the wizard book (.bk-pop) takes the first Escape:
      // let it through to the book, which closes it. The next one backs out.
      if (e.key === 'Escape' && this.root.querySelector('.bk-pop:not([hidden])')) return;
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopImmediatePropagation();
        this.stepBack();
      }
      // Other keys pass: wizard inputs need typing. The world stays deaf via
      // the pointer shield, the focus trap, and the body.menu-open guards.
      return;
    }
    if (e.key === 'Escape' && this._inGame && !hasOpenTransientUI()) {
      e.preventDefault();
      e.stopImmediatePropagation();
      this.openPause();
    }
  }
}

/** Close the topmost open transient modal panel (shops, services, market board). */
export function closeTopTransientUI(): boolean {
  return closeTopModal();
}

/**
 * Is any transient in-world UI open? Esc must keep meaning "close that"
 * before it means "pause". DOM checks, not component APIs, so future panels
 * only need their class added here. Uses querySelectorAll so multiple
 * `.trip-planner` modals (Trade, Services, Rooms, Dice, Market Board, etc.)
 * are all checked rather than only the first one in DOM order.
 */
function hasOpenTransientUI(): boolean {
  const vis = (sel: string): boolean =>
    Array.from(document.querySelectorAll<HTMLElement>(sel)).some(
      (n) => n.style.display !== 'none' && !n.hidden,
    );
  // NOT '.dialogue-panel'. A conversation is not a transient panel you dismiss
  // — it is a thing you take your leave of, and Esc was ending it outright: one
  // keystroke closed the talk, wrote the memory and settled the Reckoning, with
  // no confirmation and no way back. Listing it here also SUPPRESSED the pause
  // menu while talking, so Esc meant something different mid-conversation than
  // it does anywhere else in the game. Now Esc means pause everywhere, the
  // parley waits underneath, and leaving is Backspace or "Take Leave".
  //
  // The ARMED INTENT is still a layer, though, and it sits above the pause
  // menu: Esc lowers the raised matter first, and only pauses once nothing is
  // armed. This handler runs on the capture phase and stops propagation when it
  // pauses, so the peel has to be declared here rather than left to the panel.
  // A MINIMIZED talk is a layer too — Esc lifts it back open rather than
  // pausing over the top of a conversation the player only set aside.
  //
  // The folio's SEND-TIME CONFIRM (Escape = "Just words") and its open DRAWER
  // (Escape folds it, cancelling an "Arm it and send" flow) are layers too:
  // without them here this capture handler paused the game over the question.
  // Only while the keyboard is IN the panel, though — the panel's own keydown
  // handlers do the peeling, and with focus out in the world nothing would.
  const onMapOverlay = document.body.classList.contains('map-overlay-open');
  const inFolio = !onMapOverlay && !!document.activeElement?.closest?.('.dialogue-panel');
  return (
    // The INTRO's slides (IntroSlideshow) take Escape as "skip the rest" from their own capture
    // listener - registered AFTER this one, so without this line Esc paused over the intro and
    // its Skip never ran (found by the look bench's --intro mode, 11-22).
    vis('.intro-layer') ||
    vis('.tut-codex-veil') ||
    vis('.tut-ctx-card') ||
    vis('.tut-welcome-veil') ||
    (inFolio && (vis('.dlg-confirm') || vis('.dlg-drawer'))) ||
    (!onMapOverlay && vis('.dlg-intent')) ||
    (!onMapOverlay && vis('.parley-chip')) ||
    vis('.ctx-menu') ||
    vis('.radial-menu') ||
    vis('.wait-pop') ||
    // The sally port's card (ui/sally.ts): Escape answers it "no" from its own listener.
    vis('.sally-pop') ||
    (!onMapOverlay && vis('.wardrobe-panel')) ||
    // A chamber's search (cases C6b, ui/SearchPanel) closes itself on Esc.
    (!onMapOverlay && vis('.srch-panel')) ||
    vis('.trip-planner, .shop-panel, .trade-panel, .town-service, .room-booking, .dice-panel, .market-board-panel') ||
    // The Letters window (realm statecraft 1.6) closes itself on Esc.
    vis('.letter-panel') ||
    // The Span's book closes itself on Esc while it is the Intent or the
    // Chronicle; during the Turning it is NOT listed, so Esc pauses (and
    // the pause holds the days).
    vis('.sb-closable') ||
    // The folio windows of realm statecraft 2.3 (Realms & Rulers, the
    // Council, the Prisoners) close themselves on Esc, topmost first.
    vis('.rulers-panel') ||
    vis('.council-panel') ||
    vis('.prisoners-panel') ||
    // The Military book is a folio window too (2026-10-20 uplift).
    vis('.military-panel') ||
    // And the Deeds window (bug inbox 2026-10-20).
    vis('.deeds-panel') ||
    // The county map's PLACE CARD: PlaceCard.ts closes itself on Esc, but its
    // listener sits on `document` and this one on `window` — this fires first,
    // so without the card listed here Esc paused the game and left it standing.
    vis('.place-card') ||
    // A town's directory (TownDirectory.ts) closes itself on Esc, from a
    // document listener this window one runs before.
    (!onMapOverlay && vis('.town-dir')) ||
    vis('.hud-panel') ||
    vis('.char-card-veil')
  );
}
