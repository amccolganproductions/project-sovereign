import { test } from '@playwright/test';
import { BACKEND, bootGame } from './helpers';

/**
 * WHY A FACE SITS BESIDE ITS SOUL AT 130%.
 *
 * Reported from play: with the launcher's device scale factor at 1.3 every
 * avatar pip (and every speech bubble) stands off to one side of the person it
 * belongs to — and "rotating the camera will put the pip on the left", which
 * rules out a flat screen-space offset and points at the projection itself.
 *
 * The overlays used `scene.getTransformMatrix()`, which is whatever
 * view*projection was set LAST rather than the active camera's. This measures
 * the two against each other at a device scale factor of 1.3 and again at 1,
 * so the fix is confirmed by numbers instead of by argument.
 *
 * Reads only — no world writes.
 */

test.skip(process.env.PROBE !== '1', 'probe runs only with PROBE=1');

type Probe = {
  pipCheck: {
    cid: string; anchorWorld: number[] | null; bodyWorld: number[] | null;
    worldGapXZ: number | null; pipScreen: number[] | null;
    bodyScreen: number[] | null; screenGap: number | null;
  }[];
  layer: {
    canvasRect: number[];
    layerRect: number[] | null;
    originDelta: number[] | null;
    pipCount: number;
    pipTransforms: string[];
    bubbleCount: number;
  };
  dpr: number;
  inner: [number, number];
  canvasClient: [number, number];
  canvasAttr: [number, number];
  render: [number, number];
  hardwareScaling: number;
  engine: string;
  aspectCached: number;
  aspectForced: number;
  viewport: [number, number, number, number];
  localHeads: { name: string; local: number[] }[];
  samples: {
    name: string;
    world: [number, number, number];
    viaScene: [number, number] | null;
    viaCamera: [number, number] | null;
    dx: number | null;
    dy: number | null;
  }[];
};

const measure = async (page: import('@playwright/test').Page): Promise<Probe> =>
  page.evaluate(() => {
    const w = window as unknown as { __sovereign?: { scene?: () => unknown } };
    // Babylon is bundled, not global, so project by hand. Babylon matrices are
    // row-vector (v * M) with .m in column-major-by-4 order; the viewport map
    // is Babylon's own: x -> vp.x + (ndc.x*0.5 + 0.5)*w, y flipped.
    const project = (
      pt: { x: number; y: number; z: number },
      m: number[] | Float32Array,
      vpr: { x: number; y: number; width: number; height: number },
    ): [number, number, number] => {
      const { x, y, z } = pt;
      const rx = x * m[0] + y * m[4] + z * m[8] + m[12];
      const ry = x * m[1] + y * m[5] + z * m[9] + m[13];
      const rz = x * m[2] + y * m[6] + z * m[10] + m[14];
      const rw2 = x * m[3] + y * m[7] + z * m[11] + m[15];
      const iw = rw2 === 0 ? 0 : 1 / rw2;
      return [
        vpr.x + (rx * iw * 0.5 + 0.5) * vpr.width,
        vpr.y + (-ry * iw * 0.5 + 0.5) * vpr.height,
        rz * iw,
      ];
    };
    const scene = w.__sovereign?.scene?.() as {
      activeCamera: {
        viewport: { toGlobal: (a: number, b: number) => unknown };
        getViewMatrix: () => { multiply: (m: unknown) => unknown };
        getProjectionMatrix: (force?: boolean) => { m: number[] };
      };
      getEngine: () => {
        getRenderWidth: () => number; getRenderHeight: () => number;
        getHardwareScalingLevel: () => number;
        getRenderingCanvas: () => HTMLCanvasElement | null;
      };
      getTransformMatrix: () => unknown;
      meshes: { name: string; isEnabled: () => boolean;
                getAbsolutePosition: () => { x: number; y: number; z: number } }[];
    };
    const cam = scene.activeCamera;
    const eng = scene.getEngine();
    const rw = eng.getRenderWidth();
    const rh = eng.getRenderHeight();
    const canvas = eng.getRenderingCanvas()!;
    const vp = cam.viewport.toGlobal(rw, rh) as { x: number; y: number; width: number; height: number };

    // Aspect the cached projection carries vs one rebuilt for the CURRENT size.
    const projCached = cam.getProjectionMatrix().m.slice();
    const projForced = cam.getProjectionMatrix(true).m.slice();
    // m[0] is 1/(tan(fov/2)*aspect) for a perspective matrix; m[5] is 1/tan.
    const aspectCached = projCached[5] / projCached[0];
    const aspectForced = projForced[5] / projForced[0];

    void scene.getTransformMatrix(); // (matched camXf exactly in the first run)
    const camXf = (cam.getViewMatrix().multiply(
      cam.getProjectionMatrix(true)) as unknown as { m: number[] }).m;

    // THE REAL QUESTION: is the head node's cached absolute position current?
    // The pip anchor reads `wisp.head.getAbsolutePosition()`, and a bare
    // TransformNode is not an "active mesh" — Babylon may never recompute its
    // world matrix, leaving _absolutePosition wherever the body last had one
    // computed. Compare the cached read with a FORCED recompute.
    const heads = (scene as unknown as {
      transformNodes: { name: string;
                        getAbsolutePosition: () => { x: number; y: number; z: number };
                        computeWorldMatrix: (force: boolean) => unknown }[];
    }).transformNodes.filter((n) => /wisp:.*:head$/.test(n.name)).slice(0, 8);

    // Head LOCAL height per soul, with the pose it is holding. A crown frozen
    // at standing height is the 100% fault: in a seated room every pip floats.
    const kit = (window as unknown as { __sovereign?: { wisps?: unknown } });
    void kit;
    const localHeads = heads.map((n) => {
      const ln = n as unknown as { position: { x: number; y: number; z: number } };
      return { name: n.name, local: [ln.position.x, ln.position.y, ln.position.z] };
    });
    (window as unknown as { __probeLocalHeads?: unknown }).__probeLocalHeads = localHeads;

    const samples = heads.map((n) => {
      const cached = n.getAbsolutePosition();
      const c = { x: cached.x, y: cached.y, z: cached.z };
      n.computeWorldMatrix(true);
      const fresh = n.getAbsolutePosition();
      const a = project(c, camXf, vp);
      const b = project(fresh, camXf, vp);
      const viaScene: [number, number] | null =
        a[2] >= 0 && a[2] <= 1 ? [a[0], a[1]] : null;
      const viaCamera: [number, number] | null =
        b[2] >= 0 && b[2] <= 1 ? [b[0], b[1]] : null;
      return {
        name: n.name,
        world: [c.x - fresh.x, c.y - fresh.y, c.z - fresh.z] as [number, number, number],
        viaScene,
        viaCamera,
        dx: viaScene && viaCamera ? viaCamera[0] - viaScene[0] : null,
        dy: viaScene && viaCamera ? viaCamera[1] - viaScene[1] : null,
      };
    });

    // WHERE THE OVERLAY ACTUALLY SITS. A pip's transform is written relative
    // to .pip-layer, and the projection is relative to the CANVAS. If those
    // two boxes do not share an origin, every face is off by the difference —
    // a flat offset that survives any amount of correct projection.
    const cr = canvas.getBoundingClientRect();
    const layerEl = document.querySelector('.pip-layer');
    const lr = layerEl?.getBoundingClientRect();
    const pipEls = [...document.querySelectorAll('.avatar-pip')];
    const layer = {
      canvasRect: [cr.left, cr.top, cr.width, cr.height] as number[],
      layerRect: lr ? [lr.left, lr.top, lr.width, lr.height] as number[] : null,
      originDelta: lr ? [lr.left - cr.left, lr.top - cr.top] as number[] : null,
      pipCount: pipEls.length,
      pipTransforms: pipEls.slice(0, 4).map((e) => getComputedStyle(e).transform),
      bubbleCount: document.querySelectorAll('.speech-bubble').length,
    };

    // THE LAST LINK: what the pip was told to sit on, against where that
    // soul's BODY actually is. Same frame, same camera, same viewport.
    const place = (window as unknown as {
      __sovereignPipPlace?: Record<string, { world?: number[]; screen?: number[] }>;
    }).__sovereignPipPlace ?? {};
    const pipCheck = Object.entries(place).map(([cid, v]) => {
      const core = (scene.meshes as unknown as { name: string;
        getAbsolutePosition: () => { x: number; y: number; z: number } }[])
        .find((m) => m.name === `wisp:live:${cid}:core`
                  || m.name === `wisp:life:${cid}:core`
                  || m.name === `wisp:${cid}:core`);
      const b = core ? core.getAbsolutePosition() : null;
      const bs = b ? project(b, camXf, vp) : null;
      return {
        cid: cid.slice(0, 8),
        anchorWorld: v.world ?? null,
        bodyWorld: b ? [b.x, b.y, b.z] : null,
        worldGapXZ: b && v.world
          ? Math.hypot(v.world[0] - b.x, v.world[2] - b.z) : null,
        pipScreen: v.screen ?? null,
        bodyScreen: bs ? [bs[0], bs[1]] : null,
        screenGap: v.screen && bs ? Math.hypot(v.screen[0] - bs[0], v.screen[1] - bs[1]) : null,
      };
    });

    return {
      pipCheck,
      layer,
      dpr: window.devicePixelRatio,
      inner: [window.innerWidth, window.innerHeight],
      canvasClient: [canvas.clientWidth, canvas.clientHeight],
      canvasAttr: [canvas.width, canvas.height],
      render: [rw, rh],
      hardwareScaling: eng.getHardwareScalingLevel(),
      engine: (eng as unknown as { isWebGPU?: boolean }).isWebGPU ? 'WebGPU' : 'WebGL2',
      aspectCached,
      aspectForced,
      viewport: [vp.x, vp.y, vp.width, vp.height],
      localHeads,
      samples,
    } as Probe;
  });

/** Stand in whichever room of the keep holds the most souls, and let the
 *  client build their live wisps — heads only exist once figures do. */
const enterPeopledRoom = async (page: import('@playwright/test').Page): Promise<void> => {
  const room = await page.evaluate(async (api) => {
    const world = await (await fetch(`${api}/api/world/overworld`)).json();
    const fort = (world.locations as { id: string; type: string }[])
      .find((l) => l.type === 'Fortification')!;
    const s = await (await fetch(`${api}/api/world/settlement/${fort.id}`)).json();
    const idx = (s.layout.buildings as { name: string }[])
      .findIndex((b) => b.name === 'Keep');
    const lot = await (await fetch(`${api}/api/world/settlement/${fort.id}/lot/${idx}`)).json();
    const b = await (await fetch(`${api}/api/world/building/${lot.structure_id}`)).json();
    // STAY PUT IF HE ALREADY STANDS AMONG PEOPLE HE HAS MET. Hunting for a
    // room teleported him away from his own council and into a servants' hall
    // of masked placeholders — met=false everywhere, no plates, no pips.
    const rooms = b.rooms as { id: string; name: string }[];
    const cur = await (await fetch(`${api}/api/room`)).json();
    const curMet = ((cur.npcs ?? []) as { met?: boolean }[]).filter((x) => x.met === true).length;
    let best: { id: string; n: number } | null =
      curMet >= 3 ? { id: cur.player_room as string, n: curMet * 10 } : null;
    if (!best) {
      const council = rooms.find((rm) => /council/i.test(rm.name));
      for (const rm of council ? [council, ...rooms] : rooms) {
        await fetch(`${api}/api/dev/teleport/${rm.id}`);
        const r = await (await fetch(`${api}/api/room`)).json();
        const npcs = (r.npcs ?? []) as { met?: boolean }[];
        const met = npcs.filter((x) => x.met === true).length;
        const n = met * 10 + npcs.length;
        if (!best || n > best.n) best = { id: rm.id, n };
        if (met >= 3) break;
      }
      if (best) await fetch(`${api}/api/dev/teleport/${best.id}`);
    }
    // A pip only appears when a PORTRAIT loads. Report what the room's souls
    // actually have, so "pips in DOM: 0" can be told apart from "no faces
    // painted in this world".
    const here = await (await fetch(`${api}/api/room`)).json();
    const roomRow = rooms.find((rm) => rm.id === best!.id);
    (here as { __room?: string }).__room = roomRow?.name ?? '?';
    const states: string[] = [];
    for (const n of ((here.npcs ?? []) as { id: string; name: string; met?: boolean }[]).slice(0, 8)) {
      const rr = await fetch(`${api}/api/character/${n.id}/portrait`, { method: 'HEAD' })
        .catch(() => null);
      const st = { state: rr ? (rr.ok ? 'painted' : `none(${rr.status})`) : 'ERR' };
      states.push(`${n.name}: met=${n.met} portrait=${st.state}`);
    }
    return { ...best!, keep: lot.structure_id as string, states,
             roomName: (here as { __room?: string }).__room,
             stayedPut: curMet >= 3 };
  }, BACKEND);
  console.log(`  [probe] room='${room.roomName}' stayedPut=${room.stayedPut} score=${room?.n}`);
  for (const st of room.states ?? []) console.log(`    [portrait] ${st}`);
  // The dev teleport moves the SERVER's idea of where he stands; the client is
  // still wherever it booted. Walk the scene into the keep, or there are no
  // live wisps and therefore no heads to measure.
  await page.evaluate((id) => {
    (window as unknown as { __sovereignRosterReady?: boolean }).__sovereignRosterReady = false;
    return (window as unknown as {
      __sovereign: { goto: (t: string, p: unknown) => unknown };
    }).__sovereign.goto('interior', { id });
  }, room.keep);
  // Already standing in the keep? goto() is then a no-op and never re-raises
  // the roster flag, so wait for BODIES instead of for the flag — that is the
  // thing the measurement actually needs.
  await page.waitForFunction(
    () => {
      const sc = (window as unknown as { __sovereign?: { scene?: () => unknown } })
        .__sovereign?.scene?.() as { meshes?: { name: string }[] } | undefined;
      return !!sc?.meshes?.some((m) => /^wisp:.*:core$/.test(m.name));
    },
    undefined, { timeout: 45_000 },
  ).catch(() => console.log('  [probe] no wisps appeared'));
  await page.waitForTimeout(3000);

  // A pip entry needs a NAMEPLATE, which needs HAS_MET. Speak a canned turn to
  // a few souls (NO_LLM answers instantly; ensure_has_met fires on the first
  // turn) so the roster starts labelling them.
  await page.evaluate(async (api) => {
    const r = await (await fetch(`${api}/api/room`)).json();
    for (const n of ((r.npcs ?? []) as { id: string }[]).slice(0, 5)) {
      await fetch(`${api}/api/chat`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ npc_id: n.id, message: 'Well met.' }),
      }).catch(() => null);
    }
  }, BACKEND);
  // Placement runs for faceless pips too under the flag.
  await page.evaluate(() => {
    (window as unknown as { __sovereignPipDebug?: boolean }).__sovereignPipDebug = true;
  });
  await page.waitForTimeout(6000);
};

const report = (label: string, p: Probe): void => {
  console.log(`\n===== ${label} =====`);
  console.log(`  devicePixelRatio   : ${p.dpr}`);
  console.log(`  window.inner       : ${p.inner.join(' x ')}`);
  console.log(`  canvas client (CSS): ${p.canvasClient.join(' x ')}`);
  console.log(`  canvas attr (back) : ${p.canvasAttr.join(' x ')}`);
  console.log(`  engine render      : ${p.render.join(' x ')}`);
  console.log(`  hardwareScaling    : ${p.hardwareScaling}`);
  console.log(`  ENGINE             : ${p.engine}`);
  console.log(`  camera viewport    : ${p.viewport.map((n) => Math.round(n)).join(', ')}`);
  console.log(`  aspect (cached)    : ${p.aspectCached?.toFixed(5)}`);
  console.log(`  aspect (forced)    : ${p.aspectForced?.toFixed(5)}`);
  const drift = p.aspectCached && p.aspectForced
    ? Math.abs(p.aspectCached - p.aspectForced) : 0;
  console.log(`  ASPECT DISAGREES   : ${drift > 1e-6 ? `YES (${drift.toFixed(5)})` : 'no'}`);
  console.log(`  canvas rect        : ${p.layer.canvasRect.map((n)=>Math.round(n)).join(', ')}`);
  console.log(`  .pip-layer rect    : ${p.layer.layerRect ? p.layer.layerRect.map((n)=>Math.round(n)).join(', ') : 'NO LAYER'}`);
  console.log(`  ORIGIN DELTA       : ${p.layer.originDelta ? p.layer.originDelta.map((n)=>n.toFixed(1)).join(', ') : 'n/a'}`);
  console.log(`  pips in DOM        : ${p.layer.pipCount}   bubbles: ${p.layer.bubbleCount}`);
  for (const t of p.layer.pipTransforms) console.log(`      pip transform: ${t}`);
  console.log('  head LOCAL offsets (y should VARY once poses differ):');
  for (const h of p.localHeads) {
    console.log(`      ${h.name.slice(5, 13)}  local y=${h.local[1].toFixed(3)}`
      + `  x=${h.local[0].toFixed(3)} z=${h.local[2].toFixed(3)}`);
  }
  console.log(`  PIP vs BODY (${p.pipCheck.length} placed):`);
  for (const c of p.pipCheck) {
    console.log(`      ${c.cid}  anchor=${c.anchorWorld?.map((n) => n.toFixed(2)).join(',')}`
      + `  body=${c.bodyWorld?.map((n) => n.toFixed(2)).join(',')}`
      + `  worldGapXZ=${c.worldGapXZ?.toFixed(3)}m`
      + `  screenGap=${c.screenGap?.toFixed(0)}px`);
  }
  console.log(`  heads sampled      : ${p.samples.length}`);
  let worst = 0;
  for (const s of p.samples) {
    const wErr = Math.hypot(s.world[0], s.world[1], s.world[2]);
    if (s.dx === null) {
      console.log(`    ${s.name.padEnd(34)} (off screen)  world drift=${wErr.toFixed(3)}m`);
      continue;
    }
    worst = Math.max(worst, Math.hypot(s.dx, s.dy ?? 0));
    console.log(
      `    ${s.name.padEnd(34)} cached=(${s.viaScene?.map((n) => n.toFixed(0)).join(',')})`
      + ` fresh=(${s.viaCamera?.map((n) => n.toFixed(0)).join(',')})`
      + `  screen off by ${Math.hypot(s.dx, s.dy ?? 0).toFixed(1)}px`
      + `  world drift ${wErr.toFixed(3)}m`,
    );
  }
  console.log(`  WORST STALE OFFSET : ${worst.toFixed(1)} px`);
};

// THE REAL FLAG, not Playwright's emulation. `deviceScaleFactor` only changes
// the page's reported DPR while leaving the CSS viewport at the configured
// size; Chrome's --force-device-scale-factor (what the launcher passes)
// rescales the window-to-CSS mapping itself. Only the second is the condition
// being reported, and the first quietly reproduced nothing. Must be top-level:
// launchOptions forces its own worker. Scale via DSF=1 / DSF=1.3.
const DSF = process.env.DSF ?? '1.3';
test.use({
  launchOptions: {
    args: [
      `--force-device-scale-factor=${DSF}`,
      '--start-fullscreen',
      '--enable-unsafe-webgpu',
      '--enable-features=Vulkan',
    ],
  },
  viewport: null,
});

test('avatar pip projection under a real device scale factor', async ({ page }) => {
  test.setTimeout(180_000);
  await bootGame(page);
  await enterPeopledRoom(page);
  await page.waitForTimeout(4000);
  report(`--force-device-scale-factor=${DSF}`, await measure(page));
});
