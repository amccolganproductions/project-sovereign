import type {
  BackendAPI,
  FightFighter,
  FightLine,
  FightMove,
  FightOutcome,
  FightResult,
  FightState,
} from '../net/BackendAPI';
import { iconSvg } from './icons';
import { zFloat, type ZHandle } from './zorder';

/**
 * THE FIGHT STRIP (Epic B) — the few exchanges of a fight, and the player's
 * five choices in each.
 *
 * A fight is interactive whenever the lord is in it (db/fight.py stores it in
 * GameState.fight_state, one exchange per move), so it needs a surface that
 * outlives any menu: this strip. It shows both sides — each fighter and the
 * state of him as the lord can SEE it (unhurt, bruised, down, held, fled…) —
 * which exchange it is, the last exchange's lines (the server's FIXED
 * narration from the dice), and the move chips: Strike, Guard, Taunt,
 * Restrain (Struggle while he is held), Flee, Yield — and Spare / Finish when
 * a foe yields to him.
 *
 * ONE VOICED LINE (B8, user 2026-10-29: "sad not to be able to say anything
 * in a brawl"): a Taunt is answered by the taunted foe, model-written on the
 * server (`say` on the taunt's line). Nothing else here is ever a voice, and
 * a silent model leaves no line at all — never a stock one.
 *
 * ONE TRUTH, CONVERGED ON. Every fight response is applied here (`apply`),
 * and the HUD's `fight` field (`sovereign:fight`, on every HUD refresh)
 * restores the strip after a reload — or closes it when the fight has gone
 * server-side (he walked out: a flight). A failed move re-reads the state. So
 * no state of the client can hold the player in a fight the server has ended:
 * the strip cannot soft-lock.
 *
 * The 3D staging lives with the room (InteriorTier): the strip announces each
 * exchange on `sovereign:fight-view` and the room plays it on the bodies.
 *
 * Mounted in #ui, so the UI scale's zoom reaches it for free (the scaling
 * law); sized in px and var(--vw).
 */

/** The 3D side's feed: what to stage, and the state the bodies should hold. */
export interface FightView {
  state: FightState | null;
  lines: FightLine[];
  ended: boolean;
}

const KIND_TITLE: Record<string, string> = {
  brawl: 'A brawl',
  steel: 'Steel drawn',
  duel_first_blood: 'A duel to first blood',
  duel_yield: 'A duel to the yield',
  duel_death: 'A duel to the death',
  trial: 'Trial by combat',
};

/** Wound severity in the server's own fixed words (db/conditions sev_name). */
const WOUND_WORD = ['unhurt', 'bruised', 'lightly wounded', 'badly wounded', 'gravely wounded'];

/** A server refusal, in the lord's own margin voice. Unknown reasons are shown
 *  as they come — never swallowed. */
const REFUSAL: Record<string, string> = {
  'target is not in this room': 'They are not here.',
  'already in a fight': 'You are already fighting.',
  'you carry no weapon': 'You carry no blade to draw.',
  'succession is pending': 'Not now.',
  'cannot fight a child under twelve': 'Not a child.',
  'target is already out or restrained': 'They are past fighting.',
  'target is dead': 'They are dead.',
  'no active fight': 'The fight is over.',
  'no foe has yielded': 'No one has yielded.',
  'invalid target': 'Not them.',
};

export function fightRefusal(reason: string | undefined | null): string {
  const r = (reason ?? '').trim();
  if (!r) return '(Nothing comes of it.)';
  const said = REFUSAL[r] ?? `${r.charAt(0).toUpperCase()}${r.slice(1)}.`;
  return `(${said.replace(/\.\.$/, '.')})`;
}

const MOVE_CHIP: Record<FightMove, { label: string; icon: string; title: string }> = {
  strike: { label: 'Strike', icon: 'violence', title: 'Strike at your foe' },
  guard: { label: 'Guard', icon: 'halt', title: 'Keep your guard up this exchange' },
  taunt: {
    label: 'Taunt',
    icon: 'voice',
    title: 'Goad them — a hot temper may come at you headlong, and open. You strike no blow and keep no guard this exchange',
  },
  restrain: { label: 'Restrain', icon: 'overpower', title: 'Lay hold of them' },
  shout: {
    label: 'Shout for help',
    icon: 'voice',
    title: 'Cry out for aid — sound carries to adjacent rooms and streets, even through barred doors. You strike no blow and keep no guard this exchange',
  },
  flee: { label: 'Flee', icon: 'back', title: 'Break away and run — a foe may strike as you go' },
  yield: { label: 'Yield', icon: 'kneel', title: 'Give it up, and trust to their mercy' },
  spare: { label: 'Spare', icon: 'hand', title: 'Let the one who yielded go' },
  finish: { label: 'Finish', icon: 'violence', title: 'Strike the one who yielded' },
  feed: { label: 'Feed', icon: 'drink', title: 'Sink your teeth into a helpless foe' },
};

/** End the fade this long after the outcome line shows. */
const OUTCOME_MS = 5200;
const OUTCOME_DEATH_MS = 2600;
const FADE_MS = 700;

export class FightStrip {
  private readonly root: HTMLElement;
  private readonly kicker: HTMLElement;
  private readonly exch: HTMLElement;
  private readonly sides: HTMLElement;
  private readonly batterEl: HTMLElement;
  private readonly linesEl: HTMLElement;
  private readonly chips: HTMLElement;
  private readonly outcomeEl: HTMLElement;
  private readonly z: ZHandle;
  private api: BackendAPI | null = null;
  private push: (text: string) => void = () => undefined;
  private refreshHud: () => void = () => undefined;
  /** The room's shown name for a soul (an unmet soul by station). */
  nameOf: ((cid: string) => string | null) | null = null;
  private state: FightState | null = null;
  /** A move (or the opening request) in flight: every chip greys. */
  private busy = false;
  /** The fight has ended and its outcome is on show, fading. */
  private ending = false;
  private endTimer = 0;
  private fadeTimer = 0;
  /** The last fight that ended here: a late HUD read of it is ignored. */
  private endedId: string | null = null;
  /** The foe he has chosen to aim at (several foes only); null = the server's rule. */
  private target: string | null = null;
  /** He went up to the county / kingdom map mid-fight (a breadcrumb): the strip is put away,
   *  the fight left as the server holds it (a map view moves no one), and nothing re-opens it
   *  over the map until a tier on the ground is entered again (w3 review carbon-C05). */
  private onMap = false;

  constructor(parent: HTMLElement) {
    this.root = document.createElement('div');
    this.root.className = 'fight-strip fo-frame';
    this.root.style.display = 'none';
    this.root.setAttribute('role', 'group');
    this.root.setAttribute('aria-label', 'The fight');
    this.root.innerHTML =
      '<div class="fs-head">' +
      `<span class="fs-ico">${iconSvg('swords')}</span>` +
      '<span class="fs-kicker"></span>' +
      '<span class="fs-exch"></span>' +
      '</div>' +
      `<div class="fo-div"><span class="fo-ico">${iconSvg('lozenge')}</span></div>` +
      '<div class="fs-sides"></div>' +
      '<div class="fs-batter" style="display:none"></div>' +
      '<div class="fs-lines" aria-live="polite"></div>' +
      '<div class="fs-outcome"></div>' +
      '<div class="fs-chips"></div>';
    parent.appendChild(this.root);
    this.kicker = this.root.querySelector('.fs-kicker') as HTMLElement;
    this.exch = this.root.querySelector('.fs-exch') as HTMLElement;
    this.sides = this.root.querySelector('.fs-sides') as HTMLElement;
    this.batterEl = this.root.querySelector('.fs-batter') as HTMLElement;
    this.linesEl = this.root.querySelector('.fs-lines') as HTMLElement;
    this.outcomeEl = this.root.querySelector('.fs-outcome') as HTMLElement;
    this.chips = this.root.querySelector('.fs-chips') as HTMLElement;
    this.z = zFloat(this.root);

    // The HUD's word on every refresh: a reload restores the strip, a fight
    // ended server-side (a walk out of the room, an abandon) closes it.
    window.addEventListener('sovereign:fight', ((e: CustomEvent<FightState | null>) => {
      this.converge(e.detail ?? null);
    }) as EventListener);
  }

  connect(api: BackendAPI, push: (text: string) => void, refreshHud: () => void): void {
    this.api = api;
    this.push = push;
    this.refreshHud = refreshHud;
  }

  get isOpen(): boolean {
    return this.root.style.display !== 'none';
  }

  /** A live (not yet ended) fight is on show. */
  get live(): boolean {
    return !!this.state && !this.state.ended && !this.ending;
  }

  /** Re-read the server's fight and converge on it (the pulse and a failed
   *  move both call this). */
  async sync(): Promise<void> {
    if (!this.api) return;
    try {
      this.converge(await this.api.fightState(), true);
    } catch {
      /* best-effort: the next HUD read converges as well */
    }
  }

  /**
   * Apply any fight route's answer (start, move, challenge, trial). A refusal
   * is said once in the margin; a refusal because there IS no fight closes the
   * strip (it can never hold the lord in a fight the server has ended).
   */
  apply(res: FightResult | null | undefined): void {
    if (!res || this.onMap) return; // put away for the map: the ground's sync restores it
    if (!res.ok) {
      this.push(fightRefusal(res.reason));
      if (res.reason === 'no active fight') this.close(true);
      return;
    }
    const st = res.state ?? null;
    if (!st) return;
    const fresh = !this.state || this.state.fight_id !== st.fight_id;
    if (fresh) {
      this.clearEnd();
      this.endedId = null;
      this.target = null;
      this.linesEl.replaceChildren();
    }
    this.state = st;
    this.open();
    this.render();
    const lines = res.lines ?? [];
    if (lines.length) this.showLines(lines);
    else if (fresh) this.showOpening(st);
    if (res.ended) {
      this.finish(st, res.outcome ?? null, !!res.player_died);
      // A trial by combat settles its matter as the fight ends (fight_api).
      if (res.trial?.verdict) {
        this.push(res.trial.verdict === 'acquitted'
          ? '(The ordeal has judged: the accused goes free.)'
          : '(The ordeal has judged: the accused is found guilty.)');
      }
      this.emit({ state: st, lines, ended: true });
      return;
    }
    this.emit({ state: st, lines, ended: false });
  }

  /** The ended fight's outcome is on show (fading): close it now, without a
   *  second end event — the talk that follows the fight takes the screen. */
  dismissEnded(): void {
    if (this.ending) this.close(false);
  }

  /** A switch up to a map (SceneManager): hide the strip without an outcome. The server's
   *  fight is untouched (no travel, no abandon), so no end is announced; the next HUD read or
   *  sync after `returnFromMap` restores the strip from the server's state. */
  dismissForMap(): void {
    this.onMap = true;
    if (this.isOpen || this.state) this.close(false);
  }

  /** A switch down to a tier on the ground: the strip may converge again. */
  returnFromMap(): void {
    this.onMap = false;
  }

  /** One exchange: the chip's move, every chip grey until it answers. A
   *  Taunt waits on the foe's answer (the model), so the strip says it is
   *  waiting rather than seeming frozen. */
  move(m: FightMove, opts?: { target?: string | null; feed_kind?: 'drain' | 'kill' }): void {
    if (this.busy || !this.api || !this.live) return;
    this.busy = true;
    this.root.classList.toggle('fs-waiting', m === 'taunt');
    this.renderChips();
    const api = this.api;
    const target = opts?.target !== undefined ? opts.target : this.aimedAt();
    const extra = opts?.feed_kind ? { feed_kind: opts.feed_kind } : undefined;
    void (async () => {
      try {
        const r = await api.fightMove(m, target, extra);
        this.busy = false;
        this.apply(r);
        if (!r.ok) void this.sync();
      } catch (err) {
        console.error('[fight] move failed:', err);
        this.busy = false;
        this.push('(The fight hangs — the world did not answer.)');
        void this.sync();
      } finally {
        this.busy = false;
        this.root.classList.remove('fs-waiting');
        this.renderChips();
      }
    })();
  }

  // ——— internals ———

  /**
   * Meet the server's word. `sure` = it came from /api/fight/state just now;
   * the HUD's copy may have left before the fight began, so a HUD "no fight"
   * over a live strip is checked once against the route before it closes.
   */
  private converge(st: FightState | null, sure = false): void {
    // A move in flight answers with the newer state (or the outcome) itself.
    if (this.busy || this.onMap) return;
    if (!st || st.ended) {
      // Gone server-side while we still showed it live: close (the room
      // re-reads itself on the end event). An outcome on show finishes its
      // own fade.
      if (!this.live) return;
      if (sure) this.close(true);
      else void this.sync();
      return;
    }
    if (this.ending && st.fight_id === this.endedId) return;
    const fresh = !this.state || this.state.fight_id !== st.fight_id || !this.isOpen;
    if (!fresh && this.state && st.exchange === this.state.exchange
        && st.awaiting_yield === this.state.awaiting_yield
        && !!st.exits_barred === !!this.state.exits_barred
        && !!st.can_feed === !!this.state.can_feed
        && (st.door_batterers?.length ?? 0) === (this.state.door_batterers?.length ?? 0)) {
      return; // nothing new
    }
    this.apply({ ok: true, state: st, lines: fresh ? lastExchange(st) : [], ended: false });
  }

  private open(): void {
    if (!this.isOpen) {
      this.root.style.display = '';
      this.root.classList.remove('fs-fading');
      this.z.raise();
    }
  }

  /** Close now. `announce` tells the room the fight is over (it sheathes the
   *  steel and re-reads itself). */
  private close(announce: boolean): void {
    const was = this.state;
    this.clearEnd();
    this.state = null;
    this.busy = false;
    this.ending = false;
    this.root.style.display = 'none';
    this.root.classList.remove('fs-fading', 'fs-ended');
    if (announce && was) this.emit({ state: null, lines: [], ended: true });
  }

  private clearEnd(): void {
    window.clearTimeout(this.endTimer);
    window.clearTimeout(this.fadeTimer);
    this.ending = false;
    this.root.classList.remove('fs-fading', 'fs-ended');
    this.outcomeEl.textContent = '';
  }

  private finish(st: FightState, out: FightOutcome | null, playerDied: boolean): void {
    this.ending = true;
    this.endedId = st.fight_id;
    this.root.classList.add('fs-ended');
    this.outcomeEl.textContent = outcomeLine(st, out, playerDied);
    this.renderChips();
    // The world moved: his wounds, his purse, a death — and, if he fell, the
    // HUD's succession takes the screen from here.
    this.refreshHud();
    window.clearTimeout(this.endTimer);
    this.endTimer = window.setTimeout(() => {
      this.root.classList.add('fs-fading');
      this.fadeTimer = window.setTimeout(() => {
        if (this.ending && this.endedId === st.fight_id) this.close(false);
      }, FADE_MS);
    }, playerDied ? OUTCOME_DEATH_MS : OUTCOME_MS);
  }

  private emit(v: FightView): void {
    window.dispatchEvent(new CustomEvent<FightView>('sovereign:fight-view', { detail: v }));
  }

  private me(): FightFighter | null {
    const st = this.state;
    if (!st) return null;
    return Object.values(st.fighters).find((f) => f.is_player) ?? null;
  }

  private render(): void {
    const st = this.state;
    if (!st) return;
    this.kicker.textContent = KIND_TITLE[st.kind] ?? 'A fight';
    const n = st.awaiting_yield ? Math.max(1, st.exchange) : Math.min(5, st.exchange + 1);
    this.exch.textContent = st.ended ? `${st.exchange} of 5` : `Exchange ${n} of 5`;
    const bats = st.door_batterers ?? [];
    if (bats.length && !st.ended) {
      const maxP = Math.max(0, ...bats.map((b) => b.progress ?? 0));
      const stage = maxP >= 2 ? 'the bar is giving way' : maxP >= 1 ? 'the wood splinters' : 'hammering at the barred door';
      this.batterEl.textContent = `${bats.length === 1 ? (bats[0].name || 'Someone') : `${bats.length} responders`} — ${stage}`;
      this.batterEl.style.display = '';
    } else this.batterEl.style.display = 'none';
    this.renderSides();
    this.renderChips();
  }

  private shownName(f: FightFighter): string {
    if (f.is_player) return 'You';
    return this.nameOf?.(f.cid) || f.name || 'Someone';
  }

  private renderSides(): void {
    const st = this.state;
    const me = this.me();
    if (!st) return;
    const mine = me?.side ?? 'a';
    const ids = (side: string): string[] => (side === 'a' ? st.a : st.b)
      .filter((cid) => !!st.fighters[cid]);
    // Several foes standing: each is a choice of whom to strike at.
    const standingFoes = this.foes();
    const pickable = standingFoes.length > 1 && !st.awaiting_yield;
    const aimed = this.aimedAt();
    const col = (side: string, cls: string): HTMLElement => {
      const el = document.createElement('div');
      el.className = `fs-side ${cls}`;
      // The lord first on his own side.
      const order = ids(side).sort((x, y) =>
        Number(!!st.fighters[y].is_player) - Number(!!st.fighters[x].is_player));
      for (const cid of order) {
        const f = st.fighters[cid];
        const row = document.createElement('div');
        row.className = 'fs-fighter'
          + (f.dead ? ' fs-dead' : '') + (isOut(f) ? ' fs-out' : '');
        if (pickable && standingFoes.some((x) => x.cid === cid)) {
          row.classList.add('fs-pick');
          if (aimed === cid) row.classList.add('fs-aimed');
          row.tabIndex = 0;
          row.setAttribute('role', 'button');
          row.title = aimed === cid ? 'Your blows fall on them' : 'Turn your blows on them';
          const choose = (): void => {
            this.target = aimed === cid ? null : cid;
            this.renderSides();
            this.renderChips();
          };
          row.addEventListener('click', choose);
          row.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); choose(); }
          });
        }
        const name = document.createElement('span');
        name.className = 'fs-name';
        name.textContent = this.shownName(f);
        const word = document.createElement('span');
        word.className = 'fs-word';
        word.textContent = conditionWord(f);
        row.append(name, word);
        const arm = weaponWord(f.weapon);
        if (arm) {
          const w = document.createElement('span');
          w.className = 'fs-arm';
          w.textContent = arm;
          row.appendChild(w);
        }
        el.appendChild(row);
      }
      return el;
    };
    const vs = document.createElement('div');
    vs.className = 'fs-vs';
    vs.textContent = 'against';
    this.sides.replaceChildren(col(mine, 'fs-yours'), vs, col(mine === 'a' ? 'b' : 'a', 'fs-theirs'));
  }

  /** Whom his Strike will fall on: the server's own rule (the foe who struck
   *  him last, else the one who drew first; a lone foe is simply him). With
   *  several and neither, the dice choose — and the chip says nothing. */
  private foes(): FightFighter[] {
    const st = this.state;
    const me = this.me();
    if (!st || !me) return [];
    return Object.values(st.fighters).filter((f) => f.side !== me.side && !isOut(f));
  }

  /** His chosen foe while that foe still stands; else null (the server's rule). */
  private aimedAt(): string | null {
    const t = this.target;
    return t && this.foes().some((f) => f.cid === t) ? t : null;
  }

  private strikeAt(): string | null {
    const st = this.state;
    const me = this.me();
    if (!st || !me) return null;
    const foes = this.foes();
    if (!foes.length) return null;
    const aimed = this.aimedAt();
    if (aimed) {
      const f = foes.find((x) => x.cid === aimed);
      if (f) return this.shownName(f);
    }
    if (foes.length === 1) return this.shownName(foes[0]);
    const last = me.last_struck_by ?? '';
    const pick = foes.find((f) => f.cid === last) ?? foes.find((f) => f.cid === st.drew_first);
    return pick ? this.shownName(pick) : null;
  }

  /** Whom his Taunt will goad: his chosen foe, else the server's taunt rule
   *  (`taunt_at`: the one who struck him last, else the first standing). */
  private tauntAt(): string | null {
    const st = this.state;
    if (!st) return null;
    const foes = this.foes();
    const cid = this.aimedAt() ?? st.taunt_at ?? (foes.length === 1 ? foes[0].cid : null);
    const f = cid ? foes.find((x) => x.cid === cid) : undefined;
    return f ? this.shownName(f) : null;
  }

  /** Helpless foes eligible for a vampire Feed finisher (restrained/down/out/yielded). */
  private feedTargets(): FightFighter[] {
    const st = this.state;
    const me = this.me();
    if (!st || !me) return [];
    const ids = st.feed_targets?.length ? new Set(st.feed_targets) : null;
    return Object.values(st.fighters).filter((f) => {
      if (f.side === me.side || f.dead || f.fled || f.spared) return false;
      if (ids) return ids.has(f.cid);
      return !!f.held_by || f.down || f.out || f.yielded;
    });
  }

  private renderChips(): void {
    const st = this.state;
    this.chips.replaceChildren();
    if (!st || this.ending || st.ended) return;
    const me = this.me();
    const avail = new Set(st.available_moves ?? []);
    const moves: FightMove[] = st.awaiting_yield
      ? ['spare', 'finish']
      : ['strike', 'guard', 'taunt', 'restrain', 'shout', 'flee', 'yield'];
    for (const m of moves) {
      const spec = MOVE_CHIP[m];
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'fs-chip' + (m === 'finish' || m === 'strike' ? ' fs-chip-red' : '');
      let label = spec.label;
      let title = spec.title;
      if (m === 'restrain' && me?.held_by) {
        label = 'Struggle';
        title = 'Fight to break their hold';
      }
      if (m === 'strike' && me?.down) title = 'You are down — rising takes this exchange';
      const at = m === 'strike' ? this.strikeAt() : m === 'taunt' ? this.tauntAt() : null;
      b.innerHTML = `<span class="fo-ico">${iconSvg(m === 'strike' && st.kind !== 'brawl' ? 'swords' : spec.icon)}</span>`
        + `<span class="fs-chip-l"></span>`;
      (b.querySelector('.fs-chip-l') as HTMLElement).textContent = label;
      if (at) {
        const s = document.createElement('span');
        s.className = 'fs-chip-at';
        s.textContent = `at ${at}`;
        b.appendChild(s);
      }
      const fleeBarred = m === 'flee' && !!st.exits_barred;
      const shoutHeld = m === 'shout' && (!!me?.held_by || st.can_shout === false);
      const ok = avail.has(m) && !fleeBarred && !shoutHeld;
      b.disabled = this.busy || !ok;
      b.title = ok ? title
        : fleeBarred ? 'The door is barred'
        : m === 'shout' && me?.held_by ? 'You are held fast — you cannot cry out'
        : me?.held_by ? 'You are held'
        : me?.down ? 'You are down'
        : 'Not now';
      b.addEventListener('click', () => this.move(m));
      this.chips.appendChild(b);
    }
    const feedFoes = this.feedTargets();
    if ((st.can_feed === true || avail.has('feed')) && feedFoes.length > 0) {
      const ft = (this.target && feedFoes.find((f) => f.cid === this.target)) || feedFoes[0];
      const who = this.shownName(ft);
      for (const [kind, lbl, tip] of [
        ['drain', 'Feed: Drain', `Drink from ${who} and leave them alive`],
        ['kill', '⚠ Drink dry', `Irreversible — drain ${who} to death`],
      ] as const) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'fs-chip fs-chip-red';
        b.innerHTML = `<span class="fo-ico">${iconSvg('drink')}</span><span class="fs-chip-l"></span>`;
        (b.querySelector('.fs-chip-l') as HTMLElement).textContent = lbl;
        const s = document.createElement('span');
        s.className = 'fs-chip-at';
        s.textContent = who;
        b.appendChild(s);
        b.disabled = this.busy || !avail.has('feed');
        b.title = tip;
        b.addEventListener('click', () => this.move('feed', { target: ft.cid, feed_kind: kind }));
        this.chips.appendChild(b);
      }
    }
  }

  private showLines(lines: FightLine[]): void {
    // The last exchange stays; the one before it dims, then goes.
    for (const old of [...this.linesEl.children]) {
      if (old.classList.contains('fs-old')) old.remove();
      else old.classList.add('fs-old');
    }
    for (const ln of lines) {
      if (!ln.text) continue;
      const p = document.createElement('div');
      p.className = 'fs-line' + (ln.dead ? ' fs-line-death' : '');
      p.textContent = this.maskText(ln.text);
      this.linesEl.appendChild(p);
      // The taunted foe's answer, in his own (model-written) words.
      const said = (ln.say ?? '').trim();
      if (said) {
        const f = this.state?.fighters[ln.target];
        const s = document.createElement('div');
        s.className = 'fs-line fs-say';
        const who = document.createElement('span');
        who.className = 'fs-say-who';
        who.textContent = f ? this.shownName(f) : 'They';
        const q = document.createElement('span');
        q.className = 'fs-say-q';
        q.textContent = `“${said}”`;
        s.append(who, q);
        this.linesEl.appendChild(s);
      }
    }
    this.linesEl.scrollTop = this.linesEl.scrollHeight;
  }

  /**
   * The server writes its fight narration with each fighter's TRUE name
   * (db/fight.py _nm/_obj). Fog of war: every fighter the room shows by
   * another name (an unmet soul by station, a figure in the dark) is shown so
   * here too — the line is rewritten name for name, longest first so a short
   * name inside a longer one is never touched (Argon diff review, B8).
   */
  private maskText(text: string): string {
    const st = this.state;
    if (!st) return text;
    const shownOf = new Map<string, string>();
    for (const f of Object.values(st.fighters)) {
      if (f.is_player || !f.name) continue;
      const shown = this.shownName(f);
      if (shown !== f.name) shownOf.set(f.name, shown);
    }
    if (!shownOf.size) return text;
    const esc = (s: string): string => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const alt = [...shownOf.keys()].sort((x, y) => y.length - x.length).map(esc).join('|');
    // One pass over the ORIGINAL line. A station name opens a sentence
    // capitalised and sits mid-line in lower case ("An unfamiliar lord" /
    // "an unfamiliar lord").
    return text.replace(new RegExp(alt, 'g'), (raw: string, offset: number, whole: string) => {
      const shown = shownOf.get(raw) ?? raw;
      const atStart = offset === 0 || /[.!?]\s*$/.test(whole.slice(0, offset));
      // Only a station phrase drops its capital mid-line; a name never does.
      const phrase = /^(A|An|The|Some)\s/.test(shown);
      return atStart || !phrase ? shown : shown.charAt(0).toLowerCase() + shown.slice(1);
    });
  }

  private showOpening(st: FightState): void {
    const me = this.me();
    const foes = Object.values(st.fighters).filter((f) => me && f.side !== me.side);
    const who = foes.map((f) => this.shownName(f)).join(' and ') || 'your foe';
    const p = document.createElement('div');
    p.className = 'fs-line fs-line-open';
    // Who has the jump, read as the server reads it (db/fight._is_surprised):
    // surprise 'b' catches side a; 'a' or any cid catches side b. (It once
    // read any surprise not naming the lord as HIS jump — so a plot's ambush,
    // surprise 'a' with the lord on side b, said he fell on them.)
    const caught = st.surprise ? (st.surprise === 'b' ? 'a' : 'b') : '';
    p.textContent = caught && me && me.side === caught
      ? `You are caught unawares by ${who}.`
      : caught && me
      ? `You fall on ${who} before they see it coming.`
      : st.kind === 'brawl' ? `You square up to ${who}.`
      : st.kind === 'steel' ? `Steel is out between you and ${who}.`
      : `You face ${who}.`;
    this.linesEl.replaceChildren(p);
  }
}

/** The lines of the latest exchange in a state's log (a reload restores them). */
function lastExchange(st: FightState): FightLine[] {
  const log = st.log ?? [];
  if (!log.length) return [];
  const n = log[log.length - 1].n;
  return log.filter((l) => l.n === n);
}

function isOut(f: FightFighter): boolean {
  return f.dead || f.out || f.fled || (f.yielded && !!f.spared);
}

/** The worst WOUND the lord can see on him (sickness is not on show). */
function woundSev(f: FightFighter): number {
  let worst = Math.max(0, Math.min(4, f.sev_taken ?? 0));
  for (const c of f.conds ?? []) {
    const kind = c.cond?.kind ?? (c.trait === 'Wounded' ? 'wound' : '');
    if (kind === 'wound') worst = Math.max(worst, Math.min(4, c.cond?.sev ?? 1));
  }
  return worst;
}

/** What the lord sees of a fighter, in the game's fixed words. */
function conditionWord(f: FightFighter): string {
  if (f.dead) return 'dead';
  if (f.fled) return 'fled';
  if (f.out) return 'senseless';
  const parts: string[] = [];
  if (f.yielded) parts.push(f.spared ? 'yielded, spared' : 'yields');
  else if (f.held_by) parts.push('held fast');
  else if (f.down) parts.push('down');
  parts.push(WOUND_WORD[woundSev(f)]);
  return parts.join(' · ');
}

function weaponWord(w: string | undefined): string | null {
  if (!w || w === 'fists') return null;
  if (w === 'bite') return 'teeth bared';
  if (w === 'great') return 'a great sword';
  return `${/^[aeiou]/.test(w) ? 'an' : 'a'} ${w}`;
}

/** The fight's end, in fixed narration from the outcome (never a voice). */
function outcomeLine(st: FightState, out: FightOutcome | null, playerDied: boolean): string {
  if (playerDied) return 'You fall, and do not rise.';
  const me = Object.values(st.fighters).find((f) => f.is_player) ?? null;
  const mine = me ? (out?.fighters?.[me.cid] ?? null) : null;
  const side = me?.side ?? 'a';
  const winner = out?.winner_side ?? st.winner_side ?? '';
  const won = !!winner && winner === side;
  const lost = !!winner && winner !== side;
  const tail = won ? ' The day is yours.' : lost ? ' The day is theirs.' : '';
  switch (out?.ended_by ?? st.ended_by ?? '') {
    case 'dead':
      return won ? 'Your foe lies dead. It is over.' : 'It ends in blood.';
    case 'yield':
      return mine?.yielded ? `You yield.${tail}` : `Your foe yields.${tail}`;
    case 'flee':
      return mine?.fled ? 'You break away and are gone.' : `Your foe flees.${tail}`;
    case 'restrained':
      return mine?.restrained ? `You are held fast.${tail}` : `Your foe is held fast.${tail}`;
    case 'out':
      return won ? 'Your foe lies senseless. It is over.' : `You are struck senseless.${tail}`;
    case 'parted':
      return 'The guards come between you. It is over.';
    case 'time':
      return 'Breathless, the fight runs itself out. No one has the better of it.';
    default:
      return won ? 'It is over. The day is yours.' : lost ? 'It is over. The day is theirs.' : 'It is over.';
  }
}
