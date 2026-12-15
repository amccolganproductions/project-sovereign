import type { Mesh, Scene, ShaderMaterial } from '@babylonjs/core';
import { Color3, HighlightLayer } from '@babylonjs/core';
import { figureParamsFrom, makeFigureMesh } from '../../render/ghostFigure';
import { createGhostMaterial } from '../../render/ghostShader';
import { contactLocalY, makeFigureRig, poseArms, poseDrivesArms, type FigureRig, type PoseKind } from '../../render/pose';
import { stationColour } from '../../render/station';
import { atmosphereOf } from '../../render/atmosphere';
import type { FigureBundle } from '../../net/BackendAPI';
import type { Soul } from './mqFigure';
import { hash } from './mqFigure';
import { Vector3 } from '@babylonjs/core';

/**
 * TODAY's figures, for the A/B: the real `makeFigureMesh` through the real
 * `createGhostMaterial` and `makeFigureRig`, wired the way WispKit.attachFigure
 * and the figure bench (dev/figureview.ts) wire them — the same uniforms, the
 * calm-ivory mood, the station cloth, alphaIndex 1, the mood aura as a
 * HighlightLayer outline, and the room's light pushed through the atmosphere.
 */

const CALM = Color3.FromHexString('#E9E4D0');

export interface Ghost {
  mesh: Mesh;
  mat: ShaderMaterial;
  rig: FigureRig;
  pose: PoseKind;
  phase: number;
}

export class GhostCast {
  readonly ghosts: Ghost[] = [];
  private readonly aura: HighlightLayer;
  private readonly armL = new Vector3();
  private readonly armR = new Vector3();

  constructor(private readonly scene: Scene) {
    this.aura = new HighlightLayer('figAura', scene, {
      mainTextureRatio: 1.0,
      blurHorizontalSize: 2.0,
      blurVerticalSize: 2.0,
    });
    this.aura.innerGlow = false;
    this.aura.outerGlow = true;
  }

  /** `bow` is the game's one-shot gesture (wisps.ts emoteBend 0.55 rad),
   *  frozen at 70% of its arc as the figure bench does. */
  add(soul: Soul, pose: PoseKind | 'bow', x: number, z: number, faceX: number, faceZ: number, contactY: number): Ghost {
    const id = `ghost:${soul.cid}:${this.ghosts.length}`;
    const params = figureParamsFrom({ id: soul.cid, figure: soul.figure as FigureBundle });
    const built = makeFigureMesh(this.scene, `fig:${id}`, params);
    const mesh = built.mesh;
    mesh.alphaIndex = 1;
    const rig = makeFigureRig(this.scene, built, mesh);
    const kind: PoseKind = pose === 'bow' ? 'stand' : pose;
    rig.apply(kind, 1, pose === 'bow' ? 0.55 * 0.7 : 0);
    mesh.position.set(x, 0, z);
    mesh.rotation.y = Math.atan2(faceX, faceZ);
    mesh.computeWorldMatrix(true);
    if (kind === 'stand') {
      mesh.refreshBoundingInfo();
      mesh.position.y = contactY - mesh.getBoundingInfo().boundingBox.minimumWorld.y;
    } else {
      mesh.position.y = contactY - contactLocalY(kind, built);
    }
    const phase = (hash(id) % 6283) / 1000;
    const mat = createGhostMaterial(this.scene, `mat:${id}`);
    mat.setFloat('uPhase', phase);
    mat.setFloat('uSeed', (phase * 13.37) % 10);
    mat.setFloat('uHeight', built.tipY);
    mat.setVector3('uShoulderL', built.shoulderL);
    mat.setVector3('uShoulderR', built.shoulderR);
    mat.setColor3('uMood', CALM.clone());
    mat.setColor3('uCloth', stationColour(soul.station));
    mat.setFloat('uDissolve', 0);
    mat.setFloat('uUnknown', 0);
    mat.setFloat('uWindAmp', 0.1);
    mesh.material = mat;
    atmosphereOf(this.scene)?.bind(mat);
    this.aura.addMesh(mesh, CALM);
    const g = { mesh, mat, rig, pose: kind, phase };
    this.ghosts.push(g);
    return g;
  }

  tick(t: number): void {
    for (const g of this.ghosts) {
      g.mat.setFloat('uTime', t);
      if (poseDrivesArms(g.pose)) {
        poseArms(g.pose, t, g.phase, 1, this.armL, this.armR);
        g.mat.setVector3('uArmL', this.armL);
        g.mat.setVector3('uArmR', this.armR);
      }
    }
  }
}
