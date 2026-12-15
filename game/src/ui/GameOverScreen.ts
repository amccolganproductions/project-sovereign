import type { GameOverPayload } from '../net/BackendAPI';
import { reloadInto } from './menu/MenuManager';

/**
 * The black screen at the end of a HOUSE (death epic M5; since Epic A a death
 * passes play to a ruler of the house, so this falls only when none is left).
 * Mounted above the veil; swallows every click and key. The database is the
 * save and this line is over: the way on is the menu, to a saved world or a
 * new one.
 */
export class GameOverScreen {
  private readonly root: HTMLElement;
  private shown = false;

  constructor(parent: HTMLElement) {
    this.root = document.createElement('div');
    this.root.className = 'gameover';
    this.root.style.display = 'none';
    parent.appendChild(this.root);
    // Input dies with you: nothing beneath this layer can be reached.
    for (const evt of ['click', 'mousedown', 'wheel', 'contextmenu'] as const) {
      this.root.addEventListener(evt, (e) => {
        e.stopPropagation();
        e.preventDefault();
      });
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

  get visible(): boolean {
    return this.shown;
  }

  show(p: GameOverPayload): void {
    if (this.shown) return;
    this.shown = true;
    const titles = (p.titles ?? []).join(' · ');
    const dates =
      p.born && p.died
        ? `${p.born} — ${p.died}${p.age != null ? ` · ${p.age} years` : ''}`
        : (p.died ?? '');
    this.root.innerHTML = `
      <div class="gameover-inner">
        <div class="gameover-name">${p.name ?? 'You'}</div>
        ${titles ? `<div class="gameover-titles">${titles}</div>` : ''}
        <div class="gameover-dates">${dates}</div>
        <div class="gameover-rule"></div>
        <div class="gameover-cause">${p.cause_text ?? ''}</div>
        <div class="gameover-epitaph">${p.epitaph ?? 'Your story ends here.'}</div>
        <div class="gameover-hint">No ruler of your house remains to take up the seat.
        Your line is ended.</div>
        <button class="gameover-quit">Return to the menu</button>
      </div>`;
    const quit = this.root.querySelector('.gameover-quit') as HTMLButtonElement;
    quit.addEventListener('click', (e) => {
      e.stopPropagation();
      reloadInto('menu');
    });
    this.root.style.display = '';
    requestAnimationFrame(() => this.root.classList.add('gameover-live'));
  }
}
