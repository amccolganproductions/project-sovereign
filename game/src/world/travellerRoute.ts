import { Color3, Mesh, MeshBuilder, Scene, StandardMaterial, Vector3 } from '@babylonjs/core';
import type { AdvancedDynamicTexture, TextBlock } from '@babylonjs/gui';
import { buildRoadRibbon } from './roads';
import { attachLabel, LABEL_STYLES, scaledLift } from './labels';

/**
 * Another rider's road, shown when the lord clicks a traveller whose route
 * the fog allows (a known rider on a public trip, or anyone under debug —
 * db/rider_fog.py decides, the backend enforces). One route at a time: the
 * road still to ride as a pale ribbon, a small pennant where it ends, and
 * the place's name. Pale steel, so it never reads as the lord's own gold
 * plan (PlanRouteLayer) or his live road (LiveRouteLayer).
 */

const STEEL = Color3.FromHexString('#B8C7D9');

export class TravellerRouteLayer {
  private meshes: Mesh[] = [];
  private labels: TextBlock[] = [];
  /** Whose road is drawn, or null. */
  shownFor: string | null = null;

  constructor(
    private readonly scene: Scene,
    private readonly heightAt: (x: number, z: number) => number,
    private readonly gui: AdvancedDynamicTexture,
  ) {}

  show(cid: string, path: [number, number][], toName: string | null): void {
    this.clear();
    if (path.length < 2) return;
    this.shownFor = cid;
    const ribbon = buildRoadRibbon(
      this.scene,
      'traveller:route',
      [{ pts: path, type: 'route' }],
      () => 2.2,
      this.heightAt,
      STEEL,
      0.7,
    );
    const mat = ribbon.material as StandardMaterial | null;
    if (mat) {
      mat.emissiveColor = STEEL.scale(0.55);
      mat.alpha = 0.9;
    }
    ribbon.isPickable = false;
    this.meshes.push(ribbon);

    const [x, y] = path[path.length - 1];
    const ground = this.heightAt(x, y);
    const pole = MeshBuilder.CreateCylinder('traveller:route:dest', { diameter: 0.8, height: 11, tessellation: 6 }, this.scene);
    pole.position.set(x, ground + 5.5, y);
    const flag = MeshBuilder.CreateCylinder(
      'traveller:route:flag',
      { diameterTop: 0, diameterBottom: 4, height: 3.5, tessellation: 4 },
      this.scene,
    );
    flag.position.set(x, ground + 12, y);
    flag.rotation.z = Math.PI; // a pennant, point skyward
    for (const m of [pole, flag]) {
      const mm = new StandardMaterial(`mat:${m.name}`, this.scene);
      mm.diffuseColor = STEEL;
      mm.emissiveColor = STEEL.scale(0.5);
      mm.specularColor = Color3.Black();
      m.material = mm;
      m.isPickable = false;
      this.meshes.push(m);
    }
    if (toName) {
      const t = attachLabel(
        this.gui,
        this.scene,
        'traveller:route:dest',
        toName,
        new Vector3(x, ground + 3, y),
        LABEL_STYLES.place,
      );
      t.linkOffsetY = scaledLift(-24);
      this.labels.push(t);
    }
  }

  clear(): void {
    this.shownFor = null;
    for (const m of this.meshes) {
      m.material?.dispose();
      m.dispose();
    }
    for (const l of this.labels) l.dispose();
    // attachLabel leaves an invisible anchor box behind — sweep ours.
    for (const m of [...this.scene.meshes]) {
      if (m.name.startsWith('anchor:traveller:route')) m.dispose();
    }
    this.meshes = [];
    this.labels = [];
  }

  dispose(): void {
    this.clear();
  }
}
