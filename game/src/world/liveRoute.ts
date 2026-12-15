import { Color3, Mesh, MeshBuilder, Scene, StandardMaterial, Vector3 } from '@babylonjs/core';
import type { AdvancedDynamicTexture, TextBlock } from '@babylonjs/gui';
import { planSession } from '../core/planSession';
import { stopPhrase } from '../core/travelFormat';
import type { BackendAPI, TickPayload, TravelLiveRoute } from '../net/BackendAPI';
import { attachLabel, LABEL_STYLES, scaledLift } from './labels';
import { buildRoadRibbon } from './roads';

/**
 * The LIVE journey on the overworld (playtest 2026-09-23: "once on the trip,
 * there is no longer any marker on the map to show how far you've come, and
 * the route you have still yet to take"). The whole road as a ribbon — the
 * part already ridden dim, the road ahead bright gold — a disc at every
 * overnight halt (dim once passed, pale for tonight's), the destination's
 * pennant at the road's end, and a bead where the party is.
 *
 * NOT the planning layer (world/planRoute.ts): that one renders only while a
 * plan is being made, is clickable (its discs re-pick the nights), and draws
 * one uniform ribbon. This one is read-only — nothing here is pickable, and
 * the overworld never casts shadows — and it stands down whenever a plan is
 * being made, because the planning layer owns the map then (an Edit route
 * included). It fetches /api/travel/live_route itself on `sovereign:tick` and
 * `sovereign:journey`, passing the last `rev` back so an unchanged road comes
 * back without its path.
 */

const GOLD = Color3.FromHexString('#E8C95C');
const DIM = Color3.FromHexString('#8C7B55');
const PARCHMENT = Color3.FromHexString('#F6F0DE');
/** The dark casing under the road ahead and round every night's disc: near
 *  the seat the gold road ran along the home county's pale-gold outline and
 *  read as part of it, and a gold disc on a gold road was no disc at all
 *  (look bench, 2026-09-23). */
const CASING = Color3.FromHexString('#24180C');
/** A night's disc never shrinks below this many CSS pixels across, however
 *  far the camera pulls back (look bench: at the whole-road view they were
 *  specks). Tonight's reads a little larger. */
const DISC_MIN_PX = 15;
const TONIGHT_MIN_PX = 19;

type Pt = [number, number];

function arcLength(pts: Pt[]): number {
  let l = 0;
  for (let i = 1; i < pts.length; i++) l += Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]);
  return l;
}

/** Split a polyline at an arc-length fraction (the server's party_frac is
 *  one): the road ridden, the road ahead, and the point between them. */
export function splitPath(path: Pt[], t: number): { done: Pt[]; ahead: Pt[]; at: Pt } {
  const cum = [0];
  for (let i = 1; i < path.length; i++) {
    cum.push(cum[i - 1] + Math.hypot(path[i][0] - path[i - 1][0], path[i][1] - path[i - 1][1]));
  }
  const total = cum[cum.length - 1];
  if (path.length < 2 || total <= 0) return { done: [path[0]], ahead: path.slice(), at: path[0] };
  const target = Math.max(0, Math.min(1, t)) * total;
  let i = 1;
  while (i < cum.length - 1 && cum[i] < target) i++;
  const seg = cum[i] - cum[i - 1] || 1;
  const k = Math.max(0, Math.min(1, (target - cum[i - 1]) / seg));
  const a = path[i - 1];
  const b = path[i];
  const at: Pt = [a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k];
  return { done: [...path.slice(0, i), at], ahead: [at, ...path.slice(i)], at };
}

export class LiveRouteLayer {
  private meshes: Mesh[] = [];
  private labels: TextBlock[] = [];
  /** Every night's disc drawn (with its casing), for the minimum on-screen
   *  size and for the party label's clearance (stopNear). */
  private discs: { x: number; y: number; d: number; minPx: number; parts: Mesh[] }[] = [];
  /** The last full route (path, legs, destination) with the latest moving parts. */
  private route: TravelLiveRoute | null = null;
  private drawnKey = '';
  private seq = 0;
  private disposed = false;
  private planning = planSession.active;
  private readonly offs: (() => void)[] = [];
  /** Raised whenever the discs change (drawn or cleared): OverworldTier
   *  re-lifts the party's label off them. */
  onDiscsChanged: (() => void) | null = null;

  constructor(
    private readonly scene: Scene,
    private readonly heightAt: (x: number, z: number) => number,
    private readonly gui: AdvancedDynamicTexture,
    private readonly api: BackendAPI,
    /** The size of everything drawn, against the world map's (1). The
     *  county map draws the same road closer, at ~0.4. */
    private readonly k: number = 1,
  ) {
    // Keep each disc at least DISC_MIN_PX across on screen: grow it (never
    // shrink it) by how many world units a pixel spans at its distance.
    const sized = this.scene.onBeforeRenderObservable.add(() => {
      const cam = this.scene.activeCamera;
      if (!cam || this.discs.length === 0) return;
      // World units per CSS pixel at unit distance (the fov spans the
      // canvas's height).
      const cssH = this.scene.getEngine().getRenderingCanvas()?.clientHeight || 1;
      const perPx = (2 * Math.tan((cam.fov || 0.8) / 2)) / cssH;
      for (const disc of this.discs) {
        const dist = Vector3.Distance(cam.globalPosition, disc.parts[0].position);
        const s = Math.max(1, (disc.minPx * perPx * dist) / disc.d);
        for (const m of disc.parts) m.scaling.set(s, 1, s);
      }
    });
    this.offs.push(() => this.scene.onBeforeRenderObservable.remove(sized));
    // Ask only when a journey is plausibly live (the tick carried the
    // party's dot or an interrupt), or when a road is drawn — the tick that
    // ends a journey must be the one that takes the road down.
    const onTick = (e: Event) => {
      const d = (e as CustomEvent<TickPayload>).detail;
      if (this.route || d?.journey_interrupt || (d?.travellers ?? []).some((t) => t.is_player)) {
        void this.refresh();
      }
    };
    const onJourney = () => void this.refresh();
    window.addEventListener('sovereign:tick', onTick);
    window.addEventListener('sovereign:journey', onJourney);
    this.offs.push(
      () => window.removeEventListener('sovereign:tick', onTick),
      () => window.removeEventListener('sovereign:journey', onJourney),
      planSession.onChange(() => this.onPlan()),
    );
    // A beat after create(), as the planning layer draws: the scene is still
    // being assembled when the tier constructs us.
    window.setTimeout(() => void this.refresh(), 0);
  }

  /** Fetch the live road and redraw it (no-op while a plan is being made). */
  async refresh(): Promise<void> {
    if (this.disposed || planSession.active) return;
    const my = ++this.seq;
    let r: TravelLiveRoute | null;
    try {
      r = (await this.api.travelRoute(this.route?.rev ?? null)).route;
    } catch {
      return; // backend napping — leave the road as drawn
    }
    if (this.disposed || this.scene.isDisposed || my !== this.seq) return;
    if (!r) {
      this.route = null;
      this.clear();
      return;
    }
    if (r.path) {
      this.route = r;
    } else if (this.route && this.route.rev === r.rev) {
      this.route = { ...this.route, state: r.state, leg_index: r.leg_index, frac: r.frac };
    } else {
      // A partial answer for a road we do not hold: ask again for all of it.
      this.route = null;
      void this.refresh();
      return;
    }
    if (planSession.active) return;
    this.render();
  }

  dispose(): void {
    this.disposed = true;
    for (const off of this.offs) off();
    this.clear();
  }

  // ------------------------------------------------------------------

  private onPlan(): void {
    const now = planSession.active;
    if (now === this.planning) return;
    this.planning = now;
    if (now) this.clear();
    else void this.refresh();
  }

  private render(): void {
    const r = this.route;
    const path = r?.path;
    if (!r || !path || path.length < 2) {
      this.clear();
      return;
    }
    const key = `${r.rev}|${r.frac.toFixed(5)}|${r.state}|${r.leg_index}`;
    if (key === this.drawnKey) return;
    this.clear();
    this.drawnKey = key;

    // The road: ridden (dim, narrower, lower) and ahead (the planner's gold)
    // over a dark casing, lifted above the home county's outline (0.62) so it
    // never reads as part of that pale-gold line.
    const { done, ahead, at } = splitPath(path, r.frac);
    const k = this.k;
    // (lifts scale too, but never below the ground's own small swells)
    const lift = (v: number) => (k === 1 ? v : v * k + 0.12);
    if (arcLength(done) > 0.5) this.ribbon('live:route:done', done, 2.2 * k, DIM, lift(0.76), 0.3, 0.75);
    if (arcLength(ahead) > 0.5) {
      // Opaque: two blended ribbons on one path sort by the same centre, and
      // the casing was drawn over the gold. Opaque, it goes first and the
      // gold (higher) lands on it.
      this.ribbon('live:route:casing', ahead, 5.6 * k, CASING, lift(0.72), 0, 1);
      this.ribbon('live:route:ahead', ahead, 3.2 * k, GOLD, lift(0.8), 0.6, 0.95);
    }

    // The nights: passed ones dim, tonight's pale, the rest gold, each on a
    // dark rim. Only TONIGHT's is named, and under its disc — the party's
    // own label rides above it there (OverworldTier) — the other nights'
    // names crowded the kingdom's and ran under the clock plaque (look
    // bench, 2026-09-23).
    (r.legs ?? []).forEach((leg, i) => {
      const stop = leg.stop;
      if (!stop || stop.type === 'arrive' || stop.x == null || stop.y == null) return;
      const tonight = r.state === 'at_stop' && i === r.leg_index;
      const passed = !tonight && leg.f1 <= r.frac + 1e-6;
      const d = (tonight ? 7 : 5.5) * k;
      const rim = this.marker(`live:stop:${i}:rim`, stop.x, stop.y, d + 2.4 * k, CASING, 0.4);
      const disc = this.marker(`live:stop:${i}`, stop.x, stop.y, d, tonight ? PARCHMENT : passed ? DIM : GOLD, 0.5);
      this.discs.push({ x: stop.x, y: stop.y, d: d + 2.4 * k, minPx: tonight ? TONIGHT_MIN_PX : DISC_MIN_PX, parts: [disc, rim] });
      if (tonight) this.label(`live:stop:${i}`, stop.x, stop.y, `Tonight — ${stopPhrase(stop)}`, 22);
    });

    // Journey's end: a pennant where the ribbon stops (a house destination's
    // road ends at its settlement, as the planner's does).
    const [ex, ey] = path[path.length - 1];
    const pole = MeshBuilder.CreateCylinder('live:dest', { diameter: 0.9 * k, height: 12 * k, tessellation: 6 }, this.scene);
    this.tintMat(pole, GOLD);
    pole.position.set(ex, this.heightAt(ex, ey) + 6 * k, ey);
    this.keep(pole);
    const flag = MeshBuilder.CreateCylinder(
      'live:dest:flag',
      { diameterTop: 0, diameterBottom: 4.4 * k, height: 4 * k, tessellation: 4 },
      this.scene,
    );
    this.tintMat(flag, GOLD);
    flag.position.set(ex, this.heightAt(ex, ey) + 13 * k, ey);
    flag.rotation.z = Math.PI; // skyward, like the planner's pennant
    this.keep(flag);
    if (r.to?.name) this.label('live:dest', ex, ey, r.to.name, -24, LABEL_STYLES.place);

    // Where the party is on it: a bead at the split, under the party's dot.
    const bead = MeshBuilder.CreateCylinder('live:party', { diameter: 4.2 * k, height: 0.7 * k, tessellation: 20 }, this.scene);
    this.tintMat(bead, PARCHMENT);
    bead.position.set(at[0], this.heightAt(at[0], at[1]) + 1.2 * k, at[1]);
    this.keep(bead);
    this.onDiscsChanged?.();
  }

  /** Is (x, y) within r world units of any night's disc on the map? */
  stopNear(x: number, y: number, r: number): boolean {
    return this.discs.some((d) => Math.hypot(d.x - x, d.y - y) < r);
  }

  private ribbon(name: string, pts: Pt[], width: number, color: Color3, lift: number, glow: number, alpha: number): void {
    const m = buildRoadRibbon(this.scene, name, [{ pts, type: 'route' }], () => width, this.heightAt, color, lift);
    const mat = m.material as StandardMaterial | null;
    if (mat) {
      mat.emissiveColor = color.scale(glow);
      mat.alpha = alpha;
    }
    this.keep(m);
  }

  private marker(name: string, x: number, y: number, d: number, color: Color3, lift: number): Mesh {
    const m = MeshBuilder.CreateCylinder(name, { diameter: d, height: 0.9 * this.k, tessellation: 18 }, this.scene);
    this.tintMat(m, color);
    m.position.set(x, this.heightAt(x, y) + (0.9 + lift) * this.k, y);
    this.keep(m);
    return m;
  }

  /** Every mesh here is scenery: never pickable, never a shadow caster. */
  private keep(m: Mesh): void {
    m.isPickable = false;
    this.meshes.push(m);
  }

  private tintMat(m: Mesh, color: Color3): void {
    const mat = new StandardMaterial(`mat:${m.name}`, this.scene);
    mat.diffuseColor = color;
    mat.emissiveColor = color.scale(0.5);
    mat.specularColor = Color3.Black();
    m.material = mat;
  }

  private label(id: string, x: number, y: number, text: string, offsetY: number, style = LABEL_STYLES.minor): void {
    const t = attachLabel(this.gui, this.scene, id, text, new Vector3(x, this.heightAt(x, y) + 3 * this.k, y), style);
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
    if (!this.scene.isDisposed) {
      for (const m of [...this.scene.meshes]) {
        if (m.name.startsWith('anchor:live:')) m.dispose();
      }
    }
    this.meshes = [];
    this.labels = [];
    const had = this.discs.length > 0;
    this.discs = [];
    this.drawnKey = '';
    if (had && !this.disposed) this.onDiscsChanged?.();
  }
}
