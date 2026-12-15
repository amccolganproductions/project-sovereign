import './style/folio.css';
import './style/theme.css';
import './style/fight.css';
import './style/menu.css';
import './style/wizard-book.css';
import './style/span-book.css';
import './style/bug-report.css';
import './style/tutorial.css';
import { createEngine } from './core/EngineFactory';
import { SceneManager } from './core/SceneManager';
import { PerfHUD } from './core/PerfHUD';
import { installDebugAPI, registerTutorialDebug } from './core/DebugAPI';
import type { TutorialActionKind } from './core/tutorial';
import type { CodexOpenOptions } from './ui/tutorial/TutorialMount';
import { loadSettings, reapplySettings, registerZoomedLayer } from './core/settings';
import { UIOverlay } from './ui/UIOverlay';
import { installTextMenu } from './ui/textMenu';
import { installNoWritingAssist } from './core/noWritingAssist';
import { MenuManager, resolveBootRoute } from './ui/menu/MenuManager';
import { BackendAPI } from './net/BackendAPI';
import { WorldsAPI } from './net/WorldsAPI';
import { OverworldTier } from './tiers/OverworldTier';
import { CountyTier } from './tiers/CountyTier';
import { SettlementTier } from './tiers/SettlementTier';
import { InteriorTier } from './tiers/InteriorTier';
import { RoadTier } from './tiers/RoadTier';
import { installTooltips } from './ui/tooltips';
import { BugReporter } from './ui/BugReport';
import { clearTextureCache, prewarmSessionTextures } from './render/texPrewarm';

async function boot(): Promise<void> {
  // FIRST: its console/fetch recorders must see boot itself, and its F8 /
  // Escape listener must be registered before MenuManager's (see BugReport.ts).
  const bugs = new BugReporter();
  loadSettings(); // before any CameraRig reads the edge-pan fallback
  const canvas = document.getElementById('renderCanvas') as HTMLCanvasElement;
  // The browser context menu never shows — anywhere. Right-click is a game
  // gesture (camera drag, tier menus), and text fields get the game's own
  // Cut/Copy/Paste parchment instead of the browser's (see textMenu.ts).
  installTextMenu(document.body);
  // Edge's Copilot / Editor and other writing assistants stay out of every text field.
  installNoWritingAssist();
  const { engine, kind } = await createEngine(canvas);
  // Hydrate static procedural textures from IndexedDB (or paint off-thread)
  // while the start menu / initial backend requests run.
  prewarmSessionTextures();

  const ui = new UIOverlay();
  // Our own hover text, in place of the browser's -- the native one is drawn
  // outside the page and never saw the UI scale.
  installTooltips();
  const api = new BackendAPI();
  const worlds = new WorldsAPI();
  const perf = new PerfHUD(kind, ui.root);
  const sm = new SceneManager({ engine, ui, api }, perf);

  sm.register(new OverworldTier());
  sm.register(new CountyTier());
  sm.register(new SettlementTier());
  sm.register(new InteriorTier());
  sm.register(new RoadTier());

  const menu = new MenuManager({ ui, sm, api, worlds });
  // MenuManager builds #menu, which did not exist when loadSettings ran
  // above -- so the menu layer missed the UI scale and rendered at 100%
  // until some later saveSettings() happened to re-apply it.
  reapplySettings();
  const tut = ui.tutorial;
  registerTutorialDebug({
    snapshot: () => tut.controller.snapshot,
    startTour: (chapterId?: string) => tut.controller.startTour(chapterId),
    endTour: (showCompass?: boolean) => tut.controller.endTour(showCompass),
    skipStep: () => tut.controller.skipCurrentStep(),
    acceptWelcome: (choice: 'tour' | 'tips_only' | 'silent') => tut.controller.acceptWelcome(choice),
    openCodex: (opts?: CodexOpenOptions) => tut.codex.open(opts),
    closeCodex: () => tut.codex.close(),
    triggerContextual: (guideId: string) => tut.controller.triggerContextual(guideId),
    dismissContextual: (muteAll?: boolean) => tut.controller.dismissContextual(muteAll),
    resetTips: () => tut.controller.resetAllTips(),
    notifyAction: (kind: TutorialActionKind, detail?: Record<string, unknown>) =>
      tut.controller.notifyAction(kind, detail),
  });
  installDebugAPI(sm, perf, ui, menu, api);
  (window as unknown as { __sovereignTexCache?: { clear: () => Promise<void> } }).__sovereignTexCache = {
    clear: clearTextureCache,
  };
  Object.assign(window.__sovereign, { clearTextureCache });
  bugs.attach({ sm, ui, worlds, base: api.base, engine: kind });
  ui.connectTick(api);
  sm.start(); // render loop runs under the menu; the veil covers the canvas

  // ready flips inside enterWorld() — "a world is on screen", same meaning
  // the probes have always waited on.
  const route = resolveBootRoute();
  if (route.kind === 'world') await menu.enterWorld(route.worldId);
  else await menu.showStart();
  console.info('[sovereign] booted — try __sovereign.help() in the console');

  // Babylon Inspector (dev only): Ctrl+I. Lazy-loaded so it never ships.
  if (import.meta.env.DEV) {
    addEventListener('keydown', async (e) => {
      if (e.ctrlKey && e.key.toLowerCase() === 'i') {
        e.preventDefault();
        const scene = sm.scene;
        if (!scene) return;
        await import('@babylonjs/inspector');
        if (scene.debugLayer.isVisible()) {
          void scene.debugLayer.hide();
        } else {
          await scene.debugLayer.show({ embedMode: true });
        }
      }
    });
  }
}

boot().catch((err: unknown) => {
  console.error('[sovereign] boot failed:', err);
  const pre = document.createElement('pre');
  pre.className = 'boot-error';
  pre.textContent = `Project Sovereign failed to start\n\n${
    err instanceof Error ? (err.stack ?? err.message) : String(err)
  }`;
  document.body.appendChild(pre);
  // It sits on <body>, outside #ui: it takes the UI scale itself (bug inbox
  // 10-21 scaling sweep). A failure here must not hide the error.
  try { registerZoomedLayer(pre); } catch { /* the unscaled text still reads */ }
});
