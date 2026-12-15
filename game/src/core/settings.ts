/**
 * Player preferences, persisted across sessions in localStorage under
 * `sovereign:settings`. A module singleton (pattern: worldStore) — read
 * `settings.current` anywhere; write only through `saveSettings` so the
 * merge, the persist, and the side effects stay in one place.
 */

const STORAGE_KEY = 'sovereign:settings';

export type DialogueModelId = '26b' | 'e4b' | 'custom';

export interface GameSettings {
  /** Screen-edge camera scrolling. OFF by default — matches today's rig. */
  edgePan: boolean;
  /** Whole-UI zoom, 0.8–2.0. Applied to #ui (and #menu once it exists). */
  uiScale: number;
  /** Master volume, 0–1. A placeholder — no audio system yet. */
  volume: number;
  /** Reveal the hidden d100 challenge rolls in the dialogue log. OFF = diegetic. */
  showRolls: boolean;
  /** The editor: drunk, sleepless, starving or frayed, the lord's typed words
   *  are rewritten before anyone hears them. ON by default; OFF spares the
   *  words only — the bars, the dice and the cards still run. Backend-applied. */
  editorEnabled: boolean;
  /** Automatically slip on your winter coat when stepping outside into cold
   *  weather and shed it indoors. ON by default. Backend-applied. */
  autoWinterCoat: boolean;
  /** DEV: clicking a character reveals the full unmasked graph record. OFF by default. */
  debugDossier: boolean;
  /** LLM performance mode. 'auto' picks by VRAM; others force a tier. Backend-applied.
   *  NOTE: this relaunches llama-server (30-90s of no dialogue). It is the MODEL's
   *  tier, not the renderer's — never overload it with graphics settings. */
  perfMode: 'auto' | 'ultra' | 'performance' | 'mid16' | 'balanced' | 'low' | 'lowvram' | 'cpu';
  /** Dialogue model choice ('26b' Full, 'e4b' Fast, or 'custom' local GGUF). Backend-applied. */
  dialogueModel: DialogueModelId;

  // --- graphics (the atmosphere epic) --------------------------------------
  /** Renderer quality tier. 'auto' resolves once from free VRAM at boot. */
  graphics: 'auto' | 'low' | 'medium' | 'high';
  /** Scales the house exposure, 0.6–1.6. The way out of a night too dark to play. */
  brightness: number;
  /** Cascaded shadows outdoors. The most expensive single thing here. */
  shadows: boolean;
  /** Rain, snow and overcast. */
  weather: boolean;
  /** Chimney smoke, hearth embers, dust in light shafts, wind in the trees. */
  ambientEffects: boolean;
  /** Let the world clock drive sun angle, colour, fog and the ambient floor. */
  dayNight: boolean;
  /** DEFAULT for the conversation camera. The in-game key toggles the session. */
  cinematicCamera: boolean;
  /** Speech bubbles wait for a click instead of advancing on a read timer. */
  clickToContinue: boolean;
  /**
   * The corner readout — engine, tier, fps, draw calls, triangles, VRAM.
   *
   * OFF by default. It is a developer instrument that was showing to
   * everybody, permanently, in the top-right corner of the world: "can you
   * also put the performance menu as an option in the options menu? I'd like
   * to have it off most of the time." F3 still toggles it in play, and doing
   * so writes the choice back here.
   */
  perfHud: boolean;
  /**
   * THE 3D PEOPLE (people-look P4): a met soul whose body the server has baked
   * is drawn as a carved, painted wooden figure instead of the hooded ghost.
   * Off: everyone is a ghost, exactly as before (render/people/host.ts; the
   * URL's ?people=0|1 overrides this for a session).
   */
  people3d: boolean;
  /**
   * Indoors, how the walls of the storey on show stand (cutaway v2, P6; the
   * `U` key and the wall chip): 'up' every wall whole, 'cutaway' the section
   * that opens the walls between the eye and the room, 'down' every wall at
   * its sill. A conversation's cinematic shots use the cutaway whatever this
   * says, and never write it back.
   */
  wallMode: WallMode;
  /** Show first-time contextual tutorial guide cards when entering a system. */
  tutorialTips: boolean;
}

export type WallMode = 'up' | 'cutaway' | 'down';

const DEFAULTS: GameSettings = {
  edgePan: false,
  uiScale: 1,
  volume: 0.8,
  showRolls: false,
  editorEnabled: true,
  autoWinterCoat: true,
  debugDossier: false,
  perfMode: 'auto',
  dialogueModel: '26b',
  graphics: 'auto',
  brightness: 1,
  shadows: true,
  weather: true,
  ambientEffects: true,
  dayNight: true,
  // Off by default in the distributable (user 11-22); on in dev. A setting a
  // player has already saved keeps its value either way.
  cinematicCamera: import.meta.env.VITE_SOVEREIGN_DIST !== '1',
  clickToContinue: false,
  perfHud: false,
  people3d: true,
  wallMode: 'cutaway',
  tutorialTips: true,
};

const clamp = (v: number, lo: number, hi: number): number =>
  Math.min(hi, Math.max(lo, v));

/**
 * The scale a screen this size probably wants, for a FIRST RUN only.
 *
 * Measured against 1920x1080 as "100%", and capped well below the 2.0 ceiling:
 * this is an opening offer the player can raise, not a verdict. Rounded to the
 * 0.1 the settings stepper moves in, so the first nudge lands somewhere tidy.
 */
const suggestUiScale = (): number => {
  if (typeof window === 'undefined') return DEFAULTS.uiScale;
  const w = window.innerWidth, h = window.innerHeight;
  if (!w || !h) return DEFAULTS.uiScale;
  return clamp(Math.round(Math.min(w / 1920, h / 1080) * 10) / 10, 1, 1.6);
};

/** The live settings. Boot without loadSettings() just means defaults. */
export const settings: { current: GameSettings } = { current: { ...DEFAULTS } };

/**
 * Read the saved settings (clamping numeric ranges; any parse trouble
 * falls back to defaults), install them as current, and apply their side
 * effects. Call once at boot.
 */
export function loadSettings(): GameSettings {
  let loaded = { ...DEFAULTS };
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<GameSettings>;
      loaded = sanitize({ ...DEFAULTS, ...parsed });
      // A saved file that predates uiScale being a real choice still deserves
      // the suggestion; one that names it does not.
      if (!Number.isFinite(parsed.uiScale)) loaded.uiScale = suggestUiScale();
    } else {
      // FIRST RUN ONLY. A 5K screen opening at 100% reads as a UI built for
      // somebody else's monitor, and the player has no reason to suspect a
      // setting exists. Note this is deliberately NOT in the catch below: a
      // storage read that FAILED is not a fresh install, and guessing at the
      // scale there would silently overwrite a choice we simply could not read.
      loaded.uiScale = suggestUiScale();
    }
  } catch {
    /* corrupt JSON / storage denied — the defaults stand */
  }
  settings.current = loaded;
  applySideEffects(loaded);
  // The cap above is a function of the window, so it has to be recomputed when
  // the window changes -- dragging a game onto a second monitor, or out of
  // fullscreen, otherwise leaves the UI at the old screen's ceiling.
  try {
    window.addEventListener('resize', () => applySideEffects(settings.current));
  } catch {
    /* headless — nothing to resize */
  }
  return loaded;
}

/** Merge a patch into the current settings, persist, re-apply side effects. */
export function saveSettings(patch: Partial<GameSettings>): void {
  settings.current = sanitize({ ...settings.current, ...patch });
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(settings.current));
  } catch {
    /* storage full / denied — the in-memory settings still apply */
  }
  applySideEffects(settings.current);
  // Broadcast so live listeners (e.g. the debug idle monitor) can react to a
  // toggle without polling. Best-effort — no DOM in tests is fine.
  try {
    window.dispatchEvent(new CustomEvent('sovereign:settings', { detail: settings.current }));
  } catch {
    /* no window (headless) — nothing to notify */
  }
}

function sanitize(s: GameSettings): GameSettings {
  return {
    edgePan: !!s.edgePan,
    uiScale: clamp(Number.isFinite(s.uiScale) ? s.uiScale : DEFAULTS.uiScale, 0.8, 2.0),
    volume: clamp(Number.isFinite(s.volume) ? s.volume : DEFAULTS.volume, 0, 1),
    showRolls: !!s.showRolls,
    editorEnabled: s.editorEnabled !== false,
    autoWinterCoat: s.autoWinterCoat !== false,
    debugDossier: !!s.debugDossier,
    perfMode: (['auto', 'ultra', 'performance', 'mid16', 'balanced', 'low', 'lowvram', 'cpu'] as const).includes(s.perfMode)
      ? s.perfMode
      : DEFAULTS.perfMode,
    // A stored 'qwen9b' (Fast 10-31..11-10, then trial) maps to Fast 'e4b', never the slow 26B.
    dialogueModel:
      (s.dialogueModel as string) === 'qwen9b'
        ? 'e4b'
        : (['26b', 'e4b', 'custom'] as const).includes(s.dialogueModel)
          ? s.dialogueModel
          : DEFAULTS.dialogueModel,
    // Every key MUST appear here. This function REBUILDS the object rather
    // than spreading it, so an omitted key is destroyed twice over: dropped
    // on load, and dropped inside saveSettings on the very call that set it,
    // before it ever reaches localStorage. The bug then presents as "my
    // setting doesn't stick" with no type error anywhere.
    graphics: (['auto', 'low', 'medium', 'high'] as const).includes(s.graphics)
      ? s.graphics
      : DEFAULTS.graphics,
    brightness: clamp(
      Number.isFinite(s.brightness) ? s.brightness : DEFAULTS.brightness, 0.6, 1.6,
    ),
    shadows: !!s.shadows,
    weather: !!s.weather,
    ambientEffects: !!s.ambientEffects,
    dayNight: !!s.dayNight,
    cinematicCamera: !!s.cinematicCamera,
    clickToContinue: !!s.clickToContinue,
    perfHud: !!s.perfHud,
    // (a key absent from an older save reads as the default, ON)
    people3d: s.people3d !== false,
    wallMode: (['up', 'cutaway', 'down'] as const).includes(s.wallMode) ? s.wallMode : DEFAULTS.wallMode,
    tutorialTips: s.tutorialTips !== false,
  };
}

/** Push settings into the world: uiScale zooms the DOM layers (Chromium-only
 *  app, so `zoom` is fine). edgePan is read live by the CameraRig; volume
 *  waits for an audio system. */
/**
 * The narrowest the HUD bar can be drawn before it starts running off the
 * screen. MEASURED, not guessed: at 100% its three groups come to 187 + 756 +
 * 285 px, and gaps and padding take the rest of 1280.
 */
const MIN_UI_WIDTH = 1280;

/**
 * The scale actually applied, which is not always the scale asked for.
 *
 * A zoom the screen cannot show is not a preference, it is a broken HUD: at
 * 130% on a 1280-wide display the End Turn button sat 118px past the right
 * edge, unreachable, and that shipped. Raising the ceiling to 200% would have
 * made it the common case rather than the corner.
 *
 * So the setting keeps whatever the player chose -- it is theirs, and it comes
 * back the moment they plug in a bigger monitor -- while what reaches the DOM
 * is bounded by the glass. SettingsScreen says so out loud when the two differ;
 * a + button that silently does nothing is its own kind of bug.
 */
export function effectiveUiScale(want: number = settings.current.uiScale): number {
  if (typeof window === 'undefined' || !window.innerWidth) return want;
  return Math.max(0.8, Math.min(want, window.innerWidth / MIN_UI_WIDTH));
}

/**
 * Layers that live on document.body rather than inside #ui or #menu, and so
 * would never be zoomed at all.
 *
 * The intro chronicle is the one that made this necessary: it sizes its
 * parchment in PIXELS, so at 200% every other surface doubled around it and the
 * chronicle stayed exactly as it was -- a small card of unreadable text in the
 * middle of a scaled-up world. A layer sized in vh (the portrait lightbox, the
 * character-creator panes) does not have this problem and is not registered:
 * it already tracks the screen on its own.
 */
const zoomedLayers = new Set<HTMLElement>();

function applyZoomTo(el: HTMLElement, zoom: string): void {
  el.style.zoom = zoom;
  // CSS cannot see `zoom`, and a px length written inside a zoomed box is in
  // that box's units -- so a rule wanting a constant PHYSICAL size has to
  // divide the scale back out itself. Same for vh/vw, which Chromium does not
  // scale to a zoomed box at all. This property is the only handle CSS gets;
  // see the --vh/--vw note at the top of theme.css.
  el.style.setProperty('--ui-scale', zoom);
}

/** Scale a body-mounted layer with the rest of the UI, and keep it in step. */
export function registerZoomedLayer(el: HTMLElement): void {
  zoomedLayers.add(el);
  applyZoomTo(el, String(effectiveUiScale()));
}

/** Stop tracking a layer that has been torn down. */
export function unregisterZoomedLayer(el: HTMLElement): void {
  zoomedLayers.delete(el);
}

function applySideEffects(s: GameSettings): void {
  const zoom = String(effectiveUiScale(s.uiScale));
  for (const id of ['ui', 'menu']) { // #menu arrives in a later stage
    const el = document.getElementById(id);
    if (el) applyZoomTo(el, zoom);
  }
  for (const el of zoomedLayers) applyZoomTo(el, zoom);
}

/**
 * Re-apply the current settings to the DOM.
 *
 * Needed because boot orders these the wrong way round: loadSettings() runs
 * before MenuManager exists, so #menu is not there to be zoomed and the main
 * menu rendered at 100% until the player happened to save some other setting.
 * Invisible at 1.0, glaring at 2.0.
 */
export function reapplySettings(): void {
  applySideEffects(settings.current);
}
