import {
  Color3,
  Mesh,
  MeshBuilder,
  PointerEventTypes,
  Scene,
  StandardMaterial,
  Vector3,
} from '@babylonjs/core';
import type { Observer } from '@babylonjs/core';
import type { AdvancedDynamicTexture, TextBlock } from '@babylonjs/gui';
import { planSession } from '../core/planSession';
import type { PlanSessionState } from '../core/planSession';
import { STANCE_TINT_HEX, stopPhrase } from '../core/travelFormat';
import { buildRoadRibbon } from './roads';
import { attachLabel, LABEL_STYLES, scaledLift } from './labels';

/**
 * The planned route, drawn on the OVERWORLD — a journey is overworld-scale
 * (it connects settlements along road edges), so this is the only tier that
 * renders it; drilled-in tiers keep just the dock. Draws the glowing ribbon,
 * the night stops (clickable — a click offers that night's alternatives),
 * border pylons tinted by stance, and the destination flag with its ETA.
 * Dispose-and-rebuild on every session change: cheap at this mesh count.
 */

const GOLD = Color3.FromHexString('#E8C95C');

export class PlanRouteLayer {
  private meshes: Mesh[] = [];
  private labels: TextBlock[] = [];
  private readonly observer: Observer<import('@babylonjs/core').PointerInfo> | null;

  constructor(
    private readonly scene: Scene,
    private readonly heightAt: (x: number, z: number) => number,
    private readonly gui: AdvancedDynamicTexture,
  ) {
    // Left-click on a stop opens that night's choices; on a choice, picks it.
    this.observer = scene.onPointerObservable.add((info) => {
      if (info.type !== PointerEventTypes.POINTERTAP) return;
      if ((info.event as PointerEvent).button !== 0) return;
      const meta = info.pickInfo?.pickedMesh?.metadata as
        | { planStop?: { night: number }; planAlt?: { night: number; id: string } }
        | null;
      if (meta?.planAlt) {
        planSession.setStopChoice(meta.planAlt.night, meta.planAlt.id);
      } else if (meta?.planStop) {
        const cur = planSession.state.swapNight;
        planSession.setSwapNight(cur === meta.planStop.night ? null : meta.planStop.night);
      }
    });
  }

  render(state: Readonly<PlanSessionState>): void {
    this.clear();
    const prev = state.preview;
    const path = prev?.path;
    if (!state.active || !prev || prev.trivial || !path || path.length < 2) return;

    // The road itself — the home-outline glow treatment, lifted above the
    // pass roads and the county highlight so it always reads.
    const ribbon = buildRoadRibbon(
      this.scene,
      'plan:route',
      [{ pts: path, type: 'route' }],
      () => 3.2,
      this.heightAt,
      GOLD,
      0.8,
    );
    const mat = ribbon.material as StandardMaterial | null;
    if (mat) {
      mat.emissiveColor = GOLD.scale(0.6);
      mat.alpha = 0.95;
    }
    ribbon.isPickable = false;
    this.meshes.push(ribbon);

    // Night stops: a disc you can click to see that night's choices. Edit
    // route numbers them as the journey does (tonight is night N), matching
    // the dock's day rows.
    const legs = prev.legs ?? [];
    const nightBase = state.amend ? (prev.amend?.day ?? 0) : 0;
    legs.forEach((leg, i) => {
      const stop = leg.stop;
      if (!stop) return;
      // An arrival draws no night disc (the destination flag stands there),
      // but a HARD arrival keeps its night's choices, so "Swap on map" must
      // still draw them — the way back to a halt short of the gate.
      if (stop.type !== 'arrive' && stop.x != null && stop.y != null) {
        const night = this.marker(`plan:stop:${i}`, stop.x, stop.y, 7, GOLD, 0.5);
        night.metadata = { planStop: { night: i } };
        night.isPickable = true;
        this.label(`plan:stop:${i}`, stop.x, stop.y, `Night ${i + 1 + nightBase} — ${stopPhrase(stop)}`, -16);
      }

      if (state.swapNight === i) {
        for (const alt of leg.alternatives ?? []) {
          if (alt.x == null || alt.y == null) continue;
          const m = this.marker(`plan:alt:${i}:${alt.id}`, alt.x, alt.y, 4.5, Color3.FromHexString('#F6F0DE'), 0.35);
          m.metadata = { planAlt: { night: i, id: alt.id } };
          m.isPickable = true;
          const detour = alt.detour_min > 0 ? ` (+${alt.detour_min}m)` : '';
          const name = alt.type === 'arrive' ? `On to ${alt.name} tonight` : alt.name;
          const hard = alt.hard ? ' · ride hard' : '';
          this.label(`plan:alt:${i}:${alt.id}`, alt.x, alt.y, `${name}${detour}${hard}`, -12);
        }
      }
    });

    // Border crossings, tinted by stance.
    for (const [bi, b] of (prev.borders ?? []).entries()) {
      if (b.x == null || b.y == null) continue;
      const tint = Color3.FromHexString(STANCE_TINT_HEX[b.stance] ?? STANCE_TINT_HEX.open);
      const pylon = MeshBuilder.CreateCylinder(
        `plan:border:${bi}`,
        { diameterTop: 0.6, diameterBottom: 2.2, height: 9, tessellation: 6 },
        this.scene,
      );
      this.tintMat(pylon, tint);
      pylon.position.set(b.x, this.heightAt(b.x, b.y) + 4.5, b.y);
      pylon.isPickable = false;
      this.meshes.push(pylon);
    }

    // The destination flag + the promise of the road.
    const t = prev.target;
    if (t?.x != null && t?.y != null) {
      const pole = MeshBuilder.CreateCylinder(
        'plan:dest',
        { diameter: 1.1, height: 16, tessellation: 6 },
        this.scene,
      );
      this.tintMat(pole, GOLD);
      pole.position.set(t.x, this.heightAt(t.x, t.y) + 8, t.y);
      pole.isPickable = false;
      this.meshes.push(pole);
      const flag = MeshBuilder.CreateCylinder(
        'plan:dest:flag',
        { diameterTop: 0, diameterBottom: 5.5, height: 5, tessellation: 4 },
        this.scene,
      );
      this.tintMat(flag, GOLD);
      flag.position.set(t.x, this.heightAt(t.x, t.y) + 17, t.y);
      flag.rotation.z = Math.PI; // point skyward like a pennant
      flag.isPickable = false;
      this.meshes.push(flag);
      const eta = prev.eta;
      const where = t.within ? `${t.name} · ${t.within}` : (t.name ?? 'the destination');
      const line = eta
        ? `${where} — ${eta.days} day${eta.days === 1 ? '' : 's'} of road`
        : where;
      this.label('plan:dest', t.x, t.y, line, -30, LABEL_STYLES.place);
    }
  }

  dispose(): void {
    this.clear();
    if (this.observer) this.scene.onPointerObservable.remove(this.observer);
  }

  // ------------------------------------------------------------------

  private marker(name: string, x: number, y: number, d: number, color: Color3, lift: number): Mesh {
    const m = MeshBuilder.CreateCylinder(
      name,
      { diameter: d, height: 0.9, tessellation: 18 },
      this.scene,
    );
    this.tintMat(m, color);
    m.position.set(x, this.heightAt(x, y) + 0.9 + lift, y);
    this.meshes.push(m);
    return m;
  }

  private tintMat(m: Mesh, color: Color3): void {
    const mat = new StandardMaterial(`mat:${m.name}`, this.scene);
    mat.diffuseColor = color;
    mat.emissiveColor = color.scale(0.5);
    mat.specularColor = Color3.Black();
    m.material = mat;
  }

  private label(
    id: string,
    x: number,
    y: number,
    text: string,
    offsetY: number,
    style = LABEL_STYLES.minor,
  ): void {
    const t = attachLabel(
      this.gui,
      this.scene,
      id,
      text,
      new Vector3(x, this.heightAt(x, y) + 3, y),
      style,
    );
    t.linkOffsetY = scaledLift(offsetY);
    this.labels.push(t);
  }

  private clear(): void {
    for (const m of this.meshes) {
      m.material?.dispose();
      m.dispose();
    }
    for (const l of this.labels) l.dispose();
    // attachLabel leaves invisible anchor boxes behind — sweep ours.
    for (const m of [...this.scene.meshes]) {
      if (m.name.startsWith('anchor:plan:')) m.dispose();
    }
    this.meshes = [];
    this.labels = [];
  }
}
