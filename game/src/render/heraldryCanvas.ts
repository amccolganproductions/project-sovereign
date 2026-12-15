/**
 * 3D Heraldry Canvas2D painter & packed 1024x1024 DynamicTexture atlas.
 * Reuses TINCTURE_RGB, SPOTS, CHARGES and primsBox from ui/heraldry/ (zero 2D/3D drift).
 */
import { DynamicTexture, Texture, type Scene } from '@babylonjs/core';
import { INK, SHIELD, SPOTS, TINCTURE_RGB, type ArmsSpec } from '../ui/heraldry/index';
import { CHARGES, type Prim } from '../ui/heraldry/charges';
import { primsBox, type Box } from '../ui/heraldry/geom';
import { selfHealMips } from './textureHeal';

export type HeraldryMode = 'shield' | 'banner' | 'tapestry' | 'pavilion';
export interface PaintArmsOpts { folds?: boolean; border?: boolean; }
export interface AtlasUvRect { u0: number; v0: number; u1: number; v1: number; }

const ATLAS_GRID = 4, ATLAS_CELL = 256, ATLAS_SIZE = 1024, ATLAS_MAX = 16, ATLAS_PAD = 1;
const PATHS = new Map<string, Path2D>();
const BOXES: Record<string, Box> = {};
const pathOf = (d: string): Path2D => {
  let p = PATHS.get(d);
  if (!p) { p = new Path2D(d); PATHS.set(d, p); }
  return p;
};
const boxOf = (kind: string): Box => (BOXES[kind] ??= primsBox(CHARGES[kind]));

/** Convert a heraldic tincture name to its `#rrggbb` hex colour from TINCTURE_RGB. */
export function tinctureHex(tincture: string): string {
  const c = TINCTURE_RGB[tincture] ?? [0.5, 0.5, 0.5];
  return '#' + c.map((v) => Math.round(v * 255).toString(16).padStart(2, '0')).join('');
}

function fillPoly(ctx: CanvasRenderingContext2D, pts: readonly [number, number][], fill: string, stroke?: string, sw = 0): void {
  ctx.beginPath();
  ctx.moveTo(pts[0][0], pts[0][1]);
  for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
  ctx.closePath();
  ctx.fillStyle = fill;
  ctx.fill();
  if (stroke && sw > 0) { ctx.strokeStyle = stroke; ctx.lineWidth = sw; ctx.lineJoin = 'round'; ctx.stroke(); }
}

function paintField(ctx: CanvasRenderingContext2D, div: string, t1: string, t2?: string): void {
  const a = tinctureHex(t1), b = tinctureHex(t2 ?? t1);
  const rect = (x: number, y: number, w: number, h: number, c: string) => { ctx.fillStyle = c; ctx.fillRect(x, y, w, h); };
  switch (div) {
    case 'per_pale': rect(0, 0, 50, 120, a); rect(50, 0, 50, 120, b); return;
    case 'per_fess': rect(0, 0, 100, 56, a); rect(0, 56, 100, 64, b); return;
    case 'per_bend': rect(0, 0, 100, 120, b); fillPoly(ctx, [[0, 0], [100, 0], [100, 120]], a); return;
    case 'per_chevron': rect(0, 0, 100, 120, a); fillPoly(ctx, [[50, 44], [104, 104], [104, 124], [-4, 124], [-4, 104]], b); return;
    case 'per_saltire':
      rect(0, 0, 100, 120, b);
      fillPoly(ctx, [[0, 0], [100, 0], [50, 56]], a); fillPoly(ctx, [[0, 120], [100, 120], [50, 56]], a); return;
    case 'quarterly': rect(0, 0, 100, 120, b); rect(0, 0, 50, 56, a); rect(50, 56, 50, 64, a); return;
    case 'paly': rect(0, 0, 100, 120, a); for (let i = 1; i < 6; i += 2) rect((i * 100) / 6, 0, 100 / 6, 120, b); return;
    case 'barry': rect(0, 0, 100, 120, a); for (let i = 1; i < 6; i += 2) rect(0, i * 20, 100, 20, b); return;
    case 'bendy':
      rect(0, 0, 100, 120, a);
      for (let i = -3; i < 6; i += 2) { const o = i * 26; fillPoly(ctx, [[o, 0], [o + 26, 0], [o + 146, 120], [o + 120, 120]], b); }
      return;
    case 'chequy':
      rect(0, 0, 100, 120, a);
      for (let r = 0; r < 6; r++) for (let c = 0; c < 5; c++) if ((r + c) % 2) rect(c * 20, r * 20, 20, 20, b);
      return;
    case 'gyronny': {
      rect(0, 0, 100, 120, a);
      const rim: [number, number][] = [[0, 0], [50, -10], [100, 0], [110, 56], [100, 120], [50, 130], [0, 120], [-10, 56]];
      for (let i = 0; i < 8; i += 2) fillPoly(ctx, [[50, 56], rim[i], rim[(i + 1) % 8]], b);
      return;
    }
    default: rect(0, 0, 100, 120, a);
  }
}

const ORD_POLYS: Record<string, readonly [number, number][]> = {
  fess: [[-4, 42], [104, 42], [104, 72], [-4, 72]],
  pale: [[35, -4], [65, -4], [65, 124], [35, 124]],
  bend: [[-4, -14], [14, -14], [104, 94], [104, 120], [86, 120], [-4, 12]],
  bend_sinister: [[104, -14], [86, -14], [-4, 94], [-4, 120], [14, 120], [104, 12]],
  chevron: [[50, 28], [106, 88], [106, 110], [50, 52], [-6, 110], [-6, 88]],
  cross: [[39, -4], [61, -4], [61, 44], [104, 44], [104, 66], [61, 66], [61, 124], [39, 124], [39, 66], [-4, 66], [-4, 44], [39, 44]],
  saltire: [[-4, 4], [8, -6], [50, 42], [92, -6], [104, 4], [60, 54], [104, 108], [92, 124], [50, 68], [8, 124], [-4, 108], [40, 54]],
  chief: [[-4, -4], [104, -4], [104, 34], [-4, 34]],
  canton: [[-4, -4], [40, -4], [40, 40], [-4, 40]],
  pile: [[22, -4], [78, -4], [50, 96]],
};

function paintOrdinary(ctx: CanvasRenderingContext2D, kind: string, fill: string, isShield: boolean): void {
  if (kind === 'bordure') {
    ctx.strokeStyle = fill; ctx.lineWidth = 22;
    if (isShield) ctx.stroke(pathOf(SHIELD)); else ctx.strokeRect(0, 0, 100, 120);
    return;
  }
  const pts = ORD_POLYS[kind];
  if (pts) fillPoly(ctx, pts, fill, INK, 1.2);
}

function drawPrim(ctx: CanvasRenderingContext2D, p: Prim, fill: string, extra: number): void {
  const ink = extra > 0, f = ink ? INK : fill;
  if (p.k === 'path') {
    const path = pathOf(p.d); ctx.fillStyle = f; ctx.fill(path);
    if (ink) { ctx.strokeStyle = INK; ctx.lineWidth = extra; ctx.lineJoin = 'round'; ctx.stroke(path); }
  } else if (p.k === 'circle') {
    ctx.beginPath(); ctx.arc(p.cx, p.cy, p.r, 0, Math.PI * 2); ctx.fillStyle = f; ctx.fill();
    if (ink) { ctx.strokeStyle = INK; ctx.lineWidth = extra; ctx.stroke(); }
  } else if (p.k === 'ellipse') {
    ctx.beginPath(); ctx.ellipse(p.cx, p.cy, p.rx, p.ry, ((p.rot ?? 0) * Math.PI) / 180, 0, Math.PI * 2);
    ctx.fillStyle = f; ctx.fill();
    if (ink) { ctx.strokeStyle = INK; ctx.lineWidth = extra; ctx.stroke(); }
  } else if (p.k === 'line') {
    ctx.strokeStyle = f; ctx.lineWidth = p.w + extra; ctx.lineCap = 'round'; ctx.lineJoin = 'round';
    ctx.stroke(pathOf(p.d));
  } else if (p.k === 'ring') {
    ctx.beginPath(); ctx.arc(p.cx, p.cy, p.r, 0, Math.PI * 2);
    ctx.strokeStyle = f; ctx.lineWidth = p.w + extra; ctx.stroke();
  }
}

function paintChargeAt(ctx: CanvasRenderingContext2D, kind: string, fill: string,
                       cx: number, cy: number, size: number, outline: number, details: boolean): void {
  const prims = CHARGES[kind];
  if (!prims) return;
  const [x0, y0, x1, y1] = boxOf(kind);
  const room = Math.max(1, size - outline * 2);
  const s = Math.min(room / (x1 - x0 || 1), room / (y1 - y0 || 1));
  ctx.save(); ctx.translate(cx - ((x0 + x1) / 2) * s, cy - ((y0 + y1) / 2) * s); ctx.scale(s, s);
  if (outline > 0) for (const p of prims) drawPrim(ctx, p, fill, outline / s);
  for (const p of prims) drawPrim(ctx, p, fill, 0);
  if (details) {
    ctx.globalAlpha *= 0.7; ctx.strokeStyle = INK; ctx.lineCap = 'round';
    for (const p of prims) if (p.k === 'detail') { ctx.lineWidth = p.w; ctx.stroke(pathOf(p.d)); }
  }
  ctx.restore();
}

function paintChargesRect(ctx: CanvasRenderingContext2D, arms: ArmsSpec, rx: number, ry: number, rw: number, rh: number): void {
  const c = arms.charge;
  if (!c) return;
  const spots = SPOTS[`${arms.ordinary?.kind ?? 'none'}|${c.n}|${c.arr}`] ?? SPOTS['none|1|centre'];
  const fill = tinctureHex(c.t), sx = rw / 100, sy = rh / 120, u = Math.min(sx, sy), det = Math.min(rw, rh) >= 64;
  for (const [x, y, sz] of spots) paintChargeAt(ctx, c.kind, fill, rx + x * sx, ry + y * sy, sz * u, 2.2 * u, det);
}

function paintClothFolds(ctx: CanvasRenderingContext2D, w: number, h: number, folds: number, topShadow: boolean): void {
  for (let i = 0; i < folds; i++) {
    const fx = ((i + 0.5) / folds) * w, hw = (w / folds) * 0.55;
    const g = ctx.createLinearGradient(fx - hw, 0, fx + hw, 0);
    g.addColorStop(0, 'rgba(0,0,0,0)'); g.addColorStop(0.45, 'rgba(0,0,0,0.13)');
    g.addColorStop(0.75, 'rgba(255,255,255,0.05)'); g.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = g; ctx.fillRect(fx - hw, 0, hw * 2, h);
  }
  ctx.fillStyle = 'rgba(0,0,0,0.032)'; for (let y = 0; y < h; y += 4) ctx.fillRect(0, y, w, 1);
  ctx.fillStyle = 'rgba(255,255,255,0.022)'; for (let x = 0; x < w; x += 5) ctx.fillRect(x, 0, 1, h);
  if (topShadow) {
    const tg = ctx.createLinearGradient(0, 0, 0, h * 0.08);
    tg.addColorStop(0, 'rgba(0,0,0,0.28)'); tg.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = tg; ctx.fillRect(0, 0, w, h * 0.08);
  }
}

/** Paint a heraldic ArmsSpec onto `[0, 0, w, h]` (respecting active ctx translation). */
export function paintArmsToCanvas(
  ctx: CanvasRenderingContext2D, arms: ArmsSpec, w: number, h: number, mode: HeraldryMode, opts: PaintArmsOpts = {},
): void {
  if (w <= 0 || h <= 0) return;
  const div = arms.field?.div ?? 'plain', t1 = arms.field?.t?.[0] ?? 'gules', t2 = arms.field?.t?.[1];
  const folds = opts.folds ?? (mode !== 'shield'), border = opts.border ?? (mode !== 'banner');
  ctx.save();
  if (mode === 'shield') {
    ctx.clearRect(0, 0, w, h);
    const u = Math.min(w / 100, h / 120), sp = pathOf(SHIELD);
    ctx.translate((w - 100 * u) / 2, (h - 120 * u) / 2); ctx.scale(u, u);
    ctx.save(); ctx.clip(sp);
    paintField(ctx, div, t1, t2);
    if (arms.ordinary) paintOrdinary(ctx, arms.ordinary.kind, tinctureHex(arms.ordinary.t), true);
    paintChargesRect(ctx, arms, 0, 0, 100, 120);
    if (folds) paintClothFolds(ctx, 100, 120, 4, false);
    const sheen = ctx.createLinearGradient(0, 0, 100, 120);
    sheen.addColorStop(0, 'rgba(255,255,255,0.11)'); sheen.addColorStop(0.55, 'rgba(255,255,255,0)');
    sheen.addColorStop(1, 'rgba(0,0,0,0.13)');
    ctx.fillStyle = sheen; ctx.fill(sp); ctx.restore();
    if (border) { ctx.strokeStyle = INK; ctx.lineWidth = 2.6; ctx.stroke(sp); }
    ctx.restore(); return;
  }
  ctx.beginPath(); ctx.rect(0, 0, w, h); ctx.clip();
  if (mode === 'pavilion') {
    const sec = t2 ?? arms.ordinary?.t ?? arms.charge?.t ?? (t1 === 'or' || t1 === 'argent' ? 'gules' : 'argent');
    const c1 = tinctureHex(t1), c2 = tinctureHex(sec), stripes = 6, sw = w / stripes;
    for (let i = 0; i < stripes; i++) { ctx.fillStyle = i % 2 === 0 ? c1 : c2; ctx.fillRect(i * sw, 0, Math.ceil(sw) + 1, h); }
    if (arms.charge) {
      paintChargeAt(ctx, arms.charge.kind, tinctureHex(arms.charge.t),
        w * 0.5, h * 0.44, Math.min(w, h) * 0.42, (2.2 * Math.min(w, h)) / 100, Math.min(w, h) >= 64);
    }
    if (border) {
      const vh = h * 0.12, vy = h - vh, bar = Math.max(2, h * 0.018);
      ctx.fillStyle = tinctureHex('or'); ctx.fillRect(0, vy - bar, w, bar);
      for (let i = 0; i < stripes; i++) { ctx.fillStyle = i % 2 === 0 ? c2 : c1; ctx.fillRect(i * sw, vy, Math.ceil(sw) + 1, vh); }
    }
    if (folds) paintClothFolds(ctx, w, h, stripes, false);
    ctx.restore(); return;
  }
  const pad = mode === 'tapestry' && border ? Math.round(Math.min(w, h) * 0.06) : 0;
  if (pad > 0) {
    ctx.fillStyle = INK; ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = tinctureHex('or'); ctx.lineWidth = Math.max(2, pad * 0.28);
    ctx.strokeRect(pad * 0.5, pad * 0.5, w - pad, h - pad);
  }
  const rw = w - pad * 2, rh = h - pad * 2;
  ctx.save(); ctx.beginPath(); ctx.rect(pad, pad, rw, rh); ctx.clip();
  ctx.save(); ctx.translate(pad, pad); ctx.scale(rw / 100, rh / 120);
  paintField(ctx, div, t1, t2);
  if (arms.ordinary) paintOrdinary(ctx, arms.ordinary.kind, tinctureHex(arms.ordinary.t), false);
  ctx.restore();
  paintChargesRect(ctx, arms, pad, pad, rw, rh);
  ctx.restore();
  if (mode === 'banner' && border) {
    const ins = Math.max(2, Math.min(w, h) * 0.03);
    ctx.strokeStyle = tinctureHex('or'); ctx.lineWidth = Math.max(1.5, Math.min(w, h) * 0.015);
    ctx.strokeRect(ins, ins, w - ins * 2, h - ins * 2);
  }
  if (folds) paintClothFolds(ctx, w, h, 5, true);
  ctx.restore();
}

const armsCacheKey = (a: ArmsSpec, mode: HeraldryMode, opts?: PaintArmsOpts): string =>
  `${mode}|${opts?.folds ?? ''}|${opts?.border ?? ''}|${a.field?.div ?? ''}:${(a.field?.t ?? []).join(',')}|` +
  `${a.ordinary ? `${a.ordinary.kind}:${a.ordinary.t}` : ''}|${a.charge ? `${a.charge.kind}:${a.charge.t}:${a.charge.n}:${a.charge.arr}` : ''}`;

/** Packs up to 16 unique (arms, mode) tiles into one 1024x1024 (4x4 of 256px)
 *  DynamicTexture with VRAM-pressure mip self-healing. */
export class HeraldryAtlas {
  readonly texture: DynamicTexture;
  private readonly slots = new Map<string, number>();
  private nextSlot = 0;
  private disposed = false;

  constructor(scene: Scene, name = 'heraldryAtlas') {
    this.texture = new DynamicTexture(name, { width: ATLAS_SIZE, height: ATLAS_SIZE }, scene, true, Texture.TRILINEAR_SAMPLINGMODE);
    (this.texture.getContext() as unknown as CanvasRenderingContext2D).clearRect(0, 0, ATLAS_SIZE, ATLAS_SIZE);
    this.texture.hasAlpha = true;
    this.texture.wrapU = Texture.CLAMP_ADDRESSMODE;
    this.texture.wrapV = Texture.CLAMP_ADDRESSMODE;
    this.texture.anisotropicFilteringLevel = 8;
    this.texture.update(true);
    selfHealMips(scene, this.texture);
  }

  /** Allocate (or reuse) an atlas slot `0..15` for `(arms, mode)`. */
  slotOf(arms: ArmsSpec, mode: HeraldryMode, opts?: PaintArmsOpts): number {
    const key = armsCacheKey(arms, mode, opts);
    const hit = this.slots.get(key);
    if (hit !== undefined) return hit;
    if (this.disposed || this.nextSlot >= ATLAS_MAX) return 0;
    const slot = this.nextSlot++;
    const ctx = this.texture.getContext() as unknown as CanvasRenderingContext2D;
    ctx.save(); ctx.translate((slot % ATLAS_GRID) * ATLAS_CELL, Math.floor(slot / ATLAS_GRID) * ATLAS_CELL);
    paintArmsToCanvas(ctx, arms, ATLAS_CELL, ATLAS_CELL, mode, opts);
    ctx.restore();
    this.texture.update(true);
    this.slots.set(key, slot);
    return slot;
  }

  /** UV bounds for `slot` (`v0` bottom, `v1` top under Babylon invertY=true), inset 1 px against mip bleed. */
  uvRect(slot: number): AtlasUvRect {
    const s = Math.max(0, Math.min(ATLAS_MAX - 1, Math.floor(Number.isFinite(slot) ? slot : 0)));
    const col = s % ATLAS_GRID, vRow = ATLAS_GRID - 1 - Math.floor(s / ATLAS_GRID);
    return {
      u0: (col * ATLAS_CELL + ATLAS_PAD) / ATLAS_SIZE, v0: (vRow * ATLAS_CELL + ATLAS_PAD) / ATLAS_SIZE,
      u1: ((col + 1) * ATLAS_CELL - ATLAS_PAD) / ATLAS_SIZE, v1: ((vRow + 1) * ATLAS_CELL - ATLAS_PAD) / ATLAS_SIZE,
    };
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.slots.clear();
    this.texture.dispose();
  }
}
