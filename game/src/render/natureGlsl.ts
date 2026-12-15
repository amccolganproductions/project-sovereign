/**
 * Shared GLSL for the nature materials (ground, rock, cover, water, sky).
 *
 * These materials are StandardMaterials built with `forceGLSL` (one shader
 * dialect on both engines: WebGL2 compiles it directly, WebGPU through the
 * engine's glslang/twgsl toolchain, which the game already vendors for the
 * ghost shader). Going through StandardMaterial keeps the house grade (ACES),
 * the fog, the clock's lights and the cascaded shadows exactly as every
 * other surface gets them.
 *
 * Every chunk is include-guarded, so two plugins on one material can each
 * ask for the library without redefining it.
 */

export const NAT_NOISE_GLSL = `
#ifndef NAT_NOISE_LIB
#define NAT_NOISE_LIB
float natHash(vec2 p) {
  vec3 p3 = fract(vec3(p.x, p.y, p.x) * 0.1031);
  p3 += dot(p3, p3.yzx + 33.33);
  return fract((p3.x + p3.y) * p3.z);
}
float natHash3(vec3 p3) {
  p3 = fract(p3 * 0.1031);
  p3 += dot(p3, p3.zyx + 31.32);
  return fract((p3.x + p3.y) * p3.z);
}
float natNoise(vec2 p) {
  vec2 i = floor(p);
  vec2 f = fract(p);
  vec2 u = f * f * (3.0 - 2.0 * f);
  return mix(mix(natHash(i), natHash(i + vec2(1.0, 0.0)), u.x), mix(natHash(i + vec2(0.0, 1.0)), natHash(i + vec2(1.0, 1.0)), u.x), u.y);
}
float natNoise3(vec3 p) {
  vec3 i = floor(p);
  vec3 f = fract(p);
  vec3 u = f * f * (3.0 - 2.0 * f);
  float a = mix(mix(natHash3(i), natHash3(i + vec3(1.0, 0.0, 0.0)), u.x), mix(natHash3(i + vec3(0.0, 1.0, 0.0)), natHash3(i + vec3(1.0, 1.0, 0.0)), u.x), u.y);
  float b = mix(mix(natHash3(i + vec3(0.0, 0.0, 1.0)), natHash3(i + vec3(1.0, 0.0, 1.0)), u.x), mix(natHash3(i + vec3(0.0, 1.0, 1.0)), natHash3(i + vec3(1.0, 1.0, 1.0)), u.x), u.y);
  return mix(a, b, u.z);
}
float natFbm(vec2 p) {
  float s = 0.0;
  float a = 0.5;
  for (int i = 0; i < 4; i++) {
    s += a * natNoise(p);
    p = vec2(p.x * 1.6 - p.y * 1.2, p.x * 1.2 + p.y * 1.6);
    a *= 0.5;
  }
  return s / 0.9375;
}
#endif
`;

/**
 * Surface-gradient bump (Mikkelsen 2010) from a scalar height `h` (metres
 * already scaled): no tangents, no normal map, no vertex buffer. MUST run in
 * uniform control flow (derivatives). Fades out past `fade` metres.
 */
export function bumpGlsl(h: string, fade: string): string {
  return `
{
  vec3 bDpx = dFdx(vPositionW);
  vec3 bDpy = dFdy(vPositionW);
  float bHx = dFdx(${h});
  float bHy = dFdy(${h});
  vec3 bR1 = cross(bDpy, normalW);
  vec3 bR2 = cross(normalW, bDpx);
  float bDet = dot(bDpx, bR1);
  vec3 bRaw = abs(bDet) * normalW - sign(bDet) * (bHx * bR1 + bHy * bR2);
  vec3 bN = abs(bDet) > 1e-12 ? normalize(bRaw) : normalW;
  float bFade = clamp(1.0 - length(vEyePosition.xyz - vPositionW) / (${fade}), 0.0, 1.0);
  normalW = normalize(mix(normalW, bN, bFade));
}`;
}
