/**
 * THE KEEP'S BODY ENGINE (on-foot wave 2, P2.2a.1; PLAN_ON_FOOT: ONE system). The body applier
 * (applyBody and its halves), a contact staged, the lord's own acts (risePlayer, actAt, the deed
 * door, the floor), the drift healed, and the two turn appliers - a parley turn's staging
 * (`stageTurn`, once animateTurnMove), the act verdict's (`stageVerdict`) and the lord's act's
 * (`stagePlayerAct`) - moved out of InteriorTier VERBATIM so the street mounts the same code next
 * (P2.2a.2). Its other half, the held pairs, is sim/pairEngine.ts.
 *
 * ONE FACTORY, LATE-BOUND PAIR (R-W2 #0): the two halves call each other (eight pair symbols in
 * here, the applier throughout there), so createBodyEngine defines the body functions, then
 * builds the pair with them; every cross call happens at run time, after construction. Nothing
 * is called while the factory runs. Mutable state that crosses the boundary has ONE owner and an
 * accessor (`playerPosture`, `lastPlayerStation`, `pair.playerWalkedOff`, `pair.churnApplied`,
 * `pair.handYaw`), never a copy.
 *
 * THE ADAPTER (BodyHost) is read when called, never when made (the companionSteer rule): its
 * getters reach tier state declared after the engine is built. Keep-only members are OPTIONAL
 * (absent outdoors: the door branch is skipped, the cutaway / fittings / pallets untouched).
 * `floorY` is where G#5 enters: the keep passes markY, so on a wild host's open ground a body
 * sits, kneels and lies on the hill (under a roof markY IS levelY: nothing indoors moves).
 *
 * The moved bodies keep their InteriorTier indentation (four spaces inside the factory; the two
 * hook bodies their ten) so `git diff --color-moved` matches them line for line; a line that
 * changed is in the phase's moved-block map.
 */
import { Vector3 } from '@babylonjs/core';
import type { Wisp } from '../render/wisps';
import { poseFamily, type PoseKind } from '../render/pose';
import type { SpotManager, Station } from './SpotManager';
import type { WalkMeter } from './WalkMeter';
import type { CompanionSteer } from './companionSteer';
import { moodColour } from '../render/mood';
import { holdParleyFloor, holdWordsFor, openerInActiveParley } from '../core/parley';
import { watchDressing } from '../ui/WardrobePanel';
import { lastKnownHour } from '../core/timeBus';
import { performAct, type ActCall } from '../core/acts';
import { followMode } from '../core/followMode';
import type { WalkGate } from '../core/walkGate';
import type { TierContext } from '../core/SceneManager';
import type {
  ActResult, ActVerdict, ChatTurnPayload, ComposedToken, DoorWord, PlayerActPayload, RoomPayload,
} from '../net/BackendAPI';
import { BIND_RIGS, createPairEngine, lookStrength, pairPoint, type PairEngine } from './pairEngine';

/** A body's pose on the wire (a roster pose, an act result's pose). */
export type WireBody = {
  station_id?: string | null; kind?: string | null; verb?: string | null;
  ground?: string | null; on?: string | null;
  /** A kneel's hands (db/pose_book.KNEEL_MANNERS): 'pray' | 'homage' | null. */
  manner?: string | null;
} | null | undefined;

/** A room as the engine sees one (keep: a BuildingRoom; outdoors: the place itself). */
export interface BodyRoom { id: string; name: string; z_level: number }
/** The walking surface (keep: the tier's InteriorNav, method by method). */
export interface BodyNav {
  nearestFree(pos: Vector3, maxR?: number, opts?: { roomId?: string; minClear?: number; from?: Vector3 }): Vector3 | null;
  standNear?(target: Vector3, from: Vector3, desiredDist: number, opts?: {
    minDist?: number; maxDist?: number; roomId?: string;
    taken?: readonly { x: number; z: number }[]; preferFaceYaw?: number;
  }): Vector3;
  refine(from: Vector3, targets: Vector3[], roomId?: string): Vector3[];
  /** The room a point stands in; outdoors the place's id on open ground, never null there
   *  (heldWalkTo's swung place searches only "in the partner's own room"). */
  roomIdAt(pos: Vector3): string | null;
  slide(from: Vector3, to: Vector3): Vector3;
}
export interface BodyDoorEdge { to: string; x: number; z: number; stair?: boolean }
export type BodyDoorMoved = { to_room_id: string; status: DoorWord; bolted_by_you?: boolean };
/** The keep's doors (absent outdoors). A host's doors never come or go. */
export interface BodyDoors {
  readonly doorStateByPair: Map<string, DoorWord>;
  doorPairKey(a?: string, b?: string): string;
  readonly doorBoltByRoom: Map<string, 'yours' | 'far_side'>;
  readonly doorGraph: ReadonlyMap<string, BodyDoorEdge[]>;
  doorStandPoint(d: { x: number; z: number }, nearRoomId: string): Vector3 | null;
  applyDoorState(door: (BodyDoorMoved & { also?: BodyDoorMoved[] }) | null | undefined): void;
  roomDoorway(roomId: string | undefined): BodyDoorEdge | undefined;
  readonly walkedOut: Set<string>;
  walkToRoomAndEnter(room: BodyRoom, arriveAt: Vector3, opts?: { token?: number }): Promise<unknown>;
}
/** The rows the engine reads: the souls here, the lord's own block, the lord's room. */
export type BodyRoster = Pick<RoomPayload, 'npcs' | 'player' | 'player_room'>;
export interface BodyLive { wisp: Wisp; label: { isVisible: boolean; dispose(): void } | null }
export interface BodyHost {
  readonly api: TierContext['api'];
  readonly ui: TierContext['ui'];
  // who
  readonly roster: BodyRoster | null;
  readonly playerWisp: Wisp | null;
  readonly liveByCid: ReadonlyMap<string, BodyLive>;
  // the ground
  readonly spots: SpotManager;
  readonly nav: BodyNav;
  /** The floor's height at (x, z) on storey `level` (keep: markY - G#5). */
  floorY(x: number, z: number, level: number): number;
  /** How far above its ground a standing body's anchor is parked, by bind key ('player' = the
   *  lord). OPTIONAL: absent (the keep) every site keeps its own literal - 1.05 a soul and the
   *  floor under a lying body, 1.1 the lord where the site said so - byte for byte. The street's
   *  figures float at + 1.1 (a soul) and + 1.2 (the lord): without it an engine-staged street
   *  body sank 5-10 cm into the cobbles. */
  anchorOffset?(key: string): number;
  roomOf(roomId: string): BodyRoom | undefined;
  /** The room he counts as standing in for a floor click (keep: the room his travel is crossing
   *  INTO while it is in flight, else the server-confirmed room). OPTIONAL: absent (the street),
   *  roster.player_room. roster lags a step's travel, so a click back where he came from walked
   *  him locally there while the server took him on (seekers-loading C3, Carbon review). */
  hereRoomId?(): string | undefined;
  /** The room a floor click lands in (keep: roomAtFloor), and whether it is open air. */
  floorRoomAt(x: number, z: number): (BodyRoom & { openAir: boolean }) | undefined;
  readonly currentLevel: number;
  showClickMarker(pos: Vector3): void;
  // frame and camera
  /** A per-frame observer; returns its remover. */
  onFrame(fn: () => void): () => void;
  cameraEye(): Vector3 | null;
  // walking
  readonly walkMeter: WalkMeter;
  claimWalk(): number;
  walkIsCurrent(token: number): boolean;
  stopWalking(): boolean;
  readonly walkInFlight: boolean;
  armWalk: WalkGate['arm'];
  walkThenAct(roomId: string, stand: Vector3, fire: () => void, opts?: { face?: Vector3 }): void;
  walkSpeed(): number;
  readonly companions: CompanionSteer;
  holdLockOwns(cid: string): boolean;
  // state shared with other systems (read live)
  drawLooks(at: Vector3, strength: 'room' | 'near', exclude?: readonly (string | null | undefined)[]): void;
  postureDiffers(w: Wisp, kind: PoseKind, contact: { surfaceY?: number; faceYaw?: number } | undefined): boolean;
  courtesyHolding(cid: string): boolean;
  readonly courtesyHoldUntil: Map<string, number>;
  readonly fightDown: ReadonlyMap<string, PoseKind>;
  readonly departing: Set<string>;
  readonly spotlightMode: boolean;
  /** The lord is here (not looking in from afar). */
  readonly present: boolean;
  placeName(): string;
  /** Read the place again (keep: refreshRoster('keep')). */
  refresh(): Promise<unknown>;
  // keep-only, OPTIONAL (absent = no-op)
  focusPlayer?(p: Vector3): void;
  readonly roofView?: boolean;
  applyCutaway?(level: number): void;
  applyLevel?(): void;
  readonly litById?: Map<string, boolean>;
  readonly pallets?: { readonly matRolledById: Map<string, boolean>; placePallets(hour: number | null): void };
  readonly doors?: BodyDoors;
  assetById?(id: string): { local_x: number; local_y: number; z_level: number } | undefined;
  // the bout (P2.2b: stageBout is the engine's own now)
  /** A timer the tier clears when it goes (a bout's beat must not reach a disposed place). */
  boutTimer(fn: () => void, ms: number): void;
  /** She is a member of the lord's live talk now (keep: the roster's active_parley_members). */
  inTalk(cid: string): boolean;
  /** (w2+3 review Carbon C22) The place this host draws is gone (a scene switch): an act's answer
   *  landing after it posts nothing for his body there. Absent = never (the keep's own guards). */
  disposed?(): boolean;
  /** (w2+3 review Carbon C26) The name a soul here answers to, and the lord's: a turn's `emote_at`
   *  and winner are matched by them. Absent (the keep): the bodies' own pick tags and the roster. */
  nameOf?(cid: string): string | null;
  playerName?(): string | null;
}
/** What the pair half calls of the body half (createPairEngine's `body`). */
export interface BodyApi {
  floorKindOf(
    p: { station_id?: string | null; ground?: string | null; kind?: string | null; verb?: string | null }
      | null | undefined,
  ): PoseKind | null;
  readonly poseHolds: Map<string, number>;
  poseStale(cid: string, seq: number | undefined): boolean;
  bodyWisp(cid: string): Wisp | null;
  bodyClaim(cid: string, wire: WireBody): Station | null;
  readonly glideTok: Map<Wisp, object>;
  glideOnBed(w: Wisp, to: Vector3, ms?: number): Promise<boolean>;
  bedSeatOf(st: Station): Station['seat'];
  stationGeometry(st: Station, wire: WireBody, floorY: number): {
    pos: Vector3; kind: PoseKind; contact: { surfaceY: number; faceYaw: number };
  };
  applyBody(
    cid: string, wire: WireBody,
    opts?: { seq?: number; local?: boolean; kind?: PoseKind | null; landed?: () => void; stepOff?: boolean },
  ): boolean;
  turnStaleForPlayer(): boolean;
  playerPosture: PoseKind;
  risePlayer(o?: { stepOff?: boolean }): void;
  stageAtStation(cid: string, stationId: string, kind: string): void;
  stageOnBed(
    bed: { cid: string; station_id: string | null; ground?: string | null },
    partnerCid?: string | null, floorMover?: string | null,
  ): void;
}

/** Would setPosture(kind, contact) change anything this body holds? (BodyHost.postureDiffers:
 *  the street's; the keep's own copy, InteriorTier's postureDiffers, is the same test.) */
export function postureDiffers(
  w: Wisp, kind: PoseKind, contact: { surfaceY?: number; faceYaw?: number } | undefined,
): boolean {
  const st = w.postureState;
  const near = (a: number | null, b: number | null | undefined): boolean =>
    (a === null || a === undefined) ? (b === null || b === undefined)
      : (b !== null && b !== undefined && Math.abs(a - b) < 1e-3);
  return st.kind !== kind || !near(st.surfaceY, contact?.surfaceY) || !near(st.faceYaw, contact?.faceYaw);
}

export function createBodyEngine(host: BodyHost) {
    // Nothing below is CALLED while this factory runs (assert): the body functions are only
    // defined, the pair is built from them, and every cross call - `pair.*` here, `body.*`
    // there - happens when the tier calls in, after construction.
    let pair!: PairEngine;
    /** The lord's OWN floor walks in flight (doMoveToFloorPoint): the meter's
     *  posts say so (`own_walk`), so walking off a hold he just rose from is
     *  not swallowed by the server's grace for staging walks (bed-council
     *  R12: he walked across the room and she lay on, held). */
    let ownFloorWalks = 0;
    /** Where the latest of those walks is going (the keep's refused-step turnBack asks whether
     *  it heads into the room the door refused). Null when none is in flight. */
    let ownFloorDest: Vector3 | null = null;
    let armedFloorAt: Vector3 | null = null;
    /** Pay homage armed in a talk: the soul he kneels before, faced when it plays. */
    let armedHomageTo: string | null = null;
    /** ON THE BARE FLOOR (street-bodies): a body the server has sitting,
     *  kneeling or lying on the floor or ground itself (db/pose_book's floor
     *  hold with a `ground` noun) — no furnishing. Its posture, or null. The
     *  bed-seats law still holds: such a body is always set WITH a contact,
     *  the floor's own height. */
    const floorKindOf = (
      p: { station_id?: string | null; ground?: string | null; kind?: string | null; verb?: string | null }
        | null | undefined,
    ): PoseKind | null => {
      if (!p || p.station_id) return null;
      // A BARE KNEEL (act verb 'kneel', no ground noun — "I kneel before the
      // king") is a floor hold too: it claims no furnishing and folds the body
      // where it is. Without this placeLive never set the kneel posture on a
      // roster refresh (animateTurnMove carried its own fallback; placeLive had
      // none). A bare STAND is deliberately NOT a floor kind: every soul on her
      // feet carries kind 'stand', and calling that a floor hold would re-place
      // the whole room (npcDrifted) and fold the drift radius of every standing
      // body into a posture that is not theirs.
      if (!p.ground) return p.verb === 'kneel' || p.kind === 'kneel' ? 'kneel' : null;
      const k = p.kind ?? (p.verb === 'sit' ? 'seat' : p.verb === 'lie' ? 'rest'
        : p.verb === 'kneel' ? 'kneel' : null);
      return k === 'seat' || k === 'rest' || k === 'kneel' ? k : null;
    };

    // ——— THE APPLY PATH (body authority P2a) ———
    //
    // The SERVER owns semantics (which station slot a soul holds, her posture
    // family); the client owns geometry. In a live interior room `bodyClaim`
    // is the only semantic claim/release of SpotManager, and `bodySettle` the
    // only posture-family setter of the apply path; `applyBody` is the two
    // with the station's own geometry between (placeNpc, whose geometry is
    // richer, calls the halves itself).
    //
    // poseSeq: a per-soul stamp of her latest LOCAL action (a floor click, an
    // actAt, a staged parley turn). A reply requested under an older stamp
    // (a GET /api/room in flight across the action) is skipped for her; and
    // while the player's own act or stand awaits its answer (`holdPose`) no
    // roster re-books him — the server has not heard yet. The hold's end
    // stamps him again, so a roster asked during it is stale on arrival.
    let poseSeqN = 0;
    const poseSeq = new Map<string, number>();
    /** The stamp of her latest local ACTION only (a hold's end is none): an
     *  arrival posture or an act answer from before it is superseded. */
    const poseAct = new Map<string, number>();
    const poseHolds = new Map<string, number>();
    const bumpPose = (cid: string): number => {
      poseSeqN += 1;
      poseSeq.set(cid, poseSeqN);
      poseAct.set(cid, poseSeqN);
      return poseSeqN;
    };
    const holdPose = (cid: string, p: Promise<unknown>): void => {
      poseHolds.set(cid, (poseHolds.get(cid) ?? 0) + 1);
      void p.catch(() => undefined).finally(() => {
        const n = (poseHolds.get(cid) ?? 1) - 1;
        if (n > 0) poseHolds.set(cid, n);
        else poseHolds.delete(cid);
        poseSeqN += 1;
        poseSeq.set(cid, poseSeqN);
      });
    };
    /** The player's own stand, told to the server at once (/api/pose
     *  {stand:true}: P1c) — the act lane is single-flight and would drop it. */
    const sendStand = (): void =>
      holdPose('player', host.api.setPose(null, null, undefined, 0, undefined, false, true));
    const poseStale = (cid: string, seq: number | undefined): boolean =>
      poseHolds.has(cid) || (seq !== undefined && (poseSeq.get(cid) ?? 0) > seq);
    const bodyWisp = (cid: string): Wisp | null =>
      cid === 'player' ? host.playerWisp : (host.liveByCid.get(cid)?.wisp ?? null);
    /** applyBody's CLAIM half: the exact station the server names (slot and
     *  all), or none. A client squatter on it is stale (the book holds one
     *  body per place) and is let go — never the player, whose own apply
     *  owns him. A station this client cannot draw claims nothing. */
    const bodyClaim = (cid: string, wire: WireBody): Station | null => {
      const want = wire?.on ? null : (wire?.station_id ?? null);
      const held = host.spots.heldBy(cid);
      let st: Station | null = held && held.id === want ? held : null;
      if (want && !st) {
        const squatter = host.spots.occupantIdOf(want);
        if (squatter && squatter !== cid && squatter !== 'player') host.spots.release(squatter);
        st = host.spots.claimById(cid, want);
      }
      if (!st && held) host.spots.release(cid);
      // A courtesy rise is a bow from HER seat: once the book moves her (up,
      // or to another place) it is over, and its re-seat timer stands down.
      if ((st?.id ?? null) !== (held?.id ?? null)) host.courtesyHoldUntil.delete(cid);
      if (cid === 'player') lastPlayerStation = st?.id ?? null;
      return st;
    };
    /** applyBody's POSTURE half: never over a courtesy rise (a visual
     *  overlay) or a body the fight holds down; a no-op when nothing differs. */
    const bodySettle = (
      cid: string, w: Wisp, kind: PoseKind, contact?: { surfaceY?: number; faceYaw?: number },
    ): void => {
      // A family other than her seat (a kneel, a bed, a stand) is a real
      // change, not the roster re-asserting the seat: the courtesy ends.
      if (host.courtesyHolding(cid) && kind !== 'seat') host.courtesyHoldUntil.delete(cid);
      if (host.courtesyHolding(cid) || host.fightDown.has(cid)) return;
      if (cid === 'player') playerPosture = kind;
      if (host.postureDiffers(w, kind, contact)) w.setPosture(kind, contact);
    };
    /** A WALK NEVER STANDS A BODY (P2 review; wisps' walkTo only pins the
     *  blend while the route runs, so a walk cut off on the way folds back
     *  into the old seat or bed in mid-floor): a walk the apply path starts
     *  from a seat, a bed or a kneel stands the body first, as stageOnBed and
     *  driveLedWalk do. A rider's walk is the horse's. */
    const standToWalk = (cid: string, w: Wisp): void => {
      const k = w.postureState.kind;
      if (k !== 'ride' && poseFamily(k) !== 'stand') bodySettle(cid, w, 'stand');
    };
    /** A SLIDE ON ONE BED (bed-council B4.4): sitting up, lying down, moving
     *  half or coming off a partner on the same mattress is never a stand and
     *  a walk across it ("moving within one bed stood them up"). The anchor
     *  is eased there (no route, so the figure never takes its walking gait)
     *  while the posture changes in place. Superseded by a newer glide or any
     *  walk; resolves true only when it arrives. */
    const glideTok = new Map<Wisp, object>();
    const glideOnBed = (w: Wisp, to: Vector3, ms = 600): Promise<boolean> => new Promise((res) => {
      const token = {};
      glideTok.set(w, token);
      const from = w.anchor.clone();
      const dest = new Vector3(to.x, w.anchor.y, to.z);
      const t0 = performance.now();
      const o = host.onFrame(() => {
        const end = (ok: boolean): void => {
          o();
          if (glideTok.get(w) === token) glideTok.delete(w);
          res(ok);
        };
        if (glideTok.get(w) !== token || w.route?.length || w.core.isDisposed()) { end(false); return; }
        const k = Math.min(1, (performance.now() - t0) / ms);
        w.setAnchor(Vector3.Lerp(from, dest, k * k * (3 - 2 * k)));
        if (k >= 1) end(true);
      });
    });
    /** Is a move to `st` (a bed place) one on the bed she is already on or
     *  over — the same bed's other place or edge, or (holding no place: a
     *  rider, a body on top) within a body's length of it, already down? */
    const sameBedMove = (prev: Station | null, st: Station, w: Wisp, to: Vector3): boolean => {
      if (st.kind !== 'rest') return false;
      const fam = poseFamily(w.postureState.kind);
      if (fam !== 'rest' && fam !== 'seat' && fam !== 'kneel') return false;
      const d = Math.hypot(w.anchor.x - to.x, w.anchor.z - to.z);
      if (prev) return prev.kind === 'rest' && prev.id.split(':')[0] === st.id.split(':')[0] && d <= 2.2;
      // No place held: a body lying on it, or a rider (astride, a lap) —
      // never a soul sat on the bare floor beside it.
      const onTop = w.postureState.surfaceY !== null && w.postureState.surfaceY > st.surfaceY - 0.1;
      return d <= 1.3 && onTop && (fam === 'rest' || BIND_RIGS.has(w.postureState.kind));
    };
    /** A SOUL THE CLIENT WALKS OFF HER PLACE (body authority P3) for a beat
     *  the server began but never booked — she walks up to the lord, a page
     *  goes to a knock or back to his corner, a blow or a bout crosses the
     *  room, a fight stands her: the server is told first (/api/pose/rise, a
     *  floor stand in the book) and the stand applied at once (optimistic,
     *  as the lord's own rise), held until it answers so no roster asked
     *  meanwhile sits her back down. Only when she is down or holds a place;
     *  a soul in a held pose is the hold's (the walk is geometry only), and
     *  the lord's own rise is risePlayer. */
    /** MIRROR: idle_engine.WALKING_HOLDS — the holds two bodies walk in. */
    const WALKING_HOLD_VERBS = new Set(['arm', 'hold_hands']);
    const riseNpc = (cid: string, o: { stepOff?: boolean } = {}): void => {
      const w = cid === 'player' ? null : bodyWisp(cid);
      if (!w || w.postureState.kind === 'ride') return;
      const npc = host.roster?.npcs.find((n) => n.id === cid);
      // Already up and unplaced on the BOOK too (a floor stand): nothing to
      // ask. A soul merely drawn standing (no free bench at her hour) holds
      // no stand there, and a freed bench would be booked to her mid-beat.
      if (poseFamily(w.postureState.kind) === 'stand' && !host.spots.heldBy(cid)
          && npc?.pose?.verb === 'stand' && !npc.pose.station_id) return;
      // A held pose is the hold's — except a plain WALKING hold (hand in
      // hand, arm in arm: no shape, on no one), which walks her on her feet
      // (steerHoldLock; server: player_api.npc_rise).
      const pw = npc?.pose_with;
      if (pw && !(WALKING_HOLD_VERBS.has(pw.verb) && !pw.variant && !pw.on)) return;
      const stamp = bumpPose(cid);
      const asked = host.api.riseNpc(cid);
      holdPose(cid, asked);
      applyBody(cid, { station_id: null, kind: 'stand', verb: 'stand' }, { local: true, stepOff: o.stepOff });
      // A REFUSED rise (she left, or a hold took her since the last read)
      // changed nothing on the server: read the room again rather than
      // leave her up here and booked there — unless a newer action owns her.
      void asked.then((r) => {
        if (!r?.ok && (poseAct.get(cid) ?? 0) === stamp) void host.refresh();
      }).catch(() => {
        if ((poseAct.get(cid) ?? 0) === stamp) void host.refresh();
      });
    };
    /** Resolves when the body's current walk ends (however it was started). */
    const routeDone = (w: Wisp): Promise<void> => new Promise((res) => {
      if (!w.route?.length) { res(); return; }
      const o = host.onFrame(() => {
        if (!w.route?.length || w.core.isDisposed()) {
          o();
          res();
        }
      });
    });
    /** The arrival posture, set only when the walk lands AT the place — not
     *  after a newer local action, a re-booking, or a walk that was cut off
     *  (walkTo resolves a pre-empted walk too). walkTo's own visual stand
     *  holds the body upright on the way. */
    const settleOnArrival = (
      cid: string, w: Wisp, at: Vector3, kind: PoseKind,
      contact: { surfaceY?: number; faceYaw?: number } | undefined, arrival: Promise<void>,
      landed?: () => void,
    ): void => {
      const stamp = poseAct.get(cid) ?? 0;
      const holds = host.spots.heldBy(cid)?.id ?? null;
      void arrival.then(() => {
        if (bodyWisp(cid) !== w || (poseAct.get(cid) ?? 0) !== stamp) return;
        if ((host.spots.heldBy(cid)?.id ?? null) !== holds || w.route?.length) return;
        if (Math.hypot(w.anchor.x - at.x, w.anchor.z - at.z) > 0.45) return;
        bodySettle(cid, w, kind, contact);
        landed?.();
      });
    };
    /** WHERE A BED IS SAT ON (bed-council B1.3, rev_bed R8): its sitting edge
     *  (SpotManager.seatBeds: a clear long side, else the foot) — unless the
     *  other half's body LIES, when a lone sitter keeps to her own half
     *  (seatSolo) and never perches on the one lying there. */
    const bedSeatOf = (st: Station): Station['seat'] => {
      if (!st.seat || !st.seatSolo) return st.seat;
      const sib = host.spots.siblingOf(st.id);
      const occ = sib ? host.spots.occupantIdOf(sib.id) : null;
      const ow = occ ? bodyWisp(occ) : null;
      return ow && poseFamily(ow.postureState.kind) === 'rest' ? st.seatSolo : st.seat;
    };
    /** Where and how a body takes a station the server booked: a bed's
     *  sitter at its sitting edge, a kneel at a bench beside it on the floor. */
    const stationGeometry = (st: Station, wire: WireBody, floorY: number): {
      pos: Vector3; kind: PoseKind; contact: { surfaceY: number; faceYaw: number };
    } => {
      const kneel = wire?.kind === 'kneel' || wire?.verb === 'kneel';
      const bedSit = st.kind === 'rest' && !!st.seat && (wire?.kind === 'seat' || wire?.verb === 'sit');
      const kneelBy = kneel && st.kind === 'seat';
      const edge = bedSit ? bedSeatOf(st) : undefined;
      const spot = edge ?? st;
      const pos = (kneelBy ? (host.nav.nearestFree(st.pos) ?? st.pos) : spot.pos).clone();
      // (w2+3 review Carbon C21) a kneel beside the bench kneels on the ground where he IS beside it
      // (a slope's height there), not the height under the bench (a flat floor: the same)
      let kneelY = floorY;
      if (kneelBy) {
        const level = host.roomOf(st.roomId)?.z_level ?? 0;
        kneelY += host.floorY(pos.x, pos.z, level) - host.floorY(st.pos.x, st.pos.z, level);
      }
      return {
        pos,
        kind: kneel ? 'kneel' : bedSit ? 'seat'
          : st.kind === 'light' || st.kind === 'cradle' ? 'stand'
          : postureForKind(wire?.kind ?? st.kind),
        contact: { surfaceY: kneelBy ? kneelY : spot.surfaceY, faceYaw: spot.faceYaw },
      };
    };
    /** OFF THE WOOD (bugs-1124 P1). Rising — or kneeling, sitting or lying on
     *  the floor — leaves the furnishing's FOOTPRINT, not just its posture: a
     *  body left in place unfolds inside the chair. The step is ONE act with
     *  the posture: the book's family is set at once (playerPosture, the
     *  pulse's body report), the step walked, and the family set AGAIN when she
     *  lands (settleOnArrival) — the walk's own visual stand overwrites it
     *  (wisps.walkTo), and two uncoordinated steps (applyBody, then a bare
     *  amble) left her standing for good while the chat and her card said
     *  kneeling: the 9th report. Never while a walk is under way (that walk
     *  owns her; the family folds where it ends), and never at the head of a
     *  lane about to walk the feet somewhere chosen (two movements fight).
     *  False when there is no step to take (already on free floor). */
    /** Pick a clear floor stop around `target` for a walker from `from`. */
    const resolveStand = (
      target: Vector3, from: Vector3, dist: number,
      opts?: { minDist?: number; maxDist?: number; roomId?: string; preferFaceYaw?: number },
    ): Vector3 => {
      if (host.nav.standNear) return host.nav.standNear(target, from, dist, opts);
      const dir = from.subtract(target); dir.y = 0;
      const d = dir.length() || 1;
      const raw = target.add(dir.scale(Math.min(dist, d) / d));
      raw.y = from.y;
      return host.nav.nearestFree(raw, 1.5, { roomId: opts?.roomId, from }) ?? raw;
    };
    const stepOffInto = (
      cid: string, w: Wisp, kind: PoseKind,
      contact: { surfaceY?: number } | undefined, landed?: () => void,
      preferYaw?: number,
    ): boolean => {
      if (w.route?.length) return false;
      const off = (preferYaw !== undefined && host.nav.standNear)
        ? host.nav.standNear(w.anchor, w.anchor, 0.55, { minDist: 0.35, maxDist: 1.2, preferFaceYaw: preferYaw })
        : host.nav.nearestFree(w.anchor);
      if (!off || Math.hypot(off.x - w.anchor.x, off.z - w.anchor.z) < 0.05) return false;
      bodySettle(cid, w, kind, contact);
      // (w2+3 review Carbon C21) the floor's height where the step LANDS (a hill, a sloped street):
      // the contact read where she stood rides the ground's change to the new spot (a flat floor: none)
      let landing = contact;
      if (contact?.surfaceY !== undefined) {
        const level = host.roomOf(host.roster?.player_room ?? '')?.z_level ?? 0;
        const dy = host.floorY(off.x, off.z, level) - host.floorY(w.anchor.x, w.anchor.z, level);
        if (dy !== 0) landing = { ...contact, surfaceY: contact.surfaceY + dy };
      }
      const walk = w.amble(off, { waypoints: host.nav.refine(w.anchor, [off]).slice(0, -1) });
      settleOnArrival(cid, w, off, kind, landing, walk, landed);
      return true;
    };
    /**
     * APPLY ONE BODY'S SERVER POSE (`wire`: a roster pose, an act result's
     * pose): claim exactly its station or none, walk her there if she is not
     * at it, and set the arrival posture only when she lands. A body already
     * walking to the station she holds is never re-walked. `seq`: the stamp
     * the reply was requested under (a stale one is skipped: false). `local`:
     * the client's own optimistic action (the player's rise), never stale.
     * `kind` overrides the family (the aloof rig, a 'free' stand).
     * `landed`: called once the body is AT the place the server booked and
     * set there (at once if it already is, or on open floor) — a chained
     * action (actAt's `then`) waits on it when the book swapped the slot.
     * `stepOff` (OPT-IN, bugs-1124 P1): an open-floor pose that leaves a
     * furnishing she held — or any stand — steps her off its footprint and
     * settles the family on arrival (stepOffInto). Only for a pose taken
     * WHERE SHE IS; never a rise at the head of a walk (risePlayer, riseNpc,
     * a hold, a placement, a led walk, a turn's approach/door/leave walk).
     */
    const applyBody = (
      cid: string, wire: WireBody,
      opts: {
        seq?: number; local?: boolean; kind?: PoseKind | null; landed?: () => void; stepOff?: boolean;
      } = {},
    ): boolean => {
      if (!opts.local && poseStale(cid, opts.seq)) return false;
      const prevSt = host.spots.heldBy(cid);
      const wasOn = !!prevSt;
      const st = bodyClaim(cid, wire);
      const w = bodyWisp(cid);
      if (!w) return true;
      w.setKneelManner(wire?.manner);
      const floorY = host.floorY((st?.pos ?? w.anchor).x, (st?.pos ?? w.anchor).z, host.roomOf(st?.roomId ?? host.roster?.player_room ?? '')?.z_level ?? 0);
      if (!st) {
        // Open floor: geometry stays the client's; only the family is set.
        const fk = floorKindOf(wire);
        const kind = opts.kind ?? fk ?? 'stand';
        const contact = fk ? { surfaceY: floorY } : undefined;
        if (opts.stepOff && (wasOn || kind === 'stand')
            && stepOffInto(cid, w, kind, contact, opts.landed, prevSt?.faceYaw)) return true;
        bodySettle(cid, w, kind, contact);
        opts.landed?.();
        return true;
      }
      const g = stationGeometry(st, wire, floorY);
      g.pos.y = floorY + (host.anchorOffset?.(cid) ?? (cid === 'player' ? 1.1 : 1.05));
      const kind = opts.kind ?? g.kind;
      const end = w.route?.length ? w.route[w.route.length - 1] : null;
      if (end && Math.hypot(end.x - g.pos.x, end.z - g.pos.z) <= 0.3) {
        settleOnArrival(cid, w, g.pos, kind, g.contact, routeDone(w), opts.landed);
      } else if (!end && Math.hypot(w.anchor.x - g.pos.x, w.anchor.z - g.pos.z) <= 0.35) {
        bodySettle(cid, w, kind, g.contact);
        opts.landed?.();
      } else if (!end && sameBedMove(prevSt, st, w, g.pos)) {
        // On the same bed: the posture changes where she is (the in-bed
        // Rest_Lie_Down / Rest_Rise, CLIP_CONTRACT 6) and she slides over.
        bodySettle(cid, w, kind, g.contact);
        void glideOnBed(w, g.pos).then((ok) => { if (ok) opts.landed?.(); });
      } else if (end && !opts.local) {
        // WALKING ELSEWHERE by the client's own steer (a follow, an
        // approach): a read never cuts that walk; the read after it heals.
      } else {
        standToWalk(cid, w);
        const walk = cid === 'player'
          ? w.walkTo(g.pos)
          : w.amble(g.pos, { waypoints: host.nav.refine(w.anchor, [g.pos]).slice(0, -1) });
        settleOnArrival(cid, w, g.pos, kind, g.contact, walk, opts.landed);
      }
      return true;
    };
    // THE LINE IN FLIGHT (P2b): the stamp taken when the player's parley
    // line is SENT (core/parley's onLineSent). A turn's answer for HIS body
    // is stale when he has acted since (a floor click before the reply
    // landed): his later choice wins and the next roster heals the rest.
    let lineSent = 0;
    const turnStaleForPlayer = (): boolean => (poseAct.get('player') ?? 0) > lineSent;
    /** As the line goes out, every soul the turn may move (the lord and the
     *  talk's members here) is stamped: a roster asked before the line and
     *  answered after it never re-books them. Staleness only (poseSeq) —
     *  an arrival posture in flight is no local action's to cancel. */
    const onLineSent = (): void => {
      pair.churnApplied.clear();   // a new turn's churn (applyBodyState)
      lineSent = ++poseSeqN;
      poseSeq.set('player', lineSent);
      for (const m of host.ui.dialogue.members) {
        if (host.liveByCid.has(m.cid)) poseSeq.set(m.cid, lineSent);
      }
    };
    /** A soul who comes INTO a talk by another door (a scene joined, an
     *  entry_event's caller or witness) was never stamped by onLineSent: a
     *  roster asked before she came in is older than her staging. Staleness
     *  only, as onLineSent (P1: what the retired 10 s grace once covered). */
    const stampJoiner = (cid: string | null | undefined): void => {
      if (cid && host.liveByCid.has(cid)) poseSeq.set(cid, ++poseSeqN);
    };
    // One body reaching another, staged: approach to arm's length, face,
    // play the reach — and the receiver's answer at a 320ms offset. Factored
    // out of animateTurnMove because the consent door (/api/contact) stages
    // the same block outside any turn: an accepted hug from the accept chip,
    // a player-initiated deed from the wheel.
    const stageContact = (
      c: {
        verb: string;
        target_cid?: string | null;
        violent?: boolean;
        consented?: boolean;
        reciprocal?: boolean;
        refused?: boolean;
        actor_cid?: string | null;
      },
      actorWisp?: Wisp | null,
      booked = false,
    ): void => {
      const wisp =
        actorWisp ??
        (c.actor_cid
          ? (host.liveByCid.get(c.actor_cid)?.wisp ??
             (c.actor_cid === 'player' ? host.playerWisp : null))
          : null) ??
        host.playerWisp;
      if (!wisp) return;
      // A resolved cid that isn't a soul in this room is the PLAYER (the
      // server resolves against everyone present, player included).
      const target: Wisp | null = c.target_cid
        ? (host.liveByCid.get(c.target_cid)?.wisp ?? host.playerWisp)
        : null;
      const reach = () => {
        if (target) wisp.face(target.anchor);
        wisp.playEmote(c.verb);
        if (!target) return;
        // Only a BLOW moves the other body uninvited — impact, not consent.
        // A CONSENTED handshake mirrors the same emote back (two bodies or
        // it is nothing); a refusal recoils, seen; and a mere tenderness is
        // still answered on the receiver's OWN next turn.
        if (c.violent) {
          window.setTimeout(() => {
            target.face(wisp.anchor);
            target.playEmote('struck');
          }, 320);
        } else if (c.reciprocal && c.consented) {
          window.setTimeout(() => {
            target.face(wisp.anchor);
            target.playEmote(c.verb, true);   // the reached body takes the partner clip (BH)
          }, 320);
        } else if (c.refused) {
          window.setTimeout(() => {
            target.face(wisp.anchor);
            target.playEmote('recoil');
          }, 320);
        }
        // Heads turn: a blow draws the room, a kiss or an embrace the nearest
        // few — whoever's hand it was, the player's or a soul's.
        const strength = lookStrength(c.verb, !!c.violent);
        if (strength) {
          const actorCid = [...host.liveByCid].find(([, e]) => e.wisp === wisp)?.[0] ?? null;
          const at = pairPoint(wisp, target);
          if (at) host.drawLooks(at, strength, [actorCid, c.target_cid]);
        }
      };
      if (target && Vector3.Distance(wisp.anchor, target.anchor) > 1.1) {
        const bedside = c.target_cid ? pair.bedsideOf(c.target_cid, target) : null;
        const spot = bedside ?? resolveStand(target.anchor, wisp.anchor, 0.8, { minDist: 0.55, maxDist: 1.5 });
        spot.y = wisp.anchor.y;
        // Crossing the room means getting up to do it (who-moves audit
        // 2026-10-12) — on the book first (P3): the lord's rise, or hers
        // asked of the server. A turn that booked her body itself (`booked`)
        // is applied by its own pose; a rise sent now would land after it.
        if (wisp === host.playerWisp) {
          risePlayer();
        } else if (!booked) {
          const actorCid = [...host.liveByCid].find(([, e]) => e.wisp === wisp)?.[0];
          if (actorCid) riseNpc(actorCid);
        }
        void wisp.walkTo(spot).then(reach);
      } else {
        reach();
      }
    };
    // A parley turn's stage direction becomes real movement.
    const animateTurnMove = (turn: NonNullable<ChatTurnPayload['turn']>) => {
      let landPose: (() => void) | null = null;
      let doorWalk = false; // a turn.door_act walk to the leaf (round 2)
      if (!host.roster) return;
      const room = host.roomOf(host.roster.player_room);
      if (!room) return;
      const baseYAt = (x: number, z: number): number => host.floorY(x, z, room.z_level);
      let found: { wisp: Wisp; cid: string } | null = null;
      for (const [cid, entry] of host.liveByCid) {
        const md = entry.wisp.core.metadata as { liveNpc?: { name: string } } | null;
        const nm0 = host.nameOf ? host.nameOf(cid) : md?.liveNpc?.name;
        // Match by id first — winner_name is fog-of-war masked for strangers,
        // so it may read "A miller" while the roster carries the same string
        // for several unmet souls (or a different descriptor entirely).
        if (cid === turn.winner_id || nm0 === turn.winner_name) {
          found = { wisp: entry.wisp, cid };
          break;
        }
      }
      if (!found) return;
      const { wisp, cid: npcId } = found;

      // A PLACEMENT the server booked this turn (wheel poses): "she steps in
      // front of him". Written onto her pose and staged after the rest of
      // this turn's staging has run; steerPlacements keeps it from there.
      if (turn.place) pair.applyTurnPlace(turn.place);

      // A FACING the server booked this turn (2026-10-08): write the soul's
      // local roster pose so steerBindShapes tracks the target at once.
      if (turn.facing) {
        const holder = pair.poseHolderOf(turn.facing.cid);
        if (holder?.pose) {
          holder.pose.facing = turn.facing.facing;
          holder.pose.facing_to = turn.facing.to ?? null;
        }
      }

      // Hidden [bracket] channel: colour the speaker by their mood and play a
      // one-shot emote animation ([shy] → a sway, etc.).
      if (turn.mood) {
        wisp.setMood(moodColour(turn.mood), turn.mood);
        // The parley rail's mini card shows the same mood word — keep it in
        // step with the wisp instead of waiting for the next roster tick.
        window.dispatchEvent(new CustomEvent('sovereign:mood', {
          detail: { cid: npcId, mood: turn.mood },
        }));
      }
      // The model under-emits [brackets]: every spoken turn still gets a beat
      // — an explicit emote when given, else a speaking flourish (arms only).
      wisp.playEmote(turn.emote || 'speak');
      // ...and turns to the lord — unless she LIES: a lying body's heading is
      // its bed's, and a turn is not a roll (the 2026-10-07 playtest: this line
      // swung a woman on the lord's bed perpendicular to it). Her roll comes
      // only from an explicit `face` act (stageLyingFacing). Nor in a bind
      // rig (bed-council B1.4): a seated kiss or a lap turned to the lord
      // mid-kiss (lap_away swung half round) and the shape never turned back.
      if (host.playerWisp && poseFamily(wisp.postureState.kind) !== 'rest'
          && !BIND_RIGS.has(wisp.postureState.kind)) wisp.face(host.playerWisp.anchor);
      // [gaze at X] (or [bow to Fiona]): the body truly turns — a named
      // target outranks the default face-the-player. Resolve the player,
      // then the souls present, then the furnishings; an unknown name
      // keeps the default facing and the emote still plays.
      if (turn.emote_at) {
        const q = String(turn.emote_at).toLowerCase();
        let at: Vector3 | null = null;
        const pn = ((host.playerName ? host.playerName() : host.roster?.player.name) ?? '').toLowerCase();
        if (host.playerWisp
            && (q === 'player' || q === 'you' || q === 'me'
                || (pn.length > 2 && (q.includes(pn) || pn.includes(q))))) {
          at = host.playerWisp.anchor;
        }
        if (!at) {
          for (const [ocid, e] of host.liveByCid) {
            if (ocid === npcId) continue;
            const nm = ((host.nameOf ? host.nameOf(ocid)
              : (e.wisp.core.metadata as { liveNpc?: { name?: string } } | null)?.liveNpc?.name) ?? '').toLowerCase();
            if (nm && (nm.includes(q) || q.includes(nm))) {
              at = e.wisp.anchor;
              break;
            }
          }
        }
        if (!at) {
          const st = host.spots.all.find((s) => {
            const n = (s.name ?? '').toLowerCase();
            return !!n && (q.includes(n) || n.includes(q));
          });
          if (st) at = st.pos;
        }
        if (at) wisp.face(at);
      }

      // CONTACT (flirt, fight — or a consented two-body deed): one body
      // reaches another. Stage the approach, play the reach, and let the
      // receiver answer: a stagger for a blow (impact, not consent), the
      // SAME emote mirrored back for a consented handshake (an embrace is
      // two bodies or it is nothing), a recoil for a refusal — and a
      // tenderness is still theirs to answer on their own next turn.
      if (turn.contact?.verb) {
        stageContact(turn.contact, wisp, !!turn.pose);
      }

      // The Stage M4: the speaker's bracket truly moved a door — swing the
      // leaf (and bar) without waiting a roster.
      if (turn.door_act && host.roster && host.doors) {
        const act = turn.door_act;
        const nearId = host.roster.player_room;
        const applyLeaf = (): void => {
          if (!host.roster) return;
          host.doors!.doorStateByPair.set(
            host.doors!.doorPairKey(host.roster.player_room, act.to_room_id),
            act.status,
          );
          if (act.status !== 'barred' && act.status !== 'locked') {
            host.doors!.doorBoltByRoom.delete(act.to_room_id);
          }
          // A bar thrown goes round the whole room: its other doors too.
          for (const o of act.also ?? []) {
            host.doors!.doorStateByPair.set(host.doors!.doorPairKey(host.roster.player_room, o.to_room_id), o.status);
            if (o.status !== 'barred' && o.status !== 'locked') host.doors!.doorBoltByRoom.delete(o.to_room_id);
          }
          // Not under the roof view: the cutaway re-enables the storey's walls
          // and standalone blocks, which the roof view has put away.
          if (!host.roofView) host.applyCutaway?.(host.currentLevel);
        };
        // WHO-MOVES AUDIT 2026-10-12: she WALKS to the door, faces it, and
        // THEN the leaf swings — it used to pop open across the room.
        const doorPoint = host.doors!.doorGraph.get(nearId)?.find((e) => e.to === act.to_room_id && !e.stair)
          ?? host.doors!.doorGraph.get(nearId)?.find((e) => e.to === act.to_room_id)
          ?? host.doors!.doorGraph.get(act.to_room_id)?.find((e) => e.to === nearId);
        const stand = doorPoint ? host.doors!.doorStandPoint(doorPoint, nearId) : null;
        if (stand && doorPoint) {
          // Up on the book first (P3), unless this turn's own pose books her.
          if (!turn.pose) riseNpc(npcId);
          doorWalk = true;
          void wisp.walkTo(stand).then(() => {
            // A later walk pre-empted this one (AFK-1129, 11-24 review SHOULD): she is
            // already off on it, so no snap-turn to the door - but the leaf always swings,
            // or the 3D door falls out of step with the server's real door state.
            if (!wisp.route?.length) wisp.face(new Vector3(doorPoint.x, wisp.anchor.y, doorPoint.z));
            applyLeaf();
            // This turn's floor pose folds where the walk ends — unless a
            // later walk (an approach's blink) pre-empted it and lands it.
            if (landPose && !wisp.route?.length) landPose();
          });
        } else {
          applyLeaf();
        }
      }
      // Does this turn walk her (an approach, the door, out)? That walk is her
      // step off the wood, and landPose re-folds her where it ends; only a
      // pose taken where she is steps her off itself (applyBody's stepOff).
      // A door_act walk to the leaf counts too: its arrival runs landPose.
      const mv = turn.move_to ?? 'none';
      const walksOff = doorWalk || !!turn.leave_room || (mv === 'approach' && !!host.playerWisp)
        || (mv === 'door' && !!host.doors?.roomDoorway(room.id));
      // …or truly took a furnishing: walk their wisp to the very spot and
      // settle the float onto it.
      if (turn.pose) {
        bumpPose(npcId); // a roster asked before this staging is older than it (P2a)
        // A FRESH POSE ENDS HER PLACEMENT, here as on the book (pose_book:
        // every claim/hold_floor writes a new record, so a placement lives
        // exactly as long as the posture it was taken in). The roster held
        // now is the one from BEFORE this turn: left alone, stagePlacement
        // read her approach's "front of him" off it and stood her up out of
        // the kneel she had just begun (bug inbox 20261116-232927).
        const held = turn.pose.noop ? null : host.roster?.npcs.find((n) => n.id === npcId);
        if (held?.pose?.place) {
          held.pose.place = null;
          held.pose.place_to = null;
          held.pose.place_lying = false;
        }
        // ...and a turned-away facing (bed-council B3.6): the book writes a
        // new record, so steerBindShapes' aloof steer must not stand her
        // back to him until the next roster read.
        if (held?.pose) {
          held.pose.facing = null;
          held.pose.facing_to = null;
        }
      }
      if (turn.pose?.station_id) {
        // THE PLACE THE BOOK BOOKED, slot and all (`station_id`; body_truth
        // always ships it now). The bare-asset and nearest-of-kind searches
        // are gone (body authority P2b): a place this client cannot draw is
        // left to the next roster read.
        const exact = host.spots.all.find((s) => s.id === turn.pose!.station_id) ?? null;
        const mine = host.spots.heldBy(npcId);
        // A restated posture (the server's no-op): she is already there —
        // when her BODY is: at that place (a kneel by a bench kneels beside
        // it, so only its posture is asked) and already in that posture. A
        // claim she was walked off (a tail at the lord's side) left the book
        // and this client agreeing on a chair she was nowhere near, and the
        // [sit] was skipped (bug inbox 20261115-121655); she walks to it now.
        if (turn.pose.noop && exact && mine?.id === exact.id) {
          const wantKind: PoseKind = turn.pose.verb === 'lie' ? 'rest'
            : turn.pose.verb === 'kneel' ? 'kneel'
            : turn.pose.verb === 'sit' ? 'seat'
            : turn.pose.kind ? postureForKind(turn.pose.kind)
            : 'stand';
          const there = turn.pose.verb === 'kneel' || pair.bodyAtStation(wisp, exact);
          // A body in a held pose keeps the rig the hold gave it (the steers
          // own it); only its place is checked.
          const inHold = !!host.roster?.npcs.find((n) => n.id === npcId)?.pose_with;
          if (there && (inHold || poseFamily(wisp.postureState.kind) === poseFamily(wantKind))) return;
        }
        // THE APPLY PATH (P2b): the claim (a stale squatter let go), the walk
        // there by the same physics as any tick-driven move, and the family
        // WITH its contact (a bed's foot edge for a sit, the floor beside a
        // bench for a kneel: stationGeometry) set only when she lands.
        if (exact) applyBody(npcId, turn.pose, { local: true });
        if (exact && turn.pose.verb !== 'stand') return; // the pose IS the move
      } else if (turn.pose && turn.pose.verb === 'stand') {
        // Already on her feet by her own choice (the server's no-op): nothing
        // to rise from, and no step to take.
        if (turn.pose.noop) return;
        // Rising truly leaves the seat: the book's stand and a step OFF the
        // furniture onto open floor — a stand alone left the body standing
        // inside the throne it had just risen from.
        applyBody(npcId, turn.pose, { local: true, kind: 'stand', stepOff: !walksOff });
      } else if (turn.pose && floorKindOf(turn.pose)) {
        if (turn.pose.noop) return;
        // ON THE FLOOR ITSELF (db/deed_menu's ground station), or a BARE
        // KNEEL ("I kneel before the king"): she sits, kneels or lies on the
        // floor's own height (the bed-seats law). A seat she held is left: a
        // turn that keeps her here steps her off it and folds her when she
        // lands (applyBody's stepOff); a walk this same turn re-applies the
        // pose where it ends (landPose, in blink).
        applyBody(npcId, turn.pose, { local: true, stepOff: !walksOff });
        // THE OATH (the swearing of fealty): down on one knee, the hand raised.
        if (turn.pose.oath) wisp.playEmote('swear');
        // Upright on the way to the leaf; landPose folds her at the door.
        if (doorWalk && wisp.route?.length) standToWalk(npcId, wisp);
        const fk = floorKindOf(turn.pose) as PoseKind;
        landPose = () => bodySettle(npcId, wisp, fk, { surfaceY: baseYAt(wisp.anchor.x, wisp.anchor.z) });
      }

      if (turn.leave_room) {
        // A departure keeps its WALK. It already reads as leaving, and a
        // blink followed by a vanish is two effects fighting each other.
        const door = host.doors?.roomDoorway(room.id);
        bodyClaim(npcId, null);
        const exit = door ? new Vector3(door.x, baseYAt(door.x, door.z) + 1.05, door.z) : wisp.anchor.clone();
        host.departing.add(npcId);
        const leaving = host.liveByCid.get(npcId);
        void wisp.walkTo(exit).then(() => {
          if (!host.departing.delete(npcId)) return; // listed present again mid-walk
          wisp.setEnabled(false);
          host.doors?.walkedOut.add(npcId);
          // The plate is linked to the head and linkWithMesh ignores enabled
          // state: left alone it stands over empty floor until the next sync.
          if (leaving?.label) leaving.label.isVisible = false;
          // A roster refresh struck her off while she walked (the departed
          // loop leaves a departing body to this walk): nothing will ever
          // read this wisp again, so it is disposed here, not leaked.
          if (leaving && host.liveByCid.get(npcId) !== leaving) {
            leaving.wisp.dispose();
            leaving.label?.dispose();
          }
        });
        return;
      }
      // A FLOOR POSE AND A WALK IN ONE TURN ([stand][approach X][kneel]): the
      // walk stands her up to move, and nothing folded her back down - parley
      // members are shielded from the roster's refold, so she stood for good
      // while the book (and the rail) said kneeling (bug inbox 10-29). The
      // pose is taken again where the walk ends.
      const blink = (to: Vector3): void => {
        const land = landPose;
        void wisp.amble(to, { waypoints: host.nav.refine(wisp.anchor, [to]).slice(0, -1) })
          .then(() => { if (land) land(); });
      };
      if (mv === 'approach' && host.playerWisp) {
        // [approach X] walks to X (who-moves audit 2026-10-12): the cid the
        // server resolved, else the lord. She STANDS first — a seated body
        // re-folded seated at the new spot, or walking in a chair, is the bug.
        const target = (turn.approach_cid
          ? host.liveByCid.get(turn.approach_cid)?.wisp : null) ?? host.playerWisp;
        const d = Math.hypot(wisp.anchor.x - target.anchor.x, wisp.anchor.z - target.anchor.z) || 1;
        const stand = resolveStand(target.anchor, wisp.anchor, Math.min(0.9, d),
          { minDist: 0.65, maxDist: 1.8, roomId: room.id });
        stand.y = baseYAt(stand.x, stand.z) + (host.anchorOffset?.(npcId) ?? 1.05);
        bodyClaim(npcId, null);
        if (wisp.postureState.kind !== 'stand') wisp.setPosture('stand');
        blink(stand);
      } else if (mv === 'door') {
        const door = host.doors?.roomDoorway(room.id);
        if (door) {
          bodyClaim(npcId, null);
          // BESIDE the exit, not IN it. Rule 8b calls this "linger by the
          // exit" and the body was being put squarely on the threshold —
          // which is what made a soul who lingered and then stopped read as
          // "frozen in the doorway" rather than simply standing near the
          // door. nearestFree pulls them onto real floor on the room's side;
          // if the grid has nothing to offer, the threshold still serves.
          const at = new Vector3(door.x, baseYAt(door.x, door.z) + 1.05, door.z);
          if (wisp.postureState.kind !== 'stand') wisp.setPosture('stand');
          blink(host.nav.nearestFree(at) ?? at);
        }
      }
      // (A station move_to — [sit], [lie] — is the turn's `pose`, applied
      // above; the client's own claim-by-kind for it is gone: P2b.)
    };
    /**
     * THE BOUT (arm-wrestle offer, user 2026-11-02): she said yes and the
     * server rolled it (fight_law.arm_wrestle, best of three). Two bodies at
     * arm's length — a standing one walks the gap, as a blow does; a seated
     * one keeps its seat and turns its shoulders (never a hip yaw off the
     * bench) — the strain, then the loser's slump and the winner straightening.
     * The nearest few look up at the start and again at the end. The gold
     * line is the server's beat; her word on how it went is the dialogue
     * model's, asked once the bodies are done (openerInActiveParley), and the
     * floor is held until then so no cut-in lands mid-bout.
     */
    const BOUT_STRAIN_MS = 2000;
    const boutsStagedAt = new Map<string, number>();
    type Bout = { winner: string; loser: string; wager: number; margin: number; from_take?: boolean };
    /** Play one bout between the two souls it names — the lord and a soul,
     *  or two souls of the room (an NPC's challenge taken by another). Only
     *  a bout the lord was IN asks a word after it (his opponent's); two
     *  others' bout is the room's to watch, and the talk goes on. */
    const stageBout = (b: Bout): Promise<void> => {
      const me = host.roster?.player.id ?? null;
      // The same bout painted twice (its verdict AND its turn carry it) is
      // one bout: a second within 8 s naming the same pair and roll is it.
      const key = `${b.winner}|${b.loser}|${b.wager}|${b.margin}`;
      const t0 = performance.now();
      if (t0 - (boutsStagedAt.get(key) ?? -1e9) < 8000) return Promise.resolve();
      boutsStagedAt.set(key, t0);
      const bindOf = (cid: string): string => (cid === me ? 'player' : cid);
      const bodyOf = (cid: string): Wisp | null =>
        cid === me ? host.playerWisp : (host.liveByCid.get(cid)?.wisp ?? null);
      const lordIn = !!me && (b.winner === me || b.loser === me);
      const oppCid = lordIn ? (b.winner === me ? b.loser : b.winner) : null;
      const wa = bodyOf(b.winner);
      const wb = bodyOf(b.loser);
      // Both bodies still the ones we began with, and neither on its way out.
      // (w2+3 review Neon C15 / Carbon C22) and neither disposed: a scene switch mid-walk settles the
      // walk's promise, and a bout begun then would play on bodies already gone
      const here = (): boolean =>
        !!wa && !!wb && bodyOf(b.winner) === wa && bodyOf(b.loser) === wb
        && !wa.core.isDisposed() && !wb.core.isDisposed()
        && !host.departing.has(b.winner) && !host.departing.has(b.loser);
      // Every bout holds the floor while it is played (no cut-in mid-strain).
      holdParleyFloor(BOUT_STRAIN_MS + 7000);
      let done: () => void = () => {};
      const over = new Promise<void>((r) => { done = r; });
      const finish = (): void => {
        if (here()) {
          wb!.playEmote('slump');
          wa!.playEmote('proud');
          const at = pairPoint(wa, wb);
          if (at) host.drawLooks(at, 'near', [b.winner, b.loser]);
        }
        if (lordIn && b.wager > 0) window.dispatchEvent(new Event('sovereign:coin'));
        done();
        // Her word on it - unless the lord TOOK her challenge: then her turn
        // was written after the bout and is spoken now (the words gate).
        // Only into the talk she is still in.
        if (lordIn && oppCid && !b.from_take) {
          host.boutTimer(() => {
            holdParleyFloor(0);
            const inTalk = host.ui.dialogue.inParley
              && host.inTalk(oppCid);
            if (inTalk && !host.departing.has(oppCid)) void openerInActiveParley(oppCid);
          }, 900);
        } else {
          holdParleyFloor(0);
        }
      };
      const begin = (): void => {
        if (!here()) {
          holdParleyFloor(0);
          done();
          return;
        }
        const hold = BOUT_STRAIN_MS + 900;
        for (const [cid, w, other] of [[b.winner, wa!, wb!], [b.loser, wb!, wa!]] as const) {
          if (pair.seatedOrLying(bindOf(cid))) w.glance(other.anchor, hold);
          else w.face(other.anchor);
          w.playEmote('strain');
        }
        const at = pairPoint(wa, wb);
        if (at) host.drawLooks(at, 'near', [b.winner, b.loser]);
        host.boutTimer(finish, BOUT_STRAIN_MS);
      };
      if (wa && wb && Vector3.Distance(wa.anchor, wb.anchor) > 1.1) {
        // The soul crosses to the lord (never the lord across the hall to
        // her); between two souls, the winner's side walks first. A seated
        // body is not walked: the other comes to stand IN FRONT of it (its
        // own heading), not behind its bench.
        const order = lordIn ? [oppCid!, me!] : [b.winner, b.loser];
        const walkerCid = order.find((c) => !pair.seatedOrLying(bindOf(c))) ?? null;
        if (walkerCid) {
          const walker = bodyOf(walkerCid)!;
          const otherCid = walkerCid === b.winner ? b.loser : b.winner;
          const other = walker === wa ? wb : wa;
          const spot = resolveStand(other.anchor, walker.anchor, 0.8, {
            minDist: 0.6, maxDist: 1.5,
            preferFaceYaw: pair.seatedOrLying(bindOf(otherCid)) ? other.yaw : undefined,
          });
          spot.y = walker.anchor.y;
          // The walker leaves any place he held on the book too, as
          // stageContact does: the lord's rise, or the server asked (P3).
          if (walkerCid !== me) riseNpc(walkerCid);
          else if (poseFamily(playerPosture) !== 'stand' || host.spots.heldBy('player')) risePlayer();
          void walker.walkTo(spot).then(begin);
          return over;
        }
      }
      begin();
      return over;
    };
    /** THE ACT VERDICT'S BODY (the keep's onVerdict hook, moved whole; its indentation kept):
     *  the bout (stageBout, above), his clothes, the heads turned, the place and face tokens and
     *  the refusal play. */
    const stageVerdict = (v: ActVerdict): void => {
          // An arm-wrestle she took up: play the bout (it turns its own heads).
          if (v.verb === 'arm_wrestle' && v.outcome === 'accepted' && v.bout) {
            const played = stageBout(v.bout);
            // A challenge he TOOK: her words (already about the bout) wait
            // for the bodies to finish it.
            if (v.bout.from_take) holdWordsFor(played);
            return;
          }
          // HIS CLOTHES CHANGED IN THE TALK (diff review of bug
          // 20261115-000244, 2026-11-15): the armed dress / undress / redress
          // chip is done server-side on the turn (main.py's token loop
          // verdicts it 'done' only when something changed) and queues his
          // body's re-bake. Only the chamber wardrobe and the self wheel's
          // out-of-talk deed watched that bake, so in a talk no "Dressing..."
          // showed and sovereign:body-ready never refreshed his body: "I
          // changed clothes and nothing happened" again. The actor is always
          // the lord on a token verdict; checked so a soul's own never fires.
          if (v.outcome === 'done'
              && (v.verb === 'dress' || v.verb === 'undress' || v.verb === 'redress')
              && (!v.actor_cid || v.actor_cid === host.roster?.player.id || v.actor_cid === 'player')) {
            watchDressing(host.api);
          }
          // A toast raised, coin taken, a body undressed: no body animation
          // carries these, so the verdict turns the nearest heads itself.
          // (A kiss / a blow / a kneel / a bout turn them where they are staged.)
          if ((v.outcome === 'done' || v.outcome === 'accepted')
              && (v.verb === 'toast' || v.verb === 'give' || v.verb === 'undress')) {
            const actorW = (v.actor_cid ? host.liveByCid.get(v.actor_cid)?.wisp : null) ?? host.playerWisp;
            const targetW = v.target_cid ? host.liveByCid.get(v.target_cid)?.wisp : null;
            const at = pairPoint(actorW, v.verb === 'give' ? targetW : null);
            if (at) host.drawLooks(at, 'near', [v.actor_cid, v.target_cid]);
          }
          // The lord's PLACE token was done: stage his placement at once
          // (wheel poses). A deed that moves nothing else of the hall, so it
          // is staged here and not by pose_engaged / player_contact.
          if (v.verb === 'place' && v.outcome === 'done') {
            pair.applyPlayerPlace(v.target_cid);
            return;
          }
          // The lord's FACE token was done: stage his turn toward or away
          // from the target soul (2026-10-08). Staged directly on playerWisp.
          if (v.verb === 'face' && v.outcome === 'done') {
            if (host.roster?.player?.pose) {
              if (v.do === 'clear') {
                host.roster.player.pose.facing = null;
                host.roster.player.pose.facing_to = null;
              } else {
                host.roster.player.pose.facing = v.do === 'away' ? 'away' : 'toward';
                host.roster.player.pose.facing_to = v.target_cid;
              }
            }
            if (v.do === 'clear') return;
            if (!host.playerWisp) return;
            const targetWisp = v.target_cid ? host.liveByCid.get(v.target_cid)?.wisp : undefined;
            if (!targetWisp) return;
            if (v.do !== 'away') {
              host.playerWisp.face(targetWisp.anchor);
            } else {
              const mirrored = host.playerWisp.anchor.add(host.playerWisp.anchor.subtract(targetWisp.anchor));
              mirrored.y = host.playerWisp.anchor.y;
              host.playerWisp.face(mirrored);
            }
            return;
          }
          if (v.outcome !== 'refused' && v.outcome !== 'impossible') return;
          const cid = v.refuser_cid;
          if (!cid) return;
          const isPlayer = cid === host.roster?.player.id || cid === 'player';
          const w = isPlayer ? host.playerWisp : host.liveByCid.get(cid)?.wisp ?? null;
          if (!w) return;
          const facing = isPlayer
            ? (host.liveByCid.get(v.actor_cid)?.wisp ?? null)
            : host.playerWisp;
          if (facing) w.face(facing.anchor);
          w.playEmote('refuse');
    };
    /** THE LORD'S ACT, STAGED (the keep's onPlayerAct hook, moved whole; its indentation kept). */
    const stagePlayerAct = (a: PlayerActPayload): void => {
          // The partner his act brought along (or the hold it ended) moves
          // NOW, with him - not when the reply lands (bed-council B3.3).
          if (a.ok && !a.refused) pair.applyActBind(a.bind);
          // The rise a door or a fitting chip of the TURN walks him off with
          // (risePlayer: the apply path's stand) is the turn's own move, not a
          // later choice of his: the rest of this turn may still place him.
          const turnRise = (): void => {
            const fresh = !turnStaleForPlayer();
            risePlayer();
            if (fresh) lineSent = Math.max(lineSent, poseAct.get('player') ?? 0);
          };
          // The act's own event lines — a tinderbox struck, a candle that
          // guttered — go where the click path puts them (core/acts.ts: the
          // feed). A light set to a fitting by typed words in a parley used
          // to lose them (chat's `act` dropped them; the server sends them
          // now). An enacted act only, as on the click path.
          for (const e of (a.events ?? []).slice(0, 6)) host.ui.pushEvent(e);
          // A DOOR CHIP the world enacted (action surfaces — the door token
          // rides a parley turn now): walk the lord to the door before swinging
          // the leaf and bolt (2026-10-08), matching out-of-parley doorVerb.
          if (a.door && a.ok && host.doors) {
            const nearId = host.roster?.player_room;
            const beyondId = a.door.to_room_id;
            const doorPoint = nearId
              ? (host.doors!.doorGraph.get(nearId)?.find((e) => e.to === beyondId && !e.stair)
                ?? host.doors!.doorGraph.get(nearId)?.find((e) => e.to === beyondId)
                ?? host.doors!.doorGraph.get(beyondId)?.find((e) => e.to === nearId))
              : null;
            const stand = nearId && doorPoint ? host.doors!.doorStandPoint(doorPoint, nearId) : null;
            if (stand && host.playerWisp && doorPoint) {
              const pw = host.playerWisp;
              turnRise();
              host.focusPlayer?.(stand);
              void pw.walkTo(stand).then(() => {
                void host.walkMeter.finish({ stand: true });
                pw.face(new Vector3(doorPoint.x, pw.anchor.y, doorPoint.z));
                host.doors!.applyDoorState(a.door);
              });
            } else {
              host.doors!.applyDoorState(a.door);
            }
            return;
          }
          // An enacted light or mat chip (2026-10-08): walk the lord to the fitting or pallet.
          if (a.ok && a.target_id && (a.act === 'light' || a.act === 'snuff' || a.act === 'lay_mat' || a.act === 'roll_mat')) {
            const isMat = a.act === 'lay_mat' || a.act === 'roll_mat';
            const tid = a.target_id;
            const baseId = tid.replace(/:[a-c]$/, '');
            const st = isMat
              ? host.spots.all.find((s) => s.id === tid || s.id.startsWith(baseId + ':'))
              : (host.spots.all.find((s) => s.id === tid) ?? host.spots.all.find((s) => s.id === baseId || s.id.startsWith(baseId + ':')));
            const ap = host.assetById?.(baseId);
            const targetPos = ap
              ? new Vector3(ap.local_x, host.floorY(ap.local_x, ap.local_y, ap.z_level) + 1.05, ap.local_y)
              : (st?.anchor?.pos ?? st?.pos ?? null);
            if (targetPos && host.playerWisp) {
              const wish = st ? st.pos.clone() : targetPos.clone();
              const stand = host.nav.nearestFree(wish) ?? wish;
              const pw = host.playerWisp;
              turnRise();
              host.focusPlayer?.(stand);
              void pw.walkTo(stand).then(() => {
                void host.walkMeter.finish({ stand: true });
                pw.face(new Vector3(targetPos.x, pw.anchor.y, targetPos.z));
                if (isMat) {
                  host.pallets?.matRolledById.set(baseId, a.act === 'roll_mat');
                  host.pallets?.placePallets(lastKnownHour());
                } else {
                  host.litById?.set(baseId, a.act === 'light');
                  host.applyLevel?.();
                }
              });
              return;
            }
          }
          if (!host.playerWisp) return;
          // A gesture is a beat, not a posture: play it where you stand.
          if (a.act === 'bow' || a.act === 'curtsy') {
            host.playerWisp.playEmote(a.act);
            return;
          }
          // THE APPLY PATH (P2b): the act's pose is the server's; nothing is
          // claimed before it. Never laid over a choice the lord made after
          // his line went out (a click on the floor before the reply landed).
          // Pay homage armed in this talk: whom he kneels before (spent on any kneel).
          const homageTo = a.act === 'kneel' ? armedHomageTo : null;
          if (a.act === 'kneel') armedHomageTo = null;
          if (turnStaleForPlayer()) return;
          const pw = host.playerWisp;
          // A kneel's hands (pray / homage / plain), before any branch below
          // folds him (several set the family without applyBody).
          if (a.pose) pw.setKneelManner(a.pose.manner);
          if (a.act === 'stand') {
            // Rising truly leaves the seat — the same law the NPC lane keeps
            // (animateTurnMove): the book's stand and a step off the wood
            // (a stand alone left him inside the chair he rose from).
            applyBody('player', null, { local: true, kind: 'stand', stepOff: true });
            return;
          }
          // A bare kneel with no pose block still folds the body (it simply
          // claims nothing; it once fell out and the figure never knelt).
          const bareKneel = !floorKindOf(a.pose) && !a.pose?.station_id && a.act === 'kneel';
          const onFloorKind = floorKindOf(a.pose) ?? (bareKneel ? 'kneel' : null);
          if (onFloorKind) {
            // On the floor itself (or a bare kneel, "I kneel before the
            // king"): any seat is left, and he folds at the floor's own
            // height. A floor spot clicked during the parley is walked to
            // first (2026-10-08), the family set when the feet land.
            const target = armedFloorAt;
            armedFloorAt = null;
            if (target) {
              bodyClaim('player', a.pose);
              const floorY = host.floorY(target.x, target.z, host.roomOf(host.roster?.player_room ?? '')?.z_level ?? 0);
              standToWalk('player', pw);
              settleOnArrival('player', pw, target, onFloorKind, { surfaceY: floorY }, pw.walkTo(target));
              return;
            }
            // Off a seat he held first, folded when he lands (stepOff); a homage
            // turns to the one knelt before once he is down.
            const homageAt = homageTo ? host.liveByCid.get(homageTo)?.wisp : undefined;
            applyBody('player', a.pose, {
              local: true, kind: onFloorKind, stepOff: true,
              landed: homageAt ? () => pw.face(homageAt.anchor) : undefined,
            });
            // The lord on their knees: the nearest few look.
            if (bareKneel) host.drawLooks(pw.anchor, 'near');
            return;
          }
          // The server's slot-qualified station (the bare-asset search is
          // gone: it found slot :a, the half the book may have given another).
          const sid = a.pose?.station_id;
          const st = sid ? host.spots.all.find((s) => s.id === sid) : undefined;
          if (!st) return;
          host.focusPlayer?.(((a.pose?.verb === 'sit' ? bedSeatOf(st) : undefined) ?? st).pos.clone());
          // Walked there, set down WITH the contact when the feet land (a
          // typed "I sit" once put him on the FLOOR facing wherever).
          applyBody('player', a.pose, { local: true });
    };

    /**
     * Settle the player AT a station, in the posture that station actually
     * offers.
     *
     * IT USED TO FORCE 'seat', WHATEVER IT WAS SETTLING ONTO. From live
     * play: "I right-clicked my writing table to write a letter... because
     * there was no chair, I sat on the floor." A writing desk is a `work`
     * station — its `surfaceY` is the DESK TOP, not a seat top — so folding
     * the hips against it put the body on the floor beside the desk. There
     * was never a chair to sit on, because a desk is not a chair.
     *
     * The station's own kind is the honest answer: you SIT on a seat, you
     * LIE on a bed, and you STAND AND LEAN over a work surface, which is
     * what the `work` pose was built for and exactly how a clerk works a
     * board.
     */
    const postureForKind = (kind: string): PoseKind =>
      kind === 'seat' ? 'seat'
      : kind === 'rest' ? 'rest'
      : kind === 'warm' ? 'warm'
      : kind === 'gaze' ? 'gaze'
      : kind === 'work' ? 'work'
      // a floor hold (pose_book.hold_floor) is a bound 'kneel': without this
      // arm the room reconcile read it as 'stand' and stood the kneeling
      // lord up a moment later (bf1104c, report 170303)
      : kind === 'kneel' ? 'kneel'
      : 'stand';

    // "Stand here" at a station (core/affordances' default arm). Body
    // authority P2a: through the act lane like every other station verb —
    // the walk starts at once, the claim and the family come from the
    // answer (the book holds a stand as a floor hold: act_engine).
    const sitAt = (station: Station): void => actAt(station, 'stand');

    // The act lane (The Stage): a station verb the world truly enacts —
    // same staging walk as sitAt, but the transport is /api/act, the
    // transcript gets the gold line, and the NPCs' prompts learn the truth.
    let lastPlayerStation: string | null = null;
    // What the player's BODY is doing right now, as last staged. Tracked so
    // that walking can break it: see risePlayer.
    let playerPosture: PoseKind = 'stand';
    // 'work' belongs here. It is a held posture with a rig of its own (a lean
    // over the surface) and the server bills it a minute like any other — but
    // it was missing, so "Set to work at the writing desk" claimed no station
    // and never posed the body at all: the one verb whose whole point was to
    // show someone working left them standing idle beside the board.
    const POSTURE_VERBS = new Set(['sit', 'lie', 'kneel', 'warm', 'gaze', 'work']);

    /**
     * THE BODY STANDS BEFORE IT WALKS.
     *
     * From live play: seated at the writing table, the player clicked across
     * the room and "just rode around on the floor on my butt". Every walk
     * lane released the SPOT (so the seat freed up) but nothing ever
     * released the POSE — so the rig kept its folded hips and the figure
     * slid along in a sitting position. Worse, the server never heard about
     * it either: pose_store still held the station and the verb, so the
     * NPCs' prompts went on being told the lord was seated at his desk
     * while he walked about the room.
     *
     * Called at the head of every lane that moves the feet somewhere the
     * player CHOSE — not from the act lane itself, which is already taking
     * a new posture of its own.
     */
    const risePlayer = (o: { stepOff?: boolean } = {}): void => {
      // A walk of his own choosing is a LOCAL action on his body (P2a): any
      // roster or act answer asked before it is older than it. A sit still
      // in flight is superseded at once — the act lane is single-flight, so
      // the stand goes by /api/pose (and actAt re-sends it if the late
      // answer booked the chair after all).
      bumpPose('player');
      if (playerActPending > 0) sendStand();
      // (A seat booked but not yet sat in — the answer came, the feet had
      // not landed — is left as surely as one sat in.)
      if ((poseFamily(playerPosture) === 'stand' && !host.spots.heldBy('player')) || !host.playerWisp) return;
      // Local truth first, so the body is upright the instant the feet move
      // rather than a server round-trip later (optimistic: the server
      // confirms the family). `stepOff` only for a rise in place
      // (walkThenAct already there): a lane that walks is the step.
      applyBody('player', null, { local: true, stepOff: o.stepOff });
      // ...and then the world, so the pose store, the seat ledger and every
      // prompt built after this agree with what is on screen. A stand costs
      // no minutes, so this is free in game time; it is deliberately NOT
      // awaited — the walk must not wait on the wire. Held: no roster asked
      // before the book stands him may sit him back down.
      if (playerActPending === 0) {
        holdPose('player', performAct(host.ui, host.api, { act: 'stand' }, {}));
      }
    };
    /** The lord on his feet where the SERVER already stood him (a quiet wake,
     *  a day abed, answering his own door - BC): the body only, stepping off
     *  the bed or seat; no stand is posted (it would answer "You are already
     *  standing."). */
    const riseAsBooked = (): void => {
      bumpPose('player');
      if ((poseFamily(playerPosture) === 'stand' && !host.spots.heldBy('player')) || !host.playerWisp) return;
      applyBody('player', null, { local: true, stepOff: true });
    };
    /** The player's act lane calls in flight (actAt): a rise sends its stand
     *  by /api/pose while one is. */
    let playerActPending = 0;
    let actWalkSeq = 0;
    /** `then`: run once the server has taken the act (the bite after the seat at the board). */
    const actAt = (
      station: Station, verb: string, then?: () => void, refused?: () => void, manner?: string,
    ): void => {
      followMode.stop('own course');
      if (!host.roster || !host.playerWisp) return;
      if (station.roomId !== host.roster.player_room) {
        const room = host.roomOf(station.roomId);
        if (room) {
          const token = host.claimWalk();
          void host.doors?.walkToRoomAndEnter(room, station.pos.clone(), { token }).then(() => {
            if (host.walkIsCurrent(token) && host.roster?.player_room === station.roomId) {
              actAt(station, verb, then, refused, manner);
            }
          });
        }
        return;
      }
      const posture = POSTURE_VERBS.has(verb);
      // A body verb's answer is applied (applyBody): the postures, and a
      // stand at a station ("Stand here", sitAt).
      const bodyVerb = posture || verb === 'stand';
      // A bed keeps ONE pick target, so a click always hands back `:a`. If
      // that half is held, ask for the other rather than refuse the bed. Only
      // beds: a bench's slots each have their own pick sphere, and a click
      // on one of those means THAT place. Read off the mirror; NOT claimed
      // here — the server books it and the answer claims it (P2a).
      let acted = station;
      const occOf = (id: string): string | null => host.spots.occupantIdOf(id);
      if (posture && station.kind === 'rest' && (verb === 'sit' || verb === 'lie')) {
        const occ = occOf(station.id);
        const sib = host.spots.siblingOf(station.id);
        if (occ && occ !== 'player' && sib && (!occOf(sib.id) || occOf(sib.id) === 'player')) acted = sib;
      }
      // a bed's edge beside one who lies there is its own half's (bedSeatOf)
      const seat = verb === 'sit' ? bedSeatOf(acted) : undefined;
      // Kneeling at a pew is kneeling on the floor beside it, not inside it (bug inbox 10-31).
      const kneelBy = verb === 'kneel' && acted.kind === 'seat';
      const pos = kneelBy
        ? (host.nav.nearestFree(acted.pos) ?? acted.pos).clone()
        : (seat?.pos ?? acted.pos).clone();
      const walked = Vector3.Distance(host.playerWisp.anchor, pos);
      // THE APPLY PATH (body authority P2a): the walk starts at once
      // (optimistic geometry), but the claim and the family come from the
      // server's answer (applyBody) — set when the feet land, or at once if
      // they already have. The 10-29 "I stand in the chair" wait is the
      // answer's latency now, by the plan's decision (REVISION 1).
      let myMove = 0;
      let staged = false;
      let unhold: () => void = () => undefined;
      const walkSeq = ++actWalkSeq;
      // `then` waits for BOTH the server's yes and the feet at the place (the newest walk): the bite
      // is not taken, nor the hours asked, while he is still crossing the hall - and a change of mind
      // on the way (a click elsewhere) drops it.
      let okd = false;
      let arrived = false;
      let thenDone = false;
      // THE BOOK GAVE ANOTHER PLACE (P2b): the answer booked a slot other
      // than the one he walked to (the other bench place at the board, the
      // bed's other half), and applyBody re-walks him there. `then` waits
      // for THAT arrival (applyBody's `landed`), never the first walk's.
      let swapped = false;
      let leftFloor = false;
      const maybeThen = (): void => {
        if (!then || thenDone || !okd || !arrived || walkSeq !== actWalkSeq) return;
        thenDone = true;
        then();
      };
      void performAct(
        host.ui,
        host.api,
        { act: verb, target_id: acted.id, x: pos.x, z: pos.z, walked, manner },
        {
          stage: () => {
            host.focusPlayer?.(pos);
            if (bodyVerb) {
              // A local action on his body, held until the book answers: no
              // roster asked meanwhile may re-book him (poseSeq).
              myMove = bumpPose('player');
              staged = true;
              playerActPending += 1;
              holdPose('player', new Promise<void>((res) => { unhold = res; }));
            }
            // Up before the feet move (standToWalk): a sit or a kneel on the
            // bare floor is left too, and a refusal must stand him on the book.
            if (host.playerWisp && walked > 0.35) {
              leftFloor = !host.spots.heldBy('player') && poseFamily(host.playerWisp.postureState.kind) !== 'stand';
              standToWalk('player', host.playerWisp);
            }
            void host.playerWisp?.walkTo(pos).then(() => {
              // Only an arrival AT the place, by the newest such walk, and
              // not after a refusal: anything else was a change of mind.
              const pw = host.playerWisp;
              if (walkSeq !== actWalkSeq || !pw || swapped) return;
              if (Math.hypot(pw.anchor.x - pos.x, pw.anchor.z - pos.z) > 0.45) return;
              arrived = true;
              maybeThen();
            });
          },
          onRefused: () => {
            if (host.disposed?.()) return;   // (review Carbon C22) the place is gone: no stand posted from it
            // Nothing was claimed. A seat he walked away from is left on the
            // book too (a refused claim leaves him where he was): his walk
            // was a floor walk after all — stand, as risePlayer would.
            if (!bodyVerb || (poseAct.get('player') ?? 0) !== myMove) return;
            if (walkSeq === actWalkSeq) refused?.();
            const left = host.spots.heldBy('player');
            if ((left && left.id !== acted.id) || leftFloor) {
              applyBody('player', null, { local: true });
              sendStand();
            }
          },
          onDone: (r) => {
            if (!r.ok || host.disposed?.()) return;   // (review Carbon C22) nor a stand from a place gone
            if (bodyVerb) {
              if ((poseAct.get('player') ?? 0) === myMove) {
                const booked = r.pose?.station_id ?? null;
                if (then && booked && booked !== acted.id) {
                  swapped = true;
                  arrived = false;
                  applyBody('player', r.pose ?? null, {
                    local: true,
                    landed: () => {
                      if (walkSeq !== actWalkSeq) return;
                      arrived = true;
                      maybeThen();
                    },
                  });
                } else {
                  applyBody('player', r.pose ?? null, { local: true });
                }
              } else if (r.pose?.station_id) {
                // SUPERSEDED (a floor click while the sit was in flight): the
                // book seated him after his stand — stand him there again.
                sendStand();
              }
            }
            okd = true;
            maybeThen();
            // A mat verb repaints the pallet where it lies (M6).
            if (verb === 'lay_mat' || verb === 'roll_mat') {
              host.pallets?.matRolledById.set(station.id.replace(/:[a-c]$/, ''), verb === 'roll_mat');
              host.pallets?.placePallets(lastKnownHour());
            }
            // A light verb flips the fitting where it stands, so the menu
            // offers the other verb on the very next right-click rather than
            // waiting for a room re-read.
            if (verb === 'light' || verb === 'snuff') {
              host.litById?.set(station.id, verb === 'light');
              host.applyLevel?.();
            }
          },
        },
      ).finally(() => {
        if (!staged) return;
        playerActPending -= 1;
        unhold();
      });
    };
    /** THE PLAYER'S OWN BODY ACT WHERE HE IS (Rise, a kneel, a floor sit he
     *  has walked to): actAt's lifecycle without its walk (P2 review) — a
     *  local action (bumpPose), held until the book answers (holdPose,
     *  playerActPending: a roster asked meanwhile never re-seats him), and
     *  the answer applied only while it is still his latest choice (a chair
     *  clicked meanwhile is not clobbered by it). Off the wood first when the
     *  answer leaves the furnishing he was on. */
    const playerBodyAct = (req: ActCall, wireOf: (r: ActResult) => WireBody, landed?: () => void): void => {
      let myMove = 0;
      let staged = false;
      let unhold: () => void = () => undefined;
      void performAct(host.ui, host.api, req, {
        stage: () => {
          myMove = bumpPose('player');
          staged = true;
          playerActPending += 1;
          holdPose('player', new Promise<void>((res) => { unhold = res; }));
        },
        onDone: (r) => {
          if (!r.ok || (poseAct.get('player') ?? 0) !== myMove) return;
          const wire = wireOf(r);
          applyBody('player', wire, { local: true, stepOff: true, landed });
        },
      }).finally(() => {
        if (!staged) return;
        playerActPending -= 1;
        unhold();
      });
    };
    // The claim and the family from the answer (P2a), then off the wood.
    const standUp = (): void => playerBodyAct({ act: 'stand' }, (r) => r.pose ?? null);
    /** A kneel where he stands (the self wheel, out of a talk): a floor hold
     *  (floorKindOf's bare kneel), folded at the floor's own height.
     *  `manner`: in prayer or in homage (absent = plain, hands in the lap);
     *  asked while already kneeling, only the hands change (no stand). */
    const kneelHere = (manner?: 'pray' | 'homage', before?: string): void => playerBodyAct(
      { act: 'kneel', manner, ...(before ? { before_id: before } : {}) }, (r) =>
        r.pose && floorKindOf(r.pose) ? r.pose
          : { station_id: null, kind: 'kneel', verb: 'kneel', manner: r.pose?.manner ?? manner ?? null },
      // Pay homage: turned to the one knelt before once he is down (off a seat
      // first: the step's own amble would turn him away again).
      before ? () => {
        const at = host.liveByCid.get(before)?.wisp;
        if (at) host.playerWisp?.face(at.anchor);
      } : undefined);

    // THE ONE DEED DOOR (the folio, parley-ui). In a parley EVERY deed arms
    // a chip in the pen and fires with the next Send — the reply is built
    // after the deed and sees it. Out of one it fires at once through the
    // act lane, exactly as before. The right-click menus and the
    // middle-click wheels come through here; the folio's drawers, its state
    // strip and its offer banner reach DialoguePanel.armToken themselves —
    // the same one path. (A choice scene is not a parley: it fires at once.)
    const deed = (t: ComposedToken, fireNow: () => void): void => {
      if (host.ui.dialogue.inParley) host.ui.dialogue.armToken(t);
      else fireNow();
    };
    // The station verbs a token carries: the contract's list, plus the
    // fittings' and the pallet's own (the act lane executes them all).
    const STATION_VERB_WORD: Record<string, string> = {
      sit: 'Sit', lie: 'Lie down', kneel: 'Kneel', warm: 'Warm yourself',
      gaze: 'Gaze out', work: 'Set to work', light: 'Set a flame',
      snuff: 'Pinch it out', lay_mat: 'Roll out the pallet', roll_mat: 'Roll up the pallet',
    };
    const deedAt = (station: Station, verb: string): void => {
      // A furnishing in another room is a WALK first (actAt's own lane): the
      // feet are not a deed of the talk.
      if (!STATION_VERB_WORD[verb] || station.roomId !== host.roster?.player_room) {
        actAt(station, verb);
        return;
      }
      // A bed keeps ONE pick target (`:a`): the token names the free half,
      // exactly as actAt claims it — the server must claim the same place.
      let at = station;
      const occ = host.spots.occupantIdOf(station.id);
      if ((verb === 'sit' || verb === 'lie') && station.kind === 'rest'
          && occ && occ !== 'player') {
        const sib = host.spots.siblingOf(station.id);
        if (sib && !host.spots.occupantIdOf(sib.id)) at = sib;
      }
      deed({
        verb,
        target_id: at.id,
        label: `${STATION_VERB_WORD[verb]} › ${(station.name ?? 'here').toLowerCase()}`,
      }, () => actAt(station, verb));
    };
    const standDeed = (): void => deed({ verb: 'stand', label: 'Rise' }, standUp);

    /**
     * LAY A BODY IN ITS BOOKED BED PLACE (deed channel A2's `bed`): an
     * accepted lie_beside / lie_with / be_intimate names the mover and the
     * exact slot the server laid them in. Claim that slot for them, walk
     * them to it, and set them lying with the mattress's own contact — the
     * same rest posture any bed takes, so no special rig and nothing more.
     */
    /** Stage a body onto an exact station (a partner the bind gate brought
     *  along: the bench beside him, the bed's other place) — claimed, walked
     *  to, and set down WITH its contact. */
    const stageAtStation = (cid: string, stationId: string, kind: string): void => {
      const key = pair.bindKey(cid);
      // Through the apply path (P2b): the claim, the walk, and the family
      // WITH its contact when the feet land (a bed's foot edge for a sit).
      // A place this client cannot draw, or one the lord still holds here,
      // is left to the next roster read; a turn's answer is never laid over
      // a choice the lord made after his line went out.
      if (!bodyWisp(key) || !host.spots.all.some((x) => x.id === stationId)) return;
      const occ = host.spots.occupantIdOf(stationId);
      if (occ === 'player' && key !== 'player') return;
      if (key === 'player' && turnStaleForPlayer()) return;
      applyBody(key, { station_id: stationId, kind }, { local: true });
    };
    const stageOnBed = (
      bed: { cid: string; station_id: string | null; ground?: string | null },
      partnerCid?: string | null,
      floorMover?: string | null,
    ): void => {
      const isPlayer = bed.cid === host.roster?.player.id || bed.cid === 'player';
      const key = isPlayer ? 'player' : bed.cid;
      const w = isPlayer ? host.playerWisp : host.liveByCid.get(bed.cid)?.wisp ?? null;
      // A turn's answer is never laid over a choice the lord made after his
      // line went out (P2b); the next roster read heals the rest.
      if (isPlayer && turnStaleForPlayer()) return;
      // A FLOOR LIE (chip-audit leftover, who-moves audit 2026-10-12): no
      // station, a `ground` noun. Nothing staged until the next roster, and
      // then the body appeared on the boards from wherever it stood. Walk it
      // to beside its partner and lay it on the floor itself (floorKindOf's
      // lying posture, WITH the floor's own height — the bed-seats law).
      if (!bed.station_id) {
        const pw = partnerCid ? pair.bindWisp(partnerCid) : null;
        const room = host.roster ? host.roomOf(host.roster.player_room) : undefined;
        if (!bed.ground || !w || !pw || !room) return;
        const floorY = (x: number, z: number): number => host.floorY(x, z, room.z_level);
        bodyClaim(key, null);
        const dir = w.anchor.subtract(pw.anchor);
        dir.y = 0;
        // bf1107 floor_lie_beside_dual_walk_collision (Argon r3; user 11-07
        // floor lie_beside): with BOTH bodies laid on the floor, each walked
        // to 0.7 m from the other's old spot - they crossed, or met on one
        // spot. Only the mover walks; the other lies down where they stand.
        const stays = !!floorMover && pair.bindKey(floorMover) !== key;
        // Side by side, ONE heading (bed-council B2.5): the mover lies 0.6 m
        // off the partner's flank (the side it came from) along the
        // partner's heading — at 0.7 m on whatever line it came in by, the
        // two lay at any angle, head to someone's feet.
        const pYaw = pair.bodyYaw(pw);
        const flank = Vector3.Dot(dir, pair.pSide(pYaw)) >= 0 ? 1 : -1;
        let pos: Vector3;
        if (stays) {
          pos = w.anchor.clone();
        } else {
          const c1 = pw.anchor.add(pair.pSide(pYaw).scale(0.6 * flank));
          const c2 = pw.anchor.add(pair.pSide(pYaw).scale(-0.6 * flank));
          const ok = (p: Vector3): boolean => {
            const f = host.nav.nearestFree(p, 0.3, { roomId: room.id });
            return !!f && Math.hypot(f.x - p.x, f.z - p.z) < 0.05;
          };
          pos = ok(c1) ? c1 : ok(c2) ? c2 : (host.nav.nearestFree(c1, 1.0, { roomId: room.id }) ?? c1);
        }
        pos.y = w.anchor.y;
        const lieYaw = stays ? pair.bodyYaw(w) : pYaw;
        if (isPlayer) host.focusPlayer?.(pos);
        if (poseFamily(w.postureState.kind) !== 'stand') w.setPosture('stand');
        const kindOnFloor = floorKindOf({ station_id: null, ground: bed.ground, kind: 'rest', verb: 'lie' });
        // The floor's family when the feet land (the apply path's setter),
        // unless a newer local action took the body meanwhile.
        const stamp = poseAct.get(key) ?? 0;
        void w.walkTo(pos).then(() => {
          if (bodyWisp(key) !== w || (poseAct.get(key) ?? 0) !== stamp) return;
          bodySettle(key, w, kindOnFloor ?? 'rest', { surfaceY: floorY(pos.x, pos.z), faceYaw: lieYaw });
          if (isPlayer) void host.walkMeter.finish();
        });
        return;
      }
      const st = host.spots.all.find((x) => x.id === bed.station_id) ?? null;
      if (!w || !st) return;
      // Someone else (the lord) holds it here: the next roster decides.
      const occ = host.spots.occupantIdOf(st.id);
      if (occ === 'player' && key !== 'player') return;
      if (isPlayer) host.focusPlayer?.(st.pos.clone());
      // THE APPLY PATH (P2b): the booked bed place, walked to, laid WITH the
      // mattress's contact when the feet land.
      applyBody(key, { station_id: st.id, kind: 'rest', verb: 'lie' }, { local: true });
    };

    /**
     * SIT HERE / LIE HERE on the bare floor (action surfaces, 6C). In a
     * parley it arms the floor chip (`target_id: 'floor'`, a body move); out
     * of one the feet go to the spot and the act lane takes the ground pose
     * there (`ground` on /api/act) — no furnishing claimed.
     */
    const floorPose = (verb: 'sit' | 'lie', px: number, pz: number): void => {
      if (host.ui.dialogue.inParley) {
        const room =
          host.floorRoomAt(px, pz);
        const y = room ? host.floorY(px, pz, room.z_level) + (host.anchorOffset?.('player') ?? 1.1) : (host.playerWisp?.anchor.y ?? 0);
        // Remember clicked floor point so onPlayerAct walks there once staged (2026-10-08).
        armedFloorAt = host.nav.nearestFree(new Vector3(px, y, pz)) ?? new Vector3(px, y, pz);
        // (w2+3 review Carbon C28) under the open sky it is the ground, as the act's own noun below
        const noun = room?.openAir ? 'the ground' : 'the floor';
        host.ui.dialogue.armToken({
          verb,
          target_id: 'floor',
          label: verb === 'sit' ? `Sit › ${noun}` : `Lie down › ${noun}`,
        });
        return;
      }
      if (!host.roster || !host.playerWisp) return;
      const room =
        host.floorRoomAt(px, pz);
      if (!room) return;
      const target = host.nav.nearestFree(new Vector3(px, host.floorY(px, pz, room.z_level) + (host.anchorOffset?.('player') ?? 1.1), pz));
      if (!target) {
        host.ui.pushEvent('(There is no room to settle there.)');
        return;
      }
      host.showClickMarker(new Vector3(target.x, host.floorY(target.x, target.z, room.z_level) + 0.05, target.z));
      const ground = room.openAir ? 'ground' : 'floor';
      // The answer through the one lifecycle (P2 review): a floor hold set
      // down at the floor's own height (applyBody's floor contact — the
      // bed-seats law), and off the chair first when he sat in one and the
      // spot was close enough that walkThenAct never walked him.
      host.walkThenAct(room.id, target, () => playerBodyAct(
        { act: verb, ground, x: target.x, z: target.z },
        (r) => (r.pose && floorKindOf(r.pose) ? r.pose
          : { station_id: null, ground, kind: verb === 'sit' ? 'seat' : 'rest', verb }),
      ));
    };

    const doMoveToFloorPoint = (px: number, pz: number): void => {
      if (!host.roster) {
        if (host.present) {
          // You ARE here — the roster round-trip just hasn't landed yet
          // (or the server is having a slow minute). Never tell someone
          // who walked through the door that they need to travel here.
          host.ui.pushEvent('(The household is still stirring — give it a breath.)');
          return;
        }
        // A GENUINELY remote view: you have no wisp here to move — say so
        // honestly, and the Travel chip does the honest riding.
        host.ui.pushEvent(
          `(You study ${host.placeName()} from afar — Travel here to walk its halls.)`,
        );
        return;
      }
      host.showClickMarker(new Vector3(px, host.floorY(px, pz, host.currentLevel) + 0.05, pz));
      const room =
        // Open-air grounds stay visible from every floor — clicking down
        // into the courtyard from a gallery walks you there via the stairs.
        host.floorRoomAt(px, pz);
      if (!room) return;
      // A NEW CLICK STOPS THE OLD WALK. Not merely tidy: wisps.walkTo begins
      // by pre-empting any route, which RESOLVES the promise the in-flight
      // walkToRoomAndEnter is awaiting — so without this the abandoned walk
      // woke up thinking it had arrived and committed travel() to the place
      // you had just changed your mind about.
      if (host.stopWalking()) host.ui.pushEvent('(You stop where you are.)');
      // Setting your own course breaks any live tail. Leaving followMode
      // armed meant the next idle pulse's roster refresh saw the leader
      // standing in an adjacent room and dragged you right back out the door
      // you just walked through ("three clicks to move into my solar").
      followMode.stop('own course');
      const baseY = host.floorY(px, pz, room.z_level);
      // The click is a WISH, the floor is a FACT: a click inside a table (or
      // tight against a wall) walks to the nearest open floor beside it —
      // never into the wood. nearestFree fails open where no grid exists.
      const wish = new Vector3(px, baseY + (host.anchorOffset?.('player') ?? 1.1), pz);
      const target = host.nav.nearestFree(wish) ?? null;
      if (!target) {
        host.ui.pushEvent('(There is no standing room there.)');
        return;
      }
      // A WALK OF HIS OWN CHOOSING ENDS A PLACEMENT (wheel poses): the server
      // drops it when the pose post moves him, but that is a round trip away,
      // and the placements steer would walk him straight back to his place.
      if (host.roster.player.pose?.place || host.roster.player.pose?.place_to) {
        pair.playerWalkedOff = `${host.roster.player.pose.place_to}|${host.roster.player.pose.place}`;
        host.roster.player.pose.place = null;
        host.roster.player.pose.place_to = null;
        host.roster.player.pose.place_lying = false;
      }
      if (host.roster.player.pose) {
        host.roster.player.pose.facing = null;
        host.roster.player.pose.facing_to = null;
      }
      if (room.id === (host.hereRoomId?.() ?? host.roster.player_room)) {
        if (host.playerWisp) {
          // You get up before you go anywhere — releasing the spot alone
          // left the rig folded and the pose store seated (see risePlayer,
          // which stamps the click and supersedes a sit still in flight).
          risePlayer();
          bodyClaim('player', null); // optimistic: the walk leaves any station
          host.focusPlayer?.(target);
          // No straight-line `walked` any more: the meter integrates the real
          // path frame by frame, so a walk round a wall costs what it costs
          // and the minutes land WHILE you walk instead of all at the end.
          ownFloorWalks += 1;
          ownFloorDest = target;
          void host.playerWisp.walkTo(target)
            .then(() => host.walkMeter.finish({ stand: true }))
            .finally(() => {
              ownFloorWalks = Math.max(0, ownFloorWalks - 1);
              if (ownFloorDest === target) ownFloorDest = null;
            });
        }
      } else {
        void host.doors?.walkToRoomAndEnter(room, target);
      }
    };
    /** MOVE HERE: instant with no talk open; in one it ARMS the Walk chip. */
    const moveToFloorPoint = (px: number, pz: number): void => {
      if (host.ui.dialogue.inLiveParley && host.roster) {
        const room = host.floorRoomAt(px, pz);
        if (!room) return;
        host.armWalk(room.id, room.name,
          room.id === host.roster.player_room ? 'Walk here' : `Walk to ${room.name}`,
          { x: px, z: pz, via: 'floor' });
        return;
      }
      doMoveToFloorPoint(px, pz);
    };
    /** THE DRIFT DETECTOR'S SNAPSHOT (body authority P4): every body of the
     *  lord's room as drawn — the station SpotManager says she holds, her
     *  posture family, and whether she is between places (a route, a
     *  departure, a courtesy rise, a rider, a pose request in flight), which
     *  the server skips. It logs `[pose_drift]` where it disagrees. */
    const bodySnapshot = (): Record<string, [string | null, string, boolean]> | undefined => {
      if (!host.roster) return undefined;
      const out: Record<string, [string | null, string, boolean]> = {};
      const add = (cid: string, key: string, w: Wisp | null): void => {
        if (!w) return;
        const k = w.postureState.kind;
        const walking = !!w.route?.length || host.departing.has(key) || host.courtesyHolding(key)
          || poseHolds.has(key) || k === 'ride';
        out[cid] = [host.spots.heldBy(key)?.id ?? null, poseFamily(k), walking];
      };
      for (const n of host.roster.npcs) add(n.id, n.id, host.liveByCid.get(n.id)?.wisp ?? null);
      add(host.roster.player.id, 'player', host.playerWisp);
      return out;
    };
    /** THE DRIFT, HEALED (bug inbox 20261116-232927). The detector only
     *  printed: a body drawn standing while the book had her kneeling stayed
     *  so until her next pose (the roster's reconcile, npcDrifted, looks only
     *  at a body held on a furnishing). Now a soul the server names as
     *  drifted is re-read and set by the book's own pose through applyBody,
     *  unless something with a better claim owns the body: a walk, a held
     *  pair, a placement's steer, a departure, a courtesy rise, a pose
     *  request in flight, a turn just staged, or a local act since the read
     *  was asked. Once per soul per 8 s: a disagreement the apply cannot
     *  mend is not hammered. NPCs only - the lord has his own reconcile. */
    const driftHealedAt = new Map<string, number>();
    const healDrift = (cids: string[]): void => {
      const now = performance.now();
      const due = cids.filter((cid) => (host.liveByCid.has(cid) || pair.bindKey(cid) === 'player')
        && now - (driftHealedAt.get(cid) ?? -1e9) > 8000);
      if (!due.length) return;
      for (const cid of due) driftHealedAt.set(cid, now);
      const askedAt = poseSeqN;
      void host.refresh().then((r) => {
        if (!r || !host.roster) return;
        // A HELD BODY IS HEALED TOO, and the lord (bed-council BA1, B3.2):
        // the old blanket skip of any soul in a hold left a partner the
        // client drew sitting on while the book had her lying for good.
        // reconcileBook keeps every guard this loop had (a walk, a placement,
        // a departure, a courtesy rise, a request in flight, any stamp since
        // the read was asked) and spares a rider and a bind-rig shape.
        for (const cid of due) {
          const me = pair.bindKey(cid) === 'player';
          const npc = me ? null : host.roster.npcs.find((n) => n.id === cid);
          const pose = me ? host.roster.player.pose : npc?.pose;
          const pw = me ? host.roster.player.pose_with : npc?.pose_with;
          if (pair.reconcileBook(cid, pose, pw, askedAt)) console.debug(`[interior] drift heal: ${cid}`);
        }
      });
    };

    const engine = {
      floorKindOf, poseHolds, bumpPose, poseStale, bodyWisp, bodyClaim, bodySettle, standToWalk, glideTok,
      glideOnBed, riseNpc, routeDone, settleOnArrival, bedSeatOf, stationGeometry, stepOffInto, applyBody,
      turnStaleForPlayer, onLineSent, stampJoiner, stageContact, stageTurn: animateTurnMove, stageVerdict, stageBout,
      stagePlayerAct, postureForKind, sitAt, risePlayer, riseAsBooked, actAt, playerBodyAct, standUp,
      kneelHere, deed, deedAt, standDeed, stageAtStation, stageOnBed, floorPose, doMoveToFloorPoint,
      moveToFloorPoint, bodySnapshot, healDrift,
      /** The latest pose stamp (a roster asked under it is stale for any soul stamped since). */
      get poseSeqN(): number { return poseSeqN; },
      get playerPosture(): PoseKind { return playerPosture; },
      set playerPosture(k: PoseKind) { playerPosture = k; },
      get lastPlayerStation(): string | null { return lastPlayerStation; },
      set lastPlayerStation(id: string | null) { lastPlayerStation = id; },
      /** Walk-meter facts (its posts' `keep_place` / `own_walk`). */
      placeWalks: (): number => pair.placeWalks(),
      ownFloorWalks: (): number => ownFloorWalks,
      ownFloorDest: (): Vector3 | null => (ownFloorWalks > 0 ? ownFloorDest : null),
      /** The talk ended: the floor spot armed in it is forgotten. */
      clearArmedFloor: (): void => { armedFloorAt = null; },
      /** Pay homage armed in a talk (null: disarmed). */
      armHomage: (cid: string | null): void => { armedHomageTo = cid; },
      get pair(): PairEngine { return pair; },
    };
    pair = createPairEngine(host, engine);
    return engine;
}

export type BodyEngine = ReturnType<typeof createBodyEngine>;
