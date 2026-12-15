import type { SceneManager } from '../core/SceneManager';
import type { UIOverlay } from './UIOverlay';
import type { WorldsAPI } from '../net/WorldsAPI';
import { followMode } from '../core/followMode';
import { worldDateKey, worldMinute } from '../core/timeBus';
import { registerZoomedLayer, unregisterZoomedLayer } from '../core/settings';

/**
 * F8 — file a bug without leaving play (backend/bug_report.py is the other
 * half; .claude/skills/bug-inbox triages what lands).
 *
 * The order is the whole point: the key asks the BACKEND to grab the screen
 * first (the game runs in a browser --app window, which cannot screenshot its
 * own DOM without a permission prompt), and only then opens the box — so the
 * shot shows the bug, not the report form. Submit writes one folder under
 * bugs/inbox/ with the words, the shot, the logs to the keypress, and what
 * this module has been quietly recording since boot: the last console lines
 * and the last fetches, both frozen at the keypress.
 *
 * Installed FIRST in boot(), before anything else registers a key listener:
 * MenuManager's window-capture Escape opens PAUSE, and same-phase listeners
 * run in registration order, so ours must come first to own Escape while the
 * box is up. From the keypress until the box closes every key event is
 * stopped at window capture — the game sees none of them — and typing still
 * works, because stopping propagation never cancels the textarea's default
 * action.
 *
 * The shot in the box is a drawing surface (pen or box, red or yellow): the
 * marks travel as 0..1 coordinates and the backend burns them into a copy of
 * the full-resolution shot, screen_marked.png, beside the clean screen.png.
 *
 * While the box is up the world HOLDS, by the pause menu's own switch:
 * body.menu-open freezes the idle pulse, the grounds and parley drips and the
 * span's stepping. The player is reporting, not playing.
 */

const HOTKEY = 'F8';
const CONSOLE_MAX = 300;
const CALLS_MAX = 60;
const LINE_MAX = 1200;
const SNAP_TIMEOUT_MS = 3000;
const QUEUE_KEY = 'sovereign.bugQueue';
// 'Request' is not a bug at all: an idea or a design ask, kept apart at triage.
const SEVERITIES = ['Request', 'Annoyance', 'Broken', 'Blocker'] as const;

interface ConsoleLine { t: string; level: string; msg: string }
interface CallLine {
  t: string; method: string; url: string; status?: number; ms?: number; error?: string; body?: string;
}
interface Attached {
  sm: SceneManager;
  ui: UIOverlay;
  worlds: WorldsAPI;
  base: string;
  engine: string;
}
interface Queued { description: string; severity: string; client: Record<string, unknown> }

/** A stroke or box the player drew on the shot, in 0..1 image coordinates
 *  (bug_report.Mark: the backend burns it into the full-resolution PNG). */
interface Mark { tool: 'pen' | 'box'; color: string; points: [number, number][] }
const INKS = ['#ff3b30', '#ffd60a'] as const;

/** What the keypress froze: the game's state and the two rings. */
interface Frozen {
  state: Record<string, unknown>;
  console: ConsoleLine[];
  calls: CallLine[];
}

function stamp(): string {
  const d = new Date();
  const p = (n: number, w = 2): string => String(n).padStart(w, '0');
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}.${p(d.getMilliseconds(), 3)}`;
}

function fmtArg(a: unknown): string {
  if (typeof a === 'string') return a;
  if (a instanceof Error) return a.stack ?? `${a.name}: ${a.message}`;
  try {
    return JSON.stringify(a) ?? String(a);
  } catch {
    return String(a);
  }
}

function clip(s: string, n = LINE_MAX): string {
  return s.length > n ? `${s.slice(0, n)}… (+${s.length - n})` : s;
}

function scrubText(s: string): string {
  return s
    .replace(/\b(?:sk|ak)-[A-Za-z0-9_-]{12,}\b/g, '[redacted:key]')
    .replace(/\b(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}/gi, '$1[redacted]')
    .replace(/\b(x-api-key\s*[:=]\s*)[^\s"',}]+/gi, '$1[redacted]')
    .replace(/("(?:api[_-]?key|x-api-key|key|token|secret)"\s*:\s*")[^"]*"/gi, '$1[redacted]"');
}

function esc(s: string): string {
  const d = document.createElement('div');
  d.textContent = s;
  return d.innerHTML;
}

const isError = (l: ConsoleLine): boolean => l.level === 'error' || l.level === 'uncaught' || l.level === 'rejection';
const isFailed = (c: CallLine): boolean => !!c.error || (c.status ?? 0) >= 400;

export class BugReporter {
  private readonly consoleRing: ConsoleLine[] = [];
  private readonly callRing: CallLine[] = [];
  /** Keys physically down right now — released for the game at F8 (below). */
  private readonly held = new Set<string>();
  private ctx: Attached | null = null;
  private veil: HTMLElement | null = null;
  /** F8 pressed, snap in flight, box not yet up: keys are already ours. */
  private opening = false;
  /** Escape during `opening`: drop the box when the snap lands. */
  private cancelled = false;
  private submitting = false;
  private flushing = false;
  private snapId = '';
  private severity = '';
  private worldName = '';
  private frozen: Frozen = { state: {}, console: [], calls: [] };
  /** Did WE set body.menu-open (so ours to clear)? A box opened over the
   *  pause menu must not unpause the world when it closes. */
  private ownsHold = false;
  private prevFocus: HTMLElement | null = null;
  private marks: Mark[] = [];
  /** The stroke whose pointer is still down (it is also the last of `marks`). */
  private live: Mark | null = null;
  private tool: Mark['tool'] = 'pen';
  private ink: string = INKS[0];
  private inkObserver: ResizeObserver | null = null;

  constructor() {
    this.recordConsole();
    this.recordFetch();
    window.addEventListener('keydown', this.onKey, true);
    window.addEventListener('keyup', this.onKeyUp, true);
    window.addEventListener('keypress', this.swallow, true);
    window.addEventListener('blur', () => this.held.clear());
  }

  /** The game's handles, once boot has built them. F8 before this still
   *  files — with less state. */
  attach(ctx: Attached): void {
    this.ctx = ctx;
  }

  private get ours(): boolean {
    return this.opening || !!this.veil;
  }

  // --- the recorders ------------------------------------------------------

  private push<T>(ring: T[], item: T, max: number): void {
    ring.push(item);
    if (ring.length > max) ring.splice(0, ring.length - max);
  }

  private recordConsole(): void {
    const c = console as unknown as Record<string, (...a: unknown[]) => void>;
    for (const level of ['log', 'info', 'warn', 'error'] as const) {
      const orig = c[level].bind(console);
      c[level] = (...args: unknown[]) => {
        this.push(this.consoleRing, { t: stamp(), level, msg: clip(scrubText(args.map(fmtArg).join(' '))) }, CONSOLE_MAX);
        orig(...args);
      };
    }
    window.addEventListener('error', (e) => {
      const where = e.filename ? ` @ ${e.filename}:${e.lineno}:${e.colno}` : '';
      const msg = e.error instanceof Error ? fmtArg(e.error) : `${e.message}${where}`;
      this.push(this.consoleRing, { t: stamp(), level: 'uncaught', msg: clip(scrubText(msg)) }, CONSOLE_MAX);
    });
    window.addEventListener('unhandledrejection', (e) => {
      this.push(this.consoleRing, { t: stamp(), level: 'rejection', msg: clip(scrubText(fmtArg(e.reason))) }, CONSOLE_MAX);
    });
  }

  /** Every fetch, by wrapping window.fetch — so `window.fetch (BugReport.ts)`
   *  now heads the stack of every failed call in the console. That frame is
   *  this recorder passing the error through, never the error's cause. */
  private recordFetch(): void {
    const orig = window.fetch.bind(window);
    window.fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const raw = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
      if (raw.includes('/api/bugs/')) return orig(input, init);
      const url = raw.replace(/^https?:\/\/[^/]+/, '');
      const line: CallLine = {
        t: stamp(),
        method: init?.method ?? (input instanceof Request ? input.method : 'GET'),
        url: clip(url, 300),
      };
      // Never a key or private chat text in the call ring (or offline queue).
      if (typeof init?.body === 'string') {
        const isPost = line.method.toUpperCase() === 'POST';
        line.body = url.includes('/api/llm/key')
          ? '[redacted: API key]'
          : isPost && /^\/api\/chat(?:\/|$|\?)/.test(url)
            ? '[redacted: chat text]'
            : clip(scrubText(init.body), 400);
      }
      this.push(this.callRing, line, CALLS_MAX);
      const t0 = performance.now();
      try {
        const res = await orig(input, init);
        line.status = res.status;
        line.ms = Math.round(performance.now() - t0);
        return res;
      } catch (err) {
        line.ms = Math.round(performance.now() - t0);
        line.error = scrubText(err instanceof Error ? `${err.name}: ${err.message}` : String(err));
        throw err;
      }
    };
  }

  // --- keys ---------------------------------------------------------------

  private readonly swallow = (e: KeyboardEvent): void => {
    // isTrusted: the releases releaseHeld() hands the scene must get through.
    if (this.ours && e.isTrusted) e.stopImmediatePropagation();
  };

  private readonly onKeyUp = (e: KeyboardEvent): void => {
    this.held.delete(e.key);
    this.swallow(e);
  };

  private readonly onKey = (e: KeyboardEvent): void => {
    if (!e.repeat) this.held.add(e.key);
    if (this.ours) {
      e.stopImmediatePropagation();
      if (e.key === 'Escape') {
        e.preventDefault();
        if (this.veil) this.close();
        else this.cancelled = true;
      } else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
        e.preventDefault();
        void this.submit();
      } else if (e.key.toLowerCase() === 'z' && (e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey
        && !(e.target instanceof HTMLTextAreaElement)) {
        // Outside the text, Ctrl+Z takes back the last mark; inside, it is
        // the textarea's own undo. (Ctrl+Shift+Z is redo, never an undo.)
        e.preventDefault();
        this.undoMark();
      } else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey
        && !(e.target instanceof HTMLTextAreaElement || e.target instanceof HTMLInputElement)) {
        // Drawing took the focus out of the text: typing straight after a
        // mark goes back into it rather than nowhere. Focus moved during
        // keydown carries the character with it.
        (this.veil?.querySelector('.bug-text') as HTMLTextAreaElement | null)?.focus();
      } else if (e.key === HOTKEY) {
        e.preventDefault();
        (this.veil?.querySelector('.bug-text') as HTMLTextAreaElement | null)?.focus();
      }
      return;
    }
    if (e.key !== HOTKEY || e.repeat) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    void this.open();
  };

  /**
   * A key held through F8 (panning with W, turning with Q) never sees its
   * keyup: focus moves to the box, and the camera rig would fly on behind it
   * and after it. Hand the scene a release for each, before the box exists.
   */
  private releaseHeld(): void {
    const canvas = document.getElementById('renderCanvas');
    for (const key of [...this.held]) {
      if (key === HOTKEY) continue;
      canvas?.dispatchEvent(new KeyboardEvent('keyup', { key, bubbles: true }));
    }
    this.held.clear();
  }

  // --- the box ------------------------------------------------------------

  private base(): string {
    return this.ctx?.base ?? new URLSearchParams(location.search).get('backend') ?? 'http://127.0.0.1:8000';
  }

  private async post<T>(path: string, body: unknown, timeoutMs: number): Promise<T> {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), timeoutMs);
    try {
      const res = await fetch(`${this.base()}${path}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        signal: ctl.signal,
      });
      if (!res.ok) throw new Error(`${path} answered ${res.status}`);
      return (await res.json()) as T;
    } finally {
      clearTimeout(timer);
    }
  }

  private state(): Record<string, unknown> {
    const c = this.ctx;
    const minute = worldMinute();
    const clock = [
      worldDateKey() ?? '',
      minute === null ? '' : `${String(Math.floor(minute / 60)).padStart(2, '0')}:${String(minute % 60).padStart(2, '0')}`,
    ].filter(Boolean).join(' ');
    const loc = document.querySelector('.hud-loc') as HTMLElement | null;
    const menu = window.__sovereign?.menu?.screen?.() ?? null;
    const follow = followMode.target as unknown as { name?: string; cid?: string } | null;
    return {
      tier: c?.sm.current ?? null,
      place: loc ? [loc.textContent ?? '', loc.title].filter(Boolean).join(' — ') : null,
      clock: clock || null,
      world: this.worldName || null,
      player: c?.ui.hud.playerId ?? null,
      menu,
      parley: c ? c.ui.dialogue.isOpen : null,
      follow: follow ? `${follow.name ?? ''} (${follow.cid ?? ''})` : null,
      engine: c?.engine ?? null,
      viewport: `${innerWidth}x${innerHeight} @${devicePixelRatio}`,
    };
  }

  private async open(): Promise<void> {
    if (this.ours || this.submitting) return;
    // Freeze what the player is looking at NOW — before the box exists, and
    // before our own world lookup below lands in the call ring.
    this.frozen = { state: this.state(), console: [...this.consoleRing], calls: [...this.callRing] };
    this.prevFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    this.releaseHeld();
    this.opening = true;
    this.cancelled = false;
    let thumb = '';
    let count = 0;
    let snapErr = '';
    const worldP = this.ctx
      ? Promise.race([
          this.ctx.worlds.active().then((w) => `${w.name ?? ''} (${w.world_id ?? '?'})`),
          new Promise<string>((r) => setTimeout(() => r(''), 1500)),
        ]).catch(() => '')
      : Promise.resolve('');
    try {
      const snap = await this.post<{ snap_id: string; thumb: string; inbox_count: number }>(
        '/api/bugs/snap',
        { screen_x: screenX, screen_y: screenY, outer_w: outerWidth, outer_h: outerHeight, dpr: devicePixelRatio },
        SNAP_TIMEOUT_MS,
      );
      this.snapId = snap.snap_id;
      thumb = snap.thumb;
      count = snap.inbox_count;
    } catch (err) {
      this.snapId = '';
      snapErr = err instanceof Error ? err.message : String(err);
    }
    this.worldName = (await worldP) || this.worldName;
    this.frozen.state.world = this.worldName || null;
    this.opening = false;
    if (this.cancelled) {
      this.snapId = '';
      this.restoreFocus();
      return;
    }
    this.render(thumb, count, snapErr);
  }

  private render(thumb: string, count: number, snapErr: string): void {
    const { state, console: lines, calls } = this.frozen;
    this.severity = '';
    const errs = lines.filter(isError).length;
    const failed = calls.filter(isFailed).length;
    const ctxBits = [
      state.tier ? `<b>${esc(String(state.tier))}</b>` : '',
      state.place ? esc(String(state.place).split(' — ')[0]) : '',
      state.clock ? esc(String(state.clock)) : '',
      state.world ? esc(String(state.world)) : '',
    ].filter(Boolean);
    const errBits = [
      errs ? `<span class="bug-warn">${errs} client error${errs === 1 ? '' : 's'}</span>` : '0 client errors',
      failed ? `<span class="bug-warn">${failed} failed call${failed === 1 ? '' : 's'}</span>` : '0 failed calls',
    ];
    const queued = this.queue().length;

    const veil = document.createElement('div');
    veil.className = 'bug-veil';
    veil.innerHTML = `
      <div class="bug-box" role="dialog" aria-label="Report a bug">
        <div class="bug-head">
          <span class="bug-title">Report a bug</span>
          <span class="bug-count">${count} in the inbox${queued ? ` · ${queued} waiting to send` : ''}</span>
        </div>
        ${thumb
          ? `<div class="bug-stage"><div class="bug-shot-wrap">
               <img class="bug-shot" alt="Screenshot taken when F8 was pressed" draggable="false" src="${thumb}">
               <canvas class="bug-ink"></canvas>
             </div></div>
             <div class="bug-tools">
               <button type="button" class="bug-tool on" data-tool="pen" title="Draw freehand">✎ Pen</button>
               <button type="button" class="bug-tool" data-tool="box" title="Drag a rectangle">▭ Box</button>
               ${INKS.map((c, i) => `<button type="button" class="bug-swatch${i ? '' : ' on'}" data-ink="${c}" style="--ink:${c}" title="Ink"></button>`).join('')}
               <button type="button" class="bug-tool bug-undo" title="Undo the last mark (Ctrl+Z)">Undo</button>
               <button type="button" class="bug-tool bug-clear" title="Remove every mark">Clear</button>
               <span class="bug-tools-hint">Drag on the picture to mark the bug</span>
               <button type="button" class="bug-tool bug-enlarge">Enlarge</button>
             </div>`
          : this.snapId
            ? `<div class="bug-noshot">No screenshot — could not capture the game window just now.
               Logs and diagnostics are still attached.</div>`
            : `<div class="bug-noshot">No screenshot — the backend did not answer (${esc(snapErr)}).
               The report will be kept here and sent when it is back.</div>`}
        <div class="bug-ctx">${ctxBits.length ? `${ctxBits.join(' · ')}<br>` : ''}Attached: logs to this moment, ${errBits.join(', ')}, the last ${calls.length} calls${thumb ? ', the screenshot' : ''}.</div>
        <textarea class="bug-text" placeholder="What went wrong? What did you do, and what did you expect? (Or an idea: mark it Request.)"></textarea>
        <div class="bug-row">
          <div class="bug-sev">${SEVERITIES.map((s) => `<button type="button" data-sev="${s}">${s}</button>`).join('')}</div>
          <div class="bug-opts">
            ${thumb ? '<label class="bug-opt"><input type="checkbox" class="bug-shot-opt" checked> include screenshot</label>' : ''}
            <label class="bug-opt"><input type="checkbox" class="bug-prompts"> include recent dialogue prompts &amp; chat text</label>
          </div>
        </div>
        <div class="bug-privacy">Saved locally (and uploaded anonymously when configured — no API keys or personal files).</div>
        <div class="bug-foot">
          <span class="bug-hint">Ctrl+Enter files · Esc cancels · the world waits</span>
          <button type="button" class="bug-btn bug-cancel">Cancel</button>
          <button type="button" class="bug-btn go bug-go">File it</button>
        </div>
      </div>`;
    document.body.appendChild(veil);
    registerZoomedLayer(veil);
    this.veil = veil;
    // bug-open lifts the game's own Cut/Copy/Paste menu (textMenu.ts, z 60)
    // above the veil, so a right-click in the box is not an invisible menu.
    document.body.classList.add('bug-open');
    this.ownsHold = !document.body.classList.contains('menu-open');
    if (this.ownsHold) document.body.classList.add('menu-open');

    const text = veil.querySelector('.bug-text') as HTMLTextAreaElement;
    veil.addEventListener('pointerdown', (e) => {
      // A stray click beside the box must not throw away what was typed.
      if (e.target === veil && !text.value.trim() && !this.marks.length) this.close();
    });
    if (thumb) {
      this.wireInk(veil);
      const shotOpt = veil.querySelector('.bug-shot-opt') as HTMLInputElement | null;
      const stage = veil.querySelector('.bug-stage') as HTMLElement | null;
      shotOpt?.addEventListener('change', () => stage?.classList.toggle('bug-shot-off', !shotOpt.checked));
    }
    veil.querySelectorAll<HTMLButtonElement>('.bug-sev button').forEach((b) =>
      b.addEventListener('click', () => {
        this.severity = this.severity === b.dataset.sev ? '' : (b.dataset.sev ?? '');
        veil.querySelectorAll<HTMLButtonElement>('.bug-sev button').forEach((o) =>
          o.classList.toggle('on', o.dataset.sev === this.severity),
        );
      }),
    );
    veil.querySelector('.bug-cancel')?.addEventListener('click', () => this.close());
    veil.querySelector('.bug-go')?.addEventListener('click', () => void this.submit());
    text.focus();
  }

  // --- marking the shot ---------------------------------------------------

  private wireInk(veil: HTMLElement): void {
    this.marks = [];
    this.tool = 'pen';
    this.ink = INKS[0];
    const box = veil.querySelector('.bug-box') as HTMLElement;
    const img = veil.querySelector('.bug-shot') as HTMLImageElement;
    const canvas = veil.querySelector('.bug-ink') as HTMLCanvasElement;
    this.live = null;

    // Normalised against the canvas's own on-screen rect: clientX and the
    // rect are in the same space whatever the UI zoom, so a mark lands where
    // the pointer was at 80% and at 200% alike.
    const at = (e: PointerEvent): [number, number] => {
      const r = canvas.getBoundingClientRect();
      const nx = (e.clientX - r.left) / (r.width || 1);
      const ny = (e.clientY - r.top) / (r.height || 1);
      return [Math.min(1, Math.max(0, nx)), Math.min(1, Math.max(0, ny))];
    };
    // One stroke at a time, owned by the pointer that began it: a second
    // finger or a palm on a touch screen must not weave into it.
    let activeId: number | null = null;
    canvas.addEventListener('pointerdown', (e) => {
      if (e.button !== 0 || this.live || this.submitting) return;
      e.preventDefault();
      // Drawing takes the focus out of the text, so the next Ctrl+Z undoes
      // the mark rather than the typing (and typing re-focuses it: onKey).
      if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
      canvas.setPointerCapture(e.pointerId);
      activeId = e.pointerId;
      const p = at(e);
      this.live = { tool: this.tool, color: this.ink, points: this.tool === 'box' ? [p, p] : [p] };
      this.marks.push(this.live);
      this.drawInk();
    });
    canvas.addEventListener('pointermove', (e) => {
      const live = this.live;
      if (!live || e.pointerId !== activeId) return;
      const p = at(e);
      if (live.tool === 'box') live.points[1] = p;
      else {
        // Pointer samples arrive at the display's rate: keep one per ~pixel
        // of the shot so a long scribble stays a small payload.
        const [lx, ly] = live.points[live.points.length - 1];
        if (Math.hypot(p[0] - lx, p[1] - ly) < 0.0012) return;
        live.points.push(p);
      }
      this.drawInk();
    });
    const finish = (e: PointerEvent): void => {
      if (e.pointerId !== activeId) return;
      activeId = null;
      this.endStroke();
    };
    canvas.addEventListener('pointerup', finish);
    canvas.addEventListener('pointercancel', finish);
    // Alt-Tab or the Windows key mid-drag drops the capture with no pointerup:
    // without this the stroke would follow a bare hover on the way back.
    canvas.addEventListener('lostpointercapture', finish);
    // A tool button keeps no focus, or the next Space would press it again.
    veil.querySelectorAll<HTMLButtonElement>('.bug-tools button').forEach((b) =>
      b.addEventListener('pointerdown', (e) => e.preventDefault()),
    );

    veil.querySelectorAll<HTMLButtonElement>('.bug-tool[data-tool]').forEach((b) =>
      b.addEventListener('click', () => {
        this.tool = b.dataset.tool as Mark['tool'];
        veil.querySelectorAll('.bug-tool[data-tool]').forEach((o) => o.classList.toggle('on', o === b));
      }),
    );
    veil.querySelectorAll<HTMLButtonElement>('.bug-swatch').forEach((b) =>
      b.addEventListener('click', () => {
        this.ink = b.dataset.ink ?? INKS[0];
        veil.querySelectorAll('.bug-swatch').forEach((o) => o.classList.toggle('on', o === b));
      }),
    );
    veil.querySelector('.bug-undo')?.addEventListener('click', () => this.undoMark());
    veil.querySelector('.bug-clear')?.addEventListener('click', () => {
      if (this.submitting) return;
      this.live = null;
      this.marks = [];
      this.drawInk();
    });
    const enlarge = veil.querySelector('.bug-enlarge') as HTMLButtonElement;
    enlarge.addEventListener('click', () => {
      const big = box.classList.toggle('big-shot');
      enlarge.textContent = big ? 'Shrink' : 'Enlarge';
    });
    // The canvas follows the picture's size (load, Enlarge, a window resize)
    // and redraws from the marks, which never depend on it.
    this.inkObserver = new ResizeObserver(() => this.drawInk());
    this.inkObserver.observe(img);
  }

  /** Close the stroke in hand. A box that is only a click is a slip, not a
   *  mark — dropped only if it is still the last mark (an undo mid-drag may
   *  already have taken it, and must not cost the mark before it too). */
  private endStroke(): void {
    const live = this.live;
    if (!live) return;
    this.live = null;
    if (live.tool === 'box' && this.marks[this.marks.length - 1] === live) {
      const [[x0, y0], [x1, y1]] = live.points;
      if (Math.abs(x1 - x0) < 0.005 && Math.abs(y1 - y0) < 0.005) this.marks.pop();
    }
    this.drawInk();
  }

  private undoMark(): void {
    if (this.submitting) return;
    if (this.marks[this.marks.length - 1] === this.live) this.live = null;
    this.marks.pop();
    this.drawInk();
  }

  private drawInk(): void {
    const canvas = this.veil?.querySelector('.bug-ink') as HTMLCanvasElement | null;
    if (!canvas) return;
    const r = canvas.getBoundingClientRect();
    const w = Math.max(1, Math.round(r.width * devicePixelRatio));
    const h = Math.max(1, Math.round(r.height * devicePixelRatio));
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }
    const g = canvas.getContext('2d');
    if (!g) return;
    g.clearRect(0, 0, w, h);
    // The same proportion bug_report._draw_marks uses on the full shot.
    g.lineWidth = Math.max(2, Math.max(w, h) / 450);
    g.lineCap = 'round';
    g.lineJoin = 'round';
    for (const m of this.marks) {
      g.strokeStyle = m.color;
      g.fillStyle = m.color;
      const pts = m.points.map(([x, y]) => [x * w, y * h] as const);
      if (m.tool === 'box') {
        const [[x0, y0], [x1, y1]] = [pts[0], pts[pts.length - 1]];
        g.strokeRect(Math.min(x0, x1), Math.min(y0, y1), Math.abs(x1 - x0), Math.abs(y1 - y0));
      } else if (pts.length === 1) {
        g.beginPath();
        g.arc(pts[0][0], pts[0][1], g.lineWidth, 0, Math.PI * 2);
        g.fill();
      } else {
        g.beginPath();
        g.moveTo(pts[0][0], pts[0][1]);
        for (const [x, y] of pts.slice(1)) g.lineTo(x, y);
        g.stroke();
      }
    }
  }

  private close(): void {
    // Mid-submit the report is already on its way; the box goes when it lands.
    if (this.submitting || !this.veil) return;
    this.inkObserver?.disconnect();
    this.inkObserver = null;
    this.marks = [];
    this.live = null;
    unregisterZoomedLayer(this.veil);
    this.veil.remove();
    this.veil = null;
    this.snapId = '';
    document.body.classList.remove('bug-open');
    if (this.ownsHold && !window.__sovereign?.menu?.screen?.()) document.body.classList.remove('menu-open');
    this.ownsHold = false;
    this.restoreFocus();
  }

  private restoreFocus(): void {
    const el = this.prevFocus?.isConnected ? this.prevFocus : document.getElementById('renderCanvas');
    el?.focus();
    this.prevFocus = null;
  }

  private clientPayload(): Record<string, unknown> {
    return {
      state: this.frozen.state,
      console: this.frozen.console,
      calls: this.frozen.calls,
      url: location.href,
      userAgent: navigator.userAgent,
      filedAt: new Date().toISOString(),
    };
  }

  private async submit(): Promise<void> {
    const veil = this.veil;
    if (!veil || this.submitting) return;
    this.endStroke(); // Ctrl+Enter mid-drag: close the stroke (and drop a slip) first
    const text = (veil.querySelector('.bug-text') as HTMLTextAreaElement).value;
    const includePrompts = (veil.querySelector('.bug-prompts') as HTMLInputElement).checked;
    const shotOpt = veil.querySelector('.bug-shot-opt') as HTMLInputElement | null;
    const includeScreenshot = shotOpt ? shotOpt.checked : true;
    const go = veil.querySelector('.bug-go') as HTMLButtonElement;
    const client = this.clientPayload();
    this.submitting = true;
    go.disabled = true;
    go.textContent = 'Filing…';
    let filed: { path: string; inbox_count: number; uploaded?: boolean } | null = null;
    let failure = '';
    try {
      filed = await this.post<{ path: string; inbox_count: number; uploaded?: boolean }>(
        '/api/bugs/submit',
        {
          snap_id: this.snapId, description: text, severity: this.severity,
          include_prompts: includePrompts, include_screenshot: includeScreenshot, client,
          marks: includeScreenshot ? this.marks.filter((m) => m.points.length) : [],
        },
        30_000,
      );
    } catch (err) {
      // The backend being down IS a bug worth filing: keep it, send it later.
      this.enqueue({ description: text, severity: this.severity, client });
      failure = err instanceof Error ? err.message : String(err);
    }
    this.submitting = false;
    this.close();
    if (filed) {
      const how = filed.uploaded ? 'Filed & uploaded' : 'Filed locally';
      this.toast(`${how} · ${filed.path.split('/').pop()} · ${filed.inbox_count} in the inbox`);
      void this.flushQueue();
    } else {
      this.toast(`Backend unreachable — kept, will send with the next report (${failure})`, true);
    }
  }

  // --- the offline queue --------------------------------------------------

  private queue(): Queued[] {
    try {
      const raw = localStorage.getItem(QUEUE_KEY);
      return raw ? (JSON.parse(raw) as Queued[]) : [];
    } catch {
      return [];
    }
  }

  private enqueue(q: Queued): void {
    try {
      const clean: Queued = { ...q, description: scrubText(q.description) };
      localStorage.setItem(QUEUE_KEY, scrubText(JSON.stringify([...this.queue(), clean].slice(-10))));
    } catch {
      /* storage blocked or full: the toast already said it was not sent */
    }
  }

  /** Send what an earlier outage kept, in the background after a report
   *  that got through. */
  private async flushQueue(): Promise<void> {
    if (this.flushing) return;
    this.flushing = true;
    const q = this.queue();
    let sent = 0;
    for (const item of q) {
      try {
        await this.post('/api/bugs/submit', { snap_id: '', include_prompts: false, include_screenshot: false, ...item }, 30_000);
        sent++;
      } catch {
        break;
      }
    }
    try {
      if (sent) localStorage.setItem(QUEUE_KEY, JSON.stringify(this.queue().slice(sent)));
    } catch {
      /* ignore */
    }
    this.flushing = false;
    if (sent) setTimeout(() => this.toast(`Also sent ${sent} report${sent === 1 ? '' : 's'} kept during an outage`), 1200);
  }

  private toast(text: string, bad = false): void {
    const el = document.createElement('div');
    el.className = `bug-toast${bad ? ' bad' : ''}`;
    el.textContent = text;
    document.body.appendChild(el);
    registerZoomedLayer(el);
    setTimeout(() => (el.style.opacity = '0'), bad ? 6000 : 3000);
    setTimeout(() => {
      unregisterZoomedLayer(el);
      el.remove();
    }, bad ? 6500 : 3500);
  }
}
