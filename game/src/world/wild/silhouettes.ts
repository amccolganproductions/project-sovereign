import type { Scene } from '@babylonjs/core';
import { Color3, DynamicTexture, Mesh, MeshBuilder, StandardMaterial, TransformNode } from '@babylonjs/core';
import type { AtmosState } from '../../render/atmosphere';
import { IconBuilder } from '../mapMarkers';
import type { WildSilhouette } from './layout';
import { rngOf } from './layout';
import type { WildTerrain } from './terrain';

/**
 * THE HORIZON — what stands out there in the haze, from the layout's
 * `silhouettes` (the county's castles, towns and villages, a mountain range,
 * each with its true bearing and distance).
 *
 * They are kilometres off (6 to 40 km), far past the fog's end, so each is
 * drawn at a fixed stand-in distance in the haze band and scaled to its
 * angular size — lifted ×3, as a painter lifts a distant spire so the eye
 * finds it — and coloured by AERIAL PERSPECTIVE, not by the fog: a flat
 * shape a little darker and bluer than the horizon, paling toward it with
 * distance (the haze over 20 km is most of the colour). A settlement sends up
 * its chimney smoke, the strongest sign of people at that range; a castle
 * stands as keep, towers and curtain; mountains are a jagged band along the
 * bearing. At night they go to the horizon's own dark and the smoke with them.
 */

const STAND_IN = 1500; // metres from the centre
const LIFT = 3;

export interface WildSilhouettes {
  meshes: Mesh[];
  setSky(s: AtmosState): void;
  dispose(): void;
}

export function buildSilhouettes(scene: Scene, list: WildSilhouette[], centre: [number, number], terrain: WildTerrain): WildSilhouettes | null {
  if (!list.length) return null;
  const meshes: Mesh[] = [];
  const mats: { mat: StandardMaterial; haze: number; smoke: boolean }[] = [];
  const nodes: TransformNode[] = [];
  const smokeTex = new DynamicTexture('tex:wild:smoke', { width: 32, height: 128 }, scene, true);
  {
    const g = smokeTex.getContext() as CanvasRenderingContext2D;
    const grd = g.createLinearGradient(0, 128, 0, 0);
    grd.addColorStop(0, 'rgba(255,255,255,0.0)');
    grd.addColorStop(0.08, 'rgba(255,255,255,0.75)');
    grd.addColorStop(0.5, 'rgba(255,255,255,0.4)');
    grd.addColorStop(1, 'rgba(255,255,255,0)');
    g.fillStyle = grd;
    g.fillRect(0, 0, 32, 128);
    // soften the sides
    const side = g.createLinearGradient(0, 0, 32, 0);
    side.addColorStop(0, 'rgba(0,0,0,1)');
    side.addColorStop(0.35, 'rgba(0,0,0,0)');
    side.addColorStop(0.65, 'rgba(0,0,0,0)');
    side.addColorStop(1, 'rgba(0,0,0,1)');
    g.globalCompositeOperation = 'destination-out';
    g.fillStyle = side;
    g.fillRect(0, 0, 32, 128);
    smokeTex.update();
    smokeTex.hasAlpha = true;
  }
  let i = 0;
  for (const s of list) {
    const r = rngOf(7001 + i++ * 17);
    const b = (s.bearing_deg * Math.PI) / 180;
    const dir: [number, number] = [Math.sin(b), -Math.cos(b)];
    const x = centre[0] + dir[0] * STAND_IN;
    const z = centre[1] + dir[1] * STAND_IN;
    const k = (STAND_IN / Math.max(STAND_IN, s.dist_m)) * LIFT;
    const ib = new IconBuilder();
    const grey = new Color3(1, 1, 1);
    const yaw = Math.atan2(dir[0], dir[1]);
    if (s.kind === 'castle') {
      // a keep, four towers and the curtain between
      ib.box(0, -4, 0, 18, 32, 16, grey, yaw);
      for (const [tx, tz] of [[-22, -18], [22, -18], [-22, 18], [22, 18]]) ib.cylinder(tx, -4, tz, 5, 24 + r() * 6, 8, grey);
      ib.box(0, -4, -18, 44, 16, 3, grey, yaw);
      ib.box(-22, -4, 0, 3, 16, 36, grey, yaw);
      ib.box(22, -4, 0, 3, 16, 36, grey, yaw);
      for (let m = -3; m <= 3; m++) ib.box(m * 2.4, 28, 0, 1.2, 2, 16, grey, yaw);
    } else if (s.kind === 'mountains') {
      // a jagged band across the bearing
      const span = 900;
      const n = 22;
      for (let j = 0; j < n; j++) {
        const t = (j / (n - 1) - 0.5) * span;
        const h = 120 + r() * 260;
        const w = 70 + r() * 90;
        ib.pyramid(t * Math.cos(yaw), -10, -t * Math.sin(yaw), w, w * 0.8, h, grey, yaw + r());
      }
    } else {
      // roofs huddled round a church tower; a town is more of them
      const n = s.kind === 'town' ? 26 : 11;
      const spread = s.kind === 'town' ? 70 : 40;
      for (let j = 0; j < n; j++) {
        const hx = (r() - 0.5) * spread * 2;
        const hz = (r() - 0.5) * spread;
        const w = 7 + r() * 6;
        const d = 5 + r() * 3;
        ib.house(hx, hz, w, d, 4 + r() * 3, 3.5 + r() * 1.5, grey, grey, r() * Math.PI);
      }
      ib.box(spread * 0.2, -2, 0, 6, s.kind === 'town' ? 30 : 20, 6, grey, yaw);
      ib.pyramid(spread * 0.2, s.kind === 'town' ? 28 : 18, 0, 6.5, 6.5, 9, grey, yaw);
    }
    const node = new TransformNode(`wild:sil:${i}`, scene);
    node.position.set(x, terrain.heightAt(x, z) - 2, z);
    node.scaling.setAll(k);
    nodes.push(node);
    const m = ib.toMesh(`wild:sil:${s.kind}:${i}`, scene);
    m.parent = node;
    m.isPickable = false;
    m.applyFog = false;
    const mat = new StandardMaterial(`mat:wild:sil:${i}`, scene);
    mat.disableLighting = true;
    mat.diffuseColor = Color3.Black();
    mat.specularColor = Color3.Black();
    mat.fogEnabled = false;
    // the haze between: most of a far shape's colour is the air
    const haze = Math.min(0.92, 0.45 + 0.5 * (1 - Math.exp(-s.dist_m / 15000)));
    mats.push({ mat, haze, smoke: false });
    m.material = mat;
    meshes.push(m);
    if (s.kind !== 'castle' && s.kind !== 'mountains') {
      // chimney smoke: soft columns leaning with the wind
      const smat = new StandardMaterial(`mat:wild:smoke:${i}`, scene);
      smat.disableLighting = true;
      smat.diffuseColor = Color3.Black();
      smat.emissiveTexture = smokeTex;
      smat.opacityTexture = smokeTex;
      smat.fogEnabled = false;
      smat.backFaceCulling = false;
      mats.push({ mat: smat, haze: Math.min(0.9, haze + 0.15), smoke: true });
      const plumes = s.kind === 'town' ? 4 : 2;
      for (let p = 0; p < plumes; p++) {
        const pl = MeshBuilder.CreatePlane(`wild:smoke:${i}:${p}`, { width: 14, height: 90 }, scene);
        pl.billboardMode = Mesh.BILLBOARDMODE_Y;
        pl.parent = node;
        pl.position.set((r() - 0.5) * 60, 45, (r() - 0.5) * 30);
        pl.rotation.z = 0.12 + r() * 0.1;
        pl.material = smat;
        pl.isPickable = false;
        pl.applyFog = false;
        meshes.push(pl);
      }
    }
  }
  return {
    meshes,
    setSky(s: AtmosState) {
      const h = s.horizon;
      const z = s.zenith;
      // the shapes: the horizon, darkened and cooled toward the zenith's blue, paled by their haze
      for (const e of mats) {
        if (e.smoke) {
          e.mat.emissiveColor.set(h.r * 1.08 + 0.02, h.g * 1.08 + 0.02, h.b * 1.06 + 0.02);
          e.mat.alpha = 0.55 * (1 - s.night * 0.8);
          continue;
        }
        const dark = new Color3(h.r * 0.55 + z.r * 0.18, h.g * 0.58 + z.g * 0.18, h.b * 0.6 + z.b * 0.22);
        e.mat.emissiveColor = Color3.Lerp(dark, h, e.haze);
      }
    },
    dispose() {
      for (const m of meshes) m.dispose();
      for (const e of mats) e.mat.dispose();
      for (const n of nodes) n.dispose();
      smokeTex.dispose();
    },
  };
}
