/**
 * LoadWorldScreen — every world the backend knows, one row each: enter a
 * ready world, watch one still at the forge, delete the rest. Deleting the
 * active world is refused by the backend (409) — surfaced, not prevented.
 */
import { el, btn, armToConfirm } from './dom';
import type { MenuManager } from './MenuManager';
import type { WorldSummary } from '../../net/WorldsAPI';

/** Gendered display style per ruler tier — display sugar only; the wizard's
 *  actual catalogues always come from the backend. */
const TIER_STYLE: Record<string, [string, string]> = {
  Count: ['Count', 'Countess'],
  Duke: ['Duke', 'Duchess'],
  King: ['King', 'Queen'],
};

export class LoadWorldScreen {
  private status!: HTMLElement;
  private listHost!: HTMLElement;

  constructor(private readonly mm: MenuManager) {}

  mount(host: HTMLElement): void {
    const wrap = el('div', 'mm-home');
    wrap.append(el('div', 'mm-title mm-title-small', 'Load a World'), el('div', 'mm-rule'));

    this.listHost = el('div', 'mm-nav mm-saves-list');
    wrap.append(this.listHost);

    this.status = el('div', 'mm-status');
    wrap.append(this.status);

    const nav = el('div', 'mm-nav');
    const ret = btn('mm-btn', 'Return');
    ret.addEventListener('click', () => this.mm.show('start'));
    nav.append(ret);
    wrap.append(nav);
    host.append(wrap);

    void this.refresh();
  }

  private setStatus(text: string | null, live = false): void {
    this.status.textContent = text ?? '';
    this.status.classList.toggle('mm-status-live', live);
  }

  private async refresh(): Promise<void> {
    if (this.mm.screen !== 'worlds') return;
    let worlds: WorldSummary[] = [];
    try {
      worlds = (await this.mm.ctx.worlds.list()).worlds;
    } catch (err) {
      this.setStatus(`The chronicle would not open — is the backend awake? (${String(err)})`);
      return;
    }
    if (this.mm.screen !== 'worlds') return;
    this.listHost.innerHTML = '';
    if (worlds.length === 0) {
      this.setStatus('No chronicle yet — forge your first world.');
      const forge = btn('mm-btn mm-glow', 'New Game', 'forge a new world');
      forge.addEventListener('click', () => this.mm.show('wizard'));
      this.listHost.append(forge);
      return;
    }
    this.setStatus(null);
    for (const w of worlds) this.listHost.append(this.row(w));
  }

  private row(w: WorldSummary): HTMLElement {
    const row = el('div', 'mm-row');
    const text = el('div', 'mm-set-text');
    text.append(el('div', 'mm-set-label', w.name), el('div', 'mm-btn-sub', this.subLine(w)));
    if (w.status !== 'ready') {
      text.append(el('span', 'wz-chip', w.status === 'generating' ? 'at the forge' : 'broken'));
    }

    const actions = el('div', 'mm-row-actions');
    if (w.status === 'generating') {
      const watch = btn('mm-btn', 'Watch');
      watch.addEventListener('click', () => this.mm.show('generating', { worldId: w.id }));
      actions.append(watch);
    } else if (w.status === 'ready') {
      const enter = btn('mm-btn', 'Enter');
      enter.addEventListener('click', () => {
        this.setStatus('The realm stirs — the world is changing hands…', true);
        void this.mm.enterWorld(w.id);
      });
      // THE ARCHIVE, FROM THE FRONT DOOR. A world's saves used to be reachable
      // only from the pause menu of that world once it was open, so loading an
      // older chronicle meant entering the newest state of the world first and
      // then undoing it. The archive belongs beside the world it is an archive
      // OF.
      const saves = btn('mm-btn', 'Saves');
      saves.title = `The chronicles saved in ${w.name}`;
      saves.addEventListener('click', () =>
        this.mm.show('saves', {
          mode: 'load',
          worldId: w.id,
          worldName: w.name,
          back: 'worlds',
        }),
      );
      actions.append(enter, saves);
    }
    const del = btn('mm-btn', 'Delete');
    armToConfirm(del, 'Delete?', () => void this.remove(w));
    actions.append(del);
    row.append(text, actions);
    return row;
  }

  /** "Countess Maeve  · last played 7/4/2026" — whatever parts exist. */
  private subLine(w: WorldSummary): string {
    const parts: string[] = [];
    const p = (w.wizard_params as {
      player?: { first_name?: string; gender?: string; ruler_tier?: string };
    } | null)?.player;
    if (p?.first_name) {
      const style = TIER_STYLE[p.ruler_tier ?? ''];
      const title = style ? style[p.gender === 'Female' ? 1 : 0] : '';
      parts.push([title, p.first_name].filter(Boolean).join(' '));
    }
    const raw = w.last_played ?? w.created_at ?? '';
    const d = new Date(raw);
    parts.push(`last played ${Number.isNaN(d.getTime()) ? raw : d.toLocaleDateString()}`);
    return parts.join('  · ');
  }

  private async remove(w: WorldSummary): Promise<void> {
    try {
      await this.mm.ctx.worlds.remove(w.id);
    } catch (err) {
      const status = (err as { status?: number }).status;
      this.setStatus(
        status === 409
          ? 'The realm refused — cannot delete the active world.'
          : `Could not delete — ${String(err)}`,
      );
      return;
    }
    void this.refresh();
  }
}
