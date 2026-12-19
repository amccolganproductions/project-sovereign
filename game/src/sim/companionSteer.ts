/**
 * HIS COMPANY WALKS WITH HIM — one steer for every tier (on-foot P1.4a).
 *
 * The keep's tails, its abreast lock and its hand-side rig (steerNpcTails,
 * steerHoldLock, holdTrail, steerHoldSides), moved here out of InteriorTier
 * so the street and the castle grounds run the SAME code (user 12-02: his
 * wife on his arm walked locked at his side indoors, and outdoors trailed
 * 1.6 m behind on SettlementTier's fixed strollCompany offset, never locked
 * on, while hand-in-hand partners scattered). The bodies, the comments and
 * every guard are the keep's; only what a tier knows of its own ground sits
 * behind the adapter: who is here (the roster / the /life rows), the bodies,
 * how a tail's walk is routed, where it is too narrow to walk two abreast
 * (the keep: its doorways and the nav grid; the street: building footprints,
 * walls, water and props from its own walk data), and ground height.
 *
 * The tier registers the three steers itself, where they always ran
 * (steerHoldLock FIRST, before the wisps' own update; steerNpcTails and
 * steerHoldSides in order): the order of the frame is part of the law.
 *
 * PRECEDENCE (R12, the on-foot plan): a hand (or arm) partner who is ALSO the
 * lord's follow guide is the abreast lock's while the two walk together —
 * the lock places her at his side every frame, so a led walk can never also
 * drive her ahead of him along her own trail (two movers on one body: she
 * slid sideways and the lord chased a trail that was his own). The keep's
 * steerLedWalk reads `holdsLordsArm` and walks such a lead SOLO: the lord
 * walks each threshold himself, she on his arm or in his hand beside him.
 */
import { Vector3 } from '@babylonjs/core';
import type { Wisp } from '../render/wisps';
import type { HeldPair } from '../net/BackendAPI';
import { LeadTrail } from './leadTrail';
import {
  HOLD_CHECK_MS, HOLD_DOOR_NEAR_M, HOLD_DOOR_ON_ROUTE_M, HOLD_ENGAGE_M, HOLD_FILE_M,
  HOLD_OFFSET_TAU_S, HOLD_RELEASE_M, HOLD_SIDE_M, HOLD_SLIDE_S,
  easeHeading, nearPolyline, sideOf, smooth01,
} from './holdLock';

/** What the steer reads of a soul: the presence row's companion keys. */
export interface CompanionRow {
  id: string;
  following_you?: boolean;
  following_cid?: string | null;
  abreast?: boolean;
  pose_with?: HeldPair | null;
}

/** What a tier lends the steer. Every function is read when a steer runs,
 *  never when the steer is made (the keep makes it long before its roster). */
export interface CompanionSteerAdapter<R extends CompanionRow> {
  /** Who is here; null = nothing read yet (nothing is steered). */
  rows(): readonly R[] | null;
  /** The lord's own block (his id and his hold). */
  lord(): { id: string; pose_with?: HeldPair | null } | null;
  lordBody(): Wisp | null;
  body(cid: string): Wisp | null;
  /** Every body the tier draws (the hand rig's default is put back on the rest). */
  eachBody(fn: (w: Wisp) => void): void;
  /** Nothing is steered (the keep's spotlight). */
  paused(): boolean;
  /** A walk of his is under way beyond his route (the keep's pause at a door). */
  walkInFlight(): boolean;
  /** A body's height as its storey sees it ("same floor?"). */
  storeyY(p: Vector3): number;
  /** A soul another steer keeps where it is (the keep's wheel placements). */
  placed(row: R): boolean;
  /** A tail's walk: stood up off any place she held, routed when asked. */
  tailWalk(cid: string, w: Wisp, to: Vector3, speed: number | undefined, routed: boolean): void;
  /** The lord's walking pace. */
  pace(): number;
  /** A plain tail's pace (undefined: the body's own). */
  followPace?(): number | undefined;
  followGap(): number;
  /** Narrows on his storey a road can thread (the keep: its doorways). */
  narrows(): readonly { x: number; z: number }[];
  /** Is a side spot no place to walk (a wall, a prop, out of his room)? */
  sideBlocked(spot: Vector3): boolean;
  /** Is a straight stride open ground (walkTo takes the straight shot)? */
  strideOpen(from: Vector3, to: Vector3): boolean;
  /** Taken by the hand from a seat: she gets up first. */
  riseFor(cid: string, w: Wisp): void;
  /** Ground height under a locked body; absent = the body keeps its own y. */
  groundY?(x: number, z: number): number;
  /** Hand in hand, standing after a walk: the pair's latched heading. */
  latchHand?(cid: string, yaw: number, mx: number, mz: number): void;
  /** The lord's own body took the hand rig. */
  lordHandhold?(): void;
  /** The lord's hand partner out of the lock's reach is walked over to his
   *  side by this steer (the keep leaves it to steerHeldPoses). */
  handWalkOver?: boolean;
  /** Choose a clear standing point around a target for a plain follower. */
  standNear?(target: Vector3, from: Vector3, gap: number): Vector3;
  /** Snap a raw side/abreast point onto clear floor if blocked by furniture. */
  snapFree?(pos: Vector3): Vector3;
}

export interface CompanionSteer {
  steerNpcTails(): void;
  steerHoldLock(): void;
  steerHoldSides(): void;
  /** Does the abreast lock place this body right now? */
  holdLockOwns(cid: string): boolean;
  /** The partners the lock holds this frame. */
  lockedCids(): string[];
  /** Does this cid hold one of the lord's arms (or his hand)? */
  holdsLordsArm(cid: string): boolean;
  /** Is this NPC being walked hand in hand at an NPC partner's side? */
  npcHandWalking(cid: string): boolean;
  /** The lord's own hand-in-hand partners. */
  lordHandPartners(): string[];
}

type HoldLock = {
  kind: 'arm' | 'hand';
  side: 1 | -1;
  /** Within range and taken: the lock places this body. */
  engaged: boolean;
  /** The lock placed the body on the last frame (so a route in flight on
   *  it is the lock's own lookahead, and a re-take must ease in). */
  placing: boolean;
  /** 0 = single file on the lord's footsteps, 1 = abreast. Eased. */
  lateral: number;
  /** The last blocked-point verdict: the side spot is no place to walk. */
  tight: boolean;
  tightHits: number;
  clearHits: number;
  swapAt: number;
  /** The straight lookahead stride is open floor (last check); null =
   *  not yet tested on this walk. */
  canStride: boolean | null;
  checkAt: number;
  /** Leftover offset from where the body stood when the lock took it,
   *  decayed to nothing — the lock never pops a body onto its spot. */
  offX: number;
  offZ: number;
};

export function createCompanionSteer<R extends CompanionRow>(a: CompanionSteerAdapter<R>): CompanionSteer {
  const holdLocks = new Map<string, HoldLock>();
  /** Is the lord on a walk (his route in flight, or a multi-room walk
   *  under way — walkInFlight, which also spans his pause at each door
   *  while the server carries the party through)? */
  let holdPlayerWalking = false;
  /** Does the abreast lock place this body right now? Arm-in-arm is held at
   *  the side walking or standing; hand-in-hand only while the lord walks
   *  (standing, steerHeldPoses keeps its face-the-camera stance). */
  const holdLockOwns = (cid: string): boolean => {
    const l = holdLocks.get(cid);
    return !!l && l.engaged && (l.kind === 'arm' || holdPlayerWalking);
  };

  const npcFollowCmdAt = new Map<string, number>();
  const npcLastFollowPt = new Map<string, Vector3>();
  // Arm-in-arm choreography state: the player's TRAVEL heading (their
  // last real movement — body yaw alone swings the partner around during
  // a face()), and each partner's side, chosen ONCE at first sight
  // (flipping sides mid-walk reads as teleporting). First takes the
  // right, a second partner the left.
  let abreastHeading: number | null = null;
  let abreastPrevPos: Vector3 | null = null;
  // Side OWNERSHIP, not a count: each of the two arms is held by at most
  // one cid, released when its owner drops off the roster (V4).
  const armSideOwner = new Map<1 | -1, string>();
  /** An NPC leader's last position and travel heading (steerNpcTails'
   *  NPC-to-NPC abreast walk), by leader cid. */
  const npcAbreastMem = new Map<string, { x: number; z: number; yaw: number | null }>();
  /** The player's own hand-in-hand partners (his hold_hands, no shape). */
  const playerHandPartners = (): string[] => {
    const me = a.lord();
    const pw = me?.pose_with;
    if (!a.rows() || !me || !pw || pw.verb !== 'hold_hands' || pw.variant) return [];
    return pw.partners.filter((pid) => pid !== me.id && pid !== 'player');
  };
  /** Does this cid still hold one of the lord's arms — arm in arm, or his
   *  hand (the two holds share the two sides)? */
  const holdsPlayersArm = (cid: string): boolean => {
    const rows = a.rows();
    return !!rows && (rows.some((m) => m.id === cid && m.abreast)
      || playerHandPartners().includes(cid));
  };
  /**
   * A REAL two-slot allocator (two arms, two partners): the old count
   * heuristic gave a third partner the same side as the second and the
   * bodies clipped. The server refuses a third; this is the belt — sides
   * are owned, released when their owner no longer holds his arm or hand,
   * and an unseated third gets no side (the caller stands it fast or lets
   * the ordinary lane have it). A new owner takes `prefer` if it is free
   * (the side she already stands on, so the lock never draws her through
   * him), else the right, else the left. Chosen ONCE: a side is never
   * flipped mid-walk.
   */
  const armSideFor = (cid: string, prefer?: 1 | -1): 1 | -1 | undefined => {
    for (const [s, owner] of [...armSideOwner]) {
      if (owner !== cid && !holdsPlayersArm(owner)) armSideOwner.delete(s);
    }
    for (const s of [1, -1] as const) {
      if (armSideOwner.get(s) === cid) return s;
    }
    const order: readonly (1 | -1)[] = prefer === -1 ? [-1, 1] : [1, -1];
    for (const s of order) {
      if (!armSideOwner.has(s)) {
        armSideOwner.set(s, cid);
        return s;
      }
    }
    return undefined;
  };

  // NPC-TO-NPC HAND IN HAND walks ABREAST too (R12; OPEN_ITEMS "Hand in hand
  // (L1)": no steer had them, so the pair's walk dropped the hold — each half
  // walked to a spot of its own). The arm-in-arm idiom below, for a pair with
  // no follow note: whoever sets off on a walk of her own LEADS this walk (both
  // at once: the lower cid), and the other is re-aimed half a metre off the
  // leader's shoulder on the leader's own road, the side she stood on kept for
  // the walk. The hands stay joined walking (Pair_Handhold, steerHoldSides);
  // once the leader stands, she takes her last step and the pair is the
  // standing stance's again (the keep's steerHeldPoses).
  const npcHandWalks = new Map<string, { lead: string; follow: string; side: 1 | -1; yaw: number | null }>();
  const npcHandFollowers = new Set<string>();
  const npcHandLeads = new Set<string>();
  const npcHandSeen = new Set<string>();
  const endHandWalk = (key: string): void => {
    const p = npcHandWalks.get(key);
    if (!p) return;
    npcHandWalks.delete(key);
    npcHandFollowers.delete(p.follow);
    npcHandLeads.delete(p.lead);
  };
  const steerNpcHands = (rows: readonly R[], lordId: string, now: number): void => {
    npcHandSeen.clear();
    for (const n of rows) {
      const pw = n.pose_with;
      if (!pw || pw.verb !== 'hold_hands' || pw.variant || n.id === lordId) continue;
      // (partners are the OTHERS in the hold: one, for a pair)
      const mate = pw.partners.length === 1 ? pw.partners[0] : null;
      if (!mate || mate === n.id || mate === lordId || mate === 'player') continue;
      const key = n.id < mate ? `${n.id}|${mate}` : `${mate}|${n.id}`;
      if (npcHandSeen.has(key)) continue;
      npcHandSeen.add(key);
      const wa = a.body(n.id);
      const wb = a.body(mate);
      let pair = npcHandWalks.get(key);
      if (!wa || !wb || !wa.core.isEnabled() || !wb.core.isEnabled()) {
        endHandWalk(key);
        continue;
      }
      if (!pair) {
        const aOwn = !!wa.route?.length;
        const bOwn = !!wb.route?.length;
        if (!aOwn && !bOwn) continue;   // standing: the stance has them
        const lead = aOwn && (!bOwn || n.id < mate) ? n.id : mate;
        const L0 = lead === n.id ? wa : wb;
        const F0 = lead === n.id ? wb : wa;
        const r0 = L0.route as readonly Vector3[];
        const yaw0 = Math.atan2(r0[0].x - L0.anchor.x, r0[0].z - L0.anchor.z);
        pair = { lead, follow: lead === n.id ? mate : n.id,
          side: sideOf(yaw0, L0.anchor.x, L0.anchor.z, F0.anchor.x, F0.anchor.z), yaw: null };
        npcHandWalks.set(key, pair);
        npcHandFollowers.add(pair.follow);
        npcHandLeads.add(lead);
      }
      const L = pair.lead === n.id ? wa : wb;
      const F = pair.lead === n.id ? wb : wa;
      const route = L.route;
      if (!route || route.length === 0) {
        // He stands: her last step lands, then the walk is over.
        if (!F.route?.length) endHandWalk(key);
        continue;
      }
      const lp = L.anchor;
      const nx = route[0].x - lp.x;
      const nz = route[0].z - lp.z;
      if (nx * nx + nz * nz > 1e-4) pair.yaw = Math.atan2(nx, nz);
      if (pair.yaw === null) continue;
      // Hands joined through the walk (a plain stand takes the rig).
      for (const b of [L, F]) {
        handAbreast.add(b);
        const ps = b.postureState;
        if (ps.kind === 'stand' && ps.surfaceY === null) b.setPosture('handhold');
      }
      if (now - (npcFollowCmdAt.get(pair.follow) ?? 0) < 200) continue;
      const s = pair.side * HOLD_SIDE_M;
      // A third of a second ahead of his shoulder: the re-aim lands beside him, not behind.
      const lead = L.routeSpeed * 0.3;
      const rawStand = new Vector3(
        lp.x + Math.cos(pair.yaw) * s + Math.sin(pair.yaw) * lead, lp.y,
        lp.z - Math.sin(pair.yaw) * s + Math.cos(pair.yaw) * lead);
      const stand = a.snapFree ? a.snapFree(rawStand) : rawStand;
      if (Vector3.Distance(F.anchor, stand) > 0.35) {
        npcFollowCmdAt.set(pair.follow, now);
        a.tailWalk(pair.follow, F, stand, L.routeSpeed, false);
      }
    }
    for (const k of [...npcHandWalks.keys()]) if (!npcHandSeen.has(k)) endHandWalk(k);
  };

  const steerNpcTails = (): void => {
    const playerWisp = a.lordBody();
    const rows = a.rows();
    const me = a.lord();
    if (!playerWisp || !rows || !me || a.paused()) return;
    const now = performance.now();
    // The player's travel heading, once per pass.
    {
      const p = playerWisp.anchor;
      if (abreastPrevPos) {
        const dx = p.x - abreastPrevPos.x;
        const dz = p.z - abreastPrevPos.z;
        if (dx * dx + dz * dz > 0.0004) abreastHeading = Math.atan2(dx, dz);
      }
      abreastPrevPos = p.clone();
    }
    steerNpcHands(rows, me.id, now);
    const hands = a.handWalkOver ? playerHandPartners() : null;
    for (const n of rows) {
      // Walked hand in hand at an NPC partner's side (steerNpcHands): hers.
      if (npcHandFollowers.has(n.id)) continue;
      // (outdoors) the lord's hand partner walks over to his side as an arm does.
      const handOver = !!hands && hands.includes(n.id);
      const targetCid = n.following_you || handOver ? 'player' : (n.following_cid ?? null);
      if (!targetCid) continue;
      // A PLACED SOUL is kept by steerPlacements (wheel poses): the tail's
      // trailing point would walk it off its place beside, before or behind
      // someone. (The server drops a placement when its body follows.)
      if (a.placed(n)) continue;
      // Within reach, the abreast lock (steerHoldLock) holds the lord's
      // arm-in-arm (or hand-in-hand) partner every frame; the chase below
      // is only the walk-over until then — and never a second hand on her.
      if (targetCid === 'player' && holdLockOwns(n.id)) continue;
      const w = a.body(n.id);
      if (!w || !w.core.isEnabled()) continue;

      const targetAnchor = targetCid === 'player'
        ? playerWisp.anchor
        : a.body(targetCid)?.anchor;
      if (!targetAnchor) continue;

      // NPC-TO-NPC ARM-IN-ARM walks ABREAST too (who-moves audit
      // 2026-10-12; it was the radius-behind chase, one soul trailing the
      // other). The same half-metre off the LEADER's shoulder, on the same
      // heading idiom, but from the leader's own travel and on the one side
      // (an NPC leader holds one arm). The lord's holds are untouched: the
      // branch below and the abreast lock own those.
      if (n.abreast && targetCid !== 'player') {
        const leader = a.body(targetCid);
        if (leader && leader.core.isEnabled()) {
          const lp = leader.anchor;
          const mem = npcAbreastMem.get(targetCid);
          let yawN: number | null = mem?.yaw ?? null;
          if (mem) {
            const dx = lp.x - mem.x;
            const dz = lp.z - mem.z;
            if (dx * dx + dz * dz > 0.0004) yawN = Math.atan2(dx, dz);
          }
          npcAbreastMem.set(targetCid, { x: lp.x, z: lp.z, yaw: yawN });
          const lastCmdN = npcFollowCmdAt.get(n.id) ?? 0;
          if (now - lastCmdN < 200) continue;
          const here = w.anchor;
          if (yawN === null) {
            if (Vector3.Distance(here, lp) > 1.4) {
              npcFollowCmdAt.set(n.id, now);
              a.tailWalk(n.id, w, lp.clone(), a.pace(), false);
            }
            continue;
          }
          const rawN = new Vector3(
            lp.x + Math.cos(yawN) * HOLD_SIDE_M, lp.y, lp.z - Math.sin(yawN) * HOLD_SIDE_M);
          const standN = a.snapFree ? a.snapFree(rawN) : rawN;
          if (Vector3.Distance(here, standN) > 0.35) {
            npcFollowCmdAt.set(n.id, now);
            a.tailWalk(n.id, w, standN, a.pace(), false);
          }
          continue;
        }
      }

      // ARM-IN-ARM: half a metre off the player's shoulder, matched gait —
      // never the radius-behind law below. Re-aimed on a tighter gate
      // (a lateral offset drifts visibly at 600ms).
      if ((n.abreast || handOver) && targetCid === 'player') {
        const lastCmdA = npcFollowCmdAt.get(n.id) ?? 0;
        if (now - lastCmdA < 200) continue;
        const side = armSideFor(n.id);
        // No free arm: stand fast. The server refuses a third partner —
        // this belt only guarantees no body ever clips through another.
        if (side === undefined) continue;
        const yaw = abreastHeading;
        const npcAnchorA = w.anchor;
        if (yaw === null) {
          // Standing still with no heading yet: only close a real gap.
          if (Vector3.Distance(npcAnchorA, targetAnchor) > 1.4) {
            npcFollowCmdAt.set(n.id, now);
            a.tailWalk(n.id, w, targetAnchor.clone(), a.pace(), true);
          }
          continue;
        }
        // The bench-fan convention: the long axis perpendicular to facing.
        const rx = Math.cos(yaw) * HOLD_SIDE_M * side;
        const rz = -Math.sin(yaw) * HOLD_SIDE_M * side;
        const raw = new Vector3(
          targetAnchor.x + rx, targetAnchor.y, targetAnchor.z + rz);
        const stand = a.snapFree ? a.snapFree(raw) : raw;
        if (Vector3.Distance(npcAnchorA, stand) > 0.35) {
          npcFollowCmdAt.set(n.id, now);
          a.tailWalk(n.id, w, stand, a.pace(), true);
        }
        continue;
      }

      const lastCmd = npcFollowCmdAt.get(n.id) ?? 0;
      if (now - lastCmd < 600) continue;

      const npcAnchor = w.anchor;
      const dist = Vector3.Distance(npcAnchor, targetAnchor);
      const FOLLOW_GAP = a.followGap();

      if (dist > FOLLOW_GAP + 0.3) {
        const dir = npcAnchor.subtract(targetAnchor);
        dir.y = 0;
        const d = dir.length() || 1;
        const stand = a.standNear
          ? a.standNear(targetAnchor, npcAnchor, Math.min(FOLLOW_GAP, d))
          : targetAnchor.add(dir.scale(Math.min(FOLLOW_GAP, d) / d));
        stand.y = targetAnchor.y;

        const lastPt = npcLastFollowPt.get(n.id);
        if (lastPt && Vector3.Distance(lastPt, stand) < 0.5) continue;

        npcLastFollowPt.set(n.id, stand.clone());
        npcFollowCmdAt.set(n.id, now);
        a.tailWalk(n.id, w, stand, a.followPace?.(), true);
      }
    }
  };

  // ——— THE ABREAST LOCK (user, 2026-10-04) ———
  //
  // Arm in arm, the partner was CHASED: a walkTo re-aimed every 200 ms to a
  // spot half a metre off the lord's shoulder, sent only once she had
  // drifted 0.35 m from it — so she trailed behind the shoulder and caught
  // up in surges. Hand in hand was worse: steerHeldPoses kept her within
  // half a metre in whatever direction she already stood, so walking
  // dragged her along behind him.
  //
  // Now both of the lord's own holds are LOCKED. Every frame her body is put
  // at his position plus the lateral offset of her side (armSideFor: the
  // two holds share his two sides), turned with his smoothed heading. She
  // is then handed a one-frame lookahead stride at HIS pace, so the body
  // runs its walk — upright, arms trailing, facing his way — in step with
  // his; and it runs BEFORE the wisps' own update (insertFirst), so the
  // stride and the grounding are applied to the spot the lock chose on
  // this very frame.
  //
  // TIGHT SPACES: a doorway on his road (ahead, or just behind on his
  // footsteps), or a side spot outside his room or inside a wall's margin
  // or a prop (the nav grid, the same field walks and click sanity use),
  // puts her in single file HOLD_FILE_M behind him ON HIS FOOTSTEPS (a
  // LeadTrail, as the led walk follows its leader) — through the door
  // exactly where he threaded it — and she slides back out to his side
  // once there is room, eased over HOLD_SLIDE_S. The room crossing itself
  // is the tail's as always (the server carries her, placeLive re-places
  // her); the lock governs only where she stands within the room, and
  // placeLive leaves a body the lock holds where it is. (Out of doors the
  // narrows are the street's own: a side spot in a building's footprint, a
  // wall, a prop or the water — an alley, a gate's passage, a bridge deck.)
  //
  // Out of reach (just accepted across the room, a blink, a stair) the old
  // walk-over stands in — steerNpcTails' chase for an arm, steerHeldPoses'
  // for a hand — until she is within HOLD_ENGAGE_M; the lock then eases her
  // onto her spot (a decaying offset, never a pop).
  //
  // Standing still, an arm keeps its side; a hand is handed back to
  // steerHeldPoses' side-by-side stance, facing the way the walk ended
  // (handYaw, the keep's). A lord seated or kneeling is
  // not locked at all (whatever the tail does there today stands).
  // NPC-to-NPC holds are untouched by the lock (steerNpcTails walks an NPC
  // pair abreast on its own).
  const holdTrail = new LeadTrail();
  let holdYaw: number | null = null;
  /** Bodies walking hand in hand ABREAST this frame (steerHoldLock): the
   *  rig and Pair_Handhold stay on through the walk (steerHoldSides). */
  const handAbreast = new Set<Wisp>();
  let holdPrev: Vector3 | null = null;
  let holdFrameAt = 0;
  /** Too tight to walk two abreast here? `spot` is her side spot, `file`
   *  her single-file spot behind him. */
  const holdTightAt = (p: Vector3, spot: Vector3, file: Vector3): { narrow: boolean; side: boolean } => {
    const route = a.lordBody()?.route ?? null;
    let narrow = false;
    for (const d of a.narrows()) {
      // She is still in a doorway herself.
      if (Math.hypot(d.x - file.x, d.z - file.z) < 0.7) { narrow = true; break; }
      const dp = Math.hypot(d.x - p.x, d.z - p.z);
      if (dp >= HOLD_DOOR_NEAR_M) continue;
      // He is in it, or it is on his road ahead, or on his footsteps just
      // behind — not merely a doorway he is walking past.
      if (dp < HOLD_DOOR_ON_ROUTE_M) { narrow = true; break; }
      if (route && route.length > 0 && nearPolyline(p, route, d, 2.0) < HOLD_DOOR_ON_ROUTE_M) { narrow = true; break; }
      if (!holdTrail.empty
          && holdTrail.project(new Vector3(d.x, p.y, d.z), holdTrail.headS - 1.6, holdTrail.headS).d
            < HOLD_DOOR_ON_ROUTE_M) { narrow = true; break; }
    }
    // The side spot: in his room, on open floor (the tier's own test).
    return { narrow, side: a.sideBlocked(spot) };
  };
  /** Let go of a body: stop the lock's own lookahead stride where it is. */
  const holdRelease = (cid: string, l: HoldLock): void => {
    const w = a.body(cid);
    if (l.placing && w?.route) w.endRoute({ inPlace: true });
    l.engaged = false;
    l.placing = false;
  };
  const holdForget = (cid: string): void => {
    const l = holdLocks.get(cid);
    if (!l) return;
    holdRelease(cid, l);
    holdLocks.delete(cid);
  };
  const steerHoldLock = (): void => {
    const now = performance.now();
    const dt = holdFrameAt ? Math.min(0.1, Math.max(1e-3, (now - holdFrameAt) / 1000)) : 1 / 60;
    holdFrameAt = now;
    const pw0 = a.lordBody();
    const rows = a.rows();
    handAbreast.clear();
    if (!pw0 || !rows || a.paused() || !pw0.core.isEnabled()) {
      for (const cid of [...holdLocks.keys()]) holdForget(cid);
      holdPlayerWalking = false;
      holdPrev = null;
      return;
    }
    // The lord's own holds: arm in arm (the abreast tail lane) and his
    // hand-in-hand. NPC-to-NPC holds are never locked.
    const cands = new Map<string, 'arm' | 'hand'>();
    for (const n of rows) if (n.abreast && n.following_you) cands.set(n.id, 'arm');
    for (const pid of playerHandPartners()) if (!cands.has(pid)) cands.set(pid, 'hand');
    for (const cid of [...holdLocks.keys()]) if (!cands.has(cid)) holdForget(cid);
    const p = pw0.anchor;
    const route = pw0.route;
    // `walking`: his feet are moving this frame (the stride). `inWalk`: a
    // walk is under way — the pause at a door while the server carries the
    // party through is still the walk, and a hand held through it must not
    // be handed back to the standing stance for that breath.
    const walking = !!route && route.length > 0;
    const inWalk = walking || a.walkInFlight();
    holdPlayerWalking = inWalk;
    if (cands.size === 0) {
      holdPrev = null;
      holdYaw = null;
      return;
    }

    // 1. HIS FOOTSTEPS, and HIS HEADING. A cut (a blink, a stair, a
    //    re-anchor) starts the trail again: the old footsteps lead nowhere.
    if (!holdPrev || Math.hypot(p.x - holdPrev.x, p.z - holdPrev.z) > 2.0
        || Math.abs(p.y - holdPrev.y) > 0.8) {
      holdTrail.reset(p);
    } else {
      holdTrail.push(p);
      holdTrail.forgetBefore(holdTrail.headS - 4);
    }
    // The heading is where his feet are GOING (the next point of his
    // route) — his body yaw alone swings with every face(), and frame
    // deltas are jitter at a high refresh rate. Eased, with a deadband.
    let want: number | null = null;
    if (route && route.length > 0) {
      const nx = route[0].x - p.x;
      const nz = route[0].z - p.z;
      if (nx * nx + nz * nz > 1e-4) {
        want = Math.atan2(nx, nz);
      } else if (holdPrev) {
        const dx = p.x - holdPrev.x;
        const dz = p.z - holdPrev.z;
        if (dx * dx + dz * dz > 1e-6) want = Math.atan2(dx, dz);
      }
    }
    if (holdPrev) holdPrev.copyFrom(p);
    else holdPrev = p.clone();
    if (holdYaw === null) holdYaw = want ?? abreastHeading;
    else if (want !== null) holdYaw = easeHeading(holdYaw, want, dt);

    // 2. WHO IS TAKEN. Upright only: a lord seated or kneeling keeps
    //    whatever the tail does there today.
    const upright = inWalk || pw0.pose === 'stand' || pw0.pose === 'handhold';
    const headNow = want ?? holdYaw;
    for (const [cid, kind] of cands) {
      const w = a.body(cid);
      if (!w || !w.core.isEnabled()) {
        holdForget(cid);
        continue;
      }
      // A hand is taken only once he walks: standing, she is not locked,
      // and her side is chosen by the way he actually sets off.
      if (kind === 'hand' && !inWalk && !holdLocks.has(cid)) continue;
      const prefer = headNow === null ? undefined : sideOf(headNow, p.x, p.z, w.anchor.x, w.anchor.z);
      const side = armSideFor(cid, prefer);
      if (side === undefined) {
        holdForget(cid);
        continue;
      }
      let l = holdLocks.get(cid);
      if (!l) {
        l = {
          kind, side, engaged: false, placing: false, lateral: 1,
          tight: false, tightHits: 0, clearHits: 0, swapAt: -Infinity,
          canStride: null, checkAt: 0, offX: 0, offZ: 0,
        };
        holdLocks.set(cid, l);
      }
      l.kind = kind;
      l.side = side;
      const d = Math.hypot(w.anchor.x - p.x, w.anchor.z - p.z);
      const ok = upright && holdYaw !== null && Math.abs(a.storeyY(w.anchor) - a.storeyY(p)) < 1.0;
      if (l.engaged && (!ok || d > HOLD_RELEASE_M)) {
        holdRelease(cid, l);
      } else if (!l.engaged && ok && d <= HOLD_ENGAGE_M) {
        l.engaged = true;
        l.placing = false;
        l.checkAt = 0;
        l.tightHits = 0;
        l.clearHits = 0;
        l.lateral = -1;   // decided by the first check, below
        // Taken by the hand from her bench: she gets up FIRST, on the
        // book (a walk never stands a body, and the bench would stay hers).
        a.riseFor(cid, w);
      }
    }
    const yaw = holdYaw;
    if (yaw === null) return;

    // 3. THE BODIES.
    const fx = Math.sin(yaw);
    const fz = Math.cos(yaw);
    const rx = Math.cos(yaw);
    const rz = -Math.sin(yaw);
    let engagedCount = 0;
    for (const l of holdLocks.values()) if (l.engaged) engagedCount++;
    for (const [cid, l] of holdLocks) {
      if (!l.engaged) continue;
      const w = a.body(cid);
      if (!w) continue;
      if (l.kind === 'hand' && !inWalk) {
        // Hand in hand, standing: steerHeldPoses' stance, side by side and
        // facing the way the walk went. Stop the lookahead stride where she
        // stands.
        a.latchHand?.(cid, yaw, (p.x + w.anchor.x) / 2, (p.z + w.anchor.z) / 2);
        // Still beside him: the next walk sets off hand in hand.
        if (l.lateral >= 0.5) {
          handAbreast.add(w);
          handAbreast.add(pw0);
        }
        if (l.placing) {
          l.placing = false;
          if (w.route) w.endRoute({ inPlace: true });
        }
        continue;
      }
      // Single file: the right-hand partner first, a second behind her.
      const back = HOLD_FILE_M * (engagedCount > 1 && l.side === -1 ? 2 : 1);
      let ax = p.x + rx * HOLD_SIDE_M * l.side;
      let az = p.z + rz * HOLD_SIDE_M * l.side;
      const sF = holdTrail.headS - back;
      let fileX: number;
      let fileZ: number;
      let lookFX: number;
      let lookFZ: number;
      if (sF >= holdTrail.tailS) {
        const f0 = holdTrail.pointAt(sF);
        const f1 = holdTrail.pointAt(Math.min(holdTrail.headS, sF + 0.3));
        fileX = f0.x;
        fileZ = f0.z;
        lookFX = f1.x;
        lookFZ = f1.z;
      } else {
        // Too few footsteps yet (he has only just set off): straight behind.
        fileX = p.x - fx * back;
        fileZ = p.z - fz * back;
        lookFX = p.x - fx * (back - 0.3);
        lookFZ = p.z - fz * (back - 0.3);
      }
      const checking = now >= l.checkAt;
      if (checking) {
        l.checkAt = now + HOLD_CHECK_MS;
        const { narrow, side } = holdTightAt(p, new Vector3(ax, p.y, az), new Vector3(fileX, p.y, fileZ));
        if (l.lateral < 0) { l.tight = narrow || side; l.lateral = l.tight ? 0 : 1; l.tightHits = l.tight ? 2 : 0; l.clearHits = l.tight ? 0 : 3; }
        else if (narrow) { l.tight = true; l.tightHits = 2; l.clearHits = 0; }
        else if (side) { l.clearHits = 0; if (++l.tightHits >= 2) l.tight = true; }
        else { l.tightHits = 0; if (++l.clearHits >= 3) l.tight = false; }
        if (!narrow && side && l.lateral <= 0.25 && now - l.swapAt >= 2000) {
          for (const [s, owner] of [...armSideOwner]) if (owner !== cid && !holdsPlayersArm(owner)) armSideOwner.delete(s);
          const opp = (-l.side) as 1 | -1;
          const alt = new Vector3(p.x + rx * HOLD_SIDE_M * opp, p.y, p.z + rz * HOLD_SIDE_M * opp);
          if (!armSideOwner.has(opp) && !a.sideBlocked(alt)) {
            armSideOwner.delete(l.side); armSideOwner.set(opp, cid);
            l.side = opp; l.tight = false; l.tightHits = 0; l.clearHits = 0; l.swapAt = now; ax = alt.x; az = alt.z;
          }
        }
      }
      const goal = l.tight ? 0 : 1;
      const step = dt / HOLD_SLIDE_S;
      l.lateral = goal > l.lateral ? Math.min(goal, l.lateral + step) : Math.max(goal, l.lateral - step);
      // Hand in hand, abreast: the hands stay joined through the walk (the
      // rig taken from a plain stand if the walk set off without it); in
      // the single-file squeeze they let go, and join again past it.
      if (l.kind === 'hand' && l.lateral >= 0.5) {
        for (const [b, isLord] of [[w, false], [pw0, true]] as const) {
          handAbreast.add(b);
          const ps = b.postureState;
          if (ps.kind === 'stand' && ps.surfaceY === null) {
            b.setPosture('handhold');
            if (isLord) a.lordHandhold?.();
          }
        }
      }
      const sb = smooth01(l.lateral);
      const tx = fileX + (ax - fileX) * sb;
      const tz = fileZ + (az - fileZ) * sb;
      if (!l.placing) {
        // Taking her (or taking her back): from where she stands, eased.
        l.offX = w.anchor.x - tx;
        l.offZ = w.anchor.z - tz;
        l.placing = true;
      } else {
        const k = Math.exp(-dt / HOLD_OFFSET_TAU_S);
        l.offX *= k;
        l.offZ *= k;
        if (Math.hypot(l.offX, l.offZ) < 0.003) {
          l.offX = 0;
          l.offZ = 0;
        }
      }
      const px = tx + l.offX;
      const pz = tz + l.offZ;
      // (out of doors the ground rises and falls under her: her own height)
      const pos = new Vector3(px, a.groundY ? a.groundY(px, pz) : w.anchor.y, pz);
      if (!walking) {
        // Standing (arm in arm), or paused at a door mid-walk: kept at
        // his side (or behind him), still — snapped off furniture if blocked.
        const stopPos = (a.snapFree && a.sideBlocked(pos)) ? a.snapFree(pos) : pos;
        if (Math.hypot(stopPos.x - w.anchor.x, stopPos.z - w.anchor.z) > 0.001 || w.route) w.setAnchor(stopPos);
        l.canStride = null;
        continue;
      }
      w.setAnchor(pos);
      const look = new Vector3(
        lookFX + (ax + fx * 0.3 - lookFX) * sb + l.offX,
        pos.y,
        lookFZ + (az + fz * 0.3 - lookFZ) * sb + l.offZ,
      );
      if (checking || l.canStride === null) l.canStride = a.strideOpen(pos, look);
      if (l.canStride) void w.walkTo(look, { speed: pw0.routeSpeed });
    }
  };

  // ONE HAND IN ONE HAND (walk-together law 8, user): hand in hand is the
  // romantic twin of arm-in-arm - one hand in one hand, the far arm hanging
  // as a walking or standing arm does. The rig (render/pose.ts handhold,
  // seat_hands, rest_hands) cannot know where the partner stands, so each
  // frame every hand-held body is told the SIDE of its own body (+1 its +X
  // = R hand, -1 its -X = L hand) on which its partner stands: the dot of
  // the offset with the body's side axis (cos yaw, -sin yaw - the axis the
  // rolled rigs read). A near-zero dot keeps the last side (no flicker
  // while a pair turns to the camera). Arm-in-arm is not a hand rig.
  const holdSideMemo = new Map<string, 1 | -1>();
  const steerHoldSides = (): void => {
    const rows = a.rows();
    const me = a.lord();
    if (!rows || !me) return;
    const pid = me.id;
    const playerWisp = a.lordBody();
    const wispOf = (cid: string): Wisp | null =>
      cid === 'player' || cid === pid ? (playerWisp ?? null) : a.body(cid);
    const told = new Set<Wisp>();
    const tell = (cid: string, w: Wisp | null, pair: HeldPair | null | undefined): void => {
      if (!w || !pair || pair.verb !== 'hold_hands') return;
      const otherCid = pair.partners.find((x) => x !== cid && !(cid === 'player' && x === pid)
        && !(cid === pid && x === 'player'));
      const o = otherCid ? wispOf(otherCid) : null;
      if (!o) return;
      const dx = o.anchor.x - w.anchor.x;
      const dz = o.anchor.z - w.anchor.z;
      const dot = dx * Math.cos(w.yaw) - dz * Math.sin(w.yaw);
      let side = holdSideMemo.get(cid);
      if (Math.abs(dot) > 0.05 || side === undefined) side = dot >= 0 ? 1 : -1;
      holdSideMemo.set(cid, side);
      const walk = handAbreast.has(w);
      if (w.holdSide !== side || w.holdWalk !== walk) w.setHoldSide(side, walk);
      told.add(w);
    };
    tell(pid, playerWisp ?? null, me.pose_with);
    for (const n of rows) tell(n.id, a.body(n.id), n.pose_with);
    // Anyone not told is not hand-held: the two-handed default.
    if (playerWisp && !told.has(playerWisp) && playerWisp.holdSide !== 0) playerWisp.setHoldSide(0);
    a.eachBody((w) => {
      if (!told.has(w) && w.holdSide !== 0) w.setHoldSide(0);
    });
    if (told.size === 0) holdSideMemo.clear();
  };

  return {
    steerNpcTails,
    steerHoldLock,
    steerHoldSides,
    holdLockOwns,
    lockedCids: () => [...holdLocks].filter(([, l]) => l.engaged).map(([cid]) => cid),
    holdsLordsArm: holdsPlayersArm,
    npcHandWalking: (cid) => npcHandFollowers.has(cid) || npcHandLeads.has(cid),
    lordHandPartners: playerHandPartners,
  };
}
