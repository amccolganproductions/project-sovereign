import test from 'node:test';
import assert from 'node:assert/strict';
import { FloorSlicePump, planFloorOrder, type FloorSliceJob, type FloorSliceStats } from '../src/tiers/interiorFloorQueue';

function makeHarness() {
  const observers = new Set<() => void>();
  const timers = new Map<number, () => void>();
  let nextId = 1;
  const win = window as unknown as Record<string, unknown>;
  const origSet = win.setTimeout, origClear = win.clearTimeout;
  win.setTimeout = (fn: () => void) => { const id = nextId++; timers.set(id, fn); return id; };
  win.clearTimeout = (id: number) => { timers.delete(id); };
  const scene = {
    isDisposed: false,
    onAfterRenderObservable: {
      addOnce(cb: () => void) { observers.add(cb); return cb; },
      remove(cb: () => void) { observers.delete(cb); },
    },
  };
  const stepFrame = () => { const cbs = [...observers]; observers.clear(); for (const cb of cbs) cb(); };
  const stepTimers = () => { const fns = [...timers.values()]; timers.clear(); for (const fn of fns) fn(); };
  const restore = () => { win.setTimeout = origSet; win.clearTimeout = origClear; };
  return { scene, observers, timers, stepFrame, stepTimers, restore };
}

test('planFloorOrder orders storeysBelow descending, prioritizes grade courtyard, then nearest |z - initial|', () => {
  const lvls = (zs: number[]): FloorSliceJob[] => zs.map((z) => ({ kind: 'level', z }));
  assert.deepEqual(planFloorOrder([-1, 0, 1, 2, 3, 4, 5], 3, 0, false, true), [...lvls([2, 1, 0, 4, 5, -1]), { kind: 'shell' }]);
  assert.deepEqual(planFloorOrder([-1, 0, 1, 2, 3, 4, 5], 3, 0, true, false), lvls([0, 2, 1, 4, 5, -1]));
  assert.deepEqual(planFloorOrder([-2, -1, 0, 1, 2], 0, 0, true, false), lvls([1, -1, 2, -2]));
});

test('FloorSlicePump supports prioritizeLevel, pause/resume cancellation, and completion stats', () => {
  const h = makeHarness();
  try {
    const ran: FloorSliceJob[] = [];
    let done: FloorSliceStats | null = null;
    const pump = new FloorSlicePump(h.scene as never, (j) => ran.push(j), (s) => { done = s; });
    pump.enqueue([{ kind: 'level', z: 1 }, { kind: 'level', z: 2 }, { kind: 'level', z: 4 }, { kind: 'shell' }]);
    pump.enqueue([{ kind: 'level', z: 2 }, { kind: 'shell' }]); // dedup
    assert.equal(pump.pending, 4);
    pump.prioritizeLevel(4);
    pump.start();
    assert.equal(h.observers.size, 1);

    pump.pause(); // cancels armed observer
    assert.equal(h.observers.size, 0);
    h.stepFrame(); h.stepTimers();
    assert.equal(ran.length, 0);

    pump.resume(2); // reprioritizes 2; pause mid-timer cancels timer
    h.stepFrame();
    assert.equal(h.timers.size, 1);
    pump.pause();
    assert.equal(h.timers.size, 0);
    h.stepTimers();
    assert.equal(ran.length, 0);

    pump.resume();
    for (let i = 0; i < 4; i++) { h.stepFrame(); h.stepTimers(); }
    assert.deepEqual(ran, [{ kind: 'level', z: 2 }, { kind: 'level', z: 4 }, { kind: 'level', z: 1 }, { kind: 'shell' }]);
    assert.equal(pump.pending, 0);
    assert.ok(done && (done as FloorSliceStats).slices === 4);
  } finally { h.restore(); }
});

test('FloorSlicePump dispose cancels scheduled work and blocks further execution', () => {
  const h = makeHarness();
  try {
    const ran: FloorSliceJob[] = [];
    let completed = 0;
    const pump = new FloorSlicePump(h.scene as never, (j) => ran.push(j), () => { completed++; });
    pump.enqueue([{ kind: 'level', z: 1 }, { kind: 'shell' }]);
    pump.start();
    h.stepFrame();
    assert.equal(h.timers.size, 1);
    pump.dispose();
    assert.equal(h.observers.size, 0);
    assert.equal(h.timers.size, 0);
    assert.equal(pump.pending, 0);
    h.stepTimers();
    pump.enqueue([{ kind: 'level', z: 3 }]);
    pump.resume(3);
    pump.flushAll();
    assert.equal(ran.length, 0);
    assert.equal(completed, 0);
  } finally { h.restore(); }
});
