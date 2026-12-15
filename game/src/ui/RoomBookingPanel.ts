import '../style/trade-clothes.css';
import type { BackendAPI, VenueRoomsView, VenuePartyMember } from '../net/BackendAPI';
import { esc, ico } from './folioWindow';
import { iconSvg } from './icons';
import { ModalFrame } from './ModalFrame';
import { fmtLSD } from '../core/money';

/**
 * "Take a room…" at an inn's counter (Living Inn epic; who-sleeps-where, bug
 * inbox 2026-11-12): ONE ROW PER SOUL of his party — himself first, then the
 * company standing at this house — each with the bed the house would give
 * them (servants and guards the Common Loft, his wife his own room, kin,
 * companions of rank and knights a chamber of their own: the server's
 * lodging.default_placement) and a choice to change it. The foot shows the
 * night's beds in coin; the server charges only what is NEW tonight (a member
 * already housed is not paid for twice). A chamber holds two.
 *
 * The playtest that asked for this: he took the Dove Chamber at 5d and was
 * charged 7d, because his sister had silently been given a loft bed.
 *
 * The parchment frame and chips are the trade counter's (TradePanel), so the
 * panels a taproom opens read as one house style. Calm: names, one choice
 * each, one total.
 */
export class RoomBookingPanel {
  private readonly modal: ModalFrame;
  private readonly frame: HTMLElement;
  private api: BackendAPI | null = null;
  private structureId: string | null = null;
  private title = 'A room for the night';
  private view: VenueRoomsView | null = null;
  /** cid -> room name, as the player has it set now. */
  private placement = new Map<string, string>();
  private busy = false;
  private onBooked: ((line: string, paid: number) => void) | null = null;

  constructor(parent: HTMLElement) {
    this.modal = new ModalFrame(parent, { extraClass: 'trade-panel room-booking', maxWidth: 560, escClose: true });
    this.frame = this.modal.frame;
    this.frame.classList.add('fo-frame', 'sp');
    this.frame.setAttribute('role', 'dialog');
    this.modal.onClose(() => {
      this.structureId = null;
      this.view = null;
      this.placement.clear();
      this.onBooked = null;
    });
  }

  isOpen(): boolean {
    return this.modal.isOpen();
  }

  close(): void {
    this.modal.close();
  }

  open(
    api: BackendAPI,
    structureId: string,
    title: string | null,
    onBooked: (line: string, paid: number) => void,
  ): void {
    this.api = api;
    this.structureId = structureId;
    this.title = title ? `A room at ${title}` : 'A room for the night';
    this.onBooked = onBooked;
    this.placement.clear();
    this.modal.show();
    this.paint('Lodging', '<div class="lw-wait">The keeper reaches for the key board…</div>', '', '', '');
    void this.refresh();
  }

  private paint(sub: string, body: string, purseHtml: string, note: string, actsHtml: string, noteBad = false): void {
    this.frame.setAttribute('aria-label', this.title);
    this.frame.innerHTML =
      `<span class="fo-corner fo-corner-l" aria-hidden="true">${iconSvg('flourish')}</span>` +
      `<span class="fo-corner fo-corner-r" aria-hidden="true">${iconSvg('flourish')}</span>` +
      '<button class="lw-close sp-close rb-close" type="button" title="Close (Esc)" aria-label="Close">✕</button>' +
      `<header class="sp-head"><div class="fo-kicker">${esc(this.title)}</div>` +
      `<div class="fo-div">${ico('lozenge')}</div>` +
      `<div class="fo-sub">${esc(sub)}</div></header>` +
      `<div class="sp-body">${body}</div>` +
      `<footer class="sp-foot"><span class="sp-purse">${purseHtml}</span>` +
      `<span class="sp-note rb-note${noteBad ? ' bad' : ''}" aria-live="polite">${esc(note)}</span>` +
      `<span class="sp-acts">${actsHtml}</span></footer>`;
    this.frame.querySelector('.rb-close')?.addEventListener('click', () => this.close());
  }

  private async refresh(): Promise<void> {
    if (!this.api || !this.structureId) return;
    const sid = this.structureId;
    let v: VenueRoomsView;
    try {
      v = await this.api.venueRooms(sid);
    } catch {
      if (this.structureId !== sid) return;
      this.paint('Lodging', `<div class="lw-blank">${ico('door')}<div>The keeper has no rooms to offer.</div></div>`, '', '', '');
      return;
    }
    if (this.structureId !== sid) return;
    this.view = v;
    // Each soul starts on the bed they hold tonight, else the house's default.
    this.placement.clear();
    for (const p of this.party()) this.placement.set(p.cid, p.placed);
    this.render();
  }

  /** The party the counter lodges: himself first. An old server sends none —
   *  then he alone, offered every room (the pre-11-12 picker). */
  private party(): VenuePartyMember[] {
    const v = this.view;
    if (!v) return [];
    if (v.party?.length) return v.party;
    const cheapest = [...v.rooms].filter((r) => r.free && !r.mine).sort((a, b) => a.price - b.price)[0];
    return [{
      cid: '_you', name: 'You', kind: 'you',
      placed: v.rooms.find((r) => r.mine)?.name ?? cheapest?.name ?? '',
      housed: v.rooms.some((r) => r.mine), default: cheapest?.name ?? '',
      options: v.rooms.map((r) => ({ room: r.name, kind: r.kind, price: r.price, price_s: r.price_s,
                                     per: r.kind === 'loft' ? 'head' : 'room', free: r.free, heads: 0 })),
    }];
  }

  /** Who sleeps in each room as the player has it set. */
  private byRoom(): Map<string, string[]> {
    const out = new Map<string, string[]>();
    for (const [cid, room] of this.placement) {
      if (!room) continue;
      const list = out.get(room) ?? [];
      list.push(cid);
      out.set(room, list);
    }
    return out;
  }

  /** The night's beds in pence as set (a chamber by the room, the loft by the head). */
  private total(): number {
    const party = this.party();
    let sum = 0;
    for (const [room, cids] of this.byRoom()) {
      const opt = party.flatMap((p) => p.options).find((o) => o.room === room);
      if (!opt) continue;
      sum += opt.per === 'head' ? opt.price * cids.length : opt.price;
    }
    return sum;
  }

  private render(): void {
    const v = this.view;
    if (!v) return;
    const party = this.party();
    const rooms = this.byRoom();
    const KIND: Record<string, string> = {
      you: 'you', spouse: 'your spouse', lover: 'your lover', kin: 'kin', knight: 'a knight',
      noble: 'of rank', guard: 'a guard', servant: 'a servant',
    };
    const over = [...rooms].filter(([room, cids]) => {
      const opt = party.flatMap((p) => p.options).find((o) => o.room === room);
      return opt && opt.kind !== 'loft' && cids.length > 2;
    });
    const rows = party.length
      ? '<div class="sp-list">' + party.map((p) => {
          const cur = this.placement.get(p.cid) ?? '';
          const opts = p.options.map((o) => {
            const with_ = (rooms.get(o.room) ?? []).filter((c) => c !== p.cid).length;
            const note = !o.free ? ' — taken'
              : o.per === 'head' ? ` — ${o.price_s} a head`
              : ` — ${o.price_s}${with_ ? ', shared' : ''}`;
            return `<option value="${esc(o.room)}" ${o.room === cur ? 'selected' : ''} ${o.free ? '' : 'disabled'}>${
              esc(o.room)}${esc(note)}</option>`;
          }).join('');
          return `<div class="sp-row sp-order rb-row">` +
            `<span class="sp-name sp-two"><span>${esc(p.name)}</span>` +
            `<span class="sp-when">${esc(KIND[p.kind] ?? p.kind)}${p.housed ? ', lodged' : ''}</span></span>` +
            `<select class="sp-select rb-pick" data-cid="${esc(p.cid)}">${opts}</select>` +
            '</div>';
        }).join('') + '</div>'
      : '<div class="lw-quiet sp-empty">The house lets no beds.</div>';
    const total = this.total();
    const anyHoused = party.some((p) => p.housed);
    const lordRoom = this.placement.get(party[0]?.cid ?? '') ?? '';
    const canBook = !!lordRoom && !over.length && total > 0;
    const foot = over.length
      ? `${over[0][0]} holds two`
      : `Tonight's beds: ${fmtLSD(total)}${anyHoused ? ' — pay only for what is new' : ''}`;
    this.paint(
      `Who sleeps where, until ${v.until}`,
      rows,
      `${ico('purse')}<span>${esc(v.purse_s)}</span>`,
      foot,
      `<button type="button" class="fo-btn rb-cancel">Cancel</button>` +
      `<button type="button" class="fo-btn fo-btn-gold rb-book"${canBook ? '' : ' disabled'}>Take them</button>`,
      over.length > 0,
    );
    this.frame.querySelectorAll('.rb-pick').forEach((el) => {
      el.addEventListener('change', () => {
        const s = el as HTMLSelectElement;
        if (this.busy) return;
        this.placement.set(s.dataset.cid ?? '', s.value);
        this.render();
      });
    });
    this.frame.querySelector('.rb-cancel')?.addEventListener('click', () => this.close());
    this.frame.querySelector('.rb-book')?.addEventListener('click', () => void this.book());
  }

  private async book(): Promise<void> {
    if (this.busy || !this.api || !this.structureId || !this.view) return;
    const sid = this.structureId;
    const party = this.party();
    const lord = party[0];
    const lordRoom = this.placement.get(lord?.cid ?? '') ?? '';
    if (!lordRoom) return;
    const placement: Record<string, string> = {};
    for (const p of party) {
      const r = this.placement.get(p.cid);
      if (r && p.cid !== '_you') placement[p.cid] = r;
    }
    const note = this.frame.querySelector('.rb-note') as HTMLElement | null;
    this.busy = true;
    try {
      const r = await this.api.venueRentRoom(sid, lordRoom, v2Placement(party, placement));
      if (this.structureId !== sid) return;
      if (!r.ok) {
        if (note) note.textContent = 'The keeper says no.';
        return;
      }
      const done = this.onBooked;
      const line = receipt(party, r.placement ?? placement, r.room?.name ?? lordRoom);
      this.close();
      done?.(line, r.paid ?? 0);
    } catch (err) {
      const d = (err as { detail?: { message?: string } | string }).detail;
      const msg = typeof d === 'string' ? d : d?.message;
      if (note) note.textContent = msg ?? 'The keeper will not take the coin.';
      // A room taken meanwhile: show the house as it now stands.
      if ((err as { status?: number }).status === 409) void this.refresh();
    } finally {
      this.busy = false;
    }
  }
}

/** The placement to send: none for the old single-guest view (no party). */
function v2Placement(party: VenuePartyMember[], placement: Record<string, string>): Record<string, string> | undefined {
  return party.some((p) => p.cid === '_you') ? undefined : placement;
}

/** "You take the Dove Chamber for the night; Nichola sleeps in the Common Loft." */
function receipt(party: VenuePartyMember[], placement: Record<string, string>, lordRoom: string): string {
  const others = party.slice(1).filter((p) => placement[p.cid]);
  const withYou = others.filter((p) => placement[p.cid] === lordRoom).map((p) => p.name);
  let line = `You take ${lordRoom} for the night`;
  if (withYou.length) line += ` with ${andList(withYou)}`;
  const apart = new Map<string, string[]>();
  for (const p of others) {
    const r = placement[p.cid];
    if (r === lordRoom) continue;
    apart.set(r, [...(apart.get(r) ?? []), p.name]);
  }
  const bits = [...apart].map(([r, names]) => `${andList(names)} ${names.length > 1 ? 'sleep' : 'sleeps'} in ${r}`);
  if (bits.length) line += `; ${bits.join('; ')}`;
  return line;
}

function andList(names: string[]): string {
  if (names.length <= 1) return names.join('');
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
}
