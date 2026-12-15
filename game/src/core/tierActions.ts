/**
 * ONE TIER-ACTIONS CONTROLLER (on-foot wave 2, P2.3; S5.1, S3.7, S5.2): what the lord does through
 * the menus and the wheels - a soul's card (the talk, an order, Gossip, Gestures, the red hand, the
 * Dossier) and its person wheel (the combat ring, the orders), the self wheel, a furnishing's place
 * verbs (`seatParts`), the object wheel, the Body Ring, the folio's stations and its "Where?" pick,
 * the middle-click, and the person / station / self / body / ground branches of a right-click -
 * moved out of InteriorTier so the street runs the keep's own (ONE system). Each tier lends what is
 * its own through `TierActionHost`: who a pick is (its own metadata key: the controller never reads
 * one), who is near, its talk door, its ground word, and its tier-only entries (`extraItems`,
 * `stationItems`), merged into the shared menus by group. Each tier keeps its own right-click
 * handler (its order of branches is its own) and calls the branches here.
 *
 * The optional members (the body engine, the fight, the dead, the place ledger, a walk, the
 * furnishing list) are absent where a tier has none (the road, P2.5): an entry that needs one is
 * not offered.
 *
 * The moved bodies keep their InteriorTier indentation (four spaces inside the factory) so
 * `git diff --color-moved` matches them line for line; a line that changed is in the phase's
 * moved-block map (`roster?.npcs.find(...)` -> `host.row(...)`, `liveByCid` -> `host.isLive` /
 * `host.body`, the engine's doors -> `engine.*`, the keep's lookups -> their host members).
 */
import { Color3, MeshBuilder, StandardMaterial, type Mesh, type PickingInfo, type Scene } from '@babylonjs/core';
import type { BackendAPI, ComposedToken, EntryEvent, FightResult, FightState } from '../net/BackendAPI';
import type { Wisp } from '../render/wisps';
import type { BodyEngine } from '../sim/bodyEngine';
import type { CorpseLayer } from '../sim/corpseLayer';
import type { SpotManager, Station } from '../sim/SpotManager';
import { propFootprint, specKeyFor } from '../tiers/interiorProps';
import type { MenuHeader, MenuItem } from '../ui/ContextMenu';
import type { FolioProvider, FolioStation } from '../ui/DialoguePanel';
import { BITE_STAKES, walkToken } from '../ui/folioDeeds';
import { personOrders, type PersonOrder } from '../ui/personOrders';
import type { WheelItem } from '../ui/RadialMenu';
import type { UIOverlay } from '../ui/UIOverlay';
import { wardrobePanel, watchDressing } from '../ui/WardrobePanel';
import { performAct } from './acts';
import { burnStainItem, stationMenuItems, washStainsItem } from './affordances';
import { TOO_DARK_TO_MAKE_OUT } from './darkSight';
import type { FightStaging } from './fightStaging';
import { onMiddleClick } from './interact';
import { inviteToParley, openParleyTab, releaseFollow } from './npcMenu';
import type { PresencePlayer, PresenceRow } from './presenceFeed';
import { personWheelItems, selfWheelItems, type SelfWheelDeps } from './wheelMenu';

/** A soul the menus list by name (an unmet soul by what the tier calls her). */
export type ActionRow = PresenceRow & { name: string };

/** Where a tier's own entries join the shared menus (each keeps its group and its place). */
export type ExtraAt =
  | { kind: 'person'; slot: 'open' | 'talk' | 'trade' | 'walk'; npc: { id: string; name: string } }
  | { kind: 'ground'; x: number; z: number };

export interface TierActionHost {
  readonly scene: Scene;
  readonly ui: UIOverlay;
  readonly api: BackendAPI;
  /** The tier's console tag ('[interior]', '[settlement]'). */
  readonly logTag: string;
  /** The lord truly stands here (the keep: never a look from afar). */
  readonly present: boolean;
  /** A spotlight on a soul elsewhere (the keep's chronicle): no wheel, no floor verbs. */
  readonly spotlightMode: boolean;
  /** The lord's own body, as drawn now. */
  readonly playerWisp: Wisp | null;
  /** The tier's row for a soul (the keep: the roster's; the street: its /life row). */
  row(cid: string): PresenceRow | undefined;
  /** The lord's own block (the keep: roster.player; the street: /life's player). */
  player(): PresencePlayer | null | undefined;
  /** Who the Body Ring lists, whom the undressing is done before and whom "Have them seized"
   *  asks about (R-W2 #7): the keep, its roster as it always was; the street, the rows in his
   *  earshot or his talk (the set its presence feed already holds - read, never recomputed). */
  nearPeople(): readonly ActionRow[];
  /** A soul with a body on show here. */
  isLive(cid: string): boolean;
  body(cid: string): Wisp | null;
  /** The place he stands in (an Orders read that outlives it is dropped). */
  placeId(): string;
  /** The place's name (a furnishing studied from afar). */
  placeName(): string;
  /** 'floor' indoors, 'ground' under the open sky (the Body Ring, the folio's "Where?"). */
  groundNoun(): 'floor' | 'ground';
  /** A shape in the dark he cannot put a name to (the keep: core/darkSight; absent: none). */
  isShape?(cid: string): boolean;
  /** Open a talk on them at once: the cold reach of a chip armed on them. A tier whose talk
   *  opens LATE (the street's walk-up and hail) runs `after` once the box stands, and never
   *  when the reach comes to nothing (w2+3 review neon-C11); one that opens at once may leave
   *  it - the caller arms when the box is already up on return. */
  talkTo(npc: { id: string; name: string }, after?: () => void): void;
  /** The walk over, then the talk, then `after` (a tab, a bite sent in it). */
  approachTalk(npc: { id: string; name: string }, after?: () => void, opts?: { noGreeting?: boolean }): void;
  /** Re-read the tier's people (a follower released, a bite's death). */
  refresh(): void;
  /** A witness caught the red hand: the confrontation, now (core/entryEvents). */
  caught(ev: EntryEvent): void;
  /** Each tier reads ITS OWN pick metadata (keep `liveNpc`, street `lifeNpc`, road `roadNpc`). */
  pickPerson(pick: PickingInfo | null): { id: string; name: string } | null;
  pickSelf(pick: PickingInfo | null): boolean;
  /** A furnishing's pick (the keep's and the street's bench picks: sim/stationPicks). */
  pickStation?(pick: PickingInfo | null): Station | null;
  /** A furnishing of the ground he stands on (the keep: his room; the street: within earshot). */
  stationHere(st: Station): boolean;
  /** The tier's own entries, joined to the shared menus by group (core/tierActions ExtraAt). */
  extraItems?(at: ExtraAt): MenuItem[];
  /** The folio's places (a command's go; Walk to...), doors, and the souls a Fetch may name. */
  readonly folio: Pick<FolioProvider, 'places' | 'walkPlaces' | 'people' | 'doors'>;
  // ---- absent where the tier has none (the road): an entry that needs one is not offered ----
  readonly engine?: BodyEngine;
  readonly fight?: FightStaging;
  readonly corpses?: CorpseLayer;
  readonly spots?: SpotManager;
  /** The walk to a point he clicked (the keep's Move here, the street's Walk here). */
  walkHere?(x: number, z: number): MenuItem | null;
  /** A furnishing's whole list (the keep: furnishingItems, which calls seatParts); absent: seatItems. */
  stationItems?(st: Station): MenuItem[];
  /** A furnishing's wheel title when it is not its name (the keep: a babe laid in it). */
  stationTitle?(st: Station): string | null;
  /** What the room says of a furnishing (the keep: a mat rolled, a flame lit, a bed not let). */
  stationFacts?(st: Station): { matRolled?: boolean | null; lit?: boolean | null; needsRoom?: boolean; yourRoom?: string | null };
  /** The night's sleep asked (the keep's beds). */
  sleepHere?(name?: string): void;
  /** A babe laid in it: no place for a grown body (the keep's cradles). */
  babeIn?(st: Station): boolean;
  /** Babies Epic: carry/hand-over/take-from items for an NPC's menu & wheel. */
  infantPersonItems?(npc: { id: string; name: string }): MenuItem[];
  /** Babies Epic: short header state when an NPC carries a babe ("Carrying Joan"). */
  carryingLabel?(cid: string): string | null;
  /** The room's ring, its centre and its doorways: where a place is said to stand. */
  roomFrame?(): { id: string; pts: [number, number][]; centre: [number, number]; doors: readonly { x: number; z: number }[] } | null;
  /** The keeper's own wares (or the barber's cut) on his person wheel. */
  wares?(cid: string): MenuItem | null;
  /** A bow armed in a talk: the turn faces them first (the keep's parley staging). */
  armGesture?(cid: string): void;
  /** The self wheel's house board and wild deeds (the keep's room). */
  selfBoard?(): Partial<SelfWheelDeps>;
  /** The purse re-read for the board's prices as the self wheel opens. */
  readPurse?(): void;
  /** Dress out of a talk (the keep: the chest of his room, walked to); absent: where he stands. */
  wardrobeHere?(): void;
}

/** IN A TALK THE WARDROBE ARMS A CHIP (diff review, 2026-11-15): the
 *  chosen clothes ride the next line as the dress deed, as the self
 *  wheel's Dress does; no walk, so the lord never leaves the talk for a
 *  chest. Every door to the wardrobe in a parley comes here. */
export const openParleyWardrobe = (ui: UIOverlay, api: BackendAPI): void => {
  wardrobePanel().open(api, {
    mode: 'parley',
    onArm: (worn, label) => ui.dialogue.armToken({ verb: 'dress', worn, label }),
  });
};

export function mountTierActions(host: TierActionHost) {
    const ctx = { ui: host.ui, api: host.api };
    const scene = host.scene;
    const engine = host.engine;
    const fight = host.fight;
    const corpses = host.corpses;
    const spots = host.spots;
    const extras = (at: ExtraAt): MenuItem[] => host.extraItems?.(at) ?? [];
    // THE ONE DEED DOOR is the body engine's (engine.deed: a chip in a parley, at once out of
    // one); a tier that mounts no engine (the road) keeps the same rule.
    const deed = (t: ComposedToken, fireNow: () => void): void => {
      if (engine) engine.deed(t, fireNow);
      else if (ctx.ui.dialogue.inParley) ctx.ui.dialogue.armToken(t);
      else fireNow();
    };
    /** The bind table's mark on a wedge, by its label (no body engine: unmarked). */
    const markFor = (label: string, stationId?: string): { disabled?: boolean; warn?: boolean; hint?: string } =>
      (engine ? engine.pair.bindMark(engine.pair.bindChangeForLabel(label), stationId) : {});
    /** His own wound or sickness, as the HUD last read it ('' = whole). */
    const ailingLine = (): string =>
      (ctx.ui.hud.condition?.worst ?? 0) > 0 ? (ctx.ui.hud.condition?.line ?? '') : '';
    const tendMe = (npc: { id: string; name: string }): void => {
      const me = host.player()?.id;
      if (!me) return;
      void (async () => {
        try {
          const r = await ctx.api.physicianTend(me, npc.id);
          if ((r.fee ?? 0) > 0) window.dispatchEvent(new Event('sovereign:coin'));
          if (!r.ok) {
            ctx.ui.pushEvent(r.reason === 'no physician in the room'
              ? `(${npc.name} must be at your side to tend you.)`
              : r.reason === 'patient has no condition to tend'
                ? '(There is nothing to tend.)'
                : `(${r.reason ?? 'Nothing comes of it'}.)`);
            return;
          }
          // (a scene left while the tend was asked: its bodies are gone - the feed still hears it)
          const them = scene.isDisposed ? null : host.body(npc.id);
          if (them && host.playerWisp) {
            them.face(host.playerWisp.anchor);
            them.playEmote('touch');
          }
          const paid = (r.fee ?? 0) > 0 ? ` You pay ${r.fee}d.` : '';
          ctx.ui.pushEvent((r.recovered ? `(${npc.name} tends you. You are mended.`
            : r.success ? `(${npc.name} tends you; it eases.`
            : `(${npc.name} tends you, to little purpose.`) + `${paid})`);
          void ctx.ui.hud.refresh();
        } catch (err) {
          console.error('[physician] tend failed:', err);
          ctx.ui.pushEvent('(No one tends you — the world did not answer.)');
        }
      })();
    };
    const summonPhysician = (): void => {
      const me = host.player()?.id;
      if (!me) return;
      void (async () => {
        try {
          let r = await ctx.api.physicianSummon(me);
          // (P3.4, R-W3 #12) the pump gate held (an idle pulse at work): no order was recorded,
          // so it is asked once more; still held, the honest "no one goes" - never a bare "(busy.)"
          // (w2+3 review carbon-C25)
          if (r.busy) {
            await new Promise<void>((done) => window.setTimeout(done, 300));
            r = await ctx.api.physicianSummon(me);
          }
          ctx.ui.pushEvent(r.ok ? '(You send for the physician.)'
            : r.busy
              ? '(No one goes — the world did not answer.)'
              : r.reason === 'no house physician found'
              ? '(There is no physician of your house to send for.)'
              : `(${r.reason ?? 'No one goes'}.)`);
        } catch (err) {
          console.error('[physician] summon failed:', err);
          ctx.ui.pushEvent('(No one goes — the world did not answer.)');
        }
      })();
    };

    // ---- THE GESTURE WHEEL (middle-mouse) ---------------------------------
    // Bodies and objects live HERE now; the right-click menu keeps the
    // social/legal/errand layer plus one "Gestures…" pointer. Every wedge
    // is a thin wrapper over an existing door (consent endpoint, act lane,
    // deed prefill) — the wheel adds no new resolution path.
    const doGesture = (kind: 'bow' | 'curtsy', cid: string): void => {
      const at = host.body(cid);
      // (an un-introduced soul by the street's descriptor, never a name he has not heard - neon-C24)
      const who = host.row(cid)?.name ?? host.row(cid)?.descriptor ?? 'them';
      if (ctx.ui.dialogue.inParley) {
        // Remember target soul so parley turn faces them before playing emote (2026-10-08).
        host.armGesture?.(cid);
      }
      // In a parley the bow is a chip like any deed (an emote aimed at them).
      deed({
        verb: 'emote', do: kind, target_cid: cid,
        label: `${kind === 'bow' ? 'Bow' : 'Curtsy'} › ${who}`,
      }, () => void performAct(ctx.ui, ctx.api, { act: kind }, {
        stage: () => {
          if (at) host.playerWisp?.face(at.anchor);
          host.playerWisp?.playEmote(kind);
        },
      }));
    };
    // THE CUP, THE BITE AND THE KNEE (the deed overhaul, A4): real acts on
    // the actor's own body, one shape on every wheel. In a parley they ARM A
    // TOKEN chip that rides the next Send — the reply is built after the deed
    // and sees it; out of one they fire at once through the act lane, as a
    // sit does. They used to prefill the pen with prose, which executed
    // nothing, and the close-of-talk Reckoning then guessed the drinker from
    // the transcript (it made the lord's mother Drunk off his own cup).
    const consumeDeed = (verb: 'drink' | 'eat'): void => {
      deed({
        verb,
        label: verb === 'drink' ? 'Drink — a cup of wine' : 'Eat — some bread',
      }, () => void performAct(ctx.ui, ctx.api, { act: verb }));
    };
    // PRAYER IS THE KNEE. There is no `pray` executor: the act is `kneel`
    // in the manner 'pray' (hands together; db/pose_book.KNEEL_MANNERS), at
    // the room's altar when it has one, where he stands otherwise. The altar
    // wheel and the self wheel both come here, so "Pray" means the same thing
    // wherever it is clicked.
    const ALTAR_RE = /altar|shrine|reliquary/i;
    const roomAltar = (): Station | null =>
      (spots?.all ?? []).find((s) => host.stationHere(s)
                            && !/:[bc]$/.test(s.id)
                            && ALTAR_RE.test(s.name ?? '')) ?? null;
    const prayAt = (altar: Station | null): void => {
      if (ctx.ui.dialogue.inParley) {
        ctx.ui.dialogue.armToken(altar
          ? {
              verb: 'kneel',
              do: 'pray',
              target_id: altar.id,
              label: `[pray — ${(altar.name ?? 'the altar').toLowerCase()}]`,
            }
          : { verb: 'kneel', do: 'pray', label: '[pray]' });
      } else if (altar) {
        engine?.actAt(altar, 'kneel', undefined, undefined, 'pray');
      } else {
        engine?.kneelHere('pray');
      }
    };
    // THE COMPOSER'S OBJECT HIGHLIGHT: one reusable emissive ring parked at
    // the hovered station, footprint-sized, alpha-pulsed — the door-cue
    // recipe. NEVER a HighlightLayer: props are thin instances (one buffer
    // per prop TYPE), so a mesh highlight would light every chair in the
    // hall — and the aura layer belongs to the mood glow.
    let highlightDisc: Mesh | null = null;
    const highlightStation = (st: Station | null): void => {
      // (a wheel's hover outliving its scene draws nothing: w2+3 review neon-C17)
      if (scene.isDisposed) return;
      if (!st) {
        highlightDisc?.setEnabled(false);
        return;
      }
      if (!highlightDisc) {
        highlightDisc = MeshBuilder.CreateDisc(
          'compose-highlight', { radius: 0.6, tessellation: 24 }, scene);
        highlightDisc.rotation.x = Math.PI / 2;
        const hm = new StandardMaterial('compose-highlight-mat', scene);
        hm.emissiveColor = Color3.FromHexString('#C9A227');
        hm.alpha = 0.35;
        hm.disableLighting = true;
        highlightDisc.material = hm;
        highlightDisc.isPickable = false;
        scene.onBeforeRenderObservable.add(() => {
          if (highlightDisc?.isEnabled()) {
            (highlightDisc.material as StandardMaterial).alpha =
              0.22 + 0.16 * Math.abs(Math.sin(performance.now() / 420));
          }
        });
      }
      const fp = propFootprint(specKeyFor(st.name ?? ''));
      const r = fp ? Math.max(fp.hw, fp.hl) + 0.25 : 0.6;
      highlightDisc.scaling.setAll(r / 0.6);
      // station.pos rides at pick height (floor + 1.05); the ring sits on
      // the boards.
      highlightDisc.position.set(st.pos.x, st.pos.y - 1.05 + 0.05, st.pos.z);
      highlightDisc.setEnabled(true);
    };

    // Arm a person token — opening the parley on them first when none is
    // live (the cold reach): the window opens, the chip waits, the player
    // adds words or just Sends. ONE resolution path for every reach.
    // THE CHIP WAITS FOR ITS BOX (w2+3 review neon-C11): the street's talk opens late (the walk
    // over, the hail); a chip armed before it would be orphaned by a walk set aside or a hail
    // refused, and ride the next, unrelated talk. So it is armed once the box stands: at once
    // where the talk opens at once (the keep, the road), by the tier's `after` where it opens
    // late - and not at all when the reach comes to nothing.
    const armPersonToken = (npc: { id: string; name: string },
                            t: ComposedToken): void => {
      let armed = false;
      const arm = (): void => {
        if (armed) return;
        armed = true;
        // A placement token remembers WHICH placement it asked for: the
        // verdict that answers it names the verb and the target but not the
        // `do` (onVerdict stages the placement from this at once).
        if (engine && t.verb === 'place' && (t.do === 'front' || t.do === 'behind' || t.do === 'beside')) {
          engine.pair.lastPlaceArm = { to: t.target_cid ?? npc.id, do: t.do };
        }
        ctx.ui.dialogue.armToken(t);
      };
      if (ctx.ui.dialogue.isOpen) {
        arm();
        return;
      }
      host.talkTo(npc, arm);
      if (ctx.ui.dialogue.isOpen) arm();
    };
    // A tab of the parley's folio on a person ("Give an order…", the wheel's
    // "Offer…"). Out of a talk it opens one first exactly as "Speak with
    // them" does — the walk over, then the talk — and the tab opens when the
    // talk stands (approachNpc's afterTalk).
    const openTabOn = (npc: { id: string; name: string }, tab: 'command' | 'offer' | 'asks'): void => {
      if (ctx.ui.dialogue.isOpen) {
        openParleyTab(ctx.ui, tab, npc.id);
        return;
      }
      host.approachTalk(npc, () => openParleyTab(ctx.ui, tab, npc.id));
    };
    // The person wheel's view of the lord's own body toward THEM: the hold
    // they share (Let go, Shift), whether he has turned his back on them,
    // and the bind table's marks.
    const personDeps = (npc: { id: string; name: string }): Parameters<typeof personWheelItems>[1] => {
      const me = host.player();
      const pair = me?.pair && (me.pair.partners ?? []).includes(npc.id) ? me.pair : null;
      const facing = me?.pose?.facing ?? null;
      const facingTo = me?.pose?.facing_to ?? null;
      // The Romantic ring shows only for a soul the talk KNOWS is no minor:
      // not a parley member (null) is unknown, and unknown stays hidden —
      // undefined, never false (fail closed, like romance_barred).
      const minorFlag = ctx.ui.dialogue.isMinor(npc.id);
      return {
        armToken: (t) => armPersonToken(npc, t),
        gesture: doGesture,
        openOffer: () => openTabOn(npc, 'offer'),
        pair,
        turnedAway: facing === 'away' && (!facingTo || facingTo === npc.id),
        facingThem: facing === 'toward' && (!facingTo || facingTo === npc.id),
        mark: (change) => (engine ? engine.pair.bindMark(change) : {}),
        minor: minorFlag === null ? undefined : minorFlag,
        // Lying together: both bodies laid down, on the same bed or both on
        // the bare floor — the placements then read "Lie …" and lie.
        lying: engine?.pair.lyingTogether('player', npc.id) ?? false,
        // Both stances, for the Pose ring's shift context (G#24: a lying kiss
        // with no shape read as a standing one).
        moverPosture: me?.posture ?? me?.pose?.kind ?? null,
        partnerPosture: host.row(npc.id)?.posture ?? null,
        placed: me?.pose?.place_to === npc.id ? (me.pose.place ?? null) : null,
        held: !!(me?.pair || me?.pose_with),
        // THE COMBAT RING (Epic B): every wedge a direct fight route.
        combat: combatDeps(npc),
        // The house physician, while the lord carries a wound or a sickness.
        tend: tendDeps(npc),
        // The keeper of the shop he stands in: "See his wares".
        wares: (() => {
          const it = host.wares?.(npc.id) ?? null;
          return it ? { label: it.label, action: it.action, disabled: it.disabled, hint: it.hint ?? undefined } : undefined;
        })(),
        // PAY HOMAGE (AFK-1129): the self wheel's own Homage kneel, aimed - one kneel door.
        // In a talk a chip naming them (target_cid: the narration says "before {name}"),
        // turned to them only when it plays at Send (onPlayerAct, like doGesture); out of
        // one at once, turned to them once he is down. Only for one here in the scene.
        homage: host.present && host.isLive(npc.id) && engine
          ? () => {
            if (ctx.ui.dialogue.inParley) engine.armHomage(npc.id);
            deed({ verb: 'kneel', do: 'homage', target_cid: npc.id, label: `Pay homage › ${npc.name}` },
              () => engine.kneelHere('homage', npc.id));
          }
          : undefined,
      };
    };
    const combatDeps = (npc: { id: string; name: string }): Parameters<typeof personWheelItems>[1]['combat'] => {
      if (!fight) return undefined;
      const arms = ctx.ui.hud.arms;
      // "Have them seized": the lord at his own seat (the HUD's home is the
      // fort his location chain stands in) with a man-at-arms of the room
      // who is not the one to be taken. The server decides (his own guards,
      // his own seat) and says why not.
      const home = ctx.ui.hud.homeTarget();
      const guardHere = host.nearPeople().some((n) => n.id !== npc.id && n.station === 'martial');
      return {
        inFight: ctx.ui.fight.live,
        weaponLabel: arms === null ? undefined : arms.weapon === 'fists' ? null : arms.label,
        fight: (mode) => fight.fightAt(npc, mode),
        restrain: () => fight.fightAt(npc, 'fists', 'restrain'),
        challenge: (terms) => fight.challengeAt(npc, terms),
        seize: home && !home.away && guardHere ? () => fight.seizeThem(npc) : undefined,
      };
    };
    const tendDeps = (npc: { id: string; name: string }): { label: string; action(): void } | undefined => {
      const line = ailingLine();
      if (!line) return undefined;
      const rNpc = host.row(npc.id);
      // A physician or a town barber-surgeon heals (WP-S2); an apprentice does not.
      const roleText = `${rNpc?.role ?? ''} ${rNpc?.top_role ?? ''}`;
      if (!rNpc || /apprentice/i.test(roleText)
          || !/physician|barber-surgeon/i.test(roleText)) return undefined;
      return {
        label: /wound|bruised/i.test(line) ? 'Tend my wounds' : 'Tend my sickness',
        action: () => tendMe(npc),
      };
    };
    // crime-flow G, THE LORD'S ORDERS ON THEM (PLAN §8 D6): the person wheel ends in "Orders…",
    // the dossier's Orders section as one ring (personOrders.ts - one list for both): Arrest,
    // a key given or asked back, the justice, the offer forms. Read when pressed; its ring
    // opens where the wheel stood. In a talk with them the talk's own orders arm its chips.
    const orderSay = (line: string): void => {
      if (!line) return;
      if (ctx.ui.dialogue.isOpen) ctx.ui.dialogue.addNarration(`(${line})`);
      else ctx.ui.pushEvent(`(${line})`);
    };
    const orderWedge = (o: PersonOrder): WheelItem => {
      const go = (p: PersonOrder): void => {
        void p.run?.().then((r) => orderSay(r.line));
      };
      // the wedge's caption is short: the reason's first clause, when it cannot be given
      const why = o.disabled ? o.hint.split(/[:.]/)[0].slice(0, 44) : undefined;
      if (o.disabled) return { label: o.label, icon: o.icon, disabled: true, hint: why };
      if (o.sub) return { label: o.label, icon: o.icon, sub: o.sub.map(orderWedge) };
      if (o.confirm) {
        // the confirm's own first clause (an envoy's safe-conduct is not "no proof"; Carbon C13)
        const first = o.confirm.split(/[;.?]/)[0].trim();
        const warnHint = first.length > 44 ? `${first.slice(0, 43)}…` : first;
        return {
          label: `${o.label}…`, icon: o.icon, warn: true, sub: [
            { label: o.confirmLabel ?? 'Do it', icon: o.icon, warn: true, hint: warnHint || 'the court sees tyranny', action: () => go(o) },
            { label: 'Let it be', icon: 'back', action: () => undefined },
          ],
        };
      }
      return { label: o.label, icon: o.icon, warn: o.warn, action: () => go(o) };
    };
    let ordersTok = 0; // the newest "Orders…" press (an older read never opens its ring)
    const withOrders = (npc: { id: string; name: string }, items: WheelItem[], x: number, y: number): WheelItem[] => [
      ...items,
      {
        label: 'Orders…', icon: 'sceptre',
        action: () => {
          // FR3 (Neon N8 / Carbon C13): the ring opens only if nothing moved while it was read -
          // no newer press, the scene still up, the same room, no talk opened or closed, no wheel
          // or window raised meanwhile; else it is dropped unsaid
          const tok = ++ordersTok;
          const room = host.placeId();
          const talking = ctx.ui.dialogue.isOpen;
          void personOrders(ctx.api, npc.id, npc.name, orderSay).then((list) => {
            if (tok !== ordersTok || scene.isDisposed || host.placeId() !== room
                || ctx.ui.dialogue.isOpen !== talking || ctx.ui.radial.isOpen
                || [...document.querySelectorAll<HTMLElement>('.char-card-veil, .fw-panel:not(.pmw-docked)')]
                  .some((el) => el.style.display !== 'none')) return;
            if (!list.length) {
              orderSay(`You have no order to give ${npc.name} here.`);
              return;
            }
            ctx.ui.radial.show(x, y, `Orders: ${npc.name}`, list.map(orderWedge));
          });
        },
      },
    ];
    const openPersonWheel = (x: number, y: number,
                             npc: { id: string; name: string }): void => {
      const base = withOrders(npc, personWheelItems(npc, personDeps(npc)), x, y);
      const infant = (host.infantPersonItems?.(npc) ?? []).map((it) => wheelOf(it));
      ctx.ui.radial.show(x, y, npc.name, [...base, ...infant]);
    };
    // Icons for the furnishing verbs, keyed by the labels affordances builds.
    const furnishingIcon = (label: string): string => {
      if (label.startsWith('Sit')) return 'sit';
      if (label.startsWith('Lie beside')) return 'lie-beside';
      if (label.startsWith('Lie') || label.startsWith('Sleep')
          || label.startsWith('Roll') || label.startsWith('Rock') || label.startsWith('Lay ')) return 'lie-down';
      if (label.startsWith('Hold') || label.startsWith('Pick up')
          || label.startsWith('Hand ') || label.startsWith('Take ')) return 'hand';
      if (label.startsWith('Name ')) return 'quill';
      if (label.startsWith('View ')) return 'scroll';
      if (label.startsWith('Warm')) return 'warm';
      if (label.startsWith('Gaze') || label.startsWith('Look upon')) return 'gaze';
      if (label.startsWith('Pinch')) return 'snuff';
      if (label.includes('flame')) return 'light-candle';
      if (label.startsWith('Set to work') || label.startsWith('Write')
          || label.startsWith('Plan')) return 'work';
      if (label.startsWith('Kneel')) return 'kneel';
      if (label.startsWith('Pray')) return 'pray';
      if (label.startsWith('Eat')) return 'eat';
      if (label.startsWith('Drink') || label.includes('cup of')) return 'drink';
      if (label.startsWith('Play at dice')) return 'die';
      if (label.startsWith('Stand')) return 'stand';
      // The inn counter's room picker: a bed for the night.
      if (label.startsWith('Take a room')) return 'lie-down';
      return 'more';
    };
    /**
     * A FURNISHING'S PLACE VERBS (P2.3): the altar's prayer, the place's own postures (sit, lie,
     * stand, warm, kneel...: core/affordances) and a bed's other place beside whoever lies in it -
     * the part of the keep's furnishingItems every tier shares. The keep's list calls each part
     * where it always stood (its content and order unchanged); a street bench offers them alone.
     */
    const seatParts = (station: Station): { pray: MenuItem[]; posture: MenuItem[]; beside: MenuItem[] } => {
      const prayL: MenuItem[] = [];
      const postureL: MenuItem[] = [];
      const besideL: MenuItem[] = [];
      const parts = { pray: prayL, posture: postureL, beside: besideL };
      if (!engine || !spots) return parts;
      {
        const items = prayL;
      // ONE altar wedge: "Pray here" IS the kneel (prayAt) — a second
      // "Kneel here" beside it did the very same deed under another name.
      if (/altar|shrine|pew|reliquary/i.test(station.name ?? '')) {
        items.push({
          label: 'Pray here',
          action: () => prayAt(ALTAR_RE.test(station.name ?? '') ? station : roomAltar()),
        });
      }
      }
      {
        const items = postureL;
      items.push(
        ...stationMenuItems(
          station,
          {
            heldByYou: engine.lastPlayerStation === station.id,
            ...host.stationFacts?.(station),
          },
          {
            // In a parley the menu's deeds arm chips (deedAt / standDeed).
            actAt: engine.deedAt,
            standUp: engine.standDeed,
            standAt: engine.sitAt,
            // TO BED FIRST (bug inbox 11-03: "clicking sleep on my bed just had me stay in the great
            // hall and have it be 10 or so hours later"): walk to the bed and lie down on it - across
            // rooms too, the act lane's own walk - then ask the hours. Already in it: ask at once.
            sleepHere: (name, st) => {
              // Either half of the bed is his bed (one pick target hands back `:a`); a bed whose
              // halves are both taken is not walked to - the hours are asked as they always were.
              const sib = st ? spots.siblingOf(st.id)?.id : undefined;
              const mine = new Set([engine.lastPlayerStation, spots.heldBy('player')?.id].filter(Boolean));
              const inIt = !!st && (mine.has(st.id) || (!!sib && mine.has(sib)));
              const room = !!st && (!spots.occupantIdOf(st.id) || (!!sib && !spots.occupantIdOf(sib)));
              if (st && !ctx.ui.dialogue.isOpen && !inIt && room) {
                engine.actAt(st, 'lie', () => host.sleepHere?.(name));
              } else {
                host.sleepHere?.(name);
              }
            },
            parleyOpen: () => ctx.ui.dialogue.isOpen,
          },
        ),
      );
      }
      {
        const items = besideL;
      // A bed with someone already in it offers the other place — through
      // the consent door first, then the act lane claims the free slot.
      if (station.kind === 'rest') {
        const base = station.id.replace(/:[a-c]$/, '');
        const sibs = spots.all.filter(
          (s) => s.id === `${base}:a` || s.id === `${base}:b`);
        const held = sibs.find((s) => spots.occupantIdOf(s.id));
        const free = sibs.find((s) => !spots.occupantIdOf(s.id));
        const occCid = held ? spots.occupantIdOf(held.id) : null;
        if (held && free && occCid && occCid !== 'player') {
          const occName =
            host.row(occCid)?.name ?? host.row(occCid)?.descriptor ?? 'them';
          // Both places go through the SAME consent door — joining someone on
          // their bed is the same intrusion whether you sit or lie.
          const beside = (label: string, verb: string): MenuItem => ({
            label,
            // THE BED IS OFFERED IN THE TALK (deed channel A2): /api/contact
            // answers a consent verb with 409 `offer_in_talk` now. Lying
            // beside her is the handshake's OFFER, answered in her own turn;
            // sitting on the free half is a posture chip on that exact place.
            // Out of a parley, the talk opens on her with the chip armed (the
            // cold reach) — nothing happens until the lord sends it.
            action: () => {
              const t: ComposedToken = verb === 'lie'
                ? { verb: 'offer', what: 'lie_beside', target_cid: occCid,
                    label: `Lie beside › ${occName}`, rose: true }
                : { verb: 'sit', target_id: free.id, label: `Sit beside › ${occName}` };
              armPersonToken({ id: occCid, name: occName }, t);
            },
          });
          items.push(beside(`Sit beside ${occName}`, 'sit'));
          items.push(beside(`Lie beside ${occName}`, 'lie'));
        }
      }
      }
      return parts;
    };
    /** The place verbs alone, in the keep's order (a street bench's whole list). */
    const seatItems = (st: Station): MenuItem[] => {
      const p = seatParts(st);
      return [...p.pray, ...p.posture, ...p.beside];
    };
    /** A furnishing's list: the tier's own (the keep's furnishingItems) else its place verbs. */
    const stationItems = (st: Station): MenuItem[] => host.stationItems?.(st) ?? seatItems(st);
    // ONE OBJECT LIST (action surfaces, 2026-10-04): middle-click and
    // right-click, in a parley and out of one, give the same wedges. A
    // furnishing composed mid-parley used to get a second, thinner list (no
    // board UI, no bed's other place, a different label for every verb);
    // furnishingItems' deeds already arm a chip in a parley (deedAt /
    // standDeed / consumeDeed / prayAt) and fire at once out of one, so the
    // one list serves both.
    const wheelOf = (it: MenuItem, stationId?: string): WheelItem => {
      // MenuItem's `warn` is a tooltip string; the wheel's is a boolean
      // tint. The bind table: blocked greyed out, "ends the hold" tinted.
      const mark = markFor(it.label, stationId);
      return {
        label: it.label,
        action: it.action,
        // One level of children (the house's board: Drink… / Eat…).
        sub: it.sub?.map((c) => wheelOf(c, stationId)),
        disabled: it.disabled || mark.disabled,
        hint: (it.hint ?? undefined) || mark.hint,
        warn: !!it.warn || !!mark.warn,
        icon: it.icon ?? furnishingIcon(it.label),
      };
    };
    const objectWheelItems = (station: Station): WheelItem[] =>
      stationItems(station).map((it) => wheelOf(it, station.id));
    const openObjectWheel = (x: number, y: number, station: Station): void => {
      // The wheel is titled by what you clicked — and where a babe is laid
      // in it, what you clicked is HER. She has no wisp to hover, so this
      // and the pick target's caption are the only places her name appears.
      ctx.ui.radial.show(x, y,
        host.stationTitle?.(station) ?? (station.name ?? 'Here'), objectWheelItems(station));
    };
    // The self wheel's doors, shared by the middle-click and the composer:
    // your own body's deeds — a chip in a parley, at once out of one.
    // The bind table on the self wheel (Rise, Kneel, Pray).
    const markSelfWheel = (items: WheelItem[]): WheelItem[] => items.map((it) => {
      const mark = markFor(it.label);
      return mark.disabled || mark.warn
        ? { ...it, disabled: it.disabled || mark.disabled, warn: it.warn || mark.warn,
            hint: it.hint ?? mark.hint }
        : it;
    });
    // Whether Dress again has anything to put back (the wardrobe's has_last),
    // as last read — re-read each time the self wheel opens, and after the
    // wheel's own undress / dress again. null until first known: the wedge
    // stays open and the server's refusal is the net.
    let wardrobeHasLast: boolean | null = null;
    // GOING PLAINLY (the Living Inn): the {slot: item_id | null} that puts him
    // in the plain riding set he carries (GET /api/wardrobe/plain_wish — null
    // when he has none), and whether he already wears it. The self wheel's
    // "Dress plainly" shows for a lord who carries the set and is not in it;
    // a stranger's read of him follows the cloth. The wish names every place
    // he has something on that the plain set has not (taken off), so it is
    // read afresh with every opening of the wheel, never kept.
    let plainWish: Record<string, string | null> | null = null;
    let plainWorn = false;
    const wearsPlain = (wish: Record<string, string | null>, worn: Record<string, string>): boolean =>
      Object.entries(wish).every(([slot, id]) =>
        (id === null ? !(slot in worn) : worn[slot] === id));
    const readWardrobeLast = (): void => {
      const wish = ctx.api.getPlainWish()
        .then((w) => (w && Object.keys(w).length ? w : null))
        .catch(() => undefined);
      void ctx.api.getWardrobe().then(async (v) => {
        wardrobeHasLast = !!v.has_last;
        const w = await wish;
        if (w !== undefined) plainWish = w;
        plainWorn = !!plainWish && wearsPlain(plainWish, v.worn ?? {});
      }).catch(() => { /* stays as it was */ });
    };
    // The company he would undress before — the souls of the room as the
    // roster names them (a shape he cannot make out is "someone"), phrased as
    // the parley drawer's ask always was.
    const companyPhrase = (): string | null => {
      const names = host.nearPeople()
        .filter((n) => host.isLive(n.id))
        .map((n) => (n.unidentified ? 'someone' : n.name));
      if (!names.length) return null;
      if (names.length === 1) return names[0];
      if (names.length === 2) return `${names[0]} and ${names[1]}`;
      const rest = names.length - 1;
      const words = ['', 'one other', 'two others', 'three others', 'four others',
        'five others', 'six others'];
      return `${names[0]} and ${words[rest] ?? `${rest} others`}`;
    };
    // The wardrobe's deeds out of a talk: the wardrobe endpoints, narrated to
    // the feed (in a talk each is a chip instead — deed()).
    const wardrobeDeedNow = (verb: 'undress' | 'redress' | 'plain'): void => {
      void (async () => {
        try {
          const r = verb === 'undress'
            ? await ctx.api.undressWardrobe()
            : verb === 'plain' && plainWish
              ? await ctx.api.dressWardrobe(plainWish)
              : await ctx.api.redressWardrobe();
          if (r.narration) ctx.ui.pushEvent(`(${r.narration})`);
          // A changed set is a new body to bake: the "Dressing…" cue (2026-11-15).
          if (r.narration) watchDressing(ctx.api);
          window.dispatchEvent(new Event('sovereign:tick')); // HUD / dossier repaint
          if (!scene.isDisposed) host.refresh();
        } catch (err) {
          const d = (err as { detail?: unknown }).detail;
          const said = typeof d === 'string' ? d
            : (d as { narration?: string } | null)?.narration ?? 'The clothes stay where they are.';
          ctx.ui.pushEvent(`(${said})`);
        }
        if (!scene.isDisposed) readWardrobeLast();
      })();
    };
    const selfDeps = (): Parameters<typeof selfWheelItems>[0] => ({
      // Out of a talk, through the one body-act lifecycle (P2 review: a
      // kneel here used to print "(You kneel.)" and fold nothing).
      act: (act, manner) => deed(
        { verb: act, ...(manner ? { do: manner } : {}),
          label: act === 'stand' ? 'Rise' : manner === 'homage' ? 'Homage' : 'Kneel' },
        () => (act === 'stand' ? engine?.standUp() : engine?.kneelHere(manner))),
      pray: () => prayAt(roomAltar()),
      emote: (word, line) => deed(
        { verb: 'emote', do: word, label: `${word.charAt(0).toUpperCase()}${word.slice(1)}` },
        () => {
          host.playerWisp?.playEmote(word);
          if (ctx.ui.dialogue.isOpen) ctx.ui.dialogue.addNarration(line);
          else ctx.ui.pushEvent(line);
        }),
      consume: (verb) => consumeDeed(verb),
      // the house's board and the wild's four, where the tier keeps them (the keep's room)
      ...host.selfBoard?.(),
      // THE CLOTHES (the old Do drawer's three wardrobe tiles, same gates):
      // over a talk the wardrobe's choice ARMS the dress chip; out of one it
      // is the chamber wardrobe, done at once.
      dress: () => {
        if (ctx.ui.dialogue.inParley) {
          openParleyWardrobe(ctx.ui, ctx.api);
        } else {
          // Out of a talk, a chest in the room he stands in is walked to
          // first (2026-11-15, openWardrobeAt); with none here he changes
          // into what he carries where he stands (the chest's pieces read
          // "away", as the server has them).
          if (host.wardrobeHere) host.wardrobeHere();
          else wardrobePanel().open(ctx.api, { mode: 'chamber', onNarration: (n) => ctx.ui.pushEvent(`(${n})`) });
        }
      },
      undress: () => deed({ verb: 'undress', label: 'Undress' }, () => wardrobeDeedNow('undress')),
      redress: () => deed({ verb: 'redress', label: 'Dress again' }, () => wardrobeDeedNow('redress')),
      // In a parley the plain set rides as the dress chip (one change of
      // clothes a line), out of one it goes on at once.
      plain: !!plainWish && !plainWorn,
      dressPlain: () => {
        const worn = plainWish;
        if (!worn) return;
        deed({ verb: 'dress', worn, label: 'Dress plainly' }, () => wardrobeDeedNow('plain'));
      },
      hasLast: wardrobeHasLast,
      company: companyPhrase(),
      // Epic B: wounded or sick, he may send for the house physician.
      summonPhysician: ailingLine() ? summonPhysician : undefined,
    });
    let hoodState = { has: false, up: false };
    const onWardrobeState = (e: Event): void => {
      const d = (e as CustomEvent<{ has_hood?: boolean; hood_up?: boolean }>).detail;
      if (typeof d?.has_hood === 'boolean') hoodState.has = d.has_hood;
      if (typeof d?.hood_up === 'boolean') hoodState.up = d.hood_up;
    };
    window.addEventListener('sovereign:wardrobe-state', onWardrobeState);
    scene.onDisposeObservable.add(() => window.removeEventListener('sovereign:wardrobe-state', onWardrobeState));
    const selfItems = (): WheelItem[] => {
      readWardrobeLast();
      host.readPurse?.();
      const base = markSelfWheel(selfWheelItems(selfDeps()));
      const pl = host.player();
      const hasHood = typeof pl?.has_hood === 'boolean' ? pl.has_hood : hoodState.has;
      const hoodUp = typeof pl?.hood_up === 'boolean' ? pl.hood_up : hoodState.up;
      if (hasHood) {
        base.push({
          label: hoodUp ? 'Pull hood down' : 'Pull hood up', icon: 'sneak',
          action: () => void ctx.api.toggleHood(!hoodUp).then((r) => {
            if (!r.ok) { ctx.ui.pushEvent(`(${r.reason ?? 'You wear no hood to pull'}.)`); return; }
            hoodState = { has: true, up: r.hood_up ?? !hoodUp };
            ctx.ui.pushEvent(`(${r.narration ?? (hoodState.up ? 'You pull your hood up over your brow.' : 'You push your hood back from your face.')})`);
            window.dispatchEvent(new Event('sovereign:tick'));
            host.refresh();
          }).catch(() => ctx.ui.pushEvent('(Your hood stays where it is.)')),
        });
      }
      const carriedStains = pl?.stained_carried ?? ctx.ui.hud.stainedCarried();
      if (carriedStains.length > 0) {
        const allStains = [...(pl?.stained_worn ?? ctx.ui.hud.stainedWorn()), ...carriedStains]
          .filter((s, i, a) => a.findIndex((x) => x.item_id === s.item_id) === i);
        const done = (): void => { host.refresh(); void ctx.ui.hud.refresh(); };
        const dropIds = (ids: string[]): void => void ctx.api.dropRoomItems(ids, 'floor').then((r) => {
          if (!r.ok) { ctx.ui.pushEvent(`(${r.reason ?? 'You cannot drop that here'}.)`); return; }
          ctx.ui.pushEvent(`(${r.narration ?? 'You set the stained garment down.'})`);
          window.dispatchEvent(new Event('sovereign:tick'));
          done();
        }).catch(() => ctx.ui.pushEvent('(Your hands keep hold of it for now.)'));
        const stainSub: WheelItem[] = [{
          label: 'Drop stained garment here', icon: 'hand',
          ...(carriedStains.length === 1
            ? { action: () => dropIds([carriedStains[0].item_id]) }
            : {
              sub: [
                ...carriedStains.map((g) => ({ label: g.name || g.slot || 'Stained garment', icon: 'hand', action: () => dropIds([g.item_id]) })),
                { label: 'Drop all stained garments', icon: 'hand', action: () => dropIds(carriedStains.map((g) => g.item_id)) },
              ],
            }),
        }];
        const setClk = (d: string, t: string) => ctx.ui.setClock(d, t);
        const wash = washStainsItem(allStains, ctx.api, (m) => ctx.ui.pushEvent(m), done, setClk);
        const burn = burnStainItem(allStains, ctx.api, (m) => ctx.ui.pushEvent(m), done, setClk);
        if (wash) stainSub.push(wheelOf(wash));
        if (burn) stainSub.push(wheelOf(burn));
        base.push({
          label: 'Stained clothes…', icon: 'dress',
          warn: carriedStains.some((s) => s.kind === 'blood'),
          sub: stainSub,
        });
      }
      return base;
    };
    const openSelfWheel = (x: number, y: number): void => {
      ctx.ui.radial.show(x, y, 'You', selfItems());
    };
    // THE FOLIO'S VIEW OF THE ROOM (parley-ui): the furnishings a posture
    // may take (one free, slot-qualified place per furnishing — the same
    // half actAt would claim), the Command drawer's places, and the souls a
    // Fetch may name beyond earshot (the next rooms' occupants, as the
    // server masks them). Unhooked with the scene, so a stale tier never
    // answers.
    const stationVerbs = (st: Station): string[] =>
      st.kind === 'seat' ? ['sit']
      : st.kind === 'rest' ? ['sit', 'lie']
      : st.kind === 'warm' ? ['warm']
      : st.kind === 'gaze' ? ['gaze']
      : st.kind === 'work' ? ['work']
      : [];
    /** The place on a furnishing a posture would take: the first free slot
     *  (a bed's other half, a bench's next place), else the player's own;
     *  null when every place is held by someone else. */
    const freePlaceOn = (st: Station): Station | null => {
      if (!spots) return null;
      const base = st.id.replace(/:[a-c]$/, '');
      const slots = spots.all
        .filter((s) => s.id === base || s.id.replace(/:[a-c]$/, '') === base)
        .sort((a, b) => a.id.localeCompare(b.id));
      // ...or HER place, when he holds her close (a kiss, an embrace, an
      // intimate hold): sitting on her own chair is her lap on the server
      // (bind_rules seat_full, bed-council B1.5; Carbon diff review #1).
      const pw = host.player()?.pose_with;
      const close = !!pw && (pw.verb === 'kiss' || pw.verb === 'embrace'
        || pw.nature === 'intimate' || pw.nature === 'coupling');
      return slots.find((s) => !spots.occupantIdOf(s.id))
        ?? slots.find((s) => spots.occupantIdOf(s.id) === 'player')
        ?? (close ? slots.find((s) => {
          const o = spots.occupantIdOf(s.id);
          return !!o && (pw?.partners ?? []).includes(o);
        }) : undefined)
        ?? null;
    };
    /**
     * WHERE, SAID AS A PLACE (6B): "the chair by the hearth", "the bench by
     * the window" — the nearest NAMED feature of the room within a few
     * strides (a hearth, a window, a door, an altar, a table…), else the
     * side of the room it stands on ("the stool on the north side"; north
     * is -Z, as the map tables have it). The name is the room's own word for
     * the furnishing. Two places that would read alike are told apart by
     * their side.
     */
    const FEATURE_RE = /hearth|fireplace|fire\b|brazier|window|altar|shrine|table|board|desk|lectern|door/i;
    const spatialLabels = (sts: Station[]): Map<string, string> => {
      const out = new Map<string, string>();
      const room = host.roomFrame?.() ?? null;
      if (!room || !spots) return out;
      const pts = room.pts;
      const [cx, cz] = room.centre;
      const span = Math.max(1, ...pts.map(([x, z]) => Math.hypot(x - cx, z - cz)));
      const features: { base: string; name: string; x: number; z: number }[] = [];
      for (const s of spots.all) {
        if (s.roomId !== room.id || /:[b-c]$/.test(s.id)) continue;
        const nm = (s.name ?? '').trim();
        if (nm && FEATURE_RE.test(nm)) {
          features.push({ base: s.id.replace(/:[a-c]$/, ''), name: nm.toLowerCase(), x: s.pos.x, z: s.pos.z });
        }
      }
      for (const d of room.doors) {
        features.push({ base: `door:${d.x}:${d.z}`, name: 'door', x: d.x, z: d.z });
      }
      const side = (x: number, z: number): string | null => {
        const dx = x - cx;
        const dz = z - cz;
        if (Math.hypot(dx, dz) < span * 0.25) return null;
        return Math.abs(dz) >= Math.abs(dx) ? (dz < 0 ? 'north' : 'south') : (dx > 0 ? 'east' : 'west');
      };
      const seen = new Map<string, string[]>();
      for (const st of sts) {
        const nm = (st.name ?? 'furnishing').trim().toLowerCase();
        const base = st.id.replace(/:[a-c]$/, '');
        let best: { name: string; d: number } | null = null;
        for (const f of features) {
          if (f.base === base || f.name === nm) continue;
          const d = Math.hypot(f.x - st.pos.x, f.z - st.pos.z);
          if (d <= 3.2 && (!best || d < best.d)) best = { name: f.name, d };
        }
        const sd = side(st.pos.x, st.pos.z);
        const label = best
          ? `the ${nm} by the ${best.name}`
          : sd ? `the ${nm} on the ${sd} side` : `the ${nm} in the middle of the room`;
        out.set(st.id, label);
        seen.set(label, [...(seen.get(label) ?? []), st.id]);
      }
      // Alike? Tell them apart by the side they stand on (or their order).
      for (const [label, ids] of seen) {
        if (ids.length < 2) continue;
        ids.forEach((id, i) => {
          const st = sts.find((s) => s.id === id);
          const sd = st ? side(st.pos.x, st.pos.z) : null;
          out.set(id, sd && !label.includes(` ${sd} `) ? `${label}, ${sd}` : `${label} (${i + 1})`);
        });
      }
      return out;
    };
    /** The folio's stations, labelled: one entry per furnishing a posture
     *  may take, at its free place; none that someone else holds whole. */
    const folioStations = (): (FolioStation & { label: string })[] => {
      const picked: { at: Station; st: Station; verbs: string[] }[] = [];
      for (const st of spots?.all ?? []) {
        if (!host.stationHere(st) || /:[b-c]$/.test(st.id)) continue;
        if (st.kind === 'cradle' || host.babeIn?.(st)) continue;
        const verbs = stationVerbs(st);
        if (!verbs.length) continue;
        const at = freePlaceOn(st);
        if (!at) continue;
        picked.push({ at, st, verbs });
      }
      const labels = spatialLabels(picked.map((p) => p.st));
      // No room frame to place them by (the street): alike furnishings are counted - "the bench",
      // "the second bench" ... "bench 6" - never several rows all "the bench" (carbon-C28). A
      // unique one, or one the room's places told apart, stays as it was.
      const ORDINAL = ['', '', 'second', 'third', 'fourth', 'fifth'];
      const plain = (st: Station): string => (st.name ?? 'furnishing').toLowerCase();
      const alike = new Map<string, number>();
      for (const { st } of picked) {
        if (!labels.has(st.id)) alike.set(plain(st), (alike.get(plain(st)) ?? 0) + 1);
      }
      const nth = new Map<string, number>();
      return picked.map(({ at, st, verbs }) => {
        let label = labels.get(st.id);
        if (label === undefined) {
          const nm = plain(st);
          const n = (nth.get(nm) ?? 0) + 1;
          nth.set(nm, n);
          label = (alike.get(nm) ?? 0) < 2 || n === 1 ? `the ${nm}`
            : n < ORDINAL.length ? `the ${ORDINAL[n]} ${nm}` : `${nm} ${n}`;
        }
        return { id: at.id, name: st.name ?? 'a furnishing', label, verbs };
      });
    };
    /**
     * PICK IN THE ROOM (6B): while the folio's "Where?" ask is open, a left
     * click on a furnishing whose verbs meet the ask's answers it — the
     * mirror of the rail's person pick. Escape, or the folio's cancel,
     * disarms it.
     */
    let stationPick: { verbs: string[]; onPick: (id: string, label: string) => void } | null = null;
    const cancelStationPick = (): void => {
      stationPick = null;
      highlightStation(null);
    };
    const onPickEscape = (e: KeyboardEvent): void => {
      if (e.key === 'Escape' && stationPick) cancelStationPick();
    };
    window.addEventListener('keydown', onPickEscape, true);
    /** Answer an armed pick from a clicked furnishing. True = answered. */
    const answerStationPick = (clicked: Station): boolean => {
      const pick = stationPick;
      if (!pick || !host.stationHere(clicked)) return false;
      const verbs = stationVerbs(clicked);
      if (!verbs.some((v) => pick.verbs.includes(v))) return false;
      const at = freePlaceOn(clicked);
      if (!at) {
        ctx.ui.pushEvent('(Someone already has it.)');
        return true;
      }
      const label = folioStations().find((s) => s.id === at.id)?.label
        ?? `the ${(clicked.name ?? 'furnishing').toLowerCase()}`;
      cancelStationPick();
      pick.onPick(at.id, label);
      return true;
    };
    const folioHere: FolioProvider = {
      stations: folioStations,
      // the tier's own places (Walk to..., a command's go) and the souls a Fetch may name
      ...host.folio,
      /** The floor indoors, the ground under the open sky: the "Where?" ask's own word. */
      groundNoun: () => host.groundNoun(),
      /** Hover a place in the "Where?" ask: the ring on its furnishing. */
      highlightStation: (id: string | null): void => {
        highlightStation(id ? (spots?.all.find((s) => s.id === id) ?? null) : null);
      },
      pickStation: (verbs: string[], onPick: (id: string, label: string) => void): void => {
        stationPick = { verbs, onPick };
      },
      cancelPickStation: (): void => cancelStationPick(),
      /** The Body… tile: the body wheel, anchored on the panel's element. */
      openBodyWheel: (anchor: HTMLElement): void => {
        const r = anchor.getBoundingClientRect();
        openBodyRing(Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2), 'Body');
      },
      /** The Action tile (wheel poses): the person wheel on whoever is in the
       *  talk — one soul opens their wheel at once, several open a ring of
       *  them first. Only souls with a body on show can be acted upon. */
      openActionWheel: (anchor: HTMLElement): void => {
        const r = anchor.getBoundingClientRect();
        const x = Math.round(r.left + r.width / 2);
        const y = Math.round(r.top + r.height / 2);
        const who = ctx.ui.dialogue.members
          .filter((m) => host.isLive(m.cid))
          .map((m) => ({ id: m.cid, name: m.name }));
        if (who.length === 0) {
          // (the road, no rider of the column in the talk - a toll keeper at his bar: the Action
          // tile is the talk's own Offer drawer, as where no tier lends a wheel; carbon-C06)
          const first = ctx.ui.dialogue.members[0];
          if (!engine && first) {
            openParleyTab(ctx.ui, 'offer', first.cid);
            return;
          }
          ctx.ui.pushEvent('(There is no one near enough to act upon.)');
          return;
        }
        if (who.length === 1) {
          ctx.ui.radial.show(x, y, who[0].name, withOrders(who[0], personWheelItems(who[0], personDeps(who[0])), x, y));
          return;
        }
        ctx.ui.radial.show(x, y, 'Whom?', who.map((n) => ({
          label: n.name, icon: 'embrace',
          sub: withOrders(n, personWheelItems(n, personDeps(n)), x, y),
        })));
      },
    };
    // THE ROAD'S Body… IS THE TALK'S OWN DO DRAWER (w2+3 review carbon-C06): with no body engine
    // the ring would drop his own body's verbs (Drink, Eat, Dress, an Emote), and the drawer is
    // also where "The wheel…" reaches a toll keeper's Toll ring (RoadEvents' composeHandler) -
    // the ring itself stays a tile away, behind that same "The wheel…" (composeHere, below).
    if (!engine) delete folioHere.openBodyWheel;
    ctx.ui.dialogue.folio = folioHere;
    scene.onDisposeObservable.add(() => {
      if (ctx.ui.dialogue.folio === folioHere) ctx.ui.dialogue.folio = {};
      window.removeEventListener('keydown', onPickEscape, true);
      stationPick = null;
      // A wheel or a menu left up over the switch belongs to this scene's closures: it goes with
      // it, never over the next tier (w2+3 review neon-C17).
      ctx.ui.radial.hide();
      ctx.ui.contextMenu.hide();
      highlightDisc = null;
    });

    // THE BODY RING (the composer epic; action surfaces): your own body's
    // verbs at the root, then someone, then something — every soul and every
    // furnishing of the room (past the ring's room, the tail folds behind
    // More…; it used to stop at seven and drop the rest). In a parley every
    // leaf arms a chip; out of one it is done at once. The ⊕ composer and the
    // folio's Body… tile both open it.
    const openBodyRing = (x: number, y: number, title: string): void => {
      // (Without "Dress plainly": the ring is already full at twelve — the
      // self wheel itself, and the folio's Dress drawer, carry it.)
      const items: WheelItem[] = engine ? selfItems().filter((it) => it.label !== 'Dress plainly') : [];
      const people = host.nearPeople().filter((n) => host.isLive(n.id));
      if (people.length) {
        items.push({
          label: 'Someone…', icon: 'embrace',
          sub: people.map((n) => ({
            label: n.name, icon: 'embrace',
            sub: withOrders(n, personWheelItems(n, personDeps(n)), x, y),
          })),
        });
      }
      const sts = (spots?.all ?? [])
        .filter((s) => host.stationHere(s) && !/:[bc]$/.test(s.id));
      const floorWord = host.groundNoun() === 'ground' ? 'The ground' : 'The floor';
      const atFeet = (verb: 'sit' | 'lie'): void => {
        const pw = host.playerWisp;
        if (!pw) return;
        engine?.floorPose(verb, pw.anchor.x, pw.anchor.z);
      };
      // WALK TO... (walk-together): in a talk, walking is a chip.
      const walkPlaces = folioHere.walkPlaces?.() ?? folioHere.places?.() ?? [];
      if (ctx.ui.dialogue.inParley && walkPlaces.length) {
        items.push({
          label: 'Walk to…', icon: 'go-to',
          sub: walkPlaces.slice(0, 14).map((pl) => ({
            label: pl.name, icon: 'go-to',
            action: () => ctx.ui.dialogue.armToken(walkToken(pl.id, pl.name)),
          })),
        });
      }
      // A hall of four benches and three chairs read "Bench, Bench, Bench…"
      // under four identical dots: each furnishing now wears its kind's icon,
      // and a repeated name its count ("Bench 2") — hover still rings which.
      const KIND_ICON: Record<string, string> = {
        seat: 'chair', rest: 'lie-down', warm: 'warm', gaze: 'gaze', work: 'work',
        light: 'light-candle', stand: 'stand', cradle: 'lie-down',
      };
      const nameCount = new Map<string, number>();
      for (const st of sts) nameCount.set(st.name ?? '', (nameCount.get(st.name ?? '') ?? 0) + 1);
      const nameSeen = new Map<string, number>();
      const stLabel = (st: Station): string => {
        const nm = st.name ?? 'a furnishing';
        if ((nameCount.get(st.name ?? '') ?? 0) < 2) return nm;
        const k = (nameSeen.get(nm) ?? 0) + 1;
        nameSeen.set(nm, k);
        return `${nm} ${k}`;
      };
      const doorItems: WheelItem[] = (folioHere.doors?.() ?? []).flatMap((d) => {
        const sub: WheelItem[] = [];
        const bar: WheelItem = {
          label: 'Bar the door', icon: 'door', disabled: !d.canBar,
          hint: !d.canBar ? 'the bar is on the other side' : undefined, action: () => d.act('bolt_door'),
        };
        if (d.state === 'open') sub.push({ label: 'Close the door', icon: 'door', action: () => d.act('close_door') }, bar);
        else if (d.state === 'closed') sub.push({ label: 'Open the door', icon: 'door', action: () => d.act('open_door') }, bar);
        else if (d.state === 'barred' && d.bolt === 'yours') sub.push({ label: 'Unbar the door', icon: 'door', action: () => d.act('unbolt_door') });
        return sub.length ? [{ label: `Door › ${d.name}`, icon: 'door', sub }] : [];
      });
      if (sts.length || doorItems.length || engine) items.push({   // (the road: no furniture, no floor - no empty wedge)
        label: 'Something…', icon: 'sit',
        sub: [
          ...doorItems,
          ...sts.map((st) => ({
            label: stLabel(st),
            icon: KIND_ICON[st.kind] ?? furnishingIcon(st.name ?? ''),
            onHover: (on: boolean) => highlightStation(on ? st : null),
            sub: objectWheelItems(st),
          })),
          ...(engine ? [{
            label: floorWord, icon: 'sit',
            sub: [
              { label: 'Sit here', icon: 'sit', action: () => atFeet('sit') },
              { label: 'Lie here', icon: 'lie-down', action: () => atFeet('lie') },
            ],
          }] : []),
        ],
      });
      ctx.ui.radial.show(x, y, title, items);
    };
    const composeHere = (): void => {
      openBodyRing(
        Math.round(window.innerWidth / 2),
        Math.round(window.innerHeight / 2),
        'Compose');
    };
    ctx.ui.dialogue.composeHandler = composeHere;
    // (a scene gone takes its ring with it: the next tier sets its own, or the folio's own Do opens)
    scene.onDisposeObservable.add(() => {
      if (ctx.ui.dialogue.composeHandler === composeHere) ctx.ui.dialogue.composeHandler = null;
    });

    onMiddleClick(scene, (ev, pick) => {
      if (host.spotlightMode) return;
      ctx.ui.contextMenu.hide();
      const mNpc = host.pickPerson(pick);
      const mStation = host.pickStation?.(pick) ?? null;
      const mSelf = host.pickSelf(pick);
      if (mNpc) openPersonWheel(ev.clientX, ev.clientY, mNpc);
      // ONE list in and out of a parley (objectWheelItems arms chips there).
      else if (mStation) openObjectWheel(ev.clientX, ev.clientY, mStation);
      else if (mSelf && engine) openSelfWheel(ev.clientX, ev.clientY);
    });

    // ---- the right-click's shared branches (each tier's own handler calls them in its order) ----
    /** A SOUL'S CARD: the world and his standing with them. */
    const personMenu = (liveNpc: { id: string; name: string }, x: number, y: number):
    { title: string; header: MenuHeader; items: MenuItem[] } => {
      const items: MenuItem[] = [];
        // THE PERSON'S CARD (action surfaces, 2026-10-04): the world and
        // your standing with them — the walk over, the talk, an order, the
        // body (Gestures…), the red hand on a soul NOT in your talk, and
        // their card. The drama verbs live on the parley's Matters tab now;
        // "Request they follow" and the page's errands are Command chips.
        const rNpc = host.row(liveNpc.id);
        const shape = host.isShape?.(liveNpc.id) ?? false;
        const inTalk = ctx.ui.dialogue.isOpen && ctx.ui.dialogue.hasMember(liveNpc.id);
        const header: MenuHeader = {
          // A shape in the dark has no face to show (nor a fetch to make).
          portrait: shape ? null : ctx.api.portraitUrl(liveNpc.id, 'avatar'),
          icon: 'face',
          state: inTalk ? 'In your talk'
            : host.carryingLabel?.(liveNpc.id)
            ?? (rNpc?.following_you ? 'Walks with you'
            : rNpc?.leading_you ? 'Leads you'
            : rNpc?.serves_you ? 'Your page'
            : (shape ? null : (rNpc?.posture_line ?? (rNpc?.met ? rNpc?.activity : null) ?? null))),
        };
        // A talk you are already in is a talk you ADD to. Opening a second
        // conversation over the first silently abandoned it (the box was
        // re-titled, the transcript wiped, and the old partner went on
        // answering under the new name) — so mid-parley the offer is to call
        // them over. Take your leave first to speak with someone apart.
        if (ctx.ui.dialogue.isOpen && !ctx.ui.dialogue.hasMember(liveNpc.id)) {
          items.push({
            label: 'Bring them into the talk', icon: 'voice', group: 'talk',
            action: () => inviteToParley(ctx.ui, ctx.api, liveNpc),
          });
        } else if (!ctx.ui.dialogue.isOpen) {
          // the tier's own way into a talk (keep: Speak with them; street: Parley, Hail)
          items.push(...extras({ kind: 'person', slot: 'open', npc: liveNpc }));
        }
        // ...its own way up to them and its counters (keep: Approach; street: a stall, the market's warden)
        items.push(...extras({ kind: 'person', slot: 'talk', npc: liveNpc }));
        // GIVE AN ORDER: the parley's Command tab, To = them — opening the
        // talk first (the walk over, then the talk) when none stands.
        if (host.present) {
          items.push({
            label: 'Give an order…', icon: 'sceptre', group: 'talk',
            action: () => openTabOn(liveNpc, 'command'),
          });
          // GOSSIP… (The Word W4c): the talk, opened on what you know to
          // tell - the deeds, each with Tell - and Ask about….
          if (!shape) {
            items.push({
              label: 'Gossip…', icon: 'voice', group: 'talk',
              action: () => openTabOn(liveNpc, 'asks'),
            });
          }
        }
        // the tier's own trade with them (keep: dice at the table, the keeper's wares)
        items.push(...extras({ kind: 'person', slot: 'trade', npc: liveNpc }));
        if (!shape && host.present) items.push(...(host.infantPersonItems?.(liveNpc) ?? []));
        // ...and its own walks beside them (street: Walk over, Follow them)
        items.push(...extras({ kind: 'person', slot: 'walk', npc: liveNpc }));
        // The body's verbs live on the GESTURE WHEEL (middle-click them, or
        // this pointer): bow, a turn of the shoulder, a slap, an offer.
        items.push({
          label: 'Gestures…', icon: 'bow', group: 'body',
          action: () => openPersonWheel(x, y, liveNpc),
        });
        // The reverse tail: they follow YOU (agreed in parley) — release them.
        // A silent release, no talk turn (the review's decision 15).
        if (host.present && rNpc?.following_you) {
          items.push({
            label: 'Bid them stay', icon: 'as-you-were', group: 'body',
            action: () =>
              releaseFollow(ctx.ui, ctx.api, { id: liveNpc.id, name: liveNpc.name }, () =>
                host.refresh(),
              ),
          });
        }
        // THE RED HAND — on a soul NOT in your talk only: one who is in it is
        // reached by the parley's Attempt chips (Lift their purse, Plant
        // something, Bite), whose dice and reply play in the talk. A fight is
        // the action wheel's Combat ring (Epic B), talk or no talk.
        if (host.present && !inTalk) {
          // A witness who caught the hand answers NOW (action surfaces): the
          // crime endpoints return the confrontation, handed to the same
          // door a caught skulk takes.
          const caught = (c: EntryEvent | null | undefined): void => {
            if (c) host.caught(c);
          };
          const handoffFight = (ef: FightResult | FightState | null | undefined): boolean => {
            if (!ef) return false;
            if ('ok' in ef) ctx.ui.fight.apply(ef);
            else if ('fight_id' in ef) {
              const me = Object.values(ef.fighters ?? {}).find((f) => f.is_player);
              ctx.ui.fight.apply({
                ok: true, state: ef, lines: ef.log ?? [], ended: !!ef.ended,
                player_died: !!(ef.ended && me?.dead),
              });
            } else void ctx.ui.fight.sync();
            return true;
          };
          // The red hand (justice M2), folded under one branch (The Stage
          // M5 clutter law): the menu stays readable, the knives keep.
          const underhanded: MenuItem[] = [];
          underhanded.push({
            label: 'Slip a hand to their purse', icon: 'hand',
            action: () =>
              void (async () => {
                try {
                  const r = await ctx.api.crimePickpocket(liveNpc.id);
                  for (const line of (r.events ?? []).reverse()) ctx.ui.pushEvent(line);
                  if (!r.ok && r.reason) ctx.ui.pushEvent(`(${r.reason}.)`);
                  if (r.ok && !r.seen) ctx.ui.pushEvent(`(${r.taken_d ?? 0}d, quietly.)`);
                  if (!handoffFight(r.escalated_fight)) caught(r.caught);
                } catch {
                  ctx.ui.pushEvent('(Your nerve fails you.)');
                }
              })(),
          });
          // ("Draw steel on them" is RETIRED — Epic B, 2026-10-28: drawing
          // steel is the action wheel's Combat › Draw, a fight on the engine.
          // api.crimeMurder stays declared, unused.)
          // VAMPIRES (V3): the lord's own hidden nature, from the roster's
          // player (R7) — never shown to a mortal. One bite resolution on
          // the server (crime_actions.bite); the reply is handled as the
          // murder's is, then the roster refreshes (a death, a turning).
          if (host.player()?.is_vampire) {
            // V9: EVERY BITE ROLLS, AND PLAYS IN A PARLEY. The Bite attempt
            // is armed at the chosen stake and sent at once (an empty send
            // is a silent deed), so the dice, the outcome and their reply
            // play in the talk exactly as the Attempt chip's do — opening
            // one with them, or drawing them into the one already open.
            const biteInParley = (kind: 'drain' | 'kill' | 'turn'): void => {
              const stake = BITE_STAKES.find((s) => s.key === kind)?.label ?? kind;
              const send = (): void => ctx.ui.dialogue.sendDeedNow({
                verb: 'attempt', ctype: 'bite', stake: kind, target_cid: liveNpc.id,
                label: `Bite ${liveNpc.name} › ${stake.replace(/^⚠\s*/, '').toLowerCase()}`, warn: true,
              });
              if (ctx.ui.dialogue.isOpen) {
                if (ctx.ui.dialogue.hasMember(liveNpc.id)) {
                  send();
                  return;
                }
                void ctx.api.parleyInvite(liveNpc.id, ctx.ui.dialogue.members.map((m) => m.cid))
                  .then((r) => {
                    if (scene.isDisposed || !ctx.ui.dialogue.isOpen) return;
                    if (r.roster) ctx.ui.dialogue.setRoster(r.roster);
                    send();
                  })
                  .catch(() => ctx.ui.pushEvent('(They are out of reach while you speak with another.)'));
                return;
              }
              host.approachTalk(liveNpc, send, { noGreeting: true });
            };
            // Only a sleeper with nobody else awake — whom no parley can
            // open on — is bitten straight from the menu (the server's
            // automatic success); it answers `need_parley` for anyone else.
            const feed = (kind: 'drain' | 'kill' | 'turn'): void =>
              void (async () => {
                try {
                  const r = await ctx.api.crimeBite(liveNpc.id, kind);
                  // (a scene left while the bite was asked: no talk opens on its bodies, and no
                  // deed is sent into another's - w2+3 review neon-C16)
                  if (scene.isDisposed && r.need_parley) return;
                  if (r.need_parley) {
                    biteInParley(kind);
                    return;
                  }
                  if (r.narration) ctx.ui.pushEvent(r.narration);
                  for (const line of (r.events ?? []).reverse()) ctx.ui.pushEvent(line);
                  if (!r.ok && r.reason) ctx.ui.pushEvent(`(${r.reason}.)`);
                  if (r.needs) ctx.ui.hud.setNeeds(r.needs);
                  if (handoffFight(r.escalated_fight)) return;
                  if (r.ok && !scene.isDisposed) host.refresh();
                } catch {
                  ctx.ui.pushEvent('(The hunger waits.)');
                }
              })();
            // A failed bite bars the next for a day: the entry stays,
            // barred, with the hours left (the server refuses it too).
            const barredH = host.player()?.bite_barred_hours ?? 0;
            underhanded.push(barredH > 0
              ? {
                label: 'Feed on them…',
                disabled: true,
                hint: `your last bite failed — ${barredH}h before you can try again`,
                action: () => undefined,
              }
              : {
                label: 'Feed on them…',
                sub: [
                  { label: 'Drink, and let them live', action: () => feed('drain') },
                  {
                    label: '⚠ Drink them dry',
                    warn: 'Irreversible — drains them to death.',
                    action: () => feed('kill'),
                  },
                  {
                    label: '⚠ Make them as you are',
                    warn: 'Irreversible — turns them into a vampire.',
                    action: () => feed('turn'),
                  },
                ],
              });
          }
          underhanded.push({
            label: 'Plant something on them…', icon: 'sneak',
            action: () =>
              void (async () => {
                try {
                  const inv = await ctx.api.inventory('player');
                  const carry = inv.items.slice(0, 8);
                  if (!carry.length) {
                    ctx.ui.pushEvent('(You carry nothing worth planting.)');
                    return;
                  }
                  if (ctx.ui.dialogue.isOpen || scene.isDisposed) return;
                  ctx.ui.dialogue.openChoice(liveNpc.name);
                  ctx.ui.dialogue.addNarration('What leaves your sleeve?');
                  ctx.ui.dialogue.setChips([
                    ...carry.map((it) => ({
                      label: it.name,
                      onPick: () =>
                        void (async () => {
                          ctx.ui.dialogue.close();
                          try {
                            const r = await ctx.api.crimePlant(it.id, liveNpc.id);
                            for (const line of (r.events ?? []).reverse())
                              ctx.ui.pushEvent(line);
                            if (!r.ok && r.reason) ctx.ui.pushEvent(`(${r.reason}.)`);
                            caught(r.caught);
                          } catch {
                            ctx.ui.pushEvent('(Your nerve fails you.)');
                          }
                        })(),
                    })),
                    { label: 'Keep your hands to yourself', onPick: () => ctx.ui.dialogue.close() },
                  ]);
                } catch {
                  ctx.ui.pushEvent('(Your satchel defeats you.)');
                }
              })(),
          });
          items.push({ label: 'Underhanded…', icon: 'sneak', group: 'red', sub: underhanded });
        }
        // A SHAPE IN THE DARK keeps its secrets (the room lighting epic): no
        // card for a body you cannot put a name to until you hear the name —
        // or a voice you know (doors WP4: IDENTITY, not sight; the server
        // blanks the card's live dress and bearing). The talk stays open
        // ("Speak with them" above) — that is how you hear it.
        if (shape) {
          items.push({ label: TOO_DARK_TO_MAKE_OUT, disabled: true, group: 'card' });
        } else items.push({
          label: 'Dossier', icon: 'scroll', group: 'card',
          action: () =>
            void (async () => {
              ctx.ui.card.showLoading(liveNpc.name);
              try {
                // From a BODY: via=scene — the server refuses a soul he
                // cannot put a name to (doors review 2026-09-28).
                const dossier = await ctx.api.dossier(liveNpc.id, { via: 'scene' });
                // (the switch closed the card: a scene left meanwhile pops nothing over the next)
                if (scene.isDisposed) return;
                ctx.ui.card.showDossier(dossier);
              } catch (err) {
                // (a scene left meanwhile: the switch closed this card; never close the next's)
                if (!scene.isDisposed) ctx.ui.card.close();
                if ((err as { status?: number }).status === 409) {
                  ctx.ui.pushEvent(`(${TOO_DARK_TO_MAKE_OUT}.)`);
                  return;
                }
                // Never swallow this silently: a render fault in the card
                // would read as "the dossier flashed and closed" with no
                // trace anywhere. The parley door logs the same way.
                console.error(`${host.logTag} dossier failed:`, err);
              }
            })(),
        });
      return { title: liveNpc.name, header, items };
    };
    /** A FURNISHING right-clicked: its wheel at the cursor. */
    const stationClick = (x: number, y: number, station: Station): void => {
        // THE FURNISHING'S VERBS LIVE ON THE GESTURE WHEEL now (the
        // dedup law: one menu per kind of thing). A right-click on a
        // furnishing you can reach simply opens the wheel at the cursor —
        // everything it offered before (the board's UI doors, the altar's
        // prayer, the act-lane verbs, the bed's second place) is a wedge.
        if (host.present) {
          openObjectWheel(x, y, station);
          return;
        }
        try {
          ctx.ui.pushEvent(`(You study ${host.placeName()} from afar — travel there to walk its halls.)`);
        } catch (err) {
          console.error(`${host.logTag} remote station pushEvent failed:`, err);
        }
        return;
    };
    /** HIMSELF right-clicked: the self wheel. */
    const selfClick = (x: number, y: number): void => {
      if (!engine) return;
        try {
          openSelfWheel(x, y);
        } catch (err) {
          console.error(`${host.logTag} openSelfWheel onRightClick failed:`, err);
        }
        return;
    };
    /** A BODY right-clicked (on-foot P2.2b: corpses.menuItems). */
    const bodyMenu = (bd: { cid: string; name: string }): { title: string; items: MenuItem[] } => {
      const items: MenuItem[] = [];
        // A BODY (Epic B): search it, or have it carried to the chapel. The
        // server lists only the unburied, so there is no buried body to ask.
        const title = `The body of ${bd.name}`;
        if (host.present && corpses) {
          items.push(...corpses.menuItems(bd));
        }
      return { title, items };
    };
    /** THE GROUND UNDER THE POINTER: the tier's walk there, then sit or lie right here - only
     *  where he truly stands (never a look from afar, nor a spotlight on another room: the guard
     *  the keep's chest keeps too) - then the tier's own (the keep's wild deeds and search). */
    const groundItems = (px: number, pz: number): MenuItem[] => {
      const items: MenuItem[] = [];
      const walk = host.walkHere?.(px, pz);
      if (walk) items.push(walk);
      if (host.present && !host.spotlightMode) {
        if (engine) {
          // THE BARE FLOOR (6C): sit or lie right here — walked to and done
          // out of a talk, the floor chip in one.
          items.push({
            label: 'Sit here', icon: 'sit', group: 'floor',
            action: () => engine.floorPose('sit', px, pz),
          });
          items.push({
            label: 'Lie here', icon: 'lie-down', group: 'floor',
            action: () => engine.floorPose('lie', px, pz),
          });
        }
        items.push(...extras({ kind: 'ground', x: px, z: pz }));
      }
      return items;
    };
    /** A left click while the folio's "Where?" stands: a furnishing (the tier's own pick) answers
     *  it. True = answered. */
    const answerPickAt = (pick: PickingInfo | null): boolean => {
      if (!stationPick) return false;
      const st = host.pickStation?.(pick) ?? null;
      return !!st && answerStationPick(st);
    };

    return {
      highlightStation, armPersonToken, openTabOn, personDeps, openPersonWheel, withOrders,
      consumeDeed, prayAt, seatParts, seatItems, stationItems, wheelOf, objectWheelItems,
      openObjectWheel, markSelfWheel, readWardrobeLast, selfDeps, selfItems, openSelfWheel,
      folio: folioHere, openBodyRing, answerPickAt, personMenu, stationClick, selfClick, bodyMenu,
      groundItems, ailingLine,
    };
}

export type TierActions = ReturnType<typeof mountTierActions>;
