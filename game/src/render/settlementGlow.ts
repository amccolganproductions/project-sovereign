import { Color3, Mesh, MeshBuilder, type Scene, StandardMaterial } from '@babylonjs/core';
import { isDark, scheduledLit } from '../core/sun';
import { worldDateKey, worldMinute } from '../core/timeBus';
import { atmosphereOf } from './atmosphere';
import { type CastleWindows, type WindowLightRec, windowGlowOn, windowGlowScale, windowGlowStep, windowLit } from './castleWindows';
import { FlameField, type FlameKind, type FlameSource, type FlameWall, flamePoolRadius } from './flames';
import { PALETTE, rawImageProcessing } from './palette';

/**
 * LIT WINDOWS AFTER DARK — moved out of SettlementTier.build() verbatim so the
 * interior's castle backdrop (castleBackdrop.ts) lights the same windows of
 * the same outbuildings as the settlement tier does.
 *
 * Not polish: this is the thing that makes a night town a TOWN rather than
 * a field of dark boxes. The clock can take the whole settlement down to a
 * 0.04 ambient floor now, and without a single warm point in it the result
 * is technically correct and completely dead.
 *
 * The builder lights a deterministic subset of the REAL windows (same
 * house lit on every visit, no state stored; buildSettlementStructures'
 * `winGlowMats`). One thin-instanced box for the whole town: +1 draw at
 * night, +0 by day (the mesh is simply disabled), and it is drawn as a SOLID
 * unlit rectangle rather than an additive one — additive over a facade is the
 * wisps.ts rectangle trap, and a window that blows out its own wall reads as
 * a bug.
 *
 * A CASTLE's windows are not here: their glass is its own glow, arched as
 * the window is and coloured in a chapel (render/castleWindows.ts). Both
 * follow one dusk rule — the step, when it turns on and the ember's scale —
 * which lives there (windowGlowStep).
 *
 * isPickable stays FALSE and that is load-bearing: the building menu keys
 * on `pick.pickedMesh === bodySource`, so a stray pickable quad standing
 * proud of a facade would silently break "Enter" on that house.
 *
 * The room-lighting epic added the rest of a settlement's light after dark
 * here too: its OUTDOOR FIRES (installOutdoorLights — a castle's braziers,
 * cressets and gate torches, a town's lanterns and braziers, each lit by the
 * household's schedule) and a castle's room windows following their rooms as
 * the clock moves (installWindowSchedule).
 */
export function installWindowGlow(scene: Scene, winGlowMats: number[]): Mesh | null {
  if (winGlowMats.length === 0) return null;
  const winGlow = MeshBuilder.CreateBox('windowglow', { size: 1 }, scene);
  const glowMat = new StandardMaterial('mat:windowglow', scene);
  glowMat.diffuseColor = Color3.Black();
  glowMat.specularColor = Color3.Black();
  glowMat.emissiveColor = PALETTE.ember;
  glowMat.disableLighting = true;
  // A light SOURCE, not a lit surface: its colour is already final, and
  // running it through the tone curve would move a value that was picked
  // by looking at it.
  glowMat.imageProcessingConfiguration = rawImageProcessing();
  winGlow.material = glowMat;
  winGlow.isPickable = false;
  winGlow.thinInstanceSetBuffer('matrix', new Float32Array(winGlowMats), 16);
  winGlow.setEnabled(false);
  let lastLit = -1;
  scene.onBeforeRenderObservable.add(() => {
    const step = windowGlowStep(scene);
    if (step === null) return;
    // Quantised, so this is a couple of writes across a whole dusk rather
    // than one per frame for the length of the ease.
    if (step === lastLit) return;
    lastLit = step;
    winGlow.setEnabled(windowGlowOn(step));
    glowMat.emissiveColor = PALETTE.ember.scale(windowGlowScale(step));
  });
  return winGlow;
}

// ---------------------------------------------------------------------------
// LIGHTS OUT OF DOORS (the room-lighting epic, WP-OUT)
// ---------------------------------------------------------------------------

/**
 * One outdoor light of a settlement: a castle court's brazier, a wall walk's
 * or a tower top's cresset, a torch by a gate, a tavern's lantern, a lamp at
 * a church door. World space. Its iron is already drawn (settlementBuildings,
 * settlementDressing); this is the fire in it.
 */
export interface OutdoorLight {
  /** Stable, unique in the settlement. */
  id: string;
  /** The flame's base (the coals, the wick), world. */
  x: number;
  y: number;
  z: number;
  kind: FlameKind;
  /** Its schedule class (core/sun.ts LightClass) and rank in its place. */
  cls: string;
  idx: number;
  /** The fitting's name, when the schedule reads it (a sacred lamp). */
  name?: string | null;
  /** Facing, radians (a hearth's tongues run across it; a torch's none). */
  yaw?: number;
  /** The ground under it, for its pool; null: no pool. */
  floorY?: number | null;
  /** Hung on a wall: a splash on it and its pool clipped there. */
  wall?: FlameWall | null;
  /** Size of the whole look, and of the pool over that (FlameSource
   *  `scale`, `poolScale`); absent: OUTDOOR_LOOK's for its kind. */
  scale?: number;
  poolScale?: number;
  /** WP-TOWNLIGHTS: a town's or a village's light, drawn by TOWN_LOOK (a
   *  least size on screen, wider and brighter pools — it must read from the
   *  settlement's camera). Absent: OUTDOOR_LOOK, as a castle's fires are. */
  look?: 'town';
  /** A lit DOORWAY, not a flame (FlameSource.doorway): an alehouse's door,
   *  a forge's, a bakehouse's. (x, z) on the door leaf's face, `wall` its
   *  outward normal, `y` the opening's middle, `floorY` the ground its
   *  spill lies on. */
  doorway?: { w: number; h: number; spill: number; glow: number };
}

/**
 * HOW BIG A FIRE READS OUT OF DOORS. The flame kinds (render/flames.ts KINDS)
 * are tuned for a room seen from a few metres; the settlement's camera stands
 * fifty to a hundred off, where a real brazier's tongues are a few pixels and
 * a pool the size a candle's is a speck. So an outdoor fire is drawn a little
 * larger than life and its pool much wider — the ground a brazier lights on a
 * dark night is metres across, which is what makes a court or a street corner
 * read as a place of light (the build design's "pools must actually light the
 * ground"). `gain` scales its halo, pool and splash (never the flame).
 */
const OUTDOOR_LOOK: Partial<Record<FlameKind, { scale: number; pool: number; gain: number }>> = {
  brazier: { scale: 1.25, pool: 2.6, gain: 1.2 },
  cresset: { scale: 1.25, pool: 2.4, gain: 1.2 },
  torch: { scale: 1.2, pool: 2.2, gain: 1.15 },
  lantern: { scale: 1.3, pool: 2.4, gain: 1.2 },
  lamp: { scale: 1.3, pool: 2.4, gain: 1.2 },
};

/**
 * HOW A TOWN'S LIGHT READS (WP-TOWNLIGHTS). The user, of OUTDOOR_LOOK's
 * lantern by an alehouse and lamp at a church door: "I can't actually see a
 * difference in the shot." At the settlement camera's fifty to two hundred
 * metres a wall lantern's flame was two pixels and its pool a smudge. So a
 * town's light is drawn to be SEEN, not to be life-size:
 *
 *  - `minAngle`: its flame and halo never shrink below a warm point a few
 *    dozen pixels across (flames.ts FlameSource.minAngle — they grow with
 *    distance, together);
 *  - pools the size the ground is really lit at night — a lantern's ~5 m, a
 *    brazier's or a cresset's ~9 m (radius: the kind's pool × scale × pool)
 *    — and brighter (`poolA`), so the lit ground reads against the dark;
 *  - a wall lantern's splash wider and stronger on its wall.
 *
 * A castle's fires keep OUTDOOR_LOOK (the castle look is the user's to
 * approve, A/B, before it changes).
 */
const TOWN_LOOK: Partial<Record<FlameKind, {
  scale: number; pool: number; gain: number; minAngle: number; poolA: number; splash: number; splashA: number;
}>> = {
  lantern: { scale: 1.5, pool: 2.8, gain: 1.35, minAngle: 0.035, poolA: 1.7, splash: 1.25, splashA: 1.7 },
  lamp: { scale: 1.5, pool: 2.8, gain: 1.35, minAngle: 0.035, poolA: 1.7, splash: 1.25, splashA: 1.7 },
  torch: { scale: 1.2, pool: 2.4, gain: 1.2, minAngle: 0.03, poolA: 1.4, splash: 1.4, splashA: 1.5 },
  brazier: { scale: 1.3, pool: 3.45, gain: 1.25, minAngle: 0.035, poolA: 1.3, splash: 1, splashA: 1 },
  cresset: { scale: 1.3, pool: 3.1, gain: 1.25, minAngle: 0.035, poolA: 1.3, splash: 1, splashA: 1 },
};

/** A lit doorway's spill (OutdoorLight.doorway): its pool's opacity over its
 *  kind's — the street before an alehouse's open door, a forge's, an oven's
 *  must read as lit ground from the settlement's camera. */
const DOORWAY_POOL_A: Partial<Record<FlameKind, number>> = { lantern: 2.3, hearth: 1.55, oven: 1.7 };

/** How far over the ground an outdoor pool lies: the settlement's ground is
 *  a heightfield, not a flat floor, and a pool at the interior's lift would
 *  sink into every rise of it. (FlameField lays a pool its own POOL_LIFT,
 *  0.052, over the `floorY` it is given: the difference is handed in.) A
 *  town's wide pool lies a little higher again, by its radius — a flat disc
 *  nine metres across on a heightfield. */
export const OUTDOOR_POOL_LIFT = 0.08;
const FIELD_POOL_LIFT = 0.052;
const TOWN_POOL_LIFT_PER_M = 0.02;
/** A town pool's lift over what FlameField lays it at (installOutdoorLights). */
const townPoolLift = (kind: FlameKind, scale: number, pool: number): number =>
  OUTDOOR_POOL_LIFT - FIELD_POOL_LIFT + TOWN_POOL_LIFT_PER_M * flamePoolRadius(kind) * scale * pool;

/**
 * A light IN A HAND out of doors (render/handLights.ts, the town's host): the
 * town's look for its kind — the pool the street is really lit by, the least
 * size on screen from the settlement's camera — at a hand's size (scale 1;
 * a candle takes the lantern's pool, TOWN_LOOK having none of its own), its
 * pool whole (no wall) and lifted off the heightfield as a town pool is.
 */
export function handFlameLookOutdoors(kind: FlameKind): { fields: Partial<FlameSource>; lift: number } {
  const t = TOWN_LOOK[kind] ?? TOWN_LOOK.lantern!;
  return {
    fields: { poolScale: t.pool, poolAlpha: t.poolA, minAngle: t.minAngle, poolClip: false },
    lift: townPoolLift(kind, 1, t.pool),
  };
}

/**
 * Is an outdoor light burning at (date, minute)? The household's schedule
 * (core/sun.ts scheduledLit — the backend's light_state.scheduled_lit, the
 * rule the same fitting follows indoors) — and only in the DARK: out of
 * doors a flame is lit against the night, so the one class the schedule
 * keeps burning by day (a sacred lamp) is lit here from dusk to dawn.
 * Unknown minute: unlit.
 */
export function outdoorLit(l: Pick<OutdoorLight, 'cls' | 'idx' | 'name'>, dateKey: string | null, minute: number | null): boolean {
  if (minute === null || !Number.isFinite(minute)) return false;
  return isDark(dateKey, minute) && scheduledLit(l.cls, l.idx, dateKey, minute, l.name ?? null);
}

/**
 * The minute outdoor flames burn by: the minute the scene's SKY is dressed
 * for (the atmosphere's state) — so with the day/night setting off, when the
 * world is parked at noon, no fire burns in the sunshine. A scene with no
 * atmosphere takes the clock's.
 */
function skyMinute(scene: Scene): number | null {
  const at = atmosphereOf(scene);
  return at ? at.state.minute : worldMinute();
}

/**
 * THE SETTLEMENT'S OUTDOOR FIRES: one FlameField (render/flames.ts — the
 * flames, halos, ember beds and ground pools the rooms burn with) for every
 * outdoor light of the settlement, each lit by its schedule (outdoorLit),
 * re-read whenever the minute or the date the sky is dressed for changes. No
 * real lights: the pools are additive decals on the ground and the walls,
 * which is what makes a court or a street corner read as a place of light at
 * night (and a 40-light town costs two draw calls).
 */
export function installOutdoorLights(scene: Scene, lights: readonly OutdoorLight[]): FlameField | null {
  if (lights.length === 0) return null;
  const field = new FlameField(scene, 'outdoorFlames');
  /** The pool's own lift over the ground, handed to FlameField (its
   *  POOL_LIFT comes on top): a town's wide pool a little higher by radius. */
  const liftOf = (l: OutdoorLight, scale: number, pool: number): number =>
    l.look === 'town' && !l.doorway ? townPoolLift(l.kind, scale, pool) : OUTDOOR_POOL_LIFT - FIELD_POOL_LIFT;
  field.setSources(
    lights.map((l) => {
      const town = l.look === 'town' ? TOWN_LOOK[l.kind] : undefined;
      const scale = l.scale ?? town?.scale ?? OUTDOOR_LOOK[l.kind]?.scale ?? 1;
      const pool = l.poolScale ?? town?.pool ?? OUTDOOR_LOOK[l.kind]?.pool ?? 1;
      const lift = liftOf(l, scale, pool);
      return {
        id: l.id, x: l.x, y: l.y, z: l.z, kind: l.kind, yaw: l.yaw,
        scale,
        poolScale: pool,
        floorY: l.floorY === null || l.floorY === undefined ? null : l.floorY + lift,
        wall: l.wall ?? null, lit: false,
        minAngle: town?.minAngle,
        poolAlpha: l.doorway ? DOORWAY_POOL_A[l.kind] : town?.poolA,
        poolClip: town ? false : undefined,
        splashScale: town?.splash,
        splashAlpha: town?.splashA,
        doorway: l.doorway,
      };
    }),
  );
  for (const l of lights) {
    field.setGain(l.id, l.doorway ? 1 : l.look === 'town' ? TOWN_LOOK[l.kind]?.gain ?? 1 : OUTDOOR_LOOK[l.kind]?.gain ?? 1);
  }
  const byId = new Map(lights.map((l) => [l.id, l]));
  let lastMinute: number | null | undefined;
  let lastDate: string | null | undefined;
  let first = true;
  const tick = scene.onBeforeRenderObservable.add(() => {
    const minute = skyMinute(scene);
    const date = worldDateKey();
    if (minute !== lastMinute || date !== lastDate) {
      lastMinute = minute;
      lastDate = date;
      // The first answer is instant (a scene opened at night opens lit);
      // later ones catch and die as a fire does.
      field.setAllLit((src) => {
        const l = byId.get(src.id);
        return l ? outdoorLit(l, date, minute) : false;
      }, first);
      first = false;
    }
  });
  scene.onDisposeObservable.addOnce(() => {
    scene.onBeforeRenderObservable.remove(tick);
    field.dispose();
  });
  return field;
}

/**
 * THE TOWN'S WINDOWS THAT KEEP THEIR OWN HOURS (WP-TOWNLIGHTS): a church's,
 * glowing faintly all night (the sanctuary lamp inside — class `sacred`,
 * named a lamp), and an alehouse's, warm until it shuts (`late`). One
 * thin-instanced box per class, drawn as the ordinary lit windows are
 * (installWindowGlow: a solid unlit rectangle, the ember colour, the dusk
 * step and its scale), each lit only while its class's schedule burns
 * (core/sun.ts scheduledLit, on the minute the sky is dressed for, as the
 * outdoor fires are). +1 draw per class at night, none by day. Installed by
 * the settlement tier's builder (settlementBuildings, `outdoorLights`), in
 * towns and villages only.
 */
export interface ClassedWindows {
  /** Mesh name suffix and the class it keeps. */
  cls: 'sacred' | 'late';
  /** The fitting the schedule reads (a sacred LAMP burns all night). */
  lampName?: string;
  /** Its colour over the ember's (a church's is a faint glow). */
  tint: Color3;
  mats: number[];
}

export function installClassedWindowGlow(scene: Scene, groups: readonly ClassedWindows[]): void {
  for (const g of groups) {
    if (g.mats.length === 0) continue;
    const mesh = MeshBuilder.CreateBox(`townWinGlow:${g.cls}`, { size: 1 }, scene);
    const mat = new StandardMaterial(`mat:townWinGlow:${g.cls}`, scene);
    mat.diffuseColor = Color3.Black();
    mat.specularColor = Color3.Black();
    mat.emissiveColor = PALETTE.ember.multiply(g.tint);
    mat.disableLighting = true;
    mat.imageProcessingConfiguration = rawImageProcessing();
    mesh.material = mat;
    mesh.isPickable = false;
    mesh.thinInstanceSetBuffer('matrix', new Float32Array(g.mats), 16);
    mesh.setEnabled(false);
    let lastStep = -1;
    let lastMinute: number | null | undefined;
    let lastDate: string | null | undefined;
    const tick = scene.onBeforeRenderObservable.add(() => {
      const step = windowGlowStep(scene);
      if (step === null) return;
      const minute = skyMinute(scene);
      const date = worldDateKey();
      if (step === lastStep && minute === lastMinute && date === lastDate) return;
      lastStep = step;
      lastMinute = minute;
      lastDate = date;
      const lit = windowGlowOn(step) && minute !== null && scheduledLit(g.cls, 0, date, minute, g.lampName ?? null);
      mesh.setEnabled(lit);
      mat.emissiveColor = PALETTE.ember.multiply(g.tint).scale(windowGlowScale(step));
    });
    scene.onDisposeObservable.addOnce(() => scene.onBeforeRenderObservable.remove(tick));
  }
}

/**
 * WINDOWS FOLLOW THE ROOMS AS THE CLOCK MOVES. The castle's room windows were
 * lit at build by their rooms' schedule (castleWindows.windowLit); this reads
 * each rule again whenever the world's minute or date changes and re-lights
 * the glass whose answer moved (CastleWindows.relight) — a chamber's windows
 * going dark at bedtime while the player stands in the bailey. The facade
 * fill keeps the nightly dice it was drawn with. The RAW clock, not the
 * sky's: a window only glows by the dusk step (windowGlowStep) anyway.
 */
export function installWindowSchedule(scene: Scene, wins: CastleWindows | null, rules: readonly WindowLightRec[]): void {
  if (!wins || rules.length === 0) return;
  let lastMinute = worldMinute();
  let lastDate = worldDateKey();
  const tick = scene.onBeforeRenderObservable.add(() => {
    const minute = worldMinute();
    const date = worldDateKey();
    if (minute === lastMinute && date === lastDate) return;
    lastMinute = minute;
    lastDate = date;
    if (minute === null) return;
    wins.relight((r) => windowLit(rules[r], () => false, date, minute));
  });
  scene.onDisposeObservable.addOnce(() => {
    scene.onBeforeRenderObservable.remove(tick);
  });
}
