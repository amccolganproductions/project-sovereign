/**
 * What the game plays on a 3D person (people-look P4), as tables: the
 * carriage a soul moves with, the clip each posture holds, the layer a paired
 * pose lays over it, and what an emote id plays (`emote_table.json`, written by
 * spikes/mannequin/anim/p35_emotes.py and shipped beside the clips by
 * spikes/mannequin/anim/ship_clips.py). The how of each is in
 * spikes/mannequin/anim/ANIM.md ("Carriage", "Round four").
 *
 * Every file is fetched lazily from `game/public/people/anim/`: the index
 * and the emote table once, a clip on first use (render/people/clip.ts caches).
 */

import { lyingSide, poseFamily, type PoseKind } from '../pose';

/** The seven carriage profiles (ANIM.md "The profiles"). */
export type Carriage = 'Martial' | 'NobleMan' | 'NobleWoman' | 'CommonMan' | 'CommonWoman' | 'Servant' | 'Clergy';

/** What a carriage is picked from: whatever the payload carries. */
export interface CarriageFacts {
  role?: string | null;
  station?: string | null;
  is_noble?: boolean | null;
  /** FigureBundle.sex ('m' / 'f' / 'male' / 'female'). */
  sex?: string | null;
}

const CLERGY_ROLE = /\b(priest|monk|nun|abbot|abbess|bishop|archbishop|chaplain|friar|prior|prioress|deacon|cleric|clergy|hermit|confessor)\b/i;
const MARTIAL_ROLE = /\b(knight|guard|guardsman|captain|soldier|man-at-arms|men-at-arms|sergeant|marshal|watchman|squire|warrior|huscarl|archer|bowman|militia|sheriff)\b/i;
const SERVANT_ROLE = /\b(servant|maid|page|footman|groom|cook|scullion|attendant|lady's maid|chamberlain|butler|serving)\b/i;

/**
 * ANIM.md's suggestion, as built: (1) the ROLE where the role moves the body
 * (clergy, a man under arms, a servant); (2) otherwise station x sex. A
 * woman under arms takes the martial carriage too (the clip is a soldier's).
 */
export function carriageOf(f: CarriageFacts): Carriage {
  const sex = (f.sex ?? '').toLowerCase();
  const woman = sex === 'f' || sex === 'female';
  const role = f.role ?? '';
  const station = (f.station ?? '').toLowerCase();
  if (CLERGY_ROLE.test(role) || station === 'clergy') return 'Clergy';
  if (MARTIAL_ROLE.test(role) || station === 'martial' || station === 'officer') return 'Martial';
  if (SERVANT_ROLE.test(role) || station === 'servant') return 'Servant';
  if (f.is_noble || station === 'noble' || station === 'ruler') return woman ? 'NobleWoman' : 'NobleMan';
  return woman ? 'CommonWoman' : 'CommonMan';
}

/** Where the body is held: the base clip's family (a walk is its own). */
export type HoldFamily = 'walk' | 'stand' | 'seat' | 'kneel' | 'rest';

export interface Hold {
  /** The looping base clip. */
  clip: string;
  family: HoldFamily;
  /** An additive upper-body loop laid over it (a paired pose), or null. */
  layer: string | null;
}

/** Standing solo poses with a clip of their own (ANIM.md round four D, E). */
const STAND_SOLO: Partial<Record<PoseKind, string>> = {
  gaze: 'Gaze_Loop',
  warm: 'Warm_Stand_Loop',
  work: 'Work_Stand_Loop',
  aloof: 'Aloof_Stand_Loop',
};

/**
 * PAIRED POSES (PLAN draft 2, decision 5): both partners stay people at the
 * tier's anchors, each on its family's base clip, with the pair's upper-body
 * layer over it. The bind rigs that have no layer of their own take the
 * embrace's (they are all a holding of each other); those with a clip of
 * their own (BIND_HOLD) take none.
 * Hand in hand picks _L / _R by the side the partner stands (setHoldSide).
 */
const PAIR_LAYER: Partial<Record<PoseKind, string | 'hand'>> = {
  embrace: 'Pair_Embrace', kiss: 'Pair_Kiss', dance: 'Pair_Dance', twirl: 'Pair_Dance', handhold: 'hand',
  hold_behind: 'Pair_Embrace', held_front: 'Pair_Embrace',
  // bed-council BB (logs/arm-outdoors/CLIP_CONTRACT.md): a rider on a lap, a
  // body astride or face down, and one on all fours hold with their OWN clip's
  // arms (BIND_HOLD below), so no layer; lap_away (back against him) had the
  // embrace's and hugged the empty air before her.
  lap_host: 'Pair_Embrace', seat_hands: 'hand', seat_kiss: 'Pair_Kiss', seat_embrace: 'Pair_Embrace',
  beneath: 'Pair_Embrace', rest_hands: 'hand',
  lie_embrace_r: 'Pair_Lie_Embrace_R', lie_embrace_l: 'Pair_Lie_Embrace_L',
  lie_kiss_r: 'Pair_Lie_Kiss_R', lie_kiss_l: 'Pair_Lie_Kiss_L',
  spoon_back_r: 'Pair_Spoon_Back_R', spoon_back_l: 'Pair_Spoon_Back_L',
  kneel_hold: 'Pair_Embrace',
  // 2026-11-15: one kneeling before one standing (kneel_before_standing,
  // waist) no longer hugs at her own chest height, which closed her arms on
  // the air at his belly: her hands go low on his hips (their own layers,
  // anim/p35.py), and the one standing over her (held_low) takes NO layer -
  // his carriage's arms hang relaxed at his sides. bed-council: the one
  // kneeling behind a partner on all fours takes the same hands at her hips.
  kneel_waist: 'Pair_Kneel_Waist', kneel_up: 'Pair_Kneel_Hands',
  kneel_lap: 'Pair_Embrace', kneel_behind: 'Pair_Kneel_Waist',
};

/**
 * THE BIND HOLDS WITH A CLIP OF THEIR OWN (bed-council BB, anim/p35.py
 * "F. THE BIND HOLDS"): the clip and the family it is held in. A lap clip is
 * a carriage seat bent to the lap (placed as every seat); Astride_Loop and
 * Kneel_Forward_Loop are kneel holds (their root ON contact.surfaceY: the
 * top of the lying partner's hips, the knees' mattress or floor);
 * Rest_Prone_Loop lies like Rest_Loop, head to -Z. None is ever swapped to a
 * floor kneel (FLOOR_SEAT_M): astride a body on the floor is still astride.
 */
const BIND_HOLD: Partial<Record<PoseKind, { clip: string; family: HoldFamily }>> = {
  lap_side: { clip: 'Lap_Side_Loop', family: 'seat' },
  lap_face: { clip: 'Lap_Face_Loop', family: 'seat' },
  astride: { clip: 'Astride_Loop', family: 'kneel' },
  all_fours: { clip: 'Kneel_Forward_Loop', family: 'kneel' },
  prone: { clip: 'Rest_Prone_Loop', family: 'rest' },
};

/** A seat lower than this over the floor is the floor itself: the body kneels on its heels. */
const FLOOR_SEAT_M = 0.2;

/**
 * THE MANNER OF A KNEEL (db/pose_book.KNEEL_MANNERS, user 11-24): one kneel
 * posture, three bodies. null = plain (hands resting on the thighs), 'pray' =
 * hands together, 'homage' = one knee, hand on the heart (the ceremony's).
 * Only a SOLO kneel reads it: a held pair's kneel keeps the plain base, its
 * pair layer owning the arms.
 */
export type KneelManner = 'pray' | 'homage';
const KNEEL_HOLD: Record<KneelManner | 'plain', string> = {
  plain: 'Kneel_Hold_Loop', pray: 'Kneel_Prayer_Hold_Loop', homage: 'Kneel_Oath_Hold_Loop',
};
/** A kneel hold's own set ('Kneel_Oath_Hold_Loop' -> 'Kneel_Oath'): its _Down and _Rise. */
const kneelSet = (clip: string | null | undefined): string =>
  clip && /^Kneel_(\w+_)?Hold_Loop$/.test(clip) ? clip.replace(/_Hold_Loop$/, '') : 'Kneel';

/** The hold for a posture (and a walk), in this carriage. `ride` holds the straddled horseback loop. */
export function holdFor(
  kind: PoseKind, walking: boolean, c: Carriage,
  surfaceY: number | null, floorY: number, holdSide: 1 | -1 | 0,
  manner: KneelManner | null = null, holdWalk = false,
): Hold {
  // Mounted riders stay in the saddle even while sliding along the road via walkTo.
  if (kind === 'ride') {
    return { clip: 'Ride_Loop', family: 'seat', layer: null };
  }
  // A walk drops every pair layer but hand in hand walked abreast (bugs-1124 L1).
  if (walking) {
    const hand = holdWalk && kind === 'handhold' && holdSide !== 0;
    return {
      clip: `${c}_Walk_Loop`, family: 'walk',
      layer: hand ? (holdSide === -1 ? 'Pair_Handhold_L' : 'Pair_Handhold_R') : null,
    };
  }
  const pl = PAIR_LAYER[kind] ?? null;
  const layer = pl === 'hand' ? (holdSide === -1 ? 'Pair_Handhold_L' : 'Pair_Handhold_R') : pl;
  const own = BIND_HOLD[kind];
  if (own) return { clip: own.clip, family: own.family, layer };
  let fam = poseFamily(kind) as HoldFamily;
  // (lap_away: a rider on a lap is never the floor's kneel either)
  if (fam === 'seat' && kind !== 'lap_away' && (surfaceY === null || surfaceY - floorY < FLOOR_SEAT_M)) fam = 'kneel';
  switch (fam) {
    case 'seat':
      return { clip: `${c}_Sit_Idle_Loop`, family: 'seat', layer };
    case 'kneel':
      return { clip: KNEEL_HOLD[kind === 'kneel' && manner ? manner : 'plain'], family: 'kneel', layer };
    case 'rest': {
      const side = lyingSide(kind);
      return {
        clip: side === 1 ? 'Rest_Side_R_Loop' : side === -1 ? 'Rest_Side_L_Loop' : 'Rest_Loop',
        family: 'rest', layer,
      };
    }
    default:
      return { clip: STAND_SOLO[kind] ?? `${c}_Stand_Idle_Loop`, family: 'stand', layer };
  }
}

/**
 * The one-shot that carries a body from one hold to the next (null: a cross-fade).
 * `fromClip` / `toClip` (the holds left and taken) pick a kneel's own down and
 * rise; a change of manner while kneeling is a cross-fade, never a stand.
 */
export function transitionClip(
  from: HoldFamily, to: HoldFamily, c: Carriage, fromClip?: string | null, toClip?: string | null,
): string | null {
  if (from === to || to === 'walk' || from === 'walk') return null;
  // Onto a lying partner from lying beside them, or back down beside them:
  // the rider never leaves the bed, so a cross-fade (bed-council BB).
  if ((to === 'kneel' && from === 'rest' && toClip === 'Astride_Loop')
      || (from === 'kneel' && to === 'rest' && fromClip === 'Astride_Loop')) return null;
  // Mounted riders cross-fade cleanly to/from Ride_Loop rather than playing a bench or bed transition.
  if (toClip === 'Ride_Loop' || fromClip === 'Ride_Loop') return null;
  if (to === 'seat' && from === 'stand') return `${c}_Sit_Down`;
  if (from === 'seat' && to === 'stand') return `${c}_Sit_Rise`;
  if (to === 'kneel' && from === 'stand') return `${kneelSet(toClip)}_Down`;
  if (from === 'kneel' && to === 'stand') return `${kneelSet(fromClip)}_Rise`;
  // SEAT <-> REST on one bed (B4.4, bed-council BB): these two are IN-BED
  // clips (anim/p35.py: from sitting up in the bed down onto the back, and
  // back up), never a stand, so a body moved from the bed's edge to its
  // place (or back) lies down or sits up where it is. A cross-fade instead
  // would drop the whole body flat in 0.3 s. From a stand or a kneel the
  // same: the body is on the mattress by the time it lies.
  if (to === 'rest') return 'Rest_Lie_Down';
  if (from === 'rest') return 'Rest_Rise';
  return null;
}

// --- the emote table ----------------------------------------------------------

export interface EmoteEntry {
  kind: 'beat' | 'whole_body' | 'face' | 'paired_later';
  clip?: string | null;
  /** A hold's stand-in (null: nothing); `pair` = already in a paired hold, asked first (p35_emotes.py). */
  held?: { seat?: string | null; kneel?: string | null; lie?: string | null; pair?: string | null };
  interim?: string | null;
  interim_partner?: string | null;
}

interface EmoteTable {
  format: string;
  emotes: Record<string, EmoteEntry>;
}

let table: Promise<Record<string, EmoteEntry>> | null = null;
let tableNow: Record<string, EmoteEntry> | null = null;
let base = '/people/anim/';

/** The game's emote table (null until it has loaded; the first ask starts the load). */
export function emoteTable(): Record<string, EmoteEntry> | null {
  if (!table) {
    table = fetch(`${base}emote_table.json`).then(async (r) => {
      if (!r.ok) throw new Error(`emote_table.json: HTTP ${r.status}`);
      const t = (await r.json()) as EmoteTable;
      tableNow = t.emotes ?? {};
      return tableNow;
    });
    table.catch((e) => {
      console.warn('[people] emote table', e);
      table = null;
    });
  }
  return tableNow;
}

let index: Promise<Set<string>> | null = null;
let indexNow: Set<string> | null = null;

/** The clip names the game ships (`index.json`), once; null until loaded. */
export function clipIndex(): Set<string> | null {
  if (!index) {
    index = fetch(`${base}index.json`).then(async (r) => {
      if (!r.ok) throw new Error(`index.json: HTTP ${r.status}`);
      const j = (await r.json()) as { clips?: Array<{ name: string }> };
      indexNow = new Set((j.clips ?? []).map((c) => c.name));
      return indexNow;
    });
    index.catch((e) => {
      console.warn('[people] clip index', e);
      index = null;
    });
  }
  return indexNow;
}

/** Wait for both tables (a person is not shown before they are known). */
export async function catalogReady(): Promise<void> {
  clipIndex();
  emoteTable();
  await Promise.all([index, table]);
}

export function setCatalogBase(b: string): void {
  base = b;
}

/** Fill `{profile}` in a table clip name. */
export function clipName(name: string, c: Carriage): string {
  return name.replace('{profile}', c);
}

/** The ten mood profiles there is a `Mood_<name>` layer for (render/mood.ts). */
export const MOOD_LAYERS = ['happy', 'sad', 'angry', 'afraid', 'proud', 'shy', 'flirty', 'disgust', 'uneasy', 'dead'] as const;

/** Additive placed-arm upper-body loop for carrying a swaddled infant across stand/walk/sit. */
export const CARRY_BABE_CLIP = 'Carry_Babe_Loop';
