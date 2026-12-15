/**
 * UNIFIED TEXTURE PAINT WORKER — runs all static pure-CPU painters off-thread
 * (nature tiles, settlement kit, castle window glass, atlas/county tiles) and
 * transfers packed ArrayBuffers back zero-copy. Imported via `?worker&inline`.
 */
import { BASE_LAYERS, NATURE_LAYERS, packMipChain, paintTiles, setCobblePixels } from './natureTilesPaint';
import { paintCobble, paintKitBatch, type KitTexture } from './settlementKitPaint';
import { GLASS_KEYS, paintAllGlass } from './castleWindowsPaint';
import { paintBiomeTiles } from '../world/atlas/biomeTiles';
import { paintDetailTiles } from '../world/county/detailTiles';

export type TexPaintJob =
  | { id: number; kind: 'nature-base' | 'kit-cobble' | 'glass' | 'atlas-biome' | 'county-detail' }
  | { id: number; kind: 'nature-built'; cobble?: Uint8ClampedArray }
  | { id: number; kind: 'kit-batch'; keys: KitTexture[] };
export type TexPaintResult =
  | { id: number; ok: true; bytes: ArrayBuffer; meta?: unknown; cobble?: ArrayBuffer }
  | { id: number; ok: false; error: string };

const ctx = self as unknown as {
  onmessage: ((e: MessageEvent<TexPaintJob>) => void) | null;
  postMessage(msg: TexPaintResult, transfer?: Transferable[]): void;
};

ctx.onmessage = (e) => {
  const job = e.data;
  try {
    let bytes: ArrayBuffer, meta: unknown, cobble: ArrayBuffer | undefined;
    switch (job.kind) {
      case 'nature-base': { const t = paintTiles(0, BASE_LAYERS); bytes = packMipChain(t.mips); meta = t.mean; break; }
      case 'nature-built': {
        if (job.cobble) setCobblePixels(job.cobble);
        else { const c = paintCobble(); setCobblePixels(c); cobble = c.buffer; }
        const t = paintTiles(BASE_LAYERS, NATURE_LAYERS.length);
        setCobblePixels(null);
        bytes = packMipChain(t.mips); meta = t.mean;
        break;
      }
      case 'kit-cobble': bytes = paintCobble().buffer; break;
      case 'kit-batch': { const r = paintKitBatch(job.keys); bytes = r.buffer; meta = r.keys; break; }
      case 'glass': bytes = paintAllGlass().buffer; meta = [...GLASS_KEYS]; break;
      case 'atlas-biome': { const t = paintBiomeTiles(); bytes = packMipChain(t.mips); meta = t.mean; break; }
      case 'county-detail': { const t = paintDetailTiles(); bytes = packMipChain(t.mips); meta = t.mean; break; }
    }
    ctx.postMessage({ id: job.id, ok: true, bytes, meta, cobble }, cobble ? [bytes, cobble] : [bytes]);
  } catch (err) {
    ctx.postMessage({ id: job.id, ok: false, error: err instanceof Error ? err.message : String(err) });
  }
};
