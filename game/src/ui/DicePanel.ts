import '../style/trade-clothes.css';
import type { BackendAPI, VenueDiceResult } from '../net/BackendAPI';
import { fmtLSD } from '../core/money';
import { esc, ico } from './folioWindow';
import { iconSvg } from './icons';
import { ModalFrame } from './ModalFrame';

/** Someone the lord may throw against at this table. */
export interface DiceOpponent {
  cid: string;
  name: string;
}

/**
 * "Play at dice…" at a tavern table (Living Inn epic, phase H): a patron (or
 * the table's company) to throw against, a stake in pence bounded by the
 * lord's purse — and by the other side's, which the server tells us only when
 * it declines (`max_stake`) — a "Load the dice" box with the honest warning,
 * and Throw / Leave. The game is the server's (POST /api/venue/dice: three
 * throws of two dice each, the higher sum takes the stake, level is thrown
 * once more, still level is a push); this panel only asks and shows the
 * throws, the totals, the winner and the coin. The line for the room is the
 * server's too — nothing here narrates.
 *
 * The parchment frame, chips and foot are the trade counter's (TradePanel,
 * RoomBookingPanel), so the panels a taproom opens read as one house style.
 */
export class DicePanel {
  private readonly modal: ModalFrame;
  private readonly frame: HTMLElement;
  private api: BackendAPI | null = null;
  private opponents: DiceOpponent[] = [];
  private picked: string | null = null;
  private stake = 4;
  private loaded = false;
  /** His purse in pence, read off the HUD's own fetch; null until known. */
  private purse: number | null = null;
  /** The other side's limit, once a decline has named it. */
  private limit: { cid: string; max: number } | null = null;
  /** Souls who declined with an empty purse: marked in the list, and the
   *  next to ask is picked in their place. */
  private broke = new Set<string>();
  private last: VenueDiceResult | null = null;
  /** A line under the stake: a decline's reason, a short purse. */
  private note = '';
  private busy = false;
  private onPlayed: ((r: VenueDiceResult) => void) | null = null;

  constructor(parent: HTMLElement) {
    this.modal = new ModalFrame(parent, { extraClass: 'trade-panel dice-panel', maxWidth: 500, escClose: true });
    this.frame = this.modal.frame;
    this.frame.classList.add('fo-frame', 'sp');
    this.frame.setAttribute('role', 'dialog');
    this.modal.onClose(() => {
      this.opponents = [];
      this.picked = null;
      this.last = null;
      this.limit = null;
      this.note = '';
      this.onPlayed = null;
    });
  }

  isOpen(): boolean {
    return this.modal.isOpen();
  }

  close(): void {
    this.modal.close();
  }

  /**
   * Open at a table. `opponents` are the grown souls of the room he may ask
   * (the first is picked; more than one shows a chooser). `onPlayed` hears
   * every result that reached the server's game — played or found out —
   * so the caller can refresh the room, the clock and the coin.
   */
  open(
    api: BackendAPI,
    opponents: DiceOpponent[],
    onPlayed: (r: VenueDiceResult) => void,
  ): void {
    this.api = api;
    this.opponents = opponents;
    this.picked = opponents[0]?.cid ?? null;
    this.broke.clear();
    this.onPlayed = onPlayed;
    this.last = null;
    this.limit = null;
    this.note = '';
    this.loaded = false;
    this.modal.show();
    this.render();
    void this.readPurse();
  }

  private async readPurse(): Promise<void> {
    if (!this.api) return;
    try {
      const hud = await this.api.playerHud();
      if (!this.modal.isOpen()) return;
      this.purse = hud.player.gold;
      // A default stake a thin purse cannot meet is brought down to it.
      if (this.purse > 0 && this.stake > this.purse) this.stake = this.purse;
      this.render();
    } catch {
      /* the purse stays as it was — the server's refusal is the net */
    }
  }

  private name(): string {
    return this.opponents.find((o) => o.cid === this.picked)?.name ?? 'them';
  }

  /** The most he may stake on what is known: his purse, and the other
   *  side's limit if a decline named it for THIS opponent. */
  private ceiling(): number | null {
    const mine = this.purse;
    const theirs = this.limit && this.limit.cid === this.picked ? this.limit.max : null;
    if (mine === null) return theirs;
    return theirs === null ? mine : Math.min(mine, theirs);
  }

  private render(): void {
    const name = this.name();
    // A stranger is named by a descriptor ("A local"): in a title it reads
    // mid-sentence, a name keeps its capital.
    const mid = /^(A|An|The) /.test(name) ? `${name.charAt(0).toLowerCase()}${name.slice(1)}` : name;
    const title = this.opponents.length === 1 ? `Dice with ${mid}` : 'Dice at the table';
    const cap = this.ceiling();
    const stakeOk = Number.isInteger(this.stake) && this.stake >= 1 && (cap === null || this.stake <= cap);
    const canThrow = !!this.picked && !this.busy && stakeOk;
    const who = this.opponents.length > 1
      ? `<label class="sp-field"><span class="sp-field-lbl">Against</span>` +
        `<select class="sp-select dp-who">${this.opponents
          .map((o) => `<option value="${esc(o.cid)}" ${o.cid === this.picked ? 'selected' : ''}>${esc(o.name)}${
            this.broke.has(o.cid) ? ' — nothing to stake' : ''}</option>`)
          .join('')}</select></label>`
      : '';
    const purseHtml = this.purse === null ? '' : `${ico('purse')}<span>${esc(fmtLSD(this.purse))}</span>`;
    const capLine = this.limit && this.limit.cid === this.picked && this.limit.max > 0
      ? `${esc(name)} can stake at most ${esc(fmtLSD(this.limit.max))}.`
      : '';
    this.frame.setAttribute('aria-label', title);
    this.frame.innerHTML =
      `<span class="fo-corner fo-corner-l" aria-hidden="true">${iconSvg('flourish')}</span>` +
      `<span class="fo-corner fo-corner-r" aria-hidden="true">${iconSvg('flourish')}</span>` +
      '<button class="lw-close sp-close dp-leave" type="button" title="Close (Esc)" aria-label="Close">✕</button>' +
      `<header class="sp-head"><div class="fo-kicker">${esc(title)}</div>` +
      `<div class="fo-div">${ico('lozenge')}</div>` +
      '<div class="fo-sub">Three throws of two dice each; the higher sum takes the stake.</div></header>' +
      `<div class="sp-body">${who}` +
      `<label class="sp-field"><span class="sp-field-lbl">Stake</span>` +
      `<input class="sp-input sp-input-sm dp-stake" type="number" min="1" step="1" value="${Number.isFinite(this.stake) ? this.stake : ''}"${this.busy ? ' disabled' : ''} />` +
      '<span class="sp-muted">pence</span>' +
      `<span class="sp-price dp-stake-text">${Number.isInteger(this.stake) && this.stake >= 1 ? esc(fmtLSD(this.stake)) : ''}</span></label>` +
      `${capLine ? `<p class="sp-intro dp-cap">${capLine}</p>` : ''}` +
      `<label class="sp-check"><input class="dp-load" type="checkbox"${this.loaded ? ' checked' : ''}${this.busy ? ' disabled' : ''} />` +
      '<span><b>Load the dice.</b> <span class="sp-muted">Each of your dice rolls a pip higher. If anyone sees you cheat it is theft: the stake is forfeit and you will answer for it at once.</span></span></label>' +
      `${this.resultHtml()}</div>` +
      `<footer class="sp-foot"><span class="sp-purse">${purseHtml}</span>` +
      `<span class="sp-note dp-note" aria-live="polite">${esc(this.note)}</span>` +
      `<span class="sp-acts"><button type="button" class="fo-btn dp-leave">Leave</button>` +
      `<button type="button" class="fo-btn fo-btn-gold dp-throw"${canThrow ? '' : ' disabled'}>${
        this.last?.ok && !this.last.noticed ? 'Throw again' : 'Throw'}</button></span></footer>`;
    const stake = this.frame.querySelector('.dp-stake') as HTMLInputElement | null;
    stake?.addEventListener('input', () => {
      // No re-render while typing (it would drop the caret): the stake's
      // reading and the Throw button follow by hand.
      this.stake = stake.value === '' ? NaN : Number(stake.value);
      const c = this.ceiling();
      const ok = Number.isInteger(this.stake) && this.stake >= 1 && (c === null || this.stake <= c);
      (this.frame.querySelector('.dp-stake-text') as HTMLElement).textContent =
        Number.isInteger(this.stake) && this.stake >= 1 ? fmtLSD(this.stake) : '';
      (this.frame.querySelector('.dp-throw') as HTMLButtonElement).disabled = !(this.picked && !this.busy && ok);
    });
    // The game's keys are not the box's: Enter throws, nothing else leaks.
    stake?.addEventListener('keydown', (e) => {
      e.stopPropagation();
      if (e.key === 'Enter') void this.play();
    });
    this.frame.querySelector('.dp-load')?.addEventListener('change', (e) => {
      this.loaded = (e.target as HTMLInputElement).checked;
    });
    this.frame.querySelector('.dp-who')?.addEventListener('change', (e) => {
      this.picked = (e.target as HTMLSelectElement).value;
      this.last = null;
      this.note = '';
      this.render();
    });
    this.frame.querySelectorAll('.dp-leave').forEach((b) => b.addEventListener('click', () => this.close()));
    this.frame.querySelector('.dp-throw')?.addEventListener('click', () => void this.play());
  }

  /** The three throws, the totals, the winner and the coin — or the line a
   *  refusal gave. Nothing before the first game. */
  private resultHtml(): string {
    const r = this.last;
    if (!r || !r.ok) return '';
    if (r.noticed) {
      return `<div class="sp-inspect bad">${ico('warn')}<span>${esc(r.narration ?? 'The loaded dice were found out.')}</span></div>`;
    }
    const you = r.throws_you ?? [];
    const them = r.throws_them ?? [];
    const rows = Math.max(you.length, them.length);
    const sum = (t: number[] | undefined): number => (t ?? []).reduce((a, b) => a + b, 0);
    const win = r.winner;
    const cell = (t: number[] | undefined): string =>
      t ? `<span>${t.map(dieFace).join('')}<b> ${sum(t)}</b></span>` : '';
    const throwRows = Array.from({ length: rows }, (_, i) =>
      `<tr><td class="sp-muted">${i >= 3 ? 'Tie-break' : `Throw ${i + 1}`}</td>` +
      `<td>${cell(you[i])}</td><td>${cell(them[i])}</td></tr>`).join('');
    const outcome = win === 'you'
      ? `You take ${fmtLSD(r.moved ?? 0)}.`
      : win === 'them'
        ? `${this.name()} takes ${fmtLSD(r.moved ?? 0)}.`
        : 'Level — no coin changes hands.';
    return `<div class="sp-dice-box dp-result"><table class="sp-dice-tbl">` +
      `<tr><th></th><th>You</th><th>${esc(this.name())}</th></tr>${throwRows}` +
      `<tr class="sp-dice-tot"><td class="sp-muted">Total</td>` +
      `<td${win === 'you' ? ' class="sp-dice-lit"' : ''}>${r.total_you ?? sum(you.flat())}</td>` +
      `<td${win === 'them' ? ' class="sp-dice-lit"' : ''}>${r.total_them ?? sum(them.flat())}</td></tr></table>` +
      `${r.rethrow ? '<div class="sp-when">Level after three throws — one more each.</div>' : ''}` +
      `${r.loaded ? '<div class="sp-when">Your dice were loaded; no one saw.</div>' : ''}` +
      `<div class="sp-dice-out dp-outcome${win === 'them' ? ' bad' : ''}">${esc(outcome)}</div></div>`;
  }

  private async play(): Promise<void> {
    const api = this.api;
    if (this.busy || !api || !this.picked) return;
    if (!Number.isInteger(this.stake) || this.stake < 1) return;
    const cid = this.picked;
    const note = this.frame.querySelector('.dp-note') as HTMLElement | null;
    this.busy = true;
    if (note) note.textContent = 'The dice rattle…';
    (this.frame.querySelector('.dp-throw') as HTMLButtonElement | null)?.setAttribute('disabled', '');
    let r: VenueDiceResult;
    try {
      r = await api.venueDice(cid, this.stake, this.loaded);
    } catch {
      this.busy = false;
      if (this.picked === cid && this.modal.isOpen()) {
        this.note = 'The table is in an uproar; try again.';
        this.render();
      }
      return;
    }
    this.busy = false;
    if (!this.modal.isOpen()) return;
    this.last = r;
    this.note = '';
    if (!r.ok) {
      // A decline names the other side's limit; any refusal says why.
      this.note = r.reason ?? 'They will not throw.';
      if (r.declined && typeof r.max_stake === 'number') {
        this.limit = { cid, max: r.max_stake };
        if (r.max_stake >= 1 && this.stake > r.max_stake) this.stake = r.max_stake;
        // An empty purse will never stake: ask the next at the table.
        if (r.max_stake < 1) {
          this.broke.add(cid);
          const next = this.opponents.find((o) => !this.broke.has(o.cid));
          if (next) {
            this.picked = next.cid;
            this.limit = null;
          }
        }
      } else if (typeof r.max_stake === 'number' && this.purse !== null && r.max_stake < this.purse) {
        // His own purse is the short one (it moved since the last read).
        this.purse = r.max_stake;
        if (r.max_stake >= 1 && this.stake > r.max_stake) this.stake = r.max_stake;
      }
      this.render();
      return;
    }
    // The caller refreshes the room, the clock and the coin; a found-out
    // cheat is handed on to the confrontation (which closes this table).
    const done = this.onPlayed;
    done?.(r);
    if (r.noticed) {
      this.close();
      return;
    }
    this.render();
    void this.readPurse();
  }
}

/** One die as a small ivory block with its pips, drawn in CSS so no font
 *  has to carry the dice glyphs. */
const PIPS: Record<number, number[]> = {
  1: [4], 2: [0, 8], 3: [0, 4, 8], 4: [0, 2, 6, 8], 5: [0, 2, 4, 6, 8], 6: [0, 2, 3, 5, 6, 8],
};
function dieFace(n: number): string {
  const on = PIPS[n] ?? [];
  const cells = Array.from({ length: 9 }, (_, i) => `<i${on.includes(i) ? ' class="on"' : ''}></i>`).join('');
  return `<span class="sp-die" title="${n}">${cells}</span>`;
}
