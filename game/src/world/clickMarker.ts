import { Color3, MeshBuilder, StandardMaterial } from '@babylonjs/core';
import type { Scene, Vector3 } from '@babylonjs/core';

/**
 * A brief fading ring where a walk-click landed — the classic "your order
 * was heard" affordance for click-to-move (movement etiquette, W8).
 * Purely cosmetic: unpickable, self-disposing, safe to fire-and-forget.
 */
export function showClickMarker(scene: Scene, at: Vector3, color = '#E8E0CC'): void {
  const ring = MeshBuilder.CreateTorus(
    'clickmark',
    { diameter: 1.5, thickness: 0.07, tessellation: 28 },
    scene,
  );
  ring.position.copyFrom(at);
  ring.position.y += 0.08;
  ring.isPickable = false;
  const mat = new StandardMaterial('mat:clickmark', scene);
  mat.emissiveColor = Color3.FromHexString(color);
  mat.disableLighting = true;
  mat.alpha = 0.85;
  ring.material = mat;
  const t0 = performance.now();
  const obs = scene.onBeforeRenderObservable.add(() => {
    const t = (performance.now() - t0) / 900;
    if (t >= 1) {
      scene.onBeforeRenderObservable.remove(obs);
      ring.dispose();
      mat.dispose();
      return;
    }
    const s = 1 - 0.55 * t;
    ring.scaling.set(s, 1, s);
    mat.alpha = 0.85 * (1 - t);
  });
}
