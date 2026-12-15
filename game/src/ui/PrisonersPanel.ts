import type { DungeonEscape, DungeonFate, DungeonPrisoner, DungeonView, StatecraftResult } from '../net/BackendAPI';
import { openLetterGate } from '../net/officerProposals';
import { FolioWindow, cap, dateText, days, esc, faceSlot, ico, sentence } from './folioWindow';
import { pageLine, ridingWords } from './orderByLetter';

/**
 * THE PRISONERS (realm statecraft 2.4) — the gaoler's book. Opened from the
 * Military book, the Council window and the war card: ONE door for every
 * soul held at the lord's pleasure (the old ransom / set-free chips are
 * links to it now; /api/war/act's names still work server-side).
 *
 *   LEFT PAGE  — each prisoner (face, name and rank, how long held, the cell
 *                or house arrest, his worth), those who fled (and whether a
 *                search may still be made), any sentenced souls in the lord's
 *                gaol (read-only, when the server sends them), the tidings.
 *   RIGHT PAGE — the prisoner's card: held since, where kept, worth, the
 *                ransom asked, his kin; then every fate the server lists —
 *                available, or greyed with its own reason why not. Execute,
 *                sacrifice, torture, concubine and banish are two-step armed.
 *                "Put it to the council", "Go down to the cells".
 *
 * TORTURE IS NEVER SHOWN: the window carries words only — the server's one
 * sober line — and no picture, pose or scene. Every act re-reads the book,
 * as does every turn of the clock while it is open: a man who escapes while
 * his card is up is gone from it the next time time moves.
 */

type Pick = { kind: 'prisoner'; cid: string } | { kind: 'escape'; id: string } | null;
type PardonFields = { pardonable_staged?: boolean; pardon_case_id?: string; pardon_label?: string };
type PrisonerRow = DungeonPrisoner & PardonFields;
type SentencedRow = NonNullable<DungeonView['sentenced']>[number] & PardonFields;

/** she/her or he/him/his for one captive (a captive may be a woman). */
const pro = (fem?: boolean) =>
  fem ? { he: 'she', him: 'her', his: 'her', He: 'She', His: 'Her' } : { he: 'he', him: 'him', his: 'his', He: 'He', His: 'His' };

const ARMED = new Set(['execute', 'sacrifice', 'torture', 'concubine', 'banish']);

const GROUPS: { title: string; icon: string; fates: string[] }[] = [
  { title: 'Mercy and coin', icon: 'coffers', fates: ['release', 'ransom', 'recruit'] },
  { title: 'Where kept', icon: 'door', fates: ['cell', 'house_arrest'] },
  { title: 'Faith and word', icon: 'council', fates: ['conversion', 'price'] },
  { title: 'Judgement', icon: 'sceptre', fates: ['execute', 'sacrifice', 'torture', 'concubine', 'banish'] },
];

const PLACE_WORDS: Record<string, string> = {
  cell: 'In the cells',
  house: 'Under house arrest in the keep',
  seat: 'Held at your seat',
};

const CAUSE_WORDS: Record<string, string> = {
  war: 'Taken in war',
  escape: 'Taken again after an escape',
  envoy_hostage: 'Held as an envoy hostage',
  war_hostage: 'Held as a war hostage',
  hostage: 'Held as a hostage',
  kin_spying: 'Caught spying for kin',
  treason: 'Held for treason',
  tyranny: 'Held for tyranny',
  murder: 'Held for murder',
  poison: 'Held for poisoning',
  assault: 'Held for assault',
  theft: 'Held for theft',
  defied_summons: 'Defied a summons',
};

const causeText = (cause: string): string => {
  const k = (cause ?? '').trim();
  if (!k) return 'Held at your pleasure';
  return CAUSE_WORDS[k] ?? k.replace(/_/g, ' ').replace(/\b\w/g, (m) => m.toUpperCase());
};

export interface PrisonersLinks {
  dossier?: (cid: string) => void;
}

type FixtureHost = Window & {
  __prisonersFixture?: (view: DungeonView, o?: { cid?: string; esc?: string; council?: boolean }) => void;
};

export class PrisonersPanel extends FolioWindow {
  links: PrisonersLinks = {};

  private view: DungeonView | null = null;
  private viewFailed = false;
  private pick: Pick = null;
  /** The card whose "Put it to the council" / "Demand a price" pick is open. */
  private councilOpen = '';
  private priceOpen = '';
  private fixtureMode = false;

  constructor(parent: HTMLElement) {
    super(parent, { cls: 'prisoners-panel', prefix: 'pw', label: 'Prisoners', kicker: 'The Prisoners' });
    (window as FixtureHost).__prisonersFixture = (view, o) => {
      this.show();
      this.seq++;
      this.fixtureMode = true;
      this.view = view;
      this.viewFailed = false;
      this.pick = o?.esc ? { kind: 'escape', id: o.esc } : o?.cid ? { kind: 'prisoner', cid: o.cid } : null;
      this.councilOpen = o?.council && o.cid ? o.cid : '';
      this.settlePick();
      this.paint();
    };
    // The clock moved: a man may have fled, or a ransom come home.
    window.addEventListener('sovereign:tick', () => {
      if (this.isOpen() && !this.fixtureMode) void this.load();
    });
  }

  toggle(): void {
    if (this.isOpen()) this.close();
    else this.open();
  }

  open(cid?: string): void {
    if (!this.api) return;
    this.fixtureMode = false;
    const fresh = this.show();
    if (fresh) {
      this.councilOpen = '';
      this.priceOpen = '';
    }
    if (cid) this.pick = { kind: 'prisoner', cid };
    const mine = ++this.seq;
    this.paint();
    void this.load(mine);
  }

  private async load(mine = this.seq): Promise<void> {
    if (!this.api) return;
    try {
      const v = await this.api.dungeonView();
      if (mine !== this.seq) return;
      this.view = v;
      this.viewFailed = !v.ok && !v.prisoners.length;
    } catch (err) {
      console.warn('[prisoners] book unread:', err);
      if (mine !== this.seq) return;
      this.viewFailed = !this.view;
    }
    this.settlePick();
    this.paint();
  }

  /** The first prisoner when nothing is chosen; a chosen man no longer held
   *  keeps his place with a word that he is gone (see prisonerPage). */
  private settlePick(): void {
    const v = this.view;
    if (!v) return;
    if (!this.pick) {
      if (v.prisoners.length) this.pick = { kind: 'prisoner', cid: v.prisoners[0].cid };
      else if (v.escapes.length) this.pick = { kind: 'escape', id: v.escapes[v.escapes.length - 1].esc_id };
    }
  }

  private prisoner(cid: string): DungeonPrisoner | null {
    return this.view?.prisoners.find((p) => p.cid === cid) ?? null;
  }

  // -------------------------------------------------------------------------
  // Drawing
  // -------------------------------------------------------------------------

  private paint(): void {
    if (!this.isOpen()) return;
    this.paintSub();
    this.paintLeft();
    this.paintRight();
  }

  private paintSub(): void {
    const v = this.view;
    if (!v) {
      this.setSub(this.viewFailed ? 'The gaoler’s book is not to hand' : 'The gaoler brings the book…');
      return;
    }
    const n = v.prisoners.length;
    const fled = v.escapes.filter((e) => !e.home && e.found !== true).length;
    const bits = [n ? `${n} held under your roof` : 'no one held under your roof'];
    if (fled) bits.push(`${fled} fled`);
    this.setSub(bits.join(' · '));
  }

  private placeShort(p: DungeonPrisoner): string {
    if (p.place === 'cell') return 'in the cells';
    if (p.place === 'house') return 'under house arrest';
    return 'at your seat';
  }

  private paintLeft(): void {
    const v = this.view;
    if (!v) {
      this.paintPage('left', `<div class="lw-wait">${this.viewFailed ? 'The gaoler’s book is not to hand.' : 'The gaoler brings the book…'}</div>`);
      return;
    }
    let html = `<section class="lw-sec">${this.head('door', 'Held under your roof', v.prisoners.length ? String(v.prisoners.length) : '')}`;
    const c = v.capacity;
    if (c) {
      const stCls = c.status === 'packed' ? ' bad' : c.status === 'crowded' ? ' kn-band-veteran' : ' mb-ok';
      const tip = `${c.held} held across ${c.cells} cell${c.cells === 1 ? '' : 's'} (${c.effective}/${c.cap} effective slots)`;
      html +=
        `<div class="ew-act pw-acts" title="${esc(tip)}">` +
        `<span class="lw-role">Cells: <b>${c.effective}/${c.cap}</b></span>` +
        `<span class="ew-tag${stCls}">${esc(cap(c.status))}</span>` +
        (c.overflow_commoners > 0
          ? `<button type="button" class="tp-chip pw-inline" data-act="parole-overflow" title="Parole excess commoner war captives to ease crowding"${this.busy ? ' disabled' : ''}>Parole overflow (${c.overflow_commoners})</button>`
          : '') +
        '</div>';
    }
    html += this.noteHtml('parole-overflow');
    if (!v.prisoners.length) html += '<div class="lw-quiet">No one is held at your pleasure.</div>';
    for (const p of v.prisoners) {
      const on = this.pick?.kind === 'prisoner' && this.pick.cid === p.cid;
      const sub = [p.rank ? cap(p.rank) : '', `${days(p.days_held)} ${this.placeShort(p)}`].filter(Boolean).join(' · ');
      html +=
        `<button type="button" class="lw-row pw-row${on ? ' on' : ''}" data-act="pick" data-cid="${esc(p.cid)}">` +
        faceSlot(p.cid, p.name) +
        `<span class="lw-rn"><span class="lw-name">${esc(p.name)}</span><span class="lw-role">${esc(sub)}</span></span>` +
        `<span class="lw-eta pw-worth" title="Worth">${esc(p.worth_line)}</span></button>`;
    }
    html += '</section>';

    if (v.escapes.length) {
      html += `<section class="lw-sec">${this.head('travel', 'Fled')}`;
      for (const e of [...v.escapes].reverse()) {
        const on = this.pick?.kind === 'escape' && this.pick.id === e.esc_id;
        html +=
          `<button type="button" class="lw-row pw-row pw-fled${on ? ' on' : ''}" data-act="escape" data-id="${esc(e.esc_id)}">` +
          faceSlot(e.cid, e.name, 'sm') +
          `<span class="lw-rn"><span class="lw-name">${esc(e.name)}</span><span class="lw-role">${esc(this.escapeState(e))}</span></span>` +
          (e.search.available ? '<span class="lw-eta">search</span>' : '') +
          '</button>';
      }
      html += '</section>';
    }

    if (v.sentenced && v.sentenced.length) {
      html += `<section class="lw-sec">${this.head('moot', 'Sentenced, in your gaol')}`;
      for (const s of v.sentenced as SentencedRow[]) {
        const canP = !!(s.pardonable_staged && s.pardon_case_id);
        html +=
          '<div class="lw-row pw-row pw-sentenced">' +
          faceSlot(s.cid, s.name, 'sm', false) +
          `<span class="lw-rn"><span class="lw-name">${esc(s.name)}</span><span class="lw-role">${esc(
            s.line || (s.until_day ? `until ${dateText(s.until_day)}` : 'serving a sentence'),
          )}</span></span>` +
          (canP
            ? `<button type="button" class="tp-chip pw-inline" data-act="pardon" data-case-id="${esc(s.pardon_case_id!)}" data-cid="${esc(s.cid)}" title="${esc(s.pardon_label || 'Pardon the condemned')}"${this.busy ? ' disabled' : ''}>Pardon…</button>`
            : '') +
          '</div>' +
          (s.pardon_case_id ? this.noteHtml(`pardon:${s.pardon_case_id}`) : '');
      }
      html += '</section>';
    }

    const tid = [...v.tidings].reverse().slice(0, 8);
    html += `<section class="lw-sec">${this.head('scroll', 'Tidings')}`;
    if (!tid.length) html += '<div class="lw-quiet">The gaoler has nothing to report.</div>';
    else {
      html += '<ul class="cw-tidings pw-tidings">';
      for (const t of tid) {
        const e = t.esc_id ? v.escapes.find((x) => x.esc_id === t.esc_id) : null;
        html +=
          `<li><span class="pw-tday">${esc(dateText(t.day))}</span> ${esc(t.line)}` +
          (e?.search.available
            ? ` <button type="button" class="tp-chip pw-inline" data-act="search" data-id="${esc(e.esc_id)}">Search</button>`
            : '') +
          '</li>';
      }
      html += '</ul>';
    }
    html += '</section>';
    this.paintPage('left', html);
  }

  private escapeState(e: DungeonEscape): string {
    if (e.found === true) return 'found, and brought back';
    if (e.home) return 'home and free';
    if (e.found === false) return 'searched for; no trace';
    if (!e.alarmed) return 'gone; no alarm yet';
    return `fled ${dateText(e.day)}`;
  }

  private paintRight(): void {
    const v = this.view;
    if (!v) {
      this.paintPage('right', `<div class="lw-blank">${ico('door')}<div>${this.viewFailed ? 'The gaoler’s book is not to hand.' : 'The gaoler brings the book…'}</div></div>`, false);
      return;
    }
    const pk = this.pick;
    if (pk?.kind === 'escape') {
      const e = v.escapes.find((x) => x.esc_id === pk.id);
      if (e) {
        this.paintPage('right', this.escapePage(e));
        return;
      }
    }
    if (pk?.kind === 'prisoner') {
      const p = this.prisoner(pk.cid);
      this.paintPage('right', p ? this.prisonerPage(p) : this.gonePage(pk.cid));
      return;
    }
    this.paintPage(
      'right',
      `<div class="lw-blank">${ico('door')}<div>No one is held at your pleasure. Those taken in war, and those caught spying at your court, are brought here.</div></div>`,
      false,
    );
  }

  /** The chosen man is no longer in the book: fled, freed, dead or ransomed. */
  private gonePage(cid: string): string {
    const e = this.view?.escapes.find((x) => x.cid === cid);
    const note = this.notes.get(`fate:${cid}`);
    return (
      `<div class="lw-blank">${ico('door')}<div>${esc(
        e ? `${pro(e.fem).His} cell is empty: ${pro(e.fem).he} has fled.` : 'No longer held under your roof.',
      )}</div>` +
      (note ? `<div class="lw-note ${note.ok ? 'ok' : 'err'}">${esc(note.text)}</div>` : '') +
      (e ? `<button type="button" class="fo-btn" data-act="escape" data-id="${esc(e.esc_id)}">The escape</button>` : '') +
      '</div>'
    );
  }

  private prisonerPage(p: DungeonPrisoner): string {
    const since = dateText(p.since_day);
    const placeLine = PLACE_WORDS[p.place] ?? cap(p.place);
    let html =
      '<div class="lw-thead pw-thead">' +
      faceSlot(p.cid, p.name, 'lg') +
      `<div class="lw-tn"><div class="lw-tname">${esc(p.name)}</div>` +
      `<div class="lw-ttitle">${esc([p.rank ? cap(p.rank) : '', causeText(p.cause)].filter(Boolean).join(' · '))}</div></div>` +
      (this.links.dossier ? `<button type="button" class="fo-btn" data-act="dossier" data-cid="${esc(p.cid)}">${ico('known')}<span>Dossier</span></button>` : '') +
      '</div><div class="pw-leaf fw-scroll">';

    // The facts of his keeping.
    const fact = (k: string, val: string): string =>
      `<div class="rw-fig"><span class="rw-fig-k">${esc(k)}</span><span class="rw-fig-v">${esc(val)}</span></div>`;
    const roomLabel = p.place === 'house' ? (p.live_room_name || p.room_name) : p.room_name;
    let facts =
      fact('Held', `${since ? `since ${since}` : 'these'} · ${days(p.days_held)}`) +
      fact('Kept', `${placeLine}${roomLabel ? ` — ${roomLabel}` : ''}${p.place === 'house' && p.guarded ? ' (guarded)' : ''}`) +
      fact('Worth', p.worth_line);
    if (p.ransom) {
      const due = p.ransom.arrive_day ? dateText(p.ransom.arrive_day) : '';
      facts += fact('Ransom', p.ransom.state === 'riding' || p.ransom.state === 'in_transit'
        ? `asked; the demand reaches them ${due ? `by ${due}` : 'soon'}`
        : `asked; the answer is awaited${due ? ` (${due})` : ''}`);
    }
    html += `<section class="cw-sec"><div class="rw-figs">${facts}</div></section>`;

    // His kin.
    html += `<section class="cw-sec">${this.head('house', 'Kin')}`;
    html += p.kin.length
      ? `<div class="tp-chips pw-kin">${p.kin
          .map((k) => `<button type="button" class="tp-chip" data-act="dossier" data-cid="${esc(k.cid)}">${esc(k.name)}</button>`)
          .join('')}</div>`
      : `<div class="lw-quiet">No kin of ${pro(p.fem).his} is known to you.</div>`;
    html += '</section>';

    const pr = p as PrisonerRow;
    if (pr.pardonable_staged && pr.pardon_case_id) {
      html += `<section class="cw-sec">${this.head('court', 'Staged punishment')}<div class="pw-fates"><div class="pw-fate">` +
        `<button type="button" class="tp-chip" data-act="pardon" data-case-id="${esc(pr.pardon_case_id)}" data-cid="${esc(p.cid)}"${this.busy ? ' disabled' : ''}>Pardon…</button>` +
        `<span class="pw-why">${esc(pr.pardon_label || 'Pardon the condemned')}</span>${this.noteHtml(`pardon:${pr.pardon_case_id}`)}</div></div></section>`;
    } else if (this.notes.has(`pardon-cid:${p.cid}`)) {
      html += `<section class="cw-sec">${this.noteHtml(`pardon-cid:${p.cid}`)}</section>`;
    }

    // The fates.
    const fates = new Map(p.fates.map((f) => [f.fate, f] as const));
    for (const g of GROUPS) {
      const items = g.fates.map((k) => fates.get(k)).filter((f): f is DungeonFate => !!f);
      const showGuard = g.title === 'Where kept' && p.place === 'house';
      if (!items.length && !showGuard) continue;
      html += `<section class="cw-sec">${this.head(g.icon, g.title)}<div class="pw-fates">`;
      for (const f of items) html += this.fateHtml(p, f);
      if (showGuard) {
        const upk = p.guard_upkeep_d ?? 6;
        const on = !!p.guarded;
        html +=
          '<div class="pw-fate">' +
          `<button type="button" class="tp-chip${on ? ' active' : ''}" data-act="toggle-guard" data-cid="${esc(p.cid)}"${this.busy ? ' disabled' : ''}` +
          ` title="${esc(on ? 'Stand down the close guard on this captive' : 'Post a close guard to cut escape and plotting odds')}">` +
          `${esc(on ? `Dismiss guard (guarded · ${upk}d/mo)` : `Post a guard (${upk}d/mo)`)}</button>` +
          this.noteHtml(`guard:${p.cid}`) +
          '</div>';
      }
      html += '</div></section>';
    }

    // The council, and the cells / keep.
    html += `<section class="cw-sec">${this.head('council', 'Counsel and the cells')}<div class="tp-chips pw-acts">`;
    html += `<button type="button" class="tp-chip${this.councilOpen === p.cid ? ' active' : ''}" data-act="council-open" data-cid="${esc(p.cid)}">Put it to the council…</button>`;
    const isHouse = p.place === 'house';
    const destRoom = isHouse ? (p.live_room || p.room) : p.room;
    const canWalk = (p.place === 'cell' || isHouse) && !!destRoom;
    const walkLabel = isHouse
      ? (p.live_room_name ? `Visit in keep (${p.live_room_name})` : 'Visit in keep')
      : 'Go down to the cells';
    const walkTip = canWalk
      ? (isHouse ? `Walk to ${pro(p.fem).him}${p.live_room_name ? ` in ${p.live_room_name}` : ' in the keep'}` : `Walk down to ${pro(p.fem).him}`)
      : `${pro(p.fem).He} is not within your keep`;
    html += `<button type="button" class="tp-chip" data-act="cells" data-cid="${esc(p.cid)}" ${canWalk ? '' : 'disabled'} title="${esc(walkTip)}">${ico('door')}<span>${esc(walkLabel)}</span></button>`;
    html += '</div>';
    if (this.councilOpen === p.cid) {
      const open = p.fates.filter((f) => f.available && f.fate !== 'cell' && f.fate !== 'house_arrest');
      html += '<div class="pw-sub">Which fate shall the council weigh at its next sitting?</div>';
      html += open.length
        ? `<div class="tp-chips pw-council">${open
            .flatMap((f) =>
              f.fate === 'price' && f.options?.length
                ? f.options.map(
                    (o) =>
                      `<button type="button" class="tp-chip" data-act="council" data-cid="${esc(p.cid)}" data-fate="price" data-arg="${esc(o.arg)}">${esc(cap(o.label))}</button>`,
                  )
                : [`<button type="button" class="tp-chip" data-act="council" data-cid="${esc(p.cid)}" data-fate="${esc(f.fate)}">${esc(f.label)}</button>`],
            )
            .join('')}</div>`
        : '<div class="lw-quiet">No fate is open to put before them.</div>';
    }
    html += this.noteHtml(`council:${p.cid}`) + this.noteHtml(`cells:${p.cid}`) + '</section>';
    html += '</div>';
    return html;
  }

  private fateHtml(p: DungeonPrisoner, f: DungeonFate): string {
    const key = `fate:${p.cid}:${f.fate}`;
    const off = !f.available || this.busy;
    let html =
      `<div class="pw-fate${f.available ? '' : ' pw-fate-off'}">` +
      `<button type="button" class="tp-chip${ARMED.has(f.fate) ? ' pw-grave' : ''}${this.priceOpen === p.cid && f.fate === 'price' ? ' active' : ''}" data-act="fate" data-cid="${esc(p.cid)}" data-fate="${esc(f.fate)}" ${off ? 'disabled' : ''}>${esc(f.label)}</button>`;
    if (!f.available && f.why_not) html += `<span class="pw-why">${esc(sentence(f.why_not))}</span>`;
    if (f.fate === 'price' && f.available && this.priceOpen === p.cid) {
      html +=
        `<div class="tp-chips pw-price">${(f.options ?? [])
          .map(
            (o) =>
              `<button type="button" class="tp-chip" data-act="price" data-cid="${esc(p.cid)}" data-arg="${esc(o.arg)}">${esc(cap(o.label))}</button>`,
          )
          .join('')}</div>`;
    }
    html += this.noteHtml(key) + '</div>';
    return html;
  }

  private escapePage(e: DungeonEscape): string {
    let html =
      '<div class="lw-thead pw-thead">' +
      faceSlot(e.cid, e.name, 'lg') +
      `<div class="lw-tn"><div class="lw-tname">${esc(e.name)}</div>` +
      `<div class="lw-ttitle">${esc(`Fled ${dateText(e.day)}`)}</div></div></div><div class="pw-leaf fw-scroll">`;
    const x = pro(e.fem);
    const line = e.found === true
      ? `${x.He} was found, and brought back to a cell.`
      : e.home
        ? `${x.He} reached home. ${x.He} is beyond your reach now.`
        : e.found === false
          ? `The search came back with no trace of ${x.him}.`
          : e.alarmed
            ? `The alarm is raised. Where ${x.he} has gone, no one can say.`
            : `${x.His} cell was found empty; no alarm has been raised.`;
    html += `<section class="cw-sec"><p class="rw-prose">${esc(line)}</p>`;
    html +=
      '<div class="tp-chips pw-acts">' +
      `<button type="button" class="tp-chip" data-act="search" data-id="${esc(e.esc_id)}" ${e.search.available && !this.busy ? '' : 'disabled'}>Send out a search</button>` +
      '</div>' +
      (!e.search.available && e.search.why_not ? `<div class="pw-why">${esc(sentence(e.search.why_not))}</div>` : '') +
      (e.search.available ? '<div class="lw-quiet">One search may be made. Beyond your county it is a hunt in the dark.</div>' : '') +
      this.noteHtml(`search:${e.esc_id}`) +
      '</section></div>';
    return html;
  }

  // -------------------------------------------------------------------------
  // Acting
  // -------------------------------------------------------------------------

  private async run(key: string, body: { cid: string; fate: string; arg?: string | null; arg2?: string | null }, okText: string): Promise<void> {
    if (!this.api || this.busy) return;
    this.busy = true;
    this.paintRight();
    let r: StatecraftResult;
    try {
      r = await this.api.dungeonAct(body);
    } catch (err) {
      const d = (err as { detail?: string })?.detail;
      r = { ok: false, reason: typeof d === 'string' && d ? d : 'the gaoler could not be found', lines: [] };
    } finally {
      this.busy = false;
    }
    if (openLetterGate(r, () => {
      this.notes.set(key, { text: ridingWords((r as { letter_to?: { name?: string } }).letter_to?.name || '', body.fate), ok: true });
      this.paintRight();
    })) {
      this.paintRight();
      return;
    }
    const pl = pageLine(r);
    if (pl) r = { ...r, ok: true, lines: [pl] };
    this.answerNote(key, r, okText);
    // The man's own note survives his leaving the book (gonePage reads it).
    if (body.fate !== 'search' && body.fate !== 'council') {
      const n = this.notes.get(key);
      if (n) this.notes.set(`fate:${body.cid}`, n);
    }
    await this.load();
  }

  private async runPardon(caseId: string, cid: string): Promise<void> {
    if (!this.api || this.busy) return;
    this.busy = true;
    this.paint();
    let r: { ok: boolean; reason?: string; lines?: string[] } = { ok: false, reason: 'the pardon could not be granted', lines: [] };
    try {
      const res = await fetch(`${this.api.base}/api/cases/${encodeURIComponent(caseId)}/pardon`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
      });
      const data = await res.json().catch(() => null) as { ok?: boolean; detail?: unknown; line?: string } | null;
      if (res.ok && data?.ok !== false) r = { ok: true, lines: data?.line ? [data.line] : [] };
      else if (typeof data?.detail === 'string' && data.detail) r.reason = data.detail;
    } catch { /* fallback reason */ } finally {
      this.busy = false;
    }
    const key = `pardon:${caseId}`;
    this.answerNote(key, r, 'The pardon is granted.');
    const n = this.notes.get(key);
    if (n && cid) { this.notes.set(`pardon-cid:${cid}`, n); this.notes.set(`fate:${cid}`, n); }
    await this.load();
  }

  private async runParoleOverflow(): Promise<void> {
    if (!this.api || this.busy) return;
    this.busy = true;
    this.paint();
    try {
      const res = await this.api.dungeonParoleOverflow();
      if (res.ok) {
        const text = res.line || (res.released ? `Paroled ${res.released} captive${res.released === 1 ? '' : 's'}.` : 'No overflow captives to parole.');
        if (res.line) this.pushEvent(`(${res.line})`);
        this.notes.set('parole-overflow', { text, ok: true });
      } else {
        this.notes.set('parole-overflow', { text: sentence(res.why_not || res.line || 'could not parole overflow'), ok: false });
      }
    } catch {
      this.notes.set('parole-overflow', { text: 'The gaoler could not be found.', ok: false });
    } finally {
      this.busy = false;
    }
    await this.load();
  }

  private async runToggleGuard(cid: string): Promise<void> {
    if (!this.api || this.busy) return;
    this.busy = true;
    this.paintRight();
    const key = `guard:${cid}`;
    try {
      const res = await this.api.dungeonToggleGuard(cid);
      if (res.ok) {
        const text = res.line || (res.guarded ? 'A close guard is posted.' : 'The guard is dismissed.');
        if (res.line) this.pushEvent(`(${res.line})`);
        this.notes.set(key, { text, ok: true });
      } else {
        this.notes.set(key, { text: sentence(res.why_not || res.line || 'could not change the guard'), ok: false });
      }
    } catch {
      this.notes.set(key, { text: 'The gaoler could not be found.', ok: false });
    } finally {
      this.busy = false;
    }
    await this.load();
  }

  protected onAct(el: HTMLElement, d: DOMStringMap): void {
    switch (d.act) {
      case 'pick':
        if (!d.cid) return;
        this.pick = { kind: 'prisoner', cid: d.cid };
        this.paint();
        return;
      case 'escape':
        if (!d.id) return;
        this.pick = { kind: 'escape', id: d.id };
        this.paint();
        return;
      case 'dossier':
        if (d.cid) this.links.dossier?.(d.cid);
        return;
      case 'fate': {
        const cid = d.cid ?? '';
        const fate = d.fate ?? '';
        if (!cid || !fate || this.busy) return;
        if (fate === 'price') {
          this.priceOpen = this.priceOpen === cid ? '' : cid;
          this.paintRight();
          return;
        }
        if (ARMED.has(fate) && !this.armed(el, 'Again — it cannot be undone')) return;
        const label = this.prisoner(cid)?.fates.find((f) => f.fate === fate)?.label ?? 'It';
        void this.run(`fate:${cid}:${fate}`, { cid, fate }, `${label}: it is done.`);
        return;
      }
      case 'price': {
        const cid = d.cid ?? '';
        if (!cid || !d.arg) return;
        this.priceOpen = '';
        void this.run(`fate:${cid}:price`, { cid, fate: 'price', arg: d.arg }, 'The price is put to the captive.');
        return;
      }
      case 'council-open':
        if (!d.cid) return;
        this.councilOpen = this.councilOpen === d.cid ? '' : d.cid;
        this.paintRight();
        return;
      case 'council': {
        const cid = d.cid ?? '';
        if (!cid || !d.fate) return;
        this.councilOpen = '';
        void this.run(
          `council:${cid}`,
          { cid, fate: 'council', arg: d.fate, arg2: d.arg ?? null },
          'The matter is set down for the council’s next sitting.',
        );
        return;
      }
      case 'cells': {
        const p = d.cid ? this.prisoner(d.cid) : null;
        const isHouse = p?.place === 'house';
        const destRoom = p ? (isHouse ? (p.live_room || p.room) : p.room) : '';
        if (!p || !destRoom || (p.place !== 'cell' && !isHouse)) return;
        const walk = window.__sovereignEnterRoom;
        if (!walk) {
          const msg = isHouse
            ? `${p.name} is in your keep; you are not within it.`
            : 'The cells are in your keep; you are not within it.';
          this.notes.set(`cells:${p.cid}`, { text: msg, ok: false });
          this.paintRight();
          return;
        }
        // Close first, then walk: the walk resolves only on ARRIVAL, and the
        // book over the scene would hide every step of it (the dossier's
        // "Show" does the same).
        this.close();
        void walk(destRoom).then((ok) => {
          if (isHouse) {
            const where = p.live_room_name ? ` in ${p.live_room_name}` : ' in the keep';
            this.pushEvent(ok ? `(You go to visit ${p.name}${where}.)` : `(${p.name} is in your keep; you are not within it.)`);
          } else {
            this.pushEvent(ok ? '(You go down to the cells.)' : '(The cells are in your keep; you are not within it.)');
          }
        });
        return;
      }
      case 'parole-overflow': {
        if (this.busy) return;
        if (!this.armed(el, 'Again — parole overflow')) return;
        void this.runParoleOverflow();
        return;
      }
      case 'toggle-guard': {
        if (!d.cid || this.busy) return;
        void this.runToggleGuard(d.cid);
        return;
      }
      case 'search':
        if (!d.id) return;
        void this.run(`search:${d.id}`, { cid: d.id, fate: 'search' }, 'The search rides out.');
        return;
      case 'pardon': {
        const caseId = d.caseId ?? '';
        if (!caseId || this.busy) return;
        if (!this.armed(el, 'Again — confirm pardon')) return;
        void this.runPardon(caseId, d.cid ?? '');
        return;
      }
    }
  }
}
