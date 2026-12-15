import { Scene, SceneInstrumentation } from '@babylonjs/core';
import { settings, saveSettings } from './settings';
import { estimateEngineVramMB } from './vram';

export interface PerfStats {
  engine: string;
  tier: string;
  fps: number;
  drawCalls: number;
  triangles: number;
  activeMeshes: number;
  totalMeshes: number;
  textures: number;
  textureVramMB: number;
  /** EVERY GPU texture the engine holds, including the ones scene.textures
   *  cannot see: shadow maps, MSAA and post-process targets, depth buffers. */
  gpuVramMB: number;
  jsHeapMB: number | null;
}

/** Frugality budget — the doctrine's hard gate, surfaced in red when broken.
 *  The whole client peaks at about 1 GB of VRAM in any tier (the user's
 *  call, 2026-09-23, with the settlement look overhaul): textures, render
 *  targets, geometry and overhead together, so the GPU tally is the one that
 *  answers to it and the texture tally can never be allowed past it either. */
const BUDGET = {
  drawCalls: 400,
  textureVramMB: 1024,
  gpuVramMB: 1024,
};

/**
 * Tiny DOM perf readout (toggle: F3). Doubles as the data source for
 * `__sovereign.stats()`, which the Playwright harness asserts against.
 */
export class PerfHUD {
  private readonly el: HTMLElement;
  private instrumentation: SceneInstrumentation | null = null;
  private scene: Scene | null = null;
  private tierName = '—';
  private lastUpdate = 0;
  private visible = false;
  private lastMark = 0;
  private frameDeltas: number[] = [];

  constructor(
    private readonly engineKind: string,
    parent: HTMLElement,
  ) {
    this.el = document.createElement('div');
    this.el.className = 'perf-hud';
    parent.appendChild(this.el);
    // OFF unless the player asked for it. This used to default to `true` and
    // sat in the top-right corner of every screenshot ever taken of the game.
    this.setVisible(settings.current.perfHud);
    addEventListener('keydown', (e) => {
      if (e.key === 'F3') {
        e.preventDefault();
        // F3 remains the quick way, and it PERSISTS — a readout you turned on
        // to look at something should still be there after a reload, and one
        // you turned off should stay gone.
        this.setVisible(!this.visible);
        saveSettings({ perfHud: this.visible });
      }
    });
    // The settings screen writes the flag; the HUD follows it.
    addEventListener('sovereign:settings', () => {
      this.setVisible(settings.current.perfHud);
    });
  }

  setVisible(on: boolean): void {
    this.visible = on;
    this.el.style.display = on ? '' : 'none';
  }

  /** Point the HUD at the (new) active scene after a tier switch. */
  watch(scene: Scene, tierName: string): void {
    this.instrumentation?.dispose();
    this.instrumentation = new SceneInstrumentation(scene);
    this.scene = scene;
    this.tierName = tierName;
  }

  /**
   * Called by the render loop after each ACTUAL scene.render(). Babylon's
   * engine.getFps() measures the rAF loop (60+), which would hide a broken
   * 30 FPS cap — so we measure rendered frames ourselves.
   */
  markFrame(): void {
    const now = performance.now();
    if (this.lastMark > 0) {
      const dt = now - this.lastMark;
      if (dt < 1000) {
        this.frameDeltas.push(dt);
        if (this.frameDeltas.length > 30) this.frameDeltas.shift();
      } else {
        this.frameDeltas.length = 0; // tier transition gap — restart the window
      }
    }
    this.lastMark = now;
  }

  private measuredFps(): number {
    if (this.frameDeltas.length === 0) return 0;
    const avg = this.frameDeltas.reduce((a, b) => a + b, 0) / this.frameDeltas.length;
    return Math.round(1000 / avg);
  }

  sample(): PerfStats {
    const scene = this.scene;
    let textureVram = 0;
    if (scene) {
      for (const tex of scene.textures) {
        const size = tex.getSize();
        // RGBA + ~1/3 for mips — an estimate, good enough to police the budget.
        textureVram += size.width * size.height * 4 * 1.33;
      }
    }
    const heap = (performance as unknown as { memory?: { usedJSHeapSize: number } }).memory;
    return {
      engine: this.engineKind,
      tier: this.tierName,
      fps: this.measuredFps(),
      drawCalls: this.instrumentation?.drawCallsCounter.current ?? 0,
      triangles: scene ? Math.round(scene.getActiveIndices() / 3) : 0,
      activeMeshes: scene ? scene.getActiveMeshes().length : 0,
      totalMeshes: scene ? scene.meshes.length : 0,
      textures: scene ? scene.textures.length : 0,
      textureVramMB: Math.round(textureVram / (1024 * 1024)),
      gpuVramMB: Math.round(estimateEngineVramMB(scene?.getEngine())),
      jsHeapMB: heap ? Math.round(heap.usedJSHeapSize / (1024 * 1024)) : null,
    };
  }

  /** Called from the render loop; refreshes the DOM twice a second. */
  tick(): void {
    if (!this.visible) return;
    const now = performance.now();
    if (now - this.lastUpdate < 500) return;
    this.lastUpdate = now;
    const s = this.sample();
    const over = (bad: boolean) => (bad ? ' class="over"' : '');
    this.el.innerHTML =
      `<div><span class="k">engine</span> ${s.engine}</div>` +
      `<div><span class="k">tier</span>   ${s.tier}</div>` +
      `<div><span class="k">fps</span>    ${s.fps}</div>` +
      `<div><span class="k">draw</span>   <span${over(s.drawCalls > BUDGET.drawCalls)}>${s.drawCalls}</span></div>` +
      `<div><span class="k">tris</span>   ${s.triangles.toLocaleString()}</div>` +
      `<div><span class="k">mesh</span>   ${s.activeMeshes}/${s.totalMeshes}</div>` +
      `<div><span class="k">tex</span>    ${s.textures} (~<span${over(s.textureVramMB > BUDGET.textureVramMB)}>${s.textureVramMB}</span> MB)</div>` +
      `<div><span class="k">gpu</span>    <span${over(s.gpuVramMB > BUDGET.gpuVramMB)}>${s.gpuVramMB}</span> MB</div>` +
      (s.jsHeapMB !== null ? `<div><span class="k">heap</span>   ${s.jsHeapMB} MB</div>` : '');
  }
}
