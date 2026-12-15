import type { BackendAPI } from '../net/BackendAPI';
import { fmtLSD } from '../core/money';
import { inspectBook, type BookInspectResult } from '../net/statecraftBooksApi';
import { dateText } from './folioWindow';
import { ModalFrame } from './ModalFrame';

export interface BookInspectOpts { title?: string; onOpenEconomy?: () => void; onOpenMilitary?: () => void }

const FIG_LABELS: Record<string, string> = {
  gold: 'Treasury', treasury: 'Treasury', treasury_d: 'Treasury',
  rn: "Last month's net", render_d: 'Monthly render', income_d: 'Monthly income',
  sm: 'Food stores', larder: 'Larder', barns: 'Barns', food: 'Food stores',
  pr: 'Market prices', dt: 'Debt standing', debt: 'Debt', debt_d: 'Debt',
  wb: 'Works built', wa: 'Work under way', un: 'Unrest', unrest: 'Unrest',
  mil: 'Title host', rmil: 'Realm host', lv: 'Levy pool', levies: 'Levies', levy: 'Levies',
  kn: 'Household knights', knights: 'Household knights', co: 'Hired companies', companies: 'Companies',
  drill: 'Drill', intent: 'War intent',
};
const COIN_KEYS = /^(treasury|gold|debt|render|income|coin|balance|cost|arrears)(_d)?$|_d$/;
const humanKey = (s: unknown): string => String(s ?? '').replace(/_/g, ' ').trim();

const el = <K extends keyof HTMLElementTagNameMap>(tag: K, cls?: string, text?: string): HTMLElementTagNameMap[K] => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
};

function fmtFigure(key: string, val: unknown): string {
  if (val == null) return '—';
  if (key === 'rn' && Array.isArray(val) && val.length >= 2) {
    const [day, net] = [Number(val[0]), Math.round(Number(val[1]))];
    const amt = `${net >= 0 ? '+' : '−'}${fmtLSD(Math.abs(net))}`;
    return day > 0 ? `${amt} (${dateText(day)})` : amt;
  }
  if (key === 'sm' && typeof val === 'number') return `${val} ${val === 1 ? 'month' : 'months'}`;
  if (key === 'pr' && Array.isArray(val)) {
    return val.length ? val.map((p) => (Array.isArray(p) && p.length >= 2 ? `${humanKey(p[0])} ${fmtLSD(Math.round(Number(p[1])))}` : fmtFigure('', p))).join(', ') : 'None';
  }
  if (key === 'dt' && Array.isArray(val) && val.length >= 1) {
    const st = humanKey(val[0]); const cap = st ? st[0].toUpperCase() + st.slice(1) : '—';
    return val[1] ? `${cap} (project loan)` : cap;
  }
  if (key === 'wb' && Array.isArray(val)) {
    return val.length ? val.map((w) => (Array.isArray(w) && w.length >= 2 ? `${humanKey(w[0])} (${w[1]}%)` : fmtFigure('', w))).join(', ') : 'None';
  }
  if (key === 'wa' && typeof val === 'string') return val ? humanKey(val) : 'None';
  if (key === 'co' && Array.isArray(val)) {
    return val.length ? val.map((c) => (Array.isArray(c) && c.length >= 4 ? `${String(c[2] || humanKey(c[1]) || 'Company')} (${Number(c[3])} men)` : fmtFigure('', c))).join(', ') : 'None';
  }
  if (typeof val === 'boolean') return val ? 'Yes' : 'No';
  if (typeof val === 'number') return COIN_KEYS.test(key) ? fmtLSD(Math.round(val)) : val.toLocaleString('en-GB');
  if (typeof val === 'string') return val || '—';
  if (Array.isArray(val)) return val.length ? val.map((x) => fmtFigure('', x)).join(', ') : 'None';
  if (typeof val === 'object') {
    const o = val as Record<string, unknown>;
    return o.none === true ? 'None observed'
      : Object.entries(o).filter(([, v]) => v != null && v !== '' && v !== false).map(([k, v]) => `${humanKey(k)}: ${fmtFigure(k, v)}`).join(' · ') || '—';
  }
  return String(val);
}

const statBox = (label: string, value: string, cls = ''): HTMLElement => {
  const b = el('div', `bi-stat${cls ? ` ${cls}` : ''}`);
  b.append(el('span', '', label), el('b', '', value));
  return b;
};
const makeRow = (cells: readonly [string, string?][], tag: 'th' | 'td' = 'td'): HTMLTableRowElement => {
  const tr = el('tr');
  for (const [text, cls] of cells) tr.appendChild(el(tag, cls, text));
  return tr;
};

let modal: ModalFrame | null = null;
let reqSeq = 0;
export const closeBookInspectModal = (): void => { modal?.close(); };

export function openBookInspectModal(api: BackendAPI, itemId: string, opts: BookInspectOpts = {}): void {
  modal ??= new ModalFrame(document.getElementById('ui') ?? document.body, { extraClass: 'trade-panel book-inspect-modal', maxWidth: 640, escClose: true });
  const m = modal; const seq = ++reqSeq;
  m.setContent(opts.title || 'Inspecting Book', '');
  m.frame.appendChild(el('div', 'bi-body bi-loading', 'Turning the pages…'));
  m.show();
  void inspectBook(api, itemId).then((res) => {
    if (seq !== reqSeq || !m.isOpen()) return;
    renderInspect(m, res, opts);
    if (res.ok && res.kind === 'hidden_tally') window.dispatchEvent(new Event('sovereign:tick'));
  }).catch(() => {
    if (seq !== reqSeq || !m.isOpen()) return;
    m.setContent(opts.title || 'Book Inspection', '');
    m.frame.appendChild(el('div', 'bi-body bi-err', 'The pages cannot be examined just now.'));
  });
}

function renderInspect(m: ModalFrame, r: BookInspectResult, opts: BookInspectOpts): void {
  if (!r.ok) {
    m.setContent(opts.title || 'Book Inspection', '');
    m.frame.appendChild(el('div', 'bi-body bi-err', r.message || r.reason || 'You cannot inspect this book.'));
    return;
  }
  m.setContent(r.name || opts.title || 'Book Inspection', '');
  const body = el('div', 'bi-body');
  const footBtn = (label: string, fn?: () => void): void => {
    if (!fn) return;
    const foot = el('div', 'bi-foot'); const btn = el('button', 'wd-btn', label); btn.type = 'button';
    btn.addEventListener('click', () => { m.close(); fn(); });
    foot.appendChild(btn); body.appendChild(foot);
  };

  if (r.kind === 'hidden_tally') {
    body.appendChild(el('div', 'bi-meta', `${r.title_name ? `${r.title_name} · ` : ''}Private tally of ${r.steward_name || 'the Steward'} — Cooked vs. True Bottom Line`));
    const stats = el('div', 'bi-stats');
    stats.append(statBox('Reported Total', fmtLSD(r.total_reported_d)), statBox('True Render', fmtLSD(r.total_real_d)),
      statBox('Skimmed', `${fmtLSD(r.total_skim_d)} (${r.total_skim_d}d)`, 'is-skim'));
    const tbl = el('table', 'bi-table'); const thead = el('thead'); const tb = el('tbody'); const tf = el('tfoot');
    thead.appendChild(makeRow([['Month'], ['Reported'], ['Actual'], ['Skimmed']], 'th'));
    if (!r.rows.length) { const tr = el('tr'); const td = el('td', 'bi-empty', 'No entries recorded in this tally.'); td.colSpan = 4; tr.appendChild(td); tb.appendChild(tr); }
    for (const row of r.rows) {
      tb.appendChild(makeRow([[row.month || dateText(row.day_ord) || '—'], [fmtLSD(row.reported_d), 'bi-num'],
        [fmtLSD(row.real_d), 'bi-num'], [row.skim_d > 0 ? `−${fmtLSD(row.skim_d)}` : '—', `bi-num${row.skim_d > 0 ? ' bi-skim' : ''}`]]));
    }
    tf.appendChild(makeRow([['Total'], [fmtLSD(r.total_reported_d), 'bi-num'], [fmtLSD(r.total_real_d), 'bi-num'],
      [`${fmtLSD(r.total_skim_d)} (${r.total_skim_d}d)`, 'bi-num bi-skim']]));
    tbl.append(thead, tb, tf); body.append(stats, tbl);
    footBtn('Open Economy', opts.onOpenEconomy);
  } else if (r.kind === 'rival_copy') {
    const kLbl = r.copy_kind === 'muster_roll' ? 'Copied Muster Roll' : 'Copied Ledger';
    body.appendChild(el('div', 'bi-meta', `${r.source_name || r.source_tid} · ${kLbl}${r.copied_day ? ` · copied ${dateText(r.copied_day)}` : ''}`));
    const entries = Object.entries(r.figures ?? {});
    if (!entries.length) body.appendChild(el('div', 'bi-empty', 'No readable figures were lifted onto these sheets.'));
    else {
      const grid = el('div', 'bi-kv');
      for (const [k, v] of entries) { const row = el('div', 'bi-kv-row'); row.append(el('span', 'bi-kv-k', FIG_LABELS[k] ?? k.replace(/_d$/, '').replace(/_/g, ' ')), el('b', 'bi-kv-v', fmtFigure(k, v))); grid.appendChild(row); }
      body.appendChild(grid);
    }
  } else {
    const isRoll = r.kind === 'muster_roll';
    body.appendChild(el('div', 'bi-meta', `${r.title_name || r.title_id} · ${isRoll ? 'Muster Roll' : "Steward’s Ledger"}`));
    if (!isRoll) {
      const stats = el('div', 'bi-stats');
      stats.append(statBox("Steward’s Book Balance", fmtLSD(r.book_balance_d ?? 0)), statBox('Last Reconciled', r.book_reconciled_day ? dateText(r.book_reconciled_day) : 'Not yet counted'));
      body.appendChild(stats);
      if ((r.shortfall_known_d ?? 0) > 0) {
        const al = el('div', 'bi-shortfall');
        al.append(el('b', '', `Known chest shortfall: ${fmtLSD(r.shortfall_known_d!)}`), el('span', '', r.shortfall_note || 'The physical treasury chest counted short of the Steward’s books.'));
        body.appendChild(al);
      }
      footBtn('Open Economy', opts.onOpenEconomy);
    } else {
      body.appendChild(el('p', 'bi-note', 'Physical muster roll recording levies, household knights, companies, and drill for this title.'));
      footBtn('Open Military', opts.onOpenMilitary);
    }
  }
  m.frame.appendChild(body);
}
