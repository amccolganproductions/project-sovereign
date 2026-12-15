/**
 * THE RESTORED COMPANY - the ONE handler for the restore report (on-foot P1.5, R8; swarm S6.1).
 *
 * A reload with a talk open (saved mid-talk, or a page reloaded before a seeker's first word)
 * brings back `restored_company` (backend main.restored_company_for, shape documented there):
 * GET /api/room in the keep, and GET /life on its consuming read while the lord stands on those
 * grounds. This was InteriorTier's alone, so a lord saved mid-talk on a street reloaded with no
 * box while the server held the talk. Moved here unchanged in behaviour: every guard below and
 * its comment is the keep's. The tier lends its bodies' names and its talk door (RestoredTier);
 * the keep keeps its own strips (council, moot, swearing) and the door talk behind two hooks.
 *
 * (P3.8 owns the restored LEAD: `followMode.start` from this report's `leads` only - never from
 * presence's `leading_you`.)
 */
import type { BackendAPI, RoomPayload } from '../net/BackendAPI';
import type { UIOverlay } from '../ui/UIOverlay';
import { cleanSpeech } from '../sim/speech';
import { settings } from './settings';
import { endActiveParley, offerFadeInActiveParley, openerInActiveParley } from './parley';
import { followMode } from './followMode';

export type RestoredCompany = NonNullable<RoomPayload['restored_company']>;
type DoorRc = NonNullable<RestoredCompany['door_parley']>;

// Once per PAGE session, whichever tier reads first (module-scoped: a reload clears it).
let sessionRestoredCompanyOpened = false;

/** What a tier lends the handler. */
export interface RestoredTier {
  ui: UIOverlay;
  api: BackendAPI;
  /** Not now, and the session's one read is NOT spent (the keep's spotlight tour). */
  blocked(): boolean;
  /** The report's room is where this read stood him (the keep: its player_room). */
  sameScene(room: string): boolean;
  playerId(): string | null | undefined;
  playerName(): string | null | undefined;
  /** The soul stands drawn here, so the box may be reopened on her. */
  present(cid: string): boolean;
  /** The tier's known name for a soul (the keep's name cache). */
  knownName(cid: string): string | undefined;
  /** ...else the read's own row for her. */
  rowName(cid: string): string | undefined;
  /** Open the talk the server holds: a talk resumed, not begun - no greeting. */
  resumeTalk(npc: { id: string; name: string }): Promise<void> | void;
  /** The tier's strips and cards around the reopened box (before the transcript). */
  afterOpen?(): void;
  /** The talk across his open door comes back with its door chips (N8). */
  doorTalk?(doorRc: DoorRc, firstId: string, firstName: string): void;
  /** This tier's own switch has landed (SceneManager's 'sovereign:tier' came for it), and its
   *  scene is gone - the restored lead is armed after the landing (P3.8). */
  landed(): boolean;
  gone(): boolean;
}

/**
 * THE RESTORED LEAD (on-foot P3.8, R-W3 #14): a lead the lord had ACCEPTED, saved with its guide
 * and restored by the server (P3.7, scene_company), comes back in the report's `leads` - and his
 * follow is re-armed from that and from nothing else. Presence's `leading_you` never arms it
 * (sim/ledWalk followAfterPresence: "FollowMode is armed by the player clicking an offer chip and
 * by nothing else" - an offer he never accepted must never move his feet; the report IS the
 * accepted offer). A read made while the tier is still being built is armed once its switch has
 * landed: every switch's own 'sovereign:tier' ends a follow it did not carry (core/followMode).
 */
function armRestoredLead(rc: RestoredCompany, t: RestoredTier): void {
  const lead = (rc.leads ?? []).find((l) => !!l?.cid && !!l.dest?.room_id);
  if (!lead || (rc.room && !t.sameScene(rc.room))) return;
  const arm = (): void => {
    if (t.gone() || followMode.target) return; // a scene left, or a follow he has since chosen
    followMode.start({ cid: lead.cid, name: lead.name, dest: { room_id: lead.dest.room_id, room_name: lead.dest.room_name } });
  };
  if (t.landed()) arm();
  else window.addEventListener('sovereign:tier', arm, { once: true });
}

/** One read of a tier: reopen the restored talk, once per page session. */
export function handleRestoredCompany(
  r: { restored_company?: RestoredCompany | null } | null | undefined,
  t: RestoredTier,
): void {
  if (t.blocked() || !r) return;
  // A talk still waiting on a seeker's first word (PLAN_opener N10) reopens on a page
  // reload, like any restored company: on the FIRST room read of a page session only (the
  // flag is module-scoped, so a reload clears it) - settled by that read whether or not it
  // carried a company (review N1: a session begun without one reopened the live box under
  // every later refresh). Never mid-session: a box he shut there was shut on purpose, and a
  // /api/room read racing his Escape must not pop it back open (review C9); never over a box
  // already up.
  if (sessionRestoredCompanyOpened) return;
  sessionRestoredCompanyOpened = true;
  const rc = r.restored_company;
  if (!rc) return;
  // (P3.8) his accepted lead: it is no box, so a box already up or a talk not reopened does not
  // drop it. Armed AFTER the talk reopens (w2+3 review carbon-C17): the keep's talkTo ends any
  // lead it finds as a talk opens (followMode.stop('interrupted')), and armed first, the restored
  // one died on the very read that brought it back.
  reopenTalk(rc, t);
  armRestoredLead(rc, t);
}

/** The restored talk's box, its transcript and its door chips (handleRestoredCompany's read). */
function reopenTalk(rc: RestoredCompany, t: RestoredTier): void {
  const ctx = t;
  // A WRITTEN FIRST WORD that ENDED the talk waits on this read (round 3): the server holds
  // the close for it. No box for it here (one already up, she walked out of reach, another
  // room) - the server is told so and closes the talk without it, never left waiting.
  const heldEnd = rc.opener_written && rc.ended && rc.pending_opener ? rc.pending_opener : null;
  const noBox = (): void => {
    if (heldEnd) void ctx.api.parleyOpenerShown(heldEnd, true).catch(() => undefined);
  };
  if (ctx.ui.dialogue.isOpen) return noBox();
  if (rc.room && !t.sameScene(rc.room)) return noBox();
  const parley = rc.parley;
  if (!Array.isArray(parley) || parley.length === 0) return noBox();
  const playerId = t.playerId();
  const npcIds = parley.filter((id) => id !== playerId);
  if (npcIds.length === 0) return noBox();
  // She waits across his open door, in the next room - never on this room's roster (N8).
  const doorRc = rc.door_parley ?? null;
  if (!npcIds.every((id) => t.present(id) || id === doorRc?.cid)) return noBox();
  // Her written word is in the transcript below: confirmed BEFORE the box reads its chips
  // (round 3, N4/C5 - "Hear her news" over the news she just gave), the counterplay asked
  // again once it settles; a word that ended the talk ends the reopened box then.
  const written = rc.pending_opener && rc.opener_written && npcIds.includes(rc.pending_opener)
    ? rc.pending_opener : null;
  if (written) {
    const ENDED_LINE = '(The conversation draws to a close.)';
    void ctx.api.parleyOpenerShown(written).then((res) => {
      if (!ctx.ui.dialogue.isOpen) return;
      if (res?.ended || rc.ended) endActiveParley(ENDED_LINE, !!res?.ended);
      else ctx.ui.dialogue.refreshCounterplay();
    }).catch(() => {
      // the confirm never landed: the box's own close tells the server
      if (rc.ended && ctx.ui.dialogue.isOpen) endActiveParley(ENDED_LINE, false);
    });
  }

  const firstId = npcIds[0];
  const firstName = t.knownName(firstId)
    ?? t.rowName(firstId)
    ?? (firstId === doorRc?.cid ? doorRc?.name : undefined)
    ?? 'Someone';
  // A talk resumed, not begun: no greeting. A fade's question the hour left
  // waiting comes back with it (BC B4.5): the server restores it only
  // with its hold, so the banner answers the same choice as before.
  void Promise.resolve(t.resumeTalk({ id: firstId, name: firstName }))
    .then(() => { if (rc.fade_choice) offerFadeInActiveParley(rc.fade_choice); });
  if (npcIds.length > 1) {
    ctx.ui.dialogue.setRoster(
      npcIds.map((id) => ({
        cid: id,
        name: t.knownName(id) ?? t.rowName(id)
          ?? (id === doorRc?.cid ? doorRc?.name : undefined) ?? 'Someone',
      })),
    );
  }
  t.afterOpen?.();
  const transcript = rc.transcript;
  if (Array.isArray(transcript) && transcript.length > 0 && ctx.ui.dialogue.isOpen) {
    for (const entry of transcript) {
      const rawText = entry.text?.trim() ?? '';
      if (!rawText) continue;
      switch (entry.kind) {
        case 'speech': {
          const isPlayer = entry.speaker_id === 'player'
            || (!!playerId && entry.speaker_id === playerId);
          const text = cleanSpeech(rawText);
          if (!text) break;
          if (isPlayer) {
            const name = entry.speaker_name || t.playerName() || 'You';
            ctx.ui.dialogue.addSpeechLine(name, text, {
              self: true,
              whisper: !!entry.whisper,
            });
          } else {
            const name = entry.speaker_name
              || (entry.speaker_id ? t.knownName(entry.speaker_id) : undefined)
              || 'Someone';
            ctx.ui.dialogue.addSpeechLine(name, text, {
              whisper: !!entry.whisper,
            });
            if (entry.speaker_id) {
              ctx.ui.dialogue.noteSpeaker(entry.speaker_id);
            }
          }
          break;
        }
        case 'beat': {
          const text = cleanSpeech(rawText);
          if (text) {
            ctx.ui.dialogue.addNarration(text, { beat: true });
          }
          break;
        }
        case 'act': {
          const text = rawText.replace(/^\*+\s*/, '').replace(/\s*\*+$/, '');
          if (text) {
            ctx.ui.dialogue.addDeed(text);
          }
          break;
        }
        case 'thought': {
          if (settings.current.debugDossier) {
            const tx = rawText.startsWith('[thought]') ? rawText : `[thought] ${rawText}`;
            ctx.ui.dialogue.addNarration(tx);
          }
          break;
        }
        case 'narration': {
          ctx.ui.dialogue.addNarration(rawText);
          break;
        }
      }
    }
  }
  // The talk across his open door comes back with its door chips (N8).
  if (doorRc && ctx.ui.dialogue.isOpen) t.doorTalk?.(doorRc, firstId, firstName);
  // ...and she is asked for it again, the pen held until it comes - unless her word was
  // already written (held for her walk-up's end): it is in the transcript above, shown
  // and confirmed (`written`, above).
  if (rc.pending_opener && npcIds.includes(rc.pending_opener) && !rc.opener_written) {
    void openerInActiveParley(rc.pending_opener);
  }
}
