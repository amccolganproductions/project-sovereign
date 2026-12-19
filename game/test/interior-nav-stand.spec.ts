import { expect, test } from '@playwright/test';
import { Vector3 } from '@babylonjs/core';
import { InteriorNav } from '../src/sim/interiorNav';
import { createCompanionSteer, type CompanionRow } from '../src/sim/companionSteer';
import type { Wisp } from '../src/render/wisps';

/**
 * Pure geometry & logic unit tests (no browser, no backend) for Bug 1:
 * continuous furniture clearance, thick-wall doorway reopening, standNear
 * placement & multi-party fan-out, tight-clearance A* before seatless,
 * slide hardening, and companionSteer furniture-safe standing.
 */

const HALL: [number, number][] = [[0, 0], [10, 0], [10, 8], [0, 8]];
const makeNav = (): InteriorNav => new InteriorNav({
  levelY: (z) => z * 3.5,
  levelOf: (y) => Math.round(y / 3.5),
});
const v3 = (x: number, z: number, y = 1.1): Vector3 => new Vector3(x, y, z);

test.describe('InteriorNav continuous clearance & round/rotated/narrow props', () => {
  test('nearestFree clears axis-aligned, 45deg-rotated, narrow bench, and circular round table', () => {
    const nav = makeNav();
    nav.setRooms([{ id: 'hall', level: 0, poly: HALL }]);
    // Axis-aligned table, 45deg rotated table, narrow bench (hl=0.20), and Round Table (radius=1.38).
    nav.addObstacle(0, { x: 2.5, z: 2.5, hw: 1.0, hl: 0.5, yaw: 0 });
    nav.addObstacle(0, { x: 7.5, z: 2.5, hw: 1.0, hl: 0.45, yaw: Math.PI / 4 });
    nav.addObstacle(0, { x: 2.5, z: 6.2, hw: 1.1, hl: 0.2, yaw: 0, tag: 'seat' });
    nav.addObstacle(0, { x: 7.2, z: 5.8, hw: 0.99, hl: 0.99, yaw: 0, radius: 1.38 });

    // Open-floor point returns exact same Vector3 reference (`===` contract for sideBlocked/holdStrideOpen).
    const open = v3(5.0, 4.0);
    expect(nav.nearestFree(open, 0.3)).toBe(open);

    // Points inside each obstacle (including Round Table outer rim outside its 0.99 box).
    const insidePts = [
      v3(2.5, 2.5),              // table centre
      v3(8.1, 3.1),              // 45deg rotated table diagonal corner
      v3(2.5, 6.25),             // narrow bench
      v3(7.2 + 1.05, 5.8 + 0.8), // circular rim (dist ~1.32 < 1.38 radius)
    ];
    for (const p of insidePts) {
      expect(nav.isObstacleClear(p, 0.14)).toBe(false);
      const free = nav.nearestFree(p, 2.5, { roomId: 'hall' });
      expect(free).not.toBeNull();
      expect(free).not.toBe(p);
      expect(nav.isObstacleClear(free!, 0.27)).toBe(true);
    }
    // Round table snap-out must clear the true circular radius (1.38) + stand clearance (0.28).
    const rtFree = nav.nearestFree(v3(7.2 + 1.05, 5.8 + 0.8), 2.5, { roomId: 'hall' })!;
    expect(Math.hypot(rtFree.x - 7.2, rtFree.z - 5.8)).toBeGreaterThanOrEqual(1.38 + 0.27);
  });

  test('doorway reopening clears thick walls without erasing adjacent interior furniture', () => {
    const nav = makeNav();
    nav.setRooms([
      { id: 'west', level: 0, poly: [[0, 0], [5, 0], [5, 6], [0, 6]] },
      { id: 'east', level: 0, poly: [[5, 0], [10, 0], [10, 6], [5, 6]] },
    ]);
    // Thick wall (1.0m) along x=5 with a doorway at (5, 3).
    nav.addObstacle(0, { x: 5, z: 3, hw: 0.5, hl: 3.0, yaw: 0, tag: 'wall' });
    nav.addDoors([{ level: 0, x: 5, z: 3, ux: 0, uz: 1, halfWidth: 0.75, thickness: 1.0 }]);
    // Table placed inside the east room near the doorway flank.
    nav.addObstacle(0, { x: 6.2, z: 4.1, hw: 0.65, hl: 0.45, yaw: 0 });

    // Path through the thick-wall doorway stays open and doorway detection works.
    expect(nav.inDoorway(v3(5.0, 3.0))).toBe(true);
    const route = nav.refine(v3(2.5, 3.0), [v3(5.0, 3.0), v3(8.5, 3.0)]);
    expect(route.length).toBeGreaterThanOrEqual(2);
    expect(Math.hypot(route[route.length - 1].x - 8.5, route[route.length - 1].z - 3.0)).toBeLessThan(0.1);

    // Interior table near the doorway is NOT erased by doorway reopening.
    const free = nav.nearestFree(v3(6.2, 4.1), 2.0, { roomId: 'east' })!;
    expect(nav.isObstacleClear(free, 0.27)).toBe(true);
  });
});

test.describe('InteriorNav.standNear, tight pass, and slide', () => {
  test('standNear avoids table between actors, avoids doorway, and fans out multi-party joiners', () => {
    const nav = makeNav();
    nav.setRooms([{ id: 'hall', level: 0, poly: HALL }]);
    // Wide refectory table at centre (5, 4); doorway on south edge near (5, 0.2).
    nav.addObstacle(0, { x: 5.0, z: 4.0, hw: 1.5, hl: 0.55, yaw: 0 });
    nav.addDoors([{ level: 0, x: 5.0, z: 0.2, ux: 1, uz: 0, halfWidth: 0.75, thickness: 0.4 }]);

    // Seated NPC on north side of table; player approaches from south across the table.
    const npc = v3(5.0, 4.85);
    const stop = nav.standNear(npc, v3(5.0, 2.0), 1.5, { minDist: 0.9, maxDist: 2.6, roomId: 'hall' });
    expect(nav.isObstacleClear(stop, 0.27)).toBe(true);
    expect(nav.inDoorway(stop)).toBe(false);
    expect(nav.roomIdAt(stop)).toBe('hall');

    // Multi-party fan-out: 3 joiners around player in open area space apart cleanly.
    const target = v3(2.5, 4.0);
    const taken: { x: number; z: number }[] = [];
    for (let i = 0; i < 3; i++) {
      const s = nav.standNear(target, v3(8.5, 4.0), 1.5, { minDist: 0.9, maxDist: 2.5, roomId: 'hall', taken });
      expect(nav.isObstacleClear(s, 0.27)).toBe(true);
      for (const prev of taken) {
        expect(Math.hypot(s.x - prev.x, s.z - prev.z)).toBeGreaterThanOrEqual(0.68);
      }
      taken.push({ x: s.x, z: s.z });
    }
  });

  test('standNear prefers the walker reachable component over a walled-off pocket', () => {
    const nav = makeNav();
    nav.setRooms([{ id: 'hall', level: 0, poly: [[0, 0], [8, 0], [8, 6], [0, 6]] }]);
    // Continuous table barrier splitting x < 4 from x > 4 across z in [0, 6].
    nav.addObstacle(0, { x: 4.0, z: 3.0, hw: 0.35, hl: 2.9, yaw: 0 });
    const stop = nav.standNear(v3(4.0, 3.0), v3(2.0, 3.0), 1.3, { minDist: 0.8, maxDist: 2.2, roomId: 'hall' });
    expect(stop.x).toBeLessThan(3.5);
    expect(nav.isObstacleClear(stop, 0.27)).toBe(true);
  });

  test('tight-clearance A* threads narrow seat aisle without dropping seat obstacles', () => {
    const nav = makeNav();
    nav.setRooms([{ id: 'hall', level: 0, poly: [[0, 0], [8, 0], [8, 5], [0, 5]] }]);
    // Upper table + lower seat leaving a 0.65m gap at z=2.5 (too tight for 2*0.36, open for tight 2*0.16).
    nav.addObstacle(0, { x: 4.0, z: 4.0, hw: 0.4, hl: 1.15, yaw: 0 }); // bottom edge at z=2.85
    nav.addObstacle(0, { x: 4.0, z: 1.0, hw: 0.4, hl: 1.2, yaw: 0, tag: 'seat' }); // top edge at z=2.20

    const path = nav.refine(v3(1.5, 2.5), [v3(6.5, 2.5)], 'hall');
    expect(path.length).toBeGreaterThanOrEqual(1);
    for (const wp of path) expect(nav.isObstacleClear(wp, 0.14)).toBe(true);
  });

  test('slide stops before furniture inside a room and outside roomAt', () => {
    const nav = makeNav();
    nav.setRooms([{ id: 'hall', level: 0, poly: [[0, 0], [6, 0], [6, 6], [0, 6]] }]);
    nav.addObstacle(0, { x: 4.5, z: 3.0, hw: 0.6, hl: 0.6, yaw: 0 });
    const insideSlid = nav.slide(v3(2.5, 3.0), v3(4.5, 3.0));
    expect(insideSlid.x).toBeLessThan(3.8);
    expect(nav.isObstacleClear(insideSlid, 0.2)).toBe(true);

    // Outside any room polygon: slide still refuses to enter non-wall furniture.
    nav.addObstacle(0, { x: 8.0, z: 3.0, hw: 0.6, hl: 0.6, yaw: 0 });
    const outSlid = nav.slide(v3(6.8, 3.0), v3(8.0, 3.0));
    expect(outSlid.x).toBeLessThan(7.3);
    expect(nav.isObstacleClear(outSlid, 0.18)).toBe(true);
  });
});

test.describe('companionSteer furniture-safe standing', () => {
  const stubWisp = (x: number, z: number): Wisp => {
    const anchor = v3(x, z);
    return {
      anchor,
      route: null,
      routeSpeed: 2.0,
      yaw: 0,
      pose: 'stand',
      core: { isEnabled: () => true },
      postureState: { kind: 'stand', surfaceY: null },
      setAnchor(p: Vector3) { anchor.copyFrom(p); },
      setPosture() {},
      setHoldWalk() {},
      setHandSide() {},
      walkTo: async () => {},
    } as unknown as Wisp;
  };

  test('plain follower uses standNear around an obstructing table instead of landing inside it', () => {
    const nav = makeNav();
    nav.setRooms([{ id: 'hall', level: 0, poly: HALL }]);
    // Table sits directly between follower (5, 2) and lord (5, 5.5) at (5, 4.1).
    nav.addObstacle(0, { x: 5.0, z: 4.1, hw: 1.4, hl: 0.55, yaw: 0 });
    const lord = stubWisp(5.0, 5.5);
    const npc = stubWisp(5.0, 2.0);
    const walkedTo: Vector3[] = [];
    const rows: CompanionRow[] = [{ id: 'npc1', following_you: true }];
    const steer = createCompanionSteer<CompanionRow>({
      rows: () => rows,
      lord: () => ({ id: 'lord1', pose_with: null }),
      lordBody: () => lord,
      body: (cid) => (cid === 'npc1' ? npc : null),
      eachBody: (fn) => { fn(lord); fn(npc); },
      paused: () => false,
      walkInFlight: () => false,
      storeyY: () => 1.1,
      placed: () => false,
      tailWalk: (_cid, _w, to) => { walkedTo.push(to.clone()); },
      pace: () => 2.0,
      followGap: () => 1.4,
      narrows: () => [],
      sideBlocked: (p) => nav.nearestFree(p, 0.3) !== p,
      strideOpen: () => true,
      riseFor: () => {},
      standNear: (t, f, gap) => nav.standNear(t, f, gap, { minDist: 0.75, maxDist: 2.2, roomId: 'hall' }),
      snapFree: (p) => nav.nearestFree(p, 1.5, { roomId: 'hall' }) ?? p,
    });
    steer.steerNpcTails();
    expect(walkedTo.length).toBe(1);
    expect(nav.isObstacleClear(walkedTo[0], 0.27)).toBe(true);
  });

  test('standing arm-in-arm steerHoldLock snaps partner off furniture when shoulder spot is blocked', () => {
    const nav = makeNav();
    nav.setRooms([{ id: 'hall', level: 0, poly: HALL }]);
    // Lord at (4, 4) facing +Z; table sits right at his right shoulder (4.55, 4.0).
    nav.addObstacle(0, { x: 4.9, z: 4.0, hw: 0.55, hl: 0.55, yaw: 0 });
    const lord = stubWisp(4.0, 4.0);
    const npc = stubWisp(4.5, 4.0);
    const rows: CompanionRow[] = [{ id: 'npc1', following_you: true, abreast: true, pose_with: { verb: 'arm', partner: 'lord1' } as unknown as CompanionRow['pose_with'] }];
    const steer = createCompanionSteer<CompanionRow>({
      rows: () => rows, lord: () => ({ id: 'lord1', pose_with: { verb: 'arm', partner: 'npc1' } as unknown as CompanionRow['pose_with'] }),
      lordBody: () => lord, body: (c) => (c === 'npc1' ? npc : null), eachBody: (fn) => { fn(lord); fn(npc); },
      paused: () => false, walkInFlight: () => false, storeyY: () => 1.1, placed: () => false, tailWalk: () => {},
      pace: () => 2.0, followGap: () => 1.4, narrows: () => [], strideOpen: () => true, riseFor: () => {},
      sideBlocked: (p) => nav.nearestFree(p, 0.3) !== p,
      snapFree: (p) => nav.nearestFree(p, 1.5, { roomId: 'hall' }) ?? p,
    });
    // Establish heading via 1 walking frame, then stop beside the obstructing table.
    (lord as { route: Vector3[] | null }).route = [v3(4.0, 5.0)];
    steer.steerHoldLock();
    (lord as { route: Vector3[] | null }).route = null;
    steer.steerHoldLock();
    expect(nav.isObstacleClear(npc.anchor, 0.27)).toBe(true);
  });
});
