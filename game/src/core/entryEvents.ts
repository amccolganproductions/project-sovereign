/**
 * SOMEONE CAME TO HIM - the ONE entry-event handler (on-foot P1.3, review R2; swarm S4.1).
 *
 * The server stages an arrival - a soul walking up with her business, the morning valet, a
 * drama he walked in on, a witness who caught him skulking - and hands it to the client once,
 * as `entry_event` (GET /api/room; /life carries the same field once the backend's
 * consume_entry_event serves the street). This was InteriorTier's alone, so outdoors every
 * walk-up was a toast ("Alice approaches you.") and then nobody came. Moved here unchanged in
 * behaviour: every guard below and its comment is the keep's. The tier lends only its bodies
 * and its place (EntryTier); the talk itself is core/parley's. Never a server parley the
 * client did not open: every path here opens (or joins) the box on the event's own soul.
 */
import type { BackendAPI, EntryEvent } from '../net/BackendAPI';
import type { UIOverlay } from '../ui/UIOverlay';
import type { Vector3 } from '@babylonjs/core';
import { cleanSpeech } from '../sim/speech';
import { wardrobePanel } from '../ui/WardrobePanel';
import { followMode } from './followMode';
import { closeActiveParley, openerInActiveParley } from './parley';

/** The longest a walk-up's words wait on its feet (bug inbox 11-03: a hung walk silenced her for good). */
const WALK_UP_CAP_MS = 30_000;

/** What carries an entry event: the keep's room read, the street's life read. */
export interface EntrySource {
  entry_event?: EntryEvent | null;
  /** The node the read stood him in (the room; absent on the street). */
  player_room?: string;
}

type Hailed = Awaited<ReturnType<BackendAPI['hail']>>;

/** What a tier lends the handler: its bodies and its place. */
export interface EntryTier {
  ui: UIOverlay;
  api: BackendAPI;
  /** Events play (not a spotlight tour, the app ready). */
  ready(): boolean;
  /** The tier's scene is gone. */
  disposed(): boolean;
  /** The place a read stood him in (the room of that read; the street itself). */
  placeOf(r: EntrySource | null): string | undefined;
  /** The place he stands in NOW, not the last applied read's. */
  placeNow(): string | undefined;
  /** Every soul an event stages is stamped (body authority: a turn's later read waits). */
  stampJoiner(cid: string | null | undefined): void;
  /** Halt the lord's stride the moment the event arrives. */
  stopWalking(): void;
  /** Name the soul a closing box's own return must leave alone (the keep's valet shadow). */
  nameBeat(cid: string | null): void;
  /** Open the talk the SERVER staged (greeting none, continuing its parley). */
  talkTo(npc: { id: string; name: string }): Promise<void> | void;
  /** Turn a body (and the lord, when lordToo) for the opening. */
  openingFace(cid: string, lordToo?: boolean): void;
  /** Walk her up to the lord (resolves when she stands before him, or cannot). */
  walkUpToPlayer(cid: string, wasPresent?: boolean): Promise<void>;
  npcAnchor(cid: string): (() => Vector3 | null) | null;
  /** Caught AND named: a stranger's flame reforms into her figure. */
  reformCaught(cid: string, h: Hailed): void;
  /** A choice box closed with nothing begun: the tier's people settle. */
  afterChoice(): void;
  /** Re-read the tier's people now. */
  refreshPeople(): void;
}

export interface EntryEvents {
  handleEntryEvent(r: EntrySource | null, presentBefore?: ReadonlySet<string>): void;
  handleCaughtSneaking(ev: EntryEvent): void;
}

export function createEntryEvents(a: EntryTier): EntryEvents {
  const ctx = { ui: a.ui, api: a.api };
  // A newer event that OPENS a box stales every earlier one (entryStale).
  let entryEventSeq = 0;

  const handleEntryEvent = (r: EntrySource | null, presentBefore?: ReadonlySet<string>): void => {
    if (!a.ready()) return;
    const ev = r?.entry_event;
    if (!ev) return;
    // THE CRY WITHOUT A FACE (on-foot P3.10, R-W3 #8): the hue raised and running (main's hue block,
    // `npc_id: ""`) has no soul to walk up or talk to - so no talk opens on nobody, none he is in
    // closes, his stride and his lead go on, and no open talk's event is staled (entryEventSeq
    // untouched). The cry is told: in the feed, and in the talk if a box is open. (`seized` is a
    // soul - the guard who ran him down - and keeps the generic path below: the keep's behaviour.)
    if (ev.kind === 'hue_running') {
      if (ev.narration) {
        ctx.ui.pushEvent(`(${ev.narration})`);
        if (ctx.ui.dialogue.isOpen) ctx.ui.dialogue.addNarration(ev.narration);
      }
      return;
    }
    // Every soul this event stages: the caller, a fetched companion, a
    // whole table (round 2: a near companion is never walked, so unstamped).
    a.stampJoiner(ev.npc_id);
    a.stampJoiner(ev.companion_id);
    for (const p of ev.participants ?? []) a.stampJoiner(p.id);
    const startRoom = a.placeOf(r);
    // An interrupted lead is cancelled outright — there is no auto-resume.
    if (followMode.target) {
      followMode.stop('interrupted');
    }
    if (ev.kind === 'caught_sneaking') {
      ++entryEventSeq;
      handleCaughtSneaking(ev);
      return;
    }
    // Cancel-on-move: halt the player's stride the moment an entry event
    // arrives. stopWalking() calls claimWalk() which bumps walkEpoch, so
    // walkIsCurrent(token) in walkToRoomAndEnter fails and every remaining
    // leg is abandoned, while endRoute({inPlace:true}) freezes the mesh.
    // Without this, the walking player walked right past intercepting NPCs
    // and couriers, dropping parleys mid-stride as (You part ways mid-word).
    a.stopWalking();
    if (ev.kind === 'drama') {
      ++entryEventSeq;
      handleDramaScene(ev);
      return;
    }
    // A WALK-UP NEVER STEALS AN OPEN TALK (bug inbox 20261130-005113, -010259). This closed
    // the box and re-opened it on the newcomer: the line the lord was typing to Hild went to
    // Godric, and Godric's opening printed after his reply. The server holds a walk-up back
    // while his box is open (main._box_holds_lord); one that raced past it JOINS the talk -
    // the box, its own soul and the pen stay his, and his next line (to_npc is the box's
    // soul) draws her back into the server's circle (/api/chat's "addressed mid-parley").
    // !isEnded (review Neon #1): an ENDED talk's frozen box is no talk to
    // join - the walk-up closes it and opens a live one, as before.
    const joinsTalk = ctx.ui.dialogue.isOpen && !ctx.ui.dialogue.inChoice
      && !ctx.ui.dialogue.isEnded
      && ev.kind === 'approach' && !ev.appointment;
    // A newer event that OPENS a box stales every earlier one; one that JOINS the open
    // talk does not - an earlier seeker's held first word in it still shows (review N5).
    const eventSeq = joinsTalk ? entryEventSeq : ++entryEventSeq;
    // The box's own souls and its To pick, as they stood before she joined: her turn's
    // roster (the server's circle, which may not hold them yet) must not evict them (C13).
    const keptMembers = joinsTalk
      ? ctx.ui.dialogue.members.filter((m) => m.cid !== ev.npc_id) : [];
    const keptTo = joinsTalk
      ? (ctx.ui.dialogue.lastSpeaker ?? keptMembers[0]?.cid ?? null) : null;
    if (joinsTalk) {
      ctx.ui.dialogue.addMember({ cid: ev.npc_id, name: ev.npc_name });
    } else if (ctx.ui.dialogue.isOpen) {
      // Closing the old parley runs flushPendingRefresh, which sends a
      // valet shadow back to his post. If HE is the one this new beat is
      // about, that return would fire half a frame before we ask him to
      // cross the room again — two lanes on one body. Name him first.
      a.nameBeat(ev.npc_id);
      // The old talk's whole close (its listeners, the tier's onEnded), the server's own end
      // already made (w1 review U11: a bare box close skipped them).
      if (!closeActiveParley({ serverKnows: true })) ctx.ui.dialogue.close();
      a.nameBeat(null);
    }
    // THE LORD'S APPOINTMENT OPENS (calendar epic P4). The server has
    // already seeded ONE parley with every attendee present; they are in
    // the room, so nobody walks up, and the lord called the meeting — HE
    // speaks first. So: no walk-up, no opening-line poll, no line made up
    // here. The talk opens on the whole table, with the narration.
    if (ev.appointment) {
      const table = ev.participants?.length
        ? ev.participants
        : [{ id: ev.npc_id, name: ev.npc_name }];
      void a.talkTo({ id: table[0].id, name: table[0].name });
      // The table turns to the lord who called it; he, to the first of them.
      table.forEach((p, i) => a.openingFace(p.id, i === 0));
      if (table.length > 1) {
        ctx.ui.dialogue.setRoster(table.map((p) => ({ cid: p.id, name: p.name })));
      }
      if (ev.narration) ctx.ui.dialogue.addNarration(ev.narration);
      window.dispatchEvent(new CustomEvent('sovereign:calendar-changed'));
      return;
    }
    if (!joinsTalk) void a.talkTo({ id: ev.npc_id, name: ev.npc_name });
    ctx.ui.dialogue.addNarration(ev.narration);
    if (ev.action) ctx.ui.dialogue.addNarration(`${ev.npc_name} — ${ev.action}`);
    // The box opens and the narration lands at once; the SPEECH waits for
    // the feet, so nobody addresses you from across the hall.
    const wasPresent = presentBefore?.has(ev.npc_id) === true;
    // BOUNDED: a walk that never resolves (a body hidden or blocked mid-route) used to hold her
    // words back for good - Hawise came over and said nothing (bug inbox 11-03). After
    // WALK_UP_CAP_MS she speaks from wherever she stands. Resolves true while the event is
    // still the box's (entryStale). A fetched soul brought home beside the page walks up too.
    const walked = (async (): Promise<boolean> => {
      const companionId = ev.companion_id;
      if (companionId && companionId !== ev.npc_id) {
        void a.walkUpToPlayer(companionId, presentBefore?.has(companionId) === true);
      }
      await Promise.race([
        a.walkUpToPlayer(ev.npc_id, wasPresent),
        new Promise<void>((r) => window.setTimeout(r, WALK_UP_CAP_MS)),
      ]);
      return !entryStale(ev, eventSeq, startRoom);
    })();
    if (ev.opener) {
      // SHE SPEAKS FIRST, IN THE TALK (PLAN_opener, user 11-30): no line was written for
      // her. Her turn is asked NOW, while she walks ("start writing the message during the
      // walk-up"), the pen held on the hourglass the whole while ("block the player from
      // being able to speak first"); her line shows when she stands before him. The
      // arrival's chips follow her line (N4: her turn's own chip bar would wipe them).
      // Joining: the box's souls ride her ask, admitted to the server's circle before her
      // word (review C7) - her turn's roster keeps them, and her leaving ends nothing of theirs.
      // The To pick stands only if he made one (pinning one he did not make is a pick he never
      // made); else the reply defaults to whom he was talking with.
      const keptPick = joinsTalk ? ctx.ui.dialogue.pickedAddressee : null;
      const out: { offeredLead?: boolean } = {};
      void (async () => {
        const spoke = await openerInActiveParley(ev.npc_id, {
          hold: walked, out,
          ...(joinsTalk ? { withMembers: keptMembers.map((m) => m.cid) } : {}),
        });
        // Still THIS talk (review N5: the player may have turned to another box meanwhile) -
        // and still his: a joiner who bowed out on her first word leaves the box's own souls
        // their talk and its To (round 3, C3: her leaving is not the box going stale).
        if (joinsTalk && sameTalk(eventSeq, startRoom) && !ctx.ui.dialogue.isEnded
            && (ctx.ui.dialogue.hasMember(ev.npc_id)
                || keptMembers.some((m) => ctx.ui.dialogue.hasMember(m.cid)))) {
          for (const m of keptMembers) ctx.ui.dialogue.addMember(m);
          if (keptPick && ctx.ui.dialogue.hasMember(keptPick)) ctx.ui.dialogue.setAddressee(keptPick);
          else if (keptTo && ctx.ui.dialogue.hasMember(keptTo)) ctx.ui.dialogue.noteSpeaker(keptTo);
        }
        if (await walked) finishEntryEvent(ev, eventSeq, startRoom, !!out.offeredLead, spoke);
      })();
    } else {
      void walked.then((ok) => { if (ok) finishEntryEvent(ev, eventSeq, startRoom); });
    }
  };

  /** The entry event is no longer the box's (N13, the guards pollApproachOpening kept):
   *  the scene went, the box closed, a newer event came, his walk-up's talk is gone (the lord
   *  turned to another - bug inbox 20261130-010259, Cerdic's line under Wulfrun's header), or
   *  he walked out of the room he was in. The room is the one he is in NOW, not the last
   *  APPLIED read's (bug inbox 20261120-215959: roster lags a threshold). The door and
   *  reception paths (eventSeq undefined) open or join a talk of their own. */
  const entryStale = (ev: EntryEvent, eventSeq?: number, startRoom?: string): boolean =>
    a.disposed()
    || !ctx.ui.dialogue.isOpen
    // her first word ended the talk ([farewell], leave_room): a frozen box takes no chips (N11)
    || ctx.ui.dialogue.isEnded
    || (eventSeq !== undefined
        && (eventSeq !== entryEventSeq || !ctx.ui.dialogue.hasMember(ev.npc_id)))
    || (startRoom !== undefined && a.placeNow() !== startRoom);

  /** The box is still the talk this entry event opened or joined - whether or not her own
   *  first word has since ended it or taken her out of it (round 3, C3). */
  const sameTalk = (eventSeq?: number, startRoom?: string): boolean =>
    !a.disposed() && ctx.ui.dialogue.isOpen
    && (eventSeq === undefined || eventSeq === entryEventSeq)
    && (startRoom === undefined || a.placeNow() === startRoom);

  /** A matter the walk-up put before him (a held docket card): a gilt deed line. */
  const putMatter = (ev: EntryEvent): void => {
    // A MATTER PUT BEFORE HIM (user, 2026-11-03: "is there a line that tells
    // if a matter, deed or news has been passed onto you? Like one of those
    // gold lines"): the walk-up delivered a held docket card - say so in the
    // talk, a gilt deed line, before anything else the arrival carries.
    const put = ev.matter_put;
    if (put && put.title && ctx.ui.dialogue.isOpen) {
      const t = put.title.trim().replace(/[.\s]+$/, '');
      if (t) ctx.ui.dialogue.addDeed(`A matter is put before you: ${t}.`);
    }
  };

  const finishEntryEvent = (
    ev: EntryEvent, eventSeq?: number, startRoom?: string, openerOfferedLead = false,
    openerSpoke = false,
  ): void => {
    // The walk took its time and the talk he walked up to is over or another's (bug inbox
    // 20261130-010259): his words, his matter and his offer belong to no box now.
    if (entryStale(ev, eventSeq, startRoom)) {
      // ...unless it is HER OWN first word that ended the talk or took her out of it (round
      // 3, C3): the box is still this talk's, so the matter she put stands and its
      // counterplay is asked again; only her arrival's chips have no one to answer now.
      if (ev.opener && openerSpoke && sameTalk(eventSeq, startRoom)) {
        putMatter(ev);
        if (!ctx.ui.dialogue.isEnded) ctx.ui.dialogue.refreshCounterplay();
      }
      return;
    }
    if (ev.speech) {
      const said = cleanSpeech(ev.speech);
      ctx.ui.dialogue.addSpeechLine(ev.npc_name, said);
      void ctx.ui.bubbles.say({
        id: ev.npc_id,
        name: ev.npc_name,
        text: said,
        anchor: a.npcAnchor(ev.npc_id),
      });
      ctx.ui.dialogue.refreshCounterplay();
    } else if (ev.opener) {
      // Her first line may have told word she carried (the server marks it told):
      // "Hear his news" must not linger over spent word (bug inbox 11-03).
      ctx.ui.dialogue.refreshCounterplay();
    }
    putMatter(ev);
    // "…shall I show you the way?" — the offer rides the beat, so the walk
    // to the council hall does not depend on a small model remembering to
    // emit [follow me] AND [go to X] in the first generated turn of a new
    // game. Accepting arms the real lead lane server-side and the client
    // tail, exactly as a spoken offer would.
    // Her first word drew lead chips of its own: they stand, never painted over (N11).
    if (ev.opener && openerOfferedLead) return;
    const offer = ev.lead_offer;
    if (offer) {
      ctx.ui.dialogue.setChips([
        {
          label: offer.label,
          onPick: () => {
            ctx.ui.dialogue.setChips([]);
            try {
              ctx.ui.dialogue.armToken({
                verb: 'follow',
                target_cid: offer.cid,
                label: offer.label,
                room_id: offer.room_id,
                room_name: offer.room_name,
              });
            } catch (err) {
              console.error('[interior] valet lead offer armToken failed:', err);
            }
          },
        },
        {
          label: 'Later',
          onPick: () => ctx.ui.dialogue.setChips([]),
        },
      ]);
      return;
    }
    // AN OFFICER'S ASK, RAISED IN PERSON (bug inbox 10-31) takes NO chips
    // of its own here (user 10-31: keep the normal route). The server raised
    // the ask and bumped the matters epoch before this event was returned,
    // so the talk's /api/parley/matters read lights the Asks tab with it; its
    // Matters button opens the docket's own page for it (ParleyMattersWindow,
    // the user's 10-22 design - a bare verb strip "said nothing of WHAT the
    // matter was"), and a choice there arms the `matter` token over the pen.
    // The morning valet (valet epic): the page woke you — the routine's
    // verbs ride as chips. Any spoken reply replaces them, the offerLead
    // way; "Help me dress" opens the wardrobe (the bedchamber passes the
    // server's wardrobe gate).
    if (ev.kind === 'valet') {
      ctx.ui.dialogue.setChips([
        {
          label: 'Rise',
          onPick: () => {
            ctx.ui.dialogue.setChips([]);
            try {
              ctx.ui.dialogue.armToken({ verb: 'stand', label: 'Rise' });
            } catch (err) {
              console.error('[interior] valet rise armToken failed:', err);
            }
          },
        },
        {
          // Parley mode: chosen garments arm a `dress` token over the pen so
          // the maid witnesses the beat on Send; Cancel/Esc keeps morning chips.
          label: 'Help me dress',
          onPick: () =>
            wardrobePanel().open(ctx.api, {
              mode: 'parley',
              left: document.body.classList.contains('parley-dock-left'),
              onArm: (worn, label) => {
                ctx.ui.dialogue.setChips([]);
                ctx.ui.dialogue.armToken({ verb: 'dress', worn, label });
              },
            }),
        },
        {
          label: 'What news?',
          onPick: () => {
            ctx.ui.dialogue.setChips([]);
            // Prefill, don't auto-send (The Stage M5): the words stay the
            // player's to shape before they go.
            ctx.ui.dialogue.prefillInput('What news of the morning?');
          },
        },
        {
          label: 'Go about your duties',
          onPick: () => {
            closeActiveParley();
          },
        },
      ]);
    }
  };

  // You walked in on something. NOTHING has begun: the server committed no
  // parley, wrote no history — the door is still swinging. Confront, or
  // slip away and keep what you saw.
  const handleDramaScene = (ev: EntryEvent): void => {
    if (ctx.ui.dialogue.isOpen) return; // never stomp a live conversation
    const target = ev.participants?.[0] ?? { id: ev.npc_id, name: ev.npc_name };
    if (!target.id) return;
    ctx.ui.dialogue.openChoice('A scene interrupted');
    ctx.ui.dialogue.addNarration(ev.narration);
    ctx.ui.dialogue.setChips([
      {
        label: `Confront ${target.name}`,
        onPick: () => {
          void (async () => {
            ctx.ui.dialogue.setChips([]);
            let name = target.name;
            try {
              const h = await ctx.api.hail(target.id); // materializes if masked
              if (h.name) name = h.name;
              // Caught AND named: the stranger's flame reforms into their figure.
              a.reformCaught(target.id, h);
            } catch {
              /* they stay a stranger; the confrontation happens anyway */
            }
            ctx.ui.dialogue.close();
            void a.talkTo({ id: target.id, name });
            ctx.ui.dialogue.addNarration(ev.narration);
            ctx.ui.dialogue.addNarration('(They know they are caught. Say your piece.)');
          })();
        },
      },
      {
        label: 'Slip away quietly',
        onPick: () => {
          ctx.ui.dialogue.close();
          ctx.ui.pushEvent('(You close the door on what you saw. It is yours to keep.)');
          a.afterChoice();
        },
      },
    ]);
  };

  // You were CAUGHT skulking, and the witness has decided what that
  // means. Three shapes arrive: they looked away (narration only), they
  // challenge you (face_them / slip_away chips — your move), or they
  // confront you outright (speech, no chips — you are already in it).
  const handleCaughtSneaking = (ev: EntryEvent): void => {
    // A red-hand deed answered after its scene was left (a switch mid-await): no box opens over
    // the next tier on the dead one's bodies - the catch is told in the feed (w2+3 review neon-C16).
    if (a.disposed()) {
      if (ev.narration) ctx.ui.pushEvent(`(${ev.narration})`);
      return;
    }
    const verbs = ev.verbs ?? [];
    if (verbs.includes('face_them')) {
      if (ctx.ui.dialogue.isOpen) return;
      ctx.ui.dialogue.openChoice('Caught');
      ctx.ui.dialogue.addNarration(ev.narration);
      if (ev.speech) ctx.ui.dialogue.addSpeechLine(ev.npc_name, cleanSpeech(ev.speech));
      ctx.ui.dialogue.setChips([
        {
          label: `Face ${ev.npc_name}`,
          onPick: () => {
            ctx.ui.dialogue.close();
            void a.talkTo({ id: ev.npc_id, name: ev.npc_name });
            ctx.ui.dialogue.addNarration('(You were seen. Say your piece.)');
          },
        },
        {
          label: 'Slip away without a word',
          onPick: () => {
            ctx.ui.dialogue.close();
            ctx.ui.pushEvent('(You leave the question hanging — and the rumor with it.)');
            a.afterChoice();
          },
        },
      ]);
      return;
    }
    if (ev.joined && ctx.ui.dialogue.isOpen) {
      // The catch came during a talk already open (action surfaces): the
      // server admitted the witness INTO it — closing and reopening would
      // tear down the talk under the lord. Say it, refresh the cast, and
      // let the witness speak their own first word.
      ctx.ui.dialogue.addNarration(ev.narration);
      a.refreshPeople();
      void openerInActiveParley(ev.npc_id);
      return;
    }
    if (ev.speech || ev.opener) {
      // Confrontation: the server already opened the parley.
      if (ctx.ui.dialogue.isOpen && !closeActiveParley({ serverKnows: true })) ctx.ui.dialogue.close();
      void a.talkTo({ id: ev.npc_id, name: ev.npc_name });
      ctx.ui.dialogue.addNarration(ev.narration);
      if (!ev.speech) {
        // No words were written with the catch (doors WP5 — no canned
        // voice): the witness speaks their own first word, now.
        void openerInActiveParley(ev.npc_id);
        return;
      }
      const said = cleanSpeech(ev.speech);
      ctx.ui.dialogue.addSpeechLine(ev.npc_name, said);
      void ctx.ui.bubbles.say({
        id: ev.npc_id,
        name: ev.npc_name,
        text: said,
        anchor: a.npcAnchor(ev.npc_id),
      });
      return;
    }
    // They chose not to see you. The narration is the whole scene.
    ctx.ui.pushEvent(`(${ev.narration})`);
  };

  return { handleEntryEvent, handleCaughtSneaking };
}
