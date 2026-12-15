import '../style/trade-clothes.css';
import { esc, ico } from './folioWindow';
import { iconSvg } from './icons';
import { ModalFrame } from './ModalFrame';

/**
 * Folio modal for town counters selling a SERVICE (post house, stables, barber…).
 * Shares TradePanel's `.fo-frame.sp` parchment shell and controls.
 */
export interface ServiceButton { text: string; disabled?: boolean; title?: string; run: () => Promise<string | null> }
export interface ServiceBadge { text: string; tone?: 'gold' | 'warn' | 'muted' }
export interface ServiceInlineInput {
  value: string; placeholder?: string; maxLength?: number; submitText?: string;
  cancel: () => void; run: (value: string) => Promise<string | null>;
}
export interface ServiceRow {
  title: string; note?: string; price?: string; badges?: ServiceBadge[];
  button?: ServiceButton; actions?: ServiceButton[]; inlineInput?: ServiceInlineInput;
}

export interface ServiceView {
  head?: string;
  rows: ServiceRow[];
  empty?: string;
  foot?: string;
}

export class TownServicePanel {
  private readonly modal: ModalFrame;
  private readonly frame: HTMLElement;
  private title = '';
  private load: (() => Promise<ServiceView>) | null = null;
  private busy = false;
  private note = '';
  private noteBad = false;
  private onChange: (() => void) | null = null;

  constructor(parent: HTMLElement) {
    this.modal = new ModalFrame(parent, { extraClass: 'trade-panel town-service', maxWidth: 580, escClose: true });
    this.frame = this.modal.frame;
    this.frame.classList.add('fo-frame', 'sp');
    this.frame.setAttribute('role', 'dialog');
    this.modal.onClose(() => {
      this.load = null;
      this.onChange = null;
      this.note = '';
      this.noteBad = false;
    });
  }

  isOpen(): boolean { return this.modal.isOpen(); }
  close(): void { this.modal.close(); }

  /** `onChange` runs after any act that changed the world (the caller refreshes its purse). */
  open(title: string, load: () => Promise<ServiceView>, onChange?: () => void): void {
    this.title = title;
    this.load = load;
    this.onChange = onChange ?? null;
    this.note = '';
    this.noteBad = false;
    this.modal.show();
    this.paint('The keeper looks up…', '<div class="lw-wait">One moment…</div>', '');
    void this.refresh();
  }

  private paint(sub: string, body: string, footNote: string): void {
    this.frame.setAttribute('aria-label', this.title);
    this.frame.innerHTML =
      `<span class="fo-corner fo-corner-l" aria-hidden="true">${iconSvg('flourish')}</span>` +
      `<span class="fo-corner fo-corner-r" aria-hidden="true">${iconSvg('flourish')}</span>` +
      '<button class="lw-close sp-close ts-close" type="button" title="Close (Esc)" aria-label="Close">✕</button>' +
      `<header class="sp-head"><div class="fo-kicker">${esc(this.title)}</div>` +
      `<div class="fo-div">${ico('lozenge')}</div>` +
      `<div class="fo-sub">${esc(sub)}</div></header>` +
      `<div class="sp-body">${body}</div>` +
      `<footer class="sp-foot"><span class="sp-note ts-note${this.noteBad ? ' bad' : ''}" aria-live="polite">${esc(footNote)}</span>` +
      '<span class="sp-acts"><button type="button" class="fo-btn ts-close">Close</button></span></footer>';
    this.frame.querySelectorAll('.ts-close').forEach((b) => b.addEventListener('click', () => this.close()));
  }

  private async refresh(): Promise<void> {
    const load = this.load;
    if (!load) return;
    let view: ServiceView;
    try {
      view = await load();
    } catch {
      if (this.load !== load) return;
      this.paint('The counter', `<div class="lw-blank">${ico('door')}<div>The counter will not answer.</div></div>`, '');
      return;
    }
    if (this.load !== load) return;
    this.render(view);
  }

  private render(v: ServiceView): void {
    const BADGE_BASE = 'display:inline-block;margin-left:6px;padding:1px 6px;border-radius:3px;font:600 11px/1.35 var(--fo-sans);letter-spacing:0.03em;vertical-align:middle;white-space:nowrap;';
    const BADGE_TONE: Record<NonNullable<ServiceBadge['tone']>, string> = {
      gold: 'background:var(--fo-tile-on);border:1px solid var(--fo-gilt);color:var(--fo-gold);',
      warn: 'background:rgba(164,67,47,0.18);border:1px solid var(--fo-rubric);color:var(--fo-rubric);',
      muted: 'background:var(--fo-well);border:1px solid var(--fo-line);color:var(--fo-muted);',
    };
    const btnsOf = (r: ServiceRow): ServiceButton[] => (r.actions?.length ? r.actions : r.button ? [r.button] : []);
    const btnHtml = (b: ServiceButton, i: number, a: number, compact: boolean) =>
      `<button type="button" class="fo-btn sp-buy ts-act"${compact ? ' style="min-width:0;padding:4px 9px"' : ''} data-i="${i}" data-a="${a}"${b.title ? ` title="${esc(b.title)}"` : ''}${b.disabled ? ' disabled' : ''}>${esc(b.text)}</button>`;
    const rows = v.rows.length
      ? '<div class="sp-list">' + v.rows.map((r, i) => {
          const btns = btnsOf(r);
          const badges = (r.badges ?? []).map((b) => `<span style="${BADGE_BASE}${BADGE_TONE[b.tone ?? 'muted']}">${esc(b.text)}</span>`).join('');
          const actHtml = btns.length > 1
            ? `<span class="ts-acts" style="display:flex;flex-wrap:wrap;justify-content:flex-end;gap:5px">${btns.map((b, a) => btnHtml(b, i, a, true)).join('')}</span>`
            : btns.length === 1 ? btnHtml(btns[0], i, 0, false) : '<span></span>';
          const inp = r.inlineInput;
          const inlineHtml = inp
            ? `<div class="ts-inline-row" data-i="${i}" style="display:flex;align-items:center;gap:6px;padding:6px 8px 8px;background:var(--fo-well);border-bottom:1px solid var(--fo-rule)">` +
              `<input type="text" class="sp-input ts-inline-in" value="${esc(inp.value)}" placeholder="${esc(inp.placeholder ?? '')}" maxlength="${inp.maxLength ?? 32}" autocomplete="off" spellcheck="false" style="flex:1 1 auto;min-width:0" />` +
              `<button type="button" class="fo-btn sp-buy ts-inline-save" style="min-width:0;padding:4px 10px">${esc(inp.submitText ?? 'Save')}</button>` +
              `<button type="button" class="fo-btn sp-buy ts-inline-cancel" style="min-width:0;padding:4px 10px">Cancel</button></div>`
            : '';
          return `<div class="sp-row ts-row"><span class="sp-name sp-two"${badges ? ' style="white-space:normal"' : ''}><span>${esc(r.title)}${badges}</span>` +
            `${r.note ? `<span class="sp-when" style="white-space:normal">${esc(r.note)}</span>` : ''}</span>` +
            `<span class="sp-price">${esc(r.price ?? '')}</span>${actHtml}</div>${inlineHtml}`;
        }).join('') + '</div>'
      : `<div class="lw-quiet sp-empty">${esc(v.empty ?? 'Nothing here.')}</div>`;
    this.paint(v.head || 'Service counter', rows, this.note || v.foot || '');
    this.frame.querySelectorAll('.ts-act').forEach((el) => {
      el.addEventListener('click', () => {
        const ds = (el as HTMLElement).dataset;
        const row = v.rows[Number(ds.i)];
        const btn = row ? btnsOf(row)[Number(ds.a ?? '0')] : undefined;
        if (btn && !this.busy) void this.act(btn.run);
      });
    });
    const inlineRow = this.frame.querySelector('.ts-inline-row') as HTMLElement | null;
    const inpSpec = inlineRow ? v.rows[Number(inlineRow.dataset.i)]?.inlineInput : undefined;
    const field = inlineRow?.querySelector('.ts-inline-in') as HTMLInputElement | null;
    if (inlineRow && inpSpec && field) {
      const submit = () => { if (!this.busy) void this.act(() => inpSpec.run(field.value)); };
      const cancel = () => { if (!this.busy) { inpSpec.cancel(); this.note = ''; this.noteBad = false; void this.refresh(); } };
      inlineRow.querySelector('.ts-inline-save')?.addEventListener('click', submit);
      inlineRow.querySelector('.ts-inline-cancel')?.addEventListener('click', cancel);
      field.addEventListener('keydown', (e) => { e.stopPropagation(); if (e.key === 'Enter') { e.preventDefault(); submit(); } });
      field.focus();
      field.select();
    }
  }

  private async act(run: () => Promise<string | null>): Promise<void> {
    this.busy = true;
    try {
      this.note = (await run()) ?? '';
      this.noteBad = false;
      this.onChange?.();
    } catch (err) {
      const d = (err as { detail?: { message?: string } | string }).detail;
      this.note = (typeof d === 'string' ? d : d?.message) ?? 'It cannot be done.';
      this.noteBad = true;
    } finally {
      this.busy = false;
    }
    await this.refresh();
  }
}
