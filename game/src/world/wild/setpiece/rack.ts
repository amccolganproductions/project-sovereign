import type { Scene } from '@babylonjs/core';
import { Color3, DynamicTexture, Material, StandardMaterial, Texture } from '@babylonjs/core';
import { addCloudShadow } from '../../../render/cloudShadow';
import { addSnow, sceneSnow } from '../../../render/snowCover';
import { rngOf } from '../layout';
import type { SetPieceKit, SetPieceObstacle, ShapeGroup, V3 } from './kit';
import { groupBase, rectAlong, vary, wind } from './kit';

/**
 * A NET RACK ("Drying Rack"): two A-frame trestles of poles lashed at the
 * top, a ridge pole across them, and NETS hung over it to dry — a sheet down
 * each side with the folds of its own weight in it, the cork floats along the
 * head rope. The nets are one mesh for every rack in the place, on their own
 * material: a painted diamond mesh, translucent in its holes (from across the
 * camp it reads as a dark, see-through drape, never a solid sheet), taking
 * the snow like everything else. A solid to the walk.
 */
export function layRack(kit: SetPieceKit, nets: ShapeGroup, x: number, z: number, yaw: number, groundAt: (x: number, z: number) => number, seed: number): SetPieceObstacle[] {
  const r = rngOf(seed * 37 + 7);
  const A: V3 = [Math.cos(yaw), 0, -Math.sin(yaw)];
  const S: V3 = [Math.sin(yaw), 0, Math.cos(yaw)];
  const P = (u: number, v: number, y: number): V3 => [x + A[0] * u + S[0] * v, y, z + A[2] * u + S[2] * v];
  const half = 1.55;
  const ridge = 1.95;
  const pole = [0.4, 0.33, 0.25] as const;
  let gTop = -Infinity;
  for (const u of [-half, half]) for (const v of [-0.6, 0.6]) gTop = Math.max(gTop, groundAt(P(u, v, 0)[0], P(u, v, 0)[2]));
  const yR = gTop + ridge;
  for (const u of [-half, half]) {
    for (const v of [-0.6, 0.6]) {
      const f = P(u, v, 0);
      f[1] = groundAt(f[0], f[2]) - 0.15;
      // the legs cross a hand above the ridge pole
      const t = P(u, -v * 0.12, yR + 0.16);
      kit.pole(f, t, 0.075, vary(pole, r()));
    }
  }
  kit.pole(P(-half - 0.3, 0, yR), P(half + 0.3, 0, yR), 0.07, vary(pole, r()));
  // the nets: a sheet down each side
  const b0 = groupBase(nets);
  const NU = 18;
  const NV = 9;
  const uvs = nets.uvs!;
  for (const sd of [-1, 1]) {
    const base = nets.pos.length / 3;
    const drop = 1.25 + r() * 0.2;
    const ph = r() * 6;
    for (let j = 0; j <= NV; j++) {
      const v = j / NV;
      for (let i = 0; i <= NU; i++) {
        const u = i / NU;
        const xu = -half + 0.05 + (2 * half - 0.1) * u;
        // folds: the weight gathers the net into soft pleats, deeper toward its foot
        const fold = Math.sin(u * Math.PI * 7 + ph) * 0.07 * v + Math.sin(u * Math.PI * 2.3 + ph) * 0.05 * v;
        const dl = drop * (1 - 0.12 * Math.sin(u * Math.PI));
        const p = P(xu, sd * (0.04 + 0.2 * v + fold), yR - 0.03 - v * dl);
        nets.pos.push(p[0], p[1], p[2]);
        nets.col.push(1, 1, 1, 1);
        uvs.push(xu / 0.45, (v * dl) / 0.45);
      }
    }
    for (let j = 0; j < NV; j++) {
      for (let i = 0; i < NU; i++) {
        const a = base + j * (NU + 1) + i;
        const out: V3 = [S[0] * sd, 0.2, S[2] * sd];
        wind(nets.pos, nets.idx, a, a + 1, a + NU + 2, out);
        wind(nets.pos, nets.idx, a, a + NU + 2, a + NU + 1, out);
      }
    }
  }
  void b0;
  // the cork floats along the head rope
  const cork = [0.66, 0.5, 0.3] as const;
  for (const sd of [-1, 1]) {
    for (let u = -half + 0.2; u < half - 0.1; u += 0.32) {
      const c = P(u, sd * 0.09, yR - 0.12);
      kit.box(c, A, [0, 1, 0], 0.11, 0.07, 0.07, vary(cork, r()));
    }
  }
  return [rectAlong(x, z, A[0], A[2], half + 0.3, 0.75)];
}

/** The nets' material: a diamond mesh, see-through in its holes; one per scene. */
export function netMaterial(scene: Scene): StandardMaterial {
  const had = scene.getMaterialByName('mat:wild:net');
  if (had) return had as StandardMaterial;
  const S = 128;
  const tex = new DynamicTexture('tex:wild:net', { width: S, height: S }, scene, true, Texture.TRILINEAR_SAMPLINGMODE);
  const g = tex.getContext() as CanvasRenderingContext2D;
  g.clearRect(0, 0, S, S);
  // the holes are not empty to the eye at a distance: a faint fill
  g.fillStyle = 'rgba(52, 62, 52, 0.16)';
  g.fillRect(0, 0, S, S);
  g.strokeStyle = 'rgba(58, 68, 56, 1)';
  g.lineWidth = 5;
  // a diamond mesh: two families of diagonals, 4 to the tile, tiling cleanly
  for (let k = -4; k <= 8; k++) {
    g.beginPath();
    g.moveTo((k * S) / 4, 0);
    g.lineTo((k * S) / 4 + S, S);
    g.stroke();
    g.beginPath();
    g.moveTo((k * S) / 4, S);
    g.lineTo((k * S) / 4 + S, 0);
    g.stroke();
  }
  tex.update();
  tex.hasAlpha = true;
  tex.wrapU = Texture.WRAP_ADDRESSMODE;
  tex.wrapV = Texture.WRAP_ADDRESSMODE;
  tex.anisotropicFilteringLevel = 4;
  const m = new StandardMaterial('mat:wild:net', scene);
  m.diffuseTexture = tex;
  m.useAlphaFromDiffuseTexture = true;
  m.diffuseColor = new Color3(1, 1, 1);
  m.specularColor = Color3.Black();
  m.ambientColor = Color3.White();
  m.maxSimultaneousLights = 8;
  m.backFaceCulling = false;
  m.transparencyMode = Material.MATERIAL_ALPHABLEND;
  addCloudShadow(m, { outdoorOnly: true });
  addSnow(m, sceneSnow(scene), { hold: 0.5 });
  scene.onDisposeObservable.addOnce(() => tex.dispose());
  return m;
}
