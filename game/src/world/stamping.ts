import type { Heightfield } from './Heightfield';
import type { LayoutBuilding, LayoutRoad } from '../net/BackendAPI';

const smoothstep = (t: number) => {
  const s = Math.min(1, Math.max(0, t));
  return s * s * (3 - 2 * s);
};

/**
 * Terrain stamping (tier-3 overhaul): carve flat roadbeds along the street
 * network and level a foundation pad under every building lot, directly in
 * the heightfield data BEFORE the terrain mesh is built. This is what kills
 * clipping at the root — the ground conforms to the town, not vice versa.
 *
 * Returns an "urban" mask (0..1 per heightfield cell) — how worked the
 * ground is — which the terrain tinting uses for packed-earth tones.
 */
export function stampSettlement(
  hf: Heightfield,
  buildings: LayoutBuilding[],
  roads: LayoutRoad[],
  roadWidth: (type: string) => number,
): Float32Array {
  const W = hf.width;
  const H = hf.height;
  const data = hf.data;
  const orig = new Float32Array(data); // sample heights from the untouched ground

  const sampleOrig = (x: number, y: number): number => {
    const cx = Math.min(W - 1.001, Math.max(0, x));
    const cy = Math.min(H - 1.001, Math.max(0, y));
    const x0 = Math.floor(cx);
    const y0 = Math.floor(cy);
    const fx = cx - x0;
    const fy = cy - y0;
    const at = (c: number, r: number) => orig[r * W + c];
    return (
      (at(x0, y0) * (1 - fx) + at(x0 + 1, y0) * fx) * (1 - fy) +
      (at(x0, y0 + 1) * (1 - fx) + at(x0 + 1, y0 + 1) * fx) * fy
    );
  };

  const mask = new Float32Array(W * H);

  const blend = (col: number, row: number, target: number, strength: number, urban: number) => {
    if (col < 0 || row < 0 || col >= W || row >= H) return;
    const i = row * W + col;
    data[i] = data[i] * (1 - strength) + target * strength;
    if (urban > mask[i]) mask[i] = urban;
  };

  // --- roadbeds: level the ground along each segment ----------------------
  for (const r of roads) {
    const halfW = roadWidth(r.type) / 2 + 1.4;
    const hA = sampleOrig(r.x1, r.z1);
    const hB = sampleOrig(r.x2, r.z2);
    const dx = r.x2 - r.x1;
    const dz = r.z2 - r.z1;
    const len = Math.hypot(dx, dz);
    if (len < 0.01) continue;
    const minX = Math.floor(Math.min(r.x1, r.x2) - halfW);
    const maxX = Math.ceil(Math.max(r.x1, r.x2) + halfW);
    const minZ = Math.floor(Math.min(r.z1, r.z2) - halfW);
    const maxZ = Math.ceil(Math.max(r.z1, r.z2) + halfW);
    for (let row = minZ; row <= maxZ; row++) {
      for (let col = minX; col <= maxX; col++) {
        const t = Math.min(1, Math.max(0, ((col - r.x1) * dx + (row - r.z1) * dz) / (len * len)));
        const px = r.x1 + dx * t;
        const pz = r.z1 + dz * t;
        const d = Math.hypot(col - px, row - pz);
        if (d > halfW) continue;
        const target = hA + (hB - hA) * t;
        const fall = 1 - smoothstep((d - halfW * 0.45) / (halfW * 0.55));
        blend(col, row, target, 0.85 * fall, 0.85 * fall + 0.15);
      }
    }
  }

  // --- foundation pads: level each lot to its center height ---------------
  for (const b of buildings) {
    const margin = 1.8;
    const hw = b.w / 2 + margin;
    const hl = b.l / 2 + margin;
    const rad = (-b.angle * Math.PI) / 180;
    const cos = Math.cos(rad);
    const sin = Math.sin(rad);
    const target = sampleOrig(b.x, b.z);
    const reach = Math.hypot(hw, hl);
    for (let row = Math.floor(b.z - reach); row <= Math.ceil(b.z + reach); row++) {
      for (let col = Math.floor(b.x - reach); col <= Math.ceil(b.x + reach); col++) {
        const ox = col - b.x;
        const oz = row - b.z;
        // inverse-rotate into the lot's local frame
        const lx = ox * cos + oz * sin;
        const lz = -ox * sin + oz * cos;
        const exceedX = Math.abs(lx) - (hw - margin);
        const exceedZ = Math.abs(lz) - (hl - margin);
        const exceed = Math.max(exceedX, exceedZ);
        if (exceed > margin) continue;
        const fall = exceed <= 0 ? 1 : 1 - smoothstep(exceed / margin);
        blend(col, row, target, 0.92 * fall, 0.45 * fall);
      }
    }
  }

  // --- soften the urban mask so tinting feathers out ----------------------
  const blurred = new Float32Array(mask);
  for (let row = 1; row < H - 1; row++) {
    for (let col = 1; col < W - 1; col++) {
      const i = row * W + col;
      blurred[i] =
        (mask[i] * 2 + mask[i - 1] + mask[i + 1] + mask[i - W] + mask[i + W]) / 6;
    }
  }
  return blurred;
}

/** Bilinear sample of the urban mask at world coords. */
export function sampleMask(mask: Float32Array, hf: Heightfield, x: number, y: number): number {
  const W = hf.width;
  const cx = Math.min(W - 1.001, Math.max(0, x));
  const cy = Math.min(hf.height - 1.001, Math.max(0, y));
  const x0 = Math.floor(cx);
  const y0 = Math.floor(cy);
  const fx = cx - x0;
  const fy = cy - y0;
  const at = (c: number, r: number) => mask[r * W + c];
  return (
    (at(x0, y0) * (1 - fx) + at(x0 + 1, y0) * fx) * (1 - fy) +
    (at(x0, y0 + 1) * (1 - fx) + at(x0 + 1, y0 + 1) * fx) * fy
  );
}
