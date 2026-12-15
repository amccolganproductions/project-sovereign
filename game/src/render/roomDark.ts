import type {
  AbstractEngine,
  BaseTexture,
  Material,
  MaterialDefines,
  Nullable,
  Observer,
  Scene,
  SubMesh,
  UniformBuffer,
} from '@babylonjs/core';
import {
  Constants,
  Material as BabylonMaterial,
  MaterialPluginBase,
  RawTexture,
  ShaderLanguage,
  StandardMaterial,
} from '@babylonjs/core';
import { pointInRing } from '../world/geometry';
import { atmosphereOf, dressForMinute, type AtmosState } from './atmosphere';

/**
 * EACH ROOM IS AS DARK AS ITS LIGHT (the room lighting epic, design section 5
 * and review amendment 7).
 *
 * The backend scores every room of the building (light_state.building_lights:
 * pitch / dark / dim / lit / bright) and the player's own room with his
 * carried light and the lights the people in it carry. This makes the
 * picture agree, ROOM BY ROOM:
 *
 *   - bright, lit: exactly as the room has always looked — the dress, the
 *     hearth, the flames' real lights, nothing taken away;
 *   - dim: candlelight — the room's own fill pulled well down at night, so the
 *     flames' pools (additive, render/flames.ts, untouched by this) stand out
 *     against deep shadow away from them; by day a dim room is a room with
 *     small windows, and reads as it always did;
 *   - dark: night — low and COLD (the moon's blue through the windows), the
 *     furniture's shapes still there;
 *   - pitch: near-black, faint outlines only.
 * A dark or pitch room reads the same by day (a windowless cellar at noon) as
 * by night: its tint is measured against the NIGHT's fill, so it is pulled
 * down further under the day's brighter one.
 *
 * THE MECHANISM, and why it is this one. Rooms do not own their surfaces:
 * the floors of a storey are merged per paving, the walls are thin instances
 * per finish, the furniture thin instances per family across the whole
 * building. So a room cannot be dimmed through its meshes or materials, and
 * the scene's ambient is one dial for every room at once. What every room
 * surface DOES know is where it is — so one small material plugin reads the
 * room under each fragment from a ROOM MAP (a nearest-sampled texture laid
 * over the storey on show: which room owns this spot, by index), multiplies
 * the finished colour by that room's tint and lays its faint cold lift on the
 * surface's own colour, both from a 256 x 2 PALETTE. A room's change of light
 * is a palette write (512 texels, eased over half a second);
 * a storey switch binds the other storey's map. No light is added, enabled or
 * disabled (that recompiles every material — windowLight's note), no texture
 * is mipmapped (no mip churn), and the shader is untouched on every frame
 * where no room on show is darker than lit: then nothing multiplies at all.
 *
 * Which room a wall belongs to: each room draws its OWN half of a shared
 * partition (InteriorTier's addWall), so every wall face stands inside the
 * ring of the room it faces; the sample is taken a quarter-metre out along
 * the face's normal besides, so a face on the line reads the room it looks
 * into, never the one behind it; and each room's map is grown a wall's
 * thickness out over the empty cells round it, so the outer and court walls
 * (centred on the ring) and their tops go with their room. The castle's OUTER
 * face of a keep wall (the
 * shell skin, render/shellSkin.ts) is out of doors and never dimmed. Open-air
 * rooms (a court, a wall walk) are the sky's to light: they stay out of the
 * map.
 *
 * Not dimmed: anything that is not a StandardMaterial (the figures carry
 * their own light model; the flames are light), anything that ignores lights
 * (`disableLighting`: the presence cues, the gold threshold, a highlight —
 * the UI in the world must stay readable in the dark).
 */

export type RoomLevel = 'pitch' | 'dark' | 'dim' | 'lit' | 'bright';

export interface DarkRoom {
  id: string;
  /** The storey (z_level). */
  level: number;
  /** The room's ring in world XZ. */
  ring: [number, number][];
  /** Open to the sky: never in the map. */
  outdoor: boolean;
}

export interface RoomDarkOpts {
  /** World y band of a storey's surfaces: [floor, top of its walls]. */
  band: (level: number) => [number, number];
}

/**
 * Each level's look at deep night: what the room's lit colour is multiplied
 * by (`mul`), and a faint cold light of its own laid on its surfaces' own
 * colour (`lift`) — the "enough to see the shapes of things" the user asked
 * of the dark: once the warm light that leaked in from the hall is taken
 * away, the albedo still tells a chest from the floor it stands on. A dim
 * room keeps its colour and only loses light; dark and pitch go cold.
 */
const DIM_MUL: readonly [number, number, number] = [0.64, 0.6, 0.54];
const DARK_MUL: readonly [number, number, number] = [0.3, 0.34, 0.46];
const DARK_LIFT: readonly [number, number, number] = [0.17, 0.2, 0.27];
const PITCH_MUL: readonly [number, number, number] = [0.1, 0.11, 0.15];
const PITCH_LIFT: readonly [number, number, number] = [0.1, 0.11, 0.15];
/** The lift row of the palette stores lift x this (8 bits: up to 0.5). */
const LIFT_SCALE = 2;
/** Babylon's MaterialPluginEvent.Created (an internal enum; the value is
 *  what its own RegisterMaterialPlugin masks the observable with). */
const MATERIAL_CREATED = 1;
/** Seconds a room takes to change its light. */
const EASE_S = 0.5;
/** Materials that are never a room's surface: the settlement kit and the
 *  country round the building (outside every room anyway — this only spares
 *  them the sample), an open court's paving (the sky's to light), the item
 *  glints (a marker must read in the dark), Babylon's fallback. */
const SKIP_MATERIAL =
  /^(mat:kit:|mat:terrain|mat:understory|mat:millBlades|mat:spires|mat:faithDomes|mat:floor:open:|glint|default material$)/;
/** The room map's marker for open air while it is drawn (never a room's). */
const OPEN_AIR = 255;
/** How far a room's map grows past its ring over empty cells: the thickest
 *  wall (a tall castle's outer wall stands centred on the ring). */
const WALL_GROW = 1.0;
/** Metres the sample is pushed out along a face's normal. */
const NORMAL_PUSH = 0.25;
/** The map's finest cell, and its largest side. */
const MIN_CELL = 0.12;
const MAX_TEXELS = 640;

const lum = (r: number, g: number, b: number): number => 0.2126 * r + 0.7152 * g + 0.0722 * b;

/** What a room's surfaces are lit by besides its lights: the hemispheric
 *  fill and the ambient floor, as one luminance. */
function fillOf(s: Readonly<AtmosState>): number {
  return s.skyIntensity * lum(s.skyUp.r, s.skyUp.g, s.skyUp.b) + lum(s.ambient.r, s.ambient.g, s.ambient.b);
}

interface RoomState {
  level: RoomLevel | null;
  /** Its light is BORROWED (a cell lit through its grille by the gaol
   *  passage's torch, backend light_state._lend): a dim borrowed room is
   *  candlelight by day as by night — it has no window for the day to fill. */
  borrowed?: boolean;
  /** mul r, g, b, then lift r, g, b — as drawn this frame (eased). */
  cur: number[];
}

interface StoreyMap {
  tex: RawTexture;
  /** Room id -> palette index (1..255). */
  index: Map<string, number>;
  x0: number;
  z0: number;
  w: number;
  h: number;
}

export class RoomDarkness {
  private readonly rooms = new Map<string, DarkRoom>();
  private readonly state = new Map<string, RoomState>();
  private readonly maps = new Map<number, StoreyMap>();
  private readonly palette: RawTexture;
  /** Row 0: each room's multiplier; row 1: its lift (x LIFT_SCALE). */
  private readonly paletteData = new Uint8Array(256 * 2 * 4);
  private readonly blank: RawTexture;
  private storey: number | null = null;
  /** The night-vision room (setSeer) and the last frame's `rel`. */
  private seer: string | null = null;
  private rel = 1;
  private map: StoreyMap | null = null;
  private on = false;
  private dirty = true;
  private readonly bounds: { x0: number; z0: number; x1: number; z1: number };
  private readonly nightFill: number;
  private readonly tick: Observer<Scene>;
  private readonly matAdded: Observer<Material>;
  private readonly plugins: RoomDarkPlugin[] = [];

  constructor(private readonly scene: Scene, rooms: readonly DarkRoom[], private readonly opts: RoomDarkOpts) {
    let x0 = Infinity;
    let z0 = Infinity;
    let x1 = -Infinity;
    let z1 = -Infinity;
    for (const r of rooms) {
      this.rooms.set(r.id, r);
      for (const [x, z] of r.ring) {
        x0 = Math.min(x0, x);
        z0 = Math.min(z0, z);
        x1 = Math.max(x1, x);
        z1 = Math.max(z1, z);
      }
    }
    if (!Number.isFinite(x0)) {
      x0 = z0 = 0;
      x1 = z1 = 1;
    }
    // A margin of empty (index 0) cells all round: the map's edge texels are
    // what a clamped sample outside it reads.
    this.bounds = { x0: x0 - 1, z0: z0 - 1, x1: x1 + 1, z1: z1 + 1 };
    this.whitePalette(null);
    this.palette = RawTexture.CreateRGBATexture(
      this.paletteData, 256, 2, scene, false, false, Constants.TEXTURE_NEAREST_SAMPLINGMODE,
    );
    this.palette.name = 'roomDark:palette';
    this.palette.wrapU = this.palette.wrapV = Constants.TEXTURE_CLAMP_ADDRESSMODE;
    this.blank = RawTexture.CreateRGBATexture(
      new Uint8Array([0, 0, 0, 255]), 1, 1, scene, false, false, Constants.TEXTURE_NEAREST_SAMPLINGMODE,
    );
    this.blank.name = 'roomDark:blank';
    // The fill a room has at deep night — what a dark room is measured
    // against whatever the hour (1 March, midnight: the table's night key).
    this.nightFill = Math.max(1e-3, fillOf(dressForMinute(0, { tier: 'interior', indoor: true }, null)));
    this.tick = scene.onBeforeRenderObservable.add(() => this.step());
    // Every material made from here on is BORN with the plugin: attached on
    // Babylon's own plugin hook (Material.OnEventObservable, `Created` — the
    // moment RegisterMaterialPlugin's global plugins, the detail map among
    // them, are attached), before anything can compile it. Attached any
    // later — a material made inside a frame is compiled in that frame — the
    // plugin would force a second compile, and a parallel compile dropped
    // half-way is a GL warning per program.
    this.matAdded = BabylonMaterial.OnEventObservable.add((m) => {
      if (m.getScene() === this.scene) this.attach(m);
    }, MATERIAL_CREATED);
  }

  /** Give one material the plugin, if it can be a room surface (see the
   *  header). A material that ignores lights is skipped at bind time instead
   *  (`disableLighting` is often set after construction). */
  attach(m: Material): void {
    if (!(m instanceof StandardMaterial) || this.disposed) return;
    if (SKIP_MATERIAL.test(m.name)) return;
    if (m.pluginManager?.getPlugin('RoomDark')) return;
    this.plugins.push(new RoomDarkPlugin(m, this));
  }

  private disposed = false;

  /** The storey on show (null: none — the roof view, where no room is). */
  setStorey(level: number | null): void {
    if (level === this.storey) return;
    this.storey = level;
    this.map = level === null ? null : this.mapFor(level);
    this.dirty = true;
  }

  /** A room's light level (null: unknown — drawn as it always was). */
  setLevel(roomId: string, level: RoomLevel | string | null | undefined, borrowed = false): void {
    const lv = (['pitch', 'dark', 'dim', 'lit', 'bright'] as const).includes(level as RoomLevel)
      ? (level as RoomLevel)
      : null;
    const st = this.state.get(roomId);
    if (st) {
      st.level = lv;
      st.borrowed = borrowed;
    } else {
      this.state.set(roomId, { level: lv, borrowed, cur: [1, 1, 1, 0, 0, 0] });
    }
    this.dirty = true;
  }

  /**
   * NIGHT VISION (bugs/triaged/20261120-113843-vampires-should-get-night-vision):
   * the room a vampire lord stands in, seen as if by a candle only he holds.
   * Its OWN level (the building's reading, never the server's lift for his
   * eyes) stays the room's; if that is dark or pitch it is drawn as a dim
   * room at deep night, measured against the night's fill as dark and pitch
   * are, so a windowless cellar at noon is dark, not lit wall to wall.
   * null: nobody's.
   */
  setSeer(roomId: string | null): void {
    if (roomId === this.seer) return;
    this.seer = roomId;
    this.dirty = true;
  }

  /**
   * What the seer's unseen candle is scaled by so its pool survives the
   * room's multiply: 1/rel while his room is on show and drawn as a seer's
   * (its tint is DIM_MUL x rel, so candle x 1/rel x tint = a night candle in
   * a dim room, at any hour); 1 otherwise. Capped: the boosted light also
   * reaches an undimmed room's floor through a doorway.
   */
  seerGain(): number {
    const st = this.seer ? this.state.get(this.seer) : undefined;
    if (!this.seer || !st || !this.map?.index.has(this.seer)) return 1;
    if (st.level !== 'dark' && st.level !== 'pitch') return 1;
    return Math.min(6, 1 / this.rel);
  }

  /** Forget every level (a read with no light in it): all rooms as ever. */
  clearLevels(): void {
    for (const st of this.state.values()) st.level = null;
    this.dirty = true;
  }

  // ---- what the plugin binds -------------------------------------------------

  /** The storey's room map, or a blank one. */
  get indexTexture(): RawTexture {
    return this.map?.tex ?? this.blank;
  }

  get paletteTexture(): RawTexture {
    return this.palette;
  }

  /** x0, z0, 1/w, 1/h of the map. */
  mapRect(): [number, number, number, number] {
    const m = this.map;
    return m ? [m.x0, m.z0, 1 / m.w, 1 / m.h] : [0, 0, 1, 1];
  }

  /** yLo, yHi, on (0/1), the normal push. */
  band(): [number, number, number, number] {
    if (!this.map || this.storey === null || !this.on) return [0, 0, 0, NORMAL_PUSH];
    const [lo, hi] = this.opts.band(this.storey);
    return [lo, hi, 1, NORMAL_PUSH];
  }

  /** For the bench's eval: each room on the storey, its level and tint. */
  debug(): Record<string, unknown> {
    const rooms: Record<string, unknown> = {};
    for (const [id, idx] of this.map?.index ?? []) {
      const st = this.state.get(id);
      rooms[id] = { idx, level: st?.level ?? null, tint: st?.cur.map((v) => +v.toFixed(3)) };
    }
    return {
      storey: this.storey,
      on: this.on,
      plugins: this.plugins.length,
      map: this.map ? { w: this.map.w, h: this.map.h, px: this.map.tex.getSize() } : null,
      rooms,
    };
  }

  dispose(): void {
    this.disposed = true;
    this.scene.onBeforeRenderObservable.remove(this.tick);
    BabylonMaterial.OnEventObservable.remove(this.matAdded);
    for (const m of this.maps.values()) m.tex.dispose();
    this.maps.clear();
    this.palette.dispose();
    this.blank.dispose();
  }

  // ---- internals -------------------------------------------------------------

  /**
   * A room's look for its level under the light the scene has now. Dim is
   * candlelight only after dark (by day a dim room is a room with small
   * windows, and looks as it always did). Dark and pitch are measured
   * against the NIGHT's fill (`rel`), so a windowless cellar at noon is as
   * dark as a snuffed chamber at midnight; their lift is absolute.
   */
  private target(level: RoomLevel | null, night: number, rel: number, out: number[], seer = false): void {
    out[3] = out[4] = out[5] = 0;
    if (seer && (level === 'dark' || level === 'pitch')) {
      // A dim room at deep night under the night's fill (setSeer): no cold
      // lift, the shapes past his candle in its own warm shadow.
      for (let i = 0; i < 3; i++) out[i] = DIM_MUL[i] * rel;
      return;
    }
    if (level === 'dim') {
      for (let i = 0; i < 3; i++) out[i] = 1 + (DIM_MUL[i] - 1) * night;
      return;
    }
    if (level === 'dark' || level === 'pitch') {
      const mul = level === 'dark' ? DARK_MUL : PITCH_MUL;
      const lift = level === 'dark' ? DARK_LIFT : PITCH_LIFT;
      for (let i = 0; i < 3; i++) {
        out[i] = mul[i] * rel;
        out[i + 3] = lift[i];
      }
      return;
    }
    out[0] = out[1] = out[2] = 1;
  }

  private readonly scratch: number[] = [1, 1, 1, 0, 0, 0];

  /** Every index white (multiplier 1, no lift), save those in `keep`. */
  private whitePalette(keep: Set<number> | null): void {
    for (let i = 0; i < 256; i++) {
      if (keep?.has(i)) continue;
      this.paletteData.set([255, 255, 255, 255], i * 4);
      this.paletteData.set([0, 0, 0, 255], (256 + i) * 4);
    }
  }

  private step(): void {
    const map = this.map;
    if (!map) {
      this.on = false;
      return;
    }
    const at = atmosphereOf(this.scene);
    const night = Math.min(1, Math.max(0, at?.state.night ?? 0));
    const fill = at ? fillOf(at.state) : this.nightFill;
    const rel = Math.min(1, Math.max(0.04, this.nightFill / Math.max(1e-3, fill)));
    this.rel = rel;
    const dt = Math.min(0.1, this.scene.getEngine().getDeltaTime() / 1000);
    const k = Math.min(1, dt / EASE_S);
    let any = false;
    let changed = this.dirty;
    this.dirty = false;
    for (const [id, idx] of map.index) {
      const st = this.state.get(id);
      const tgt = this.scratch;
      this.target(st?.level ?? null, st?.borrowed && st.level === 'dim' ? 1 : night, rel, tgt, id === this.seer);
      if (!st) continue;
      let moved = false;
      for (let i = 0; i < 6; i++) {
        const d = tgt[i] - st.cur[i];
        if (d === 0) continue;
        // A straight ramp: the whole way from lit to pitch in EASE_S, so a
        // candle struck brings the room up over half a second (the lift,
        // a tenth the size, over the same half second).
        st.cur[i] += Math.sign(d) * Math.min(Math.abs(d), i < 3 ? k : k * 0.1);
        moved = true;
      }
      if (moved) changed = true;
      if (st.cur[0] < 0.999 || st.cur[1] < 0.999 || st.cur[2] < 0.999
          || st.cur[3] + st.cur[4] + st.cur[5] > 0.001) {
        any = true;
      }
      if (moved || changed) {
        const o = idx * 4;
        const l = (256 + idx) * 4;
        for (let i = 0; i < 3; i++) {
          this.paletteData[o + i] = Math.round(Math.min(1, st.cur[i]) * 255);
          this.paletteData[l + i] = Math.round(Math.min(1, st.cur[i + 3] * LIFT_SCALE) * 255);
        }
      }
    }
    if (changed) {
      // The storey's rooms were written above; every other index is white.
      this.whitePalette(new Set(map.index.values()));
      this.palette.update(this.paletteData);
    }
    this.on = any;
  }

  /** The storey's room map, rasterised once and kept. */
  private mapFor(level: number): StoreyMap {
    const hit = this.maps.get(level);
    if (hit) return hit;
    const { x0, z0, x1, z1 } = this.bounds;
    const spanX = x1 - x0;
    const spanZ = z1 - z0;
    const cell = Math.max(MIN_CELL, spanX / MAX_TEXELS, spanZ / MAX_TEXELS);
    const w = Math.max(1, Math.ceil(spanX / cell));
    const h = Math.max(1, Math.ceil(spanZ / cell));
    const data = new Uint8Array(w * h * 4);
    for (let i = 0; i < w * h; i++) data[i * 4 + 3] = 255;
    const index = new Map<string, number>();
    const here = [...this.rooms.values()]
      .filter((r) => r.level === level && r.ring.length >= 3)
      .sort((a, b) => (a.outdoor === b.outdoor ? (a.id < b.id ? -1 : a.id > b.id ? 1 : 0) : a.outdoor ? 1 : -1));
    const fill = (ring: [number, number][], idx: number): void => {
      let rx0 = Infinity;
      let rz0 = Infinity;
      let rx1 = -Infinity;
      let rz1 = -Infinity;
      for (const [x, z] of ring) {
        rx0 = Math.min(rx0, x);
        rz0 = Math.min(rz0, z);
        rx1 = Math.max(rx1, x);
        rz1 = Math.max(rz1, z);
      }
      const i0 = Math.max(0, Math.floor((rx0 - x0) / cell));
      const i1 = Math.min(w - 1, Math.ceil((rx1 - x0) / cell));
      const j0 = Math.max(0, Math.floor((rz0 - z0) / cell));
      const j1 = Math.min(h - 1, Math.ceil((rz1 - z0) / cell));
      for (let j = j0; j <= j1; j++) {
        const pz = z0 + (j + 0.5) * cell;
        for (let i = i0; i <= i1; i++) {
          const px = x0 + (i + 0.5) * cell;
          if (pointInRing(px, pz, ring)) data[(j * w + i) * 4] = idx;
        }
      }
    };
    for (const r of here) {
      if (r.outdoor) {
        // Open to the sky: marked, so no room's wall is grown into it.
        fill(r.ring, OPEN_AIR);
        continue;
      }
      if (index.size >= OPEN_AIR - 1) continue;
      const idx = index.size + 1;
      index.set(r.id, idx);
      if (!this.state.has(r.id)) this.state.set(r.id, { level: null, cur: [1, 1, 1, 0, 0, 0] });
      fill(r.ring, idx);
    }
    // THE WALLS ROUND A ROOM ARE THE ROOM'S. A keep's outer and court walls
    // stand centred on the ring, half of them outside it, and a room's map
    // stopped at the ring: a pitch cellar at noon kept a daylit rim round it.
    // Each room is grown out over the empty cells beside it, as far as a
    // wall is thick — never into another room, never into a court. Only room
    // surfaces carry the plugin (the country round the building does not),
    // and the keep's outer face is the sky's (the skin), so the growth
    // reaches walls, sills and door frames alone.
    let frontier: number[] = [];
    for (let k = 0; k < w * h; k++) {
      const v = data[k * 4];
      if (v > 0 && v < OPEN_AIR) frontier.push(k);
    }
    const steps = Math.ceil(WALL_GROW / cell);
    for (let step = 0; step < steps && frontier.length > 0; step++) {
      const next: number[] = [];
      for (const k of frontier) {
        const v = data[k * 4];
        const i = k % w;
        const j = (k - i) / w;
        const nb = [i > 0 ? k - 1 : -1, i < w - 1 ? k + 1 : -1, j > 0 ? k - w : -1, j < h - 1 ? k + w : -1];
        for (const n of nb) {
          if (n < 0 || data[n * 4] !== 0) continue;
          data[n * 4] = v;
          next.push(n);
        }
      }
      frontier = next;
    }
    // A court reads as no room at all.
    for (let k = 0; k < w * h; k++) if (data[k * 4] === OPEN_AIR) data[k * 4] = 0;
    const tex = RawTexture.CreateRGBATexture(
      data, w, h, this.scene, false, false, Constants.TEXTURE_NEAREST_SAMPLINGMODE,
    );
    tex.name = `roomDark:map:${level}`;
    tex.wrapU = tex.wrapV = Constants.TEXTURE_CLAMP_ADDRESSMODE;
    const out: StoreyMap = { tex, index, x0, z0, w: w * cell, h: h * cell };
    this.maps.set(level, out);
    return out;
  }
}

/**
 * The plugin every room surface carries: sample the room map under the
 * fragment (pushed out along the face's normal), look the room's tint up in
 * the palette, multiply. Written for both shader languages, like the keep's
 * skin (render/shellSkin.ts), and after it (priority 300 > 220), so the skin's
 * outdoor face can be left out.
 */
export class RoomDarkPlugin extends MaterialPluginBase {
  constructor(material: Material, private readonly ctrl: RoomDarkness) {
    super(material, 'RoomDark', 300, { ROOMDARK: false }, false);
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }

  override getClassName(): string {
    return 'RoomDarkPlugin';
  }

  override isCompatible(_shaderLanguage: ShaderLanguage): boolean {
    return true;
  }

  override isReadyForSubMesh(_defines: MaterialDefines, _scene: Scene, _engine: AbstractEngine): boolean {
    return this.ctrl.indexTexture.isReady() && this.ctrl.paletteTexture.isReady();
  }

  override prepareDefinesBeforeAttributes(defines: MaterialDefines): void {
    defines['ROOMDARK'] = true;
  }

  override getSamplers(samplers: string[]): void {
    samplers.push('rdIndex', 'rdPalette');
  }

  override getActiveTextures(activeTextures: BaseTexture[]): void {
    activeTextures.push(this.ctrl.indexTexture, this.ctrl.paletteTexture);
  }

  override hasTexture(texture: BaseTexture): boolean {
    return texture === this.ctrl.indexTexture || texture === this.ctrl.paletteTexture;
  }

  override getUniforms(_shaderLanguage?: ShaderLanguage) {
    return {
      ubo: [
        { name: 'rdMap', size: 4, type: 'vec4' },
        { name: 'rdBand', size: 4, type: 'vec4' },
      ],
      fragment: 'uniform vec4 rdMap;\nuniform vec4 rdBand;\n',
    };
  }

  override bindForSubMesh(uniformBuffer: UniformBuffer, _scene: Scene, _engine: AbstractEngine, _subMesh: SubMesh): void {
    const [x0, z0, iw, ih] = this.ctrl.mapRect();
    const [lo, hi, on, push] = this.ctrl.band();
    // A material that ignores lights (a presence cue, a highlight — often set
    // after it was made) is a marker, not a surface: never dimmed.
    const lights = !(this._material as StandardMaterial).disableLighting;
    uniformBuffer.updateFloat4('rdMap', x0, z0, iw, ih);
    uniformBuffer.updateFloat4('rdBand', lo, hi, lights ? on : 0, push);
    uniformBuffer.setTexture('rdIndex', this.ctrl.indexTexture);
    uniformBuffer.setTexture('rdPalette', this.ctrl.paletteTexture);
  }

  override getCustomCode(shaderType: string, shaderLanguage?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    if (shaderType !== 'fragment') return null;
    const LIFT_INV = (1 / LIFT_SCALE).toFixed(4);
    if (shaderLanguage === ShaderLanguage.WGSL) {
      return {
        CUSTOM_FRAGMENT_DEFINITIONS: `var rdIndexSampler: sampler;
var rdIndex: texture_2d<f32>;
var rdPaletteSampler: sampler;
var rdPalette: texture_2d<f32>;`,
        CUSTOM_FRAGMENT_BEFORE_FOG: `
if (uniforms.rdBand.z > 0.5) {
  var rdP: vec3f = fragmentInputs.vPositionW;
#ifdef NORMAL
  let rdN: vec3f = normalize(fragmentInputs.vNormalW);
  rdP = vec3f(rdP.x + rdN.x * uniforms.rdBand.w, rdP.y, rdP.z + rdN.z * uniforms.rdBand.w);
#endif
  let rdUv: vec2f = (rdP.xz - uniforms.rdMap.xy) * uniforms.rdMap.zw;
  let rdI: f32 = floor(textureSampleLevel(rdIndex, rdIndexSampler, rdUv, 0.0).r * 255.0 + 0.5);
  var rdT: vec3f = textureSampleLevel(rdPalette, rdPaletteSampler, vec2f((rdI + 0.5) / 256.0, 0.25), 0.0).rgb;
  var rdL: vec3f = textureSampleLevel(rdPalette, rdPaletteSampler, vec2f((rdI + 0.5) / 256.0, 0.75), 0.0).rgb * ${LIFT_INV};
  let rdY: f32 = fragmentInputs.vPositionW.y;
  var rdIn: f32 = step(uniforms.rdBand.x, rdY) * step(rdY, uniforms.rdBand.y);
#ifdef SHELLSKIN
  rdIn = rdIn * (1.0 - fragmentInputs.vSkinF);
#endif
  rdT = mix(vec3f(1.0), rdT, rdIn);
  rdL = rdL * rdIn;
  color = vec4f(color.rgb * rdT + baseColor.rgb * rdL, color.a);
}`,
      };
    }
    return {
      CUSTOM_FRAGMENT_DEFINITIONS: `uniform sampler2D rdIndex;
uniform sampler2D rdPalette;`,
      CUSTOM_FRAGMENT_BEFORE_FOG: `
if (rdBand.z > 0.5) {
  vec3 rdP = vPositionW;
#ifdef NORMAL
  vec3 rdN = normalize(vNormalW);
  rdP.xz += rdN.xz * rdBand.w;
#endif
  vec2 rdUv = (rdP.xz - rdMap.xy) * rdMap.zw;
  float rdI = floor(texture2D(rdIndex, rdUv).r * 255.0 + 0.5);
  vec3 rdT = texture2D(rdPalette, vec2((rdI + 0.5) / 256.0, 0.25)).rgb;
  vec3 rdL = texture2D(rdPalette, vec2((rdI + 0.5) / 256.0, 0.75)).rgb * ${LIFT_INV};
  float rdIn = step(rdBand.x, vPositionW.y) * step(vPositionW.y, rdBand.y);
#ifdef SHELLSKIN
  rdIn *= 1.0 - vSkinF;
#endif
  rdT = mix(vec3(1.0), rdT, rdIn);
  rdL *= rdIn;
  color.rgb = color.rgb * rdT + baseColor.rgb * rdL;
}`,
    };
  }
}
