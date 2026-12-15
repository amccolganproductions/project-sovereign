/**
 * GenerationScreen — the forge at work. Polls gen-status every 1.5s and
 * paints the stage, the bar, and a scrolling log. Polling is tolerant: a
 * silent backend is NOT a failure (a world switch restarts the server under
 * us) — only the forge itself can declare the world failed or broken.
 *
 * The screen is built around one measured fact: a forge is ~3 minutes and
 * the player cannot see inside it. So it shows THREE clocks at once — the
 * ledger of great stages (which one are we in, how many are left), the bar
 * (how far through the whole), and the elapsed count (how long you have
 * stood here). The bar's percentages are time-weighted on the backend; the
 * ledger below is the same truth in a shape you can read at a glance.
 *
 * ready → activate, wait for the restarted backend to answer for this
 * world, then enter it (reloading first when a stale world is loaded).
 * failed/broken → error panel with the log tail; the wizard draft rides
 * along in opts, so "Back to the Wizard" restores every field.
 */
import { el, btn, armToConfirm } from './dom';
import { reloadInto } from './MenuManager';
import { shuffledHints } from './hints';
import type { MenuManager } from './MenuManager';
import type { GenStatus } from '../../net/WorldsAPI';

/**
 * The great stages, in order, and the backend `stage` keys that belong to
 * each. Mirrors the span table in db/population_engine.py — if you retune the
 * percentages there, the names here should still line up, because they are
 * keyed on the stage STRING and not on the number.
 */
const STAGES: { label: string; keys: string[] }[] = [
  { label: 'Realm', keys: ['init', 'souls', 'bonds'] },
  { label: 'Land', keys: ['map', 'terrain', 'titles', 'pois'] },
  { label: 'Souls', keys: ['enrich'] },
  { label: 'Stone', keys: ['inject', 'households', 'edges', 'memories'] },
  // Crowning the other realms, seating their courts, staffing the two great
  // houses. This used to happen on the world's FIRST BOOT instead, where it
  // cost 48 of the 52 seconds the player spent watching a full bar not move.
  { label: 'Courts', keys: ['realm'] },
  { label: 'Chronicle', keys: ['chronicle'] },
  { label: 'Faces', keys: ['portraits'] },
  { label: 'Seal', keys: ['export', 'done'] },
];

function stageIndex(key: string): number {
  const i = STAGES.findIndex((s) => s.keys.includes(key));
  return i;
}

/**
 * What the realm is doing while it changes hands. This is NOT decoration for
 * an idle wait: the backend restarts onto the new world and its FIRST boot
 * does every one-time repair pass at once — measured at 55.8 s against 4.4 s
 * for an ordinary boot, almost all of it in the household backfills and the
 * social-fabric HAS_MET seeding. The lines below are those passes, named.
 */
const HANDOVER: string[] = [
  'The realm stirs — the world is changing hands…',
  'The household takes up its posts',
  'A straw pallet laid at the foot of every lord’s bed',
  'The court is learning who everyone is',
  'The mind engine wakes to its first words',
];

/** m:ss — a forge is minutes, never hours, so no third field is needed. */
function elapsed(ms: number): string {
  const t = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}`;
}

export interface GenerationOpts {
  worldId: string;
  /** The wizard's NewWorldRequest — handed back on failure, values intact. */
  draft?: unknown;
}

export class GenerationScreen {
  private worldId = '';
  private draft: unknown;
  private wrap!: HTMLElement;
  private phase!: HTMLElement;
  private fill!: HTMLElement;
  private pctLabel!: HTMLElement;
  private clockLabel!: HTMLElement;
  private log!: HTMLElement;
  private actions!: HTMLElement;
  private steps: HTMLElement[] = [];
  private timer: number | undefined;
  private hintTimer: number | undefined;
  private clockTimer: number | undefined;
  private handTimer: number | undefined;
  private t0 = 0;
  private stageAt = -1;
  private misses = 0;
  private lastLine = '';
  private busy = false;
  private done = false;
  /** Counter rows ("county 43/99", "4/8 batches") indexed by their blanked
   *  stem, so an interleaved lane (pois vs enrich taking turns) finds and
   *  rewrites ITS OWN row wherever it sits in the log, instead of comparing
   *  only against the last child and laying a duplicate. */
  private counterRows = new Map<string, HTMLElement>();
  /** Stem -> its row, for the LIFETIME of the screen. `counterRows` is the
   *  LIVE set and gets evicted when a lane goes quiet (see staleFor), which
   *  lost the only handle on the row — so when that lane spoke again nothing
   *  could find it and a SECOND row was laid down. That is why a forge showed
   *  "Enriching souls - 7/7 batches" twice with another stage between them.
   *  Liveness is `counterRows`' job; FINDING the row is this map's, and it
   *  never forgets. */
  private rowByStem = new Map<string, HTMLElement>();
  /** Last-applied label per server stage key, from the `stages` map on newer
   *  gen-status payloads (see net/WorldsAPI.ts GenStatus.stages and the
   *  docstring on backend/db/gen_progress.py). A single top-level `message`
   *  only ever reflects whichever concurrent lane reported LAST, so it
   *  starves the other lane's row between its own turns; this lets every
   *  tracked stage tick its own row independently each poll. Empty when the
   *  backend hasn't started reporting per-stage yet, or predates the map. */
  private stageLines = new Map<string, string>();
  /** For each tracked counter stem, the DISTINCT other stems seen since that
   *  row last got an in-place update — cleared to empty on every such
   *  update. During normal two-lane interleaving a row only ever sees ONE
   *  other stem between its own updates (its interleave partner), so that
   *  never grows past 1 while the lane is still alive. Once it reaches 2,
   *  a stem the row has never seen before has shown up while its interleave
   *  partner ALSO kept going — the only way that happens is the row's own
   *  lane has gone quiet for good, not just skipped a turn. This is the
   *  threshold, not stem-equality with a `done` line, because the client
   *  polls every 1.5s and a counting stage can rewrite progress.json past
   *  its own final n==total line and move on well inside that window — the
   *  line this row needed to see itself finish is simply never sent. */
  private staleFor = new Map<string, Set<string>>();

  constructor(private readonly mm: MenuManager) {}

  mount(host: HTMLElement, opts?: unknown): void {
    const o = opts as GenerationOpts | undefined;
    this.worldId = o?.worldId ?? '';
    this.draft = o?.draft;
    if (!this.worldId) {
      this.mm.show(this.mm.inGame ? 'pause' : 'start');
      return;
    }

    const name = (this.draft as { world_name?: string } | undefined)?.world_name;
    this.t0 = Date.now();
    this.wrap = el('div', 'mm-home gen-wrap');
    const title = el('div', 'mm-title', name || 'Forging the World');
    this.phase = el('div', 'gen-phase', 'The forge is lit…');

    // The ledger of great stages — the only part of the screen that says how
    // much is LEFT, which a percentage alone never manages to.
    const ledger = el('div', 'gen-steps');
    this.steps = STAGES.map((s) => {
      const node = el('div', 'gen-step', s.label);
      ledger.append(node);
      return node;
    });

    // The bar, with the reading sat on the rail: percent left, clock right.
    const barWrap = el('div', 'gen-barwrap');
    const bar = el('div', 'gen-bar');
    this.fill = el('div', 'gen-fill');
    const sheen = el('div', 'gen-sheen');
    this.fill.append(sheen);
    bar.append(this.fill);
    const readout = el('div', 'gen-readout');
    this.pctLabel = el('div', 'gen-pct', '0%');
    this.clockLabel = el('div', 'gen-clock', '0:00');
    readout.append(this.pctLabel, this.clockLabel);
    barWrap.append(bar, readout);

    this.log = el('div', 'gen-log');
    this.actions = el('div', 'mm-nav');
    const abandon = btn('mm-btn mm-btn-ghost', 'Abandon the Forge');
    armToConfirm(abandon, 'Quench the forge?', () => void this.abandonForge());
    this.actions.append(abandon);

    // Whispers from the realm: rotating feature/technique hints while the
    // forge works — shuffled, repeat-free, fading between lines.
    const hintBox = el('div', 'gen-hint');
    hintBox.append(el('div', 'gen-hint-label', 'Whispers from the Realm'));
    const hintLine = el('div', 'gen-hint-line');
    hintBox.append(hintLine);
    const hints = shuffledHints();
    let hintIdx = 0;
    const nextHint = (): void => {
      hintLine.classList.remove('gen-hint-live');
      hintLine.textContent = hints[hintIdx % hints.length];
      hintIdx += 1;
      // reflow so the fade-in animation restarts for each whisper
      void hintLine.offsetWidth;
      hintLine.classList.add('gen-hint-live');
    };
    nextHint();
    this.hintTimer = window.setInterval(() => {
      if (!this.alive()) {
        window.clearInterval(this.hintTimer);
        return;
      }
      nextHint();
    }, 8000);

    const card = el('div', 'gen-card');
    card.append(this.phase, ledger, barWrap, this.log);

    this.wrap.append(title, el('div', 'mm-rule'), card, hintBox, this.actions);
    host.append(this.wrap);

    if (!name) void this.resolveName(title);
    // The clock is the one thing that must never look stuck: it ticks on its
    // own second, not on the 1.5 s poll, so a silent backend still reads as
    // time passing rather than as a frozen screen.
    this.clockTimer = window.setInterval(() => {
      if (!this.alive()) {
        window.clearInterval(this.clockTimer);
        return;
      }
      this.clockLabel.textContent = elapsed(Date.now() - this.t0);
    }, 1000);
    this.timer = window.setInterval(() => void this.poll(), 1500);
    void this.poll();
  }

  /** Watching a forge reopened from the world list carries no draft — the
   *  name lives in the registry instead. Cosmetic; failure is fine. */
  private async resolveName(title: HTMLElement): Promise<void> {
    try {
      const list = await this.mm.ctx.worlds.list();
      const w = list.worlds.find((x) => x.id === this.worldId);
      if (w && this.wrap.isConnected) title.textContent = w.name;
    } catch {
      /* the poll carries the screen regardless */
    }
  }

  /** Stop polling gen-status, and NOTHING else.
   *
   *  The whispers and the clock have to outlive the forge. The handover that
   *  follows a finished world is the single longest wait on this screen — the
   *  new world's first boot — and killing every timer at 'ready' left the
   *  whisper mid-fade at opacity 0, so the player watched an empty plaque and
   *  a frozen clock for the best part of a minute. That is the exact stretch
   *  where something to read matters most. */
  private stopPolling(): void {
    if (this.timer !== undefined) window.clearInterval(this.timer);
    this.timer = undefined;
  }

  /** The screen is done for good: drop every timer. */
  private stop(): void {
    this.stopPolling();
    if (this.hintTimer !== undefined) window.clearInterval(this.hintTimer);
    if (this.clockTimer !== undefined) window.clearInterval(this.clockTimer);
    if (this.handTimer !== undefined) window.clearInterval(this.handTimer);
    this.hintTimer = undefined;
    this.clockTimer = undefined;
    this.handTimer = undefined;
  }

  /** MenuManager clears root.innerHTML on show() without telling us — a
   *  detached wrap or a changed screen means this instance is dead. */
  private alive(): boolean {
    return this.mm.screen === 'generating' && this.wrap.isConnected;
  }

  private async poll(): Promise<void> {
    if (!this.alive()) {
      this.stop();
      return;
    }
    if (this.busy || this.done) return;
    this.busy = true;
    try {
      let s: GenStatus;
      try {
        s = await this.mm.ctx.worlds.genStatus(this.worldId);
      } catch {
        // Tolerant polling: the backend may be restarting under a world
        // switch. Only sustained silence is worth mentioning.
        this.misses += 1;
        if (this.misses >= 5) this.phase.textContent = 'the forge has gone quiet — waiting…';
        return;
      }
      this.misses = 0;
      if (!this.alive()) {
        this.stop();
        return;
      }
      this.paint(s);
      if (s.status === 'ready') {
        this.done = true;
        this.stopPolling();          // whispers and clock run on through the handover
        await this.finishReady();
      } else if (s.status === 'failed' || s.status === 'broken') {
        this.done = true;
        this.stop();
        this.showFailure(s);
      }
    } finally {
      this.busy = false;
    }
  }

  private paint(s: GenStatus): void {
    const pct = Math.max(0, Math.min(100, Math.round(s.pct || 0)));
    this.fill.style.width = `${pct}%`;
    this.pctLabel.textContent = `${pct}%`;
    this.lightLedger(s.stage);
    const line = s.message || s.stage;
    if (!line) return;
    this.phase.textContent = line;

    if (s.stages) {
      // Per-stage labels present: drive every TRACKED counter row from its
      // own stage's latest label, in place — same appendLog() mechanism the
      // fallback below uses for the single top-level line, just fanned out
      // over every stage that changed since the last poll instead of only
      // whichever one is currently "winning" s.message. A stage whose label
      // hasn't changed does no work.
      for (const [stageKey, label] of Object.entries(s.stages)) {
        if (!label || this.stageLines.get(stageKey) === label) continue;
        this.stageLines.set(stageKey, label);
        this.appendLog(label);
      }
      this.lastLine = line;
    } else if (line !== this.lastLine) {
      // Fallback for payloads without the map (older backend, or the
      // pre-progress.json default): only the single winning line.
      this.lastLine = line;
      this.appendLog(line);
    }
  }

  /** Past stages go quiet, the live one burns, the rest wait. Monotonic: a
   *  stage key we do not recognise leaves the ledger exactly as it was. */
  private lightLedger(stage: string): void {
    const i = stageIndex(stage);
    if (i < 0 || i === this.stageAt) return;
    this.stageAt = i;
    this.steps.forEach((node, n) => {
      node.classList.toggle('gen-step-done', n < i);
      node.classList.toggle('gen-step-live', n === i);
    });
  }

  /** The log keeps the counter lines from stacking up: "Founding towns —
   *  county 43/99", "Enriching souls — 4/8 batches" and "portraits (7/12)"
   *  all differ every tick and would bury the real stages under a hundred
   *  near-identical rows. So the n/m is blanked and what remains is compared:
   *  same stem as an existing row means REWRITE it in place, not append.
   *
   *  Blanking the pair rather than stripping a trailing counter is the whole
   *  trick — two of the three shapes above carry a word AFTER the numbers
   *  ("batches"), which an end-anchored strip never sees.
   *
   *  Two server lanes (pois, enrich) interleave their lines, so the stem
   *  that matters can sit ANYWHERE in the log, not just the last child —
   *  comparing only against `lastElementChild` mistook every lane switch for
   *  a new stage, laying a duplicate row and prematurely completing the
   *  other lane's live one. `counterRows` finds a counter stem's row
   *  wherever it landed; the highlight moves to it rather than the row.
   *
   *  A stage that announces itself once WITHOUT a counter and only grows one
   *  on later lines ("Sitting the household for their portraits", then
   *  "...portraits (1/14)") blanks to a DIFFERENT stem than the bare
   *  announce line — the trailing "(#)" survives the digit-blank and the two
   *  never compare equal. Stripping a trailing parenthetical counter (and
   *  the whitespace before it) after blanking collapses both onto the same
   *  stem, so the announce line's row is the one the counter then updates. */
  private appendLog(line: string, completePrev = true): void {
    const stem = (t: string): string =>
      t.replace(/\d+\s*\/\s*\d+/, '#').replace(/\s*\(#\)\s*$/, '').trimEnd();
    const s = stem(line);
    const isCounter = s !== line;
    const last = this.log.lastElementChild as HTMLElement | null;
    const tracked = isCounter
      ? (this.counterRows.get(s) ?? this.rowByStem.get(s))
      : undefined;
    // The stem this line just gave an in-place update to, if any — used
    // below to reset ITS staleness and to skip it when bumping everyone
    // else's. Stays undefined for a brand-new non-counter row.
    let ownStem: string | undefined;
    if (tracked && tracked.isConnected) {
      tracked.textContent = line;
      // Revived: a lane the staleness sweep had written off is talking again,
      // so put it back in the live set rather than leaving it unfindable.
      this.counterRows.set(s, tracked);
      this.rowByStem.set(s, tracked);
      if (last && last !== tracked) last.classList.remove('gen-log-live');
      tracked.classList.add('gen-log-live');
      ownStem = s;
    } else if (last && s && stem(last.textContent || '') === s) {
      last.textContent = line;
      if (isCounter) {
        this.counterRows.set(s, last);
        this.rowByStem.set(s, last);
        ownStem = s;
      }
    } else {
      if (last) {
        last.classList.remove('gen-log-live');
        // Never force-complete on a mere stem switch: with two lanes
        // interleaving, "a different stem just arrived" no longer proves
        // the previous row is done — it might just be the OTHER lane's
        // turn, still live in counterRows and due its own update later. A
        // tracked counter row is wound to its total only by the
        // staleness count below, or by finishReady() once the whole forge
        // is done.
        if (completePrev && !this.isTrackedCounterRow(last)) this.completeCounter(last);
      }
      const row = el('div', 'gen-log-line gen-log-live', line);
      this.log.append(row);
      if (isCounter) {
        this.counterRows.set(s, row);
        this.rowByStem.set(s, row);
        ownStem = s;
      }
    }

    // Bump every OTHER tracked counter row's stale-set with this line's
    // stem, and complete any row that has now seen 2 distinct others since
    // its own last update — see the doc comment on `staleFor` for why 2 is
    // the threshold. Reset this line's own row to a clean stale-set: it
    // just proved its lane is still alive.
    for (const [otherStem, seen] of this.staleFor) {
      if (otherStem === ownStem) continue;
      seen.add(s);
      if (seen.size >= 2) {
        const staleRow = this.counterRows.get(otherStem);
        if (staleRow && staleRow.isConnected) this.completeCounter(staleRow);
        this.staleFor.delete(otherStem);
        this.counterRows.delete(otherStem);
      }
    }
    if (ownStem !== undefined) this.staleFor.set(ownStem, new Set());

    this.log.scrollTop = this.log.scrollHeight;
  }

  /** True when `row` is some counter lane's live row — it may still receive
   *  further updates in place and must never be force-completed just because
   *  a different lane's line happened to arrive next. */
  private isTrackedCounterRow(row: HTMLElement): boolean {
    for (const r of this.counterRows.values()) if (r === row) return true;
    return false;
  }

  /** Wind a finished stage's counter to its total.
   *
   *  The poll samples progress.json every 1.5 s, but a counting stage rewrites
   *  it far faster than that and then MOVES ON — so the tick that reads
   *  "101/101" is almost always overwritten before the client ever looks. The
   *  finished row was left reading "county 12/101" or "7/8 batches", which is
   *  the one thing a loading screen must never do: a stage that ran to the end
   *  looked like a stage that gave up.
   *
   *  Reached three ways: a genuinely non-counter row superseded by new
   *  content (harmless no-op — nothing to wind); a counter row whose stale-
   *  set in `staleFor` has grown to 2 distinct other stems, meaning its own
   *  lane has gone quiet for good (see the doc comment on `staleFor`); or
   *  finishReady()'s sweep of every row still tracked once the whole forge
   *  is actually done. The failure path still passes completePrev:false so
   *  a stage that genuinely died is never dressed up as complete. */
  private completeCounter(row: HTMLElement): void {
    // A finished row is no longer the live one. The class was only ever
    // stripped from `this.log.lastElementChild` above, so a counter row that
    // finished while a DIFFERENT lane's row sat last kept its bright mark for
    // the rest of the forge -- two lanes, two permanent stars.
    row.classList.remove('gen-log-live');
    const t = row.textContent || '';
    row.textContent = t.replace(
      /(\d+)(\s*\/\s*)(\d+)/,
      (_m, _done, sep, total) => `${total}${sep}${total}`,
    );
  }

  /** The world is ready: activate it, wait out the restart, then enter. */
  private async finishReady(): Promise<void> {
    this.fill.style.width = '100%';
    this.pctLabel.textContent = '100%';
    // NOT gen-fill-done yet: the handover below is real work, and a bar that
    // stops shimmering the moment it fills reads as a finished program that
    // then hangs. The shimmer stops when we actually enter the world.
    this.steps.forEach((n) => n.classList.remove('gen-step-live'));
    this.steps.slice(0, -1).forEach((n) => n.classList.add('gen-step-done'));
    this.steps[this.steps.length - 1]?.classList.add('gen-step-live');
    this.phase.textContent = 'The world is ready.';
    // The forge is genuinely done: snap every still-tracked counter row to
    // its total. A row can reach this point without ever hitting the
    // 2-distinct-others threshold in appendLog — e.g. the very last counting
    // stage's own final line never arrives before 'ready' does — so this is
    // the backstop that guarantees no row is left reading a stale n/m.
    for (const row of this.counterRows.values()) {
      if (row.isConnected) this.completeCounter(row);
    }
    this.counterRows.clear();
    this.staleFor.clear();
    // The backend's final gen-status line already says this — don't echo it twice.
    if (this.lastLine !== 'The world is ready.') {
      this.lastLine = 'The world is ready.';
      this.appendLog('The world is ready.');
    } else {
      const tail = this.log.lastElementChild as HTMLElement | null;
      if (tail) this.completeCounter(tail);
    }
    try {
      await this.mm.ctx.worlds.activate(this.worldId);
    } catch (err) {
      this.phase.textContent = `The crown would not pass — ${String(err)}`;
      return;
    }
    // Name what the restart is actually doing, and keep naming it. A single
    // frozen line for the better part of a minute is what made a working
    // handover feel like a crash.
    let hi = 0;
    this.phase.textContent = HANDOVER[0];
    this.handTimer = window.setInterval(() => {
      if (!this.alive()) {
        window.clearInterval(this.handTimer);
        return;
      }
      hi = Math.min(hi + 1, HANDOVER.length - 1);
      this.phase.textContent = HANDOVER[hi];
    }, 7000);
    const deadline = Date.now() + 90_000;
    while (Date.now() < deadline) {
      if (!this.alive()) return;
      await new Promise((r) => setTimeout(r, 1500));
      try {
        if (!(await this.mm.ctx.api.available())) continue;
        const active = await this.mm.ctx.worlds.active();
        // Wait for the process that OPENED the new world, not just the pointer
        // (the old process answers it while it waits out a running job).
        const opened = active.open_world_id !== undefined ? active.open_world_id : active.world_id;
        if (active.world_id === this.worldId && opened === this.worldId) {
          this.stop();                 // arrived: every timer down
          this.fill.classList.add('gen-fill-done');
          // Mark this world as freshly forged so its first entry plays the
          // new-game chronicle. Keyed per-world in localStorage so it survives
          // the reload path below.
          try {
            localStorage.setItem(`sovereign:fresh:${this.worldId}`, '1');
          } catch {
            /* private-mode / storage disabled — just skip the intro */
          }
          if (this.mm.inGame) {
            // A stale world is loaded — a full reload is the only safe way
            // to drop the client's world-shaped caches.
            reloadInto(`world:${this.worldId}`);
          } else {
            await this.mm.enterWorld(this.worldId);
          }
          return;
        }
      } catch {
        /* backend mid-restart — keep polling */
      }
    }
    this.phase.textContent = 'The realm did not answer after the world switch — reload the page.';
  }

  private showFailure(s: GenStatus): void {
    this.phase.textContent = 'the forge has failed';
    this.phase.classList.add('gen-error');
    this.phase.after(el('div', 'gen-error', s.error || 'The fire went out, and no one saw why.'));
    for (const line of s.log_tail ?? []) this.appendLog(line, false);
    this.actions.innerHTML = '';
    const back = btn('mm-btn', 'Back to the Wizard', 'your answers are kept');
    back.addEventListener('click', () => this.mm.show('wizard', { draft: this.draft }));
    const abandon = btn('mm-btn mm-btn-ghost', 'Abandon');
    armToConfirm(abandon, 'Abandon?', () => void this.abandonRuin());
    this.actions.append(back, abandon);
  }

  /** Cancel a running forge, sweep the half-made world, back to the start. */
  private async abandonForge(): Promise<void> {
    this.done = true;
    this.stop();
    this.phase.textContent = 'Quenching the forge…';
    try {
      await this.mm.ctx.worlds.cancelGen(this.worldId);
    } catch {
      /* already dead or unreachable — deletion below still applies */
    }
    try {
      await this.mm.ctx.worlds.remove(this.worldId);
    } catch {
      /* files may still be held — the ruin stays listed, deletable later */
    }
    if (this.mm.screen === 'generating') this.mm.show('start');
  }

  /** Clear a failed world's remains, then back to the start. */
  private async abandonRuin(): Promise<void> {
    try {
      await this.mm.ctx.worlds.remove(this.worldId);
    } catch (err) {
      this.phase.textContent = `The ruin would not clear — ${String(err)}`;
      return;
    }
    if (this.mm.screen === 'generating') this.mm.show('start');
  }
}
