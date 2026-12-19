import type { TourneyEntrant, TourneyFolioData, TourneyMatch, TourneyState } from '../net/BackendAPI';
import { fmtLSD } from '../core/money';
import { FolioWindow, cap, dateText, esc, faceSlot, sentence } from './folioWindow';
import { openAnswerByLetter } from './orderByLetter';

const STYLE_ID = 'tf-folio-style';
const PHASE_LABEL: Record<string, string> = {
  opening_pavilion: 'Opening Pavilions', archery: 'Archery Butts', joust_rounds: 'The Joust',
  melee: 'Grand Melee', crowning: 'The Crowning', aftermath: 'Aftermath', done: 'Concluded',
};
const TIER_LABEL: Record<string, string> = { local: 'Local Lists', grand: 'Grand Tournament', royal: 'Royal Tournament' };

function ensureFolioStyle(): void {
  if (document.getElementById(STYLE_ID)) return;
  const s = document.createElement('style');
  s.id = STYLE_ID;
  s.textContent =
    '.tf-panel .fo-frame{max-width:min(1140px,calc(94 * var(--vw)));max-height:min(760px,calc(88 * var(--vh)));}' +
    '.tf-strip{display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:8px 10px;margin-bottom:10px;background:var(--fo-well);border:1px solid var(--fo-line);border-radius:3px;}' +
    '.tf-meta{display:flex;flex-wrap:wrap;gap:12px;font-size:13px;color:var(--fo-muted);margin-bottom:8px;}' +
    '.tf-meta b{color:var(--fo-ink);font-weight:600;}' +
    '.tf-card{background:var(--fo-tile);border:1px solid var(--fo-line);border-radius:3px;padding:8px 10px;margin-bottom:8px;}' +
    '.tf-row{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:5px 0;border-bottom:1px solid var(--fo-rule);}' +
    '.tf-row:last-child{border-bottom:none;}' +
    '.tf-who{display:flex;align-items:center;gap:8px;min-width:0;}' +
    '.tf-who-t{display:flex;flex-direction:column;min-width:0;}' +
    '.tf-name{font-weight:600;color:var(--fo-ink);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}' +
    '.tf-sub{font-size:12px;color:var(--fo-muted);}' +
    '.tf-tag{display:inline-block;padding:1px 6px;border-radius:2px;font-size:11px;border:1px solid var(--fo-gilt-in);color:var(--fo-gold);background:var(--fo-band);}' +
    '.tf-tag.bad{border-color:var(--fo-rubric);color:var(--fo-rubric);}' +
    '.tf-tag.rose{border-color:var(--fo-rose-in);color:var(--fo-rose);background:var(--fo-rose-band);}' +
    '.tf-rounds{display:flex;flex-direction:column;gap:8px;}' +
    '.tf-match{display:flex;align-items:center;justify-content:space-between;gap:6px;padding:5px 8px;background:var(--fo-band);border:1px solid var(--fo-rule);border-radius:2px;font-size:13px;}' +
    '.tf-win{color:var(--fo-gold-hi);font-weight:600;}' +
    '.tf-form{display:grid;grid-template-columns:1fr 1fr;gap:6px;margin-top:6px;}' +
    '.tf-form select,.tf-form input{background:var(--fo-input);color:var(--fo-ink);border:1px solid var(--fo-edge);border-radius:2px;padding:4px 6px;font:inherit;font-size:12px;}' +
    '.tf-form-row{grid-column:1 / -1;display:flex;gap:6px;align-items:center;justify-content:space-between;}';
  document.head.appendChild(s);
}

function groupBracket(raw: TourneyMatch[][] | TourneyMatch[] | undefined): TourneyMatch[][] {
  if (!raw || !raw.length) return [];
  if (Array.isArray(raw[0])) return raw as TourneyMatch[][];
  const byRound = new Map<number, TourneyMatch[]>();
  for (const m of raw as TourneyMatch[]) {
    const r = typeof m.round === 'number' && m.round > 0 ? m.round : 1;
    const list = byRound.get(r) ?? [];
    list.push(m);
    byRound.set(r, list);
  }
  return [...byRound.entries()].sort((a, b) => a[0] - b[0]).map(([, list]) => list);
}

/**
 * Dedicated `#ui`-mounted Tournament Folio (`FolioWindow`):
 * shows title, host, tier, phase, prize purse, entrants with `faceSlot` portraits,
 * live joust bracket, archery/melee status, favours worn, active wagers, and
 * Enter Lists / Step into the Lists / Mingle in Camp / Bestow Favour / Place Wager actions.
 */
export class TournamentFolio extends FolioWindow {
  onStepIntoLists: (() => void) | null = null;
  private state: TourneyState | null = null;
  private folio: TourneyFolioData | null = null;
  private loading = false;
  private loadFailed = false;
  private mingling = false;
  private wagerOpp = '';
  private wagerPick = '';
  private wagerStake = 24;

  constructor(parent: HTMLElement) {
    ensureFolioStyle();
    super(parent, { cls: 'tf-panel', prefix: 'tf', label: 'The Tournament', kicker: 'The Lists' });
    const reload = () => { if (this.isOpen()) void this.load(); };
    window.addEventListener('sovereign:tick', reload);
    window.addEventListener('sovereign:warfield', reload);
    window.addEventListener('sovereign:gathering', reload);
    window.addEventListener('sovereign:fight-view', ((e: CustomEvent<{ ended?: boolean } | null>) => {
      if (e.detail?.ended && this.isOpen()) void this.load();
    }) as EventListener);
  }

  toggle(): void {
    if (this.isOpen()) this.close();
    else this.open();
  }

  open(_tourneyId?: string): void {
    if (!this.api) return;
    this.show();
    const mine = ++this.seq;
    this.loading = !this.folio;
    this.loadFailed = false;
    this.paint();
    void this.load(mine);
  }

  applyState(st: TourneyState | null): void {
    this.state = st;
    if (st?.folio) this.folio = st.folio;
    if (this.isOpen()) this.paint();
  }

  private async load(mine = this.seq): Promise<void> {
    if (!this.api) return;
    try {
      const st = await this.api.tourneyState();
      if (mine !== this.seq) return;
      this.state = st;
      this.folio = st?.folio ?? null;
      this.loading = false;
      this.loadFailed = false;
    } catch {
      if (mine !== this.seq) return;
      this.loading = false;
      this.loadFailed = !this.folio;
    }
    this.paint();
  }

  private paint(): void {
    const f = this.folio;
    if (this.loading && !f) {
      this.setSub('The heralds are calling the roll of the lists…');
      this.paintPage('left', '<div class="lw-quiet">Reading the tournament roll…</div>');
      this.paintPage('right', '');
      return;
    }
    if (!f) {
      this.setSub(this.loadFailed ? 'The lists could not be reached.' : 'No tournament stands open today.');
      this.paintPage('left', `<div class="lw-quiet">${esc(this.loadFailed ? 'Could not read the tournament roll just now.' : 'No tournament is presently arrayed. Proclaim one from Economy › Household or ride to a proclaimed lists.')}</div>`);
      this.paintPage('right', '');
      return;
    }
    const phaseTxt = PHASE_LABEL[f.phase] ?? cap((f.phase || 'open').replace(/_/g, ' '));
    const tierTxt = TIER_LABEL[f.tier] ?? cap(f.tier || 'local');
    const when = f.day_ord ? ` · ${dateText(f.day_ord)}` : '';
    this.setSub(`${f.title || tierTxt}${f.host_name ? ` — hosted by ${f.host_name}` : ''}${when}`);
    this.paintPage('left', this.leftHtml(f, tierTxt, phaseTxt));
    this.paintPage('right', this.rightHtml(f));
  }

  private leftHtml(f: TourneyFolioData, tierTxt: string, phaseTxt: string): string {
    const entrants = f.entrants ?? [];
    const closed = f.phase === 'done' || f.phase === 'aftermath' || f.phase === 'cancelled';
    const captive = !!f.captive;
    let html = `<div class="tf-meta"><span>Tier: <b>${esc(tierTxt)}</b></span><span>Phase: <b>${esc(phaseTxt)}</b></span>` +
      `<span>Prize purse: <b>${esc(fmtLSD(f.prize_d ?? 0))}</b></span>${f.host_name ? `<span>Host: <b>${esc(f.host_name)}</b></span>` : ''}</div>`;

    // Action bar: Enter Lists, Step into Lists / Mingle toggle, Invite RSVP
    html += '<div class="tf-strip">';
    if (f.invite_pending && !closed && !captive) {
      html += `<button type="button" class="tp-chip ew-gold" data-act="rsvp" data-accept="1" ${this.busy ? 'disabled' : ''}>Accept Invitation</button>` +
        `<button type="button" class="tp-chip" data-act="rsvp" data-accept="0" ${this.busy ? 'disabled' : ''}>Decline</button>`;
    }
    if (f.can_enter && !f.entered && !closed) {
      html += `<button type="button" class="tp-chip ew-gold" data-act="enter-lists" ${this.busy || captive ? 'disabled' : ''}>Enter Lists</button>`;
    } else if (f.entered) {
      html += '<span class="tf-tag">Entered in the Lists</span>';
    }
    if (!closed && !captive) {
      html += `<button type="button" class="tp-chip ew-gold" data-act="step-lists" ${this.busy ? 'disabled' : ''}>Step into the Lists</button>` +
        `<button type="button" class="tp-chip" data-act="mingle-camp" ${this.busy ? 'disabled' : ''}>${this.mingling ? 'Mingling in Camp' : 'Mingle in Camp'}</button>`;
    }
    if (captive) html += '<span class="tf-tag bad">Held captive — cannot take the lists</span>';
    html += '</div>' + this.noteHtml('top');

    // Entrants with portraits + Bestow Favour
    html += this.head('swords', 'Contenders & Knights', String(entrants.length));
    if (!entrants.length) {
      html += '<div class="lw-quiet">No contenders have yet nailed their shields to the pavilions.</div>';
    } else {
      html += '<div class="tf-card">';
      for (const e of entrants) html += this.entrantRow(e, closed || captive);
      html += '</div>';
    }
    html += this.noteHtml('favour');

    // Favours worn (accept both array and legacy dict map defensively)
    const rawFavs = f.favours as unknown;
    const favs = Array.isArray(rawFavs)
      ? rawFavs as NonNullable<TourneyFolioData['favours']>
      : (rawFavs && typeof rawFavs === 'object'
        ? Object.entries(rawFavs as Record<string, { giver_cid?: string; giver_name?: string; contender_name?: string }>).map(([cid, v]) => ({
            contender_cid: cid,
            contender_name: v?.contender_name || entrants.find((e) => e.cid === cid)?.name || cid,
            giver_cid: v?.giver_cid,
            giver_name: v?.giver_name,
          }))
        : []);
    html += this.head('heart', 'Favours Worn', favs.length ? String(favs.length) : '');
    if (!favs.length) {
      html += '<div class="lw-quiet">No sleeves or tokens have been bestowed yet.</div>';
    } else {
      html += '<div class="tf-card">' + favs.map((v) =>
        `<div class="tf-row"><span><b>${esc(v.contender_name || v.contender_cid)}</b> wears the token of ${esc(v.giver_name || v.giver_cid || 'an admirer')}</span><span class="tf-tag rose">Favour</span></div>`,
      ).join('') + '</div>';
    }

    // Active wagers + Place Wager form
    const wagers = f.wagers ?? [];
    html += this.head('coffers', 'Wagers on the Tilt', wagers.length ? String(wagers.length) : '');
    if (wagers.length) {
      html += '<div class="tf-card">' + wagers.map((w) =>
        `<div class="tf-row"><span><b>${esc(w.bettor_name || 'Bettor')}</b> backs <b>${esc(w.pick_name || w.pick_cid || 'contender')}</b> vs ${esc(w.opponent_name || w.opponent_cid || 'house')}</span>` +
        `<span class="tf-tag">${esc(fmtLSD(w.stake_d))}${w.status ? ` · ${esc(w.status)}` : ''}</span></div>`,
      ).join('') + '</div>';
    } else {
      html += '<div class="lw-quiet">No wagers stand on the board.</div>';
    }
    if (!closed && !captive && entrants.length >= 2) {
      const oppPool = entrants.filter((e) => !e.eliminated);
      const list = oppPool.length >= 2 ? oppPool : entrants;
      const oppList = f.host_cid && f.host_name && !list.some((e) => e.cid === f.host_cid) ? [{ cid: f.host_cid, name: `${f.host_name} (Host)` }, ...list] : list;
      if (!this.wagerPick || !list.some((e) => e.cid === this.wagerPick)) this.wagerPick = list[0]?.cid ?? '';
      if (!this.wagerOpp || !oppList.some((e) => e.cid === this.wagerOpp)) this.wagerOpp = (oppList.find((e) => e.cid !== this.wagerPick) ?? oppList[0])?.cid ?? '';
      const optsFor = (pool: { cid: string; name: string }[], sel: string) => pool.map((e) => `<option value="${esc(e.cid)}"${e.cid === sel ? ' selected' : ''}>${esc(e.name)}</option>`).join('');
      html += '<div class="tf-card"><div class="tf-sub">Lay coin on a contender (escrowed and settled at the crowning):</div>' +
        '<div class="tf-form">' +
        `<label class="tf-sub">Back contender<select class="tf-w-pick" aria-label="Back contender">${optsFor(list, this.wagerPick)}</select></label>` +
        `<label class="tf-sub">Against<select class="tf-w-opp" aria-label="Wager opponent">${optsFor(oppList, this.wagerOpp)}</select></label>` +
        `<div class="tf-form-row"><label class="tf-sub">Stake (pence): <input class="tf-w-stake" type="number" min="1" max="24000" step="12" value="${this.wagerStake}" style="width:78px" /> <b>${esc(fmtLSD(this.wagerStake))}</b></label>` +
        `<button type="button" class="tp-chip ew-gold" data-act="place-wager" ${this.busy ? 'disabled' : ''}>Place Wager</button></div>` +
        '</div></div>';
    }
    html += this.noteHtml('wager');
    return html;
  }

  private entrantRow(e: TourneyEntrant, noAct: boolean): string {
    const badges: string[] = [];
    if (e.champion) badges.push('<span class="tf-tag">Champion</span>');
    else if (e.eliminated) badges.push('<span class="tf-tag bad">Unhorsed</span>');
    if (e.favour_from_name || e.favour_from) badges.push(`<span class="tf-tag rose">Wears ${esc(e.favour_from_name || 'favour')}</span>`);
    const meta = [e.rank ? cap(e.rank) : '', e.horse ? `Mount: ${e.horse}` : ''].filter(Boolean).join(' · ');
    const favBtn = noAct || e.eliminated ? '' :
      `<button type="button" class="tp-chip" data-act="bestow-favour" data-cid="${esc(e.cid)}" ${this.busy ? 'disabled' : ''}>Bestow Favour</button>`;
    return `<div class="tf-row"><div class="tf-who">${faceSlot(e.cid, e.name, 'sm', e.noble !== false)}` +
      `<div class="tf-who-t"><span class="tf-name">${esc(e.name)} ${badges.join(' ')}</span>` +
      `${meta ? `<span class="tf-sub">${esc(meta)}</span>` : ''}</div></div>${favBtn}</div>`;
  }

  private rightHtml(f: TourneyFolioData): string {
    const rounds = groupBracket(f.bracket);
    let html = this.head('war', 'Joust Bracket', rounds.length ? `${rounds.length} round${rounds.length === 1 ? '' : 's'}` : '');
    if (!rounds.length) {
      html += '<div class="lw-quiet">The tilt pairings are drawn once the lists open.</div>';
    } else {
      html += '<div class="tf-rounds">';
      rounds.forEach((matches, idx) => {
        const rName = idx === rounds.length - 1 && rounds.length > 1 ? 'Final Tilt' : `Round ${idx + 1}`;
        html += `<div class="tf-card"><div class="tf-sub" style="margin-bottom:5px"><b>${esc(rName)}</b></div>`;
        for (const m of matches) {
          const a = esc(m.a_name || m.a_cid || 'TBD');
          const b = esc(m.b_name || m.b_cid || 'Bye');
          const aWin = !!m.winner_cid && m.winner_cid === m.a_cid;
          const bWin = !!m.winner_cid && m.winner_cid === m.b_cid;
          const flags = [m.outrance ? '<span class="tf-tag bad">À Outrance</span>' : '', m.status ? `<span class="tf-sub">${esc(cap(m.status))}</span>` : ''].filter(Boolean).join(' ');
          html += `<div class="tf-match"><span><span class="${aWin ? 'tf-win' : ''}">${a}</span> vs <span class="${bWin ? 'tf-win' : ''}">${b}</span></span><span>${flags}</span></div>`;
          if (m.note) html += `<div class="tf-sub" style="margin:2px 0 4px 6px">${esc(m.note)}</div>`;
        }
        html += '</div>';
      });
      html += '</div>';
    }

    // Archery Butts status
    const arch = f.archery;
    html += this.head('war', 'Archery Butts', arch?.status ? cap(arch.status) : '');
    html += '<div class="tf-card">';
    if (!arch) {
      html += '<div class="tf-sub">The archery butts open before the tilt.</div>';
    } else {
      html += `<div class="tf-sub">Status: <b>${esc(cap(arch.status || 'scheduled'))}</b>${arch.winner_name ? ` · Winner: <b>${esc(arch.winner_name)}</b>` : ''}</div>`;
      for (const sc of (arch.scores ?? []).slice(0, 6)) {
        html += `<div class="tf-row"><span>${esc(sc.name)}</span><span class="tf-tag">${esc(sc.score)} pts</span></div>`;
      }
    }
    html += '</div>';

    // Grand Melee status
    const mel = f.melee;
    html += this.head('swords', 'Grand Melee', mel?.status ? cap(mel.status) : '');
    html += '<div class="tf-card">';
    if (!mel) {
      html += '<div class="tf-sub">Foot melee on blunted steel follows the jousting rounds.</div>';
    } else {
      html += `<div class="tf-sub">Status: <b>${esc(cap(mel.status || 'pending'))}</b>${mel.winner_name ? ` · Victor: <b>${esc(mel.winner_name)}</b>` : ''}</div>`;
      if (mel.active_fight && !f.captive) {
        html += `<div style="margin-top:6px"><button type="button" class="tp-chip ew-gold" data-act="step-lists" ${this.busy ? 'disabled' : ''}>Join the Melee</button></div>`;
      }
    }
    html += '</div>';
    return html;
  }

  protected override onInput(e: Event): void {
    const t = e.target as HTMLInputElement | HTMLSelectElement | null;
    if (!t) return;
    if (t.classList.contains('tf-w-pick')) this.wagerPick = t.value;
    else if (t.classList.contains('tf-w-opp')) this.wagerOpp = t.value;
    else if (t.classList.contains('tf-w-stake')) {
      this.wagerStake = Math.max(1, Math.trunc(Number(t.value) || 12));
      const preview = t.parentElement?.querySelector('b');
      if (preview) preview.textContent = fmtLSD(this.wagerStake);
    }
  }

  protected override onAct(_el: HTMLElement, d: DOMStringMap): void {
    const api = this.api, f = this.folio;
    if (!api || !f || this.busy) return;
    const act = d.act ?? '';
    if (act === 'step-lists') {
      this.mingling = false;
      this.close();
      this.onStepIntoLists?.();
      return;
    }
    if (act === 'mingle-camp') {
      this.mingling = true;
      const bid = f.building_id || this.state?.building_id;
      this.close();
      if (bid) void window.__sovereign?.goto?.('interior', { id: bid });
      else this.pushEvent('(You step back from the lists to mingle among the pavilions.)');
      return;
    }
    const run = async (key: string, call: () => Promise<{ ok: boolean; folio?: TourneyFolioData | null; narration?: string; line?: string; reason?: string }>, fallback: string) => {
      this.busy = true;
      this.paint();
      try {
        const r = await call();
        if (r.folio) this.folio = r.folio;
        const msg = r.narration || r.line || (r.ok ? fallback : sentence(r.reason || 'it could not be done'));
        this.notes.set(key, { text: msg, ok: !!r.ok });
        if (r.ok) {
          this.pushEvent(`(${msg})`);
          window.dispatchEvent(new Event('sovereign:coin'));
          window.dispatchEvent(new Event('sovereign:gathering'));
        }
      } catch {
        this.notes.set(key, { text: 'The herald could not record that just now.', ok: false });
      } finally {
        this.busy = false;
      }
      await this.load();
    };
    if (act === 'enter-lists') void run('top', () => api.tourneyEnter(f.tourney_id), 'Your name is entered upon the lists.');
    else if (act === 'rsvp') {
      const accept = d.accept === '1';
      void openAnswerByLetter({ source: 'tourney', ref_id: f.tourney_id, choice: accept ? 'accept' : 'decline' },
        () => run('top', () => api.tourneyInviteAnswer(f.tourney_id, accept), accept ? 'You accept the summons to the lists.' : 'You send your regrets.'),
        () => { this.notes.set('top', { text: 'Your reply is sealed and rides to the host.', ok: true }); void this.load(); },
        { base: api.base, line: f.title || 'Tournament invitation', label: accept ? 'Accept Invitation' : 'Decline',
          onError: (why) => { this.notes.set('top', { text: sentence(why), ok: false }); this.paint(); } });
    } else if (act === 'bestow-favour' && d.cid) {
      void run('favour', () => api.tourneyBestowFavour(d.cid!, f.tourney_id), 'Your favour is tied to their helm.');
    } else if (act === 'place-wager') {
      const pick = this.q<HTMLSelectElement>('.tf-w-pick')?.value || this.wagerPick;
      const opp = this.q<HTMLSelectElement>('.tf-w-opp')?.value || this.wagerOpp;
      const stake = Math.max(1, Math.trunc(Number(this.q<HTMLInputElement>('.tf-w-stake')?.value ?? this.wagerStake) || 12));
      this.wagerPick = pick; this.wagerOpp = opp; this.wagerStake = stake;
      if (!pick || !opp) { this.notes.set('wager', { text: 'Choose both a contender and an opponent.', ok: false }); this.paint(); return; }
      void run('wager', () => api.tourneyPlaceWager(opp, pick, stake, f.tourney_id), `Wager of ${fmtLSD(stake)} laid.`);
    }
  }
}
