/** Part-aware half-edge QEM decimator (OI-4787): endpoint-only `v1 -> v0`, preserving all 5 VBOs. */
export interface LodPartMeta { index: number; name?: string; extras?: { part?: string; garment?: string; slot?: string }; }
export type IndexArray = Uint16Array | Uint32Array;
export interface LodResult { lod1: IndexArray; lod2: IndexArray; }

const LOD2_DROP = new Set(['pouch', 'eating_knife', 'ballock_dagger', 'rondel_dagger', 'chatelaine_keys', 'pomander', 'thor_hammer', 'slavic_lunnitsa', 'waist_belt', 'girdle']);
function ratiosFor(meta: LodPartMeta | undefined, p: number): [number, number] {
  const ex = meta?.extras, g = ex?.garment ?? '', sl = ex?.slot ?? '';
  if (ex?.part === 'body' || (p === 0 && !g && !sl && (!meta?.name || meta.name === 'body'))) return [0.45, 0.18];
  if (sl === 'hair' || sl === 'beard' || g.startsWith('hair:') || g.startsWith('beard:')) return [0.18, 0.065];
  return LOD2_DROP.has(g) ? [0.25, 0] : sl === 'belt' || sl === 'jewel' ? [0.25, 0.10] : [0.28, 0.10];
}
function addPlane(Q: Float64Array, v: number, a: number, b: number, c: number, d: number, w: number): void {
  const o = v * 10;
  Q[o] += w * a * a; Q[o + 1] += w * a * b; Q[o + 2] += w * a * c; Q[o + 3] += w * a * d;
  Q[o + 4] += w * b * b; Q[o + 5] += w * b * c; Q[o + 6] += w * b * d; Q[o + 7] += w * c * c; Q[o + 8] += w * c * d; Q[o + 9] += w * d * d;
}
function evalCost(Q: Float64Array, pos: Float32Array, v1: number, v0: number): number {
  const o0 = v0 * 10, o1 = v1 * 10, p0 = v0 * 3, p1 = v1 * 3, x = pos[p0], y = pos[p0 + 1], z = pos[p0 + 2];
  const e = (Q[o0] + Q[o1]) * x * x + 2 * (Q[o0 + 1] + Q[o1 + 1]) * x * y + 2 * (Q[o0 + 2] + Q[o1 + 2]) * x * z + 2 * (Q[o0 + 3] + Q[o1 + 3]) * x
    + (Q[o0 + 4] + Q[o1 + 4]) * y * y + 2 * (Q[o0 + 5] + Q[o1 + 5]) * y * z + 2 * (Q[o0 + 6] + Q[o1 + 6]) * y
    + (Q[o0 + 7] + Q[o1 + 7]) * z * z + 2 * (Q[o0 + 8] + Q[o1 + 8]) * z + (Q[o0 + 9] + Q[o1 + 9]);
  if (!Number.isFinite(e)) return Infinity;
  const dx = pos[p1] - x, dy = pos[p1 + 1] - y, dz = pos[p1 + 2] - z;
  return (e > 0 ? e : 0) + 1e-9 * (dx * dx + dy * dy + dz * dz);
}
export function decimatePacked(positions: Float32Array, colors: Float32Array, indices: IndexArray, parts: ReadonlyArray<LodPartMeta> = []): LodResult {
  const nV = Math.floor(positions.length / 3), nT = Math.floor(indices.length / 3);
  const mkIdx = (len: number): IndexArray => (nV <= 65535 ? new Uint16Array(len) : new Uint32Array(len));
  if (!nV || !nT || colors.length < nV * 4) { const c = mkIdx(nT * 3); c.set(indices.subarray(0, nT * 3)); return { lod1: c, lod2: c.slice() }; }
  const partOf = new Uint8Array(nV), groupOf = new Int32Array(nV);
  for (let v = 0; v < nV; v++) {
    const p = Math.round(Math.max(0, Math.min(1, colors[v * 4 + 3])) * 255), b = colors[v * 4 + 2];
    partOf[v] = p; groupOf[v] = (p << 2) | (b < 0.3 ? 0 : b <= 0.75 ? 1 : 2);
  }
  const tri = new Int32Array(nT * 3), triDead = new Uint8Array(nT), triPart = new Uint8Array(nT), triNorm = new Float32Array(nT * 3);
  const partInit = new Int32Array(256), partAlive = new Int32Array(256), vTris: number[][] = Array.from({ length: nV }, () => []);
  const Q = new Float64Array(nV * 10), edgeInfo = new Map<number, number>(), PACK = 16777216;
  for (let t = 0; t < nT; t++) {
    const a = indices[t * 3], b = indices[t * 3 + 1], c = indices[t * 3 + 2];
    tri[t * 3] = a; tri[t * 3 + 1] = b; tri[t * 3 + 2] = c;
    if (a >= nV || b >= nV || c >= nV || a === b || b === c || c === a) { triDead[t] = 1; continue; }
    const ax = positions[a * 3], ay = positions[a * 3 + 1], az = positions[a * 3 + 2];
    const e1x = positions[b * 3] - ax, e1y = positions[b * 3 + 1] - ay, e1z = positions[b * 3 + 2] - az;
    const e2x = positions[c * 3] - ax, e2y = positions[c * 3 + 1] - ay, e2z = positions[c * 3 + 2] - az;
    const nx = e1y * e2z - e1z * e2y, ny = e1z * e2x - e1x * e2z, nz = e1x * e2y - e1y * e2x, area2 = Math.hypot(nx, ny, nz);
    if (!(area2 > 1e-12)) { triDead[t] = 1; continue; }
    const ux = nx / area2, uy = ny / area2, uz = nz / area2, d = -(ux * ax + uy * ay + uz * az);
    triNorm[t * 3] = ux; triNorm[t * 3 + 1] = uy; triNorm[t * 3 + 2] = uz;
    addPlane(Q, a, ux, uy, uz, d, area2); addPlane(Q, b, ux, uy, uz, d, area2); addPlane(Q, c, ux, uy, uz, d, area2);
    const p = partOf[a]; triPart[t] = p; partInit[p]++; partAlive[p]++;
    vTris[a].push(t); vTris[b].push(t); vTris[c].push(t);
    for (let k = 0; k < 3; k++) {
      const u = k === 0 ? a : k === 1 ? b : c, w = k === 0 ? b : k === 1 ? c : a;
      const key = u < w ? u * nV + w : w * nV + u, prev = edgeInfo.get(key);
      edgeInfo.set(key, prev === undefined ? PACK + t : prev + PACK);
    }
  }
  // border flags: 1 open border, 2 part/band seam, 4 non-manifold
  const border = new Uint8Array(nV);
  for (const [key, packed] of edgeInfo) {
    const cnt = Math.floor(packed / PACK), t = packed - cnt * PACK, u = Math.floor(key / nV), v = key - u * nV, seam = groupOf[u] !== groupOf[v];
    if (seam) { border[u] |= 2; border[v] |= 2; }
    if (cnt === 1) { border[u] |= 1; border[v] |= 1; } else if (cnt > 2) { border[u] |= 4; border[v] |= 4; }
    if (cnt === 1 || seam) {
      const ex = positions[v * 3] - positions[u * 3], ey = positions[v * 3 + 1] - positions[u * 3 + 1], ez = positions[v * 3 + 2] - positions[u * 3 + 2];
      const len2 = ex * ex + ey * ey + ez * ez;
      if (len2 > 1e-12) {
        const bx = ey * triNorm[t * 3 + 2] - ez * triNorm[t * 3 + 1], by = ez * triNorm[t * 3] - ex * triNorm[t * 3 + 2], bz = ex * triNorm[t * 3 + 1] - ey * triNorm[t * 3], bl = Math.hypot(bx, by, bz);
        if (bl > 1e-12) {
          const ux = bx / bl, uy = by / bl, uz = bz / bl, bd = -(ux * positions[u * 3] + uy * positions[u * 3 + 1] + uz * positions[u * 3 + 2]);
          addPlane(Q, u, ux, uy, uz, bd, 100 * len2); addPlane(Q, v, ux, uy, uz, bd, 100 * len2);
        }
      }
    }
  }
  const metaByIdx = new Map<number, LodPartMeta>(parts.map((m) => [m.index, m]));
  const target1 = new Int32Array(256), target2 = new Int32Array(256);
  for (let p = 0; p < 256; p++) {
    const n = partInit[p]; if (!n) continue;
    const [r1, r2] = ratiosFor(metaByIdx.get(p), p);
    target1[p] = n >= 4 ? Math.max(4, Math.round(n * r1)) : n;
    target2[p] = r2 === 0 ? 0 : (n >= 4 ? Math.max(4, Math.round(n * r2)) : n);
  }
  let hC = new Float64Array(2048), hF = new Int32Array(2048), hT = new Int32Array(2048), hVF = new Int32Array(2048), hVT = new Int32Array(2048), hN = 0;
  const hLt = (a: number, b: number) => (hC[a] !== hC[b] ? hC[a] < hC[b] : hF[a] !== hF[b] ? hF[a] < hF[b] : hT[a] < hT[b]);
  const hSw = (a: number, b: number) => {
    const x = hC[a]; hC[a] = hC[b]; hC[b] = x;
    let i = hF[a]; hF[a] = hF[b]; hF[b] = i; i = hT[a]; hT[a] = hT[b]; hT[b] = i;
    i = hVF[a]; hVF[a] = hVF[b]; hVF[b] = i; i = hVT[a]; hVT[a] = hVT[b]; hVT[b] = i;
  };
  const dead = new Uint8Array(nV), ver = new Int32Array(nV), nbStamp = new Int32Array(nV), seenStamp = new Int32Array(nV);
  let stamp = 0;
  const tryPush = (v1: number, v0: number): void => {
    if (v1 === v0 || dead[v1] || dead[v0] || groupOf[v1] !== groupOf[v0] || (border[v1] & 4) || (border[v1] & ~border[v0])) return;
    const cost = evalCost(Q, positions, v1, v0); if (!Number.isFinite(cost)) return;
    if (hN >= hC.length) {
      const cap = hC.length * 2, g = <T extends Float64Array | Int32Array>(a: T, C: new (k: number) => T): T => { const r = new C(cap); r.set(a); return r; };
      hC = g(hC, Float64Array); hF = g(hF, Int32Array); hT = g(hT, Int32Array); hVF = g(hVF, Int32Array); hVT = g(hVT, Int32Array);
    }
    let i = hN++; hC[i] = cost; hF[i] = v1; hT[i] = v0; hVF[i] = ver[v1]; hVT[i] = ver[v0];
    while (i > 0) { const p = (i - 1) >> 1; if (!hLt(i, p)) break; hSw(i, p); i = p; }
  };
  const canCollapse = (v1: number, v0: number): boolean => {
    const s = ++stamp;
    for (const t of vTris[v0]) if (!triDead[t]) for (let k = 0; k < 3; k++) { const w = tri[t * 3 + k]; if (w !== v0) nbStamp[w] = s; }
    let shared = 0, common = 0;
    const x0 = positions[v0 * 3], y0 = positions[v0 * 3 + 1], z0 = positions[v0 * 3 + 2], x1 = positions[v1 * 3], y1 = positions[v1 * 3 + 1], z1 = positions[v1 * 3 + 2];
    for (const t of vTris[v1]) {
      if (triDead[t]) continue;
      const i0 = tri[t * 3], i1 = tri[t * 3 + 1], i2 = tri[t * 3 + 2];
      const a = i0 === v1 ? i1 : i1 === v1 ? i2 : i0, b = i0 === v1 ? i2 : i1 === v1 ? i0 : i1;
      if (a === v0 || b === v0) { const o = a === v0 ? b : a; if (nbStamp[o] === s && seenStamp[o] !== s) { seenStamp[o] = s; common++; } shared++; continue; }
      if (nbStamp[a] === s && seenStamp[a] !== s) { seenStamp[a] = s; common++; }
      if (nbStamp[b] === s && seenStamp[b] !== s) { seenStamp[b] = s; common++; }
      const ax = positions[a * 3], ay = positions[a * 3 + 1], az = positions[a * 3 + 2], bx = positions[b * 3], by = positions[b * 3 + 1], bz = positions[b * 3 + 2];
      const onx = (ay - y1) * (bz - z1) - (az - z1) * (by - y1), ony = (az - z1) * (bx - x1) - (ax - x1) * (bz - z1), onz = (ax - x1) * (by - y1) - (ay - y1) * (bx - x1);
      const nnx = (ay - y0) * (bz - z0) - (az - z0) * (by - y0), nny = (az - z0) * (bx - x0) - (ax - x0) * (bz - z0), nnz = (ax - x0) * (by - y0) - (ay - y0) * (bx - x0);
      const lNew2 = nnx * nnx + nny * nny + nnz * nnz;
      if (lNew2 < 1e-18) return false;
      const dot = onx * nnx + ony * nny + onz * nnz;
      if (dot <= 0 || dot * dot <= 0.01 * (onx * onx + ony * ony + onz * onz) * lNew2) return false;
    }
    return shared > 0 && common <= shared && !((border[v1] & 1) && (border[v0] & 1) && shared !== 1);
  };
  const runStage = (targets: Int32Array): void => {
    const pushed = new Set<number>();
    for (let t = 0; t < nT; t++) {
      if (triDead[t] || partAlive[triPart[t]] <= targets[triPart[t]]) continue;
      const a = tri[t * 3], b = tri[t * 3 + 1], c = tri[t * 3 + 2];
      for (let k = 0; k < 3; k++) {
        const u = k === 0 ? a : k === 1 ? b : c, w = k === 0 ? b : k === 1 ? c : a, key = u < w ? u * nV + w : w * nV + u;
        if (!pushed.has(key)) { pushed.add(key); tryPush(u, w); tryPush(w, u); }
      }
    }
    while (hN > 0) {
      const idx = --hN;
      if (idx > 0) { hSw(0, idx); for (let i = 0; ;) { const l = i * 2 + 1, r = l + 1; let m = i; if (l < hN && hLt(l, m)) m = l; if (r < hN && hLt(r, m)) m = r; if (m === i) break; hSw(i, m); i = m; } }
      const v1 = hF[idx], v0 = hT[idx];
      if (dead[v1] || dead[v0] || v1 === v0 || ver[v1] !== hVF[idx] || ver[v0] !== hVT[idx]) continue;
      if (partAlive[partOf[v1]] <= targets[partOf[v1]] || !canCollapse(v1, v0)) continue;
      dead[v1] = 1; ver[v0]++; border[v0] |= border[v1];
      for (let k = 0; k < 10; k++) Q[v0 * 10 + k] += Q[v1 * 10 + k];
      const list0 = vTris[v0];
      for (const t of vTris[v1]) {
        if (triDead[t]) continue;
        const o = t * 3;
        if (tri[o] === v1) tri[o] = v0; if (tri[o + 1] === v1) tri[o + 1] = v0; if (tri[o + 2] === v1) tri[o + 2] = v0;
        if (tri[o] === tri[o + 1] || tri[o + 1] === tri[o + 2] || tri[o + 2] === tri[o]) { triDead[t] = 1; partAlive[triPart[t]]--; } else list0.push(t);
      }
      vTris[v1].length = 0;
      let w = 0; const s = ++stamp, more = partAlive[partOf[v0]] > targets[partOf[v0]];
      for (let i = 0; i < list0.length; i++) {
        const t = list0[i]; if (triDead[t]) continue;
        list0[w++] = t;
        if (more) for (let k = 0; k < 3; k++) { const nb = tri[t * 3 + k]; if (nb !== v0 && seenStamp[nb] !== s) { seenStamp[nb] = s; tryPush(nb, v0); tryPush(v0, nb); } }
      }
      list0.length = w;
    }
  };
  const snap = (): IndexArray => {
    let alive = 0; for (let t = 0; t < nT; t++) if (!triDead[t]) alive++;
    const out = mkIdx(alive * 3); let k = 0;
    for (let t = 0; t < nT; t++) if (!triDead[t]) { out[k++] = tri[t * 3]; out[k++] = tri[t * 3 + 1]; out[k++] = tri[t * 3 + 2]; }
    return out;
  };
  runStage(target1); const lod1 = snap();
  for (let t = 0; t < nT; t++) if (!triDead[t] && target2[triPart[t]] === 0) { triDead[t] = 1; partAlive[triPart[t]]--; }
  runStage(target2);
  return { lod1, lod2: snap() };
}
