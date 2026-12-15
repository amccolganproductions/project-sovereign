/**
 * StartScreen — the title menu: Continue, New Game, Load World, Settings,
 * Quit. Handles the degraded states itself: backend down (pulsing status +
 * auto-retry), no worlds yet (only New Game glows), and legacy backends
 * without the worlds API (Continue only, single-world mode).
 */
import { el, btn } from './dom';
import type { MenuManager } from './MenuManager';
import type { WorldSummary } from '../../net/WorldsAPI';
import type { HealthPayload } from '../../net/BackendAPI';
import { damageNotice } from './worldDamage';

export class StartScreen {
  private status!: HTMLElement;
  private warn!: HTMLElement;
  private continueBtn!: HTMLButtonElement;
  private newBtn!: HTMLButtonElement;
  private loadSaveBtn!: HTMLButtonElement;
  private loadBtn!: HTMLButtonElement;
  private tutorialBtn!: HTMLButtonElement;
  private settingsBtn!: HTMLButtonElement;
  private retryTimer: number | undefined;

  constructor(private readonly mm: MenuManager) {}

  mount(host: HTMLElement): void {
    const wrap = el('div', 'mm-home');
    wrap.append(
      el('div', 'mm-title', 'Project Sovereign'),
      el('div', 'mm-rule'),
      el('div', 'mm-sub', 'a realm of living souls'),
    );

    const nav = el('div', 'mm-nav');
    this.continueBtn = btn('mm-btn mm-continue', 'Continue');
    this.newBtn = btn('mm-btn mm-new', 'New Game', 'forge a new world');
    this.loadSaveBtn = btn('mm-btn mm-load-save', 'Load Game');
    this.loadBtn = btn('mm-btn mm-load', 'Load World');
    this.tutorialBtn = btn('mm-btn mm-tutorial', 'Tutorial Worlds', 'a ready-made realm, fresh every time');
    // Shown only when the shelf holds a tutorial (refresh): most dev worlds have none.
    this.tutorialBtn.hidden = true;
    this.settingsBtn = btn('mm-btn mm-settings', 'Settings');
    const quitBtn = btn('mm-btn mm-quit', 'Quit');

    for (const b of [this.continueBtn, this.newBtn, this.tutorialBtn, this.loadSaveBtn, this.loadBtn, this.settingsBtn]) {
      b.disabled = true;
    }

    this.continueBtn.addEventListener('click', () => {
      if (this.toModelFirst()) return;
      this.stopRetry();
      void this.mm.enterWorld(this.mm.legacyMode ? 'legacy' : 'latest');
    });
    this.newBtn.addEventListener('click', () => {
      if (!this.toModelFirst()) this.mm.show('wizard');
    });
    this.loadSaveBtn.addEventListener('click', () => {
      this.stopRetry();
      this.mm.show('saves', { mode: 'load', back: 'start' });
    });
    this.loadBtn.addEventListener('click', () => this.mm.show('worlds'));
    this.tutorialBtn.addEventListener('click', () => {
      if (this.toModelFirst()) return;
      this.stopRetry();
      this.mm.show('tutorials');
    });
    this.settingsBtn.addEventListener('click', () =>
      this.mm.show('settings', this.needsProvider ? { back: 'start', tab: 'model' } : { back: 'start' }),
    );
    quitBtn.addEventListener('click', () => {
      this.stopRetry();
      this.mm.quit();
    });

    nav.append(
      this.continueBtn,
      this.newBtn,
      this.tutorialBtn,
      this.loadSaveBtn,
      this.loadBtn,
      this.settingsBtn,
      quitBtn,
    );
    wrap.append(nav);

    // A standing warning, never a gate: every button above stays live.
    this.warn = el('div', 'mm-warn');
    this.warn.setAttribute('role', 'alert');
    this.warn.hidden = true;
    wrap.append(this.warn);

    this.status = el('div', 'mm-status');
    wrap.append(this.status);
    host.append(wrap);

    void this.refresh();
  }

  private setStatus(text: string | null, live = false): void {
    this.status.textContent = text ?? '';
    this.status.classList.toggle('mm-status-live', live);
  }

  /** The boot damage scan's verdict on the world the backend opened — the one
   *  Continue enters. Says nothing when the world is sound. */
  private showDamage(health: HealthPayload | null, worldName: string | null): void {
    const notice = damageNotice(health, worldName);
    this.warn.hidden = !notice;
    this.warn.replaceChildren();
    if (!notice) return;
    this.warn.title = notice.detail;
    this.warn.append(el('div', 'mm-warn-title', 'A damaged world'), el('div', 'mm-warn-text', notice.text));
  }

  private stopRetry(): void {
    if (this.retryTimer !== undefined) window.clearTimeout(this.retryTimer);
    this.retryTimer = undefined;
  }

  private async refresh(): Promise<void> {
    if (this.mm.screen !== 'start') return;
    if (!(await this.mm.ctx.api.available())) {
      this.setStatus('The realm is out of reach — waiting for the backend…', true);
      // Poll briskly while booting: a cold backend takes a few seconds to answer,
      // and a 3s cadence left this message on screen up to 3s AFTER it was ready.
      this.retryTimer = window.setTimeout(() => void this.refresh(), 750);
      return;
    }

    const health = await this.mm.ctx.api.health();
    this.showDamage(health, null); // before the world list: it must show even if that fails

    let worlds: WorldSummary[] = [];
    let activeId: string | null = null;
    try {
      const list = await this.mm.ctx.worlds.list();
      worlds = list.worlds;
      activeId = list.active_world_id;
      this.mm.legacyMode = false;
      // The backend's world is the active one — name it, so the warning is not
      // ambiguous when several worlds are on the shelf.
      this.showDamage(health, worlds.find((w) => w.id === list.active_world_id)?.name ?? null);
    } catch (err) {
      if ((err as { status?: number }).status === 404) {
        // Backend predates the worlds API: one implicit world, no wizard.
        this.mm.legacyMode = true;
        this.continueBtn.disabled = false;
        this.setStatus('An elder realm awaits (world management not yet available).');
        return;
      }
      this.setStatus('The realm gave a strange answer — retrying…', true);
      this.retryTimer = window.setTimeout(() => void this.refresh(), 3000);
      return;
    }

    const ready = worlds.filter((w) => w.status === 'ready');
    const generating = worlds.find((w) => w.status === 'generating');
    // The tutorial shelf: only a button when there is something on it.
    let tutorialCount = 0;
    try {
      tutorialCount = (await this.mm.ctx.worlds.tutorials()).tutorials.length;
    } catch {
      /* an older backend has no shelf: the button stays hidden */
    }
    if (this.mm.screen !== 'start') return;
    this.tutorialBtn.hidden = tutorialCount === 0;
    this.tutorialBtn.disabled = tutorialCount === 0 || !this.mm.available.has('tutorials');
    this.newBtn.disabled = !this.mm.available.has('wizard');
    this.loadSaveBtn.disabled = ready.length === 0 || !this.mm.available.has('saves');
    this.loadBtn.disabled = worlds.length === 0 || !this.mm.available.has('worlds');
    this.settingsBtn.disabled = !this.mm.available.has('settings');
    this.continueBtn.disabled = ready.length === 0;

    if (ready.length > 0) {
      // Continue enters the ACTIVE world (MenuManager.enterWorld('latest')),
      // so name that one; the most recently played is only the fallback. A
      // distributable ships several unplayed worlds with the first active.
      const latest = ready.find((w) => w.id === activeId) ?? ready[0];
      const sub = el('span', 'mm-btn-sub', latest.name);
      this.continueBtn.querySelector('.mm-btn-sub')?.remove();
      this.continueBtn.append(sub);
      this.setStatus(null);
    } else if (generating) {
      this.setStatus(`"${generating.name}" is still being forged…`, true);
    } else if (tutorialCount > 0) {
      // A new player's first door: a tutorial world, already made.
      this.tutorialBtn.classList.add('mm-glow');
      this.setStatus('No chronicle yet — begin a tutorial world, or forge your own.');
    } else {
      this.newBtn.classList.add('mm-glow');
      this.setStatus('No chronicle yet — forge your first world.');
    }
    await this.checkProvider();
  }

  /** True while no dialogue model is chosen (the API-only build, first run). */
  private needsProvider = false;

  /** Until a model is chosen nobody can speak: a world entered now would be
   *  silent, and a forge would fail. Send the player to Settings > Model. */
  private toModelFirst(): boolean {
    if (!this.needsProvider) return false;
    this.stopRetry();
    this.mm.show('settings', { back: 'start', tab: 'model' });
    return true;
  }

  /**
   * The small API-only build ships no local model: until the player picks Claude
   * or NanoGPT and adds a key, nobody in the realm can speak. Say so, and make
   * Settings the one glowing door (docs/api_providers_plan.md §6, A3).
   */
  private async checkProvider(): Promise<void> {
    let info: { configured?: boolean; local_runtime_available?: boolean } | null = null;
    try {
      info = await this.mm.ctx.api.getPerfMode();
    } catch {
      return;
    }
    if (this.mm.screen !== 'start' || !info || info.configured !== false) return;
    this.needsProvider = true;
    for (const b of [this.continueBtn, this.newBtn, this.tutorialBtn]) b.classList.remove('mm-glow');
    this.settingsBtn.classList.add('mm-glow');
    this.settingsBtn.querySelector('.mm-btn-sub')?.remove();
    const hasLocalRuntime = !!info.local_runtime_available;
    this.settingsBtn.append(
      el(
        'span',
        'mm-btn-sub',
        hasLocalRuntime ? 'download a local model or pick a cloud key' : 'first, choose where the voices come from',
      ),
    );
    this.setStatus(
      hasLocalRuntime
        ? 'No local model downloaded yet: open Settings › Model to download Gemma 4 (or pick Claude / NanoGPT).'
        : 'Nobody can speak yet: pick Claude or NanoGPT in Settings › Model and add your key.',
    );
  }
}
