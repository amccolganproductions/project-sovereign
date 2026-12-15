import type { BackendAPI } from './BackendAPI';
import type { TreasuryChestInfo } from './officerProposals';

export type StatecraftBookVisualKind = 'ledger_book' | 'muster_roll' | 'hidden_tally' | 'rival_copy';

export interface StatecraftBookSummary {
  item_id: string; name: string; book_type: string; visual_kind: string; title_id: string; title_name?: string;
  where: 'room' | 'satchel' | 'missing' | string; room_id?: string | null; room_name?: string | null;
  carried?: boolean; lost?: boolean; copied_day?: number | null;
}
export interface BookDiscovery { kind: 'chest_shortfall' | 'hidden_tally' | string; tid: string; day: number; amount_d: number; note: string }
export interface BooksStateResponse { ok: boolean; books: StatecraftBookSummary[]; stolen_notices: string[]; recent_discoveries: BookDiscovery[] }
export interface BookActionResult { ok: boolean; item_id?: string; room_id?: string | null; message?: string; reason?: string }
export interface BookCopyResult { ok: boolean; mode: 'copy' | 'steal'; copy_item_id?: string; caught?: boolean; message?: string; reason?: string }
export interface HiddenTallyRow { month: string; real_d: number; reported_d: number; skim_d: number; day_ord: number }
export interface BookInspectHiddenTally {
  ok: true; kind: 'hidden_tally'; item_id: string; name: string; title_id: string; title_name?: string;
  steward_cid: string; steward_name: string; total_real_d: number; total_reported_d: number; total_skim_d: number; rows: HiddenTallyRow[];
}
export interface BookInspectRivalCopy {
  ok: true; kind: 'rival_copy'; item_id: string; name: string; source_tid: string; source_name: string;
  copy_kind: 'ledger' | 'muster_roll' | string; copied_day: number; figures: Record<string, unknown>;
}
export interface BookInspectOwnBook {
  ok: true; kind: 'ledger' | 'muster_roll'; item_id: string; name: string; title_id: string; title_name: string;
  book_balance_d?: number; book_reconciled_day?: number; shortfall_known_d?: number; shortfall_note?: string;
}
export type BookInspectResult = BookInspectHiddenTally | BookInspectRivalCopy | BookInspectOwnBook | { ok: false; kind?: string; reason?: string; message?: string };
export interface BookReplaceResult { ok: boolean; item_id?: string; fee_d?: number; message?: string; reason?: string }
export interface ChestCompare { actual_d: number; book_d_before: number; book_d_after: number; shortfall_d: number; discovered_now: boolean; summary: string }
export interface EconomyBookFields { book_balance_d?: number; book_reconciled_day?: number; shortfall_known_d?: number; shortfall_note?: string }
export type TreasuryChestWithCompare = TreasuryChestInfo & { chest_compare?: ChestCompare; chest_count?: ChestCompare };

async function reqJSON<T>(api: BackendAPI, path: string, body?: unknown): Promise<T> {
  const ctl = new AbortController();
  const post = body !== undefined;
  const timer = setTimeout(() => ctl.abort(), post ? 60_000 : 30_000);
  try {
    const res = await fetch(`${api.base}${path}`, post
      ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: ctl.signal }
      : { signal: ctl.signal });
    if (!res.ok) {
      let detail: unknown = null;
      if (post) { try { detail = ((await res.json()) as { detail?: unknown })?.detail ?? null; } catch { /* not JSON */ } }
      const err = new Error(`${post ? 'POST' : 'GET'} ${path} → HTTP ${res.status}`) as Error & { status?: number; detail?: unknown };
      err.status = res.status; err.detail = detail;
      throw err;
    }
    return (await res.json()) as T;
  } finally { clearTimeout(timer); }
}

export const getBooksState = (api: BackendAPI): Promise<BooksStateResponse> => reqJSON(api, '/api/books/state');
export const takeBook = (api: BackendAPI, item_id: string): Promise<BookActionResult> => reqJSON(api, '/api/books/take', { item_id });
export const leaveBook = (api: BackendAPI, item_id: string, room_id?: string | null): Promise<BookActionResult> =>
  reqJSON(api, '/api/books/leave', room_id !== undefined ? { item_id, room_id } : { item_id });
export const copyOrStealBook = (api: BackendAPI, item_id: string, mode: 'copy' | 'steal'): Promise<BookCopyResult> =>
  reqJSON(api, '/api/books/copy', { item_id, mode });
export const inspectBook = (api: BackendAPI, item_id: string): Promise<BookInspectResult> =>
  reqJSON(api, `/api/books/inspect/${encodeURIComponent(item_id)}`);
export const replaceLostBook = (api: BackendAPI, title_id: string, book_type: 'ledger' | 'muster_roll'): Promise<BookReplaceResult> =>
  reqJSON(api, '/api/books/replace', { title_id, book_type });
export const fetchTreasuryChestCount = (api: BackendAPI, roomId: string): Promise<TreasuryChestWithCompare> =>
  reqJSON<TreasuryChestWithCompare>(api, `/api/finance/treasury_chest?room_id=${encodeURIComponent(roomId)}&count=1`)
    .catch(() => ({ ok: false, has_treasury_chest: false }));
