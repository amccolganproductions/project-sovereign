/**
 * TutorialScreen — the ready-made worlds (user, 2026-10-31). Each is a
 * template the backend keeps outside the world registry; "Begin" copies it
 * into a NEW world and enters that, chronicle first. The template is never
 * opened, so every Begin is the same fresh start, however often it is played;
 * the games begun from it live on in Load World like any other.
 */
import { el, btn } from './dom';
import type { MenuManager } from './MenuManager';
import type { TutorialSummary } from '../../net/WorldsAPI';

/** Gendered ruler style — display sugar only (as in LoadWorldScreen). */
const TIER_STYLE: Record<string, [string, string]> = {
  Count: ['Count', 'Countess'],
  Duke: ['Duke', 'Duchess'],
  King: ['King', 'Queen'],
};

export class TutorialScreen {
  private status!: HTMLElement;
  private listHost!: HTMLElement;
  private busy = false;

  constructor(private readonly mm: MenuManager) {}

  mount(host: HTMLElement): void {
    const wrap = el('div', 'mm-home');
    wrap.append(
      el('div', 'mm-title mm-title-small', 'Tutorial Worlds'),
      el('div', 'mm-rule'),
      el('div', 'mm-sub', 'ready-made realms — each begins fresh, every time'),
    );

    this.listHost = el('div', 'mm-nav mm-saves-list');
    wrap.append(this.listHost);

    this.status = el('div', 'mm-status');
    wrap.append(this.status);

    const nav = el('div', 'mm-nav');
    const ret = btn('mm-btn', 'Return');
    ret.addEventListener('click', () => {
      if (!this.busy) this.mm.show('start');
    });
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
    if (this.mm.screen !== 'tutorials') return;
    let tutorials: TutorialSummary[] = [];
    try {
      tutorials = (await this.mm.ctx.worlds.tutorials()).tutorials;
    } catch (err) {
      this.setStatus(`The tutorial shelf would not open — is the backend awake? (${String(err)})`);
      return;
    }
    if (this.mm.screen !== 'tutorials') return;
    this.listHost.innerHTML = '';
    if (tutorials.length === 0) {
      this.setStatus('No tutorial worlds on the shelf.');
      return;
    }
    this.setStatus(null);
    for (const t of tutorials) this.listHost.append(this.row(t));
  }

  private row(t: TutorialSummary): HTMLElement {
    const row = el('div', 'mm-row');
    const text = el('div', 'mm-set-text');
    text.append(el('div', 'mm-set-label', t.name), el('div', 'mm-btn-sub', t.blurb || this.subLine(t)));
    const actions = el('div', 'mm-row-actions');
    const begin = btn('mm-btn', 'Begin');
    begin.title = `Start a new game in ${t.name}`;
    begin.addEventListener('click', () => void this.begin(t, begin));
    actions.append(begin);
    row.append(text, actions);
    return row;
  }

  /** "Duke Begin, 23" — the lord you will be. */
  private subLine(t: TutorialSummary): string {
    const p = (t.wizard_params as {
      player?: { first_name?: string; gender?: string; ruler_tier?: string; age?: number };
    } | null)?.player;
    if (!p?.first_name) return 'a new game';
    const style = TIER_STYLE[p.ruler_tier ?? ''];
    const title = style ? style[p.gender === 'Female' ? 1 : 0] : '';
    const who = [title, p.first_name].filter(Boolean).join(' ');
    return p.age ? `${who}, ${p.age}` : who;
  }

  private async begin(t: TutorialSummary, button: HTMLButtonElement): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    for (const b of this.listHost.querySelectorAll('button')) (b as HTMLButtonElement).disabled = true;
    this.setStatus(`A new chronicle of ${t.name} is being laid out…`, true);
    let worldId: string;
    try {
      worldId = (await this.mm.ctx.worlds.startTutorial(t.id)).world_id;
    } catch (err) {
      const detail = (err as { detail?: unknown } | null)?.detail;
      this.setStatus(`Could not begin — ${typeof detail === 'string' ? detail : String(err)}`);
      this.busy = false;
      for (const b of this.listHost.querySelectorAll('button')) (b as HTMLButtonElement).disabled = false;
      button.focus();
      return;
    }
    this.setStatus('The realm stirs — the world is changing hands…', true);
    await this.mm.enterWorld(worldId);
  }
}
