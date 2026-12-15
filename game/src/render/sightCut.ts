import {
  type AbstractEngine,
  type AbstractMesh,
  type Material,
  MaterialPluginBase,
  type MaterialDefines,
  type Nullable,
  type Scene,
  ShaderLanguage,
  StandardMaterial,
  type SubMesh,
  type UniformBuffer,
} from '@babylonjs/core';

/**
 * THE SIGHT LINE KEPT CLEAR — a town's houses round a room seen from inside
 * one of them (render/castleBackdrop.ts, bug 20261202-220933: a shop shows
 * its real street outside).
 *
 * A keep stands free in its bailey and its backdrop needs no cut (the
 * castle's outbuildings were refused a backdrop for exactly this: "from their
 * rig's radius the real wall or the real keep stands between the camera and
 * the room, and nothing here cuts them away", InteriorTier). A town house
 * stands in a row across a street: its neighbours and the houses opposite are
 * within the room camera's reach on every side. So the backdrop's buildings
 * are CUT where they stand between the eye and what it looks at — every
 * fragment of them inside a cylinder about the line from the camera's focus
 * to the eye is discarded — and stand whole everywhere else: the row beside
 * the room, the street beyond, the town to the horizon.
 *
 * Only the backdrop's own meshes are cut (a per-mesh define): the kit's
 * materials are the scene's ONE set (settlementKit), shared with the room's
 * own walls and a keep's shell, which must never lose a fragment to this.
 * Shadows are their own pass: a cut house still throws its shade.
 */
export class SightCut {
  /** The meshes cut (the backdrop's buildings). */
  readonly meshes = new Set<AbstractMesh>();
  private readonly plugins: SightCutPlugin[] = [];
  constructor(
    readonly scene: Scene,
    /** The cylinder's radius, metres: the room's own half-span, so all of it shows. */
    readonly radius: number,
  ) {}

  /** Cut these meshes, dressing their materials with the cut (once each). */
  add(meshes: readonly AbstractMesh[]): void {
    for (const m of meshes) {
      const mat = m.material;
      if (!(mat instanceof StandardMaterial)) continue;
      this.meshes.add(m);
      const had = mat.pluginManager?.getPlugin('SightCut') as SightCutPlugin | null | undefined;
      if (!had) this.plugins.push(new SightCutPlugin(mat, this));
    }
  }

  dispose(): void {
    this.meshes.clear();
  }
}

class SightCutPlugin extends MaterialPluginBase {
  constructor(material: Material, private readonly cut: SightCut) {
    super(material, 'SightCut', 520, { SIGHTCUT: false }, false);
    this._pluginManager._addPlugin(this);
    this._enable(true);
  }

  override getClassName(): string {
    return 'SightCutPlugin';
  }

  override isCompatible(_l: ShaderLanguage): boolean {
    return true;
  }

  override isReadyForSubMesh(_d: MaterialDefines, _s: Scene, _e: AbstractEngine): boolean {
    return true;
  }

  // Per mesh: the define (not a uniform) says whether it is cut, so a room wall drawn with the same material is a
  // different effect and never rebinds on a backdrop house's value.
  override prepareDefines(defines: MaterialDefines, _s: Scene, mesh: AbstractMesh): void {
    defines['SIGHTCUT'] = this.cut.meshes.has(mesh);
  }

  override getUniforms(_l?: ShaderLanguage) {
    return {
      ubo: [
        { name: 'sightEye', size: 4, type: 'vec4' },
        { name: 'sightFocus', size: 4, type: 'vec4' },
      ],
      fragment: 'uniform vec4 sightEye;\nuniform vec4 sightFocus;\n',
    };
  }

  override bindForSubMesh(ub: UniformBuffer, scene: Scene, _e: AbstractEngine, _sm: SubMesh): void {
    const cam = scene.activeCamera;
    const t = (cam as { target?: { x: number; y: number; z: number } } | null)?.target;
    if (!cam || !t) {
      ub.updateFloat4('sightEye', 0, 0, 0, 0);
      return;
    }
    const e = cam.globalPosition;
    ub.updateFloat4('sightEye', e.x, e.y, e.z, 1);
    ub.updateFloat4('sightFocus', t.x, t.y, t.z, this.cut.radius);
  }

  override getCustomCode(shaderType: string, shaderLanguage?: ShaderLanguage): Nullable<{ [pointName: string]: string }> {
    if (shaderType !== 'fragment') return null;
    if (shaderLanguage === ShaderLanguage.WGSL) {
      return {
        CUSTOM_FRAGMENT_BEFORE_LIGHTS: `
#ifdef SIGHTCUT
if (uniforms.sightEye.w > 0.5) {
  let scD: vec3f = uniforms.sightEye.xyz - uniforms.sightFocus.xyz;
  let scL: f32 = length(scD);
  let scU: vec3f = scD / max(scL, 0.001);
  let scP: vec3f = fragmentInputs.vPositionW - uniforms.sightFocus.xyz;
  let scT: f32 = dot(scP, scU);
  if (scT > 0.0 && scT < scL && length(scP - scU * scT) < uniforms.sightFocus.w) {
    discard;
  }
}
#endif
`,
      };
    }
    return {
      CUSTOM_FRAGMENT_BEFORE_LIGHTS: `
#ifdef SIGHTCUT
if (sightEye.w > 0.5) {
  vec3 scD = sightEye.xyz - sightFocus.xyz;
  float scL = length(scD);
  vec3 scU = scD / max(scL, 0.001);
  vec3 scP = vPositionW - sightFocus.xyz;
  float scT = dot(scP, scU);
  if (scT > 0.0 && scT < scL && length(scP - scU * scT) < sightFocus.w) discard;
}
#endif
`,
    };
  }
}
