/**
 * TokenMeter — the debug-mode readout of what the local model is doing, top
 * right (user, 2026-10-31: "a small toks speed checker in the top right ...
 * when debug mode is on", to see a slow 8 GB card struggle in the moment).
 *
 * One slim pill. Per llama-server slot it says idle / reading the prompt (and
 * for how long) / writing at N tok/s / stalled (busy, no new token for 3 s+),
 * and after it the speed the last prompt was READ at. The numbers come from
 * GET /api/perf/llm (backend/llm_meter_api.py), which only relays llama's own
 * counters; the rates are worked out here from two reads, divided by the
 * SERVER's clock so a late poll does not fake a slowdown.
 *
 * Gates entirely on `settings.current.debugDossier`, like IdleMonitor: off
 * means hidden and no polling. Polling also stops while the tab is hidden.
 */
import { settings } from '../core/settings';
import type { BackendAPI, LlmMeterSample } from '../net/BackendAPI';

const POLL_MS = 1000;
/** Busy and writing, but no new token for this long: call it stalled. */
const STALL_S = 3;

interface SlotView {
  decoded: number;
  busy: boolean;
  /** smoothed tokens/s while writing */
  rate: number;
  /** server time the slot was first seen busy on its current task */
  busySince: number;
  /** server time `decoded` last moved */
  movedAt: number;
}

function el(tag: string, cls?: string, text?: string): HTMLElement {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
}

function fmtRate(r: number): string {
  return r >= 100 ? r.toFixed(0) : r.toFixed(1);
}

export class TokenMeter {
  private readonly pill: HTMLElement;
  private readonly total: HTMLElement;
  private readonly slotsEl: HTMLElement;
  private readonly promptEl: HTMLElement;

  private api: BackendAPI | null = null;
  private timer: number | undefined;
  private inFlight = false;

  private prevT = 0;
  private prevPrompt: { tokens: number; seconds: number } | null = null;
  private lastPromptRate: number | null = null;
  private lastPromptTokens = 0;
  private readonly slots = new Map<number, SlotView>();

  constructor(root: HTMLElement) {
    this.pill = el('div', 'tok-meter');
    this.total = el('span', 'tok-meter-total', '—');
    this.slotsEl = el('span', 'tok-meter-slots');
    this.promptEl = el('span', 'tok-meter-prompt');
    this.pill.append(el('span', 'tok-meter-label', 'Model'), this.total, this.slotsEl, this.promptEl);
    this.pill.title =
      'Debug token meter. Each slot of the local model: idle, reading its prompt (how long so far), ' +
      'writing (tokens per second), or stalled (busy but no new token for 3 s). "read" is how fast ' +
      'the last finished prompt was read, in tokens per second.';
    root.appendChild(this.pill);

    window.addEventListener('sovereign:settings', () => this.sync());
    document.addEventListener('visibilitychange', () => this.sync());
    this.sync();
  }

  /** Wire the backend and begin (if debug is already on). */
  connect(api: BackendAPI): void {
    this.api = api;
    this.sync();
  }

  private sync(): void {
    const on = settings.current.debugDossier;
    this.pill.style.display = on ? 'flex' : 'none';
    if (on && this.api && !document.hidden) this.start();
    else this.stop();
  }

  private start(): void {
    if (this.timer !== undefined) return;
    this.timer = window.setInterval(() => void this.poll(), POLL_MS);
    void this.poll();
  }

  private stop(): void {
    if (this.timer !== undefined) window.clearInterval(this.timer);
    this.timer = undefined;
  }

  private async poll(): Promise<void> {
    if (!this.api || this.inFlight) return;
    this.inFlight = true;
    try {
      this.take(await this.api.perfLlm());
    } catch {
      this.offline('backend not answering');
    } finally {
      this.inFlight = false;
    }
  }

  private offline(why: string): void {
    this.total.textContent = '—';
    this.slotsEl.textContent = why;
    this.promptEl.textContent = '';
    this.pill.classList.remove('tok-meter-stalled');
    this.slots.clear();
    this.prevT = 0;
    this.prevPrompt = null;
  }

  private take(s: LlmMeterSample): void {
    if (!s.ok || s.t == null) {
      this.offline(s.why || 'no model');
      return;
    }
    const t = s.t;
    const dt = this.prevT ? t - this.prevT : 0;

    // --- slots --------------------------------------------------------------
    const seen = new Set<number>();
    for (const x of s.slots || []) {
      seen.add(x.id);
      const v = this.slots.get(x.id);
      if (!v || !x.busy) {
        this.slots.set(x.id, { decoded: x.decoded, busy: x.busy, rate: 0, busySince: t, movedAt: t });
        continue;
      }
      if (!v.busy || x.decoded < v.decoded) {
        // a new task on this slot: start its clocks afresh
        Object.assign(v, { decoded: x.decoded, busy: true, rate: 0, busySince: t, movedAt: t });
        continue;
      }
      const d = x.decoded - v.decoded;
      if (d > 0) {
        const inst = dt > 0 ? d / dt : 0;
        // light smoothing; the first moving read takes the raw value
        v.rate = v.rate > 0 ? v.rate * 0.5 + inst * 0.5 : inst;
        v.movedAt = t;
      } else if (x.decoded > 0 && t - v.movedAt >= STALL_S) {
        v.rate = 0;
      }
      v.decoded = x.decoded;
    }
    for (const id of [...this.slots.keys()]) if (!seen.has(id)) this.slots.delete(id);

    // --- prompt reading speed (totals move once per finished prompt) --------
    const p = s.prompt;
    if (p && this.prevPrompt && p.tokens > this.prevPrompt.tokens) {
      const dTok = p.tokens - this.prevPrompt.tokens;
      const dSec = p.seconds - this.prevPrompt.seconds;
      if (dSec > 0) {
        this.lastPromptRate = dTok / dSec;
        this.lastPromptTokens = dTok;
      }
    }
    this.prevPrompt = p ?? null;
    this.prevT = t;

    this.render(t, p != null);
  }

  private render(t: number, haveMetrics: boolean): void {
    let sum = 0;
    let stalled = false;
    let reading = false;
    const parts: string[] = [];
    const ids = [...this.slots.keys()].sort((a, b) => a - b);
    for (const id of ids) {
      const v = this.slots.get(id)!;
      let what: string;
      if (!v.busy) what = 'idle';
      else if (v.decoded === 0) {
        what = `reading ${Math.round(t - v.busySince)}s`;
        reading = true;
      }
      else if (t - v.movedAt >= STALL_S) {
        what = `STALLED ${Math.round(t - v.movedAt)}s`;
        stalled = true;
      } else {
        what = `${fmtRate(v.rate)} t/s`;
        sum += v.rate;
      }
      parts.push(`S${id} ${what}`);
    }
    this.total.textContent = sum > 0 ? `${fmtRate(sum)} tok/s` : stalled ? 'stalled' : reading ? 'reading' : 'idle';
    this.slotsEl.textContent = parts.join(' · ');
    this.promptEl.textContent = !haveMetrics
      ? 'read —'
      : this.lastPromptRate == null
        ? 'read —'
        : `read ${fmtRate(this.lastPromptRate)} t/s (${this.lastPromptTokens})`;
    this.pill.classList.toggle('tok-meter-stalled', stalled);
  }
}
