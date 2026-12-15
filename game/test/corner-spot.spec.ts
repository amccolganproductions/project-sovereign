import { expect, test } from '@playwright/test';
import { cornerSpots, pickCorner, type Pt } from '../src/sim/cornerSpot';
import { pointInRing } from '../src/world/geometry';

/**
 * Pure unit tests (no browser) for the valet shadow's corner posts —
 * the position-model pattern.
 */

const RECT: Pt[] = [
  [0, 0],
  [8, 0],
  [8, 6],
  [0, 6],
];

test.describe('cornerSpots', () => {
  test('a rectangular room yields four inset corners, all inside', () => {
    const corners = cornerSpots(RECT);
    expect(corners.length).toBe(4);
    for (const [x, z] of corners) {
      expect(pointInRing(x, z, RECT)).toBe(true);
      // Inset means OFF the wall, not on the vertex itself.
      expect([0, 8]).not.toContain(x);
      expect([0, 6]).not.toContain(z);
    }
  });

  test('curve vertices are not corners; a near-circle falls back to bbox', () => {
    // A 24-gon reads as a round tower room — no interior turn passes 25°.
    const circle: Pt[] = [];
    for (let i = 0; i < 24; i++) {
      const a = (i / 24) * Math.PI * 2;
      circle.push([Math.cos(a) * 5, Math.sin(a) * 5]);
    }
    const corners = cornerSpots(circle);
    expect(corners.length).toBeGreaterThan(0);
    expect(corners.length).toBeLessThanOrEqual(4); // bbox fallback, not 24
    for (const [x, z] of corners) expect(pointInRing(x, z, circle)).toBe(true);
  });

  test('degenerate rings yield nothing', () => {
    expect(cornerSpots([])).toEqual([]);
    expect(
      cornerSpots([
        [0, 0],
        [4, 0],
      ]),
    ).toEqual([]);
  });
});

test.describe('pickCorner', () => {
  const corners = cornerSpots(RECT);

  test('avoids the player and the doorway; maximises clearance', () => {
    const picked = pickCorner(
      corners,
      { player: [1, 1], doors: [[0, 3]], taken: [] },
      0,
    );
    expect(picked).not.toBeNull();
    const [x, z] = picked!;
    // The player haunts the SW corner and the door the west wall — the
    // post lands across the room (east side).
    expect(x).toBeGreaterThan(4);
    expect(Math.hypot(x - 1, z - 1)).toBeGreaterThanOrEqual(1.1);
  });

  test('deterministic: same inputs and seed, same corner', () => {
    const avoid = { player: [4, 3] as Pt, doors: [[8, 3]] as Pt[], taken: [] as Pt[] };
    const a = pickCorner(corners, avoid, 7);
    const b = pickCorner(corners, avoid, 7);
    expect(a).toEqual(b);
  });

  test('a crowded room yields null (caller falls back to the floor spiral)', () => {
    const picked = pickCorner(corners, { player: null, doors: [], taken: corners }, 0);
    expect(picked).toBeNull();
  });

  test('respects positions already taken', () => {
    const first = pickCorner(corners, { player: null, doors: [], taken: [] }, 0)!;
    const second = pickCorner(corners, { player: null, doors: [], taken: [first] }, 0)!;
    expect(second).not.toBeNull();
    expect(Math.hypot(second[0] - first[0], second[1] - first[1])).toBeGreaterThanOrEqual(0.75);
  });
});
