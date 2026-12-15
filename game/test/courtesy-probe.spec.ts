import { expect, test } from '@playwright/test';
import {
  COURTESY_CAP,
  COURTESY_COOLDOWN_MS,
  courtesyRises,
  rankOf,
  shouldRise,
} from '../src/core/courtesy';
import type { CourtesyCandidate } from '../src/core/courtesy';

/**
 * The courtesy rules, as pure logic. No browser and no backend: core/courtesy
 * imports nothing, precisely so the rule can be argued with here rather than
 * discovered in a hall full of yo-yoing servants.
 *
 * What is being defended is mostly the NEGATIVE space — every case where
 * nobody should move. That is the half that decides whether this beat ships
 * or gets reverted.
 */

const seated = (over: Partial<CourtesyCandidate> = {}): CourtesyCandidate => ({
  cid: 'c1',
  station: 'servant',
  seated: true,
  distance: 1,
  inParley: false,
  abed: false,
  working: false,
  opinion: 0,
  ...over,
});

const NOBLE = 4;

test('the ladder reads the same words that dye the cloaks', () => {
  expect(rankOf('servant')).toBe(1);
  expect(rankOf('commoner')).toBe(2);
  expect(rankOf('noble')).toBe(4);
  expect(rankOf('ruler')).toBe(5);
  // Fails closed on anything it cannot read.
  expect(rankOf(null)).toBe(0);
  expect(rankOf(undefined)).toBe(0);
  expect(rankOf('')).toBe(0);
  expect(rankOf('wanderer')).toBe(0);
});

test('a gap of two, not "anyone above me"', () => {
  // A scullion rises for the countess.
  expect(shouldRise(seated({ station: 'servant' }), NOBLE)).toBe(true);
  expect(shouldRise(seated({ station: 'commoner' }), NOBLE)).toBe(true);
  // A steward does not bob up for a knight: one step is colleagues.
  expect(shouldRise(seated({ station: 'clergy' }), NOBLE)).toBe(false);
  expect(shouldRise(seated({ station: 'officer' }), NOBLE)).toBe(false);
  expect(shouldRise(seated({ station: 'martial' }), NOBLE)).toBe(false);
  // An equal never rises, and neither does a superior.
  expect(shouldRise(seated({ station: 'noble' }), NOBLE)).toBe(false);
  expect(shouldRise(seated({ station: 'ruler' }), NOBLE)).toBe(false);
});

test('it fails closed, which is what a disguise pays off against', () => {
  // An unreadable superior moves nobody.
  expect(shouldRise(seated({ station: 'servant' }), 0)).toBe(false);
  // An unreadable soul does not rise.
  expect(shouldRise(seated({ station: null }), NOBLE)).toBe(false);
  // THE DISGUISE CASE: a lord wearing a commoner's station arrives as rank 2,
  // so a servant (1) is one step below, not two, and nobody stands. The room
  // does not give him away.
  expect(shouldRise(seated({ station: 'servant' }), rankOf('commoner'))).toBe(false);
});

test('nobody rises who has no business rising', () => {
  expect(shouldRise(seated({ seated: false }), NOBLE)).toBe(false);
  // A sleeper does not rise for the king — and that exemption is a beat too.
  expect(shouldRise(seated({ abed: true }), NOBLE)).toBe(false);
  // Mid-conversation, they are already engaged.
  expect(shouldRise(seated({ inParley: true }), NOBLE)).toBe(false);
  // Hands full at a task.
  expect(shouldRise(seated({ working: true }), NOBLE)).toBe(false);
});

test('the room rises staggered, nearest first, and capped', () => {
  const many: CourtesyCandidate[] = Array.from({ length: 20 }, (_, i) =>
    seated({ cid: `s${i}`, distance: 20 - i }));
  const rises = courtesyRises(many, NOBLE, 1000, new Map());
  // Twenty is a stadium wave, not a court.
  expect(rises.length).toBe(COURTESY_CAP);
  // Nearest first: s19 is at distance 1.
  expect(rises[0].cid).toBe('s19');
  // Staggered, never one frame.
  expect(Math.min(...rises.map((x) => x.delayMs))).toBeGreaterThanOrEqual(120);
  expect(Math.max(...rises.map((x) => x.delayMs))).toBeLessThanOrEqual(600);
  expect(new Set(rises.map((x) => x.delayMs)).size).toBeGreaterThan(1);
});

test('the same soul is always the same beat behind', () => {
  const a = courtesyRises([seated()], NOBLE, 1000, new Map());
  const b = courtesyRises([seated()], NOBLE, 9999, new Map());
  expect(a[0].delayMs).toBe(b[0].delayMs);
});

test('a rival rises last, and slowly', () => {
  const friendly = courtesyRises([seated({ opinion: 40 })], NOBLE, 1000, new Map());
  const sour = courtesyRises([seated({ opinion: -60 })], NOBLE, 1000, new Map());
  expect(sour[0].delayMs).toBeGreaterThan(friendly[0].delayMs);
});

test('walking in and out of a hall is not whack-a-mole', () => {
  const last = new Map<string, number>();
  const first = courtesyRises([seated()], NOBLE, 100_000, last);
  expect(first.length).toBe(1);
  last.set('c1', 100_000);
  // Straight back through the door: they do not bob again.
  expect(courtesyRises([seated()], NOBLE, 100_500, last).length).toBe(0);
  // Long enough later, they do.
  expect(courtesyRises([seated()], NOBLE, 100_000 + COURTESY_COOLDOWN_MS + 1,
                       last).length).toBe(1);
});
