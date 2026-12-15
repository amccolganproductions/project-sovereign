/** Inline Web Worker for off-thread 3D people LOD decimation (?worker&inline, OI-4787). */
import { decimatePacked, type IndexArray, type LodPartMeta, type LodResult } from './decimate';

export interface DecimateRequest { id: number; positions: Float32Array; colors: Float32Array; indices: IndexArray; parts: LodPartMeta[]; }
export type DecimateResponse = { id: number; ok: true; result: LodResult } | { id: number; ok: false; error: string };

const ctx = self as unknown as { onmessage: ((e: MessageEvent<DecimateRequest>) => void) | null; postMessage(m: DecimateResponse, t?: Transferable[]): void };
ctx.onmessage = (e) => {
  const { id, positions, colors, indices, parts } = e.data;
  try {
    const result = decimatePacked(positions, colors, indices, parts);
    ctx.postMessage({ id, ok: true, result }, [result.lod1.buffer, result.lod2.buffer]);
  } catch (err) { ctx.postMessage({ id, ok: false, error: String(err) }); }
};
