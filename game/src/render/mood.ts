import { Color3 } from '@babylonjs/core';

/**
 * Mood colours (Sims-4 style): a wisp's hue shows how the soul FEELS, not
 * their rank (rank reads from wisp size + the name label). Shared by every
 * tier so the same person burns the same colour indoors and out.
 */
const MOOD_HEX: Record<string, string> = {
  angry: '#D24B3E',
  afraid: '#4FA89E', fear: '#4FA89E', fearful: '#4FA89E', anxious: '#4FA89E', nervous: '#4FA89E',
  uneasy: '#7FB0A0',
  sad: '#5385D8', sorrowful: '#5385D8',
  happy: '#E6B33E', content: '#E6B33E', glad: '#E6B33E', joyful: '#E6B33E',
  shy: '#E38FB0', bashful: '#E38FB0',
  proud: '#E8843C',
  disgust: '#97A23E', disgusted: '#97A23E',
  flirty: '#D95FA8', amorous: '#D95FA8',
  calm: '#E9E4D0', neutral: '#E9E4D0',
  jovial: '#F3D35A', merry: '#F3D35A', jolly: '#F3D35A', mirthful: '#F3D35A',
  ashamed: '#9E6A82',
};

const moodCache = new Map<string, Color3>();

/** Absent/unknown mood → calm ivory. */
export function moodColour(m?: string | null): Color3 {
  const hex = (m && MOOD_HEX[m.toLowerCase()]) || MOOD_HEX.calm;
  let c = moodCache.get(hex);
  if (!c) {
    c = Color3.FromHexString(hex);
    moodCache.set(hex, c);
  }
  return c;
}

/**
 * How a mood MOVES. Colour says what a soul feels; motion says it again in the
 * body, which reads at distances where a hue does not. Every field is a
 * multiplier on the idle animation except `lift` (world units) and `tremble`
 * (world units of high-frequency jitter).
 */
export interface MoodMotion {
  /** Horizontal drift amplitude. */
  drift: number;
  /** Rate of the whole idle cycle. */
  rate: number;
  /** Vertical bob amplitude. */
  bob: number;
  /** Cloth wind amplitude (figures only). */
  wind: number;
  /** Idle arm/cloak sway amplitude. */
  sway: number;
  /** Standing bias: negative slumps, positive lifts. */
  lift: number;
  /** High-frequency jitter amplitude. */
  tremble: number;
  /** Breathing rate and depth. */
  breath: number;
}

export const CALM_MOTION: MoodMotion = {
  drift: 1, rate: 1, bob: 1, wind: 1, sway: 1, lift: 0, tremble: 0, breath: 1,
};

const MOTION: Record<string, MoodMotion> = {
  // Bright and buoyant: quicker, taller, lighter on its feet.
  happy: { drift: 1.1, rate: 1.5, bob: 1.5, wind: 1.15, sway: 1.25, lift: 0.03, tremble: 0, breath: 1.3 },
  // Heavy and slow, and it sinks.
  sad: { drift: 0.6, rate: 0.6, bob: 0.7, wind: 0.7, sway: 0.6, lift: -0.06, tremble: 0, breath: 0.7 },
  // Tight, fast, and the cloth snaps.
  angry: { drift: 0.9, rate: 1.35, bob: 0.8, wind: 1.6, sway: 1.5, lift: 0.02, tremble: 0.0036, breath: 1.5 },
  // Small, shivering, drawn in.
  afraid: { drift: 0.7, rate: 1.5, bob: 0.6, wind: 0.9, sway: 0.7, lift: -0.02, tremble: 0.0066, breath: 1.6 },
  // Still and tall; pride does not fidget.
  proud: { drift: 0.75, rate: 0.8, bob: 1.1, wind: 1.1, sway: 1.0, lift: 0.05, tremble: 0, breath: 0.9 },
  shy: { drift: 0.6, rate: 0.9, bob: 0.7, wind: 0.8, sway: 0.6, lift: -0.03, tremble: 0.0015, breath: 1.05 },
  flirty: { drift: 1.2, rate: 1.05, bob: 1.1, wind: 1.2, sway: 1.7, lift: 0.01, tremble: 0, breath: 1.1 },
  disgust: { drift: 0.8, rate: 0.95, bob: 0.8, wind: 0.9, sway: 0.85, lift: 0, tremble: 0.0018, breath: 1.0 },
  uneasy: { drift: 0.8, rate: 1.2, bob: 0.8, wind: 0.9, sway: 0.8, lift: -0.01, tremble: 0.003, breath: 1.25 },
  ashamed: { drift: 0.55, rate: 0.75, bob: 0.65, wind: 0.75, sway: 0.55, lift: -0.05, tremble: 0.0018, breath: 0.9 },
  // THE DEAD (Epic B, client-only — the server never sends it): no breath,
  // no drift, no sway; only the faintest stir of the cloth in a draught.
  dead: { drift: 0, rate: 0, bob: 0, wind: 0.15, sway: 0, lift: 0, tremble: 0, breath: 0 },
};

/** Same synonym families as the colour table, so mood strings need no mapping
 *  at the call site. Absent/unknown mood → the calm baseline. */
const MOTION_ALIAS: Record<string, string> = {
  content: 'happy', glad: 'happy', joyful: 'happy',
  jovial: 'happy', merry: 'happy', jolly: 'happy', mirthful: 'happy',
  sorrowful: 'sad',
  fear: 'afraid', fearful: 'afraid', anxious: 'afraid', nervous: 'afraid',
  bashful: 'shy',
  amorous: 'flirty',
  disgusted: 'disgust',
  brighten: 'happy', beam: 'happy',
};

export function moodMotion(m?: string | null): MoodMotion {
  if (!m) return CALM_MOTION;
  const k = m.toLowerCase();
  return MOTION[k] ?? MOTION[MOTION_ALIAS[k] ?? ''] ?? CALM_MOTION;
}
