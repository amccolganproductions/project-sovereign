/**
 * WHAT THE LORD OVERHEARS: a background scene's lines, hung over its speakers
 * as speech bubbles, with Join on the bubble of a talk he could step into.
 *
 * One voice for both places a pulse carries `scene_talk` (npc_scene.pop_scene_talk)
 * and `heard_cries` (herald.pop_heard_cries): the keep's rooms (InteriorTier,
 * where this began - conductor phase 3, 11668d78) and the town street
 * (SettlementTier, Towns B4). It was lifted out of InteriorTier as it stood;
 * the interior's behaviour is unchanged. Each tier says only what differs
 * through its TalkStage: who it can place and hear, where a head is, and what
 * Join does.
 *
 * Rules kept from the interior (each guards a bug it once had):
 *   - a line whose speaker the tier cannot place is DROPPED, never hung over
 *     nobody (a bubble over nobody is nobody's speech) - and never hung over the
 *     lord's own head;
 *   - the herald is the one exception (deed reactions P6; db/herald.py show_line,
 *     key 'herald'): he is heard through every room of the place he cries in, so
 *     his line hangs over his own body when the tier has it, else over the lord
 *     (heard, not seen);
 *   - a herald line voiced from scene talk is remembered by text, so the same
 *     cry arriving again under `heard_cries` is not hung twice;
 *   - every bubble is `ambient` (it never knocks his own parley's speaker off
 *     the stage), grouped by the exchange key so `over` can retire it;
 *   - Join only while the server says the talk is joinable AND no parley of his
 *     own is open (one can open between the pulse and the bubble, or between
 *     one delayed line and the next: it is re-read as each bubble is hung).
 */
import type { Vector3 } from '@babylonjs/core';
import type { UIOverlay } from '../ui/UIOverlay';

/**
 * What /api/idle/pulse carries, under `scene_talk`, whenever a background scene
 * spoke in the lord's hearing (npc_scene.pop_scene_talk): the lines themselves,
 * to be hung over their speakers as speech bubbles. Declared here, not on
 * BackendAPI.idlePulse's return type - the pulse is read through
 * `typeof p & { scene_talk? }`.
 */
export interface PulseSceneTalk {
  /** The exchange's key - `<a cid>|<b cid>`; groups one talk's bubbles. Null
   *  when the payload only reports that a talk is over. */
  key: string | null;
  /** Whether a Join button belongs on these bubbles: the talk is live and in
   *  his room, nobody is walking, and no parley of his own is open. */
  joinable: boolean;
  /** At most three, in speaking order. Names are the lord's own labels and a
   *  whispered line is already the server's veil. */
  lines: { cid: string; name: string; text: string; whisper: boolean }[];
  /** Exchanges he had been hearing that have closed since the last pulse. */
  over?: string[];
}

/**
 * An arrival cry heard anywhere in the keep (herald.pop_heard_cries), carried
 * by /api/idle/pulse under `heard_cries`. The same line also rides scene talk
 * (show_line, key 'herald') - but scene talk keeps one exchange a pulse, so
 * a cry that lost that race arrives only here. The client voices each one it
 * has not already hung (by text).
 */
export interface PulseHeardCry {
  fort_id: string;
  crier_cid: string;
  /** The lord's own label for the crier ("the herald" until he knows him). */
  crier_name: string;
  text: string;
  minute: number;
}

/** Real milliseconds between one overheard line and the next. */
export const TALK_LINE_MS = 3100;

/**
 * HOW FAR A STREET TALK CARRIES (Towns B4). The server hands a town lord every
 * scene in the settlement (its "room" is the whole town); the street voices only
 * what a man could hear where he stands. Keep equal: backend db/earshot.HEARD_M
 * (the lord's own talk is heard to the same distance, PLAN_EARSHOT P1a).
 */
export const STREET_EARSHOT_M = 22;

/**
 * Pure: is a speaker standing at `speaker` within earshot of a lord at `lord`
 * (ground distance)? An unplaced speaker (null) is never in earshot.
 */
export function inEarshot(
  speaker: { x: number; z: number } | null | undefined,
  lord: { x: number; z: number },
  radius: number = STREET_EARSHOT_M,
): boolean {
  if (!speaker) return false;
  return Math.hypot(speaker.x - lord.x, speaker.z - lord.z) <= radius;
}

/** What a tier lends the voice: its bodies, its hearing, its Join. */
export interface TalkStage {
  /** Whether an ordinary (non-herald) line by this speaker is voiced: the tier
   *  has his body on stage and the lord can hear him from where he stands. */
  hears(cid: string): boolean;
  /** Whether the speaker has a body on stage at all (the herald's line hangs
   *  over it when so, else over the lord). */
  hasBody(cid: string): boolean;
  /** Frame-read anchor over the speaker's head. */
  anchorOf(cid: string): () => Vector3 | null;
  /** Frame-read anchor over the lord's own head (the herald, heard not seen). */
  lordAnchor: () => Vector3 | null;
  /** Join on an overheard bubble of this speaker's talk. */
  onJoin(cid: string): void | Promise<void>;
  /** The scene is gone: nothing more is said. */
  disposed(): boolean;
  /** Bump the tier's chat token (silences an exchange still being staged) and
   *  return the new value; `token()` reads it. The interior shares this token
   *  with its room ambient talk, so it stays the tier's. */
  nextToken(): number;
  token(): number;
  /** The player's click-to-continue setting. */
  clickToContinue(): boolean;
}

export interface TalkVoice {
  voiceSceneTalk(talk: PulseSceneTalk): void;
  voiceHeardCries(cries: PulseHeardCry[], after: number): void;
}

/** The overheard-talk voice for one tier's scene. */
export function createTalkVoice(ui: Pick<UIOverlay, 'bubbles' | 'dialogue'>, stage: TalkStage): TalkVoice {
  /**
   * THE HERALD'S CRY THAT LOST THE RACE (court arrivals). Scene talk carries
   * one exchange a pulse, so an arrival cry spoken in the same pulse as
   * another talk reaches the client only as a heard cry. Each is voiced
   * like the herald's scene line - over his wisp when he is on screen,
   * else anchored to the lord (heard through the halls, not seen) - unless
   * that very line was already hung. Never a toast: it is somebody's voice.
   */
  const heraldHeard = new Map<string, number>();
  const noteHeraldLine = (text: string): boolean => {
    const now = performance.now();
    for (const [t, at] of heraldHeard) if (now - at > 120_000) heraldHeard.delete(t);
    const key = text.trim();
    if (heraldHeard.has(key)) return false;
    heraldHeard.set(key, now);
    return true;
  };

  const voiceHeardCries = (cries: PulseHeardCry[], after: number): void => {
    let i = 0;
    for (const c of cries) {
      const text = (c.text ?? '').trim();
      if (!text || !c.crier_cid || !noteHeraldLine(text)) continue;
      const delay = after + i++ * TALK_LINE_MS;
      window.setTimeout(() => {
        if (stage.disposed()) return;
        void ui.bubbles.say({
          id: c.crier_cid,
          name: c.crier_name || 'the herald',
          text,
          anchor: stage.hasBody(c.crier_cid) ? stage.anchorOf(c.crier_cid) : stage.lordAnchor,
          ambient: true,
          group: 'herald',
        });
      }, delay);
    }
  };

  /**
   * WHAT THE LORD HEARD, hung over its speakers (the pulse's `scene_talk`).
   *
   * Each line is a bubble over its speaker's head - flagged `ambient`, so it
   * never knocks his own parley's speaker off the stage when one is open - with
   * names exactly as the server sends them (the lord's own labels: a stranger
   * is a described figure) and a whispered line as the server's veil, in the
   * hushed style. The bubble of a talk he could join carries one small Join
   * button (`joinable`: the talk is live and in his room, nobody is walking,
   * and no parley of his own is open); a line of a talk he cannot join - his
   * own parley is open - is a bubble and nothing more.
   *
   * `over` names exchanges that closed since the last pulse: their Join
   * buttons go now, and their last bubble fades once it has been read.
   * Stage directions never arrive (the server skips them): a narrator's
   * caption is nobody's speech.
   */
  const voiceSceneTalk = (talk: PulseSceneTalk): void => {
    const lines = talk.lines ?? [];
    for (const key of talk.over ?? []) {
      ui.bubbles.retire(key, lines.length * TALK_LINE_MS + 6000);
    }
    if (lines.length === 0) return;
    // The client's half of "he opened a parley since": the pulse reads the
    // same truth when it sends `joinable`, but a parley can open in between.
    const joinable = talk.joinable && !ui.dialogue.isOpen;
    // THE HERALD'S CRY: heard in every room of the place he cries in, so his
    // wisp is usually NOT on the lord's floor. His line is anchored to the
    // lord instead of being dropped - heard, not seen. Any other talk keeps
    // the tier's filter (a bubble over nobody is nobody's speech).
    const herald = talk.key === 'herald';
    if (herald) for (const ln of lines) noteHeraldLine(ln.text);
    const voiced = lines
      .filter((ln) => herald || stage.hears(ln.cid)) // other floor / not visible / out of earshot
      .map((ln) => ({
        id: ln.cid,
        name: ln.name,
        text: ln.text,
        anchor: herald && !stage.hasBody(ln.cid) ? stage.lordAnchor : stage.anchorOf(ln.cid),
        whisper: ln.whisper,
        ambient: true,
        group: talk.key ?? undefined,
        join: joinable
          ? { label: 'Join', onJoin: () => stage.onJoin(ln.cid) }
          : undefined,
      }));
    if (voiced.length === 0) return;
    const token = stage.nextToken();
    // A PARLEY CAN OPEN BETWEEN ONE LINE AND THE NEXT (lines 2 and 3 hang 3.1 s and 6.2 s
    // late): each bubble re-reads it as it is hung. Opened -> no Join on it (and the talk's
    // earlier bubbles lose theirs), and no reader's gate: a background line must not wait
    // on the clicks that belong to his own parley.
    const asHung = (b: (typeof voiced)[number], gate: boolean) => {
      if (!ui.dialogue.isOpen) return gate ? { ...b, gateLast: true } : b;
      if (b.join) ui.bubbles.stripJoins(b.group);
      return { ...b, join: undefined };
    };
    if (stage.clickToContinue()) {
      void (async () => {
        for (const b of voiced) {
          if (token !== stage.token() || stage.disposed()) return;
          await ui.bubbles.say(asHung(b, true));
        }
      })();
    } else {
      voiced.forEach((b, i) => {
        window.setTimeout(() => {
          if (token !== stage.token() || stage.disposed()) return;
          void ui.bubbles.say(asHung(b, false));
        }, i * TALK_LINE_MS);
      });
    }
  };

  return { voiceSceneTalk, voiceHeardCries };
}
