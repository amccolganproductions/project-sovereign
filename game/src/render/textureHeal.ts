import type { DynamicTexture, Scene } from '@babylonjs/core';

/**
 * VRAM pressure from the model/painter turns (llama loading ~17 GB while a
 * scene idles) can zero a resident texture's higher mip levels: mip 0
 * survives, so a floor stays lit near the lens and falls to black a few
 * strides out (walls and props are vertex-coloured — only the mipmapped
 * canvas textures suffer). Nothing observable breaks CPU-side, so the only
 * cure is re-uploading the canvas, which regenerates the whole mip chain.
 * A 256² upload is microseconds.
 *
 * The scene-load burst itself (mesh uploads + shader compiles against a
 * resident model) is the likeliest moment for the zeroing — a texture made
 * during create() can be dead before the first frame. So heal on a fast
 * schedule while the scene settles, then drop to a slow ~10 s heartbeat.
 */
const EARLY_HEAL_FRAMES = new Set([10, 30, 90, 210, 450]);

export function selfHealMips(scene: Scene, tex: DynamicTexture): void {
  let frame = 0;
  const obs = scene.onBeforeRenderObservable.add(() => {
    // The PNG-override path disposes the procedural texture early — let the
    // heartbeat retire itself rather than poke a dead texture.
    if (!tex.getInternalTexture()) {
      scene.onBeforeRenderObservable.remove(obs);
      return;
    }
    ++frame;
    if (EARLY_HEAL_FRAMES.has(frame) || frame % 600 === 0) tex.update();
  });
}
