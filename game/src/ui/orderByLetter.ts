import type { OrderByLetter, OrderByPage } from '../net/BackendAPI';
import type { MatterLetterAnswer } from './MattersWindow';

/**
 * ORDERS TRAVEL (user 2026-11-26; server db/matter_post.order_gate): an order
 * from the book is carried by a named officer. Spoken at once when he stands
 * in the lord's room (the route's old success body); otherwise the route
 * answers `{ok: false, reason: 'by_letter', letter_to, prefill, order}` and
 * NOTHING HAS HAPPENED: the order rides in a sealed note to him, attached in
 * the Letters composer exactly as a docket matter's answer is (MatterLetterAnswer,
 * its `order` set), and acts when the note reaches him.
 *
 * One door for every caller of the nine routes: `orderByLetter(r, onSealed)`
 * opens the composer and returns true when `r` is that answer. `onSealed` runs
 * when a letter carrying that order is sealed (LetterPanel.send calls
 * `ordersSealed`), so the page he came from can show it on the road; a
 * composer closed unsealed leaves nothing done and nothing to undo.
 */

/** What an order says, by its kind (the composer's row, a sent letter's list). */
export const ORDER_WORDS: Record<string, string> = {
  accuse: 'to lay it before the court',
  charge: 'to lay it before the court',
  // crime-flow E7: one kind withdraws a charge OR closes an inquiry (the server's prefill says
  // which); words true of both, never "the charge" for an inquiry that charged no one
  withdraw: 'to let the matter rest',
  look_into: 'to have it looked into',
  inquire: 'to take up the inquiry',
  watch: 'to have them watched',
  read_letters: 'to have their letters read',
  search: 'to have their chamber searched',
  cry: 'to have it cried',
  council: 'to lay it before your council',
  // crime-flow G2: one kind names a justice OR dismisses one (args.dismiss) - words true of both
  appoint: 'about the justice’s chair',
  // FR6a: an audit ordered from the treasury travels like the rest
  audit: 'to go over the rolls',
};
export const orderWords = (kind: string): string => ORDER_WORDS[kind] ?? 'given in your name';
/** "Your order" and, its kind known, what it bids (the one wording of the lines below). */
const yourOrder = (kind: string): string => (ORDER_WORDS[kind] ? `Your order ${ORDER_WORDS[kind]}` : 'Your order');
/** An order on the road (a row's mark, the deed's page, its act's hover, the Moot Roll). */
export const ridingWords = (toName: string, kind = ''): string =>
  `${yourOrder(kind)} is on its way to ${toName || 'your officer'}.`;
/** An order that reached its officer and could not be done (the server's reason). */
export const failedWords = (kind: string, reason: string): string =>
  `${yourOrder(kind)} did not land: ${(reason || 'it could not be carried out').replace(/[.\s]+$/, '')}.`;

/** One order on the road, or one that did not land, as the payloads send them
 *  (`cid`: the soul a watch / letters / search is against, on a case file). */
export interface OrderMark { kind: string; to_name: string; reason?: string; cid?: string }
/** Every order a payload names: its list, else its single one (an older server). */
export function ordersOf(list?: OrderMark[] | null, one?: OrderMark | null): OrderMark[] {
  return Array.isArray(list) ? list : one ? [one] : [];
}
/** The first of `marks` of one of `kinds` (and against `cid`, when given). */
export function orderOf(marks: OrderMark[], kinds: string[], cid?: string): OrderMark | undefined {
  return marks.find((m) => kinds.includes(m.kind) && (cid === undefined || m.cid === cid));
}

/** The route's answer is an order to be sealed in a letter. */
export function isOrderByLetter(r: unknown): r is OrderByLetter {
  const o = r as Partial<OrderByLetter> | null;
  return !!o && typeof o === 'object' && o.ok === false && o.reason === 'by_letter'
    && !!o.letter_to?.cid && !!o.order?.key && !!o.order.kind;
}

/** crime-flow C3: the order went BY THE PAGE (an officer elsewhere in the keep): already sealed
 *  and on its way - the page that asked shows this one line, and no composer opens. */
export function isOrderByPage(r: unknown): r is OrderByPage {
  const o = r as Partial<OrderByPage> | null;
  return !!o && typeof o === 'object' && o.route === 'by_page' && typeof o.line === 'string';
}
/** The one line of a by-page order ('' for any other answer). */
export function pageLine(r: unknown): string {
  return isOrderByPage(r) ? r.line : '';
}

/** The Letters composer's door (UIOverlay sets it): opened over the page, to the officer. */
let composer: ((a: MatterLetterAnswer) => void) | null = null;
export function setOrderComposer(fn: (a: MatterLetterAnswer) => void): void {
  composer = fn;
}

/** Order key -> what its page does once a letter carrying it is sealed. */
const waiting = new Map<string, () => void>();

/** `r` is a by-letter answer: the composer opens to its carrier with the prefill
 *  in the pen and the order attached, and true is returned (the caller leaves
 *  its page as it was). Any other answer: false, and nothing is done here. */
export function orderByLetter(r: unknown, onSealed?: () => void): boolean {
  if (isOrderByPage(r)) return false; // the page carries it: the caller shows r.line, no letter
  if (!isOrderByLetter(r)) return false;
  const { letter_to: to, order } = r;
  if (onSealed) waiting.set(order.key, onSealed);
  else waiting.delete(order.key);
  const a: MatterLetterAnswer = {
    cid: to.cid, name: to.name, matter_id: order.key, verb: order.kind, choice: null,
    // why the page could not carry it (abed, away, on another errand), when the server says
    args: order.args, prefill: r.prefill || '', line: r.why ? `Your order (${r.why.replace(/[.\s]+$/, '')})` : 'Your order',
    label: orderWords(order.kind),
    order: { key: order.key, kind: order.kind, args: order.args ?? {} },
  };
  if (composer) composer(a);
  else console.warn('[orders] no letter composer to carry the order', order.key);
  return true;
}

/** FR3 (Carbon C5): a docket decree given from a case page (matters/act - "Close it" on an
 *  inquiry another opened) answered `by_letter` with NO order attached: the matter's own answer
 *  rides the note, exactly as Before You's card writes it (MattersWindow.act). The composer opens
 *  and true is returned; nothing is done until it is sealed. Any other answer: false. */
export function matterByLetter(r: unknown, label: string, args: Record<string, string>): boolean {
  const o = r as { ok?: unknown; reason?: unknown; letter_to?: { cid?: string; name?: string };
    matter_id?: string; verb?: string; choice?: string; prefill?: string } | null;
  if (!o || typeof o !== 'object' || o.ok !== false || o.reason !== 'by_letter' || isOrderByLetter(r)) return false;
  if (!o.letter_to?.cid || !o.matter_id || !o.verb) return false;
  const a: MatterLetterAnswer = {
    cid: o.letter_to.cid, name: o.letter_to.name ?? '', matter_id: o.matter_id, verb: o.verb,
    choice: o.choice || null, args, prefill: o.prefill || '', line: '', label,
  };
  if (composer) composer(a);
  else console.warn('[orders] no letter composer to carry the answer', o.matter_id);
  return true;
}

/** A letter carrying these orders or matter answers is sealed: each page that gave one is told. */
export function ordersSealed(keys: string[]): void {
  for (const k of keys) {
    const fn = waiting.get(k);
    waiting.delete(k);
    try {
      fn?.();
    } catch (err) {
      console.warn('[orders] a page could not show its sealed order:', err);
    }
  }
}

/** Notify open views (SpanBook, etc.) that a letter was read, answered, or sealed. */
export function emitLettersChanged(letterId?: string): void {
  window.dispatchEvent(new CustomEvent('sovereign:letters-changed', { detail: { letterId } }));
}
export type AnswerGateSource =
  | 'statecraft' | 'betray' | 'intrigue' | 'tourney' | 'blackmail_demand'
  | 'envoy_continue' | 'spy_continue' | 'spy_order' | 'spy_stand_down' | 'kin_continue' | 'kin_ask';
export interface AnswerGateRequest {
  source: AnswerGateSource; ref_id: string; choice: string; target_cid?: string; args?: Record<string, unknown>;
}
interface AnswerGatePayload {
  ok: boolean; direct?: boolean; reason?: string; letter_to?: { cid: string; name: string };
  matter_id?: string; verb?: string; choice?: string | null; args?: Record<string, unknown>;
  prefill?: string; label?: string; in_reply_to?: string; allow_captive_reply?: boolean;
}
const apiBase = (base?: string): string =>
  base || (typeof location !== 'undefined' ? new URLSearchParams(location.search).get('backend') : null) || 'http://127.0.0.1:8000';

/** Gate a letter-form response through POST /api/letter/answer_gate: opens the composer with
 *  the answer chip attached when away (`reason: 'by_letter'`), or runs `onDirect` face to face. */
export async function openAnswerByLetter(
  req: AnswerGateRequest,
  onDirect: () => void | Promise<void>,
  onSealed?: () => void,
  opts?: { base?: string; line?: string; label?: string; onError?: (reason: string) => void },
): Promise<'by_letter' | 'direct' | 'error'> {
  let d: AnswerGatePayload | null = null;
  try {
    const res = await fetch(`${apiBase(opts?.base)}/api/letter/answer_gate`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(req),
    });
    d = (await res.json().catch(() => null)) as AnswerGatePayload | null;
    if (!res.ok && (!d || typeof d !== 'object')) { opts?.onError?.(`HTTP ${res.status}`); return 'error'; }
  } catch { opts?.onError?.('The clerks could not be reached just now.'); return 'error'; }
  if (d && d.ok === false && d.reason === 'by_letter' && d.letter_to?.cid && d.matter_id && d.verb) {
    if (onSealed) waiting.set(d.matter_id, onSealed); else waiting.delete(d.matter_id);
    const args: Record<string, unknown> = { ...(req.args ?? {}), ...(d.args ?? {}), ...(d.in_reply_to ? { in_reply_to: d.in_reply_to } : {}) };
    const a: MatterLetterAnswer = {
      cid: d.letter_to.cid, name: d.letter_to.name || '', matter_id: d.matter_id, verb: d.verb,
      choice: d.choice ?? req.choice ?? null, args, prefill: d.prefill || '', line: opts?.line || '',
      label: d.label || opts?.label || req.choice, in_reply_to: d.in_reply_to, allow_captive_reply: d.allow_captive_reply,
    };
    if (composer) composer(a); else console.warn('[letters] no composer to carry the answer', d.matter_id);
    return 'by_letter';
  }
  if (d?.ok && d.direct) { await onDirect(); return 'direct'; }
  opts?.onError?.(d?.reason || 'It could not be answered just now.');
  return 'error';
}
