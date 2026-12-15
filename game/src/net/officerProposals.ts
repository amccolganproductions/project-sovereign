import type { BackendAPI } from './BackendAPI';
import { isOrderByLetter, orderByLetter } from '../ui/orderByLetter';

export type ProposalDomain = 'finance' | 'military';

export interface ProposalOp { kind: string; label: string; args: Record<string, unknown> }
export interface PendingBatch {
  batch_id: string; officer: string; officer_cid: string; officer_name: string; officer_role: string;
  title_id: string; ops: ProposalOp[]; summary?: string; reply: string; status: string;
}
export interface ProposeBatchResult {
  ok: boolean; delivery?: string; status?: string; officer_cid?: string; officer_name?: string; officer_role?: string;
  reply?: string; line?: string; applied?: number; batch?: PendingBatch; reason?: string; error?: string;
  letter_to?: { cid: string; name: string; role?: string }; prefill?: string | { subject?: string; body?: string };
  order?: Record<string, unknown>;
}

export interface BatchActResult { ok: boolean; status?: string; officer_name?: string; reply?: string; applied?: number; reason?: string; error?: string }
export interface TreasuryRoomInfo { room_id: string; room_name: string; fort_id: string; fort_name: string; player_here: boolean }
export interface TreasuryChestInfo {
  ok: boolean; has_treasury_chest: boolean; title_id?: string; title_name?: string; fort_name?: string;
  room_id?: string; room_name?: string; player_here?: boolean; purse_d?: number; treasury_d?: number;
}

export function isLetterGate(r: unknown): boolean {
  if (isOrderByLetter(r)) return true;
  const o = r as Partial<ProposeBatchResult> | null;
  return !!o && typeof o === 'object' && (o.delivery === 'by_letter' || o.reason === 'by_letter') && !!o.letter_to?.cid && !!o.order;
}

export function openLetterGate(r: unknown, onSealed?: () => void): boolean {
  if (!isLetterGate(r)) return false;
  const o = r as ProposeBatchResult;
  const ord = (o.order ?? {}) as Record<string, unknown>;
  const pre = typeof o.prefill === 'object' && o.prefill !== null
    ? [o.prefill.subject, o.prefill.body].filter(Boolean).join('\n\n') : String(o.prefill ?? '');
  const kind = String(ord.kind || 'officer_batch');
  const key = String(ord.key || `${kind}:${String(ord.title_id || Date.now())}`);
  const args = (ord.args && typeof ord.args === 'object' ? ord.args : { ...ord }) as Record<string, string>;
  return orderByLetter({ ...o, ok: false, reason: 'by_letter', prefill: pre, order: { key, kind, args } }, onSealed);
}

async function postProposal<T extends { ok: boolean }>(api: BackendAPI, path: string, body: unknown): Promise<T> {
  const res = await fetch(`${api.base}${path}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    if (data && typeof data === 'object' && 'ok' in data) return data as T;
    const detail = data && typeof data === 'object' && typeof (data as { detail?: unknown }).detail === 'string'
      ? (data as { detail: string }).detail : `HTTP ${res.status}`;
    return { ok: false, reason: detail } as unknown as T;
  }
  return data as T;
}

export async function fetchPendingProposals(api: BackendAPI, domain: ProposalDomain): Promise<PendingBatch[]> {
  const res = await fetch(`${api.base}/api/${domain}/pending_proposals`);
  const data = res.ok ? ((await res.json().catch(() => null)) as { batches?: PendingBatch[] } | null) : null;
  return Array.isArray(data?.batches) ? data.batches : [];
}

export const proposeBatch = (api: BackendAPI, domain: ProposalDomain, titleId: string, ops: ProposalOp[]) =>
  postProposal<ProposeBatchResult>(api, `/api/${domain}/propose_batch`, { title_id: titleId, ops });
export const overruleBatch = (api: BackendAPI, domain: ProposalDomain, batchId: string) =>
  postProposal<BatchActResult>(api, `/api/${domain}/overrule_batch`, { batch_id: batchId });
export const withdrawBatch = (api: BackendAPI, domain: ProposalDomain, batchId: string) =>
  postProposal<BatchActResult>(api, `/api/${domain}/withdraw_batch`, { batch_id: batchId });

export async function fetchTreasuryChest(api: BackendAPI, roomId: string): Promise<TreasuryChestInfo> {
  const res = await fetch(`${api.base}/api/finance/treasury_chest?room_id=${encodeURIComponent(roomId)}`);
  return (res.ok ? ((await res.json().catch(() => null)) as TreasuryChestInfo | null) : null) ?? { ok: false, has_treasury_chest: false };
}
