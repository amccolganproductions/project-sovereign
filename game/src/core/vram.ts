import { Constants, type AbstractEngine } from '@babylonjs/core';

/**
 * Estimate bytes held by EVERY texture the engine knows about, including
 * render targets, shadow maps, depth buffers and MSAA surfaces that
 * `scene.textures` cannot see. Does not include the canvas MSAA backbuffer.
 */
export function estimateEngineVramBytes(engine: AbstractEngine | null | undefined): number {
  if (!engine) return 0;
  let bytes = 0;
  for (const t of engine.getLoadedTexturesCache()) {
    const w = t.width || 0;
    const h = t.height || 0;
    if (!w || !h) continue;
    const fmt = t.format ?? Constants.TEXTUREFORMAT_RGBA;
    const channels =
      fmt === Constants.TEXTUREFORMAT_R || fmt === Constants.TEXTUREFORMAT_RED ? 1
      : fmt === Constants.TEXTUREFORMAT_RG ? 2
      : fmt === Constants.TEXTUREFORMAT_RGB ? 3
      : 4;
    const type = t.type ?? Constants.TEXTURETYPE_UNSIGNED_BYTE;
    const perChannel =
      type === Constants.TEXTURETYPE_FLOAT ? 4
      : type === Constants.TEXTURETYPE_HALF_FLOAT ? 2
      : 1;
    let texel = channels * perChannel;
    if (fmt === Constants.TEXTUREFORMAT_DEPTH24_STENCIL8
        || fmt === Constants.TEXTUREFORMAT_DEPTH32_FLOAT) texel = 4;
    if (fmt === Constants.TEXTUREFORMAT_DEPTH16) texel = 2;
    const layers = t.isCube ? 6 : Math.max(1, t.depth || 1);
    const samples = Math.max(1, t.samples || 1);
    const mips = t.generateMipMaps ? 1.33 : 1;
    bytes += w * h * texel * layers * samples * mips;
  }
  return bytes;
}

export function estimateEngineVramMB(engine: AbstractEngine | null | undefined): number {
  return estimateEngineVramBytes(engine) / (1024 * 1024);
}
