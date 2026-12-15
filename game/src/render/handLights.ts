import { type Scene, Vector3 } from '@babylonjs/core';
import { atmosphereOf } from './atmosphere';
import { FlameField, type FireLights, type FlameKind, type FlameSource } from './flames';
import type { Wisp } from './wisps';

/**
 * THE LIGHT IN A HAND (the room lighting epic) — moved out of InteriorTier so
 * the town carries the same light as the keep (bug 20261202-220725 "my
 * lantern is not visible outside": the settlement tier had no carried light
 * at all). ONE system, two hosts: the keep (InteriorTier) and the streets
 * (SettlementTier), each handing in what differs — the floor under a body,
 * the fire lights' pool, whether the sky is open, the outdoor look.
 *
 * The lord's own lit candle, lantern or torch — /api/light/carried at
 * entry, the satchel's `sovereign:carried-light`, and every room read's
 * `light.held`, which also notices a candle that burnt down — and the
 * candle or torch a soul carries in with them after dark (the roster's
 * `carries_light`: light_state.presence_carries, the very rule the room's
 * level was scored with) burn at hand height, each over a pool on the
 * floor that walks with them. Their own small flame field: these move on
 * every frame, and the fittings' field is rebuilt only when a fitting
 * changes. The lord's light also takes the fire lights' FIRST slot
 * (FireLights.setCarried), so the real light walks with him too. A shape
 * in the dark carries nothing: a soul with a light is not a shape.
 *
 * NIGHT VISION (bugs/triaged/20261120-113843-vampires-should-get-night-vision):
 * a vampire lord sees as if he held a candle no-one else can see — the
 * fire lights' carried slot at his breast, never a FlameField flame (no
 * visible light) and never a new scene light (LIGHT_CAP / the WebGPU
 * uniform limit: one more light blacks out the frame). Gated on his
 * room's OWN darkness (the host's `seer`) — `light.level` is already lifted
 * by the server's candle weight for him — or the open air at night, so a
 * lit hall keeps its single fire slot for its own flames.
 */

/** How far below the crown the flame burns, as a share of the body's
 *  height: a candle held at the breast, a lantern hung from the hand, a
 *  torch raised. */
const HAND_DROP: Record<string, number> = { candle: 0.4, lantern: 0.55, torch: 0.2 };

export const asHeldLight = (k: string | null | undefined): FlameKind | null =>
  k === 'candle' || k === 'lantern' || k === 'torch' ? k : null;

/** Dusk to dark, 0..1: the share of the night the fire lights burn by. */
export function nightRamp(scene: Scene): number {
  return Math.min(1, Math.max(0, ((atmosphereOf(scene)?.state.night ?? 0) - 0.2) / 0.5));
}

/** The fire lights' gain: by day they burn at a third — a candle in a sunlit
 *  room lights nothing much. */
export function fireGainOf(scene: Scene): number {
  return 0.3 + 0.7 * nightRamp(scene);
}

export interface HandLightsHost {
  /** The real lights' pool (its first slot is the carried light's), or a
   *  maker given the hand field (a host with no flames of its own). */
  fireLights: FireLights | ((hand: FlameField) => FireLights);
  /** The floor (or ground) under a body at (x, z). */
  floorAt: (x: number, z: number) => number;
  /** The lord's own body, when it stands in the scene. */
  player: () => Wisp | null | undefined;
  /** Nothing in his hand is drawn (the keep's spotlight mode). */
  off?: () => boolean;
  vampire: () => boolean;
  /** His room is dark of itself and nobody's light lifts it past dim. */
  seer?: () => boolean;
  /** He stands under the sky (the night, not his room, gates the unseen candle). */
  openAir: () => boolean;
  /** Every frame: the unseen candle burns (or not). */
  onUnseen?: (unseen: boolean) => void;
  /** A carrier's body (by character id), and whether he is only a shape. */
  bodyOf?: (cid: string) => Wisp | null | undefined;
  hidden?: (cid: string) => boolean;
  /** OUT OF DOORS: the flame's look (render/settlementGlow) and its pool's
   *  lift over the ground. Absent: the room's look. */
  look?: (kind: FlameKind) => { fields: Partial<FlameSource>; lift: number };
}

export interface HandLights {
  readonly field: FlameField;
  readonly fireLights: FireLights;
  /** What a read says is in his hand (null: nothing lit). */
  setHeld(k: string | null | undefined): void;
  /** Who carries a light into his sight (the roster's `carries_light`). */
  setCarriers(npcs: readonly { id: string; silhouette?: boolean | null; carries_light?: string | null }[]): void;
  /** Read his light now and follow the satchel's `sovereign:carried-light`;
   *  `onChange` runs after each lighting or putting out. */
  follow(api: { carriedLight(): Promise<{ carried: { light?: string } | null }> }, onChange?: () => void): void;
}

export function installHandLights(scene: Scene, host: HandLightsHost): HandLights {
  const handFlames = new FlameField(scene, 'handFlames');
  scene.onDisposeObservable.add(() => handFlames.dispose());
  // Reachable for the bench's --eval and probes.
  Object.assign((scene.metadata ??= {}), { handFlames });
  const fireLights = typeof host.fireLights === 'function' ? host.fireLights(handFlames) : host.fireLights;
  let heldKind: FlameKind | null = null;
  const carriers = new Map<string, FlameKind>();
  /** The kind each drawn hand flame was built as (a change rebuilds it). */
  const handKinds = new Map<string, FlameKind>();
  /** Out of doors: the least on-screen size each was built with (a change rebuilds it in place). */
  const handMins = new Map<string, number>();
  const handShown = new Set<string>();
  const handAt = new Vector3();
  const carryAt = { x: 0, y: 0, z: 0 };
  const off = (): boolean => host.off?.() ?? false;
  const placeHand = (id: string, w: Wisp | null | undefined, kind: FlameKind): boolean => {
    if (!w || !w.root.isEnabled() || !w.core.isEnabled()) return false;
    // A body laid down has set its light by: nothing burns in a sleeper's
    // hand, under the bedclothes or through the floor.
    if (w.pose === 'rest') return false;
    const root = w.root;
    const yaw = root.rotation.y;
    const h = w.heightM > 0.5 ? w.heightM : 1.7;
    const crown = w.head ? w.head.getAbsolutePosition().y : root.position.y + h;
    // Out to the side and a little ahead: the figure faces +Z turned by yaw.
    const side = kind === 'lantern' ? 0.3 : 0.24;
    const ahead = kind === 'torch' ? 0.1 : 0.2;
    const floorY = host.floorAt(root.position.x, root.position.z);
    handAt.set(
      root.position.x + Math.cos(yaw) * side + Math.sin(yaw) * ahead,
      Math.max(floorY + 0.35, crown - h * HAND_DROP[kind]),
      root.position.z - Math.sin(yaw) * side + Math.cos(yaw) * ahead,
    );
    const look = host.look?.(kind);
    const poolY = look ? host.floorAt(handAt.x, handAt.z) + look.lift : floorY;
    // (12-02) Out of doors the least size on screen rides the dusk, as the street's own lights come out only in the
    // dark (settlementGlow outdoorLit): at noon a carried lantern is its real small self, not a warm dot over the
    // lord. The fire lights' own ramp (nightRamp), in eighths: a rebuild a step, never a frame.
    const minAngle = look?.fields.minAngle ? (look.fields.minAngle * Math.round(nightRamp(scene) * 8)) / 8 : 0;
    const kindChanged = handKinds.get(id) !== kind;
    if (kindChanged || handMins.get(id) !== minAngle) {
      // A new kind starts unlit and catches; the same flame re-sized keeps its burn (FlameField.add on a live id).
      if (kindChanged) handFlames.remove(id);
      handFlames.add({
        id, x: handAt.x, y: handAt.y, z: handAt.z, kind, floorY: poolY,
        // A servant's candle a shade smaller than the lord's in his hand.
        scale: id === 'hand:player' ? 1 : 0.9,
        lit: false,
        ...look?.fields,
        ...(look ? { minAngle } : {}),
      });
      handKinds.set(id, kind);
      handMins.set(id, minAngle);
    } else {
      handFlames.move(id, handAt.x, handAt.y, handAt.z, poolY);
    }
    // Catches over a breath when it first appears (FlameField's ease).
    handFlames.setLit(id, true);
    handShown.add(id);
    return true;
  };
  scene.onBeforeRenderObservable.add(() => {
    handShown.clear();
    const pw = host.player() ?? null;
    const held = heldKind && !off() && placeHand('hand:player', pw, heldKind);
    if (held) {
      carryAt.x = handAt.x;
      carryAt.y = handAt.y + 0.12;
      carryAt.z = handAt.z;
    }
    // A real light in his hand wins; the unseen candle only stands in for none.
    const unseen = !held && !heldKind && host.vampire() && !off()
      && !!pw && pw.root.isEnabled() && pw.core.isEnabled()
      && ((host.seer?.() ?? false) || (host.openAir() && (atmosphereOf(scene)?.state.night ?? 0) > 0.2));
    if (unseen && pw) {
      const h = pw.heightM > 0.5 ? pw.heightM : 1.7;
      const crown = pw.head ? pw.head.getAbsolutePosition().y : pw.root.position.y + h;
      carryAt.x = pw.root.position.x;
      carryAt.y = Math.max(host.floorAt(pw.root.position.x, pw.root.position.z) + 0.35, crown - h * HAND_DROP.candle);
      carryAt.z = pw.root.position.z;
    }
    host.onUnseen?.(unseen);
    fireLights.setCarried(held || unseen ? carryAt : null, held ? (heldKind ?? 'candle') : 'candle');
    for (const [cid, kind] of carriers) {
      if (host.hidden?.(cid)) continue;
      placeHand(`hand:${cid}`, host.bodyOf?.(cid), kind);
    }
    // Put out, walked off, or on a storey not on show: gone.
    for (const id of handKinds.keys()) {
      if (handShown.has(id)) continue;
      handFlames.remove(id);
      handKinds.delete(id);
      handMins.delete(id);
    }
  });
  return {
    field: handFlames,
    fireLights,
    setHeld: (k) => {
      heldKind = asHeldLight(k);
    },
    setCarriers: (npcs) => {
      carriers.clear();
      for (const n of npcs) {
        if (n.silhouette === true) continue;
        const k = asHeldLight(n.carries_light);
        if (k) carriers.set(n.id, k);
      }
    },
    follow: (api, onChange) => {
      void api.carriedLight()
        .then((c) => {
          if (!scene.isDisposed) heldKind = asHeldLight(c.carried?.light);
        })
        .catch(() => undefined);
      // Lit or put out from the satchel (or burnt down: HUDBar's re-read
      // dispatches it too): the flame at once, and the host's follow-up.
      let carryRead: number | undefined;
      const onCarried = (e: Event): void => {
        const c = (e as CustomEvent<{ carried?: { light?: string } | null }>).detail?.carried ?? null;
        heldKind = asHeldLight(c?.light);
        if (!onChange) return;
        window.clearTimeout(carryRead);
        carryRead = window.setTimeout(() => {
          if (!scene.isDisposed) onChange();
        }, 150);
      };
      window.addEventListener('sovereign:carried-light', onCarried);
      scene.onDisposeObservable.add(() => {
        window.clearTimeout(carryRead);
        window.removeEventListener('sovereign:carried-light', onCarried);
      });
    },
  };
}
