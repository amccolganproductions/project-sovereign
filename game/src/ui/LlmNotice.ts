/**
 * LlmNotice — the one quiet, out-of-world line shown when the CLOUD model stops
 * answering (docs/api_providers_plan.md §6, A10). Without it a bad key or an
 * empty balance looked like a broken game: every soul "could not find their
 * words", council votes went silent and doors sounded empty, and the player
 * never learned why.
 *
 * It is UI, not a soul's voice (no canned speech is put in anyone's mouth) and
 * not world news (no omniscient toast about the realm): it speaks only about
 * the machine, names the cause in plain words, and points at Settings > Model.
 *
 * Polls /api/llm/status every 10 s, and only while a cloud provider is in use
 * and the tab is visible. A failure episode is shown once per its `seq`; the
 * same reason is not repeated within five minutes; the line clears when the
 * bridge records a good call after it (`cleared_at`). The parley's own stream
 * can raise it at once through `show()`. A turn's own failure (the
 * `sovereign:llm-error` event) always shows: that turn's placeholder speech is
 * suppressed, so the line is the only answer the player gets (review Neon rev2);
 * the repeat cooldown keeps only the background poll quiet.
 */
import type { BackendAPI, LlmLastError } from '../net/BackendAPI';
import { reasonWords } from './menu/ModelTab';

const POLL_MS = 10_000;
const REPEAT_MS = 5 * 60_000;

export class LlmNotice {
  private readonly line: HTMLElement;
  private api: BackendAPI | null = null;
  private timer: number | undefined;
  private provider = 'local';
  private lastSeq = 0;
  private lastShown: Record<string, number> = {};
  private hideTimer: number | undefined;

  constructor(root: HTMLElement) {
    this.line = document.createElement('div');
    this.line.className = 'llm-notice';
    this.line.hidden = true;
    root.appendChild(this.line);
    document.addEventListener('visibilitychange', () => this.sync());
    window.addEventListener('sovereign:llm-error', (e) => {
      const d = (e as CustomEvent<{ seq: number; reason: string }>).detail;
      if (d?.reason) this.show(d, true);
    });
  }

  connect(api: BackendAPI): void {
    this.api = api;
    this.learnProvider(0);
  }

  /** Which provider answers. Retried a few times: a single failed call at boot
   *  must not leave the notice deaf for the whole session. */
  private learnProvider(attempt: number): void {
    if (!this.api) return;
    void this.api
      .getPerfMode()
      .then((info) => {
        this.provider = info.provider ?? info.llm ?? 'local';
        this.sync();
      })
      .catch(() => {
        if (attempt < 6) window.setTimeout(() => this.learnProvider(attempt + 1), 5000);
      });
  }

  /** Raise the line for an error the caller already holds (the parley stream's final event). */
  show(err: Pick<LlmLastError, 'seq' | 'reason'>, force = false): void {
    // A bridge relaunched for a new model counts from 1 again: start over with it.
    if (err.seq && err.seq < this.lastSeq) this.lastSeq = 0;
    if (!force && err.seq && err.seq <= this.lastSeq) return;
    if (err.seq) this.lastSeq = Math.max(this.lastSeq, err.seq);
    const now = Date.now();
    if (!force && now - (this.lastShown[err.reason] ?? 0) < REPEAT_MS) return;
    this.lastShown[err.reason] = now;
    this.line.textContent = `The voices are silent — ${reasonWords(err.reason, this.provider)} (Settings › Model)`;
    this.line.hidden = false;
    if (this.hideTimer !== undefined) window.clearTimeout(this.hideTimer);
    // Long enough to read, short enough not to sit over the play.
    this.hideTimer = window.setTimeout(() => {
      this.line.hidden = true;
    }, 20_000);
  }

  private sync(): void {
    const cloud = this.provider === 'claude' || this.provider === 'nanogpt';
    if (cloud && this.api && !document.hidden) {
      if (this.timer === undefined) this.timer = window.setInterval(() => void this.poll(), POLL_MS);
    } else if (this.timer !== undefined) {
      window.clearInterval(this.timer);
      this.timer = undefined;
    }
  }

  private async poll(): Promise<void> {
    if (!this.api) return;
    try {
      const s = await this.api.llmStatus();
      const e = s.last_error;
      if (!e) return;
      if (e.cleared_at && e.cleared_at >= e.at) {
        this.line.hidden = true;
        return;
      }
      this.show(e);
    } catch {
      /* the backend is restarting or busy — say nothing */
    }
  }
}
