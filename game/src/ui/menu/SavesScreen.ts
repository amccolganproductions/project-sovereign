/**
 * SavesScreen — named snapshots of the active world. Two modes:
 *   save: a name input (pre-filled "world — date") + the existing list
 *   load: the list with Restore/Delete, both two-tap confirmed
 *
 * Restoring the active world restarts the backend (the snapshot is copied
 * over the live DB by the FRESH process, before anything opens Kuzu), so
 * the flow here is: request restore → poll until the realm answers again →
 * reload the page straight back into the world.
 */
import { el, btn, armToConfirm } from './dom';
import { reloadInto } from './MenuManager';
import type { MenuManager } from './MenuManager';
import type { SaveSummary } from '../../net/WorldsAPI';

export interface SavesOpts {
  mode?: 'save' | 'load';
  /**
   * Whose archive to open. Omitted means the ACTIVE world, which is the only
   * thing this screen could ever show — so the saves of a world you had not
   * entered were unreachable, and "load a game" meant "load a world, wait for
   * it to open, THEN find the save you actually wanted": "I can only access
   * it once loading a world first, currently. I would like to see the save
   * games for the world in the main menu too."
   */
  worldId?: string;
  worldName?: string;
  /** Where Return goes. The pause menu in play, the world list from the front. */
  back?: 'pause' | 'worlds' | 'start';
}

export class SavesScreen {
  private status!: HTMLElement;
  private listHost!: HTMLElement;
  private worldTitle!: HTMLElement;
  private worldId: string | null = null;
  private worldName = '';
  private back: 'pause' | 'worlds' | 'start' = 'pause';

  constructor(private readonly mm: MenuManager) {}

  mount(host: HTMLElement, opts?: unknown): void {
    const o = (opts as SavesOpts | undefined) ?? {};
    const mode = o.mode ?? 'load';
    // A named world overrides the active one — this is how the front menu
    // reaches an archive without entering the world first.
    this.worldId = o.worldId ?? null;
    this.worldName = o.worldName ?? '';
    this.back = o.back ?? 'pause';

    const wrap = el('div', 'mm-home');
    wrap.append(
      el('div', 'mm-title mm-title-small', mode === 'save' ? 'Save the Chronicle' : 'Load a Chronicle'),
      el('div', 'mm-rule'),
    );
    this.worldTitle = el('div', 'mm-status');
    if (this.worldName) this.worldTitle.textContent = this.worldName;
    wrap.append(this.worldTitle);

    if (mode === 'save') {
      const form = el('div', 'mm-nav');
      const input = el('input', 'mm-input') as HTMLInputElement;
      input.maxLength = 60;
      input.placeholder = 'name this moment';
      const go = btn('mm-btn mm-btn-gold', 'Seal the Chronicle');
      go.addEventListener('click', () => void this.save(input.value.trim(), go));
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') go.click();
      });
      form.append(input, go);
      wrap.append(form);
      void this.prefill(input);
    }

    this.listHost = el('div', 'mm-nav mm-saves-list');
    wrap.append(this.listHost);

    this.status = el('div', 'mm-status');
    wrap.append(this.status);

    const nav = el('div', 'mm-nav');
    const ret = btn('mm-btn', 'Return');
    ret.addEventListener('click', () => this.mm.show(this.back));
    nav.append(ret);
    wrap.append(nav);
    host.append(wrap);

    void this.refresh();
  }

  private setStatus(text: string | null, live = false): void {
    this.status.textContent = text ?? '';
    this.status.classList.toggle('mm-status-live', live);
  }

  private async activeWorld(): Promise<string | null> {
    if (this.worldId) return this.worldId;
    try {
      const active = await this.mm.ctx.worlds.active();
      this.worldId = active.world_id;
      this.worldName = active.name ?? '';
    } catch {
      this.worldId = null;
    }
    return this.worldId;
  }

  private async prefill(input: HTMLInputElement): Promise<void> {
    await this.activeWorld();
    const now = new Date();
    input.value = `${this.worldName || 'Chronicle'} — ${now.toLocaleDateString()} ${now
      .toTimeString()
      .slice(0, 5)}`;
  }

  private async refresh(): Promise<void> {
    const wid = await this.activeWorld();
    if (this.worldName) this.worldTitle.textContent = this.worldName;
    if (!wid) {
      this.setStatus('No active world — saves live inside a world.');
      return;
    }
    let saves: SaveSummary[] = [];
    try {
      saves = (await this.mm.ctx.worlds.saves(wid)).saves;
    } catch (err) {
      this.setStatus(`The archive would not open — is the backend awake? (${String(err)})`);
      return;
    }
    this.listHost.innerHTML = '';
    if (saves.length === 0) {
      this.setStatus("No save files. Open a different world to view that world's saves.");
      return;
    }
    this.setStatus(null);
    for (const s of saves) {
      const row = el('div', 'mm-row');
      const text = el('div', 'mm-set-text');
      const when = s.game_date ? `${s.game_date}` : (s.created_at ?? '').replace('T', ' ');
      text.append(el('div', 'mm-set-label', s.name), el('div', 'mm-btn-sub', when));
      const actions = el('div', 'mm-row-actions');
      const restore = btn('mm-btn', 'Restore');
      armToConfirm(restore, 'Unsaved progress is lost — restore?', () => void this.restore(s));
      const del = btn('mm-btn', 'Delete');
      armToConfirm(del, 'Delete?', () => void this.remove(s));
      actions.append(restore, del);
      row.append(text, actions);
      this.listHost.append(row);
    }
  }

  private async save(name: string, go: HTMLButtonElement): Promise<void> {
    const wid = await this.activeWorld();
    if (!wid || !name) return;
    go.disabled = true;
    this.setStatus('Sealing the chronicle — the realm holds its breath…', true);
    try {
      const slot = await this.mm.ctx.worlds.createSave(wid, name);
      this.mm.ctx.ui.pushEvent(`(The chronicle is saved: "${slot.name}")`);
      this.mm.show('pause');
    } catch (err) {
      this.setStatus(`The seal did not take — ${String(err)}`);
      go.disabled = false;
    }
  }

  private async restore(s: SaveSummary): Promise<void> {
    const wid = await this.activeWorld();
    if (!wid) return;
    this.setStatus('The chronicle is being restored — the realm stirs…', true);
    // The process answering now: the restart is done only when ANOTHER answers (see the poll below).
    const bootBefore = await this.mm.ctx.worlds.active().then((a) => a.boot_id ?? null).catch(() => null);
    let out: { restarting?: boolean };
    try {
      out = await this.mm.ctx.worlds.restoreSave(wid, s.slot_id);
    } catch (err) {
      this.setStatus(`The restore failed — ${err instanceof Error ? err.message : String(err)}`);
      return;
    }
    // A world that is NOT the live one is restored in place, in-process —
    // nothing restarts, so there is nothing to poll for. Walk straight into
    // it. (Only the ACTIVE world has to be copied over by a fresh boot,
    // because its Kuzu file is open.)
    if (out?.restarting === false) {
      this.setStatus('The chronicle is restored — entering…', true);
      let act: { restarting?: boolean } | null = null;
      try {
        act = await this.mm.ctx.worlds.activate(wid);
      } catch {
        /* ignore if already active */
      }
      // Activating ANOTHER world restarts the server too: entering at once met the dying process
      // (the pointer already names the world, so the reload's own activate skips its wait).
      if (!act?.restarting) {
        reloadInto(`world:${wid}`);
        return;
      }
    }
    // The backend is restarting; wait for it to answer, then reload straight
    // back into the world (a full reload is the only safe way to drop the
    // client's world-shaped caches).
    const deadline = Date.now() + 90_000;
    while (Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 1500));
      try {
        if (!(await this.mm.ctx.api.available())) continue;
        // /api/health answers from the OLD process too, for the ~7 s it waits on running jobs before
        // it restarts: reloading then entered a dying server and every call failed, which read as a
        // corrupt save (bug inbox 11-03). Wait for a process that booted after the restore was asked.
        const active = await this.mm.ctx.worlds.active();
        if (bootBefore && active.boot_id === bootBefore) continue;
        if (active.world_id === wid) {
          reloadInto(`world:${wid}`);
          return;
        }
      } catch {
        /* keep polling */
      }
    }
    this.setStatus('The realm did not answer after the restore — reload the page.');
  }

  private async remove(s: SaveSummary): Promise<void> {
    const wid = await this.activeWorld();
    if (!wid) return;
    try {
      await this.mm.ctx.worlds.deleteSave(wid, s.slot_id);
    } catch (err) {
      this.setStatus(`Could not delete — ${String(err)}`);
      return;
    }
    void this.refresh();
  }
}
