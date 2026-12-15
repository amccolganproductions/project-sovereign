import type { BackendAPI, SuccessionCandidate, SuccessionGrowResult, SuccessionPayload, SuccessionPrep } from '../net/BackendAPI';
import { isInfantAge } from '../core/ages';
import { esc } from './folioWindow';
import { ENTER_HOME_KEY, reloadInto } from './menu/MenuManager';

/**
 * The end of one life and the next (Epic A, The Heir). Where the game-over
 * screen used to fall, the dead lord's epitaph stands above the living rulers
 * of his house; the player takes up the seat as the heir, or as any of them.
 *
 * The backend holds the clock while the succession is pending, so the screen
 * swallows input like the game-over screen does. Taking up the seat picks
 * (if he chose someone else), clears the succession, and reloads the client
 * into the new lord's room — rebuilding the scene is safer than re-pointing
 * every place the old lord's id is held.
 */
export class SuccessionScreen {
  private readonly root: HTMLElement;
  private shown = false;
  private api: BackendAPI | null = null;
  private payload: SuccessionPayload | null = null;
  private chosen = '';
  private busy = false;

  constructor(parent: HTMLElement) {
    this.root = document.createElement('div');
    this.root.className = 'gameover succession';
    this.root.style.display = 'none';
    parent.appendChild(this.root);
    for (const evt of ['mousedown', 'wheel', 'contextmenu'] as const) {
      this.root.addEventListener(evt, (e) => e.stopPropagation());
    }
    window.addEventListener(
      'keydown',
      (e) => {
        if (this.shown) {
          e.stopPropagation();
          e.preventDefault();
        }
      },
      { capture: true },
    );
  }

  connect(api: BackendAPI): void {
    this.api = api;
  }

  get visible(): boolean {
    return this.shown;
  }

  show(p: SuccessionPayload): void {
    // A refresh re-sends the same pending succession: keep the player's pick.
    const same = this.shown && this.payload?.old_pid === p.old_pid;
    this.payload = p;
    if (!same) this.chosen = p.new_pid;
    this.render();
    if (!this.shown) {
      this.shown = true;
      this.root.style.display = '';
      requestAnimationFrame(() => this.root.classList.add('gameover-live'));
    }
  }

  private render(): void {
    const p = this.payload;
    if (!p) return;
    const ep = p.epitaph ?? {};
    const titles = (ep.titles ?? []).join(' · ');
    const dates =
      ep.born && ep.died
        ? `${ep.born} — ${ep.died}${ep.age != null ? ` · ${ep.age} years` : ''}`
        : (ep.died ?? '');
    const dep = p.cause === 'deposed';
    const cands = p.candidates ?? [];
    const pick = cands.find((c) => c.cid === this.chosen) ?? cands[0];
    const lede = dep
      ? cands.length > 1
        ? 'Your seat is lost, yet your house still holds lands. Whom do you follow?'
        : 'Your seat is lost, yet your house still holds lands.'
      : cands.length > 1
        ? 'The line goes on. Whom do you follow?'
        : 'The line goes on.';
    const note = dep
      ? `${esc(p.old_name ?? 'The deposed lord')} lives on without a seat; you continue with the surviving lands of your house.`
      : `${esc(p.old_name ?? 'Your')}${p.old_name ? '’s' : ''} journal passes with the seat. You will find it in your satchel.`;
    this.root.innerHTML = `
      <div class="gameover-inner succession-inner">
        <div class="gameover-name">${esc(ep.name ?? p.old_name ?? '')}</div>
        ${titles ? `<div class="gameover-titles">${esc(titles)}</div>` : ''}
        <div class="gameover-dates">${esc(dates)}</div>
        <div class="gameover-rule"></div>
        <div class="gameover-cause">${esc(ep.cause_text ?? '')}</div>
        <div class="succession-lede">${lede}</div>
        <div class="succession-cands"></div>
        <div class="succession-note">${note}</div>
        <div class="succession-error"></div>
        <button class="gameover-quit succession-go"></button>
      </div>`;
    const list = this.root.querySelector('.succession-cands') as HTMLElement;
    for (const c of cands) list.appendChild(this.card(c));
    const go = this.root.querySelector('.succession-go') as HTMLButtonElement;
    go.textContent = pick ? `Take up the seat as ${pick.name}` : 'Take up the seat';
    go.disabled = this.busy || !pick;
    go.addEventListener('click', (e) => {
      e.stopPropagation();
      void this.takeUp();
    });
  }

  /**
   * The loading view (user, 2026-10-31): the new lord meets his circle and
   * their souls are written NOW, while this screen holds the game - on an
   * offload card with the Fast model, as the forge does - instead of all at
   * once at the next launch, which buried the model and crashed a small card.
   * Resolves when the backend is done, on failure, or when the player chooses
   * to finish in the background. Never throws: the seat is already taken up.
   */
  private async gather(name: string): Promise<void> {
    const api = this.api;
    if (!api) return;
    let st: SuccessionPrep;
    try {
      st = await api.successionPrepare();
    } catch {
      return; // an older backend, or none: enter as before
    }
    let skipped = false;
    let deadline = Date.now() + 50 * 60_000;
    this.root.innerHTML = `
      <div class="gameover-inner succession-inner succession-gather">
        <div class="gameover-name">${esc(name)}</div>
        <div class="gameover-titles">takes up the seat</div>
        <div class="gameover-rule"></div>
        <div class="succession-lede">The household gathers to its new head</div>
        <div class="succession-bar"><div class="succession-bar-fill"></div></div>
        <div class="succession-count"></div>
        <div class="succession-note"></div>
        <button class="gameover-quit succession-skip">Finish in the background</button>
      </div>`;
    const fill = this.root.querySelector('.succession-bar-fill') as HTMLElement;
    const count = this.root.querySelector('.succession-count') as HTMLElement;
    const note = this.root.querySelector('.succession-note') as HTMLElement;
    const skip = this.root.querySelector('.succession-skip') as HTMLButtonElement;
    skip.addEventListener('click', (e) => {
      e.stopPropagation();
      if (skipped) return;
      skipped = true;
      skip.disabled = true;
      skip.textContent = 'Entering…';
      // The rest are written in the background; wait only for the player's
      // own model to come back (a relaunch, if the Fast one was swapped in).
      deadline = Math.min(deadline, Date.now() + 3 * 60_000);
      void api.successionPrepareSkip().catch(() => undefined);
    });
    const paint = (s: SuccessionPrep): void => {
      const total = Math.max(s.total, s.done);
      const frac = total > 0 ? s.done / total : s.phase === 'done' ? 1 : 0;
      fill.style.width = `${Math.round(Math.min(1, frac) * 100)}%`;
      count.textContent =
        s.phase === 'meeting' || s.phase === 'swapping' || (s.phase === 'writing' && total === 0)
          ? 'Calling the household together…'
          : s.phase === 'restoring'
            ? 'All are gathered.'
            : `${s.done} of ${total} ${total === 1 ? 'soul' : 'souls'} come to pay their respects`;
      note.textContent = s.fast_model
        ? 'On this graphics card the Fast model writes them; your own model returns when they are done.'
        : 'Each is given their own mind, memories and voice before you meet them.';
    };
    paint(st);
    while (st.phase !== 'done' && st.phase !== 'failed' && Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 1000));
      try {
        st = await api.successionPrepareStatus();
        paint(st);
      } catch {
        /* the backend is busy swapping the model: keep waiting */
      }
    }
    if (st.phase === 'failed') console.warn('[succession] gathering failed:', st.error);
  }

  private card(c: SuccessionCandidate): HTMLElement {
    const el = document.createElement('button');
    el.type = 'button';
    el.className = `succession-cand${c.cid === this.chosen ? ' chosen' : ''}`;
    const face = document.createElement('div');
    face.className = 'succession-face';
    const initial = (c.name || '?').replace(/^(Lord|Lady|Count|Countess|Duke|Duchess|King|Queen|Sir|Dame)\s+/, '').charAt(0);
    face.textContent = initial;
    if (this.api) {
      const img = document.createElement('img');
      img.alt = '';
      img.src = this.api.portraitUrl(c.cid, 'avatar');
      img.addEventListener('load', () => face.replaceChildren(img));
      img.addEventListener('error', () => img.remove());
    }
    const body = document.createElement('div');
    body.className = 'succession-cand-body';
    const age = c.age != null ? `, ${c.age}` : '';
    body.innerHTML = `
      <div class="succession-cand-name">${esc(c.name)}${esc(age)}</div>
      ${c.titles && c.titles.length ? `<div class="succession-cand-titles">${esc(c.titles.join(' · '))}</div>` : ''}
      ${c.where ? `<div class="succession-cand-where">${esc(c.where)}</div>` : ''}
      ${c.is_default ? `<div class="succession-cand-heir">${this.payload?.cause === 'deposed' ? 'Head of the house' : 'The heir'}</div>` : ''}`;
    el.append(face, body);
    el.addEventListener('click', (e) => {
      e.stopPropagation();
      if (this.busy || c.cid === this.chosen) return;
      this.chosen = c.cid;
      this.render();
    });
    return el;
  }

  /** OI-2156: chunked 30-day regency progression reusing `.succession-gather` progress bar. */
  private async growRegency(name: string, startAge: number): Promise<SuccessionGrowResult> {
    this.root.innerHTML = `<div class="gameover-inner succession-inner succession-gather">` +
      `<div class="gameover-name">${esc(name)}</div><div class="gameover-titles">grows under the regent</div>` +
      `<div class="gameover-rule"></div><div class="succession-lede">The years pass until the second birthday</div>` +
      `<div class="succession-bar"><div class="succession-bar-fill"></div></div>` +
      `<div class="succession-count">Age ${startAge} — the regency begins…</div>` +
      `<div class="succession-note">The realm turns in thirty-day spans while the child grows.</div></div>`;
    const fill = this.root.querySelector('.succession-bar-fill') as HTMLElement;
    const count = this.root.querySelector('.succession-count') as HTMLElement;
    const note = this.root.querySelector('.succession-note') as HTMLElement;
    let last: SuccessionGrowResult = { ok: false, done: false };
    let totalDays = 0;
    for (let step = 0; step < 60; step++) {
      const g = await this.api!.growSuccessionHeir(30);
      last = g;
      totalDays = g.days_done ?? (totalDays + (g.days ?? 0));
      const pct = typeof g.progress_pct === 'number' ? Math.max(0, Math.min(100, Math.round(g.progress_pct)))
        : (g.days_total && g.days_total > 0 ? Math.min(100, Math.round((totalDays / g.days_total) * 100)) : (g.done ? 100 : Math.min(95, (step + 1) * 4)));
      fill.style.width = `${pct}%`;
      const ageTxt = typeof g.age_months === 'number'
        ? (g.age_months >= 24 ? `${Math.floor(g.age_months / 12)} years old` : `${g.age_months} months old`)
        : (g.age != null ? `aged ${g.age}` : '');
      count.textContent = [g.date ?? '', ageTxt, `${pct}%`].filter(Boolean).join(' · ');
      const ev = (g.events ?? []).filter(Boolean).slice(-2);
      if (ev.length) note.textContent = ev.join(' — ');
      if (g.done !== false || g.dead || g.game_over || g.succession || !g.ok) break;
    }
    return last;
  }

  private async takeUp(): Promise<void> {
    const p = this.payload;
    if (!p || !this.api || this.busy) return;
    this.busy = true;
    this.render();
    try {
      if (this.chosen && this.chosen !== p.new_pid) {
        await this.api.successionChoose(this.chosen);
        // The server's player is the pick now: a retry must not choose again.
        p.new_pid = this.chosen;
      }
      // A babe in arms is not played (Epic A): the regent rules while the
      // years pass to his second birthday in 30-day chunks (OI-2156).
      const pick = (p.candidates ?? []).find((c) => c.cid === this.chosen);
      if (pick && isInfantAge(pick.age)) {
        const g = await this.growRegency(pick.name, pick.age ?? 0);
        // He did not live to see two: the house goes on to another - or ends.
        if (g.game_over) {
          this.busy = false;
          this.shown = false;
          this.root.style.display = 'none';
          window.dispatchEvent(new CustomEvent('sovereign:gameover', { detail: g.game_over }));
          return;
        }
        if (g.succession && g.succession.old_pid !== p.old_pid) {
          this.busy = false;
          this.show(g.succession);
          return;
        }
      }
      await this.api.successionAck();
      try {
        sessionStorage.setItem(ENTER_HOME_KEY, '1');
      } catch {
        /* storage blocked: the reload still lands on the map */
      }
      await this.gather(pick?.name ?? p.candidates?.[0]?.name ?? '');
      reloadInto('world:latest');
    } catch (err) {
      console.error('[succession] take up failed:', err);
      this.busy = false;
      this.render();
      const msg = this.root.querySelector('.succession-error') as HTMLElement | null;
      if (msg) msg.textContent = 'The seat could not be taken up — is the backend awake? Try again.';
    }
  }
}
