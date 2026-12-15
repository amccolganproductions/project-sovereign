import '../style/trade-clothes.css';
import type { BackendAPI, MarketBoard } from '../net/BackendAPI';
import { esc, ico } from './folioWindow';
import { iconSvg } from './icons';
import { ModalFrame } from './ModalFrame';

export interface MarketBoardOpts {
  title?: string;
  onOpenBulk?: (structureId: string) => void;
}

/**
 * Market Cross notice & wholesale board: calm folio modal mounted under `#ui`,
 * showing seasonal hours, charter status, proclamations, and county wholesale lots.
 */
export class MarketBoardPanel {
  private readonly modal: ModalFrame;
  private readonly frame: HTMLElement;
  private api: BackendAPI | null = null;
  private board: MarketBoard | null = null;
  private opts: MarketBoardOpts = {};
  private seq = 0;

  constructor(parent: HTMLElement) {
    this.modal = new ModalFrame(parent, { extraClass: 'trade-panel market-board-panel', maxWidth: 640, escClose: true });
    this.frame = this.modal.frame;
    this.frame.classList.add('fo-frame', 'sp');
    this.frame.setAttribute('role', 'dialog');
    this.modal.onClose(() => { this.seq++; this.board = null; this.opts = {}; });
    this.frame.addEventListener('click', (e) => {
      const btn = (e.target as HTMLElement | null)?.closest('[data-act]') as HTMLElement | null;
      if (!btn) return;
      if (btn.dataset.act === 'close') this.close();
      else if (btn.dataset.act === 'bulk' && this.board?.structure_id) {
        const sid = this.board.structure_id;
        const go = this.opts.onOpenBulk;
        this.close();
        go?.(sid);
      }
    });
  }

  connect(api: BackendAPI): void { this.api = api; }
  isOpen(): boolean { return this.modal.isOpen(); }
  close(): void { this.modal.close(); }

  open(settlementId: string, opts: MarketBoardOpts = {}): void {
    if (!this.api) return;
    const seq = ++this.seq;
    this.board = null;
    this.opts = opts;
    this.modal.show();
    const heading = opts.title || 'The Market Cross';
    this.paint(heading, 'Reading the posted bills…', '<div class="lw-wait">One moment…</div>', '', '');
    void this.api.getMarketBoard(settlementId).then((b) => {
      if (seq !== this.seq || !this.modal.isOpen()) return;
      this.board = b;
      this.render(b);
    }).catch(() => {
      if (seq !== this.seq || !this.modal.isOpen()) return;
      this.paint(heading, 'The Market Cross', `<div class="lw-blank">${ico('scroll')}<div>The notice board could not be read just now.</div></div>`, '', '');
    });
  }

  private paint(title: string, sub: string, body: string, note: string, acts: string): void {
    this.frame.setAttribute('aria-label', title);
    this.frame.innerHTML =
      `<span class="fo-corner fo-corner-l" aria-hidden="true">${iconSvg('flourish')}</span>` +
      `<span class="fo-corner fo-corner-r" aria-hidden="true">${iconSvg('flourish')}</span>` +
      '<button class="lw-close sp-close" type="button" data-act="close" title="Close (Esc)" aria-label="Close">✕</button>' +
      `<header class="sp-head"><div class="fo-kicker">${esc(title)}</div>` +
      `<div class="fo-div">${ico('lozenge')}</div><div class="fo-sub">${sub}</div></header>` +
      `<div class="sp-body">${body}</div>` +
      `<footer class="sp-foot"><span class="sp-note">${esc(note)}</span>` +
      `<span class="sp-acts">${acts}<button type="button" class="fo-btn" data-act="close">Close</button></span></footer>`;
  }

  private render(b: MarketBoard): void {
    const title = b.settlement_name ? `${b.settlement_name} — Market Cross` : (this.opts.title || 'The Market Cross');
    const h = b.market_hours;
    const hoursStr = h ? `${h.open_label} – ${h.close_label}` : '';
    const status = b.market_open
      ? `<em>Open</em>${hoursStr ? ` · ${esc(hoursStr)}` : ''}`
      : `Closed${hoursStr ? ` · hours ${esc(hoursStr)}` : ''}`;
    const dayTag = h?.is_fair ? 'Fair day' : h?.is_market_day ? 'Market day' : '';
    const charterStr = typeof b.charter_status === 'string' ? b.charter_status : (b.charter_status?.summary ?? '');
    const sub = [status, dayTag ? esc(dayTag) : '', charterStr ? esc(charterStr) : ''].filter(Boolean).join(' · ');

    const notices = b.notices ?? [];
    const noticesHtml = notices.length
      ? '<ul class="mb-notices">' + notices.map((n) => typeof n === 'string'
        ? `<li>${esc(n)}</li>`
        : `<li>${n.title || n.kind ? `<b>${esc(n.title || n.kind)}</b>` : ''}${esc(n.detail ?? n.text ?? '')}</li>`).join('') + '</ul>'
      : '<div class="lw-quiet sp-empty">No notices are posted at the cross today.</div>';

    const lots = b.bulk_lots ?? [];
    const lotsHtml = lots.length
      ? '<div class="sp-list">' + lots.map((l) =>
        `<div class="sp-row sp-order${l.qty <= 0 ? ' sp-off' : ''}">` +
        `<span class="sp-name">${esc(l.name)}<span class="sp-qty">${l.qty <= 0 ? 'none in store' : `×${l.qty}`}</span></span>` +
        `<span class="sp-price">${esc(l.price_s)}</span></div>`).join('') + '</div>'
      : '<div class="lw-quiet sp-empty">No county lots are offered at wholesale today.</div>';

    const body =
      `<section class="mb-sec"><div class="mb-h">${ico('scroll')}<span>Notices &amp; Proclamations</span></div>${noticesHtml}</section>` +
      `<section class="mb-sec"><div class="mb-h">${ico('coffers')}<span>Wholesale County Lots</span></div>${lotsHtml}</section>`;
    const note = !b.market_open && h?.closed_reason ? h.closed_reason : hoursStr ? `Seasonal daylight market: ${hoursStr}.` : '';
    const bulkBtn = b.market_open && b.structure_id && this.opts.onOpenBulk
      ? '<button type="button" class="fo-btn fo-btn-gold" data-act="bulk">Open bulk trade</button>'
      : '';
    this.paint(title, sub, body, note, bulkBtn);
  }
}
