import test from 'node:test';
import assert from 'node:assert/strict';
import { Vector3 } from '@babylonjs/core';
import { PixelPicker } from '../src/core/pixelPick';
import { copyDug, digWildGround, setDug, turnBuilt } from '../src/render/castleBackdrop';
import { bridgeDeckAt, moatShape } from '../src/render/castleMoat';
import { Heightfield } from '../src/world/Heightfield';
import { townLeats } from '../src/world/wild/fromSettlement';
import { HOLD_SIDE_M } from '../src/sim/holdLock';
import { createBodyEngine, type BodyHost, type BodyRoster } from '../src/sim/bodyEngine';
import { createCompanionSteer, type CompanionRow } from '../src/sim/companionSteer';
import { Person, computeKissPitchDeg } from '../src/render/people/person';
import { WispKit } from '../src/render/wisps';

function setupMockRuntime(nowRef: { t: number }) {
  const g = globalThis as Record<string, unknown>;
  g.window ??= globalThis;
  (g.performance as { now: () => number }).now = () => nowRef.t;
  g.fetch = async () => ({ ok: true, json: async () => ({ ok: true, kind: 'stand', spoken: '' }) });
}

test('#3/#7 PixelPicker gates hover, drops with exponential backoff, resets on success, and bypasses for clicks', async () => {
  const nowRef = { t: 1000 };
  setupMockRuntime(nowRef);
  let pickAsyncCalls = 0, multiCalls = 0, created = 0, ready = true, dt = 16;
  let pickImpl: () => Promise<{ mesh: unknown } | null> = async () => ({ mesh: { name: 'soul', isDisposed: () => false, isEnabled: () => true, isVisible: true, getBoundingInfo: () => ({ boundingSphere: { centerWorld: Vector3.Zero() } }) } });
  (globalThis as Record<string, unknown>).__mockGpuPickerFactory = () => {
    created++;
    return { setPickingList() {}, async pickAsync() { pickAsyncCalls++; return pickImpl(); }, async multiPickAsync() { multiCalls++; return null; }, dispose() {} };
  };
  const scene = {
    isReady: () => ready, customRenderTargets: [{ name: 'pickingTexture' }],
    getEngine: () => ({ isWebGPU: false, getDeltaTime: () => dt, getRenderingCanvasClientRect: () => null, getRenderHeight: () => 1080, getHardwareScalingLevel: () => 1 }),
    pick: () => ({ hit: false, pickedMesh: null, pickedPoint: null, ray: null, distance: 0 }),
  };
  let listMeshes = [{ name: 'wisp:1', isDisposed: () => false, isEnabled: () => true, isVisible: true }];
  const picker = new PixelPicker(scene as never, () => listMeshes as never);

  const rel1 = picker.holdBusy(), rel2 = picker.holdBusy();
  assert.equal(await picker.pickHover(10, 10), null);
  rel1(); rel1(); assert.equal(await picker.pickHover(10, 10), null);
  rel2(); ready = false; assert.equal(await picker.pickHover(10, 10), null);
  ready = true; dt = 150; assert.equal(await picker.pickHover(10, 10), null);
  dt = 16; assert.equal(pickAsyncCalls, 0);

  listMeshes = [];
  assert.equal(await picker.pickHover(10, 10), null);
  await picker.pick(10, 10); assert.equal(pickAsyncCalls, 0);

  listMeshes = [{ name: 'wisp:1', isDisposed: () => false, isEnabled: () => true, isVisible: true }];
  pickImpl = async () => { throw new Error('gpu stall'); };
  for (const [i, wait] of [2000, 4000, 8000, 10000].entries()) {
    nowRef.t += 100_000;
    const before = created;
    assert.equal(await picker.pickHover(5, 5), null);
    assert.equal(created, before + (i === 0 ? 0 : 1));
    const afterDrop = created;
    nowRef.t += wait - 1;
    assert.equal(await picker.pickHover(5, 5), null); assert.equal(created, afterDrop);
  }
  const relBusy = picker.holdBusy();
  pickImpl = async () => ({ mesh: listMeshes[0] });
  assert.equal((await picker.pick(5, 5)).pickedMesh, listMeshes[0]);
  relBusy(); nowRef.t += 1;
  assert.equal(await picker.pickHover(5, 5), listMeshes[0]);

  let resolvePick!: (v: null) => void;
  pickImpl = () => new Promise((r) => { resolvePick = r; });
  const inFlight = picker.pick(5, 5);
  await Promise.resolve(); assert.equal(await picker.pickHover(5, 5), null);
  resolvePick(null); await inFlight; picker.dispose();

  const mkP = () => { created = 0; multiCalls = 0; scene.customRenderTargets = [{ name: 'pickingTexture' }]; return new PixelPicker(scene as never, () => listMeshes as never); };
  let res!: (v: { mesh: unknown } | null) => void;
  pickImpl = () => new Promise((r) => { res = r; });
  const pA = mkP(), hvA = pA.pickHover(5, 5);
  await Promise.resolve(); pA.dispose(); res({ mesh: listMeshes[0] });
  assert.equal(await hvA, null); assert.equal(created, 1); assert.equal(scene.customRenderTargets.length, 0);

  const pB = mkP(), pkB = pB.pick(5, 5);
  await Promise.resolve(); pB.dispose(); res(null);
  assert.equal((await pkB).hit, false); assert.equal(created, 1); assert.equal(multiCalls, 0);

  const pC = mkP(), hvC = pC.pickHover(5, 5), pkC = pC.pick(5, 5);
  await Promise.resolve(); pC.dispose(); res(null);
  await Promise.all([hvC, pkC]); assert.equal(created, 1); assert.equal(multiCalls, 0);

  const pD = mkP(), realTO = globalThis.setTimeout;
  try { globalThis.setTimeout = ((fn: () => void) => realTO(fn, 1)) as never; await pD.pick(5, 5); }
  finally { globalThis.setTimeout = realTO; }
  res(null); await Promise.resolve(); await Promise.resolve();
  assert.equal(created, 1); assert.equal(multiCalls, 0); pD.dispose();
});

test('#3/#7 castleBackdrop turnBuilt caps at 1024, flat fast-path matches rotated, dugHf copies safely', () => {
  const src = new Uint8Array(64 * 64 * 4);
  for (let i = 0; i < src.length; i += 4) { src[i] = i & 255; src[i + 1] = 10; src[i + 2] = 20; src[i + 3] = 255; }
  const B = { field: { data: src, n: 64, x0: 0, z0: 0, span: 128 }, keepOut: () => false, extent: { x0: 0, z0: 0, x1: 128, z1: 128 }, trees: [{ x: 10, z: 10, kind: 'oak', s: 1 }], datumY: 5, pave: null } as never;
  const id = (x: number, z: number): [number, number] => [x, z];
  const runGen = <T>(g: Generator<void, T>): T => { let r = g.next(); while (!r.done) r = g.next(); return r.value; };
  const gFlat = runGen(turnBuilt(B, id, id, 1, [64, 64], 2000, true));
  const gSlow = runGen(turnBuilt(B, id, id, 1, [64, 64], 2000, false));
  assert.equal(gFlat.field.n, 1024); assert.equal(gFlat.field.span, 4000);
  assert.deepEqual(gFlat.field.data, gSlow.field.data);
  const castleB = { field: { data: new Uint8Array(1024 * 1024 * 4), n: 1024, x0: -128, z0: -128, span: 256 }, keepOut: () => false, extent: { x0: -128, z0: -128, x1: 128, z1: 128 }, trees: [], datumY: 0, pave: null } as never;
  const gCastle = runGen(turnBuilt(castleB, id, id, 0, [0, 0], 420, true));
  assert.equal(gCastle.field.n, 1024); assert.equal(gCastle.field.span, 840);

  setDug('k1', { hf: new Float32Array([1.5, 2.5, 3.5, 4.5]), deckAt: () => 2, level: 9, leats: [{ levelAt: () => 5 }] as never, leat: null });
  const a = new Float32Array(4), b = new Float32Array(4);
  const c1 = copyDug('k1', a)!; assert.ok(c1); a[0] = 999; c1.leats.push({} as never);
  const c2 = copyDug('k1', b)!; assert.equal(b[0], 1.5); assert.equal(c2.leats.length, 1);

  const layout = { kind: 'town', size: 64, buildings: [], roads: [], town_castle: { poly: [[10, 10], [30, 10], [30, 30], [10, 30]], benches: [], first: 0 }, moat: { source: 'leat', wet: true, closed: true, width: 4, grade: 9, cuts: [], line: [[14, 14], [26, 14], [26, 26], [14, 26]], bridges: [{ x1: 20, z1: 11.5, x2: 20, z2: 18, w: 3 }], channel_to_river: { overflow: { line: [[29, 20], [50, 20]], levels: [9, 7], w: 2.5 } } }, water: { river: { line: [[52, 0], [52, 64]], width: 4, level: 7 } } } as never;
  setDug('k2');
  const hf1 = new Heightfield(new Float32Array(65 * 65).fill(10), 65, 65), hf2 = new Heightfield(new Float32Array(65 * 65).fill(10), 65, 65);
  const d1 = runGen(digWildGround(layout, {}, hf1, 'k2')), d2 = runGen(digWildGround(layout, {}, hf2, 'k2'));
  assert.deepEqual(hf2.data, hf1.data); assert.equal(d2.level, d1.level); assert.equal(d2.deckAt(20, 15), d1.deckAt(20, 15));
  assert.equal(d2.leats.length, 1); assert.equal(d2.leats[0].levelAt(35, 20), d1.leats[0].levelAt(35, 20));
  assert.ok(townLeats(layout, (x, z) => hf2.sample(x, z))[0].levelAt(35, 20) < d1.leats[0].levelAt(35, 20) - 0.5);
  assert.ok((bridgeDeckAt(moatShape(layout), 10, (x, z) => hf2.sample(x, z))(20, 15) ?? 99) < d1.deckAt(20, 15)!);
});

test('#16 & #18 hold_hands gap 0.62, standing convergence/separation, and poseFamily stand guard', async () => {
  const nowRef = { t: 5000 }; setupMockRuntime(nowRef); assert.equal(HOLD_SIDE_M, 0.62);
  const acts: unknown[] = [];
  const wispOf = (x: number, z: number) => ({
    anchor: new Vector3(x, 0, z), yaw: 0, pose: 'stand', postureState: { kind: 'stand', surfaceY: null, faceYaw: null },
    route: null, core: { isEnabled: () => true }, setPosture() {}, setKneelManner() {}, setAnchor(p: Vector3) { this.anchor.copyFrom(p); },
    setBound() {}, face() {}, playEmote() {}, clearFace() {}, setHoldSide() {}, walkTo: async () => {},
  });
  const playerWisp = wispOf(0, 0), npcWisp = wispOf(0.85, 0);
  const roster: BodyRoster = { player_room: 'r1', player: { id: 'p1', pose: null, pose_with: { verb: 'hold_hands', partners: ['n1'] } }, npcs: [{ id: 'n1', room_id: 'r1', posture: 'stand', pose_with: { verb: 'hold_hands', partners: ['p1'] } }] } as never;
  const host = {
    ui: { narrate() {}, say() {}, log() {} }, api: { act: async (_a: unknown) => { acts.push(_a); return { ok: true }; } },
    spots: { heldBy: () => null, release() {}, claim() {}, seatBeds: () => [] },
    nav: { nearestFree: (p: Vector3) => p, refine: (_f: Vector3, t: Vector3[]) => t, roomIdAt: () => 'r1', slide: (_f: Vector3, t: Vector3) => t },
    walkMeter: { finish: async () => {} }, companions: { npcHandWalking: () => false },
    playerWisp, liveByCid: new Map([['n1', { wisp: npcWisp, label: null }]]), roster,
    npcWisp: (id: string) => (id === 'n1' ? npcWisp : null), roomOf: () => ({ id: 'r1', name: 'Hall', z_level: 0 }), floorY: () => 0,
    spotlightMode: false, walkInFlight: false, claimWalk: () => 1, walkIsCurrent: () => true, walkSpeed: () => 1.5,
    refresh: async () => roster, cameraEye: () => null, drawLooks() {}, courtesyHolding: () => false,
    courtesyHoldUntil: new Map(), fightDown: new Set(), postureDiffers: () => false, holdLockOwns: () => false, applyRoster: async () => {}, clearWalk() {},
  } as unknown as BodyHost;
  const eng = createBodyEngine(host); assert.equal(eng.pair.heldGapFor('hold_hands'), 0.62);
  eng.playerPosture = 'handhold'; eng.risePlayer(); eng.riseAsBooked(); assert.equal(acts.length, 0); assert.equal(eng.playerPosture, 'handhold');
  (host.spots as unknown as { heldBy: () => unknown }).heldBy = () => ({ id: 'hearth', kind: 'warm', surfaceY: null, faceYaw: 0, pos: Vector3.Zero() });
  eng.playerPosture = 'warm'; eng.risePlayer(); await new Promise((r) => setTimeout(r, 0)); assert.equal(acts.length, 1);
  (host.spots as unknown as { heldBy: () => unknown }).heldBy = () => null;
  eng.playerPosture = 'seat'; eng.risePlayer(); await new Promise((r) => setTimeout(r, 0)); assert.equal(acts.length, 2);
  eng.pair.steerHeldPoses(); assert.ok(Vector3.Distance(playerWisp.anchor, npcWisp.anchor) < 0.85);
  nowRef.t += 300; npcWisp.anchor.set(0.40, 0, 0); eng.pair.steerHeldPoses(); assert.ok(Vector3.Distance(playerWisp.anchor, npcWisp.anchor) > 0.40);
  nowRef.t += 300; npcWisp.anchor.set(0, 0, 0); eng.pair.steerHeldPoses(); assert.equal(npcWisp.anchor.x, 0); nowRef.t += 300;
  roster.player.pose_with = { verb: 'embrace', partners: ['n1'] }; roster.npcs[0].pose_with = { verb: 'embrace', partners: ['p1'] };
  npcWisp.anchor.set(0.40, 0, 0); eng.pair.steerHeldPoses(); assert.equal(npcWisp.anchor.x, 0.40);
});

test('#19 computeKissPitchDeg sign/clamp and Person.tick easing + reset', () => {
  assert.equal(computeKissPitchDeg(1.6, 1.6, 0.4), 0);
  assert.equal(computeKissPitchDeg(1.75, 1.55, 0.4), 24);
  assert.ok(computeKissPitchDeg(1.55, 1.75, 0.4) < -20);
  assert.equal(computeKissPitchDeg(1.0, 2.0, 0.2), -34);

  const fakeClip = { duration: 1, frames: 2, fps: 2, joints: [], rot: [[], []], pelvis: [[0, 0, 0], [0, 0, 0]] };
  const p = Object.create(Person.prototype) as Record<string, unknown>;
  const tweak = { spine_mid: [['y', 0]], chest: [['y', 0]], neck: [['y', 0], ['x', 0]], head: [['y', 0], ['x', 0]] };
  Object.assign(p, {
    disposed: false, clock: 0, walking: false, carriage: 'D', snapNext: false, worldY: 0, kissPitch: 0,
    off: new Vector3(), crownLocal: new Vector3(), headWorld: new Vector3(), headChain: [],
    tweak, loops: new Map(), beats: [], layerList: [], moods: new Map(), moodWant: null, moodHave: null,
    moodLoading: null, fadeT: 1, armsNow: 1, oathUntil: 0, sideHold: null, family: 'stand',
    base: { rot: [], pelvis: new Vector3() }, from: { rot: [], pelvis: new Vector3() },
    seg: { name: 'Stand_Idle_Loop', clip: fakeClip, local: 0, loop: true, then: null, family: 'stand' },
    fig: { leg: 0.9, node: { position: { set() {} }, computeWorldMatrix() {} }, drive() {}, moodWeight: 1, mood: { rate: 1 } },
    clip: () => fakeClip,
  });
  const root = { position: { y: 0 }, computeWorldMatrix() {}, getWorldMatrix: () => ({ invertToRef() {} }) };
  (p as unknown as Person).tick({ t: 0, dt: 0.12, pose: 'kiss', walking: false, speed: 0, surfaceY: null, floorY: 0, holdSide: 0, manner: null, twist: 0, stir: 1, listen: null, kissPitch: 20 }, root as never);
  assert.ok(Math.abs((tweak.neck[1][1] as number) - 8) < 1e-6 && Math.abs((tweak.head[1][1] as number) - 12) < 1e-6);
  (p as unknown as Person).tick({ t: 0.2, dt: 0.12, pose: 'stand', walking: false, speed: 0, surfaceY: null, floorY: 0, holdSide: 0, manner: null, twist: 0, stir: 1, listen: null, kissPitch: 0 }, root as never);
  assert.equal(tweak.neck[1][1], 0); assert.equal(tweak.head[1][1], 0);

  let gotPitch = -1;
  const wSelf = { anchor: new Vector3(0, 4, 0), groundOffset: 1.1, shadow: 0, activity: null, poseNext: null, poseKind: 'kiss', bound: 1, routeDelay: 0, routeSpeed: 0, poseSurfaceY: null, holdSide: 0, kneelManner: null, holdWalk: false, root: { position: { y: 4 }, isEnabled: () => true }, head: { position: { y: 1.77, copyFrom() {} } }, person: { ready: true, headWorldValid: true, headWorld: new Vector3(0, 5.6, 0), crownLocal: new Vector3(), setDissolve() {}, setShadow() {}, tick(f: { kissPitch?: number }) { gotPitch = f.kissPitch ?? -1; } } };
  const wPart = { anchor: new Vector3(0.4, 4, 0), bound: 1, root: { position: { y: 4 }, isEnabled: () => true }, head: { position: { y: 1.77 } }, person: { ready: true, headWorldValid: false, headWorld: new Vector3() } };
  (WispKit.prototype as unknown as { tickPerson: (w: unknown, t: number, dt: number, wk: boolean, s: number, tw: number, d: number) => void }).tickPerson.call({ figureFloat: 1.1, wisps: [wSelf, wPart] }, wSelf, 0, 0.016, false, 1, 0, 0);
  assert.equal(gotPitch, 0);
});

test('#22 companionSteer blip immunity, 2-hit/3-clear hysteresis, immediate narrow, single-partner swap, two-partner no-swap', () => {
  const nowRef = { t: 5000 };
  setupMockRuntime(nowRef);
  const mkBody = (x: number, z: number) => ({
    anchor: new Vector3(x, 0, z), route: null as Vector3[] | null, routeSpeed: 1.5, yaw: 0, holdSide: 0, holdWalk: false,
    postureState: { kind: 'stand', surfaceY: null, faceYaw: null }, core: { isEnabled: () => true },
    setAnchor(p: Vector3) { this.anchor.copyFrom(p); }, walkTo: async () => {}, endRoute() {}, setPosture() {}, setHoldSide() {},
  });
  const lord = mkBody(0, 0); lord.route = [new Vector3(0, 0, 10)];
  const p1 = mkBody(0.62, 0), p2 = mkBody(-0.62, 0);
  let rows: CompanionRow[] = [{ id: 'c1', following_you: true, abreast: true }];
  let blocked = (_s: Vector3) => false;
  let narrows: { x: number; z: number }[] = [];
  const steer = createCompanionSteer({
    rows: () => rows, lord: () => ({ id: 'lord', pose_with: null }), lordBody: () => lord as never,
    body: (cid) => (cid === 'c1' ? p1 : cid === 'c2' ? p2 : null) as never, eachBody() {},
    paused: () => false, walkInFlight: () => false, storeyY: () => 0, placed: () => false,
    tailWalk() {}, pace: () => 1.5, followGap: () => 1.4, narrows: () => narrows,
    sideBlocked: (s) => blocked(s), strideOpen: () => true, riseFor() {},
  });
  const step = (ms: number, n = 1) => { for (let i = 0; i < n; i++) { nowRef.t += ms; steer.steerHoldLock(); } };

  steer.steerHoldLock(); assert.ok(p1.anchor.x > 0.5);
  blocked = (s) => s.x > 0.2; step(120); assert.ok(p1.anchor.x > 0.5); // 100ms blip immunity
  step(120); step(80, 6); assert.ok(p1.anchor.x < -0.1); // single-partner behind-body side-swap to -1
  blocked = (s) => s.x < -0.2; step(120, 2); step(80, 6);
  assert.ok(Math.abs(p1.anchor.x) < 0.2); // cooldown (<2000ms) keeps single-file
  blocked = () => false; step(120, 2); assert.ok(Math.abs(p1.anchor.x) < 0.2); // still tight after 2 clears
  step(120, 2); assert.ok(Math.abs(p1.anchor.x) > 0.2); // sliding out after 3rd clear
  narrows = [{ x: 0, z: 0.2 }]; step(120, 2); assert.ok(Math.abs(p1.anchor.x) < 0.5); // doorway engages immediately
  narrows = []; rows = [{ id: 'c1', following_you: true, abreast: true }, { id: 'c2', following_you: true, abreast: true }];
  blocked = () => false; step(120, 6);
  nowRef.t += 2500; blocked = (s) => s.x > 0.2; step(100, 8);
  assert.ok(p1.anchor.x < -0.4 && Math.abs(p2.anchor.x) < 0.2);
});
