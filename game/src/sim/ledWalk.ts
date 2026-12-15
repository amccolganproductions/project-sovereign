/**
 * THE LED WALK, ONE FOR EVERY TIER (on-foot P1.4b; swarm S1.4).
 *
 * The keep's led walk (steerLedWalk, its stretch, its drive) and the read of a
 * follow after each presence payload (followAfterRoster), moved here out of
 * InteriorTier so the street runs the SAME code: outdoors a lead deadlocked
 * (the server's one-mover carry rule waits for the client to walk the party,
 * and the street had nothing that walked it - the leader stood 2 m off,
 * inside the street follow's 6 m gap, and neither soul ever moved). The
 * bodies, the comments and every guard are the keep's; only what a tier knows
 * of its own ground sits behind the adapter: the bodies, the walk epoch, the
 * pace, the storey, the ground under the lord's feet, and (for the read after
 * a payload) where a destination is and how to walk on toward it.
 *
 * The tier registers `steer` itself, where steerLedWalk always ran.
 *
 * PRECEDENCE (R12, sim/companionSteer.ts): a guide on his arm or holding his
 * hand is the abreast lock's - the led walk goes SOLO (the lord walks each
 * threshold himself, she beside him).
 */
import { Vector3 } from '@babylonjs/core';
import type { Wisp } from '../render/wisps';
import { followMode, type FollowTarget } from '../core/followMode';
import { LeadTrail } from './leadTrail';

// ——— THE LED WALK: the hold-arm, reversed (user, 2026-10-04) ———
//
// A led walk used to be a relay: at every doorway the lord was halted
// while the guide was sent to the threshold (up to four seconds), then
// the lord was walked through it to the CENTRE of the next room — past
// his guide — and, once that walk ended, steerFollow saw him 1.7 m ahead
// of the man he was following and walked him back to the door to fall in
// behind. Stop, overtake, walk back, at every room ("janky").
//
// The held pose (steerHeldPoses) has never had any of that: one body is
// the anchor, the other is re-aimed on a short throttle to a fixed offset
// from it, and the pair moves as one. This is that, turned round: the
// LEADER is the anchor and walks door to door at the lord's pace; the
// lord is re-aimed every LEAD_REAIM_MS to a point LEAD_GAP behind him —
// measured ALONG THE LEADER'S OWN FOOTSTEPS (LeadTrail), never along the
// straight line to wherever he stands now, which cuts corners and walls.
// The lord still crosses each threshold under his own feet, so the
// server travel per room, its order, the walk meter and the clock are
// exactly as before (walkToRoomAndEnter's `led` legs; out of doors, the
// building's door and its travel).
//
// THE LEADER IS THE ONE WHO WAITS. Fall more than LEAD_WAIT_GAP behind
// on the trail (a crowd, a corner) and he stands until you are within
// LEAD_RESUME_GAP again — as the hold-arm partner keeps station — rather
// than the lord being halted at every door to wait for him.
export const LEAD_GAP = 1.2;
const LEAD_SLOW_GAP = 1.9;
const LEAD_WAIT_GAP = 2.6;
const LEAD_RESUME_GAP = 2.1;
const LEAD_REAIM_MS = 150;
/** No progress for this long (a body wedged somewhere): the lord walks
 *  the rest to each threshold himself, as any walk does. */
const LEAD_STALL_MS = 6000;
const LEAD_SETTLE_MAX_MS = 12000;
/** How far into the destination the leader steps before he stops. */
export const LEAD_STEP_IN_M = 1.6;

type LedWalk = {
  cid: string;
  target: FollowTarget;
  /** The walk epoch this led walk owns the feet under. */
  token: number;
  trail: LeadTrail;
  /** On the trail yet? Until then the player is walking to join it. */
  joined: boolean;
  /** The player's arc position along the trail, once joined. */
  playerS: number;
  /** The leader's measured pace, m/s (smoothed). */
  vL: number;
  prevLeader: Vector3;
  lastFrameAt: number;
  cmdAt: number;
  /** When the walk last made progress — the stall fail-safe. */
  progressAt: number;
  /** The leader's remaining route while he stands waiting for the lord. */
  paused: Vector3[] | null;
  leaderArrived: boolean;
  /** Stalled: walk the lord to each threshold himself (the old way). */
  solo: boolean;
  soloCmd: Vector3 | null;
  /** Where the lord comes to rest at the end of this stretch. */
  arriveAt: Vector3;
  finalCmd: boolean;
  reach: { target: Vector3; resolve: (ok: boolean) => void } | null;
  settle: { resolve: (ok: boolean) => void } | null;
};

/** What a tier lends the led walk. Read when the steer runs, never when it is made. */
export interface LedWalkAdapter {
  lordBody(): Wisp | null;
  body(cid: string): Wisp | null;
  /** Nothing is steered (the keep's spotlight). */
  paused(): boolean;
  /** Does this walk epoch still own the lord's feet? */
  walkIsCurrent(token: number): boolean;
  walkSpeed(): number;
  /** A body's height as its storey sees it ("same floor?"). */
  storeyY(p: Vector3): number;
  /** Does this cid hold the lord's arm or hand (companionSteer.holdsLordsArm)? */
  holdsLordsArm(cid: string): boolean;
  /** The lord's walk is under way (placeLive leaves his body to it). */
  setWalkInFlight(on: boolean): void;
  /** A follow-driven crossing holds the follow's other steers off (the keep's followBusy). */
  setFollowBusy(on: boolean): void;
  /** The height to aim the lord's stride at (out of doors the ground's own); absent = his own y. */
  lordY?(x: number, z: number): number;
  /** The way a SOLO lord walks to his goal (out of doors the roads, never through a house or the
   *  river - w1 review U3); absent = straight, as within a room of the keep. */
  soloWay?(from: Vector3, to: Vector3): Vector3[];
}

export interface LedWalkDriver {
  /** steerLedWalk: the tier registers it on its frame. */
  steer(): void;
  /** One led stretch: the leader walks `waypoints` to `stop`, the lord on his
   *  trail, coming to rest at `arriveAt`. */
  begin(t: FollowTarget, token: number, leader: Wisp, stop: Vector3, waypoints: Vector3[], arriveAt: Vector3): void;
  /** Let go of both bodies. `halt` stops the lord where he stands — only
   *  while this walk still owns his feet. */
  end(halt: boolean): void;
  /** A led leg: resolves true once the lord has passed `door`. */
  reach(door: Vector3): Promise<boolean>;
  /** The end of a led stretch: both bodies standing (capped: `maxMs`, else the keep's room-sized cap). */
  settle(maxMs?: number): Promise<boolean>;
  /** settle() with the lord's walk in flight (a stretch with no threshold of its own). */
  settleInFlight(maxMs?: number): Promise<boolean>;
  /** Drive a led walk, a pass at a time (the tier's pass: false = the drive is over). */
  drive(t: FollowTarget, pass: () => Promise<boolean>, arrived: () => boolean): Promise<void>;
  /** Can this walk be led from here — the leader's body live, shown, and on the lord's storey? */
  canLead(cid: string): boolean;
  /** The leader whose body a led walk owns, for the WHOLE drive (stair cuts included). */
  leaderCid(): string | null;
  /** sovereign:follow's detail: a led walk ends the instant its lead does. */
  followChanged(target: FollowTarget | null | undefined): void;
}

export function createLedWalk(a: LedWalkAdapter): LedWalkDriver {
  let ledWalk: LedWalk | null = null;
  let ledLeaderCid: string | null = null;
  const yAt = (x: number, z: number, y: number): number => (a.lordY ? a.lordY(x, z) : y);

  /** Let go of both bodies. `halt` stops the lord where he stands — only
   *  while this walk still owns his feet (a click that took them is not
   *  ours to cancel). */
  const endLedSteer = (halt: boolean): void => {
    const lw = ledWalk;
    if (!lw) return;
    ledWalk = null;
    const leader = a.body(lw.cid);
    if (leader && !lw.leaderArrived && leader.route) leader.endRoute({ inPlace: true });
    if (halt && a.walkIsCurrent(lw.token)) a.lordBody()?.endRoute({ inPlace: true });
    lw.reach?.resolve(false);
    lw.reach = null;
    lw.settle?.resolve(false);
    lw.settle = null;
  };

  /** A led leg: resolves true once the lord has passed `door`, false if
   *  the walk was stopped first. */
  const ledReach = (door: Vector3): Promise<boolean> => {
    const lw = ledWalk;
    if (!lw) return Promise.resolve(false);
    lw.reach?.resolve(false);
    return new Promise<boolean>((resolve) => {
      lw.reach = { target: door.clone(), resolve };
    });
  };

  /** The end of a led stretch: both bodies standing (capped, so nothing
   *  can hold walkInFlight for ever). */
  const ledSettle = (maxMs = LEAD_SETTLE_MAX_MS): Promise<boolean> => {
    const lw = ledWalk;
    if (!lw) return Promise.resolve(false);
    return Promise.race([
      new Promise<boolean>((resolve) => {
        lw.settle = { resolve };
      }),
      new Promise<boolean>((resolve) => window.setTimeout(() => resolve(true), maxMs)),
    ]);
  };

  /** Is the lord standing in the road the leader is about to walk? Then
   *  he lets him pass rather than stepping back to fall in behind. */
  const inLeadersWay = (leader: Wisp, p: Vector3): boolean => {
    const route = leader.route;
    if (!route || route.length === 0) return false;
    const fwdX = route[0].x - leader.anchor.x;
    const fwdZ = route[0].z - leader.anchor.z;
    if (fwdX * (p.x - leader.anchor.x) + fwdZ * (p.z - leader.anchor.z) <= 0) return false;
    let a0: Vector3 = leader.anchor;
    let walked = 0;
    for (const b of route) {
      const vx = b.x - a0.x;
      const vz = b.z - a0.z;
      const len2 = vx * vx + vz * vz;
      const t = len2 > 1e-9
        ? Math.max(0, Math.min(1, ((p.x - a0.x) * vx + (p.z - a0.z) * vz) / len2))
        : 0;
      if (Math.hypot(p.x - (a0.x + vx * t), p.z - (a0.z + vz * t)) < 0.9) return true;
      walked += Math.sqrt(len2);
      if (walked > 5) break;
      a0 = b;
    }
    return false;
  };

  const steerLedWalk = (): void => {
    const lw = ledWalk;
    if (!lw) return;
    const now = performance.now();
    const dt = Math.min(0.1, Math.max(1e-3, (now - lw.lastFrameAt) / 1000));
    lw.lastFrameAt = now;
    // Somebody else has the feet (a click, an entry event's halt), or the
    // lead itself ended: let go — and never halt a walk that is theirs.
    if (!a.walkIsCurrent(lw.token) || followMode.target !== lw.target) {
      endLedSteer(false);
      return;
    }
    const playerWisp = a.lordBody();
    if (!playerWisp || a.paused()) return;
    const p = playerWisp.anchor;
    const ws = a.walkSpeed();
    const leader = a.body(lw.cid);
    if (!lw.solo && (!leader || Math.abs(a.storeyY(leader.anchor) - a.storeyY(p)) > 1.5)) {
      // He is gone from the room (or the storey): the lord walks the rest
      // to each threshold himself, as a walk always has.
      lw.solo = true;
    }
    // A GUIDE ON HIS ARM OR IN HIS HAND (R12; sim/companionSteer.ts): the
    // abreast lock places her at his side while the two walk, so she cannot
    // also walk ahead on a trail for him to keep to (two movers on one body).
    // The hold wins: the lord walks each threshold himself, she beside him.
    if (!lw.solo && a.holdsLordsArm(lw.cid)) lw.solo = true;
    if (!lw.solo && (lw.reach || lw.settle) && now - lw.progressAt > LEAD_STALL_MS) {
      console.debug('[led walk] stalled: the lord walks on himself');
      lw.solo = true;
    }

    if (lw.solo) {
      if (leader && lw.paused) {
        const rest = lw.paused;
        lw.paused = null;
        void leader.walkTo(rest[rest.length - 1], { speed: ws, waypoints: rest.slice(0, -1) });
      }
      const goal = lw.reach?.target ?? (lw.settle ? lw.arriveAt : null);
      if (!goal) return;
      if (!playerWisp.route && Math.hypot(p.x - goal.x, p.z - goal.z) < 0.5) {
        if (lw.reach) {
          const r = lw.reach;
          lw.reach = null;
          r.resolve(true);
        } else if (lw.settle) {
          const s = lw.settle;
          lw.settle = null;
          s.resolve(true);
        }
        return;
      }
      if (lw.soloCmd !== goal || (!playerWisp.route && now - lw.cmdAt >= LEAD_REAIM_MS)) {
        lw.soloCmd = goal;
        lw.cmdAt = now;
        const to = new Vector3(goal.x, yAt(goal.x, goal.z, p.y), goal.z);
        void playerWisp.walkTo(to, { speed: ws, waypoints: a.soloWay?.(p, to) ?? [] });
      }
      return;
    }
    const L = leader!;

    // 1. THE LEADER'S FOOTSTEPS.
    const step = Math.hypot(L.anchor.x - lw.prevLeader.x, L.anchor.z - lw.prevLeader.z);
    if (step > 2.0) {
      // A cut (a blink, a re-anchor at a stair head): the old footsteps
      // lead nowhere now. Start the trail again from where he stands.
      lw.trail.reset(L.anchor);
      lw.joined = false;
      lw.playerS = 0;
      lw.vL = 0;
    } else {
      lw.vL += (step / dt - lw.vL) * Math.min(1, dt * 6);
      lw.trail.push(L.anchor);
      if (step > 0.005) lw.progressAt = now;
    }
    lw.prevLeader.copyFrom(L.anchor);
    const headS = lw.trail.headS;
    const tailS = lw.trail.tailS;

    // 2. THE LORD, ON THE TRAIL.
    let gap: number;
    if (!lw.joined) {
      // Joining: he falls in where the trail passes him. Close enough, or
      // standing in the leader's road, he lets the leader go by first —
      // walking BACK to fall in behind is the very thing this replaces.
      const near = lw.trail.project(p, tailS, Math.max(tailS, headS - 0.5));
      if (headS - tailS > 0.5 && near.d < 0.6) {
        lw.joined = true;
        lw.playerS = near.s;
      }
      gap = Math.hypot(p.x - L.anchor.x, p.z - L.anchor.z);
      if (!lw.joined && now - lw.cmdAt >= LEAD_REAIM_MS) {
        lw.cmdAt = now;
        if (gap <= LEAD_GAP + 0.3 || inLeadersWay(L, p)) {
          if (playerWisp.route) playerWisp.endRoute({ inPlace: true });
        } else {
          const j = lw.trail.pointAt(Math.max(tailS, headS - LEAD_GAP));
          void playerWisp.walkTo(new Vector3(j.x, yAt(j.x, j.z, p.y), j.z), { speed: ws });
        }
      }
    } else {
      gap = 0;
    }
    if (lw.joined) {
      const pr = lw.trail.project(p, lw.playerS - 0.5, lw.playerS + 3);
      if (pr.s > lw.playerS + 0.02) lw.progressAt = now;
      lw.playerS = Math.max(lw.playerS, Math.min(pr.s, headS));
      gap = headS - lw.playerS;
      if (!lw.finalCmd && (now - lw.cmdAt >= LEAD_REAIM_MS || !playerWisp.route)) {
        const moving = !!L.route && lw.vL > 0.15;
        let sTo: number | null = null;
        let speed = ws;
        if (!moving) {
          // He stands (waiting, or arrived): close to LEAD_GAP behind him —
          // and, if he stopped just past a door the lord has yet to pass,
          // far enough to be through it.
          sTo = headS - LEAD_GAP;
          if (lw.reach) {
            const dn = lw.trail.project(lw.reach.target, tailS, headS);
            if (dn.d < 0.45) sTo = Math.max(sTo, Math.min(headS - 0.5, dn.s + 0.3));
          }
          if (sTo < lw.playerS + 0.2) sTo = null;
        } else if (gap < LEAD_GAP - 0.35) {
          // Treading on his heels: let him draw ahead.
          if (playerWisp.route) playerWisp.endRoute({ inPlace: true });
        } else {
          // Matched to HIS pace, plus a pull toward the gap — so the lord
          // neither surges nor stalls. The aim leads by a third of a second
          // so a re-aim always lands before the walk runs out.
          speed = Math.max(0.35 * ws, Math.min(1.5 * ws, lw.vL + 1.6 * (gap - LEAD_GAP)));
          sTo = Math.min(headS - 0.8, headS - LEAD_GAP + lw.vL * 0.35);
        }
        if (sTo !== null && sTo > lw.playerS + 0.1) {
          lw.cmdAt = now;
          const route = lw.trail.between(lw.playerS, sTo).map((v) => new Vector3(v.x, yAt(v.x, v.z, p.y), v.z));
          const end = route.pop();
          if (end) void playerWisp.walkTo(end, { speed, waypoints: route });
        }
      }
      lw.trail.forgetBefore(lw.playerS - 1.0);
    }

    // 3. THE LEADER KEEPS STATION — he slows, then stands, for a lord who
    //    has fallen behind, and walks on when he has caught up.
    if (!lw.leaderArrived) {
      if (lw.paused) {
        if (gap < LEAD_RESUME_GAP) {
          const rest = lw.paused;
          lw.paused = null;
          void L.walkTo(rest[rest.length - 1], { speed: ws, waypoints: rest.slice(0, -1) });
        }
      } else if (L.route) {
        if (gap > LEAD_WAIT_GAP) {
          lw.paused = L.route.map((v) => v.clone());
          L.endRoute({ inPlace: true });
        } else {
          L.setRouteSpeed(gap > LEAD_SLOW_GAP ? ws * 0.55 : ws);
        }
      } else {
        lw.leaderArrived = true;
      }
    }

    // 4. THRESHOLDS — passed, not stood upon.
    if (lw.reach) {
      const door = lw.reach.target;
      let ok = Math.hypot(p.x - door.x, p.z - door.z) < 0.4;
      if (!ok && lw.joined) {
        const dn = lw.trail.project(door, tailS, headS);
        ok = dn.d < 0.45 && lw.playerS >= dn.s - 0.05;
      }
      if (ok) {
        const r = lw.reach;
        lw.reach = null;
        r.resolve(true);
      }
    }

    // 5. ARRIVED — he has stopped inside; the lord comes to his side.
    if (lw.settle && lw.leaderArrived && !lw.reach) {
      if (!lw.finalCmd) {
        lw.finalCmd = true;
        const at = lw.arriveAt;
        void playerWisp.walkTo(new Vector3(at.x, yAt(at.x, at.z, p.y), at.z), { speed: ws });
      } else if (!playerWisp.route) {
        playerWisp.face(L.anchor);
        const s = lw.settle;
        lw.settle = null;
        s.resolve(true);
      }
    }
  };

  return {
    steer: steerLedWalk,
    begin(t, token, leader, stop, waypoints, arriveAt) {
      const now = performance.now();
      const trail = new LeadTrail();
      trail.reset(leader.anchor);
      ledWalk = {
        cid: t.cid, target: t, token, trail,
        joined: false, playerS: 0, vL: 0,
        prevLeader: leader.anchor.clone(), lastFrameAt: now, cmdAt: 0, progressAt: now,
        paused: null, leaderArrived: false, solo: false, soloCmd: null,
        arriveAt, finalCmd: false, reach: null, settle: null,
      };
      void leader.walkTo(stop, { speed: a.walkSpeed(), waypoints });
    },
    end: endLedSteer,
    reach: ledReach,
    settle: ledSettle,
    async settleInFlight(maxMs) {
      a.setWalkInFlight(true);
      try {
        return await ledSettle(maxMs);
      } finally {
        a.setWalkInFlight(false);
      }
    },
    /**
     * Holds the follow busy for the whole drive, so neither the follow's own
     * steers nor a payload's read puts a second hand on either body.
     */
    async drive(t, pass, arrived) {
      a.setFollowBusy(true);
      ledLeaderCid = t.cid;
      try {
        for (let n = 0; n < 8; n++) {
          if (!(await pass())) return;
        }
      } finally {
        endLedSteer(false);
        ledLeaderCid = null;
        a.setFollowBusy(false);
        // Where he agreed to be: the walk is over (the payload read's own
        // 'arrived' test, run now rather than at the next read).
        if (followMode.target === t && arrived()) followMode.stop('arrived');
      }
    },
    canLead(cid) {
      const w = a.body(cid);
      const pw = a.lordBody();
      return !!(w && pw && w.core.isEnabled() && pw.core.isEnabled()
        && Math.abs(a.storeyY(w.anchor) - a.storeyY(pw.anchor)) < 1.5);
    },
    leaderCid: () => ledLeaderCid,
    // A led walk ends the instant its lead does — synchronously, inside
    // followMode.stop(), so the lord is halted BEFORE whatever stopped the
    // lead (a talk, a door chosen from the menu) gives his feet their next
    // order, and never after it.
    followChanged(target) {
      const lw = ledWalk;
      if (lw && target !== lw.target) endLedSteer(true);
    },
  };
}

/** What a follow's read of each presence payload asks of its tier. */
export interface FollowAfterAdapter {
  /** The mark's row, when he is here to be seen. */
  row(cid: string): { leading_you?: boolean; lead?: { dest: string; dest_name: string } | null } | null;
  /** Is the lord at this destination? */
  atDest(dest: string): boolean;
  /** Does this tier know the destination (a way it can walk)? */
  knows(dest: string): boolean;
  /** The tier's pass is free to act (its payload read, nothing follow-driven in flight). */
  ready(): boolean;
  /** Walk on toward the destination (led, when his body is here to lead). False: no way from here. */
  walkOn(t: FollowTarget, dest: string): boolean;
  /** Without a known destination: the mark seen going (an open door, a street door). */
  seen(t: FollowTarget): boolean;
  /** The mark is gone: the tier's line. */
  lost(name: string): void;
}

/**
 * After each applied presence payload (the keep's roster, the street's life): is the mark
 * still beside you? Gone through a door? (Moved out of InteriorTier.followAfterRoster.)
 * `driving`: the leader a led walk owns right now (LedWalkDriver.leaderCid).
 */
export function followAfterPresence(a: FollowAfterAdapter, driving: string | null): void {
  const t = followMode.target;
  // THE SERVER'S DESTINATION, READ FIRST (w1 review U2). Across a door it is
  // the same place in this tier's own terms: out of doors the building a room
  // stands in (idle_engine.outdoor_lead_dest), indoors the very room again.
  // Read after the tests below, the street walked on toward a room id it has
  // no door for, and a lead into a building's inner room stopped at its
  // entrance hall (the building id is "here" to the keep's atDest).
  if (t && !t.shadow) {
    const ld = a.row(t.cid);
    if (ld?.leading_you && ld.lead?.dest && (!t.dest || t.dest.room_id !== ld.lead.dest)) {
      t.dest = { room_id: ld.lead.dest, room_name: ld.lead.dest_name };
    }
  }
  // THE END SIGNAL REACHES A LED WALK IN FLIGHT. The old relay re-read
  // `leading_you` below before every room; a driven led walk holds
  // followBusy across a whole floor, so the server's word that the lead
  // is over (barred, departed) is honoured here instead of at its end.
  // Not in the destination itself: arriving there ends the lead too, and
  // the drive closes that one as 'arrived'.
  if (t && !t.shadow && driving === t.cid && t.dest && !a.atDest(t.dest.room_id)) {
    const ln = a.row(t.cid);
    if (ln && !ln.leading_you) {
      followMode.stop('ended');
      return;
    }
  }
  if (!a.ready()) return;

  // FollowMode is armed by the player clicking an offer chip and by nothing else.
  // Adopting leading_you here silently hijacked the lord's feet on unaccepted offers
  // (a lord walked off on a journey he never agreed to).
  if (!t) return;

  const dest = t.dest?.room_id ?? null;
  if (dest && a.atDest(dest)) {
    // You are where you agreed to be. The walk is over whether or not she
    // is standing here yet — the lead lane brings her the rest of the way.
    // Tested before the 'still beside you' return so arriving with your
    // leader disarms the follow instead of staying armed forever.
    followMode.stop('arrived');
    return;
  }

  // THE CONTRACTED END SIGNAL (Phase 2 FIX 2):
  // The server is authoritative about whether a lead is live. If the leader
  // is present in the room, check if the server says their lead is still live.
  // If the server ended it (e.g. arrived, barred, departed), disarm followMode!
  // (A SHADOW - the street's "Follow them", no lead behind it - has no lead to end:
  // she is simply walked after while she is in sight.)
  const leaderHere = a.row(t.cid);
  if (leaderHere) {
    if (t.shadow) return;
    if (!leaderHere.leading_you) {
      followMode.stop('ended');
      return;
    }
    // (the server's destination advice was read at the top - U2)
    // AND THEN KEEP WALKING. This used to `return` — "still beside you" —
    // which was right while the leader stepped on his own clock: if he was
    // still here, there was nothing to follow yet. Under the carry rule he
    // NEVER leaves your room on his own, so that test is now always true,
    // and it sat as the only gate in front of the route step below. He
    // walked his wisp to the doorway to lead, as he should, and then stood
    // there waiting for a lord that nothing in the client would move.
    //
    // A walk with nowhere to go is just company — that still returns.
    if (!dest || !a.knows(dest)) return;
    // Otherwise fall through: take the next room on the route, and he is
    // carried across the threshold with you.
  }

  // OUT OF SIGHT IS NOT LOST — not when she TOLD you where she was going.
  // THE DESTINATION IS CONSULTED FIRST, and that ordering is the fix for
  // "we kept going back the way we came": a leader glimpsed through an
  // open door into a room already crossed used to win over the route, and
  // turned the pair around. A named destination outranks a sighting.
  if (dest && a.knows(dest) && a.walkOn(t, dest)) return;

  // Without a known destination, follow by sight.
  if (a.seen(t)) return;

  const name = followMode.stop('lost');
  if (name) a.lost(name);
}
