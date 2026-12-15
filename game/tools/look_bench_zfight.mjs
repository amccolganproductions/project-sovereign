/**
 * look_bench_zfight.mjs — the look bench's z-fight instruments (--zfight).
 *
 * A still screenshot cannot see z-fighting: it is a FLICKER, two surfaces at
 * (nearly) the same depth taking turns to win the depth test as the camera
 * moves. This module measures it two ways, both from inside the page.
 *
 * 1. THE FLICKER DETECTOR (zfightShot, per pose). Everything that moves is
 *    frozen first: the bench shoots with no presence and no weather at a
 *    fixed noon (look_bench.py --zfight), the engine's render loop is stopped
 *    and performance.now / Date.now are pinned, so every scene.render() is
 *    the same instant and dt is 0 (the rig does not ease, shaders on a clock
 *    do not advance, particles do not step). Then:
 *
 *      warm      a few renders at the true projection;
 *      control   C more renders at the true projection: any pixel that still
 *                changes is ANIMATED (something off the clock — a random
 *                flicker) and is masked out, never counted;
 *      jitter    K renders, each with a DEPTH-ONLY jitter of the projection:
 *                the near plane of the projection matrix is scaled by
 *                1 + eps (eps ~ 1e-5 .. 1e-3) and the matrix frozen on the
 *                camera for that one frame. The x and y rows of a
 *                perspective matrix do not depend on the near plane, so
 *                coverage, shading, texture sampling and fog are
 *                bit-identical frame to frame; only the value written to and
 *                tested against the depth buffer moves (by 1 .. hundreds of
 *                24-bit steps, depending on distance). A pixel whose colour
 *                changes under that jitter is therefore, by construction, a
 *                DEPTH CONFLICT: two surfaces whose depths are within the
 *                buffer's resolution there. The camera itself never moves,
 *                so edge aliasing — the usual false positive of a jitter
 *                test — cannot appear. (--zfight-mode orbit instead nudges
 *                the camera by a sub-milliradian orbit and a 1e-5 radius
 *                change, the way a player's camera actually moves; it sees
 *                the same fights plus edge shimmer.)
 *
 *    A conflict pixel's heat is how many of the K frames changed it. Real
 *    z-fighting covers FACES: the conflict pixels form patches and stripes.
 *    A 1-px line where two surfaces merely MEET at an angle (a wall's foot on
 *    the ground, a beam into a wall) also conflicts, and is not a fight. So
 *    the conflict mask is dilated by a couple of pixels and labelled into
 *    connected components, and each component is classed by its SHAPE: its
 *    WIDTH (the conflict pixels' spread across their principal axis, as a
 *    band's width) and its FILL (pixels per unit of that spread's area). A
 *    patch — solid, speckled or striped — is wide and filled; a contact line,
 *    straight, diagonal or bent, is neither; a component under minPatch
 *    pixels is a speck (still counted, and drawn). The worst patches are then
 *    PICKED: scene.multiPick at a few of their pixels, every enabled visible
 *    mesh (thin instances included — picking is switched on for the pick
 *    and back off), the hits sorted by distance, and the surfaces within a
 *    hair of the first hit named — mesh, thin instance, gap, normal.
 *
 *    Output beside the shot: <shot>.zfight.png (a heat map over the dimmed
 *    frame: yellow→red by flip count, blue = animated/masked, magenta boxes
 *    round the ranked patches) and <shot>.zfight.json (the numbers, the
 *    patches, their picks and the mesh pairs they name).
 *
 *    VALIDATION (--zfight-plant): two rows of planted panel pairs are put in
 *    front of the camera before the capture — a red back panel and a smaller
 *    green front panel at gaps of 0, 1 mm, 5 mm, 2 cm and 10 cm, one row
 *    standing (a facade) and one lying flat (a paving) — and each pair's
 *    conflict pixels are counted inside its own projected box. A 0 gap must
 *    fight; a gap wider than the depth resolution at that range must not.
 *
 * 2. THE STATIC CHECK (zfightStatic, per scene), in the spirit of
 *    test/wall-overlap.spec.ts but for every mesh in the scene: every
 *    triangle of every enabled source is carried into the world through its
 *    thin-instance matrices, bucketed by plane (normal to ~1°, offset in
 *    bins of eps), and every pair of triangles in one plane (within eps)
 *    whose footprints OVERLAP is measured (the exact overlap area, by
 *    clipping one triangle by the other in the plane). Pairs facing the same
 *    way, or either double-sided, are what can fight; opposite faces that
 *    merely touch (walls that abut) are not counted. The counts go out per
 *    pair of meshes, with a gap histogram and worked examples, in
 *    <scene>.zstatic.json.
 */
import fs from 'node:fs';
import path from 'node:path';

/** Defaults; look_bench.py passes its flags through job.zfight. */
export const ZF_DEFAULTS = {
  mode: 'depth',
  frames: 10,
  control: 3,
  warm: 3,
  threshold: 6,
  minChanges: 1,
  dilate: 2,
  minPatch: 24,
  // A patch is WIDE (the conflict pixels' spread across their principal
  // axis, as the width of a uniform band) and FILLED (pixels per unit of the
  // spread's ellipse): a contact line, straight, diagonal or bent, is
  // neither; a fight over a face — solid, speckled or striped — is both.
  minWidth: 3,
  minFill: 0.12,
  maxPatches: 10,
  picksPerPatch: 4,
  plant: false,
  static: true,
  staticEps: 0.03,
  staticMinArea: 0.0004,
};

// ---------------------------------------------------------------------------
// page side — these functions are serialised into the page: self-contained.
// ---------------------------------------------------------------------------

/** Plant the validation pairs round the camera's target. Returns their names
 *  and front-panel corners so the capture can count each one's conflicts. */
function pagePlant(cfg) {
  const s = window.__sovereign.scene();
  const cam = s.activeCamera;
  const MeshCls = s.meshes.find((m) => m.getClassName() === 'Mesh').constructor;
  const src = s.materials.find((m) => m.getClassName() === 'StandardMaterial');
  if (!src) return { ok: false, why: 'no StandardMaterial to borrow the class of' };
  const MatCls = src.constructor;
  const Col = src.emissiveColor.constructor;
  const V3 = cam.position.constructor;
  const gaps = cfg.gaps ?? [0, 0.001, 0.005, 0.02, 0.1];
  const target = cam.target.clone();
  const eye = cam.position.clone();
  const dist = V3.Distance(eye, target);
  const fwd = target.subtract(eye).normalize();
  const up = new V3(0, 1, 0);
  const right = V3.Cross(up, fwd).normalize();
  const S = Math.max(0.8, dist * 0.045);
  const spacing = S * 1.5;
  const mat = (name, r, g, b) => {
    const m = new MatCls(name, s);
    m.disableLighting = true;
    m.emissiveColor = new Col(r, g, b);
    m.diffuseColor = new Col(0, 0, 0);
    m.specularColor = new Col(0, 0, 0);
    m.backFaceCulling = false;
    return m;
  };
  const red = mat('zfplant:red', 0.9, 0.12, 0.1);
  const green = mat('zfplant:green', 0.15, 0.85, 0.2);
  const made = [];
  const quad = (name, c, u, v, hu, hv, material) => {
    const m = new MeshCls(name, s);
    const p = [];
    for (const [a, b] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) {
      p.push(c.x + u.x * a * hu + v.x * b * hv, c.y + u.y * a * hu + v.y * b * hv, c.z + u.z * a * hu + v.z * b * hv);
    }
    const n = V3.Cross(u, v).normalize();
    m.setVerticesData('position', p, false);
    m.setVerticesData('normal', [n.x, n.y, n.z, n.x, n.y, n.z, n.x, n.y, n.z, n.x, n.y, n.z], false);
    m.setIndices([0, 1, 2, 0, 2, 3]);
    m.material = material;
    m.isPickable = true;
    // Its own rendering group (the depth buffer is cleared before it): the
    // pair must fight each other and nothing else, and no roof may hide it
    // when the pose's target sits inside a building.
    m.renderingGroupId = 1;
    made.push(m);
    return p;
  };
  const plants = [];
  gaps.forEach((gap, i) => {
    const off = (i - (gaps.length - 1) / 2) * spacing;
    // Standing: a facade facing the eye in plan, its foot a little above the
    // ground so it fights nothing but its own partner.
    const cs = target.add(right.scale(off)).add(up.scale(S * 0.7));
    const toEye = eye.subtract(cs);
    toEye.y = 0;
    const nh = toEye.normalize();
    const uh = V3.Cross(up, nh).normalize();
    quad(`zfplant:stand:${gap}:back`, cs, uh, up, S / 2, S / 2, red);
    const fsq = quad(`zfplant:stand:${gap}:front`, cs.add(nh.scale(gap)), uh, up, S * 0.3, S * 0.3, green);
    plants.push({ row: 'stand', gap, corners: fsq, dist: V3.Distance(eye, cs) });
    // Lying: a paving, floating clear of the ground.
    const cl = target.add(right.scale(off)).add(up.scale(S * 1.9)).add(fwd.scale(-S * 0.2));
    const fz = new V3(fwd.x, 0, fwd.z).normalize();
    const ux = V3.Cross(up, fz).normalize();
    quad(`zfplant:lie:${gap}:back`, cl, ux, fz, S / 2, S / 2, red);
    const fl = quad(`zfplant:lie:${gap}:front`, cl.add(up.scale(gap)), ux, fz, S * 0.3, S * 0.3, green);
    plants.push({ row: 'lie', gap, corners: fl, dist: V3.Distance(eye, cl) });
  });
  window.__zfPlants = made.concat([red, green]);
  return { ok: true, size: S, plants };
}

function pageUnplant() {
  for (const x of window.__zfPlants ?? []) x.dispose();
  window.__zfPlants = [];
  return true;
}

/** The flicker capture. See the module docstring. */
async function pageCapture(cfg) {
  const s = window.__sovereign.scene();
  const eng = s.getEngine();
  const cam = s.activeCamera;
  const rig = s.metadata?.rig;
  const canvas = eng.getRenderingCanvas();
  const W = canvas.width;
  const H = canvas.height;
  const N = W * H;
  const t0 = performance.now();
  const loops = (eng._activeRenderLoops ?? []).slice();
  eng.stopRenderLoop();
  const perfNow = performance.now;
  const dateNow = Date.now;
  const T0 = perfNow.call(performance);
  const D0 = dateNow.call(Date);
  performance.now = () => T0;
  Date.now = () => D0;
  const off = new OffscreenCanvas(W, H);
  const ctx = off.getContext('2d', { willReadFrequently: true });
  const n0 = cam.minZ;
  const pose0 = { alpha: cam.alpha, beta: cam.beta, radius: cam.radius };
  // The cascaded shadow generator fits its cascades to the camera through
  // camera.getTransformationMatrix() (view x the camera's CACHED projection).
  // A jittered projection frozen on the camera would re-fit the cascades every
  // frame and the shadows would flicker for a reason that has nothing to do
  // with the depth buffer. So, for the capture, that one accessor answers
  // with the TRUE projection; the scene's own pass (scene.updateTransformMatrix
  // -> camera.getProjectionMatrix) still takes the jittered one.
  const trueProj = cam.getProjectionMatrix(true).clone();
  const ownGT = Object.prototype.hasOwnProperty.call(cam, 'getTransformationMatrix');
  const prevGT = cam.getTransformationMatrix;
  if (cfg.mode !== 'orbit') {
    cam.getTransformationMatrix = function () {
      this._computedViewMatrix.multiplyToRef(trueProj, this._transformMatrix);
      return this._transformMatrix;
    };
  }
  const setCam = (da, db, dr) => {
    cam.alpha = pose0.alpha + da;
    cam.beta = pose0.beta + db;
    cam.radius = pose0.radius * (1 + dr);
    if (rig) {
      rig.alphaGoal = cam.alpha;
      rig.radiusGoal = cam.radius;
      if (typeof rig.setBetaOverride === 'function') rig.setBetaOverride(cam.beta);
    }
  };
  const projAt = (eps) => {
    cam.unfreezeProjectionMatrix();
    cam.minZ = n0 * (1 + eps);
    const m = cam.getProjectionMatrix(true).clone();
    cam.minZ = n0;
    return m;
  };
  const grab = (j) => {
    if (cfg.mode === 'orbit') {
      cam.unfreezeProjectionMatrix();
      setCam(j * 4e-4, j * 2.5e-4, j * 1e-5);
    } else {
      cam.freezeProjectionMatrix(projAt(j));
    }
    eng.beginFrame();
    s.render();
    eng.endFrame();
    ctx.clearRect(0, 0, W, H);
    ctx.drawImage(canvas, 0, 0);
    return ctx.getImageData(0, 0, W, H).data;
  };
  // Depth jitters: signed, spread over two decades so every range sees its
  // pattern move by at least one depth step. Orbit jitters: small multiples.
  const K = cfg.frames;
  const jit = [];
  for (let k = 0; k < K; k++) {
    const sign = k % 2 === 0 ? 1 : -1;
    jit.push(cfg.mode === 'orbit' ? sign * (1 + (k >> 1)) * 0.5 : sign * Math.pow(10, -5 + (2 * k) / Math.max(1, K - 1)));
  }
  const T = cfg.threshold;
  let ref;
  const animated = new Uint8Array(N);
  const changes = new Uint8Array(N);
  let renderFrames = 0;
  try {
    for (let w = 0; w < cfg.warm; w++) { grab(0); renderFrames++; }
    ref = grab(0);
    renderFrames++;
    for (let c = 0; c < cfg.control; c++) {
      const f = grab(0);
      renderFrames++;
      for (let p = 0, i = 0; p < N; p++, i += 4) {
        const d = Math.max(Math.abs(f[i] - ref[i]), Math.abs(f[i + 1] - ref[i + 1]), Math.abs(f[i + 2] - ref[i + 2]));
        if (d > T) animated[p] = 1;
      }
    }
    let prev = ref;
    for (const j of jit.concat([0])) {
      const f = grab(j);
      renderFrames++;
      for (let p = 0, i = 0; p < N; p++, i += 4) {
        const d = Math.max(Math.abs(f[i] - prev[i]), Math.abs(f[i + 1] - prev[i + 1]), Math.abs(f[i + 2] - prev[i + 2]));
        if (d > T && changes[p] < 255) changes[p]++;
      }
      prev = f;
    }
  } finally {
    cam.unfreezeProjectionMatrix();
    cam.minZ = n0;
    if (cfg.mode === 'orbit') setCam(0, 0, 0);
    cam.getProjectionMatrix(true);
    if (ownGT) cam.getTransformationMatrix = prevGT;
    else delete cam.getTransformationMatrix;
    performance.now = perfNow;
    Date.now = dateNow;
    for (const fn of loops) eng.runRenderLoop(fn);
  }
  const captureMs = Math.round(performance.now() - t0);

  // --- the conflict mask, dilated, labelled -------------------------------
  const cand = new Uint8Array(N);
  let candCount = 0;
  let animCount = 0;
  for (let p = 0; p < N; p++) {
    if (animated[p]) animCount++;
    else if (changes[p] >= cfg.minChanges) {
      cand[p] = 1;
      candCount++;
    }
  }
  const R = cfg.dilate;
  const hz = new Uint8Array(N);
  for (let y = 0; y < H; y++) {
    let run = -1e9;
    const row = y * W;
    for (let x = 0; x < W; x++) if (cand[row + x]) { run = x; } else if (x - run <= R) hz[row + x] = 1;
    run = 1e9;
    for (let x = W - 1; x >= 0; x--) if (cand[row + x]) { run = x; hz[row + x] = 1; } else if (run - x <= R) hz[row + x] = 1;
  }
  const dil = new Uint8Array(N);
  for (let x = 0; x < W; x++) {
    let run = -1e9;
    for (let y = 0; y < H; y++) if (hz[y * W + x]) { run = y; dil[y * W + x] = 1; } else if (y - run <= R) dil[y * W + x] = 1;
    run = 1e9;
    for (let y = H - 1; y >= 0; y--) if (hz[y * W + x]) run = y; else if (run - y <= R) dil[y * W + x] = 1;
  }
  const label = new Int32Array(N);
  const stack = new Int32Array(N);
  const comps = [];
  for (let p0 = 0; p0 < N; p0++) {
    if (!dil[p0] || label[p0]) continue;
    const id = comps.length + 1;
    const c = { id, n: 0, sumCh: 0, maxCh: 0, x0: W, y0: H, x1: -1, y1: -1, sx: 0, sy: 0, sxx: 0, syy: 0, sxy: 0 };
    let sp = 0;
    stack[sp++] = p0;
    label[p0] = id;
    while (sp > 0) {
      const p = stack[--sp];
      const x = p % W;
      const y = (p - x) / W;
      if (cand[p]) {
        c.n++;
        c.sumCh += changes[p];
        if (changes[p] > c.maxCh) c.maxCh = changes[p];
        if (x < c.x0) c.x0 = x;
        if (x > c.x1) c.x1 = x;
        if (y < c.y0) c.y0 = y;
        if (y > c.y1) c.y1 = y;
        c.sx += x;
        c.sy += y;
        c.sxx += x * x;
        c.syy += y * y;
        c.sxy += x * y;
      }
      for (let dy = -1; dy <= 1; dy++) {
        const yy = y + dy;
        if (yy < 0 || yy >= H) continue;
        for (let dx = -1; dx <= 1; dx++) {
          const xx = x + dx;
          if (xx < 0 || xx >= W) continue;
          const q = yy * W + xx;
          if (dil[q] && !label[q]) {
            label[q] = id;
            stack[sp++] = q;
          }
        }
      }
    }
    if (c.n > 0) comps.push(c);
  }
  let patchPx = 0;
  let linePx = 0;
  let speckPx = 0;
  for (const c of comps) {
    const w = c.x1 - c.x0 + 1;
    const h = c.y1 - c.y0 + 1;
    c.thickness = c.n / Math.max(w, h);
    // Principal spreads (covariance eigenvalues, +1/12 for the pixel itself).
    const mx = c.sx / c.n;
    const my = c.sy / c.n;
    const vxx = c.sxx / c.n - mx * mx + 1 / 12;
    const vyy = c.syy / c.n - my * my + 1 / 12;
    const vxy = c.sxy / c.n - mx * my;
    const tr = (vxx + vyy) / 2;
    const det = Math.sqrt(Math.max(0, ((vxx - vyy) / 2) ** 2 + vxy * vxy));
    const l1 = tr + det;
    const l2 = Math.max(1 / 12, tr - det);
    c.width = Math.sqrt(12 * l2);
    c.length = Math.sqrt(12 * l1);
    c.fill = c.n / (c.width * c.length);
    c.meanCh = c.sumCh / c.n;
    c.kind = c.n < cfg.minPatch ? 'speck' : c.width >= cfg.minWidth && c.fill >= cfg.minFill ? 'patch' : 'line';
    if (c.kind === 'patch') patchPx += c.n;
    else if (c.kind === 'line') linePx += c.n;
    else speckPx += c.n;
  }
  const patches = comps.filter((c) => c.kind === 'patch').sort((a, b) => b.n - a.n);
  const lines = comps.filter((c) => c.kind === 'line').sort((a, b) => b.n - a.n);

  // --- name what fights -----------------------------------------------------
  const pickable = (m) => m.isEnabled() && m.isVisible && m.visibility > 0 && m.getTotalVertices() > 0 &&
    (m.layerMask & cam.layerMask) !== 0;
  const toggled = [];
  for (const m of s.meshes) {
    if (m.hasThinInstances && !m.thinInstanceEnablePicking) {
      m.thinInstanceEnablePicking = true;
      toggled.push(m);
    }
  }
  const near = cam.minZ;
  const depthStep = (d) => (d * d) / (near * 16777216); // 24-bit, far >> near
  const instCache = new Map();
  const r3 = (v) => Math.round(v * 1000) / 1000;
  const pickAt = (x, y) => {
    const hits = (s.multiPick(x, y, pickable) ?? []).filter((h) => h.hit).sort((a, b) => a.distance - b.distance);
    if (!hits.length) return { at: [x, y], hits: [] };
    const d0 = hits[0].distance;
    const tol = Math.max(0.03, 8 * depthStep(d0));
    const out = [];
    for (const h of hits.slice(0, 6)) {
      const gap = h.distance - d0;
      if (out.length >= 2 && gap > tol) break;
      let nrm = null;
      try {
        const n = h.getNormal(true, true);
        if (n) nrm = [r3(n.x), r3(n.y), r3(n.z)];
      } catch {
        /* a mesh without normals */
      }
      let box = null;
      const pm = h.pickedMesh;
      if (pm && pm.hasThinInstances && (h.thinInstanceIndex ?? -1) >= 0) {
        const all = (instCache.get(pm) ?? (instCache.set(pm, pm.thinInstanceGetWorldMatrices()), instCache.get(pm)));
        const a = all[h.thinInstanceIndex]?.m;
        if (a) {
          box = { c: [r3(a[12]), r3(a[13]), r3(a[14])],
            size: [r3(Math.hypot(a[0], a[1], a[2])), r3(Math.hypot(a[4], a[5], a[6])), r3(Math.hypot(a[8], a[9], a[10]))] };
        }
      }
      out.push({
        mesh: h.pickedMesh?.name ?? '?',
        inst: h.thinInstanceIndex ?? -1,
        box,
        material: h.pickedMesh?.material?.name ?? null,
        dist: r3(h.distance),
        gap: r3(gap),
        normal: nrm,
        point: h.pickedPoint ? [r3(h.pickedPoint.x), r3(h.pickedPoint.y), r3(h.pickedPoint.z)] : null,
      });
    }
    return { at: [x, y], dist: r3(d0), depthStep: Math.round(depthStep(d0) * 1e5) / 1e5, tol: r3(tol), hits: out };
  };
  const pairOf = (pk) => {
    const hs = pk.hits;
    if (hs.length < 2) return hs.length ? `${hs[0].mesh} ~ (alone)` : '(nothing)';
    const a = hs[0];
    const b = hs.slice(1).find((h) => h.gap <= pk.tol && (h.mesh !== a.mesh || h.inst !== a.inst)) ?? null;
    if (!b) return `${a.mesh} ~ (no partner within ${pk.tol} m)`;
    return [a.mesh, b.mesh].sort().join(' ~ ');
  };
  const samplesOf = (c, k) => {
    // The candidate pixels of this component (scan its box), spread by
    // farthest-point sampling from the one nearest its centroid.
    const px = [];
    for (let y = c.y0; y <= c.y1; y++) {
      for (let x = c.x0; x <= c.x1; x++) {
        const p = y * W + x;
        if (cand[p] && label[p] === c.id) px.push(p);
      }
    }
    const cx = c.sx / c.n;
    const cy = c.sy / c.n;
    let best = px[0];
    let bd = Infinity;
    for (const p of px) {
      const d = (p % W - cx) ** 2 + (Math.floor(p / W) - cy) ** 2 - changes[p] * 4;
      if (d < bd) { bd = d; best = p; }
    }
    const out = [best];
    const step = Math.max(1, Math.floor(px.length / 400));
    while (out.length < Math.min(k, px.length)) {
      let far = -1;
      let fd = -1;
      for (let i = 0; i < px.length; i += step) {
        const p = px[i];
        let md = Infinity;
        for (const q of out) md = Math.min(md, (p % W - q % W) ** 2 + (Math.floor(p / W) - Math.floor(q / W)) ** 2);
        if (md > fd) { fd = md; far = p; }
      }
      if (far < 0 || fd <= 0) break;
      out.push(far);
    }
    return out.map((p) => [p % W, Math.floor(p / W)]);
  };
  const pairs = {};
  const top = [];
  try {
    for (const [rank, c] of patches.slice(0, cfg.maxPatches).entries()) {
      const picks = samplesOf(c, cfg.picksPerPatch).map(([x, y]) => pickAt(x + 0.5, y + 0.5));
      const names = {};
      for (const pk of picks) {
        const key = pairOf(pk);
        names[key] = (names[key] ?? 0) + 1;
      }
      const pair = Object.entries(names).sort((a, b) => b[1] - a[1])[0]?.[0] ?? '(nothing)';
      pairs[pair] = (pairs[pair] ?? 0) + c.n;
      top.push({
        rank: rank + 1, pixels: c.n, bbox: [c.x0, c.y0, c.x1, c.y1],
        centroid: [Math.round(c.sx / c.n), Math.round(c.sy / c.n)],
        meanFlips: Math.round(c.meanCh * 100) / 100, maxFlips: c.maxCh,
        width: Math.round(c.width * 10) / 10, length: Math.round(c.length * 10) / 10, fill: Math.round(c.fill * 100) / 100,
        pair, pairVotes: names, picks,
      });
    }
    // The remaining patches still get their pair named (one pick each), so
    // the per-pair tally covers every patch, not only the drawn ten.
    for (const c of patches.slice(cfg.maxPatches, cfg.maxPatches + 60)) {
      const [x, y] = samplesOf(c, 1)[0];
      const pair = pairOf(pickAt(x + 0.5, y + 0.5));
      pairs[pair] = (pairs[pair] ?? 0) + c.n;
    }
  } finally {
    for (const m of toggled) m.thinInstanceEnablePicking = false;
  }

  // --- validation plants: conflicts inside each front panel's box ---------
  let plants = null;
  if (cfg.plants?.length) {
    const V3 = cam.position.constructor;
    const M = s.getTransformMatrix().constructor;
    const vp = cam.viewport.toGlobal(W, H);
    const tm = s.getTransformMatrix();
    plants = cfg.plants.map((pl) => {
      let x0 = W, y0 = H, x1 = 0, y1 = 0;
      for (let i = 0; i < 12; i += 3) {
        const p = V3.Project(new V3(pl.corners[i], pl.corners[i + 1], pl.corners[i + 2]), M.Identity(), tm, vp);
        x0 = Math.min(x0, p.x); x1 = Math.max(x1, p.x); y0 = Math.min(y0, p.y); y1 = Math.max(y1, p.y);
      }
      x0 = Math.max(0, Math.ceil(x0 + 1)); y0 = Math.max(0, Math.ceil(y0 + 1));
      x1 = Math.min(W - 1, Math.floor(x1 - 1)); y1 = Math.min(H - 1, Math.floor(y1 - 1));
      let area = 0;
      let hit = 0;
      for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) { area++; if (cand[y * W + x]) hit++; }
      return { row: pl.row, gap: pl.gap, dist: Math.round(pl.dist * 10) / 10,
        depthStep: Math.round(depthStep(pl.dist) * 1e5) / 1e5, boxPx: area, conflictPx: hit,
        conflictFrac: area ? Math.round((hit / area) * 1000) / 1000 : 0, box: [x0, y0, x1, y1] };
    });
  }

  // --- the heat map -----------------------------------------------------------
  const img = ctx.createImageData(W, H);
  const d = img.data;
  const K1 = K + 1;
  for (let p = 0, i = 0; p < N; p++, i += 4) {
    const g = (0.3 * ref[i] + 0.59 * ref[i + 1] + 0.11 * ref[i + 2]) * 0.42;
    if (cand[p]) {
      const t = Math.min(1, changes[p] / K1);
      d[i] = 255; d[i + 1] = Math.round(235 * (1 - t)); d[i + 2] = 0;
    } else if (animated[p]) {
      d[i] = 30; d[i + 1] = 80; d[i + 2] = 200;
    } else {
      d[i] = g; d[i + 1] = g; d[i + 2] = g;
    }
    d[i + 3] = 255;
  }
  ctx.putImageData(img, 0, 0);
  ctx.lineWidth = 2;
  ctx.font = 'bold 18px sans-serif';
  for (const t of top) {
    const [x0, y0, x1, y1] = t.bbox;
    ctx.strokeStyle = '#ff40ff';
    ctx.strokeRect(x0 - 4, y0 - 4, x1 - x0 + 8, y1 - y0 + 8);
    ctx.fillStyle = '#ff40ff';
    ctx.fillText(`#${t.rank}`, x0 - 4, Math.max(16, y0 - 8));
  }
  if (plants) {
    ctx.strokeStyle = '#40ffff';
    for (const pl of plants) ctx.strokeRect(pl.box[0], pl.box[1], pl.box[2] - pl.box[0], pl.box[3] - pl.box[1]);
  }
  const blob = await off.convertToBlob({ type: 'image/png' });
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let bin = '';
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));

  return {
    heatPng: btoa(bin),
    summary: {
      mode: cfg.mode, frames: K, jitters: jit, threshold: T, size: [W, H], captureMs, renderFrames,
      camera: { minZ: n0, maxZ: cam.maxZ, depthRatio: Math.round(cam.maxZ / n0), radius: r3(pose0.radius) },
      animatedPx: animCount, conflictPx: candCount, patches: patches.length, patchPx,
      lines: lines.length, linePx, speckPx,
      // Patch pixels per million pixels of frame: a size-free severity.
      patchPpm: Math.round((patchPx / N) * 1e6),
    },
    pairs,
    top,
    lines: lines.slice(0, 5).map((c) => ({ pixels: c.n, bbox: [c.x0, c.y0, c.x1, c.y1],
      width: Math.round(c.width * 10) / 10, fill: Math.round(c.fill * 100) / 100 })),
    plants,
  };
}

/** The static coplanar-overlap scan. See the module docstring. */
function pageStatic(cfg) {
  const s = window.__sovereign.scene();
  const t0 = performance.now();
  const EPS = cfg.eps;
  const MIN_AREA = cfg.minArea;
  const COS = Math.cos((cfg.angleDeg ?? 1) * Math.PI / 180);
  const NQ = 40;
  const MAX_TRIS = cfg.maxTris ?? 3_000_000;
  const skipName = /^(wisp:|zfplant|label:|live:|clickMarker)/;
  // Triangles, flat: 9 world coords, canonical normal (3), plane d, facing
  // sign (+1 when the canonical normal is the face's own), mesh, instance.
  let cap = 1 << 16;
  let P = new Float64Array(cap * 9);
  let NRM = new Float32Array(cap * 3);
  let D = new Float64Array(cap);
  let SG = new Int8Array(cap);
  let MI = new Int32Array(cap);
  let II = new Int32Array(cap);
  let nt = 0;
  const grow = () => {
    cap *= 2;
    const g = (A, n) => { const B = new A.constructor(cap * n); B.set(A); return B; };
    P = g(P, 9); NRM = g(NRM, 3); D = g(D, 1); SG = g(SG, 1); MI = g(MI, 1); II = g(II, 1);
  };
  const meshes = [];
  const meshMats = [];
  const skipped = [];
  // Every unit-box instance (MeshBuilder box, size 1: the settlement's
  // walls, trims, roof slabs; the interior's walls), for the BURIED test: an
  // overlap whose point 1 cm in front of the faces lies inside some solid box
  // is inside masonry and can never be seen.
  const boxInv = [];
  const boxGrid = new Map();
  const CELL = 4;
  const gridKey = (ix, iz) => ix * 131071 + iz;
  const isUnitBox = (pos, idx) => {
    if (pos.length !== 72 || idx.length !== 36) return false;
    for (let i = 0; i < pos.length; i++) if (Math.abs(Math.abs(pos[i]) - 0.5) > 1e-6) return false;
    return true;
  };
  for (const m of s.meshes) {
    if (!m.isEnabled() || !m.isVisible || m.visibility === 0 || skipName.test(m.name)) continue;
    // A shadow-only proxy (a crown's blob caster) is never drawn by the eye.
    if (s.activeCamera && (m.layerMask & s.activeCamera.layerMask) === 0) continue;
    const pos = m.getVerticesData?.('position');
    const idx = m.getIndices?.();
    if (!pos || !idx || idx.length < 3) continue;
    const world = m.computeWorldMatrix(true);
    let mats;
    if (m.hasThinInstances) {
      if (!m.thinInstanceCount) continue;
      mats = m.thinInstanceGetWorldMatrices().slice(0, m.thinInstanceCount).map((im) => im.multiply(world));
    } else {
      mats = [world];
    }
    if (nt + (idx.length / 3) * mats.length > MAX_TRIS) {
      skipped.push({ mesh: m.name, tris: (idx.length / 3) * mats.length });
      continue;
    }
    const mat = m.material;
    const dbl = !!mat && mat.backFaceCulling === false;
    const mi = meshes.length;
    // A surface that writes no depth (a decal, a light pool, a glow) cannot
    // fight another such surface: neither is ever tested against the other.
    const noDepthWrite = !!mat && mat.disableDepthWrite === true;
    meshes.push({ name: m.name, material: mat?.name ?? null, doubleSided: dbl, noDepthWrite,
      alpha: !!mat && typeof mat.needAlphaBlending === 'function' && mat.needAlphaBlending(),
      instances: mats.length, tris: idx.length / 3 });
    meshMats.push(mats);
    const nv = pos.length / 3;
    const wp = new Float64Array(nv * 3);
    const unitBox = isUnitBox(pos, idx);
    for (let ii = 0; ii < mats.length; ii++) {
      const a = mats[ii].m;
      if (unitBox) {
        const inv = mats[ii].clone().invert().m;
        const bi = boxInv.length;
        boxInv.push(Float64Array.from(inv));
        let x0 = Infinity, x1 = -Infinity, z0 = Infinity, z1 = -Infinity;
        for (const cx of [-0.5, 0.5]) for (const cy of [-0.5, 0.5]) for (const cz of [-0.5, 0.5]) {
          const wx = a[0] * cx + a[4] * cy + a[8] * cz + a[12];
          const wz = a[2] * cx + a[6] * cy + a[10] * cz + a[14];
          if (wx < x0) x0 = wx; if (wx > x1) x1 = wx; if (wz < z0) z0 = wz; if (wz > z1) z1 = wz;
        }
        for (let ix = Math.floor(x0 / CELL); ix <= Math.floor(x1 / CELL); ix++) {
          for (let iz = Math.floor(z0 / CELL); iz <= Math.floor(z1 / CELL); iz++) {
            const k = gridKey(ix, iz);
            let c = boxGrid.get(k);
            if (!c) boxGrid.set(k, (c = []));
            c.push(bi);
          }
        }
      }
      for (let v = 0; v < nv; v++) {
        const x = pos[v * 3], y = pos[v * 3 + 1], z = pos[v * 3 + 2];
        const w = a[3] * x + a[7] * y + a[11] * z + a[15] || 1;
        wp[v * 3] = (a[0] * x + a[4] * y + a[8] * z + a[12]) / w;
        wp[v * 3 + 1] = (a[1] * x + a[5] * y + a[9] * z + a[13]) / w;
        wp[v * 3 + 2] = (a[2] * x + a[6] * y + a[10] * z + a[14]) / w;
      }
      for (let t = 0; t + 2 < idx.length; t += 3) {
        const i0 = idx[t] * 3, i1 = idx[t + 1] * 3, i2 = idx[t + 2] * 3;
        const ax = wp[i0], ay = wp[i0 + 1], az = wp[i0 + 2];
        const e1x = wp[i1] - ax, e1y = wp[i1 + 1] - ay, e1z = wp[i1 + 2] - az;
        const e2x = wp[i2] - ax, e2y = wp[i2 + 1] - ay, e2z = wp[i2 + 2] - az;
        let nx = e1y * e2z - e1z * e2y;
        let ny = e1z * e2x - e1x * e2z;
        let nz = e1x * e2y - e1y * e2x;
        const len = Math.hypot(nx, ny, nz);
        if (len / 2 < MIN_AREA) continue;
        nx /= len; ny /= len; nz /= len;
        let sg = 1;
        if (nx < -1e-6 || (Math.abs(nx) <= 1e-6 && (ny < -1e-6 || (Math.abs(ny) <= 1e-6 && nz < 0)))) {
          nx = -nx; ny = -ny; nz = -nz; sg = -1;
        }
        if (nt >= cap) grow();
        const o = nt * 9;
        P[o] = ax; P[o + 1] = ay; P[o + 2] = az;
        P[o + 3] = wp[i1]; P[o + 4] = wp[i1 + 1]; P[o + 5] = wp[i1 + 2];
        P[o + 6] = wp[i2]; P[o + 7] = wp[i2 + 1]; P[o + 8] = wp[i2 + 2];
        NRM[nt * 3] = nx; NRM[nt * 3 + 1] = ny; NRM[nt * 3 + 2] = nz;
        D[nt] = nx * ax + ny * ay + nz * az;
        SG[nt] = sg; MI[nt] = mi; II[nt] = ii;
        nt++;
      }
    }
  }
  // Buckets: quantised normal x plane-offset bin (bin = EPS, so any two
  // planes within EPS fall in one bin or adjacent ones).
  const qn = (v) => Math.round(v * NQ) + NQ;
  const keyOf = (t, db) => ((qn(NRM[t * 3]) * 81 + qn(NRM[t * 3 + 1])) * 81 + qn(NRM[t * 3 + 2])) * 4194304 + (db + 2097152);
  const buckets = new Map();
  for (let t = 0; t < nt; t++) {
    const k = keyOf(t, Math.floor(D[t] / EPS));
    let b = buckets.get(k);
    if (!b) buckets.set(k, (b = []));
    b.push(t);
  }
  // 2D clip area of two triangles in a plane (Sutherland-Hodgman).
  const area2 = (poly) => {
    let a = 0;
    for (let i = 0; i < poly.length; i += 2) {
      const j = (i + 2) % poly.length;
      a += poly[i] * poly[j + 1] - poly[j] * poly[i + 1];
    }
    return a / 2;
  };
  const clip = (subj, clipTri) => {
    let out = subj;
    const ccw = area2(clipTri) > 0;
    for (let e = 0; e < 6 && out.length; e += 2) {
      const ax = clipTri[e], ay = clipTri[e + 1];
      const bx = clipTri[(e + 2) % 6], by = clipTri[(e + 3) % 6];
      const inside = (x, y) => ((bx - ax) * (y - ay) - (by - ay) * (x - ax)) * (ccw ? 1 : -1) >= -1e-12;
      const inp = out;
      out = [];
      for (let i = 0; i < inp.length; i += 2) {
        const px = inp[i], py = inp[i + 1];
        const qx = inp[(i + 2) % inp.length], qy = inp[(i + 3) % inp.length];
        const pin = inside(px, py), qin = inside(qx, qy);
        if (pin) out.push(px, py);
        if (pin !== qin) {
          const d1 = (bx - ax) * (py - ay) - (by - ay) * (px - ax);
          const d2 = (bx - ax) * (qy - ay) - (by - ay) * (qx - ax);
          const t = d1 / (d1 - d2);
          out.push(px + (qx - px) * t, py + (qy - py) * t);
        }
      }
    }
    if (out.length < 6) return { area: 0, cu: 0, cv: 0, poly: out };
    let cu = 0;
    let cv = 0;
    for (let i = 0; i < out.length; i += 2) { cu += out[i]; cv += out[i + 1]; }
    return { area: Math.abs(area2(out)), cu: cu / (out.length / 2), cv: cv / (out.length / 2), poly: out };
  };
  const insideBox = (x, y, z) => {
    const c = boxGrid.get(gridKey(Math.floor(x / CELL), Math.floor(z / CELL)));
    if (!c) return false;
    for (const bi of c) {
      const a = boxInv[bi];
      const lx = a[0] * x + a[4] * y + a[8] * z + a[12];
      if (lx <= -0.4999 || lx >= 0.4999) continue;
      const ly = a[1] * x + a[5] * y + a[9] * z + a[13];
      if (ly <= -0.4999 || ly >= 0.4999) continue;
      const lz = a[2] * x + a[6] * y + a[10] * z + a[14];
      if (lz <= -0.4999 || lz >= 0.4999) continue;
      return true;
    }
    return false;
  };
  // An instance's placement: centre and the lengths of its three axes (for a
  // unit box, its size), so a report names the piece and not only its source.
  const boxOf = (mi, ii) => {
    const a = meshMats[mi]?.[ii]?.m;
    if (!a) return null;
    const q = (v) => Math.round(v * 1000) / 1000;
    return { c: [q(a[12]), q(a[13]), q(a[14])],
      size: [q(Math.hypot(a[0], a[1], a[2])), q(Math.hypot(a[4], a[5], a[6])), q(Math.hypot(a[8], a[9], a[10]))] };
  };
  const tally = new Map();
  let pairsTested = 0;
  let found = 0;
  const r3 = (v) => Math.round(v * 1000) / 1000;
  for (const [k, list] of buckets) {
    const next = buckets.get(k + 1) ?? null;
    if (list.length < 2 && !next) continue;
    const group = next ? list.concat(next) : list;
    const nBase = list.length;
    // The plane's basis from the first triangle's normal.
    const t0n = group[0];
    const nx = NRM[t0n * 3], ny = NRM[t0n * 3 + 1], nz = NRM[t0n * 3 + 2];
    let ux, uy, uz;
    if (Math.abs(nx) < 0.9) { ux = 0; uy = nz; uz = -ny; } else { ux = -nz; uy = 0; uz = nx; }
    const ul = Math.hypot(ux, uy, uz);
    ux /= ul; uy /= ul; uz /= ul;
    const vx = ny * uz - nz * uy, vy = nz * ux - nx * uz, vz = nx * uy - ny * ux;
    const G = group.length;
    const uv = new Float64Array(G * 6);
    const bb = new Float64Array(G * 4);
    for (let gi = 0; gi < G; gi++) {
      const o = group[gi] * 9;
      let u0 = Infinity, u1 = -Infinity, v0 = Infinity, v1 = -Infinity;
      for (let c = 0; c < 3; c++) {
        const x = P[o + c * 3], y = P[o + c * 3 + 1], z = P[o + c * 3 + 2];
        const u = x * ux + y * uy + z * uz;
        const v = x * vx + y * vy + z * vz;
        uv[gi * 6 + c * 2] = u;
        uv[gi * 6 + c * 2 + 1] = v;
        if (u < u0) u0 = u; if (u > u1) u1 = u; if (v < v0) v0 = v; if (v > v1) v1 = v;
      }
      bb[gi * 4] = u0; bb[gi * 4 + 1] = u1; bb[gi * 4 + 2] = v0; bb[gi * 4 + 3] = v1;
    }
    const order = Array.from({ length: G }, (_, i) => i).sort((a, b) => bb[a * 4] - bb[b * 4]);
    const active = [];
    for (const gi of order) {
      const umin = bb[gi * 4];
      for (let a = active.length - 1; a >= 0; a--) if (bb[active[a] * 4 + 1] <= umin) active.splice(a, 1);
      const ti = group[gi];
      for (const gj of active) {
        if (gi >= nBase && gj >= nBase) continue; // both in the next bin: its own turn
        if (bb[gj * 4 + 2] >= bb[gi * 4 + 3] || bb[gi * 4 + 2] >= bb[gj * 4 + 3]) continue;
        const tj = group[gj];
        const gap = Math.abs(D[ti] - D[tj]);
        if (gap >= EPS) continue;
        const dot = NRM[ti * 3] * NRM[tj * 3] + NRM[ti * 3 + 1] * NRM[tj * 3 + 1] + NRM[ti * 3 + 2] * NRM[tj * 3 + 2];
        if (dot < COS) continue;
        const same = SG[ti] === SG[tj];
        if (!same && !meshes[MI[ti]].doubleSided && !meshes[MI[tj]].doubleSided) continue;
        if (meshes[MI[ti]].noDepthWrite && meshes[MI[tj]].noDepthWrite) continue;
        pairsTested++;
        const A = [uv[gi * 6], uv[gi * 6 + 1], uv[gi * 6 + 2], uv[gi * 6 + 3], uv[gi * 6 + 4], uv[gi * 6 + 5]];
        const B = [uv[gj * 6], uv[gj * 6 + 1], uv[gj * 6 + 2], uv[gj * 6 + 3], uv[gj * 6 + 4], uv[gj * 6 + 5]];
        const cl = clip(A, B);
        const ov = cl.area;
        if (ov < MIN_AREA) continue;
        found++;
        // Points over the overlap (its centre, and each corner pulled a fifth
        // of the way in), each carried 1 cm out along the face: the overlap
        // is BURIED only if every one of them lies inside some solid box.
        const fs = SG[ti];
        const pd = D[ti];
        const ox = NRM[ti * 3] * fs * 0.01, oy = NRM[ti * 3 + 1] * fs * 0.01, oz = NRM[ti * 3 + 2] * fs * 0.01;
        const at = (pu, pv) => [pu * ux + pv * vx + pd * nx + ox, pu * uy + pv * vy + pd * ny + oy, pu * uz + pv * vz + pd * nz + oz];
        let buried = insideBox(...at(cl.cu, cl.cv));
        for (let q = 0; buried && q < cl.poly.length && q < 16; q += 2) {
          buried = insideBox(...at(cl.poly[q] * 0.8 + cl.cu * 0.2, cl.poly[q + 1] * 0.8 + cl.cv * 0.2));
        }
        const ma = meshes[MI[ti]].name, mb = meshes[MI[tj]].name;
        const key = ma < mb ? `${ma} ~ ${mb}` : `${mb} ~ ${ma}`;
        let e = tally.get(key);
        if (!e) {
          e = { pair: key, triPairs: 0, area: 0, maxArea: 0, sameInstance: 0, exposed: { triPairs: 0, area: 0 },
            gaps: { lt0_5mm: 0, lt2mm: 0, lt1cm: 0, lt3cm: 0 }, facing: { same: 0, opposite: 0 }, examples: [] };
          tally.set(key, e);
        }
        e.triPairs++;
        e.area += ov;
        if (!buried) { e.exposed.triPairs++; e.exposed.area += ov; }
        if (ov > e.maxArea) e.maxArea = ov;
        if (MI[ti] === MI[tj] && II[ti] === II[tj]) e.sameInstance++;
        if (gap < 0.0005) e.gaps.lt0_5mm++; else if (gap < 0.002) e.gaps.lt2mm++; else if (gap < 0.01) e.gaps.lt1cm++; else e.gaps.lt3cm++;
        if (same) e.facing.same++; else e.facing.opposite++;
        // Examples: the largest EXPOSED overlaps first, then the largest buried.
        const rank = ov + (buried ? 0 : 1e6);
        if (e.examples.length < 6 || rank > e.examples[e.examples.length - 1].rank) {
          const o = ti * 9;
          e.examples.push({ rank, buried, area: r3(ov), gap: Math.round(gap * 1e5) / 1e5,
            normal: [r3(NRM[ti * 3] * SG[ti]), r3(NRM[ti * 3 + 1] * SG[ti]), r3(NRM[ti * 3 + 2] * SG[ti])],
            at: [r3((P[o] + P[o + 3] + P[o + 6]) / 3), r3((P[o + 1] + P[o + 4] + P[o + 7]) / 3), r3((P[o + 2] + P[o + 5] + P[o + 8]) / 3)],
            a: { mesh: ma, inst: II[ti], box: boxOf(MI[ti], II[ti]) }, b: { mesh: mb, inst: II[tj], box: boxOf(MI[tj], II[tj]) } });
          e.examples.sort((x, y) => y.rank - x.rank);
          e.examples.length = Math.min(e.examples.length, 6);
        }
      }
      active.push(gi);
    }
  }
  const rows = [...tally.values()].map((e) => ({ ...e, area: r3(e.area), maxArea: r3(e.maxArea),
    exposed: { triPairs: e.exposed.triPairs, area: r3(e.exposed.area) },
    examples: e.examples.map(({ rank: _r, ...x }) => x) }))
    .sort((a, b) => b.exposed.area - a.exposed.area || b.area - a.area);
  return {
    ms: Math.round(performance.now() - t0), eps: EPS, minArea: MIN_AREA, triangles: nt,
    meshes: meshes.length, unitBoxes: boxInv.length, skipped, pairsTested, overlaps: found,
    exposedOverlaps: rows.reduce((n, r) => n + r.exposed.triPairs, 0), rows, meshList: meshes,
  };
}

// ---------------------------------------------------------------------------
// node side
// ---------------------------------------------------------------------------

export function zfightConfig(job) {
  return job.zfight ? { ...ZF_DEFAULTS, ...job.zfight } : null;
}

/** One pose: plant (optional), capture, unplant, write the heat map + json. */
export async function zfightShot(page, { outDir, base, cfg, log }) {
  let plants = null;
  if (cfg.plant) {
    const pl = await page.evaluate(pagePlant, { gaps: cfg.plantGaps });
    if (pl.ok) plants = pl.plants;
    else log(`  zfight plant failed: ${pl.why}`);
    // A fresh material compiles asynchronously and a mesh whose effect is not
    // ready is simply not drawn: wait until the plants really draw.
    await page.waitForFunction(() => (window.__zfPlants ?? [])
      .filter((m) => m.getClassName?.() === 'Mesh').every((m) => m.isReady(true)), undefined, { timeout: 20000 })
      .catch(() => log('  zfight plants not ready after 20 s'));
    await page.waitForTimeout(500);
  }
  let res;
  try {
    res = await page.evaluate(pageCapture, { ...cfg, plants });
  } finally {
    if (plants) await page.evaluate(pageUnplant);
  }
  fs.writeFileSync(path.join(outDir, `${base}.zfight.png`), Buffer.from(res.heatPng, 'base64'));
  delete res.heatPng;
  fs.writeFileSync(path.join(outDir, `${base}.zfight.json`), JSON.stringify(res, null, 2));
  const sm = res.summary;
  const pairs = Object.entries(res.pairs).sort((a, b) => b[1] - a[1]).slice(0, 4)
    .map(([k, v]) => `${k} (${v}px)`).join('; ');
  log(`  zfight ${base}: conflict=${sm.conflictPx}px patches=${sm.patches} (${sm.patchPx}px, ${sm.patchPpm} ppm) ` +
    `lines=${sm.lines} animated=${sm.animatedPx} depth ${sm.camera.minZ}/${sm.camera.maxZ} (${sm.captureMs} ms)` +
    `${pairs ? `\n      pairs: ${pairs}` : ''}`);
  if (res.plants) {
    log(`      plants: ${res.plants.map((p) => `${p.row}@${p.gap}m d=${p.dist} ${p.conflictPx}/${p.boxPx}`).join(' | ')}`);
  }
  return { base, ...sm, pairs: res.pairs, top: res.top.slice(0, 3).map((t) => ({ rank: t.rank, pixels: t.pixels, pair: t.pair, centroid: t.centroid })), plants: res.plants };
}

/** One scene: the static coplanar-overlap scan. */
export async function zfightStatic(page, { outDir, key, cfg, log }) {
  const res = await page.evaluate(pageStatic, { eps: cfg.staticEps, minArea: cfg.staticMinArea });
  fs.writeFileSync(path.join(outDir, `${key}.zstatic.json`), JSON.stringify(res, null, 2));
  log(`  zstatic ${key}: ${res.triangles} tris in ${res.meshes} meshes, ${res.overlaps} coplanar overlaps ` +
    `(${res.exposedOverlaps} exposed) in ${res.rows.length} mesh pairs (${res.ms} ms)` +
    res.rows.slice(0, 8).map((r) => `\n      ${r.pair}: ${r.triPairs} tri-pairs, ${r.area} m2, exposed ${r.exposed.triPairs} / ${r.exposed.area} m2 ` +
      `(gaps <0.5mm ${r.gaps.lt0_5mm}, <2mm ${r.gaps.lt2mm}, <1cm ${r.gaps.lt1cm}, <3cm ${r.gaps.lt3cm}; ` +
      `facing same ${r.facing.same}/opp ${r.facing.opposite})`).join(''));
  return { key, triangles: res.triangles, overlaps: res.overlaps, exposedOverlaps: res.exposedOverlaps,
    rows: res.rows.map((r) => ({ pair: r.pair, triPairs: r.triPairs, area: r.area, exposed: r.exposed, gaps: r.gaps, facing: r.facing })) };
}

/** zfight.md: one row per shot, one block per scene's static scan. */
export function zfightReport(outDir, shots, statics) {
  const lines = ['# z-fight report', '',
    '| shot | conflict px | patches | patch px | ppm | lines | animated | near/far | top pair |',
    '|---|---:|---:|---:|---:|---:|---:|---|---|'];
  for (const s of shots) {
    const top = Object.entries(s.pairs ?? {}).sort((a, b) => b[1] - a[1])[0];
    lines.push(`| ${s.base} | ${s.conflictPx} | ${s.patches} | ${s.patchPx} | ${s.patchPpm} | ${s.lines} | ${s.animatedPx} | ` +
      `${s.camera.minZ}/${Math.round(s.camera.maxZ)} | ${top ? `${top[0]} (${top[1]})` : ''} |`);
  }
  for (const st of statics) {
    lines.push('', `## static: ${st.key} — ${st.overlaps} overlapping coplanar triangle pairs, ${st.exposedOverlaps} exposed (${st.triangles} triangles)`, '',
      '| mesh pair | tri pairs | area m² | exposed pairs | exposed m² | <0.5mm | <2mm | <1cm | <3cm | same/opp facing |',
      '|---|---:|---:|---:|---:|---:|---:|---:|---:|---|');
    for (const r of st.rows.slice(0, 25)) {
      lines.push(`| ${r.pair} | ${r.triPairs} | ${r.area} | ${r.exposed.triPairs} | ${r.exposed.area} | ${r.gaps.lt0_5mm} | ${r.gaps.lt2mm} | ${r.gaps.lt1cm} | ${r.gaps.lt3cm} | ${r.facing.same}/${r.facing.opposite} |`);
    }
  }
  fs.writeFileSync(path.join(outDir, 'zfight.md'), lines.join('\n') + '\n');
}
