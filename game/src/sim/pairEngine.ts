/**
 * THE HELD PAIRS (on-foot wave 2, P2.2a.1): the keep's held-pose shapes and placements, the
 * post-turn churn (engage / break / the book's reconcile) and the four held steers, moved out of
 * InteriorTier VERBATIM so the street can run the same code (P2.2a.2). Built ONLY by
 * sim/bodyEngine.ts's createBodyEngine (the two halves call each other; see its header): every
 * tier fact comes through `host` (BodyHost), every body-applier call through `body` (BodyApi).
 *
 * The moved bodies keep their InteriorTier indentation (four spaces inside the factory) so
 * `git diff --color-moved` matches them line for line; a line that changed is in the phase's
 * moved-block map. The four steers are RETURNED, not registered: the mounting tier adds them to
 * its frame in the keep's order (after the companion steers; companionSteer's header records
 * why the order is law).
 */
import { Vector3 } from '@babylonjs/core';
import type { Wisp } from '../render/wisps';
import { poseFamily, poseNeedsSurface, type PoseKind } from '../render/pose';
import type { Station } from './SpotManager';
import {
  LAP_VARIANTS as BIND_LAP_VARIANTS,
  changeFor as bindChangeFor,
  isBind,
  rule as bindRule,
} from '../core/bindRules';
import type { ActResult, BodyState, ChatTurnPayload, HeldPair, PoseEngaged, RoomNpc, RoomPayload } from '../net/BackendAPI';
import type { BodyApi, BodyHost } from './bodyEngine';

/** A held body's place (steerBindShapes) this near its anchor is a STEP: the
 *  body is set in it and takes its posture at once. Further is a walk — one,
 *  left to finish (a standing embrace's ~0.8 m to the waist's 0.3 m is a step,
 *  and a walk of that size was restarted every pass and never arrived). */
export const BIND_STEP_M = 0.6;

/** Which acts turn heads, and how many. A whisper, a quiet word, a nod, a
 *  smile, a seat taken, a pocket picked or a thing planted turn none: a
 *  covert act that drew the room would be no longer covert. */
const LOOK_ROOM_VERBS = new Set(['slap', 'shove', 'push', 'punch', 'strike', 'kick']);
const LOOK_NEAR_VERBS = new Set([
  'kiss', 'embrace', 'hug', 'dance', 'kneel', 'toast', 'undress', 'give', 'arm_wrestle',
]);
export const lookStrength = (verb: string, violent = false): 'room' | 'near' | null =>
  violent || LOOK_ROOM_VERBS.has(verb) ? 'room' : LOOK_NEAR_VERBS.has(verb) ? 'near' : null;
/** The point two bodies share (a kiss, a bout): the midpoint of the pair. */
export const pairPoint = (a: Wisp | null | undefined, b: Wisp | null | undefined): Vector3 | null => {
  if (a && b) return Vector3.Center(a.anchor, b.anchor);
  return (a ?? b)?.anchor.clone() ?? null;
};

/** Every rig a bind shape can put a body in (render/pose.ts) — what a
 *  broken hold must take a body OUT of. `side` takes the embrace rig
 *  (onPoseBroken's RIGS covers it) and `spoon` the side_r / side_l rolls
 *  below, so neither adds a kind. */
export const BIND_RIGS = new Set<PoseKind>([
  'lap_host', 'lap_side', 'lap_face', 'lap_away', 'astride', 'seat_hands', 'seat_kiss',
  'beneath', 'prone', 'side_r', 'side_l', 'rest_hands',
  // bed-council (CLIP_CONTRACT 4): the seated embrace and the lying pair
  // rigs - a broken hold stands (or lays) a body out of them, and the
  // book's reconcile spares them (bookDisagrees, rev_bed R3).
  'seat_embrace', 'lie_embrace_r', 'lie_embrace_l', 'lie_kiss_r', 'lie_kiss_l',
  'spoon_back_r', 'spoon_back_l',
  'kneel_hold', 'kneel_waist', 'kneel_up', 'kneel_lap', 'all_fours', 'kneel_behind',
  'hold_behind', 'held_front', 'held_low', 'twirl',
]);
/** A plain held rig (kiss, embrace, dance, hand in hand) or a bind rig,
 *  ended: the body STANDS — unless it still holds a seat or a bed, in
 *  which case it goes back to that station's posture WITH its contact
 *  (who-moves audit 2026-10-12: a hug's release, or a broken hold, used
 *  to stand a seated body up out of its chair). A hold ended BY a sit or
 *  a lie (db/bind_gate: dance + sit ends it) keeps the seat it just took:
 *  a body in no rig is left alone. */
export const HELD_PLAIN_RIGS = new Set<PoseKind>(['embrace', 'kiss', 'dance', 'handhold']);

export function createPairEngine(host: BodyHost, body: BodyApi) {
    // Nothing below is CALLED while this factory runs: every function reaches `body` and
    // `host` only when the tier (or the body engine) calls it, after construction.
    /** Placement walks of the lord in flight (wheel poses, stagePlacement):
     *  the meter's posts carry `keep_place` while any is, so the server's
     *  "a walk clears a placement" does not count the very stride that
     *  stages it. Declared here because the meter's post reads it. */
    let placeWalks = 0;
    /** The bare floor under (x, z), on the storey he stands in - for a body that holds NO station.
     *  Never the body's last surfaceY or its anchor: after on_top / astride both sit ~27 cm above the
     *  boards, and a spoon or a stand-down from there left it floating (w3 review carbon-C21). On the
     *  keep's flat floor this is the very height the old anchor-less-1.05 read gave a body on it. */
    const floorUnder = (x: number, z: number): number =>
      host.floorY(x, z, host.roomOf(host.roster?.player_room ?? '')?.z_level ?? 0);
    // (Rising leaves the seat's FOOTPRINT: applyBody's opt-in `stepOff`,
    // stepOffInto, since bugs-1124 P1 — the step and the posture are one act.)

    // THE HOLD THIS TURN BEGAN (review of bug 20261115-001259, 2026-11-15):
    // core/parley calls onPoseEngaged BEFORE onPoseBroken on one turn, so a
    // turn that ends a hand-hold and begins an embrace would have the break
    // stand both bodies out of the embrace they had just taken. The engage
    // writes its verb and keys here; the break leaves those bodies (and
    // their new record) alone. Cleared on the next microtask: both hooks
    // run synchronously from one turn, so nothing later sees it.
    let freshHold: { verb: string; keys: Set<string> } | null = null;

    /** Held-pose churn (the pose epic): engage sets BOTH bodies' rigs at
     *  once — the roster refresh would do it anyway, but six seconds of
     *  two people standing through their own embrace reads as a bug.
     *  At the tier's scope since bed-council BA1 (moved out of the parley
     *  hooks; B3.4 changed only the bed and moved branches and the hold's
     *  record, recordHold), so the act lane and the walk-off apply it too. */
    const poseEngaged = (p: PoseEngaged): void => {
      // Said before any branch returns: a bed deed is a new hold too.
      const fresh = { verb: p.verb, keys: new Set(p.partners.map((c) => bindKey(c))) };
      freshHold = fresh;
      queueMicrotask(() => { if (freshHold === fresh) freshHold = null; });
      // A BED DEED (A2): the mover is laid in the exact free place the
      // server booked — claimed, walked to, and set lying with the
      // mattress's contact (body_truth's rest rule). The other already
      // lies there. No held rig: the rest posture IS the pose.
      if (p.beds && p.beds.length) {
        // bf1107 floor_lie_beside_dual_walk_collision: when the pair lie
        // on the FLOOR (no station), only one walks - the one who offered
        // (`approach_by`, the walker by the who-moves audit; `by` is the
        // settle's channel, not a cid), else the first partner.
        const floorPair = p.beds.filter((b) => !b.station_id).length >= 2;
        const floorMover = floorPair ? (p.approach_by ?? p.partners[0] ?? null) : null;
        for (const b of p.beds) {
          body.stageOnBed(b, p.partners.find((x) => bindKey(x) !== bindKey(b.cid)), floorMover);
        }
        // ...and the hold is said to the steers on frame one (bed-council
        // B3.4): this branch returned before any record was written, so the
        // pair's shape waited for the next roster read.
        recordHold(p);
        return;
      }
      if (p.bed) {
        body.stageOnBed(p.bed, p.partners.find((x) => bindKey(x) !== bindKey(p.bed!.cid)));
        recordHold(p);
        return;
      }
      // A PARTNER BROUGHT ALONG (db/bind_gate): she took the bed's other
      // place, the bench beside him — staged onto that exact station. One
      // the gate stood, knelt or laid on the FLOOR (no station) is applied
      // too, off the wood (bed-council B3.4: she stayed in her chair while
      // the words said she rose with him).
      for (const m of p.moved ?? []) {
        if (m.pose?.station_id) body.stageAtStation(m.cid, m.pose.station_id, m.pose.kind ?? 'seat');
        // The one who WALKS to the other (`approach_by`) rises with no step
        // off: steerHeldPoses' walk takes her off the wood (applyBody: never a
        // step-off at the head of a walk - Carbon diff review #2).
        else if (m.pose) {
          body.applyBody(bindKey(m.cid), m.pose,
            { local: true, stepOff: m.cid !== p.approach_by });
        }
      }
      recordHold(p);
      const kind = heldPoseKind(p.verb);
      const bodies = p.partners.map((cid) => (
        cid === host.roster?.player.id || cid === 'player'
          ? host.playerWisp
          : host.liveByCid.get(cid)?.wisp ?? null));
      const keys = p.partners.map((cid) => bindKey(cid));
      // A HUG IS TAKEN STANDING (bug inbox 10-29), unless the two already
      // sit side by side on one bench or bed: a seated body rises first
      // (db/handshake drops the same placements server-side).
      if (p.verb === 'hug' && keys.length >= 2) {
        const baseOf = (k: string): string | null =>
          host.spots.heldBy(k)?.id.replace(/:[a-c]$/, '') ?? null;
        const b0 = baseOf(keys[0]);
        if (!(b0 && b0 === baseOf(keys[1]))) {
          keys.forEach((k, i) => {
            const w = bodies[i];
            if (!w || !seatedOrLying(p.partners[i])) return;
            body.applyBody(k, null, { local: true });
          });
        }
      }
      // WHO MOVES (audit 2026-10-12): a PLAIN hold (no shape) between
      // bodies not yet together takes no rig and plays no emote now —
      // steerHeldPoses walks the one who offered (`approach_by`; the
      // offerer is partners[0]) to the other and does both on ARRIVAL.
      // The waiting body used to kiss thin air.
      // bf1107 A-POSE-1 ("Starting an embrace by sending the chips stand
      // behind and embrace at the same time causes our characters to still
      // face each other"): a hold that BEGINS shaped — the server read that
      // one already stood behind the other (handshake.settle) and sends
      // variant 'from_behind' with variant_by (the one held) and moved_by
      // (the one behind) — is that shape from its first frame. Say it to
      // the steers now, as the farApart branch below does for a plain one:
      // until the next roster read the holders carried no hold (or a stale
      // plain one), and steerHeldPoses turned the two face to face. The
      // shape itself is steerBindShapes' (shapeFor 'from_behind'); the
      // next read replaces this with the server's own word.
      // (The record itself is written by recordHold, above.)
      // A RIDER (a lap, astride) holds no furnishing of her own: the book
      // stands her on the floor with `on` set (P1b), so the mirror lets
      // her seat go now through the apply path — never the shape steer.
      for (const cid of p.partners) {
        const host = p.on?.[cid];
        if (host) body.bodyClaim(bindKey(cid), { on: host });
      }
      const plain = !!kind && !p.variant && !p.change;
      const farApart = plain && bodies.length >= 2 && !!bodies[0] && !!bodies[1]
        && heldApart(p.verb, keys[0], bodies[0], keys[1], bodies[1]);
      const pairKey = plain && keys.length >= 2 ? heldPairKey(p.verb, keys[0], keys[1]) : null;
      // A HUG IN BED (bed-council B2.8): two lying together roll into each
      // other's arms for the hug's beat and lie back as they were — the
      // standing Pair_Embrace over Rest_Loop raised both pairs of arms at the
      // ceiling.
      const lyingHug = p.lasting === false && bodies.length === 2 && !!bodies[0] && !!bodies[1]
        && bodies.every((w) => !!w && poseFamily(w.postureState.kind) === 'rest')
        && oneFurnishing(p.partners[0], p.partners[1]);
      if (lyingHug) {
        const was = bodies.map((w) => ({ kind: w!.postureState.kind, surfaceY: w!.postureState.surfaceY,
                                         faceYaw: w!.postureState.faceYaw }));
        bodies.forEach((w, i) => {
          const o = bodies[1 - i]!;
          const to = o.anchor.subtract(w!.anchor);
          to.y = 0;
          const yaw = was[i].faceYaw ?? bodyYaw(w!);
          const r = Vector3.Dot(to, pSide(yaw)) >= 0;
          w!.setPosture(r ? 'lie_embrace_r' : 'lie_embrace_l',
                        { surfaceY: was[i].surfaceY ?? undefined, faceYaw: was[i].faceYaw ?? undefined });
        });
        window.setTimeout(() => {
          bodies.forEach((w, i) => {
            if (!w || !w.postureState.kind.startsWith('lie_embrace')) return;
            w.setPosture(was[i].kind, { surfaceY: was[i].surfaceY ?? undefined, faceYaw: was[i].faceYaw ?? undefined });
          });
        }, 2600);
        return;
      }
      const runHeld = (): void => {
        p.partners.forEach((cid, i) => {
          const w = bodies[i];
          if (!w) return;
          // A shaped hold (db/bind_rules variant): its own kind, and never
          // one that sits or lies here — steerBindShapes sets those WITH
          // their contact (the bed-seats law).
          const k = p.variant
            ? heldKindFor({ verb: p.verb, partners: p.partners, variant: p.variant,
                            variant_by: p.variant_by, on: p.on?.[cid] ?? null,
                            nature: p.nature }, cid)
            : kind;
          // A body that sits or lies stays as it is (the other came to it).
          if (k && !poseNeedsSurface(k) && !(plain && seatedOrLying(cid))) {
            w.setPosture(k);
            if (plain && keys[i] === 'player') body.playerPosture = k;
          }
          if (!p.change) w.playEmote(p.verb === 'arm' ? 'arm' : p.verb);
        });
        // A kiss, an embrace, a dance: the nearest few look.
        const heldLook = p.change ? null : lookStrength(p.verb);
        if (heldLook) {
          const at = pairPoint(bodies[0], bodies[1]);
          if (at) host.drawLooks(at, heldLook, p.partners);
        }
        // NOT LASTING (a hug): it plays ONCE and releases itself — no
        // bind survives the turn, so nothing else would stand them up.
        if (p.lasting === false && kind) {
          window.setTimeout(() => {
            p.partners.forEach((_cid, i) => {
              const w = bodies[i];
              if (w && w.pose === kind) standDownHeld(keys[i], w);
            });
            if (body.playerPosture === kind) body.playerPosture = 'stand';
          }, 2600);
        }
      };
      if (plain && p.lasting !== false) {
        // The steer's: the lord may walk to his partner once, for this hold.
        if (pairKey) heldFresh.set(pairKey, performance.now());
        // (The roster will say so within a pulse; recordHold, above, has
        // said it to the steers and riseNpc's hold check now.)
        if (farApart) return;
        if (pairKey) heldEmoted.add(pairKey);   // played now: not again on arrival
      }
      if (plain && farApart) {
        // A hug: no lasting hold for the steer. The one who offered walks
        // to the other; the hug plays on arrival.
        const offerer = bindKey(p.approach_by ?? p.partners[0] ?? '');
        const wi = keys.indexOf(offerer);
        const walkerI = seatedOrLying(keys[0]) ? 1 : seatedOrLying(keys[1]) ? 0 : (wi < 0 ? 0 : wi);
        const otherI = walkerI === 0 ? 1 : 0;
        const ww = bodies[walkerI];
        const ow = bodies[otherI];
        if (ww && ow) {
          heldWalkTo(keys[walkerI], ww, ow, heldGapFor(p.verb, ww, ow), runHeld, keys[otherI]);
          return;
        }
      }
      runHeld();
    };
    /** THE HOLD'S RECORD, said at once (bed-council BA1, B3.4): every lasting
     *  engage writes each holder's pose_with as /api/room will send it
     *  (idle_engine.pose_of: the OTHER partners), overwriting a stale one -
     *  a hand-hold become a kiss kept the old record (and its shape) until
     *  the next roster read. A new shape records its anchor afresh. */
    const recordHold = (p: PoseEngaged): void => {
      if (p.lasting === false) return;
      for (const cid of p.partners) {
        const k = bindKey(cid);
        const holder = k === 'player' ? host.roster?.player : host.roster?.npcs.find((n) => n.id === cid);
        if (!holder) continue;
        const was = holder.pose_with;
        holder.pose_with = {
          verb: p.verb, partners: p.partners.filter((x) => bindKey(x) !== k),
          variant: p.variant ?? null, variant_by: p.variant_by ?? null,
          moved_by: p.moved_by ?? null, on: p.on?.[cid] ?? null,
          nature: p.nature ?? was?.nature ?? 'tender',
          approach_by: p.approach_by ?? was?.approach_by ?? (p.variant ? null : p.partners[0] ?? null),
        };
        if (p.variant) bindHeading.delete(k);
      }
      forgetStalePair();
    };
    /** The lord's `pair` (bindMark, the wheel's Let go / Shift, steerPlacements
     *  read it AHEAD of pose_with) is dropped when it is no longer his hold:
     *  those readers fall back to pose_with until the next roster read. */
    const forgetStalePair = (): void => {
      if (!host.roster) return;
      const pr = host.roster.player.pair;
      const pw = host.roster.player.pose_with;
      if (!pr) return;
      const me = host.roster.player.id;
      if (!pw || pw.verb !== pr.verb
          || pairMembers(me, pw).join('|') !== pairMembers(me, pr).join('|')) host.roster.player.pair = null;
    };
    /** A held pose broken (moved with poseEngaged, unchanged). */
    const poseBroken = (p: NonNullable<ChatTurnPayload['pose_broken']>): void => {
      // Only a body still in a HELD rig (or seated on someone, with no
      // station of its own) stands up: a hold ended BY a sit or a lie
      // (db/bind_gate: dance + sit ends it) keeps the seat it just took.
      // A body that still holds a seat or a bed goes back to it
      // (standDownHeld; who-moves audit 2026-10-12).
      // THE HOLD'S RECORD GOES WITH IT (bug 20261115-001259, "she is
      // stuck in a hold", 2026-11-15): the roster's pose_with outlived the
      // release until the next /api/room read, and steerHeldPoses /
      // steerBindShapes re-set the rig within 250 ms of the stand-down
      // below. The parley partner is then never re-postured by a roster
      // read (applyRoster leaves protectedIds alone), so she held the
      // embrace for good. Forget the pair here, before standing anyone.
      // A record is the broken hold's when one of its OTHER partners (not
      // the holder himself, who is in every record of his) was in the
      // break, and it is not the hold THIS turn began (freshHold, above).
      // The verb alone is not asked (diff review, 2026-11-15): a hold
      // shifted since the last /api/room read carries its old verb here,
      // and would have outlived its own break.
      // The lord's `pair` goes too: bindMark, the person wheel's Let go /
      // Shift and steerPlacements read it AHEAD of pose_with, so a hold
      // let go in the talk still offered "Let go" and barred the bed
      // until the next roster read.
      const broken = new Set(p.partners.map((c) => bindKey(c)));
      // A FADE's break is never shielded by a same-turn engage (Carbon
      // review 11-15): an offer accepted and faded in one turn engages
      // then breaks the same hold, and the hour has passed - the bodies
      // must come apart, not stay in the rig behind the fade.
      const fresh = p.why === 'faded' ? null : freshHold;
      const isFresh = (key: string, pw: HeldPair): boolean =>
        !!fresh && fresh.keys.has(key) && pw.verb === fresh.verb;
      const isBroken = (key: string, pw: HeldPair | null | undefined): pw is HeldPair =>
        !!pw && broken.has(key)
        && pw.partners.some((c) => bindKey(c) !== key && broken.has(bindKey(c)))
        && !isFresh(key, pw);
      if (host.roster) {
        if (isBroken('player', host.roster.player.pose_with)) host.roster.player.pose_with = null;
        if (isBroken('player', host.roster.player.pair)) host.roster.player.pair = null;
        for (const n of host.roster.npcs) {
          if (isBroken(bindKey(n.id), n.pose_with)) n.pose_with = null;
        }
      }
      for (const cid of p.partners) {
        const key = cid === host.roster?.player.id || cid === 'player' ? 'player' : cid;
        // A body this same turn put into a NEW hold keeps it: the engage
        // ran first and has already set its rig.
        if (fresh && fresh.keys.has(bindKey(cid))) continue;
        // Only a body whose record is the broken verb or none stands
        // down: one still in another hold (a second partner) keeps it.
        const rec = key === 'player'
          ? host.roster?.player.pose_with
          : host.roster?.npcs.find((n) => n.id === cid)?.pose_with;
        if (rec && rec.verb !== p.verb) continue;
        const w = key === 'player' ? host.playerWisp : host.liveByCid.get(cid)?.wisp ?? null;
        if (!w) continue;
        // THE SERVER SAYS WHERE EACH BODY GOES (body authority P2b:
        // pose_broken.bodies): back on a seat or a bed she still holds,
        // or standing on the floor — applied, never guessed. The lord's
        // own is skipped when he chose since his line went out (a click
        // on the floor) — never a fade's, which is itself his latest
        // choice (the fade banner rides no line). An older payload, or a
        // body the server could not read, falls back to the client's
        // guess (standDownHeld).
        const srv = p.bodies?.[cid];
        if (srv) {
          if (key === 'player' && p.why !== 'faded' && body.turnStaleForPlayer()) continue;
          body.applyBody(key, srv, { local: true });
          continue;
        }
        standDownHeld(key, w);
      }
    };

    // ——— ONE POST-TURN BODY STATE (bed-council BA1, db/pose_churn) ———
    //
    // A turn, a cut-in, a fade, an act and a walk-off all end here: the churn
    // in the order the server did it (an engage, then the let-go that ended
    // it, ends released), then every body it touched set to the book. The
    // two scalar slots each lane used to send overwrote each other (a
    // partner's bed move lost to her own shift) and ran engage-before-break
    // whatever the order (bug 20261202-165200: she sat on for 40 s).
    /** Churn blocks already applied, by the server's stamp: the SSE `act`
     *  event's bind and the done payload's churn are one block. Forgotten as
     *  each line goes out (onLineSent). */
    const churnApplied = new Set<number>();
    /** Does the book disagree with this body - its station, or its posture
     *  family? Never for a rider or a bind-rig shape (rev_bed R3: lap_*,
     *  astride, side_r, seat_kiss, prone... are the shape steer's; their book
     *  is a floor stand or the host's place), nor a place this client cannot
     *  draw. A plain held rig (embrace, kiss) is a standing family. */
    const bookDisagrees = (key: string, srv: RoomNpc['pose'] | null | undefined,
                           pw: HeldPair | null | undefined): boolean => {
      const w = body.bodyWisp(key);
      if (!w || !srv) return false;
      const k = w.postureState.kind;
      // A shaped rig is the pair's own staging only while the pair is live:
      // one left over after its hold ended is a body to heal (rev diff N1).
      if (srv.on || pw?.on || (pw && BIND_RIGS.has(k)) || k === 'ride') return false;
      const want = srv.station_id ?? null;
      const st = want ? host.spots.all.find((x) => x.id === want) : null;
      if (want && !st) return false;
      if (want !== (host.spots.heldBy(key)?.id ?? null)) return true;
      const wantKind = st ? body.stationGeometry(st, srv, 0).kind : (body.floorKindOf(srv) ?? 'stand');
      return poseFamily(k) !== poseFamily(wantKind);
    };
    /** THE BOOK'S WORD ON ONE BODY, applied only where it really disagrees
     *  (bed-council BA1, B3.2) - a talk's member and a held body too:
     *  protectedIds guards a member from the crowd and the idle drift, never
     *  from the server's posture. Never over a walk (her route, a departure,
     *  a tail, his own walk), a placement's steer, a courtesy rise, a pose
     *  request in flight or a read older than her last staging (`seq`). */
    const reconcileBook = (
      cid: string, srv: RoomNpc['pose'] | null | undefined, pw: HeldPair | null | undefined, seq?: number,
    ): boolean => {
      const key = bindKey(cid);
      const w = body.bodyWisp(key);
      if (!w || !srv || w.route?.length || host.departing.has(key) || host.courtesyHolding(key)) return false;
      if (body.poseHolds.has(key) || body.poseStale(key, seq)) return false;
      const npc = key === 'player' ? null : host.roster?.npcs.find((n) => n.id === cid);
      if (key === 'player' ? host.walkInFlight : !!(npc?.following_you || npc?.following_cid)) return false;
      if (livePlacementFor(key, srv)) return false;
      if (!bookDisagrees(key, srv, pw)) return false;
      console.debug(`[interior] book reconcile: ${key} -> ${srv.station_id ?? srv.kind ?? 'floor'}`);
      body.applyBody(key, srv, { seq, local: seq === undefined, stepOff: true });
      return true;
    };
    /** THE ONE APPLIER. `bodies` are written into the roster (pose and hold:
     *  the books' last word, newer than the last /api/room) and each body set
     *  to its book; the lord's own is skipped when he chose since his line
     *  went out - never a fade's (the fade is his latest choice). */
    const applyBodyState = (bs: BodyState): void => {
      for (const step of bs.churn ?? []) {
        const block = step.engaged ?? step.broken;
        if (!block) continue;
        if (block.churn != null) {
          if (churnApplied.has(block.churn)) continue;
          churnApplied.add(block.churn);
        }
        if (step.engaged) poseEngaged(step.engaged);
        else if (step.broken) {
          // In order, a break is never shielded by the engage before it
          // (freshHold is the scalar lanes' guess at an order they lacked).
          freshHold = null;
          poseBroken(step.broken);
        }
      }
      freshHold = null;
      const faded = (bs.churn ?? []).some((c) => c.broken?.why === 'faded');
      for (const [cid, b] of Object.entries(bs.bodies ?? {})) {
        const key = bindKey(cid);
        const holder = key === 'player' ? host.roster?.player : host.roster?.npcs.find((n) => n.id === cid);
        if (holder) {
          holder.pose_with = b.pose_with ?? null;
          if (b.pose) holder.pose = b.pose;
        }
        if (key === 'player') forgetStalePair();
        if (key === 'player' && !faded && body.turnStaleForPlayer()) continue;
        reconcileBook(cid, b.pose, b.pose_with);
      }
    };
    /** An act's bind outcome (act_engine.act_payload `bind`: /api/act and
     *  the talk's early `act` event): the hold it ended, then the one it
     *  made or re-shaped - the partner brought along at once (B3.3/B4.3). */
    const applyActBind = (bind: ActResult['bind']): void => {
      if (!bind) return;
      const churn: BodyState['churn'] = [];
      if (bind.pose_broken) churn.push({ broken: bind.pose_broken });
      if (bind.pose_engaged) churn.push({ engaged: bind.pose_engaged });
      if (churn.length) applyBodyState({ churn, bodies: {} });
    };
    const actBodyHook = (r: ActResult): void => { if (r.ok && !r.refused) applyActBind(r.bind); };

    // A held joint pose's verb → the PoseKind both bodies hold. `arm` gets
    // NO pose: it is the abreast walk (the follow lane) plus its entry
    // emote, not a standing rig.
    //
    // The BED binds (lie_beside, lie_with, be_intimate — deed channel A2)
    // get NO held kind either, on purpose: both bodies lie on their own
    // halves of the bed through the ordinary rest posture, which the pose
    // book binds with the mattress's contact. A held kind here would win
    // over the station and lay them on the FLOOR (a held pose carries no
    // surfaceY). onPoseEngaged stages the mover onto the exact slot.
    const heldPoseKind = (verb: string | null): PoseKind | null =>
      verb === 'hug' || verb === 'embrace' ? 'embrace'
      : verb === 'kiss' ? 'kiss'
      : verb === 'dance' ? 'dance'
      : verb === 'hold_hands' ? 'handhold'
      : null;

    // THE BIND SHAPES (db/bind_rules VARIANTS; the bind rigs, render/pose.ts).
    // A hold's `variant` says how its two bodies are held; this gives each
    // body its PLACE, its FACING and its RIG (the rig's arms are the read):
    //   lap_*      the one ON the lap (her `on` names the host) sits raised on
    //              his thighs: sideways across them (turned 90°, chest in),
    //              facing him (knees drawn up either side), or back against
    //              him facing his way. The host keeps his seat, arms about her.
    //   astride    upright on the lying partner's hips, facing the pillow; the
    //              one beneath keeps the bed place, arms up about her
    //   on_top / underneath   the upper body face down on the lower's bed
    //              place, raised by the lower's depth, a hand's breadth down
    //              the bed and to her own side; the lower's arms about her
    //   lying      each in its own bed place, rolled to face the other and
    //              drawn a little in, the upper arm over
    //   beside     each at its own place: hand in hand (seated or lying), or
    //              seated turned in and leaning (a kiss on a bench)
    //   kneel_before_seated  at the seated one's feet, facing her, hands on
    //              the lap; she reaches down to him
    //   kneel_before_standing / waist   kneeling close before the standing
    //              one — hands raised, or arms about the waist; the standing
    //              one's hands come down to them
    //   kneeling   both kneel face to face, holding
    //   kneeling_forward   the one bent forward on hands and knees (role 0)
    //              faces away; the other kneels ~0.35 m close behind, hands at
    //              the waist — whichever of them moved (moved_by) is the one
    //              walked to its spot against the other
    //   from_behind  the held one (role 0) faces away, hands over his; the
    //              holder ~0.3 m close behind, arms round — made either by the
    //              held one turning away or by the holder stepping behind
    //   side       standing side by side, ~0.45 m apart, an arm round the waist
    //              (the embrace rig); the mover takes the side nearer it
    //   spoon      lying on their sides facing one way, the behind one curled
    //              close behind the front one (role 0), on the lying surface
    //   spin       both in the dance's raised-hand turn; the spinner turns
    //              ONCE (the `spin` emote — never looped) as it begins
    // THE BED-SEATS LAW: every seat- or rest-family rig is set WITH its
    // contact (surfaceY + faceYaw) — a shape that cannot find the station it
    // stands on returns null and the body keeps its ordinary placement;
    // nothing is laid on the floor.
    const bindKey = (cid: string): string =>
      (cid === host.roster?.player.id || cid === 'player' ? 'player' : cid);
    /** THE ONE PAIR MEMBERSHIP (bed-council BA1, B2.1/B1.2): who holds this
     *  pair, the holder too, by real id, sorted - the same list (and the same
     *  setBound tag) from either body. /api/room's pose_with (pose_of) lists
     *  only the OTHER partner while a shaped engage listed both, so every
     *  `partners.length > 1` read a different number and the first roster
     *  read unbound the pair (the de-overlap shoved it 0.5 m apart). */
    const pairMembers = (cid: string, pw: HeldPair): string[] => {
      const real = (c: string): string => (bindKey(c) === 'player' ? (host.roster?.player.id ?? 'player') : c);
      return [...new Set([real(cid), ...pw.partners.map(real)])].sort();
    };
    const bindWisp = (cid: string): Wisp | null =>
      (bindKey(cid) === 'player' ? host.playerWisp : host.liveByCid.get(cid)?.wisp ?? null);
    /** The hold a body is in, as the roster reports it (its own half). */
    const bindPairOf = (cid: string): HeldPair | null | undefined =>
      (bindKey(cid) === 'player' ? host.roster?.player.pose_with
        : host.roster?.npcs.find((n) => n.id === cid)?.pose_with);

    // ——— THE PLACEMENTS (wheel poses, 2026-10-07) ———
    //
    // "Stand in front of / behind / beside them" — on the feet, or lying
    // together (one bed, or the bare floor). The SERVER holds the truth:
    // pose_book keeps place / place_to / place_lying on the body's record and
    // drops them wherever the body walks, claims a station, follows, is held,
    // or its target goes. The roster carries them, so do the lord's place
    // verdict and an NPC's `place` turn. This is only the STAGING: ONE
    // geometry (placementGoal) and ONE steer (steerPlacements) for the lord
    // and every soul, so a token, an act and a roster re-read all land the
    // same body in the same place — the tails' throttle idiom, never a
    // per-frame walkTo.
    //
    // Geometry (fwd(yaw) = (sin, 0, cos); side(yaw) = (cos, 0, -sin)):
    //   standing  front   0.75 m ahead of them, facing them
    //             behind  0.70 m behind them, facing them
    //             beside  0.60 m off their flank (the side nearer you), facing
    //                     the way THEY face
    //   lying     one bed: NO draw-in — slots are 0.6 m apart and the 0.5 m
    //             de-overlap push starts just inside that; the body keeps its
    //             slot and only changes its rest kind: behind rolls toward
    //             them, front rolls away, beside lies plain
    //             the floor: 0.6 m off their flank, the same rolls
    type PlaceDo = 'front' | 'behind' | 'beside';
    interface Placement { to: string; do: PlaceDo; lying: boolean }
    interface PlaceGoal {
      /** Where the body goes; null = it keeps the bed slot it lies in. */
      pos: Vector3 | null;
      kind: PoseKind;
      contact?: { surfaceY?: number; faceYaw?: number };
      /** A point to face once there (standing only). */
      faceTo: Vector3 | null;
    }
    /** What the lord's last placement token asked for (armPersonToken): the
     *  verdict that answers it names the verb and the target, not the `do`. */
    let lastPlaceArm: { to: string; do: PlaceDo } | null = null;
    const pFwd = (yaw: number): Vector3 => new Vector3(Math.sin(yaw), 0, Math.cos(yaw));
    const pSide = (yaw: number): Vector3 => new Vector3(Math.cos(yaw), 0, -Math.sin(yaw));
    /** The placement the lord WALKED OFF (`to|do`, moveToFloorPoint): until
     *  the server's next roster stops carrying it, a stale roster must not
     *  hand it back as new and walk him across the room to it again. */
    let playerWalkedOff: string | null = null;
    const placementOfPose = (p: RoomNpc['pose'] | undefined): Placement | null =>
      p && p.place && p.place_to ? { to: p.place_to, do: p.place, lying: p.place_lying === true } : null;
    /** Whoever carries this cid's pose in the roster (the lord's own half
     *  answers to his id and to 'player'). */
    const poseHolderOf = (cid: string): RoomPayload['player'] | RoomNpc | null =>
      bindKey(cid) === 'player'
        ? host.roster?.player ?? null
        : host.roster?.npcs.find((n) => n.id === cid) ?? null;
    /** A placement read off a pose, kept only while its target has a body on
     *  show here — a placement whose target is gone is nothing to stage. */
    const livePlacementFor = (cid: string, pose: RoomNpc['pose'] | undefined): Placement | null => {
      const pl = placementOfPose(pose);
      if (bindKey(cid) === 'player') {
        if (!pl) playerWalkedOff = null;
        else if (playerWalkedOff === `${pl.to}|${pl.do}`) return null;
      }
      if (!pl || bindKey(pl.to) === bindKey(cid)) return null;
      const t = bindWisp(pl.to);
      return t && t.core.isEnabled() ? pl : null;
    };
    const livePlacement = (cid: string): Placement | null =>
      livePlacementFor(cid, poseHolderOf(cid)?.pose);
    /** The way a body faces: a sitter's or sleeper's by its furnishing's
     *  contact (steady), a stander's by its root. */
    const bodyYaw = (w: Wisp): number => {
      const st = w.postureState;
      return poseFamily(st.kind) !== 'stand' && st.faceYaw !== null ? st.faceYaw : w.root.rotation.y;
    };
    /** Do these two lie in one place — the same bed (the station ids share
     *  the part before ':'), or both on the bare floor (no station)? */
    const lieMode = (aCid: string, bCid: string): 'bed' | 'floor' | null => {
      const sa = host.spots.heldBy(bindKey(aCid));
      const sb = host.spots.heldBy(bindKey(bCid));
      if (sa && sb) {
        return sa.kind === 'rest' && sb.kind === 'rest'
          && sa.id.split(':')[0] === sb.id.split(':')[0] ? 'bed' : null;
      }
      return !sa && !sb ? 'floor' : null;
    };
    /** Both bodies are laid down NOW and lie in one place (the wheel's
     *  "Lie …" labels, and what a lying placement may be asked of). */
    const lyingTogether = (aCid: string, bCid: string): boolean => {
      const a = bindWisp(aCid);
      const b = bindWisp(bCid);
      return !!a && !!b && poseFamily(a.postureState.kind) === 'rest'
        && poseFamily(b.postureState.kind) === 'rest' && lieMode(aCid, bCid) !== null;
    };
    /** The rest kind a lying body takes toward `toward` (flat, from it to
     *  them): behind turns it in to them (side_r / side_l — the same read as
     *  shapeFor's 'lying'), front turns it its back to them, beside is plain. */
    const rollKind = (doWhat: PlaceDo, toward: Vector3, yaw: number): PoseKind => {
      if (doWhat === 'beside' || toward.length() < 1e-3) return 'rest';
      const right = Vector3.Dot(toward, pSide(yaw)) >= 0;
      const turnedIn: PoseKind = right ? 'side_r' : 'side_l';
      const turnedOut: PoseKind = right ? 'side_l' : 'side_r';
      return doWhat === 'behind' ? turnedIn : turnedOut;
    };
    /** THE ONE GEOMETRY: where `actorCid` stands (or lies) and how, to be
     *  `doWhat` of `targetCid`. Standing spots are clamped to walkable floor
     *  with the same nav helper every staging uses. */
    const placementGoal = (
      actorCid: string, targetCid: string, doWhat: PlaceDo, lying: boolean,
      /** The target's heading as the placement was made (see placeYaw); its
       *  live one when absent. */
      yaw?: number,
      /** Where a body with no figure yet will come from (a soul just
       *  arriving): enough for a STANDING goal — a lying one needs the body. */
      from?: Vector3,
    ): PlaceGoal | null => {
      const a = bindWisp(actorCid);
      const t = bindWisp(targetCid);
      if (!t || (!a && !from)) return null;
      const here = a ? a.anchor : (from as Vector3);
      const ty = yaw ?? bodyYaw(t);
      const rel = here.subtract(t.anchor);
      rel.y = 0;
      const flank = Vector3.Dot(rel, pSide(ty)) >= 0 ? 1 : -1;   // the side nearer the actor
      if (!lying) {
        const base = doWhat === 'front' ? t.anchor.add(pFwd(ty).scale(0.75))
          : doWhat === 'behind' ? t.anchor.subtract(pFwd(ty).scale(0.7))
          : t.anchor.add(pSide(ty).scale(0.6 * flank));
        base.y = here.y;
        const pos = host.nav.nearestFree(base) ?? base;
        return { pos, kind: 'stand',
                 faceTo: doWhat === 'beside' ? pos.add(pFwd(ty)) : t.anchor.clone() };
      }
      if (!a) return null;
      const mode = lieMode(actorCid, targetCid);
      if (mode === 'bed') {
        // Its own slot, kept: only the way it lies changes.
        const st = host.spots.heldBy(bindKey(actorCid));
        if (!st) return null;
        const toward = t.anchor.subtract(a.anchor);
        toward.y = 0;
        return { pos: null, kind: rollKind(doWhat, toward, st.faceYaw),
                 contact: { surfaceY: st.surfaceY, faceYaw: st.faceYaw }, faceTo: null };
      }
      if (mode === 'floor') {
        // On the floor every lying place is 0.6 m off the target's FLANK, the
        // way rollKind turns it deciding front / behind (bed-council B2.5): a
        // lying body's pFwd is its head-to-feet axis, so the old standing
        // offsets laid "in front" 0.75 m past the target's feet.
        const c1 = t.anchor.add(pSide(ty).scale(0.6 * flank));
        const c2 = t.anchor.add(pSide(ty).scale(-0.6 * flank));
        const ok = (p: Vector3): boolean => {
          const f = host.nav.nearestFree(p, 0.3);
          return !!f && Math.hypot(f.x - p.x, f.z - p.z) < 0.05;
        };
        const pos = ok(c1) ? c1 : ok(c2) ? c2 : (host.nav.nearestFree(c1, 1.0) ?? c1);
        pos.y = a.anchor.y;
        const toward = t.anchor.subtract(pos);
        toward.y = 0;
        // Set down on the floor's own height (the anchor floats 1.05 above
        // it) — the bed-seats law: a rest is always set WITH its surface.
        return { pos, kind: rollKind(doWhat, toward, ty),
                 contact: { surfaceY: floorUnder(pos.x, pos.z), faceYaw: ty }, faceTo: null };
      }
      return null;
    };
    /** Write (or clear) a placement on the roster's own pose for `cid`, so
     *  the staging need not wait for the next read. The next read replaces it
     *  with the server's word. */
    const writePlacement = (cid: string, pl: Placement | null): void => {
      const holder = poseHolderOf(cid);
      if (!holder) return;
      // A HELD FIGURE NEVER RECEIVES A PLACEMENT: a held pair is steered only
      // by steerBindShapes (one steering owner per pair).
      if (pl && holder.pose_with) return;
      if (!holder.pose) {
        if (!pl) return;
        holder.pose = { station_id: null, asset_id: null, slot: null, kind: 'stand',
                        verb: null, furniture_name: null, source: 'act' };
      }
      holder.pose.place = pl ? pl.do : null;
      holder.pose.place_to = pl ? pl.to : null;
      holder.pose.place_lying = pl ? pl.lying : false;
    };

    interface BindShape {
      pos: Vector3 | null;
      kind: PoseKind;
      contact?: { surfaceY?: number; faceYaw?: number };
      faceTo?: Vector3 | null;
      // (No `offStation` since body authority P2b: a shape never releases a
      // place. A rider holds none on the book — `on`, applied at the engage
      // and on every read — and a body on top keeps its own bed half.)
    }
    /** The heading an ANCHORED body (the one that did not move) had when its
     *  shape began, and the mover's flank then: what the mover is placed
     *  against, so a glance never moves the goal (see shapeFor). */
    interface BindHeading {
      yaw: number;
      /** The heading the mover is placed along (the anchor's own when it
       *  already faces the mover, else the line to the mover). */
      lead: number;
      flank: 1 | -1;
      at: Vector3;
      sig: string;
    }
    const bindHeading = new Map<string, BindHeading>();
    /** A held pair as the server now reports it: `moved_by` is the body that
     *  moved (the contract of the intimate-poses server phase). */
    type HeldPairMoved = HeldPair & { moved_by?: string | null };
    /** A FLOOR-LYING BODY'S PLACE in a held pair (bed-council B2.5): the
     *  bare floor has no bed halves, so each body's own place (where it lay
     *  down, the pair's one heading) is recorded at the first look and kept
     *  until the hold ends — a shape read off the LIVE anchor would creep
     *  ("drawn a hand's breadth in" again every pass). */
    const floorPlace = new Map<string, { pos: Vector3; surfaceY: number; faceYaw: number }>();
    /** The verbs a variant-less hold between two bodies settled on ONE
     *  furnishing (or the floor) still shapes (legacy data, a reload). */
    const LEGACY_SHAPED = new Set(['kiss', 'embrace', 'hold_hands']);
    /** One furnishing (a station base), or both lying on the bare floor. */
    const oneFurnishing = (a: string, b: string): boolean => {
      const sa = host.spots.heldBy(bindKey(a));
      const sb = host.spots.heldBy(bindKey(b));
      if (sa && sb) return sa.id.split(':')[0] === sb.id.split(':')[0];
      return !sa && !sb && lieMode(a, b) === 'floor' && lyingTogether(a, b);
    };
    const shapeFor = (cid: string, pw: HeldPair | null | undefined): BindShape | null => {
      // A LEGACY hold (no variant: a hold begun before begin_pose shaped
      // seated and lying pairs, or one the server kept variant-less) between
      // two bodies both settled on ONE bed / bench (or the floor) takes the
      // shape its variant would: lying, or seated beside (bug inbox
      // 20261120-224858; bed-council B1.1). A kiss with one body standing
      // beside the bed is NOT: only both-settled, together, counts.
      const members = pw ? pairMembers(cid, pw) : [];
      const legacy = !!pw && !pw.variant && LEGACY_SHAPED.has(pw.verb) && members.length === 2
        && members.every((c) => seatedOrLying(c)) && oneFurnishing(members[0], members[1]);
      if (!pw || (!pw.variant && !legacy)) return null;
      const v = pw.variant ?? (pw.verb === 'hold_hands' ? 'beside' : 'lying');
      const other = pw.partners.find((c) => bindKey(c) !== bindKey(cid)) ?? null;
      if (!other) return null;
      const mine = pw.variant_by === cid;
      // WHO WALKS is moved_by (absent on old data: the role-0 body, as before;
      // with neither, the first partner, so both bodies read the same mover).
      const movedBy = (pw as HeldPairMoved).moved_by ?? pw.variant_by ?? pairMembers(cid, pw)[0] ?? null;
      const iMoved = movedBy === cid;
      const fwd = (yaw: number): Vector3 => new Vector3(Math.sin(yaw), 0, Math.cos(yaw));
      // A body's own +X in the world (Babylon is left-handed: RotationY
      // carries +X to (cos, 0, -sin)).
      const side = (yaw: number): Vector3 => new Vector3(Math.cos(yaw), 0, -Math.sin(yaw));
      const me = bindWisp(cid);
      const them = bindWisp(other);
      // Where a body HOLDING a station sits or lies. A bed's edge is its
      // `seat` — a host sat on the foot of a bed has his lap THERE, not at
      // the pillow.
      // The posture ASKED FOR (w.postureState), never the lagging w.pose
      // still blending out of the last (rev_bed R8).
      const placeOf = (c: string): { pos: Vector3; surfaceY: number; faceYaw: number;
                                     kind: 'seat' | 'rest' } | null => {
        const st = host.spots.heldBy(bindKey(c));
        const w = bindWisp(c);
        if (!st) {
          // On the bare floor, lying: its recorded place (floorPlace).
          if (!w || poseFamily(w.postureState.kind) !== 'rest') return null;
          const k = bindKey(c);
          let fp = floorPlace.get(k);
          if (!fp) {
            const mate = bindPairOf(c)?.partners.find((x) => bindKey(x) !== k);
            const mp0 = mate ? floorPlace.get(bindKey(mate)) : undefined;
            const yaw = mp0?.faceYaw ?? bodyYaw(w);
            const pos = w.anchor.clone();
            // First seen ON the other (on top, astride): her own place is
            // beside them, 0.6 m off their flank.
            if (mp0 && Math.hypot(pos.x - mp0.pos.x, pos.z - mp0.pos.z) < 0.45) {
              const rel = pos.subtract(mp0.pos);
              const s = Vector3.Dot(rel, pSide(yaw)) >= 0 ? 1 : -1;
              pos.copyFrom(mp0.pos.add(pSide(yaw).scale(0.6 * s)));
              pos.y = w.anchor.y;
            }
            fp = { pos, surfaceY: floorUnder(pos.x, pos.z), faceYaw: yaw };
            floorPlace.set(k, fp);
          }
          return { ...fp, kind: 'rest' };
        }
        if (st.kind === 'seat') return { pos: st.pos, surfaceY: st.surfaceY, faceYaw: st.faceYaw, kind: 'seat' };
        if (st.kind !== 'rest') return null;
        // Sat on its edge: the body sits - or is still on its feet walking up
        // to sit there, the BOOK saying sit (rev diff N1: read as lying, it was
        // given a lying shape on the mattress that nothing healed).
        const fam = w ? poseFamily(w.postureState.kind) : null;
        const bk = bindKey(c) === 'player' ? host.roster?.player.pose
          : host.roster?.npcs.find((n) => n.id === c)?.pose;
        const bookSits = !!bk && (bk.verb === 'sit' || bk.kind === 'seat');
        const edge = fam === 'seat' || (fam === 'stand' && bookSits) ? body.bedSeatOf(st) : undefined;
        if (edge) return { pos: edge.pos, surfaceY: edge.surfaceY, faceYaw: edge.faceYaw, kind: 'seat' };
        return { pos: st.pos, surfaceY: st.surfaceY, faceYaw: st.faceYaw, kind: 'rest' };
      };
      const own = (kind: PoseKind, turn = 0): BindShape | null => {
        const pl = placeOf(cid);
        return pl ? { pos: null, kind, contact: { surfaceY: pl.surfaceY, faceYaw: pl.faceYaw + turn } } : null;
      };
      // A lying body's depth, front to back (0.17 of its height: twice the
      // hip half-depth ghostFigure builds) — what a body on top lies ON.
      const depthOf = (w: Wisp | null): number => 0.17 * (w?.heightM || 1.7);
      // Is the partner sitting ON this body (a lap, astride)?
      const partnerOnMe = bindPairOf(other)?.on === cid;
      // THE BED-SEATS LAW FOR A KNEELER: a body holding a BED (a rest station)
      // is on its mattress, and kneels on it — the same station the lying
      // shapes read their surfaceY from. Without a surface a kneeling rig falls
      // back to the floor's height (wisps.ts) and sinks into the mattress.
      // A body on the floor (no claim, or a seat) keeps the floor: no contact.
      const bedTopOf = (c: string): number | null => {
        const st = host.spots.heldBy(bindKey(c));
        return st && st.kind === 'rest' ? st.surfaceY : null;
      };
      /** The contact a kneeling (or standing-over-a-kneeler) rig takes: the
       *  mattress when this body — or, `shared`, the one it kneels against,
       *  a hand's breadth away on the same bed — holds one; else undefined
       *  (the floor, as before). */
      const kneelContact = (shared: boolean, faceYaw?: number): BindShape['contact'] => {
        const top = bedTopOf(cid) ?? (shared ? bedTopOf(other) : null);
        if (top === null) return faceYaw === undefined ? undefined : { faceYaw };
        return faceYaw === undefined ? { surfaceY: top } : { surfaceY: top, faceYaw };
      };

      if (BIND_LAP_VARIANTS.has(v)) {
        if (!pw.on) return partnerOnMe ? own('lap_host') : null;
        const host = placeOf(pw.on);
        if (!host || host.kind !== 'seat') return null;
        const hy = host.faceYaw;
        const lift = host.surfaceY + 0.13;
        if (v === 'lap_sideways') {
          // Across his thighs, her legs out past his right knee; her hips a
          // little to his left so her weight is over his lap, not beside it.
          const pos = host.pos.add(fwd(hy).scale(0.24)).subtract(side(hy).scale(0.1));
          return { pos, kind: 'lap_side', contact: { surfaceY: lift, faceYaw: hy + Math.PI / 2 } };
        }
        if (v === 'lap_facing') {
          // Facing him, over his knees, her own knees drawn up by his hips.
          const pos = host.pos.add(fwd(hy).scale(0.42));
          return { pos, kind: 'lap_face', contact: { surfaceY: lift + 0.02, faceYaw: hy + Math.PI } };
        }
        // lap_away: back against his chest, facing his way.
        const pos = host.pos.add(fwd(hy).scale(0.3));
        return { pos, kind: 'lap_away', contact: { surfaceY: lift + 0.01, faceYaw: hy } };
      }
      if (v === 'astride') {
        if (!pw.on) return partnerOnMe ? own('beneath') : null;
        const low = placeOf(pw.on);
        if (!low || low.kind !== 'rest') return null;
        // A lying body's head lies to -Z of its yaw, its feet to +Z: astride
        // the hips, facing the pillow.
        const pos = low.pos.add(fwd(low.faceYaw).scale(0.04));
        return { pos, kind: 'astride',
                 contact: { surfaceY: low.surfaceY + depthOf(bindWisp(pw.on)) * 0.9,
                            faceYaw: low.faceYaw + Math.PI } };
      }
      if (v === 'on_top' || v === 'underneath') {
        const upper = (v === 'on_top') === mine;
        if (!upper) {
          // bf1107 A-POSE-2 ("This is meant to be lying under her"): the lower
          // body lies AT its own bed place (both keep the halves the book
          // gave them, a role swap included: P2b), and stands a hand's
          // breadth off it until drawn in.
          const pl = placeOf(cid);
          return pl ? { pos: pl.pos.clone(), kind: 'beneath',
                        contact: { surfaceY: pl.surfaceY, faceYaw: pl.faceYaw } } : null;
        }
        const low = placeOf(other);
        if (!low || low.kind !== 'rest') return null;
        // Toward the bed's middle (its other place), and a hand's breadth
        // down it: her head at the lower one's shoulder, never face over
        // face. Decided from the BED, not from where she stands: a side read
        // off her own anchor flipped once she had arrived.
        const lat = side(low.faceYaw);
        const lowSt = host.spots.heldBy(bindKey(other));
        const bedId = lowSt ? lowSt.id.split(':')[0] : null;
        const sib = bedId
          ? host.spots.all.find((x) => x.id !== lowSt?.id && x.kind === 'rest' && x.id.split(':')[0] === bedId)
          : undefined;
        const inward = sib ? Vector3.Dot(sib.pos.subtract(low.pos), lat) : 1;
        const pos = low.pos.add(fwd(low.faceYaw).scale(0.12)).add(lat.scale(inward >= 0 ? 0.1 : -0.1));
        // Face down with the head to -Z of its yaw, as every lying clip
        // (Rest_Prone_Loop, and POSES.prone's own roll on the ghost rig:
        // CLIP_CONTRACT 3): the LOWER body's own heading, head to the pillow.
        // (The old +PI turned the forward-pitched ghost rig round; with it
        // the 3D figure lay head to the foot.)
        // bf1107 A-POSE-2: ON the lower body, not half sunk into its chest —
        // the full depth less a little give (0.9, as astride lies on the
        // hips); 0.5 put the upper torso through the lower one. faceTo names
        // the same heading as the contact (a lying rig turns by its contact;
        // Wisp.face is a no-op for the rest family, so this only agrees).
        const proneYaw = low.faceYaw;
        return { pos, kind: 'prone',
                 contact: { surfaceY: low.surfaceY + depthOf(them) * 0.9,
                            faceYaw: proneYaw },
                 faceTo: pos.add(fwd(proneYaw)) };
      }
      if (v === 'lying' || v === 'beside') {
        const mp = placeOf(cid);
        if (!mp) return null;
        const op = placeOf(other);
        const toward = op ? op.pos.subtract(mp.pos) : null;
        if (toward) toward.y = 0;
        if (mp.kind === 'rest') {
          // Hand in hand abed is the hand-in-hand rest, whatever the shape
          // is called (beside, or lying: bed-council B2.6). Each at her OWN
          // place (a body drawn in, or off a body on top, comes back).
          if (pw.verb === 'hold_hands') {
            return { pos: mp.pos.clone(), kind: 'rest_hands', contact: { surfaceY: mp.surfaceY, faceYaw: mp.faceYaw } };
          }
          if (!toward || toward.length() < 1e-3) return own('rest_hands');
          // Rolled to face the other half of the bed, drawn a little in —
          // in the arms the hold's own verb says (CLIP_CONTRACT 5): a kiss
          // head in, an embrace (and an intimate lie beside) the upper arm
          // over; anything else rolled in, its arms its own.
          const r = Vector3.Dot(toward, side(mp.faceYaw)) >= 0;
          const hug = pw.verb === 'embrace'
            || (pw.verb === 'lie_beside' && (pw.nature === 'intimate' || pw.nature === 'coupling'));
          const kind: PoseKind = pw.verb === 'kiss' ? (r ? 'lie_kiss_r' : 'lie_kiss_l')
            : hug ? (r ? 'lie_embrace_r' : 'lie_embrace_l') : (r ? 'side_r' : 'side_l');
          const pos = mp.pos.add(toward.normalize().scale(0.12));
          return { pos, kind, contact: { surfaceY: mp.surfaceY, faceYaw: mp.faceYaw } };
        }
        // SEATED BESIDE (bed-council B1.4): side by side on ONE bench or bed
        // edge, each drawn in along it to the hold's own gap and turned well
        // in — a kiss (Pair_Kiss) and an embrace (Pair_Embrace) face to face
        // (~69 degrees each), hand in hand a little. Was 0.75 rad at full
        // slot spacing: the kiss leant into air 0.6 m apart. On two
        // furnishings (old data) each only turns where it sits.
        const hands = pw.verb === 'hold_hands';
        const kind: PoseKind = hands ? 'seat_hands' : pw.verb === 'kiss' ? 'seat_kiss' : 'seat_embrace';
        let turn = 0;
        let pos: Vector3 | null = null;
        if (toward && toward.length() > 1e-3) {
          const s = Vector3.Dot(toward, side(mp.faceYaw)) >= 0 ? 1 : -1;
          const shared = oneFurnishing(cid, other);
          turn = s * (hands ? 0.22 : shared ? 1.2 : 0.75);
          const gap = hands ? 0.52 : kind === 'seat_kiss' ? 0.42 : 0.4;
          const L = toward.length();
          if (shared && op?.kind === 'seat' && L > gap) {
            pos = mp.pos.add(toward.scale(Math.min(0.3, (L - gap) / 2) / L));
          } else if (shared) {
            pos = mp.pos.clone();
          }
        }
        return { pos, kind, contact: { surfaceY: mp.surfaceY, faceYaw: mp.faceYaw + turn } };
      }
      if (v === 'kneel_before_seated') {
        if (!mine) return own('lap_host');    // she keeps her seat; her hands come down to him
        const st = placeOf(other);
        if (!st) return null;
        // The kneeler's OWN bed only: the seated one's edge is the bed's, but
        // the knees at her feet are on the floor beside it unless he holds one.
        const raw = st.pos.add(fwd(st.faceYaw).scale(0.62));
        const pos = bedTopOf(cid) === null ? (host.nav.nearestFree(raw, 1.0) ?? raw) : raw;
        return { pos, kind: 'kneel_lap',
                 contact: kneelContact(false, st.faceYaw + Math.PI) };
      }
      if (!me || !them) return null;
      // d: from the other toward this body, flat.
      const d = me.anchor.subtract(them.anchor);
      d.y = 0;
      const L = d.length() || 1;
      d.scaleInPlace(1 / L);
      const near = (gap: number): Vector3 => {
        const p = them.anchor.add(d.scale(gap));
        p.y = me.anchor.y;
        return p;
      };
      // GEOMETRY BY ROLE, STEERING BY MOVER (the bind-shape staging, 2026-10-09).
      // `mine` (variant_by) is the body in ROLE 0 and says who is where; the
      // MOVER (moved_by) is the only body given a spot — the other is the
      // ANCHOR and keeps its place and heading. From the anchor's side that
      // is `pos: null` plus a re-face to its own recorded heading.
      // The anchor's heading and the mover's flank are RECORDED when the
      // shape begins (bindHeading): a soul who turns to look at whoever speaks
      // would otherwise swing a goal read off its live yaw round to the far
      // side and the mover would chase it for ever (the placeYaw lesson).
      const anchorCid = iMoved ? other : cid;
      const anchorW = iMoved ? them : me;
      const moverW = iMoved ? me : them;
      const heading = (): BindHeading => {
        const sig = `${v}|${movedBy}|${pairMembers(cid, pw).join('|')}`;
        const hk = bindKey(anchorCid);
        const old = bindHeading.get(hk);
        if (old && old.sig === sig
            && Math.hypot(anchorW.anchor.x - old.at.x, anchorW.anchor.z - old.at.z) <= 0.3) {
          return old;
        }
        const yaw = bodyYaw(anchorW);
        const line = moverW.anchor.subtract(anchorW.anchor);
        line.y = 0;
        const flank: 1 | -1 = Vector3.Dot(line, side(yaw)) >= 0 ? 1 : -1;
        // Where the mover is placed along: the anchor's heading when it
        // already faces the mover, else the line to the mover.
        const lead = line.length() < 1e-3 || Vector3.Dot(fwd(yaw), line.clone().normalize()) > 0.5
          ? yaw : Math.atan2(line.x, line.z);
        const rec: BindHeading = { yaw, lead, flank, at: anchorW.anchor.clone(), sig };
        bindHeading.set(hk, rec);
        return rec;
      };
      /** A standing spot kept on walkable floor, at the body's own height. */
      const onFloor = (p: Vector3): Vector3 => {
        const q = (host.nav.nearestFree(p) ?? p).clone();
        q.y = me.anchor.y;
        return q;
      };
      /** A kneeling spot: clamped to open floor when neither body is on a bed. */
      const kneelSpot = (p: Vector3): Vector3 => {
        if (bedTopOf(cid) === null && bedTopOf(other) === null) return onFloor(p);
        const q = p.clone();
        q.y = me.anchor.y;
        return q;
      };
      // SPOON — both lie on their sides facing ONE way, the behind one curled
      // close behind the front one (`mine` = the one in front). On a bed each
      // keeps its own slot and rolls to the same side; the mover is drawn in
      // to a hand's breadth of the other's slot. On the bare floor the mover
      // lies down beside the anchor on the side it was on. Never a lift, never
      // a sink: surfaceY is the bed's own, or the floor under the body.
      if (v === 'spoon') {
        const mp = placeOf(cid);
        const op = placeOf(other);
        const moverIsFront = iMoved ? mine : !mine;
        const GAP = 0.35;
        if (lieMode(cid, other) === 'bed') {
          if (!mp || !op || mp.kind !== 'rest' || op.kind !== 'rest') return null;
          const toward = op.pos.subtract(mp.pos);
          toward.y = 0;
          if (toward.length() < 1e-3) return own('rest_hands');
          // From behind toward front: the way both bodies face. The one in
          // FRONT (`mine`) lies on its side, its arms its own; the one BEHIND
          // takes the spoon's own rig, the upper arm over (CLIP_CONTRACT 1).
          const u = mine ? toward.scale(-1) : toward;
          const r = Vector3.Dot(u, side(mp.faceYaw)) >= 0;
          const kind: PoseKind = mine ? (r ? 'side_r' : 'side_l') : (r ? 'spoon_back_r' : 'spoon_back_l');
          // The ANCHOR lies at its own place (bed-council B2.4): a body last
          // drawn in (lying) or laid over the other (on_top) comes back to
          // it, or the two overlap and front and behind invert.
          let pos: Vector3 | null = iMoved ? null : mp.pos.clone();
          if (iMoved && toward.length() > GAP) {
            pos = op.pos.subtract(toward.scale(GAP / toward.length()));
          }
          return { pos, kind, contact: { surfaceY: mp.surfaceY, faceYaw: mp.faceYaw } };
        }
        if (lieMode(cid, other) === 'floor') {
          const rec = heading();
          const lateral = side(rec.yaw);
          // u: from the behind body toward the front one, along the lateral axis.
          const facingPlus = moverIsFront ? rec.flank > 0 : rec.flank < 0;
          const kind: PoseKind = mine ? (facingPlus ? 'side_r' : 'side_l')
            : (facingPlus ? 'spoon_back_r' : 'spoon_back_l');
          const pos = iMoved ? kneelSpot(them.anchor.add(lateral.scale(rec.flank * GAP))) : null;
          const surfaceY = floorUnder((pos ?? me.anchor).x, (pos ?? me.anchor).z);
          return { pos, kind, contact: { surfaceY, faceYaw: rec.yaw } };
        }
        return null;
      }
      switch (v) {
        case 'from_behind': {
          // Held by the one behind: the held one faces away, the holder close
          // behind (~0.3 m), both facing the held one's way. The roles are
          // fixed; who WALKS is the mover. A holder who stepped behind goes
          // to the held one's back (its heading kept); a held one who turned
          // away steps ~0.3 m in front of the holder and faces away from them.
          const rec = heading();
          if (!iMoved) {
            return { pos: null, kind: mine ? 'held_front' : 'hold_behind',
                     faceTo: me.anchor.add(fwd(rec.yaw)) };
          }
          if (!mine) {
            const pos = onFloor(them.anchor.subtract(fwd(rec.yaw).scale(0.3)));
            return { pos, kind: 'hold_behind', faceTo: pos.add(fwd(rec.yaw)) };
          }
          const pos = onFloor(them.anchor.add(fwd(rec.lead).scale(0.3)));
          return { pos, kind: 'held_front', faceTo: pos.add(fwd(rec.lead)) };
        }
        case 'side': {
          // Standing side by side, an arm round the waist (the embrace rig):
          // the mover ~0.45 m to the side of the other that is nearer it, on
          // the other's heading. The other keeps its place and heading.
          const rec = heading();
          if (!iMoved) {
            return { pos: null, kind: 'embrace', faceTo: me.anchor.add(fwd(rec.yaw)) };
          }
          const pos = onFloor(them.anchor.add(side(rec.yaw).scale(0.45 * rec.flank)));
          return { pos, kind: 'embrace', faceTo: pos.add(fwd(rec.yaw)) };
        }
        case 'waist':
        case 'kneel_before_standing':
          // The standing one takes the mattress only if SHE holds the bed (she
          // may be on the floor beside it while the kneeler is on it).
          return mine
            ? { pos: kneelSpot(near(v === 'waist' ? 0.3 : 0.5)), kind: v === 'waist' ? 'kneel_waist' : 'kneel_up',
                contact: kneelContact(true), faceTo: them.anchor }
            : { pos: null, kind: 'held_low', contact: kneelContact(false), faceTo: them.anchor };
        case 'kneeling':
          return mine
            ? { pos: kneelSpot(near(0.42)), kind: 'kneel_hold', contact: kneelContact(true), faceTo: them.anchor }
            : { pos: null, kind: 'kneel_hold', contact: kneelContact(true), faceTo: them.anchor };
        case 'kneeling_forward': {
          // `mine` is the one on all fours (all_fours); the other kneels ~0.35 m
          // behind them (kneel_behind), both facing the same way. Mover rule as
          // from_behind: the all-fours body that moved goes ahead of the
          // anchored kneeler; a partner who moved kneels behind the anchored
          // all-fours body (its heading kept). Bed heights: kneelContact.
          const rec = heading();
          const kind: PoseKind = mine ? 'all_fours' : 'kneel_behind';
          if (!iMoved) {
            return { pos: null, kind, contact: kneelContact(true),
                     faceTo: me.anchor.add(fwd(rec.yaw)) };
          }
          if (!mine) {
            const pos = kneelSpot(them.anchor.subtract(fwd(rec.yaw).scale(0.35)));
            return { pos, kind, contact: kneelContact(true), faceTo: pos.add(fwd(rec.yaw)) };
          }
          const pos = kneelSpot(them.anchor.add(fwd(rec.lead).scale(0.35)));
          return { pos, kind, contact: kneelContact(true), faceTo: pos.add(fwd(rec.lead)) };
        }
        case 'spin':
          return { pos: null, kind: 'twirl', faceTo: them.anchor };
        default:
          return null;
      }
    };
    /** The posture a held body takes, shape first; never one that sits or
     *  lies without the shape that carries its contact. */
    /** The arm's-length gap each plain hold keeps (steerHeldPoses). */
    // 2026-11-15 (bug 20261115-001259, the user: "they stand closer
    // together"): the embrace 0.55 -> 0.45, the kiss 0.45 -> 0.40, the dance
    // 0.70 -> 0.62. Anchor to anchor; the 3D people's torsos are ~0.25 m deep,
    // so 0.45 has the two chests near touching. Hand in hand is side by side
    // and keeps its 0.5.
    // bugs-1130 EMBRACE ("these holds are still too far apart"): the 0.45
    // above was a guess at torso depth - the chests still stood ~10 cm apart
    // and the arms reached at each other's fronts. An embrace (a hug) between
    // two 3D people now stands them by their OWN bodies (Person.front): the
    // two trunks' fronts summed over the shorter one's hips-to-shoulders
    // band, the widest place (a bust, a belly) touching. A ghost, or a person
    // not yet loaded, keeps the fixed gap. The kiss keeps its 0.40 (its
    // contact is the faces, already met there: bench shots, bugs-1130).
    const heldGapFor = (verb: string, a?: Wisp | null, b?: Wisp | null): number => {
      const flat = verb === 'kiss' ? 0.40 : verb === 'dance' ? 0.62 : verb === 'hold_hands' ? 0.62 : 0.45;
      const fa = a?.front;
      const fb = b?.front;
      if (heldPoseKind(verb) !== 'embrace' || !fa || !fb) return flat;
      const top = (f: Float32Array): number => { let i = f.length - 1; while (i > 0 && f[i] < 0) i--; return i; };
      const t = Math.min(top(fa), top(fb));
      let touch = -1;
      for (let i = Math.round(t * 0.5); i <= Math.round(t * 0.82); i++) {
        if (fa[i] >= 0 && fb[i] >= 0) touch = Math.max(touch, fa[i] + fb[i]);
      }
      if (touch <= 0) return flat;
      // The clothes give a little in a hug. Never nearer than the embrace's
      // own arms allow: Pair_Embrace (anim/p35.py p_embrace) places each hand
      // ~0.38 m before its chest and leans the trunk and head in, so two
      // slight bodies stood chest to chest (0.26 m on the bench) put the
      // hands out through each other's backs and the heads into each other.
      return Math.max(0.34, touch - 0.02);
    };
    /** WHO-MOVES AUDIT 2026-10-12. A body that SITS or LIES at a furnishing
     *  (or on the floor) is where it is: the other one comes to it, and a
     *  standing rig is never put on it. */
    const seatedOrLying = (cid: string): boolean => {
      const held = host.spots.heldBy(bindKey(cid));
      // ...and only while the body is AT that seat or bed (or walking to it):
      // a claim she was walked away from is no seat under her (bug inbox
      // 20261115-122026: the embrace was kept off Halla, standing by the
      // wall on a chair's stale claim, and only the lord closed in).
      if (held && (held.kind === 'seat' || held.kind === 'rest')) {
        const hw = bindWisp(cid);
        if (!hw || bodyAtStation(hw, held)) return true;
      }
      const f = poseFamily(bindWisp(cid)?.postureState.kind ?? 'stand');
      return f === 'seat' || f === 'rest';
    };
    /** WHERE ONE STANDS TO A BODY LYING ABED (G#23): the floor beside her
     *  half's sitting edge (seatSolo / seat, SpotManager.seatBeds: a clear
     *  long side, else her half's foot), else the floor nearest her body - in
     *  her own room. The place at a held gap round her fell inside the bed's
     *  dilated nav footprint every time, and the walker went into the
     *  mattress. Null when `key` does not lie at a bed she holds. */
    const bedsideOf = (key: string, w: Wisp): Vector3 | null => {
      if (poseFamily(w.postureState.kind) !== 'rest') return null;
      const st = host.spots.heldBy(bindKey(key));
      if (!st || st.kind !== 'rest' || !bodyAtStation(w, st)) return null;
      const room = host.nav.roomIdAt(w.anchor);
      const edge = st.seatSolo ?? st.seat;
      for (const p of [edge?.pos, w.anchor]) {
        if (!p) continue;
        const f = host.nav.nearestFree(new Vector3(p.x, w.anchor.y, p.z), 1.5);
        if (f && room !== null && host.nav.roomIdAt(f) === room) return new Vector3(f.x, w.anchor.y, f.z);
      }
      return null;
    };
    /** Are a plain hold's two bodies apart (the steer still walks one)? A
     *  standing body to one lying abed is together AT her bedside place
     *  (bedsideOf); otherwise within the hold's gap + 0.3. */
    const heldApart = (verb: string, ka: string, wa: Wisp, kb: string, wb: Wisp): boolean => {
      for (const [k, w, ok, ow] of [[kb, wb, ka, wa], [ka, wa, kb, wb]] as const) {
        if (seatedOrLying(ok)) continue;
        const side = bedsideOf(k, w);
        if (side) return Math.hypot(ow.anchor.x - side.x, ow.anchor.z - side.z) > 0.35;
      }
      return Vector3.Distance(wa.anchor, wb.anchor) > heldGapFor(verb, wa, wb) + 0.3;
    };
    /** Are a PLAIN hold's bodies together (within its gap + 0.3)? A pair
     *  not yet together has NOT taken its rig: the kiss, the embrace is
     *  taken on arrival (steerHeldPoses), never at two metres' range. A
     *  walking hold the abreast lock owns counts as together. */
    const plainHeldTogether = (cid: string, pw: HeldPair): boolean => {
      const w = bindWisp(cid);
      if (!w) return true;
      for (const pid of pw.partners) {
        if (bindKey(pid) === bindKey(cid)) continue;
        if (host.holdLockOwns(pid) || host.holdLockOwns(cid)) return true;
        const o = bindWisp(pid);
        if (!o) continue;
        if (heldApart(pw.verb, bindKey(cid), w, bindKey(pid), o)) return false;
      }
      return true;
    };
    const heldKindFor = (pw: HeldPair | null | undefined, cid: string): PoseKind | null => {
      if (!pw) return null;
      // A PLAIN hold's rig waits for the bodies to be together, and is never
      // put on a body that sits or lies (who-moves audit 2026-10-12): the
      // seated one stays seated and the other comes to it.
      if (!pw.variant) {
        // ...except a kiss, an embrace or hands held between two bodies both
        // settled on one furnishing: they take its shape (shapeFor's legacy
        // case; bug inbox 20261120-224858, bed-council B1.1).
        if (LEGACY_SHAPED.has(pw.verb)) {
          const ksh = shapeFor(cid, pw);
          if (ksh) return ksh.kind;
        }
        if (seatedOrLying(cid) || !plainHeldTogether(cid, pw)) return null;
        return heldPoseKind(pw.verb);
      }
      const sh = shapeFor(cid, pw);
      if (sh) return sh.kind;
      const mine = pw.variant_by === cid;
      switch (pw.variant) {
        case 'kneeling': return 'kneel_hold';
        case 'kneeling_forward': return mine ? 'all_fours' : 'kneel_behind';
        case 'waist': return mine ? 'kneel_waist' : 'held_low';
        case 'kneel_before_standing': return mine ? 'kneel_up' : 'held_low';
        case 'kneel_before_seated': return mine ? 'kneel_lap' : null;
        case 'from_behind': return mine ? 'held_front' : 'hold_behind';
        // Side by side, an arm round the waist: the EMBRACE rig (both arms
        // forward and in) — no new rig; onPoseBroken's RIGS stands it again.
        case 'side': return 'embrace';
        case 'spin': return 'twirl';
        default: return null;   // lap, astride, lying, beside, spoon: stations decide
      }
    };
    const standDownHeld = (key: string, w: Wisp): void => {
      let held = host.spots.heldBy(key);
      // A SEAT SHE IS NOT AT is let go, and she stands where she is (bug
      // inbox 20261115-123149: a hold ended by the wall restored the chair's
      // posture at her own spot - "sitting in the air"). If the book still
      // binds her there, the next roster read claims it again and walks her
      // to it (placeNpc), as for any soul whose place moved.
      if (held && (held.kind === 'seat' || held.kind === 'rest') && !bodyAtStation(w, held)) {
        host.spots.release(key);
        held = null;
      }
      const heldSeat = !!held && (held.kind === 'seat' || held.kind === 'rest');
      // The posture ASKED FOR, not the one still being eased out of
      // (2026-11-15): a rig set this frame, or a sit that ended the hold,
      // is what a stand-down must judge.
      const rig = w.postureState.kind;
      const plain = HELD_PLAIN_RIGS.has(rig);
      floorPlace.delete(key);
      if (!held && BIND_RIGS.has(rig) && poseFamily(rig) === 'rest') {
        // A pair rig on the BARE FLOOR (bed-council B2.5): she was lying
        // there and still is — plain on her back, on the same boards.
        const ps = w.postureState;
        w.setPosture('rest', { surfaceY: floorUnder(w.anchor.x, w.anchor.z), faceYaw: ps.faceYaw ?? undefined });
        if (key === 'player') body.playerPosture = 'rest';
      } else if (!held || (plain && !heldSeat)) {
        w.setPosture('stand');
        if (key === 'player') body.playerPosture = 'stand';
      } else if (BIND_RIGS.has(rig) || plain) {
        // A rig on her OWN furnishing (the lap's host, a bed's half, a
        // bench): back to that station's plain posture, WITH its contact; a
        // kneel or a standing hold simply stands.
        const sits = poseFamily(rig) === 'seat';
        const at = (held.kind === 'rest' && sits ? body.bedSeatOf(held) : undefined) ?? held;
        const back: PoseKind = held.kind === 'seat' || (held.kind === 'rest' && sits) ? 'seat'
          : held.kind === 'rest' ? 'rest' : 'stand';
        w.setPosture(back, { surfaceY: at.surfaceY, faceYaw: at.faceYaw });
        if (key === 'player') body.playerPosture = back;
      }
    };
    /** Is this body AT the station it holds — on its spot (or a bed's sitting
     *  edge), or walking there? A SpotManager claim outlives the walk that
     *  took the body off it (a tail steered to the lord's side, bug inbox
     *  20261115-121655), so a claim alone never says she sits. 0.6 m: a seat
     *  is drawn exactly on its spot; neighbouring chairs stand farther apart
     *  than the slack. */
    function bodyAtStation(w: Wisp, st: Station): boolean {
      const near = (a: Vector3, b: Vector3, tol: number): boolean =>
        Math.hypot(a.x - b.x, a.z - b.z) <= tol;
      const spotsOf = [st.pos, st.seat?.pos, st.seatSolo?.pos].filter((p): p is Vector3 => !!p);
      const end = w.route?.length ? w.route[w.route.length - 1] : null;
      return spotsOf.some((p) => near(w.anchor, p, 0.6) || (!!end && near(end, p, 0.3)));
    }
    /** A body turned AWAY (the `face` act) on its feet, outside any shaped
     *  hold, is drawn in on itself — the aloof rig; anything else as it is. */
    function awayKind(k: PoseKind, pose: { facing?: string | null } | null | undefined,
                      pw: HeldPair | null | undefined): PoseKind {
      return k === 'stand' && pose?.facing === 'away' && !pw?.variant ? 'aloof' : k;
    }
    /** THE BIND TABLE on the lord's own menus (core/bindRules, the server's
     *  mirror): a change it BLOCKS is disabled, one that ENDS the hold is
     *  tinted. `change` is a bindRules change (sit, lie, kneel, stand,
     *  use_station, face_away, ...). `stationId`: the furnishing a sit / lie /
     *  kneel goes onto — off the shared bed, a bed bind's change is a walk
     *  (bindRules.changeFor, G#37). A sit or kneel is measured against the
     *  partner's stance, as the server's bind_gate.plan does (PAIR_POSES). */
    const bindMark = (change: string | null, stationId?: string | null): { disabled?: boolean; warn?: boolean; hint?: string } => {
      const pw = (host.roster?.player.pair ?? host.roster?.player.pose_with) as HeldPair | null | undefined;
      if (!pw || !change || !isBind(pw.verb)) return {};
      if (stationId && (change === 'sit' || change === 'lie' || change === 'kneel')) {
        change = bindChangeFor(change, {
          targetId: stationId.split(':')[0], bedId: host.roster?.player.pose?.asset_id ?? null, bindVerb: pw.verb,
        }) ?? change;
      }
      const partner = pw.partners?.[0];
      const pp = partner && (change === 'sit' || change === 'kneel')
        ? host.roster?.npcs.find((n) => n.id === partner)?.posture ?? null : null;
      const eff = bindRule(pw.verb, change, { nature: pw.nature, variant: pw.variant, partnerPosture: pp }).effect;
      if (eff === 'blocked') return { disabled: true, hint: 'Not while you are held' };
      if (eff === 'ends') return { warn: true, hint: 'This ends the hold' };
      return {};
    };
    const bindChangeForLabel = (label: string): string | null => {
      if (label.startsWith('Sit')) return 'sit';
      if (label.startsWith('Lie beside')) return null;
      if (label.startsWith('Lie') || label.startsWith('Rest') || label.startsWith('Sleep')) return 'lie';
      if (label.startsWith('Kneel') || label.startsWith('Pray')) return 'kneel';
      if (label.startsWith('Stand') || label.startsWith('Rise')) return 'stand';
      if (label.startsWith('Warm') || label.startsWith('Gaze') || label.startsWith('Set to work')
          || label.startsWith('Write')) return 'use_station';
      return null;
    };
    /** HAND IN HAND'S LATCHED HEADING (bugs-1124 L1, by heldPairKey): the way
     *  a pair standing hand in hand faces, side by side. Set ONCE when the
     *  pair comes together (steerHeldPoses), re-set from holdYaw when the
     *  lord's walk with her ends, or from the pair's own travel when an NPC
     *  pair has moved. Never the camera's live position: the 2398780b stance
     *  turned both bodies to the lens every 250 ms, so an orbit swivelled
     *  them like billboards (user: "a little creepy"). `mx`/`mz` is the
     *  pair's midpoint when it was latched. */
    const handYaw = new Map<string, { yaw: number; mx: number; mz: number }>();
    // HELD JOINT POSES (the pose epic): hold each posed pair at arm's
    // reach, facing each other — the tails' throttle idiom, never a
    // per-frame walkTo. The POSTURE itself is set once, ON ARRIVAL (below);
    // this keeps the bodies together and turned in.
    //
    // WHO MOVES (audit 2026-10-12): THE ONE WHO OFFERED WALKS TO THE ONE WHO
    // ANSWERED (`approach_by`, from the server), and a body that SITS or LIES
    // is walked to, never made to rise: the standing one comes. The rig (and
    // the emote, once) is taken only when the bodies are together — the
    // waiting body used to kiss thin air while the other crossed the room.
    // No `approach_by` (an old save): the NPC walks to the lord, as ever.
    const heldPoseCmdAt = new Map<string, number>();
    /** The pairs whose arrival emote has played (cleared when the pair is gone). */
    const heldEmoted = new Set<string>();
    /** When the server last ENGAGED a plain pair (onPoseEngaged): only a hold
     *  begun in the last seconds may walk the LORD to his partner, once — a
     *  roster that merely finds a pair apart never moves his feet. */
    const heldFresh = new Map<string, number>();
    const heldLordWalked = new Set<string>();
    /** The walk this steer has in flight for each walking body (by bindKey):
     *  the point it walks to. Re-issuing walkTo every pass restarts the walk
     *  and its arrival (the bind shapes' bindWalk, commit 7e61420). */
    const heldWalks = new Map<string, { to: Vector3; w: Wisp }>();
    /** Held pairs (by heldPairKey) one of whom walked to the other: their
     *  arrival is news to the room, a couple held when you walked in is not. */
    const heldApproached = new Set<string>();
    const heldPairKey = (verb: string, ka: string, kb: string): string =>
      `${verb}|${[ka, kb].sort().join('|')}`;
    /** Walk `w` (the body keyed `key`) to arm's length from `other`, on its
     *  own side of it. One walk at a time: a walk already under way toward
     *  (near) the same point is left to arrive. The LORD getting up and
     *  crossing the room is approachNpc's idiom: rise, let go his seat, keep
     *  the camera on him, and bill the metres. */
    const heldWalkTo = (
      key: string, w: Wisp, other: Wisp, gap: number, onArrive?: () => void, otherKey?: string,
    ): void => {
      // TO ONE LYING ABED (G#23): her bedside place, never a point at the
      // hold's gap round her - every one of those is inside the bed.
      const side = otherKey ? bedsideOf(otherKey, other) : null;
      const dir = w.anchor.subtract(other.anchor);
      dir.y = 0;
      const L = dir.length() || 1;
      // 2026-11-15 (bugs 20261115-001259 / -001423, "the boots left behind"):
      // the place beside the partner was taken blind, so a hold beside the
      // map table stood the lord IN it - the table top hid his shins and his
      // boots showed under it as a pair left on the floor. The place is now
      // swung round the partner (0, +-35, +-70, +-105 degrees) to the first
      // one on open floor; none free keeps the old straight-line place.
      let stand = side ?? other.anchor.add(dir.scale(gap / L));
      // (11-15 diff review) nearestFree fails open outside every known room: a swung place is
      // taken only in the partner's own room, never through a wall or out of the house
      const partnerRoom = host.nav.roomIdAt(other.anchor);
      let found = !!side;
      for (const deg of side ? [] : [0, 35, -35, 70, -70, 105, -105, 140, -140, 180]) {
        const a = (deg * Math.PI) / 180;
        const c = Math.cos(a);
        const s = Math.sin(a);
        const dx = (dir.x * c - dir.z * s) / L;
        const dz = (dir.x * s + dir.z * c) / L;
        const p = new Vector3(other.anchor.x + dx * gap, other.anchor.y, other.anchor.z + dz * gap);
        const f = host.nav.nearestFree(p, 0.3);
        if (f && Math.hypot(f.x - p.x, f.z - p.z) < 1e-3
            && partnerRoom !== null && host.nav.roomIdAt(p) === partnerRoom) {
          stand = p;
          found = true;
          break;
        }
      }
      if (!found) {
        stand = host.nav.standNear?.(other.anchor, w.anchor, gap,
          { minDist: Math.max(0.45, gap * 0.75), maxDist: gap + 0.8, roomId: partnerRoom ?? undefined })
          ?? host.nav.nearestFree(stand, 1.5, { roomId: partnerRoom ?? undefined }) ?? stand;
      }
      stand.y = w.anchor.y;
      const flying = heldWalks.get(key);
      if (flying && flying.w === w && w.route && Vector3.Distance(flying.to, stand) <= 0.6) {
        return;
      }
      if (key === 'player') {
        // Only when he is down or holds a place (P3): a re-aim is no new
        // action on his body, and risePlayer lets the place go itself.
        if (poseFamily(body.playerPosture) !== 'stand' || host.spots.heldBy('player')) body.risePlayer();
        host.focusPlayer?.(stand);
      }
      const ent = { to: stand, w };
      // ...and walked round the furniture, not through it (2026-11-15).
      const via = host.nav.refine(w.anchor, [stand]).slice(0, -1);
      void w.walkTo(stand, { speed: host.walkSpeed(), waypoints: via }).then(() => {
        // Superseded by a later walk: that one owns the arrival.
        if (heldWalks.get(key) !== ent) return;
        heldWalks.delete(key);
        if (w.route) return;
        if (key === 'player') void host.walkMeter.finish();
        onArrive?.();
      });
      // After walkTo: its pre-emption of the walk before resolves THAT
      // promise, and its handler must find an entry that is not its own.
      heldWalks.set(key, ent);
    };
    const steerHeldPoses = (): void => {
      if (!host.playerWisp || !host.roster || host.spotlightMode) return;
      const now = performance.now();
      // HAND IN HAND stands SIDE BY SIDE: both bodies turn the same way
      // instead of facing each other - the pair's LATCHED heading (handYaw),
      // never the camera's live position (bugs-1124 L1). The camera is read
      // only to pick, at the moment a pair comes together, which of the two
      // side-by-side headings reads from where the player looks.
      const eye = host.cameraEye();
      const handHeading = (key: string, wa: Wisp, wb: Wisp): number => {
        const mx = (wa.anchor.x + wb.anchor.x) / 2;
        const mz = (wa.anchor.z + wb.anchor.z) / 2;
        const had = handYaw.get(key);
        const moved = had ? Math.hypot(mx - had.mx, mz - had.mz) : 0;
        if (had && moved < 0.8) return had.yaw;
        // Square to the line between them, on the side the reference points:
        // where the pair walked (moved), else where the two already faced
        // between them, else (they face each other) the camera, this once.
        const lx = wb.anchor.x - wa.anchor.x;
        const lz = wb.anchor.z - wa.anchor.z;
        let rx = Math.sin(wa.yaw) + Math.sin(wb.yaw);
        let rz = Math.cos(wa.yaw) + Math.cos(wb.yaw);
        if (had) {
          rx = mx - had.mx;
          rz = mz - had.mz;
        } else if (Math.hypot(rx, rz) < 0.5 && eye) {
          rx = eye.x - mx;
          rz = eye.z - mz;
        }
        const nx = -lz;
        const nz = lx;
        const yaw = nx * rx + nz * rz >= 0 ? Math.atan2(nx, nz) : Math.atan2(-nx, -nz);
        handYaw.set(key, { yaw, mx, mz });
        return yaw;
      };
      const seen = new Set<string>();
      const livePairs = new Set<string>();
      const steerPair = (
        ka: string, wa: Wisp, kb: string, wb: Wisp, verb: string,
        approachBy: string | null | undefined, npcPair: boolean,
      ): void => {
        const key = heldPairKey(verb, ka, kb);
        livePairs.add(key);
        if (now - (heldPoseCmdAt.get(key) ?? 0) < 250) return;
        heldPoseCmdAt.set(key, now);
        const gap = heldGapFor(verb, wa, wb);
        const kind = heldPoseKind(verb);
        const fixA = seatedOrLying(ka);
        const fixB = seatedOrLying(kb);
        // Two bodies already settled at furnishings: nobody walks, no rig
        // here - a kiss between two such bodies is faced by heldKindFor /
        // shapeFor (legacy kiss, bug inbox 20261120-224858), not this steer.
        if (fixA && fixB) return;
        const d = Vector3.Distance(wa.anchor, wb.anchor);
        // THE WALKER: the seated one stays; else the one who offered; else
        // (no approach_by) the NPC to the lord, or the second NPC to the first.
        let walkerKey: string | null;
        if (fixA) walkerKey = kb;
        else if (fixB) walkerKey = ka;
        else if (approachBy && bindKey(approachBy) === ka) walkerKey = ka;
        else if (approachBy && bindKey(approachBy) === kb) walkerKey = kb;
        else walkerKey = npcPair ? (ka < kb ? kb : ka) : (ka === 'player' ? kb : ka);
        // THE LORD'S FEET are walked by this steer ONCE, for a hold just
        // engaged (or the walk already in flight): never by a roster that
        // finds the pair apart, and never against a walk he chose himself.
        if (walkerKey === 'player') {
          const mine = !!heldWalks.get('player')?.w.route;
          const fresh = now - (heldFresh.get(key) ?? -Infinity) < 20_000
            && !heldLordWalked.has(key);
          if (!mine && !(fresh && !host.walkInFlight && !host.playerWisp?.route)) {
            walkerKey = (ka === 'player' ? fixB : fixA) ? null : (ka === 'player' ? kb : ka);
          }
        }
        // Hand in hand between two NPCs is a WALKING hold (they stroll
        // together): never a chase across the room.
        if (npcPair && verb === 'hold_hands') walkerKey = null;
        const otherKey = walkerKey === ka ? kb : ka;
        const walkW = walkerKey === ka ? wa : wb;
        const otherW = walkerKey === ka ? wb : wa;
        if (heldApart(verb, ka, wa, kb, wb)) {
          if (walkerKey === null) return;
          // Walking hand in hand, the abreast lock (steerHoldLock) has her at
          // his side, stride for stride; this chase would drag her behind.
          if (walkerKey !== 'player' && host.holdLockOwns(walkerKey)) return;
          if (walkerKey === 'player') heldLordWalked.add(key);
          heldApproached.add(key);
          // The waiting body turns to watch the other come (a seated one keeps
          // its furniture's facing).
          if (!seatedOrLying(otherKey) && !host.holdLockOwns(otherKey)) otherW.face(walkW.anchor);
          heldWalkTo(walkerKey, walkW, otherW, gap, undefined, otherKey);
          return;
        }
        // A body still mid-stride has not arrived: no rig, no emote yet.
        if ([ka, kb].some((k) => heldWalks.has(k) && !!bindWisp(k)?.route)) return;
        // Hand in hand keeps the abreast lock's say while it owns a body.
        if (host.holdLockOwns(ka) || host.holdLockOwns(kb)) return;
        // ...and two NPCs walking hand in hand are the walk's (companionSteer
        // steerNpcHands, R12) until he stands: no stance turned mid-stride.
        if (host.companions.npcHandWalking(ka) || host.companions.npcHandWalking(kb)) return;
        // THE LAST STEP IN (2026-11-15, the user: holds should "stand closer
        // together"): a pair that met within gap + 0.3 took its rig where it
        // stood, so a hold begun at talking distance stayed at talking
        // distance. The standing NPC of the two is drawn in a little each
        // pass (<= 6 cm / 250 ms) to the hold's gap; never the lord (his
        // feet are his own), never a seated body, never hand in hand.
        // ...nor to one lying abed: he stands at her bedside (bedsideOf), and
        // a step in from there only presses him along the bed's side.
        if ((verb === 'hold_hands' ? d > 0.001 && Math.abs(d - gap) > 0.04 : d > gap + 0.04)
            && !bedsideOf(ka, wa) && !bedsideOf(kb, wb)) {
          const sk = !fixB && kb !== 'player' && !host.courtesyHolding(kb) ? kb
            : !fixA && ka !== 'player' && !host.courtesyHolding(ka) ? ka : null;
          if (sk) {
            const sw = sk === ka ? wa : wb;
            const to = (sk === ka ? wb : wa).anchor.subtract(sw.anchor);
            to.y = 0;
            const L = to.length();
            // nav.slide: the step in/out never carries a body into furniture.
            if (L > 1e-3 && !sw.route) {
              const step = Math.sign(d - gap) * Math.min(0.06, Math.abs(d - gap));
              sw.setAnchor(host.nav.slide(sw.anchor, sw.anchor.add(to.scale(step / L))));
            }
          }
        }
        // ON ARRIVAL: the held rig on every body that stands (a seated one
        // keeps its seat), the emote ONCE, and each turned to the other.
        if (kind) {
          for (const [k, w] of [[ka, wa], [kb, wb]] as const) {
            if (seatedOrLying(k) || host.courtesyHolding(k)) continue;
            if (w.pose !== kind) {
              w.setPosture(kind);
              if (k === 'player') body.playerPosture = kind;
            }
          }
        }
        if (!heldEmoted.has(key)) {
          heldEmoted.add(key);
          wa.playEmote(verb);
          wb.playEmote(verb);
          // Heads turn only when the pair CAME together just now (one walked
          // to the other) — not for a couple already held when you walked in.
          const heldLook = lookStrength(verb);
          if (heldLook && heldApproached.delete(key)) {
            const at = pairPoint(wa, wb);
            if (at) host.drawLooks(at, heldLook, [ka, kb]);
          }
        }
        if (verb === 'hold_hands') {
          const yaw = handHeading(key, wa, wb);
          const ahead = (w: Wisp): Vector3 =>
            new Vector3(w.anchor.x + Math.sin(yaw) * 4, w.anchor.y, w.anchor.z + Math.cos(yaw) * 4);
          if (!fixA) wa.face(ahead(wa));
          if (!fixB) wb.face(ahead(wb));
        } else {
          if (!fixA) wa.face(wb.anchor);
          if (!fixB) wb.face(wa.anchor);
        }
      };
      const pw = host.roster.player.pose_with;
      if (pw && heldPoseKind(pw.verb) && !pw.variant) {
        for (const pid of pw.partners) {
          seen.add(pid);
          const e = host.liveByCid.get(pid);
          if (!e?.wisp || bindKey(pid) === 'player') continue;
          steerPair('player', host.playerWisp, pid, e.wisp, pw.verb, pw.approach_by, false);
        }
      }
      for (const n of host.roster.npcs) {
        if (seen.has(n.id)) continue;
        const p2 = n.pose_with;
        if (!p2 || !heldPoseKind(p2.verb) || p2.variant) continue;
        const e = host.liveByCid.get(n.id);
        if (!e?.wisp) continue;
        seen.add(n.id);
        for (const pid of p2.partners) {
          const o = host.liveByCid.get(pid);
          if (!o?.wisp || pid === n.id) continue;
          seen.add(pid);
          steerPair(n.id, e.wisp, pid, o.wisp, p2.verb, p2.approach_by, true);
        }
      }
      // A pair that is gone forgets its emote, its freshness and its walks.
      for (const k of [...heldEmoted]) if (!livePairs.has(k)) heldEmoted.delete(k);
      for (const k of [...heldLordWalked]) if (!livePairs.has(k)) heldLordWalked.delete(k);
      for (const k of [...heldApproached]) if (!livePairs.has(k)) heldApproached.delete(k);
      for (const k of [...handYaw.keys()]) if (!livePairs.has(k)) handYaw.delete(k);
      for (const [k, t] of [...heldFresh]) {
        if (!livePairs.has(k) && now - t > 20_000) heldFresh.delete(k);
      }
    };

    // THE BIND SHAPES, KEPT (see shapeFor): every held body with a shape is
    // walked to its place and set in its rig — a seat or a rest family rig
    // always WITH its contact. The tails' throttle idiom, never a per-frame
    // walkTo.
    const bindShapeCmdAt = new Map<string, number>();
    /** The spin each spinner has already turned (`variant|variant_by`): the
     *  turn plays ONCE as the spin begins, never on every pass. */
    const spunFor = new Map<string, string>();
    /** Bodies the roster last showed in a hold (by bindKey): the one whose
     *  pose_with goes is stood down by steerBindShapes (2026-11-15). */
    const heldInRoster = new Set<string>();
    /** Bodies this steer drew in as turned-away, to stand again after. */
    const aloofByBind = new Set<string>();
    /** The walk this steer has in flight for each held body (by bindKey): the
     *  place it walks to, the figure walking, and a token that tells a walk's
     *  arrival handler whether it is still the current one. */
    const bindWalk = new Map<string, { to: Vector3; w: Wisp; token: object }>();
    /** The bind rigs that kneel (or stand over a kneeler): they follow a
     *  bed's surface when it changes under them (steerBindShapes). */
    const KNEEL_BIND_KINDS = new Set<PoseKind>([
      'kneel_hold', 'kneel_waist', 'kneel_up', 'kneel_lap', 'all_fours', 'kneel_behind', 'held_low',
    ]);
    const steerBindShapes = (): void => {
      if (!host.playerWisp || !host.roster || host.spotlightMode) return;
      const now = performance.now();
      const souls: { cid: string; pw: HeldPair | null | undefined }[] = [
        { cid: host.roster.player.id, pw: host.roster.player.pose_with },
        ...host.roster.npcs.map((n) => ({ cid: n.id, pw: n.pose_with })),
      ];
      // ONE HOLD, NOT TWO CROWDING BODIES (Wisp.setBound): every lasting
      // hold's partners share a tag, so the de-overlap leaves them as close
      // as the hold puts them. Every frame, and cleared the frame it ends.
      for (const { cid, pw } of souls) {
        const w = bindWisp(cid);
        if (!w) continue;
        const members = pw ? pairMembers(cid, pw) : [];
        w.setBound(members.length > 1 ? members.join('|') : null);
      }
      // A HOLD THAT ENDED WITHOUT A pose_broken IN HAND (2026-11-15, bug
      // 20261115-001259): the idle engine's release, a hold the server
      // dropped while the turn's payload was lost, a stale roster read that
      // re-armed a pair just let go. The pair leaving the roster is the
      // truth: a body still in a held or bind rig stands down (standDownHeld
      // keeps a seat or a bed it holds). onPoseBroken does this at once on
      // the turn; this is the net for every other road out of a hold.
      for (const { cid, pw } of souls) {
        const key = bindKey(cid);
        if (pw) { heldInRoster.add(key); continue; }
        if (!heldInRoster.delete(key)) continue;
        const w = bindWisp(cid);
        if (!w) continue;
        const k = w.postureState.kind;
        if (HELD_PLAIN_RIGS.has(k) || BIND_RIGS.has(k)) standDownHeld(key, w);
      }
      // ...and THE ABREAST LOCK is one hold too (steerHoldLock): the lord and
      // every partner locked to his side share his tag, or the walkers'
      // avoidance bends HIS road away from the arm he is holding (half a
      // metre is well inside its reach) and the lock follows him sideways.
      const lockedNow = host.companions.lockedCids();
      if (lockedNow.length > 0) {
        const ppw = host.roster.player.pose_with;
        const pm = ppw ? pairMembers(host.roster.player.id, ppw) : [];
        const tag = pm.length > 1 ? pm.join('|') : 'hold-lock:player';
        host.playerWisp.setBound(tag);
        for (const cid of lockedNow) host.liveByCid.get(cid)?.wisp.setBound(tag);
      }
      // TURNED AWAY (the `face` act, db/bind_gate.face) outside any shape:
      // the body keeps its back to the one it turned from, drawn in.
      for (const n of [...host.roster.npcs, { id: host.roster.player.id, pose: host.roster.player.pose,
                                         pose_with: host.roster.player.pose_with }]) {
        const fp = n.pose;
        const key = bindKey(n.id);
        // A LYING BODY IS NEVER DRAWN IN (wheel poses): a placement that lies
        // `front` of someone turns its back to them (facing 'away'), and
        // standing a laid-down body into the aloof rig — or re-facing it
        // against its bed — is exactly what this branch must not do. Lying =
        // a rest-family kind, a lying placement, or the figure already down.
        const lyingBody = !!fp && (fp.place_lying === true || fp.kind === 'rest'
          || poseFamily(bindWisp(n.id)?.postureState.kind ?? 'stand') === 'rest');
        const away = !!fp && fp.facing === 'away' && !!fp.facing_to && !n.pose_with?.variant
          && !lyingBody;
        if (!away) {
          if (aloofByBind.delete(key)) {
            const w = bindWisp(n.id);
            if (w && w.pose === 'aloof') {
              w.setPosture('stand');
              if (key === 'player') body.playerPosture = 'stand';
            }
          }
          // TURNED TOWARD (the `face` act, 2026-10-08): follow the target soul
          // as they move about the room outside any shape, placement, or walk.
          const toward = !!fp && fp.facing === 'toward' && !!fp.facing_to
            && !lyingBody && !n.pose_with && !fp.place;
          if (toward) {
            const w = bindWisp(n.id);
            const toWisp = bindWisp(fp.facing_to as string);
            const walking = !!w?.route || (key === 'player' && host.walkInFlight);
            // Only an upright body follows: a seat, a station or a kneel
            // keeps the yaw its furniture gave it.
            const upright = !!w && w.postureState.kind === 'stand';
            if (w && toWisp && toWisp !== w && !walking && upright) {
              if (now - (bindShapeCmdAt.get(`face:${key}`) ?? 0) >= 400) {
                bindShapeCmdAt.set(`face:${key}`, now);
                w.face(toWisp.anchor);
              }
            }
          }
          continue;
        }
        if (now - (bindShapeCmdAt.get(`face:${key}`) ?? 0) < 400) continue;
        bindShapeCmdAt.set(`face:${key}`, now);
        const w = bindWisp(n.id);
        const from = bindWisp(fp.facing_to as string);
        if (!w || !from) continue;
        if (w.pose === 'stand') {
          w.setPosture('aloof');
          if (key === 'player') body.playerPosture = 'aloof';
        }
        if (w.pose === 'aloof') aloofByBind.add(key);
        const d = w.anchor.subtract(from.anchor);
        d.y = 0;
        if (d.length() < 1e-3) continue;
        w.face(w.anchor.add(d.normalize()));
      }
      for (const { cid, pw } of souls) {
        const key = bindKey(cid);
        if (!pw || pw.variant !== 'spin') spunFor.delete(key);
        if (!pw || !pw.variant) bindHeading.delete(key);
        if (!pw) floorPlace.delete(key);
        // A variant-less hold is steered only when shapeFor gives it a shape
        // (two settled on one furnishing: the legacy case, B1.1) — it was
        // skipped here, so the shape was taken once at the engage and never
        // kept (and never at all after a reload).
        if (!pw) continue;
        if (now - (bindShapeCmdAt.get(key) ?? 0) < 250) continue;
        const w = bindWisp(cid);
        // THE SHAPE IS GEOMETRY ONLY (body authority P2b; Argon P2.1): on_top /
        // underneath keep BOTH bed halves as the book holds them, a role swap
        // included (bind_gate leaves both booked), so the lower body always
        // has its place and the upper is only drawn over it. A lap or astride
        // rider holds none on the book (`on`), which the apply path mirrors.
        // This steer claims and releases nothing (the old bed hand-over and
        // the offStation release are gone with that).
        const sh = shapeFor(cid, pw);
        if (!w || !sh) continue;
        if (key === 'player' && host.walkInFlight) continue;
        bindShapeCmdAt.set(key, now);
        const far = sh.pos ? Vector3.Distance(w.anchor, sh.pos) : 0;
        // A WALK ALREADY UNDER WAY TOWARD THIS PLACE IS LEFT TO ARRIVE. This
        // steer runs every 250 ms and walkTo both resets the posture to stand
        // (wisps.ts) and replaces the walk in flight — so re-issuing it each
        // pass meant the arrival `.then` never fired and a shape needing a
        // half-step (a standing embrace's ~0.8 m to the waist's 0.3 m) never
        // took its posture. A walk toward a place that has since moved on
        // (the partner stepped away) is re-aimed; one that is no longer
        // walking is forgotten.
        const flying = bindWalk.get(key);
        if (flying && !(flying.w === w && w.route)) bindWalk.delete(key);
        if (sh.pos && flying && flying.w === w && w.route
            && Vector3.Distance(flying.to, sh.pos) <= BIND_STEP_M * 0.6) {
          continue;
        }
        // ON ONE BED (B4.4): a body already down on the mattress (or a rider
        // on a lying body) whose place in the shape is on that same bed
        // slides there in its new posture — astride from the far half was
        // 0.6013 m, a stand and a walk across the bed.
        const abed = host.spots.heldBy(key)?.kind === 'rest' || poseFamily(w.postureState.kind) === 'rest'
          || (!!pw.on && host.spots.heldBy(bindKey(pw.on))?.kind === 'rest');
        if (sh.pos && far > BIND_STEP_M && far <= 1.6 && !w.route?.length && abed
            && poseFamily(w.postureState.kind) !== 'stand'
            && (poseFamily(sh.kind) === 'rest' || poseFamily(sh.kind) === 'seat'
              || poseFamily(sh.kind) === 'kneel')) {
          if (body.glideTok.has(w)) continue;
          if (w.postureState.kind !== sh.kind) {
            w.setPosture(sh.kind, sh.contact);
            if (key === 'player') body.playerPosture = sh.kind;
          }
          void body.glideOnBed(w, sh.pos);
          continue;
        }
        // Another system's walk (her own route, a tail, a lord's click) is
        // never hijacked into a shape mid-stride: the shape waits for her to
        // arrive (rev diff N1; reconcileBook's "never over a walk").
        if (w.route?.length && !bindWalk.has(key)) continue;
        if (sh.pos && far > BIND_STEP_M) {
          const target = sh.pos.clone();
          target.y = w.anchor.y;
          const token = {};
          void w.walkTo(target).then(() => {
            // Superseded by a later walk of this steer: that one owns the
            // arrival. Walking again (some other system's walk took her over):
            // not arrived. Either way, no posture from here.
            if (bindWalk.get(key)?.token !== token) return;
            bindWalk.delete(key);
            if (w.route) return;
            // The shape AS IT STANDS NOW, not as it stood when she set off:
            // the hold may have shifted or ended during the walk.
            const cur = shapeFor(cid, key === 'player' ? host.roster?.player.pose_with
              : host.roster?.npcs.find((n) => n.id === cid)?.pose_with);
            if (!cur) return;
            w.setPosture(cur.kind, cur.contact);
            if (cur.faceTo) w.face(cur.faceTo);
          });
          // After walkTo: its pre-emption of the walk before resolves THAT
          // promise, and its handler must find a token that is not its own.
          bindWalk.set(key, { to: target, w, token });
          if (key === 'player') body.playerPosture = sh.kind;
          continue;
        }
        if (sh.pos && far > 0.02) {
          // A shuffle, not a walk: a body already at its place is drawn the
          // last hand's breadth in (a bed's two halves turning to each other)
          // without rising out of the posture to cross it. Up to BIND_STEP_M
          // it is also how a short correction is made — set in its place and
          // given its posture below, in this pass — rather than a walk.
          const target = sh.pos.clone();
          target.y = w.anchor.y;
          w.setAnchor(target);
        }
        // A kneeling rig already taken also follows its SURFACE: the bed a
        // kneeler holds can be claimed or let go after the rig was set, and a
        // kind that has not changed would leave it sunk in (or floating over)
        // the mattress. Limited to the kneel family — every other shape keeps
        // its once-per-kind set.
        const wantY = sh.contact?.surfaceY ?? null;
        const haveY = w.postureState.surfaceY;
        const surfaceMoved = KNEEL_BIND_KINDS.has(sh.kind)
          && (wantY === null || haveY === null
            ? wantY !== haveY
            : Math.abs(wantY - haveY) > 1e-3);
        // A seated or lying shape whose contact moved under the same kind
        // (B1.4/B4.4: a turn in toward the other, a talk's glance at the
        // lord — animateTurnMove — undone, a bed surface changed) is set
        // again; read off the posture ASKED FOR, not the lagging w.pose
        // (rev_bed R8).
        const ps = w.postureState;
        const fam = poseFamily(sh.kind);
        const contactMoved = (fam === 'seat' || fam === 'rest') && !!sh.contact
          && ((sh.contact.faceYaw !== undefined && ps.faceYaw !== null
               && Math.abs(Math.atan2(Math.sin(sh.contact.faceYaw - ps.faceYaw),
                                      Math.cos(sh.contact.faceYaw - ps.faceYaw))) > 0.02)
            || (sh.contact.surfaceY !== undefined && ps.surfaceY !== null
                && Math.abs(sh.contact.surfaceY - ps.surfaceY) > 1e-3));
        if (ps.kind !== sh.kind || surfaceMoved || contactMoved) {
          w.setPosture(sh.kind, sh.contact);
          if (key === 'player') body.playerPosture = sh.kind;
        }
        if (sh.faceTo) w.face(sh.faceTo);
        // THE SPIN turns once, as it begins (bind variant `spin`, its mover):
        // a one-shot emote that decays to rest — never looped.
        if (pw.variant === 'spin' && pw.variant_by === cid) {
          const sig = `spin|${pw.variant_by}`;
          if (spunFor.get(key) !== sig) {
            spunFor.set(key, sig);
            w.playEmote('spin');
          }
        }
      }
    };

    // ——— THE PLACEMENTS, STAGED (wheel poses) ———
    //
    // The lookups and the one geometry are declared above, beside bindWisp
    // (steerFollow and steerNpcTails read them long before this point); here is
    // the staging itself and the one steer.

    /** The placements already walked in, by body: `to|do|lying`. A NEW one
     *  is walked to from wherever the body is; one already seen is only
     *  KEPT, and only while the target is near (see stagePlacement). */
    const placeSeen = new Map<string, string>();
    /** The bodies this steer rolled onto a side (side_r / side_l), to lie
     *  plain again when the placement ends. */
    const placeRolled = new Set<string>();
    /** The target's heading when each placement was made (or when the target
     *  last MOVED). A talker turns to face whoever speaks to it — so a goal
     *  read off the target's LIVE yaw would swing "behind them" round to the
     *  far side each time they turned to look, and the placed body would
     *  chase it for ever. The target's place is what moves a goal, not its
     *  glance. */
    const placeYaw = new Map<string, { yaw: number; at: Vector3 }>();
    /** Where the lord was last walked to take his placement. */
    let playerPlaceGoal: Vector3 | null = null;
    let placeSteerAt = 0;
    const stagePlacement = (cid: string, immediate = false): void => {
      if (!host.playerWisp || !host.roster || host.spotlightMode) return;
      const key = bindKey(cid);
      const isPlayer = key === 'player';
      const holder = poseHolderOf(cid);
      const pl = livePlacement(cid);
      if (!holder || !pl) {
        placeSeen.delete(key);
        placeYaw.delete(key);
        if (isPlayer) playerPlaceGoal = null;
        // The placement is over: a body this steer rolled onto its side lies
        // plain again (a body in a held pair belongs to steerBindShapes).
        if (placeRolled.delete(key) && !holder?.pose_with) {
          const w0 = bindWisp(cid);
          if (w0 && (w0.postureState.kind === 'side_r' || w0.postureState.kind === 'side_l')) {
            const st0 = host.spots.heldBy(key);
            w0.setPosture('rest', { surfaceY: st0 ? st0.surfaceY : floorUnder(w0.anchor.x, w0.anchor.z),
                                    faceYaw: st0?.faceYaw });
            if (isPlayer) body.playerPosture = 'rest';
          }
        }
        return;
      }
      const w = bindWisp(cid);
      const t = bindWisp(pl.to);
      if (!w || !t || !w.core.isEnabled()) return;
      // WHO MAY BE STEERED. Walking is its own mover (either body); a tail
      // (steerNpcTails / steerFollow's walk) and a held pair are other
      // movers; the abreast lock places its partner every frame.
      if (w.route || t.route) return;
      if (holder.pose_with) return;
      if (isPlayer) {
        if (host.walkInFlight || host.roster.player.pair) return;
      } else {
        const n = holder as RoomNpc;
        if (n.following_you || n.following_cid) return;
        if (host.departing.has(key) || host.holdLockOwns(key)) return;
      }
      const sig = `${pl.to}|${pl.do}|${pl.lying ? 1 : 0}`;
      const fresh = placeSeen.get(key) !== sig;
      // A NEW placement walks all the way over; a placement already stood in
      // is kept only while its target is within a few strides — a body does
      // not chase one who has gone across the room.
      const initial = fresh || immediate;
      if (!initial
          && Math.hypot(w.anchor.x - t.anchor.x, w.anchor.z - t.anchor.z) > 3) return;
      let heading = placeYaw.get(key);
      if (!heading || fresh || Math.hypot(t.anchor.x - heading.at.x, t.anchor.z - heading.at.z) > 0.3) {
        heading = { yaw: bodyYaw(t), at: t.anchor.clone() };
      }
      const goal = placementGoal(cid, pl.to, pl.do, pl.lying, heading.yaw);
      if (!goal) return;
      // The lord who walked off by his own feet (the roster has not yet said
      // so — the server drops the placement when he moves) is not dragged
      // back; but while he still stands where he was put, he keeps to his
      // target when it moves.
      if (isPlayer && !initial && playerPlaceGoal && goal.pos
          && Math.hypot(w.anchor.x - playerPlaceGoal.x, w.anchor.z - playerPlaceGoal.z) > 0.45) return;
      placeSeen.set(key, sig);
      placeYaw.set(key, heading);
      // STANDING means on the feet: the server rose the body, so the figure
      // rises here too — locally, with no act posted (a stand posted now
      // would take the placement off the record).
      // THE PLACEMENT'S POSE (P3), through the apply path: no station.
      if (!pl.lying && poseFamily(w.postureState.kind) !== 'stand') {
        body.applyBody(key, { station_id: null, kind: 'stand', verb: 'stand' }, { local: true });
      }
      if (goal.pos && Math.hypot(w.anchor.x - goal.pos.x, w.anchor.z - goal.pos.z) > 0.3) {
        // Lying on the floor: get up, cross, lie down again — a lying body
        // does not slide along the boards. (The tracked posture stays 'rest':
        // the server still has him lying, and a reconcile must not lay him
        // back down mid-stride.)
        if (pl.lying && poseFamily(w.postureState.kind) === 'rest') w.setPosture('stand');
        if (isPlayer) {
          playerPlaceGoal = goal.pos.clone();
          placeWalks++;
          host.focusPlayer?.(goal.pos);
          void w.walkTo(goal.pos).then(() => {
            void host.walkMeter.finish().finally(() => { placeWalks--; });
          });
        } else {
          void w.amble(goal.pos, { waypoints: host.nav.refine(w.anchor, [goal.pos]).slice(0, -1) });
        }
        return;
      }
      if (isPlayer) playerPlaceGoal = goal.pos ? goal.pos.clone() : null;
      if (host.postureDiffers(w, goal.kind, goal.contact) && !host.courtesyHolding(key)) {
        w.setPosture(goal.kind, goal.contact);
      }
      if (goal.kind === 'side_r' || goal.kind === 'side_l') placeRolled.add(key);
      // The tracked posture is the BASE one (a roll is this steer's own
      // detail): the player's reconcile reads it against the server's.
      if (isPlayer) body.playerPosture = poseFamily(goal.kind) === 'rest' ? 'rest' : goal.kind;
      // BESIDE faces the target's HEADING, not a point: the goal's point is
      // one metre on from the goal spot, and a body stopped up to 0.3 m short
      // of it (the walk gate above) would turn up to ~17 degrees off the
      // heading. Re-aim from where the body actually is.
      if (goal.faceTo) {
        w.face(pl.do === 'beside' && !pl.lying ? w.anchor.add(pFwd(heading.yaw)) : goal.faceTo);
      }
    };
    const steerPlacements = (): void => {
      if (!host.playerWisp || !host.roster || host.spotlightMode) return;
      const now = performance.now();
      if (now - placeSteerAt < 250) return;
      placeSteerAt = now;
      stagePlacement(host.roster.player.id);
      for (const n of host.roster.npcs) {
        // (Cheap exit for the many with nothing to steer or to undo.)
        if (!n.pose?.place && !placeSeen.has(n.id) && !placeRolled.has(n.id)) continue;
        stagePlacement(n.id);
      }
    };

    // ——— A LYING BODY'S FACING IS A ROLL (playtest 2026-10-07) ———
    //
    // The `face` act turns a body toward / away from someone (pose.facing,
    // pose.facing_to). A body on its back or side has no yaw to turn — its
    // heading is its bed's (wisps.ts face() ignores a lying body, which used
    // to swing it perpendicular to the mattress). It ROLLS instead: the side
    // that brings its front to the target (side_r / side_l — rollKind's own
    // rule, 'behind' = turned in), the other side for 'away', plain rest once
    // the facing is cleared. The contact (surfaceY, faceYaw) is kept exactly:
    // only the rest kind changes. A lying PLACEMENT owns its roll
    // (stagePlacement) and a held pair its shape (steerBindShapes).
    const facingRolled = new Set<string>();
    let facingSteerAt = 0;
    const stageLyingFacing = (cid: string): void => {
      if (!host.playerWisp || !host.roster || host.spotlightMode) return;
      const key = bindKey(cid);
      const holder = poseHolderOf(cid);
      const w = bindWisp(cid);
      if (!holder || !w || !w.core.isEnabled()) {
        facingRolled.delete(key);
        return;
      }
      // Not ours: a placement, a held pair the shape steer draws, a body on
      // the move. A hold with NO shape (a plain lie beside: bed-council B2.7)
      // is ours - "turns away" left her on her back staring at the ceiling.
      if ((holder.pose_with && shapeFor(cid, holder.pose_with)) || livePlacement(cid)) {
        facingRolled.delete(key);
        return;
      }
      if (w.route || (key === 'player' && host.walkInFlight)) return;
      const st = w.postureState;
      const fp = holder.pose;
      const target = fp?.facing && fp.facing_to && bindKey(fp.facing_to) !== key
        ? bindWisp(fp.facing_to) : null;
      let want: PoseKind | null = null;
      if (fp?.facing && target && target.core.isEnabled() && poseFamily(st.kind) === 'rest') {
        const toward = target.anchor.subtract(w.anchor);
        toward.y = 0;
        if (toward.length() > 1e-3) {
          want = rollKind(fp.facing === 'toward' ? 'behind' : 'front', toward, bodyYaw(w));
        }
      }
      // The contact the body already lies on, kept exactly.
      const contact = { surfaceY: st.surfaceY ?? undefined, faceYaw: st.faceYaw ?? undefined };
      if (want) {
        // Only a plain-rest body, or one this steer already rolled: another
        // rig (rest_hands, beneath...) is somebody else's shape.
        if (st.kind === 'rest' || facingRolled.has(key)) {
          if (st.kind !== want) w.setPosture(want, contact);
          facingRolled.add(key);
        }
      } else if (facingRolled.delete(key)) {
        if (st.kind === 'side_r' || st.kind === 'side_l') w.setPosture('rest', contact);
      }
    };
    const steerLyingFacing = (): void => {
      if (!host.playerWisp || !host.roster || host.spotlightMode) return;
      const now = performance.now();
      if (now - facingSteerAt < 250) return;
      facingSteerAt = now;
      stageLyingFacing(host.roster.player.id);
      for (const n of host.roster.npcs) {
        // (Cheap exit for the many with nothing to roll or to undo.)
        if (!n.pose?.facing && !facingRolled.has(n.id)) continue;
        stageLyingFacing(n.id);
      }
    };

    /** An NPC's `place` act took this turn: write it onto their pose and
     *  stage it at once — after the rest of the turn's staging (a rise, a
     *  settle) has run, so nothing of it lands on top of the walk. */
    const applyTurnPlace = (
      p: NonNullable<NonNullable<ChatTurnPayload['turn']>['place']>,
    ): void => {
      writePlacement(p.cid, { to: p.to, do: p.do, lying: p.place_lying === true });
      window.setTimeout(() => stagePlacement(p.cid, true), 0);
    };
    /** The lord's own place token was done (its verdict): write the placement
     *  the armed token asked for and stage it at once. */
    const applyPlayerPlace = (targetCid: string | null): void => {
      const arm = lastPlaceArm;
      if (!host.roster || !arm || !targetCid || bindKey(arm.to) !== bindKey(targetCid)) return;
      lastPlaceArm = null;
      playerWalkedOff = null;
      writePlacement('player', { to: targetCid, do: arm.do, lying: lyingTogether('player', targetCid) });
      stagePlacement('player', true);
    };

    return {
      poseEngaged, poseBroken, bookDisagrees, reconcileBook, applyBodyState, applyActBind, actBodyHook,
      heldPoseKind, heldGapFor, bindKey, bindWisp, pSide, bodyYaw, poseHolderOf, livePlacementFor, livePlacement,
      lyingTogether, placementGoal, shapeFor, seatedOrLying, heldKindFor, bodyAtStation, awayKind, bedsideOf,
      bindMark, bindChangeForLabel, churnApplied, handYaw, heldPairKey, applyTurnPlace, applyPlayerPlace,
      steerHeldPoses, steerBindShapes, steerPlacements, steerLyingFacing,
      /** The lord's placement walks in flight (the keep's walk meter posts `keep_place`). */
      placeWalks: (): number => placeWalks,
      /** ONE owner (moveToFloorPoint sets it, applyPlayerPlace resets it). */
      get playerWalkedOff(): string | null { return playerWalkedOff; },
      set playerWalkedOff(v: string | null) { playerWalkedOff = v; },
      /** The lord's armed placement token (the tier's armPersonToken writes it). */
      get lastPlaceArm(): typeof lastPlaceArm { return lastPlaceArm; },
      set lastPlaceArm(v: typeof lastPlaceArm) { lastPlaceArm = v; },
    };
}

export type PairEngine = ReturnType<typeof createPairEngine>;
