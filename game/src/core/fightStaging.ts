/**
 * THE FIGHT ON THE BODIES, ONE SYSTEM (on-foot wave 2, P2.2b; PLAN_ON_FOOT: ONE system). The
 * keep's fight staging - each exchange's lines on the fighters, the downed held down, drawn
 * steel, squaring up, the fight's end, the talk after it, the fight route callers and the wake
 * into a night ambush - moved out of InteriorTier VERBATIM so the street plays the same fight
 * (S3.1, S3.6). The module owns the fight's body state (`fightDown`, `bladed`, `fightCids`) and
 * exports getters: the body engine's host and the tiers read them here, never a copy.
 *
 * THE ADAPTER (FightHost) is read when called, never when made (the companionSteer rule).
 * Heights come through it (R-W2 #4): the downed lie on `host.floorY` and the lord squares up at
 * `host.floorY + host.anchorOffset` - on a flat keep floor exactly the old numbers, on a sloped
 * street on the ground.
 *
 * The moved bodies keep their InteriorTier indentation (four spaces inside the factory) so
 * `git diff --color-moved` matches them line for line; a line that changed is in the phase's
 * moved-block map. The `sovereign:fight-view` listener is added here and removed by dispose().
 */
import { Color3, Vector3 } from '@babylonjs/core';
import type { Wisp } from '../render/wisps';
import type { PoseKind } from '../render/pose';
import type { BladeKind } from '../render/performance';
import { fightRefusal, type FightView } from '../ui/FightStrip';
import { pairPoint } from '../sim/pairEngine';
import { closeActiveParley, openerInActiveParley } from './parley';
import { switchSeq, type TierContext } from './SceneManager';
import type { FightLine, FightMove, FightResult, FightState } from '../net/BackendAPI';

/** What the fight reads of the tier that mounts it. */
export interface FightHost {
  readonly api: TierContext['api'];
  readonly ui: TierContext['ui'];
  /** The lord's id (null before the place has read him). */
  playerId(): string | null;
  playerBody(): Wisp | null;
  /** A soul's drawn body here (null: not drawn - a far figure, another room). */
  body(cid: string): Wisp | null;
  /** The name the place shows for her (an unmet soul by station), else null. */
  nameOf(cid: string): string | null;
  /** The body engine's rises and the lord's posture as drawn. */
  readonly engine: {
    risePlayer(o?: { stepOff?: boolean }): void;
    riseNpc(cid: string, o?: { stepOff?: boolean }): void;
    readonly playerPosture: PoseKind;
  };
  /** Optional furniture-aware stand point when squaring up against a foe. */
  standNear?(target: Vector3, from: Vector3, gap: number): Vector3;
  /** The furniture ledger (only `heldBy('player')` is asked). */
  readonly spots: { heldBy(key: string): unknown };
  /** The ground under the fight at (x, z): keep markY on the lord's storey (G#5), street groundAt. */
  floorY(x: number, z: number): number;
  /** How far above its ground a standing body's anchor is parked (keep: the lord 1.1, a soul
   *  1.05; street: the lord 1.2, a soul 1.1). */
  anchorOffset(cid: string): number;
  /** The nearest few look up (the keep's drawLooks). */
  drawLooks(at: Vector3, strength: 'room' | 'near', exclude?: readonly (string | null | undefined)[]): void;
  /** Read the place again (keep: refreshRoster('keep'); street: the /life read). */
  refresh(): Promise<unknown>;
  /** Open the talk the server already opened (/api/fight/after-talk): no second hail. */
  openTalk(npc: { id: string; name: string }): Promise<unknown> | void;
  /** The lord's walk token now, and whether a token is still the current one. */
  walkEpoch(): number;
  walkIsCurrent(token: number): boolean;
  /** The tier is gone (its scene disposed). */
  disposed(): boolean;
  /** THE SADDLE (on-foot P2.5, the road's mounted column): riders never dismount - no steel is
   *  drawn and nobody squares up; the blows play as emotes in the saddle. Absent: on foot. */
  saddled?(): boolean;
}

/** THE FIGHT IS STILL SETTLING (on-foot w2+3 review, carbon C04): the strip's `live` turns false
 *  the moment the last exchange lands, but its blows are still being played on the bodies and the
 *  talk after the fight is still to come (played + 700 + AFTER_TALK_BEAT_MS). A hand-over that
 *  waits for a fight's end (RoadEvents' toll prompt, RoadTier's interrupt) waits for this too, or
 *  it cuts away mid-blow and the talk after the fight never opens. One entry per staging whose
 *  ended fight has not yet settled; dispose takes its own. */
const settling = new Set<object>();
export const fightSettling = (): boolean => settling.size > 0;

/** The strip opened on a night ambush's own fight state (the tier's wake, or with no tier to
 *  stage it - the road, the map - forcedRest's): a state already ended is applied too. */
export const openAmbushStrip = (ui: TierContext['ui'], fight: FightState): void => {
      const me = Object.values(fight.fighters).find((f) => f.is_player);
      ui.fight.apply({
        ok: true,
        state: fight,
        lines: [],
        ended: !!fight.ended,
        player_died: !!(fight.ended && me?.dead),
      });
      void ui.hud.refresh();
};

export function createFightStaging(host: FightHost) {
    // GONE (on-foot w2+3 review, neon C10): a timer or a reply that outlives the tier's dispose
    // (a switch mid-fight, or inside the last blow's played + 700) touches no body of the dead
    // scene and re-reads nothing; the strip (app-wide) is still told. `later` is every staging
    // timer, cleared by dispose.
    let gone = false;
    const timers = new Set<number>();
    const isGone = (): boolean => gone || host.disposed();
    const later = (fn: () => void, ms: number): void => {
      const t = window.setTimeout(() => {
        timers.delete(t);
        if (!isGone()) fn();
      }, ms);
      timers.add(t);
    };
    /** This staging's ended fights still settling (fightSettling; dispose takes them). */
    const mySettles = new Set<object>();
    // THE FIGHT ON THE BODIES (Epic B): fighters the fight holds down
    // (kneeling, or lying senseless or dead) — a roster refresh mid-fight
    // must not stand them back up — and the fighters carrying drawn steel.
    const fightDown = new Map<string, PoseKind>();
    /** Fighters knocked senseless (out && !dead) who remain supine past fight end (OI-2134). */
    const senselessDown = new Set<string>();
    const SENSELESS_RECOVER_MS = 45_000;
    const DEAD_GREY = Color3.FromHexString('#8A8478');
    let bladed = new Set<string>();
    // Everyone in the lord's live fight (empty when none).
    let fightCids = new Set<string>();
    /**
     * WOKEN TO STEEL (Epic C, C2). A plot's armed night ambush stops the
     * night at the minute they came (/api/end-scene `woken_by_ambush`), and
     * he wakes INTO the fight — never killed asleep, and never to a sunny
     * "You wake at dawn": the clock the reply carries is the dark hour he was
     * woken at, and the screen goes straight to the fight strip.
     *
     * The night's news is narrated as every night's is; the fixed wake line
     * (the server's `events[0]`) is pushed LAST so it sits newest in the
     * margin, the thing he reads as the strip opens. He is got up out of the
     * bed, the room is re-read so the men who came for him stand in it (the
     * server moved them in its live map), and the strip is opened on the
     * reply's own fight state. A state already ended (it should not be: a
     * fight with the lord in it begins at exchange 0) is applied too — the
     * strip shows its outcome and fades, and its HUD read hands the screen
     * to the succession if he did not live.
     */
    const wakeToAmbush = async (fight: FightState, events: string[]): Promise<void> => {
      const [wake, ...night] = events;
      for (const e of night) host.ui.pushEvent(e);
      if (wake) host.ui.pushEvent(wake);
      if (!isGone()) {
        host.engine.risePlayer();
        try {
          await host.refresh();
        } catch (err) {
          console.warn('[sleep] the room would not re-read before the ambush:', err);
        }
      }
      openAmbushStrip(host.ui, fight);
    };
    // ——— THE FIGHT ON THE BODIES (Epic B) ———
    //
    // The strip (ui/FightStrip) owns the fight's state and chips; the room
    // plays it: each exchange's lines staged on the fighters (the actor's
    // swing or punch, the receiver struck or staggered), a fighter DOWN on
    // his knees, the senseless and the dead laid on the boards, and drawn
    // steel carried at the sword side until the fight ends. All of it is
    // read from the server's state and lines — nothing here decides a thing.
    const fightWisp = (cid: string): Wisp | null => {
      if (!cid) return null;
      if (cid === host.playerId()) return host.playerBody();
      return host.body(cid);
    };
    const bladeOf = (weapon: string | undefined): BladeKind | null => {
      switch (weapon) {
        case 'knife': return 'knife';
        case 'great': return 'great';
        case 'sword': case 'axe': case 'spear': case 'club': return 'sword';
        default: return null; // fists, a bite
      }
    };
    /** Hold a fighter down: kneeling, or laid out on the floor he stood on. */
    const holdDown = (cid: string, kind: 'kneel' | 'rest', dead = false): void => {
      const w = fightWisp(cid);
      if (!w) return;
      senselessDown.delete(cid);
      if (dead) w.setMood(DEAD_GREY, 'dead');
      if (fightDown.get(cid) === kind) return;
      fightDown.set(cid, kind);
      // THE FIGHT'S OVERLAY (the server's FightState, as courtesy is a
      // visual one): no claim is let go here (P3) — squareUp stood the
      // fighters on the book, and the fight's end re-reads the room.
      w.setPosture(kind, kind === 'rest' ? { surfaceY: host.floorY(w.anchor.x, w.anchor.z) } : undefined);
    };
    const letRise = (cid: string): void => {
      senselessDown.delete(cid);
      if (!fightDown.has(cid)) return;
      fightDown.delete(cid);
      fightWisp(cid)?.setPosture('stand');
    };
    /** The steel the state says is drawn: in hand, or put away. */
    const syncFightBlades = (st: FightState): void => {
      fightCids = new Set(Object.keys(st.fighters));
      const armed = new Set<string>();
      for (const f of Object.values(st.fighters)) {
        const w = fightWisp(f.cid);
        const kind = f.dead || f.fled || host.saddled?.() ? null : bladeOf(f.weapon);
        if (!w || !kind) continue;
        w.setBlade(kind);
        armed.add(f.cid);
      }
      for (const cid of bladed) if (!armed.has(cid)) fightWisp(cid)?.setBlade(null);
      bladed = armed;
    };
    /** The men the state says are down — applied AFTER the exchange's lines
     *  have played, so no body falls before the blow that felled it. */
    const syncFightPostures = (st: FightState): void => {
      for (const f of Object.values(st.fighters)) {
        if (f.dead) holdDown(f.cid, 'rest', true);
        else if (f.out) holdDown(f.cid, 'rest');
        else if (f.down) holdDown(f.cid, 'kneel');
        else if (fightDown.get(f.cid) === 'kneel') letRise(f.cid);
      }
    };
    /** Square up: the lord closes to arm's length of his first foe, and the
     *  foes turn to him (anyone seated rises — a man struck in his chair is
     *  out of it). */
    const squareUp = (st: FightState): void => {
      const me = Object.values(st.fighters).find((f) => f.is_player);
      const playerWisp = host.playerBody();
      if (!me || !playerWisp) return;
      if (host.saddled?.()) return;   // (the road's mounted column: they fight where they ride)
      const foes = Object.values(st.fighters).filter((f) => f.side !== me.side);
      const fw = foes.length ? fightWisp(foes[0].cid) : null;
      const willWalk = !!fw && Vector3.Distance(playerWisp.anchor, fw.anchor) > 1.4;
      // He fights on his feet: out of the chair — or the bed a plot's
      // blades woke him in — stepping off furniture if not walking across.
      if (!me.down && !me.out && !me.dead) host.engine.risePlayer({ stepOff: !willWalk });
      for (const f of Object.values(st.fighters)) {
        if (f.is_player) continue;
        // Up out of the chair on the book (P3: step off furniture since NPCs stand ground).
        if (!fightDown.has(f.cid)) host.engine.riseNpc(f.cid, { stepOff: true });
      }
      if (!fw) return;
      const pw = playerWisp;
      const faceOff = (): void => {
        pw.face(fw.anchor);
        for (const f of foes) fightWisp(f.cid)?.face(pw.anchor);
      };
      if (willWalk) {
        const dir = fw.anchor.subtract(pw.anchor).normalize();
        const spot = host.standNear ? host.standNear(fw.anchor, pw.anchor, 1.0) : fw.anchor.subtract(dir.scale(1.0));
        spot.y = host.floorY(spot.x, spot.z) + host.anchorOffset(me.cid);
        if (host.engine.playerPosture !== 'stand' || host.spots.heldBy('player')) host.engine.risePlayer();
        void pw.walkTo(spot).then(() => { if (!isGone()) faceOff(); });
      } else {
        faceOff();
      }
    };
    /** One line of the dice, on the bodies. */
    let fightLooksAt = 0;
    const stageFightLine = (ln: FightLine, armedNow: Set<string>): void => {
      const a = fightWisp(ln.actor);
      const t = ln.target ? fightWisp(ln.target) : null;
      // The room keeps watching a fight, not just its first blow.
      if (a && performance.now() - fightLooksAt > 3000) {
        fightLooksAt = performance.now();
        const at = pairPoint(a, t);
        if (at) host.drawLooks(at, 'room', [ln.actor, ln.target ?? null, ...armedNow]);
      }
      switch (ln.move) {
        case 'strike':
        case 'finish': {
          if (!a) return;
          if (t) a.face(t.anchor);
          a.playEmote(armedNow.has(ln.actor) ? 'strike' : 'punch');
          if (!t) return;
          later(() => {
            t.face(a.anchor);
            t.playEmote(ln.band === 'miss' ? 'flinch'
              : ln.band === 'hard' || ln.band === 'telling' ? 'stagger' : 'struck');
            if (ln.dead) holdDown(ln.target, 'rest', true);
            else if (ln.down) holdDown(ln.target, 'kneel');
          }, 320);
          return;
        }
        case 'guard':
          a?.playEmote('guard');
          return;
        case 'taunt':
          // B8: the goad, and the foe's answer in his body (band 'win' =
          // goaded: he bristles; else he keeps his head and stares it out).
          if (a && t) a.face(t.anchor);
          a?.playEmote('proud');
          if (t) later(() => t.playEmote(ln.band === 'win' ? 'bristle' : 'stare'), 320);
          return;
        case 'restrain':
          if (a && t) a.face(t.anchor);
          a?.playEmote('shove');
          if (t) later(() => t.playEmote(ln.band === 'win' ? 'struck' : 'flinch'), 320);
          return;
        case 'struggle':
          a?.playEmote('shake');
          return;
        case 'flee':
          a?.playEmote('recoil');
          return;
        case 'yield':
          a?.playEmote('slump');
          return;
        case 'spare':
          a?.playEmote('nod');
          return;
        case 'rise':
          letRise(ln.actor);
          return;
        default:
          return;
      }
    };
    /** The fight is over: steel away, kneeling fighters back on their feet
     *  (the dead stay down for corpseLayer, and senseless NPCs stay supine
     *  until they recover or the room/scene clears — OI-2134), the room re-read. */
    let fightSeen: string | null = null;
    const endFightBodies = (st: FightState | null): void => {
      // A new fight begun meanwhile owns the bodies now.
      if (st && fightSeen && fightSeen !== st.fight_id) return;
      fightSeen = null;
      fightCids = new Set();
      for (const cid of bladed) fightWisp(cid)?.setBlade(null);
      bladed = new Set();
      for (const cid of [...fightDown.keys()]) {
        const f = st?.fighters[cid];
        if (f?.dead) continue;
        if (f?.out && !f.is_player && !host.saddled?.()) {
          if (!senselessDown.has(cid)) {
            senselessDown.add(cid);
            later(() => {
              if (!senselessDown.delete(cid) || fightSeen !== null) return;
              letRise(cid);
              void host.refresh();
            }, SENSELESS_RECOVER_MS);
          }
          continue;
        }
        if (!f && senselessDown.has(cid)) continue;
        letRise(cid);
      }
      void host.refresh();
    };
    const FIGHT_LINE_MS = 650;
    const onFightView = (e: Event): void => {
      const v = (e as CustomEvent<FightView>).detail;
      if (!v) return;
      const st = v.state;
      if (!st) {
        endFightBodies(null);
        return;
      }
      if (!v.ended && st.fight_id !== fightSeen) {
        fightSeen = st.fight_id;
        // Men the server brought into the room for this fight (a plot's
        // ambush moves its blades in its live map) may not be bodies here
        // yet: read the room first, then square up and draw their steel.
        const unseen = Object.values(st.fighters)
          .some((f) => !f.is_player && !f.dead && !fightWisp(f.cid));
        if (unseen) {
          const fid = st.fight_id;
          void host.refresh().then(() => {
            if (fightSeen !== fid || isGone()) return;
            squareUp(st);
            syncFightBlades(st);
          });
        } else {
          squareUp(st);
        }
      }
      // Steel is drawn before the first blow is staged, and stays in hand
      // through the last one even when that blow ends the fight.
      syncFightBlades(st);
      const armedNow = new Set(bladed);
      v.lines.forEach((ln, i) => {
        later(() => stageFightLine(ln, armedNow), i * FIGHT_LINE_MS);
      });
      // Then the bodies settle to what the state says (a reload, a blow
      // whose line said nothing of the fall), and an ended fight lets go.
      const played = v.lines.length ? v.lines.length * FIGHT_LINE_MS + 400 : 0;
      const fid = st.fight_id;
      later(() => {
        if (v.ended || fightSeen === fid) syncFightPostures(st);
      }, played);
      if (v.ended) {
        // The feet as they stand at the fight's end: any walk or door click
        // from here on means he has moved on, and no talk follows (B8).
        const feet = host.walkEpoch();
        // (and the switch it ended under: a breadcrumb clicked meanwhile - the old tier is not
        // disposed until the veil is down - opens no talk over the new one; carbon C20)
        const seq = switchSeq();
        const settle = {};
        settling.add(settle);
        mySettles.add(settle);
        later(() => {
          endFightBodies(st);
          void talkAfterFight(st, feet, seq).finally(() => {
            settling.delete(settle);
            mySettles.delete(settle);
          });
        }, played + 700);
      }
    };
    /**
     * THE TALK AFTER THE FIGHT (B8, user 2026-10-29). When a fight ends with
     * the lord and his foe both on their feet in the room, the talk opens
     * again — the server opens it with the foe as the one who began it (he
     * knows what just passed between them), and he speaks first, in his own
     * words. Every gate the server keeps (the foe fled, senseless, taken by
     * the guards, a trial's verdict) answers `ok: false` and nothing opens.
     * The client's own gates: he did not die, he has not walked or clicked a
     * door since, no talk is open and no new fight began.
     */
    const AFTER_TALK_BEAT_MS = 1200;
    const talkAfterFight = async (st: FightState, feet: number, seq: number): Promise<void> => {
      if (st.kind === 'trial') return;
      const me = Object.values(st.fighters).find((f) => f.is_player);
      if (!me || me.dead || me.out || me.fled) return;
      // THE FOE STAYS BEFORE HIM FOR THE BEAT (carbon C20): endFightBodies let the fight's bodies
      // go and re-read the place, and a read then walked him off down the street (or laid him in
      // the far crowd) a moment before "is still before you" opened on him. Those still on their
      // feet stay the fight's - never walked off - until the talk takes them or does not come; a
      // new fight's own set replaces this one. Let go unspoken, the place is read again.
      const standing = Object.values(st.fighters)
        .filter((f) => !f.is_player && !f.dead && !f.out && !f.fled).map((f) => f.cid);
      const held = standing.length ? new Set(standing) : null;
      if (held) fightCids = held;
      let opened = false;
      try {
        opened = await openTalkAfterFight(feet, seq);
      } finally {
        if (held && fightCids === held) {
          fightCids = new Set();
          if (!opened && !isGone()) void host.refresh();
        }
      }
    };
    /** The talk after the fight, opened (true) or not (false). */
    const openTalkAfterFight = async (feet: number, seq: number): Promise<boolean> => {
      // The tier itself may be gone (he switched to the map meanwhile).
      const still = (): boolean => !isGone() && switchSeq() === seq && host.walkIsCurrent(feet)
        && !host.ui.dialogue.isOpen && !host.ui.fight.live && fightSeen === null;
      // A beat to read the outcome line before the talk takes the screen.
      await new Promise<void>((res) => window.setTimeout(res, AFTER_TALK_BEAT_MS));
      if (!still()) return false;
      let r: Awaited<ReturnType<typeof host.api.fightAfterTalk>>;
      try {
        r = await host.api.fightAfterTalk();
      } catch (err) {
        console.warn('[fight] after-talk failed:', err);
        return false;
      }
      if (!r.ok || !r.npc) {
        if (r.reason) console.log(`[fight] no talk after the fight: ${r.reason}`);
        return false;
      }
      if (!still()) {
        // He moved on while the server opened it: let the talk go again.
        void host.api.parleyLeave().catch(() => undefined);
        return false;
      }
      host.ui.fight.dismissEnded();
      const npc = { id: r.npc.id, name: host.nameOf(r.npc.id) ?? r.npc.name };
      await host.openTalk(npc);
      // Fixed narration (never a voice) so the box is never blank while his
      // first word is written — or if the model has nothing to give.
      host.ui.dialogue.addNarration(`The blows are over. ${npc.name} is still before you.`);
      void openerInActiveParley(npc.id);
      return true;
    };
    window.addEventListener('sovereign:fight-view', onFightView);
    /** A fight route's answer, handed to the strip — and a talk the server
     *  ended to make room for the fight is closed here without a second
     *  leave (Epic B: "starting a fight ENDS the talk"). */
    const takeFight = (r: FightResult): void => {
      const opening = !host.ui.fight.live;
      if (r.ok && r.state && host.ui.dialogue.isOpen) {
        if (!closeActiveParley({ serverKnows: true })) host.ui.dialogue.close();
      }
      host.ui.fight.apply(r);
      // A fight breaking out turns the room (the fighters excepted).
      if (opening && r.ok && r.state && !r.ended && !isGone()) {
        const cids = Object.values(r.state.fighters).map((f) => f.cid);
        const foe = cids.map((c) => host.body(c)).find((w) => !!w) ?? null;
        const at = pairPoint(host.playerBody(), foe);
        if (at) host.drawLooks(at, 'room', cids);
      }
    };
    const fightAt = (npc: { id: string; name: string }, mode: 'fists' | 'steel',
                     first?: FightMove): void => {
      if (host.ui.fight.live) {
        host.ui.pushEvent('(You are already fighting.)');
        return;
      }
      void (async () => {
        try {
          const r = await host.api.fightStart(npc.id, mode);
          takeFight(r);
          if (first && r.ok && r.state && !r.ended) host.ui.fight.move(first);
        } catch (err) {
          console.error('[fight] start failed:', err);
          host.ui.pushEvent('(Your hand stays itself — the world did not answer.)');
        }
      })();
    };
    const challengeAt = (npc: { id: string; name: string },
                         terms: 'first_blood' | 'yield' | 'death'): void => {
      if (host.ui.fight.live) {
        host.ui.pushEvent('(You are already fighting.)');
        return;
      }
      void (async () => {
        try {
          const r = await host.api.fightChallenge(npc.id, terms);
          if (r.ok && r.accepted === false) {
            // Seen, not read from his heart: he will not meet you.
            host.ui.pushEvent(`(${npc.name} will not meet your challenge.)`);
            return;
          }
          if (r.ok && r.accepted) host.ui.pushEvent(`(${npc.name} takes up your challenge.)`);
          takeFight(r);
        } catch (err) {
          console.error('[fight] challenge failed:', err);
          host.ui.pushEvent('(The challenge dies in your throat — the world did not answer.)');
        }
      })();
    };
    const seizeThem = (npc: { id: string; name: string }): void => {
      if (host.ui.fight.live) {
        host.ui.pushEvent('(You are already fighting.)');
        return;
      }
      void (async () => {
        try {
          const r = await host.api.fightSeize(npc.id);
          if (!r.ok) {
            host.ui.pushEvent(fightRefusal(r.reason));
            return;
          }
          if (host.ui.dialogue.isOpen) {
            if (!closeActiveParley({ serverKnows: true })) host.ui.dialogue.close();
          }
          for (const line of r.events ?? []) host.ui.pushEvent(line);
          host.ui.pushEvent(r.seized
            ? `(Your guards lay hold of ${npc.name} and take them away.)`
            : `(Your guards close on ${npc.name}, but do not take them.)`);
          if (!isGone()) void host.refresh();
          void host.ui.hud.refresh();
        } catch (err) {
          console.error('[fight] seize failed:', err);
          host.ui.pushEvent('(Your word goes unheeded — the world did not answer.)');
        }
      })();
    };

    return {
      /** Fighters the fight holds down (the body engine's bodySettle reads it: never over them). */
      get fightDown(): ReadonlyMap<string, PoseKind> { return fightDown; },
      /** Everyone in the lord's live fight (empty when none): a read never walks them off. */
      get fightCids(): ReadonlySet<string> { return fightCids; },
      /** A fighter laid as a body (the corpse layer's adopt): no longer held, no steel. */
      forget: (cid: string): void => {
        fightDown.delete(cid);
        senselessDown.delete(cid);
        bladed.delete(cid);
      },
      /** The place's bodies are gone (the keep's clearLive). */
      clearBodies: (): void => {
        fightDown.clear();
        senselessDown.clear();
        bladed = new Set();
      },
      takeFight, fightAt, challengeAt, seizeThem, wakeToAmbush,
      dispose: (): void => {
        window.removeEventListener('sovereign:fight-view', onFightView);
        gone = true;
        for (const t of timers) window.clearTimeout(t);
        timers.clear();
        for (const k of mySettles) settling.delete(k);
        mySettles.clear();
      },
    };
}

export type FightStaging = ReturnType<typeof createFightStaging>;
