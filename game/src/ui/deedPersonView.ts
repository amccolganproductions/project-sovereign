import type { BackendAPI, CaseOrder, DeedRow, DeedsPerson, DeedsView, OrderByLetter } from '../net/BackendAPI';
import { cap, esc, faceSlot, sentence } from './folioWindow';
import { failedWords, isOrderByLetter, orderByLetter, orderOf, ridingWords } from './orderByLetter';
import { refusalOf } from './SearchPanel';

/**
 * THE PERSON'S FILE (deeds book P3b) - the Deeds book's right page when a soul
 * is chosen on the People leaf and no deed is: their face and name (the
 * dossier's door), where they stand to him, the repute he knows them by, the
 * boxes of what he holds against them; the three orders the case file offers
 * on a soul in question, here for anyone (the server takes them with no case);
 * and every deed of theirs he knows, by their part in it, through the one row.
 *
 * Only what the server sent: no count, role or word it did not. The lord's own
 * file reads as his own record, with no orders.
 */

/** A soul's deeds by the part the server says they play in each (`part`). */
export const PARTS: [string, string, string][] = [
  ['did', 'Did', 'You did'], ['suffered', 'Suffered', 'Done to you'], ['said_of', 'Said of them', 'Said of you'],
  ['knows', 'Knows', 'Also touching you'],
];

const GROUP_WORDS: Record<string, string> = { household: 'Household', council: 'Council', beyond: 'Beyond the walls' };

export type PersonOrderKind = 'watch' | 'read_letters' | 'search';
/** The case file's three orders on a soul (caseFileView ORDERS), with no case. */
const ORDERS: [PersonOrderKind, string, string][] = [
  ['watch', 'Have them watched', 'The watch'], ['read_letters', 'Have their letters read', 'Their letters'],
  ['search', 'Have their chamber searched', 'Their chamber'],
];

/** The orders given from a person's file this open, and the one in flight. */
export class PersonOrders {
  private readonly done = new Map<string, { ok: boolean; text: string }>();
  private busy = '';

  /** A fresh open: an order still in flight from the last one no longer shuts the buttons. */
  reset(): void {
    this.done.clear();
    this.busy = '';
  }

  /** ORDERS TRAVEL: `p` is their row in the People list - its `ridings` (shut, saying so)
   *  and `orders_failed` (said, offered again) hold after a reopen; this open's own answers
   *  stand in when an older server sends neither. */
  html(cid: string, p?: Pick<DeedsPerson, 'ridings' | 'orders_failed'> | null): string {
    let h = '<div class="pmw-marks dw-porders">';
    let said = '';
    for (const [k, label, short] of ORDERS) {
      const key = `${k}|${cid}`;
      const ride = orderOf(p?.ridings ?? [], [k]);
      const miss = orderOf(p?.orders_failed ?? [], [k]);
      const mine = this.done.get(key);
      if (!ride && !mine && miss) {
        const text = failedWords(miss.kind, miss.reason ?? '');
        h += `<button type="button" class="pmw-mark srch-order" data-act="porder" data-kind="${k}" data-cid="${esc(cid)}"` +
          `${this.busy ? ' disabled' : ''} title="${esc(text)}">${esc(this.busy === key ? `${label}…` : label)}</button>`;
        said += `<span class="srch-oln srch-no"><b>${esc(short)}</b>${esc(text)}</span>`;
        continue;
      }
      const o = ride ? { ok: true, text: ridingWords(ride.to_name, ride.kind) } : mine;
      h += `<button type="button" class="pmw-mark srch-order${o ? (o.ok ? ' on' : ' srch-no') : ''}" data-act="porder"` +
        ` data-kind="${k}" data-cid="${esc(cid)}"${o || this.busy ? ' disabled' : ''}${o && (!o.ok || ride) ? ` title="${esc(o.text)}"` : ''}>` +
        `${esc(this.busy === key ? `${label}…` : label)}</button>`;
      if (o) said += `<span class="srch-oln${o.ok ? '' : ' srch-no'}"><b>${esc(short)}</b>${esc(o.text)}</span>`;
    }
    return `${h}</div>${said ? `<div class="srch-osaid">${said}</div>` : ''}`;
  }

  /** One order, as the case file gives it but with no case: a watch and the
   *  letters from the spymaster; a search from the marshal when that seat is
   *  held, else the spymaster (the case file's own rule). */
  async give(api: BackendAPI, kind: string, cid: string, paint: () => void, alive: () => boolean): Promise<void> {
    const k = ORDERS.find(([x]) => x === kind)?.[0];
    const key = `${k}|${cid}`;
    if (!k || !cid || this.busy || this.done.has(key)) return;
    this.busy = key;
    paint();
    let res: { ok: boolean; text: string };
    let r: CaseOrder | OrderByLetter | null = null;
    try {
      if (k === 'search') {
        const seats = (await api.councilBook()).seats ?? [];
        // never the officer whose own chamber it is (a search of the marshal goes to the spymaster)
        const held = (s: string): string => {
          const c = seats.find((x) => x.seat === s && x.holder)?.holder?.cid ?? '';
          return c === cid ? '' : c;
        };
        const off = held('marshal') || held('spymaster');
        if (!off) throw Object.assign(new Error('no searcher'), { detail: 'You have no marshal or spymaster to send.' });
        r = await api.searchOrder(off, cid);
      } else {
        r = await api.caseSoulOrder(k, cid);
      }
      res = { ok: true, text: sentence((isOrderByLetter(r) ? '' : r.line) || 'It is set going') };
    } catch (err) {
      res = { ok: false, text: sentence(refusalOf(err, 'it cannot be done')) };
    }
    // an older open's answer frees only its own flag, never a newer order's
    if (this.busy === key) this.busy = '';
    if (!alive()) return;
    // ORDERS TRAVEL (orderByLetter.ts): nothing set going yet - the note to his officer, the file
    // as it was; sealed, the act is shut and says the order rides (this open only)
    if (isOrderByLetter(r)) {
      const to = r.letter_to.name;
      orderByLetter(r, () => {
        if (!alive()) return;
        this.done.set(key, { ok: true, text: ridingWords(to, k) });
        paint();
      });
      paint();
      return;
    }
    this.done.set(key, res);
    paint();
  }
}

/** Their deeds, by part, each through the caller's row (its click opens the
 *  deed's page). '' when the view holds none. */
export function partsHtml(v: DeedsView, me: boolean, row: (r: DeedRow) => string, keep: (r: DeedRow) => boolean): string {
  const seen = new Set<string>();
  const rows = [...(v.groups ?? []).flatMap((g) => g?.rows ?? []), ...(v.yours_seen ?? []).map((r) => ({ ...r, part: r.part || 'knows' }))]
    .filter((r) => r && !seen.has(r.id) && (seen.add(r.id), true));
  let html = '';
  for (const [part, label, mine] of PARTS) {
    const list = rows.filter((r) => (PARTS.some(([k]) => k === r.part) ? r.part : 'knows') === part && keep(r));
    if (!list.length) continue;
    html += `<section class="dw-sec"><div class="lw-h dw-h"><span>${esc(me ? mine : label)}</span><span class="lw-count">${list.length}</span></div>` +
      list.map(row).join('') + '</section>';
  }
  return html;
}

/** The file's page: its chapter head, then the body (orders, their deeds). */
/** A soul with no row in the People list (a file opened from a dossier, no deed of theirs in the
 *  book): the orders the lord has on them come on the view's own `about`, so they hold after a reopen. */
function aboutOrders(v: DeedsView | null, cid: string): Pick<DeedsPerson, 'ridings' | 'orders_failed'> | null {
  const a = v?.about;
  return a && a.cid === cid ? { ridings: a.ridings ?? [], orders_failed: a.orders_failed ?? [] } : null;
}

export function personFileHtml(o: {
  cid: string; me: boolean; person: DeedsPerson | null; view: DeedsView | null; failed: boolean;
  bars: string; orders: PersonOrders; row: (r: DeedRow) => string;
  /** The matches touching them that wait on his word (the caller's rows). */
  awaiting?: string;
}): string {
  const { cid, me, person: p, view: v } = o;
  const name = me ? 'You' : v?.about?.name || (p ? cap(p.name) : '') || 'Someone';
  const where = me ? 'Your own record'
    : (p?.groups?.length ? p.groups : p ? [p.group] : []).map((g) => GROUP_WORDS[g] ?? '').filter(Boolean).join(' · ');
  // the server's finished "who they are" line says the repute too: one line, never both
  const who = !me ? (p?.who ?? '').trim() : '';
  const repute = who || (!me && v?.about?.infamy_word ? `By what you know, ${v.about.infamy_word}.` : '');
  const nameEl = me
    ? `<span class="dw-pfname">${esc(name)}</span>`
    : `<button type="button" class="dw-pfname" data-act="dossier" data-cid="${esc(cid)}" title="Open their dossier">${esc(name)}</button>`;
  const head =
    '<header class="mw-chapter dw-chapter dw-phead">' +
    faceSlot(p && !p.has_face ? '' : cid, name, 'lg', false) +
    '<div class="dw-pfw">' +
    (where ? `<div class="mw-kick"><span>${esc(where)}</span></div>` : '') +
    `<h2 class="mw-ttl dw-ttl">${nameEl}</h2>` +
    (repute ? `<div class="mw-dates">${esc(repute)}</div>` : '') +
    '</div>' +
    (o.bars || p?.in_hand ? `<div class="dw-pfbars">${o.bars ? `<span class="dw-bars">${o.bars}</span>` : ''}` +
      `${p?.in_hand ? '<span class="dw-ptag" title="A case touching them is open before you">In hand</span>' : ''}</div>` : '') +
    '</header>';
  let body = (o.awaiting ?? '') + (me ? '' : `<section class="mw-sec">${hd('What you may order')}${o.orders.html(cid, o.person ?? aboutOrders(v, cid))}</section>`);
  if (!v) {
    body += o.failed ? '<div class="lw-quiet">Their deeds cannot be read just now.</div>' : '<div class="lw-wait">Reading the record…</div>';
  } else {
    const parts = partsHtml(v, me, o.row, () => true);
    body += parts || `<div class="lw-quiet">${me ? 'You know of no deed of your own.' : `You know of no deed touching ${esc(name)}.`}</div>`;
  }
  return head + `<div class="mw-leafbody dw-body fw-scroll">${body}</div>`;
}

const hd = (t: string): string => `<div class="lw-h"><span>${esc(t)}</span></div>`;
