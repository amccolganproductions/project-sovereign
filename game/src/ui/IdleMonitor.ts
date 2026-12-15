/**
 * IdleMonitor — the developer's window onto the actor loop. When "Debug mode"
 * is on it surfaces a live stream of what the background souls are DECIDING to
 * do (intent, target, outcome, their own reasoning, the note they leave
 * themselves, any rolled attempt) and offers a Pause button that freezes the
 * whole household server-side so the log can be read at leisure.
 *
 * It gates entirely on `settings.current.debugDossier`: off means no window,
 * no chip, and no polling. It only ever calls two read-only-ish endpoints
 * (`/api/idle/log`, `/api/idle/pause`) and never advances the clock.
 */
import { settings } from '../core/settings';
import type { BackendAPI, IdleDecision } from '../net/BackendAPI';
import { zoomOf } from './uiZoom';
import { zFloat, type ZHandle } from './zorder';

const OPEN_KEY = 'sovereign:idlemon-open';
const POLL_MS = 2500;
const MAX_ROWS = 400;

/**
 * How much of a soul's line the row DRAWS. The trim belongs here and nowhere
 * else: the server sends the whole line (idle_engine._log_lane) so the row's
 * tooltip can carry it in full. Trimming it upstream — which the scene and
 * door lanes used to do at 180 — made a line read as cut off mid-word AND put
 * the same stump on the hover, with the rest of her words lost for good.
 */
const DOING_CLAMP = 180;

/** Small DOM helper (this layer builds raw nodes, like UIOverlay). */
function el(tag: string, cls?: string, text?: string): HTMLElement {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}

/** Trim for the eye, on a word boundary where one is near, marked with `…`. */
function clamp(text: string, max: number): string {
  const s = text.trim();
  if (s.length <= max) return s;
  const cut = s.slice(0, max);
  const sp = cut.lastIndexOf(' ');
  return `${(sp > max * 0.6 ? cut.slice(0, sp) : cut).trimEnd()}…`;
}

export class IdleMonitor {
  private readonly win: HTMLElement;
  private readonly chip: HTMLElement;
  private readonly body: HTMLElement;
  private readonly status: HTMLElement;
  private readonly pauseBtn: HTMLButtonElement;
  private readonly empty: HTMLElement;

  private api: BackendAPI | null = null;
  private readonly z: ZHandle;
  private open: boolean;
  private paused = false;
  private sinceSeq = 0;
  private rows = 0;
  private pollTimer: number | undefined;
  private polling = false;

  constructor(root: HTMLElement) {
    this.open = localStorage.getItem(OPEN_KEY) !== 'chip';

    // --- the collapsed launcher chip ------------------------------------
    this.chip = el('button', 'idle-mon-chip');
    this.chip.append(el('span', 'idle-mon-chip-dot'), el('span', undefined, 'Idle engine'));
    this.chip.title = 'Open the idle-engine monitor';
    this.chip.addEventListener('click', () => this.setOpen(true));
    root.appendChild(this.chip);

    // --- the window ------------------------------------------------------
    this.win = el('div', 'idle-mon');

    const head = el('div', 'idle-mon-head');
    head.append(el('div', 'idle-mon-title', 'Idle engine'));
    const actions = el('div', 'idle-mon-actions');
    this.pauseBtn = el('button', 'idle-mon-btn idle-mon-pause', 'Pause') as HTMLButtonElement;
    this.pauseBtn.addEventListener('click', () => void this.togglePause());
    const minBtn = el('button', 'idle-mon-btn', '—') as HTMLButtonElement;
    minBtn.title = 'Collapse';
    minBtn.addEventListener('click', () => this.setOpen(false));
    actions.append(this.pauseBtn, minBtn);
    head.append(actions);
    this.makeDraggable(head);

    this.body = el('div', 'idle-mon-body');
    this.empty = el('div', 'idle-mon-empty', 'Waiting for the household to stir…');
    this.body.appendChild(this.empty);

    this.status = el('div', 'idle-mon-foot');

    this.win.append(head, this.body, this.status);
    root.appendChild(this.win);
    this.z = zFloat(this.win);

    window.addEventListener('sovereign:settings', () => this.syncDebug());
    this.render();
  }

  /** Wire the backend and begin (if debug is already on). */
  connect(api: BackendAPI): void {
    this.api = api;
    this.syncDebug();
  }

  /** Show/hide everything against the live debug-mode setting. */
  private syncDebug(): void {
    if (settings.current.debugDossier) this.render();
    else this.hideAll();
  }

  private hideAll(): void {
    this.win.style.display = 'none';
    this.chip.style.display = 'none';
    document.body.classList.remove('idle-mon-chip-up', 'idle-mon-open');
    this.stopPolling();
    this.resumeIfPaused();
  }

  /** Never leave the household frozen behind a hidden monitor: any exit from
   *  the open+debug state thaws the engine. The dev re-pauses if they mean to. */
  private resumeIfPaused(): void {
    if (!this.paused || !this.api) return;
    this.setPausedUI(false);
    void this.api.idlePause(false).catch(() => {
      /* backend asleep — it starts unpaused anyway */
    });
  }

  private setOpen(open: boolean): void {
    this.open = open;
    if (open) this.z.raise();
    try {
      localStorage.setItem(OPEN_KEY, open ? 'open' : 'chip');
    } catch {
      /* storage denied — the in-memory state still applies */
    }
    this.render();
  }

  /** Reconcile visibility + polling to (debug, open) state. */
  private render(): void {
    if (!settings.current.debugDossier) {
      this.hideAll();
      return;
    }
    this.win.style.display = this.open ? 'flex' : 'none';
    this.chip.style.display = this.open ? 'none' : 'flex';
    // The chip shares the top-left corner with the muster card; while it is
    // up, the card steps down below it, and while the monitor itself is open
    // the card stands to its right (theme.css, beside .muster-panel).
    document.body.classList.toggle('idle-mon-chip-up', !this.open);
    document.body.classList.toggle('idle-mon-open', this.open);
    if (this.open) {
      this.startPolling();
    } else {
      this.stopPolling();
      this.resumeIfPaused(); // a collapsed monitor must not hide a frozen world
    }
  }

  private startPolling(): void {
    if (this.polling) return;
    this.polling = true;
    const loop = (): void => {
      if (!this.polling) return;
      void this.poll().finally(() => {
        if (this.polling) this.pollTimer = window.setTimeout(loop, POLL_MS);
      });
    };
    loop();
  }

  private stopPolling(): void {
    this.polling = false;
    window.clearTimeout(this.pollTimer);
  }

  private async poll(): Promise<void> {
    if (!this.api) return;
    try {
      const res = await this.api.idleLog(this.sinceSeq);
      this.sinceSeq = res.seq;
      this.setPausedUI(res.paused);
      for (const d of res.entries) this.addRow(d);
      if (this.rows === 0) {
        this.setEmpty(
          'No decisions yet — the background souls only stir inside a ' +
            'populated castle, and never in the dead of night (they sleep). ' +
            'Enter a keep by day and give it a few seconds.',
          false,
        );
      }
      this.updateStatus();
    } catch (e) {
      // A silent poll failure is exactly what made this look broken. Say why.
      const msg = String((e as { message?: unknown })?.message ?? e);
      if (/HTTP 404/.test(msg)) {
        this.setEmpty(
          'The backend has no /api/idle/log route — it is running older code. ' +
            'Restart the backend (Stop Game.bat → Start Game.bat, or close the ' +
            '“Sovereign - Backend” window and relaunch) to load the idle monitor.',
          true,
        );
      } else if (this.rows === 0) {
        this.setEmpty('Backend unreachable — is it awake?', true);
      }
    }
  }

  /** Message shown while no decisions have streamed in — real rows win. */
  private setEmpty(msg: string, warn: boolean): void {
    if (this.rows > 0) return;
    if (!this.empty.parentElement) this.body.appendChild(this.empty);
    this.empty.textContent = msg;
    this.empty.classList.toggle('idle-mon-warn', warn);
  }

  private setPausedUI(paused: boolean): void {
    this.paused = paused;
    this.pauseBtn.textContent = paused ? 'Resume' : 'Pause';
    this.pauseBtn.classList.toggle('is-paused', paused);
    this.win.classList.toggle('is-paused', paused);
  }

  private async togglePause(): Promise<void> {
    if (!this.api) return;
    const want = !this.paused;
    this.setPausedUI(want); // optimistic
    try {
      const res = await this.api.idlePause(want);
      this.setPausedUI(res.paused);
    } catch {
      this.setPausedUI(!want); // roll back on failure
    }
    this.updateStatus();
  }

  /** Prepend one decision — newest sits at the top, no scrolling needed. */
  private addRow(d: IdleDecision): void {
    if (this.empty.parentElement) this.empty.remove();

    const row = el('div', 'idle-row');
    if (/lost|knock|fail|silence|deferred|brood/.test(d.applied)) {
      row.classList.add('idle-row-quiet');
    }
    if (d.kind) row.classList.add('idle-row-lane'); // hunt steps, scene lines

    const head = el('div', 'idle-row-head');
    head.append(el('span', 'idle-name', d.name));
    const intent = el('span', 'idle-intent', d.intent.replace(/_/g, ' '));
    head.append(intent);
    if (d.target) head.append(el('span', 'idle-target', `→ ${d.target}`));
    if (d.room) head.append(el('span', 'idle-room', `@ ${d.room}`));
    head.append(el('span', 'idle-clock', (d.clock.split(' ')[1] ?? d.clock)));
    row.append(head);

    // Clamped for the row; the untrimmed text goes on the tooltip below.
    if (d.doing) row.append(el('div', 'idle-doing', `⚡ ${clamp(d.doing, DOING_CLAMP)}`));
    // bf1107b P5 (user 11-07: "show actions as well (do they actually do
    // actions?)"): the deeds a scene line carried, one small tag each, under
    // the line. Each tag is clamped for the eye; the tooltip has them whole.
    const acts = (d.acts ?? []).filter((a) => a && a.trim());
    if (acts.length) {
      const box = el('div', 'idle-acts');
      for (const a of acts) {
        const tag = el('span', 'idle-act', clamp(a, 60));
        if (/\((barred|dropped|could not be done|none moved)\)$|^declines\b/.test(a)) {
          tag.classList.add('idle-act-no');
        }
        box.append(tag);
      }
      row.append(box);
    }
    if (d.reasoning) row.append(el('div', 'idle-reason', `“${d.reasoning}”`));

    const meta: string[] = [];
    // A decision's outcome always shows (Argon r2: it was hidden whenever it
    // equalled the intent, so "talk => talk" read as no result at all); a
    // lane row shows it only when it says more than its kind.
    if (d.applied && (!d.kind || d.applied !== d.intent)) meta.push(`⇒ ${d.applied.replace(/_/g, ' ')}`);
    if (d.challenge) meta.push(`🎲 ${d.challenge}`);
    if (d.note) meta.push(`✎ ${d.note}`);
    if (meta.length) row.append(el('div', 'idle-meta', meta.join('   ·   ')));

    const fullText = [
      `${d.name} (${d.intent.replace(/_/g, ' ')}) ${d.target ? `→ ${d.target}` : ''}`,
      d.room ? `Location: ${d.room}` : null,
      d.doing ? `Action: ${d.doing}` : null,
      acts.length ? `Deeds: ${acts.join('; ')}` : null,
      d.reasoning ? `Thought: “${d.reasoning}”` : null,
      d.note ? `Note: ${d.note}` : null,
      d.applied ? `Result: ${d.applied}` : null,
    ].filter(Boolean).join('\n');
    row.title = fullText;

    this.body.prepend(row);
    this.rows++;
    while (this.rows > MAX_ROWS && this.body.lastElementChild) {
      this.body.lastElementChild.remove();
      this.rows--;
    }
  }

  private updateStatus(): void {
    const n = this.rows;
    const label = this.paused
      ? 'PAUSED — the household is held'
      : n === 0
        ? 'live — no decisions yet'
        : `live · ${n} decision${n === 1 ? '' : 's'}`;
    this.status.textContent = label;
  }

  /** Drag the window by its header (kept within the viewport). */
  private makeDraggable(handle: HTMLElement): void {
    handle.style.cursor = 'move';
    let sx = 0;
    let sy = 0;
    let ox = 0;
    let oy = 0;
    const onMove = (e: PointerEvent): void => {
      // Every term here is a REAL screen pixel — the grab point, the pointer,
      // the rect the drag started from — and `left` is written in the box's
      // own units, which `#ui { zoom }` scales. So at 130% the panel jumped on
      // grab and then ran ahead of the cursor. Same law as the right-click
      // menu and the face-pips: divide the zoom back out (see uiZoom).
      const z = zoomOf(this.win);
      const x = Math.max(4, Math.min(window.innerWidth - 80, ox + e.clientX - sx) / z);
      const y = Math.max(4, Math.min(window.innerHeight - 40, oy + e.clientY - sy) / z);
      this.win.style.left = `${x}px`;
      this.win.style.top = `${y}px`;
      this.win.style.right = 'auto';
      this.win.style.bottom = 'auto';
    };
    const onUp = (): void => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };
    handle.addEventListener('pointerdown', (e) => {
      if ((e.target as HTMLElement).tagName === 'BUTTON') return;
      const r = this.win.getBoundingClientRect();
      sx = e.clientX;
      sy = e.clientY;
      ox = r.left;
      oy = r.top;
      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
    });
  }
}
