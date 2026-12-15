import { expect, test } from '@playwright/test';
import { resolvePosition, roadPointAt } from '../src/sim/PositionModel';
import type { Vec2 } from '../src/sim/PositionModel';

/**
 * Pure unit tests (no browser). The Python mirror in
 * backend/position_model.py implements identical semantics — if these
 * change, change both.
 */

test.describe('PositionModel', () => {
  test('roadPointAt interpolates by arc length, not vertex index', () => {
    // L-shaped road: 10 units east, then 5 north — total length 15.
    const path: Vec2[] = [
      [0, 0],
      [10, 0],
      [10, 5],
    ];
    expect(roadPointAt(path, 0)).toEqual([0, 0]);
    expect(roadPointAt(path, 1)).toEqual([10, 5]);
    expect(roadPointAt(path, 10 / 15)).toEqual([10, 0]); // exactly at the corner

    const [x, z] = roadPointAt(path, 0.5); // 7.5 units along → still on the first leg
    expect(x).toBeCloseTo(7.5);
    expect(z).toBeCloseTo(0);
  });

  test('roadPointAt handles degenerate paths', () => {
    expect(roadPointAt([], 0.5)).toEqual([0, 0]);
    expect(roadPointAt([[3, 4]], 0.5)).toEqual([3, 4]);
    expect(
      roadPointAt(
        [
          [2, 2],
          [2, 2],
        ],
        0.7,
      ),
    ).toEqual([2, 2]); // zero-length road
    expect(roadPointAt([[0, 0], [10, 0]], 2)).toEqual([10, 0]); // t clamps to 1
    expect(roadPointAt([[0, 0], [10, 0]], -1)).toEqual([0, 0]); // t clamps to 0
  });

  test('resolvePosition maps every kind to the right space', () => {
    expect(resolvePosition({ kind: 'room', room_id: 'r1', x: 1, z: 2 })).toEqual({
      x: 1,
      z: 2,
      space: 'room',
      ref: 'r1',
    });
    expect(
      resolvePosition({ kind: 'settlement', settlement_id: 's1', x: 3, z: 4 }),
    ).toEqual({ x: 3, z: 4, space: 'settlement', ref: 's1' });

    const road = resolvePosition({
      kind: 'road',
      from: 'a',
      to: 'b',
      path: [
        [0, 0],
        [10, 0],
      ],
      t: 0.25,
    });
    expect(road).not.toBeNull();
    expect(road!.x).toBeCloseTo(2.5);
    expect(road!.space).toBe('world');

    // Bare nodes have no coordinates of their own — callers look them up.
    expect(resolvePosition({ kind: 'node', node_id: 'n1' })).toBeNull();
  });
});
