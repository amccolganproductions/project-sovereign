import { fmtLSD } from '../core/money';
import type { BackendAPI, MusterSoul, TravelPendingState } from '../net/BackendAPI';
import { landWhereHeld, rememberSallyYes, replannedAfoot, takeSallyYes, withSally } from './sally';
import { departScene } from '../core/tierCrossing';

/**
 * The muster panel — the lord stands at the muster and waits for his party.
 *
 * Playtest 2026-09-22: "maybe set out at once can close the panel and move my
 * character to the muster point, where I can wait for the other people. Maybe
 * a UI thing can say who we are still waiting for, and I can chat with people
 * while I wait if I want." The planner's "Set out at once" now takes him to
 * the muster (RoutePlannerPanel.goToMuster); the party gathers on the clock
 * AND the idle pulse (travel_api._gather_muster); this card says who has
 * come, who is still sent for, who is caught in a talk and who has begged
 * off — and holds the word to go.
 *
 * IT SHOWS ONLY WHAT THE LORD CAN KNOW (2026-09-23). The server reports the
 * technical state; a companion who said yes and is walking over looks exactly
 * like one still weighing the ask ("sent for") until he SEES her arrive, and
 * her answer is shown under her row only once he has heard it — said in
 * person at the muster, or carried back by her runner with a "no". The row's
 * look follows the shown state, never the technical one.
 *
 * Shown only while a trip stands planned, its hour has come, and he stands at
 * the muster (the same test the server's set-out makes). It is a corner card,
 * not a modal: no veil, no keyboard of its own (Escape stays the pause menu's),
 * buttons that never take focus (Space stays "a minute"), and nothing but its
 * own box takes the pointer — the people gathering round him stay clickable,
 * so he can talk to them while he waits. Every name arrives masked by the
 * server exactly as the planner's companion list masks them.
 *
 * It polls GET /api/travel/pending itself: on the events the HUD refreshes on,
 * and — while a plan stands — whenever the clock moves (a parley turn, a
 * minute waited), because that is when souls arrive.
 */

/** What the lord can know of each technical state: its word, its tooltip and
 *  the row class that styles it. on_the_way and awaiting read the SAME. */
const STATE_VIEW: Record<MusterSoul['state'], { label: string; tip: string; cls: string }> = {
  arrived: { label: 'here', tip: 'Stands at the muster, ready to ride', cls: 'arrived' },
  on_the_way: { label: 'sent for', tip: 'Sent for — not here yet', cls: 'sent' },
  awaiting: { label: 'sent for', tip: 'Sent for — not here yet', cls: 'sent' },
  held: { label: 'talking', tip: 'Caught in a conversation elsewhere; they come when it ends', cls: 'held' },
  declined: { label: 'begs off', tip: 'Sent word that they will not ride', cls: 'declined' },
};

export class MusterPanel {
  private readonly el: HTMLElement;
  private readonly subEl: HTMLElement;
  private readonly countEl: HTMLElement;
  private readonly listEl: HTMLElement;
  private readonly noteEl: HTMLElement;
  private readonly goBtn: HTMLButtonElement;
  private readonly withoutBtn: HTMLButtonElement;
  private readonly standBtn: HTMLButtonElement;

  private api: BackendAPI | null = null;
  private pushEvent: (text: string) => void = () => undefined;
  private state: TravelPendingState | null = null;
  private pollTimer: number | undefined;
  private polling = false;
  private pollAgain = false;
  private busy = false;
  /** Two clicks within a breath stand the muster down (the HUD chip's rule). */
  private standArmedAt = 0;
  private standTimer: number | undefined;

  constructor(parent: HTMLElement) {
    this.el = document.createElement('div');
    this.el.className = 'muster-panel';
    this.el.style.display = 'none';
    this.el.setAttribute('role', 'status');
    this.el.innerHTML = `
      <div class="mp-head">
        <span class="mp-title">The Muster</span>
        <span class="mp-count"></span>
      </div>
      <div class="mp-sub"></div>
      <div class="mp-list"></div>
      <div class="mp-note"></div>
      <div class="mp-foot">
        <button class="mp-btn mp-go">Set out</button>
        <button class="mp-btn mp-without">Ride without them</button>
        <button class="mp-btn mp-stand">Stand down</button>
      </div>`;
    parent.appendChild(this.el);
    this.subEl = this.el.querySelector('.mp-sub') as HTMLElement;
    this.countEl = this.el.querySelector('.mp-count') as HTMLElement;
    this.listEl = this.el.querySelector('.mp-list') as HTMLElement;
    this.noteEl = this.el.querySelector('.mp-note') as HTMLElement;
    this.goBtn = this.el.querySelector('.mp-go') as HTMLButtonElement;
    this.withoutBtn = this.el.querySelector('.mp-without') as HTMLButtonElement;
    this.standBtn = this.el.querySelector('.mp-stand') as HTMLButtonElement;

    for (const b of [this.goBtn, this.withoutBtn, this.standBtn]) {
      // A mouse click must not leave the button focused: Space is "let a
      // minute pass" (HUDBar) and would press it again.
      b.addEventListener('mousedown', (e) => e.preventDefault());
    }
    this.standBtn.title = 'Disband the muster; the journey is set aside';
    this.goBtn.addEventListener('click', () => void this.setOut(false));
    this.withoutBtn.addEventListener('click', () => void this.setOut(true));
    this.standBtn.addEventListener('click', () => void this.standDown());
  }

  connect(api: BackendAPI, pushEvent: (text: string) => void): void {
    this.api = api;
    this.pushEvent = pushEvent;
    const soon = () => this.schedule(150);
    for (const ev of ['sovereign:tick', 'sovereign:moved', 'sovereign:tier', 'sovereign:pending-trip', 'sovereign:journey']) {
      window.addEventListener(ev, soon);
    }
    // Souls arrive when the clock moves — a parley turn, a minute waited, a
    // walk. Only worth a request while a plan actually stands.
    window.addEventListener('sovereign:time', () => {
      if (this.state?.pending) this.schedule(250);
    });
    // ...and, since 2026-09-23, on the idle PULSE with the clock standing
    // still: the gathering and the answers run there, and the pulse says
    // when anything the card shows has changed (BackendAPI.idlePulse).
    window.addEventListener('sovereign:muster', () => this.schedule(150));
    this.schedule(0);
  }

  get isOpen(): boolean {
    return this.el.style.display !== 'none';
  }

  private schedule(ms: number): void {
    window.clearTimeout(this.pollTimer);
    this.pollTimer = window.setTimeout(() => void this.poll(), ms);
  }

  private async poll(): Promise<void> {
    if (!this.api) return;
    if (this.polling) {
      this.pollAgain = true;
      return;
    }
    this.polling = true;
    try {
      this.render(await this.api.travelPending());
    } catch {
      /* best-effort: the next event polls again */
    } finally {
      this.polling = false;
      if (this.pollAgain) {
        this.pollAgain = false;
        this.schedule(100);
      }
    }
  }

  /** Paint a /api/travel/pending answer (public for the UI harness). */
  render(s: TravelPendingState | null): void {
    this.state = s;
    const p = s?.pending;
    const rows = s?.muster_status;
    if (!s || !p || !p.mustered || !s.at_muster || !rows) {
      this.el.style.display = 'none';
      document.body.classList.remove('muster-up');
      return;
    }
    this.el.style.display = '';
    // The card shares the left margin with the lord card; while it is up the
    // lord card folds to its ring (theme.css, Codex Margins).
    document.body.classList.add('muster-up');
    this.subEl.textContent = `${p.muster.name} · bound for ${p.to_name}`;

    // Counted as the lord sees it: everyone sent for who has not begged off.
    // (Not "everyone but the undecided" — he cannot tell a yes on her way
    // from a soul still weighing the ask until she walks up.)
    const sentFor = rows.filter((r) => r.state !== 'declined');
    const here = sentFor.filter((r) => r.state === 'arrived').length;
    const missing = sentFor.length - here;
    this.countEl.textContent = sentFor.length ? `${here} of ${sentFor.length} here` : '';

    // Companions first (the souls he chose), then the guards; the server's
    // order within each, so a row never jumps when someone arrives.
    const ordered = [...rows.filter((r) => !r.guard), ...rows.filter((r) => r.guard)];
    this.listEl.replaceChildren(
      ...(ordered.length
        ? ordered.map((r) => this.row(r))
        : [Object.assign(document.createElement('div'), {
            className: 'mp-empty',
            textContent: 'You ride alone — no one else is bidden.',
          })]),
    );

    // AN INN KEY STILL CARRIED (inn & arrival W2c, user 11-12: "if the player
    // tries to leave the inn with the key still, what should happen?"): the
    // muster says so, with Return beside each; riding off with one is a theft
    // from the house, and the keeper changes the lock.
    for (const k of s.inn_keys ?? []) {
      const el = document.createElement('div');
      el.className = 'mp-row mp-key';
      const who = k.holder_is_lord ? 'You still carry' : `${k.holder ?? 'One of your party'} still carries`;
      const txt = document.createElement('span');
      txt.className = 'mp-name';
      txt.textContent = `${who} the ${k.label.replace(/^Key/, 'key')}${k.inn ? ` (${k.inn})` : ''}`;
      el.append(txt);
      if (k.can_return) {
        const b = document.createElement('button');
        b.className = 'tp-chip';
        b.textContent = 'Return it';
        b.title = 'Leave the key with the house before you ride';
        b.addEventListener('click', () => {
          if (!this.api || this.busy) return;
          b.disabled = true;
          void this.api.returnKey(k.key_id)
            .then(async () => {
              window.dispatchEvent(new CustomEvent('sovereign:keys-changed'));
              if (this.api) this.render(await this.api.travelPending());
            })
            .catch(() => { b.disabled = false; });
        });
        el.append(b);
      }
      this.listEl.append(el);
    }

    const gathered = s.gathered === true;
    this.goBtn.disabled = this.busy || !gathered;
    this.goBtn.title = gathered
      ? missing
        ? 'Ride now — whoever has not come answers on the doorstep'
        : 'Your party stands ready — take the road'
      : `Waiting on ${missing} more`;
    this.withoutBtn.style.display = missing > 0 ? '' : 'none';
    this.withoutBtn.disabled = this.busy;
    this.withoutBtn.title = 'Ride with only those who stand here now; the rest stay behind';
    this.standBtn.disabled = this.busy;
    this.el.classList.toggle('mp-ready', gathered);
    this.noteEl.textContent = !rows.length
      ? ''
      : !gathered
        ? 'Your party is gathering — talk with whoever is here while you wait.'
        : missing
          ? 'All who said yes stand ready; the rest answer when you set out.'
          : 'Your party stands ready.';
  }

  private row(r: MusterSoul): HTMLElement {
    const view = STATE_VIEW[r.state] ?? STATE_VIEW.awaiting;
    const el = document.createElement('div');
    el.className = `mp-row mp-${view.cls}`;
    el.title = `${r.name} — ${view.tip}`;
    const dot = document.createElement('span');
    dot.className = 'mp-dot';
    const name = document.createElement('span');
    name.className = 'mp-name';
    name.textContent = r.name;
    const role = document.createElement('small');
    role.className = 'mp-role';
    role.textContent = r.role;
    const st = document.createElement('span');
    st.className = 'mp-state';
    st.textContent = view.label;
    el.append(dot, name, role, st);
    // Her own words, once he has heard them: said to his face on arrival,
    // or brought back by her runner. Never a line he could not have heard.
    if (r.line) {
      const said = document.createElement('div');
      said.className = 'mp-line';
      said.textContent = `\u201C${r.line}\u201D`;
      el.append(said);
    }
    return el;
  }

  /** The word to go — with the whole party, or with whoever stands here. */
  private async setOut(leaveMissing: boolean): Promise<void> {
    if (!this.api || this.busy) return;
    this.busy = true;
    this.render(this.state);
    try {
      const api = this.api;
      const dest = this.state?.pending;
      const r = await withSally((c) => api.travelSetOut({ leaveMissing, sallyConfirm: c }), {
        toName: dest?.to_name,
        asked: takeSallyYes(dest?.trip_id), // his yes at the planner's confirm (ASKED ONCE)
        say: (t) => this.pushEvent(`(${t})`),
        land: () => landWhereHeld(api),
      });
      if (!r || replannedAfoot(r, this.pushEvent, dest?.to)) {
        this.schedule(0);
        return;
      }
      const j = r.journey;
      this.render(null);
      departScene(r); // the talk the set-out ended, closed before the map, the server knowing (P3.8)
      if (r.left_behind_phrase) this.pushEvent(`(You ride without ${r.left_behind_phrase}.)`);
      for (const label of r.kept_keys ?? []) this.pushEvent(`(You ride off still carrying the ${label.replace(/^Key/, 'key')}.)`);
      this.pushEvent(
        `(The party rides for ${j.to_name} — ${j.party_size} soul${j.party_size === 1 ? '' : 's'}, ${j.days} day${j.days === 1 ? '' : 's'} of road.)`,
      );
      window.dispatchEvent(new CustomEvent('sovereign:pending-trip'));
      window.dispatchEvent(new CustomEvent('sovereign:journey'));
      // Frame the party, not the map's middle: the player just set out and
      // wants to see himself on the road (bug 20261109-195831, 2026-11-15).
      void window.__sovereign?.goto('overworld', { focusPlayer: true });
    } catch (err) {
      const detail = (err as { detail?: { message?: string } }).detail;
      this.pushEvent(`(${detail?.message ?? 'The party is not ready.'})`);
      this.schedule(0);
    } finally {
      this.busy = false;
      if (this.isOpen) this.render(this.state);
    }
  }

  private disarmStand(): void {
    this.standArmedAt = 0;
    window.clearTimeout(this.standTimer);
    this.standBtn.textContent = 'Stand down';
    this.standBtn.title = 'Disband the muster; the journey is set aside';
    this.standBtn.classList.remove('armed');
  }

  /** Disband the muster: the plan is set aside and the purse refunded. */
  private async standDown(): Promise<void> {
    if (!this.api || this.busy) return;
    const now = Date.now();
    if (now - this.standArmedAt >= 4000) {
      // A short word, so the row never reflows: a second click must land on
      // this same button, not on whatever a wrap slid under the cursor.
      this.standArmedAt = now;
      this.standBtn.textContent = 'Disband?';
      this.standBtn.title = 'Click again to stand the muster down';
      this.standBtn.classList.add('armed');
      window.clearTimeout(this.standTimer);
      this.standTimer = window.setTimeout(() => this.disarmStand(), 4000);
      return;
    }
    this.disarmStand();
    this.busy = true;
    try {
      const r = await this.api.travelPendingCancel();
      rememberSallyYes(null); // the plan is gone: its yes goes with it (ASKED ONCE)
      this.render(null);
      this.pushEvent(
        r.refunded > 0
          ? `(The muster stands down — ${fmtLSD(r.refunded)} back in the purse.)`
          : '(The muster stands down; the road goes unridden.)',
      );
      window.dispatchEvent(new CustomEvent('sovereign:pending-trip'));
    } catch {
      this.schedule(0); // already gone
    } finally {
      this.busy = false;
    }
  }
}
