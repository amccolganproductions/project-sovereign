/**
 * PauseMenu — Esc in the world. The render loop keeps drawing the frozen
 * world behind a dim scrim (`.mm-dim` on the layer); nothing advances
 * because time only moves through player actions and the interior pulse,
 * both fenced off while `body.menu-open` is set.
 */
import { el, btn } from './dom';
import type { MenuManager } from './MenuManager';

export class PauseMenu {
  constructor(private readonly mm: MenuManager) {}

  mount(host: HTMLElement): void {
    const wrap = el('div', 'mm-home');
    wrap.append(el('div', 'mm-title mm-title-small', 'The Realm Holds Its Breath'), el('div', 'mm-rule'));

    const nav = el('div', 'mm-nav');
    const resume = btn('mm-btn', 'Resume');
    const save = btn('mm-btn mm-save', 'Save', 'a named chronicle');
    const load = btn('mm-btn mm-load-save', 'Load');
    const settings = btn('mm-btn', 'Settings');
    const guide = btn('mm-btn', 'Guide & Tutorial');
    const exit = btn('mm-btn', 'Exit to Main Menu');
    const quit = btn('mm-btn', 'Quit');

    resume.addEventListener('click', () => this.mm.resume());
    const held = (b: HTMLElement): boolean => b.getAttribute('aria-disabled') === 'true';
    save.addEventListener('click', () => {
      if (!held(save)) this.mm.show('saves', { mode: 'save' });
    });
    load.addEventListener('click', () => {
      if (!held(load)) this.mm.show('saves', { mode: 'load' });
    });
    settings.addEventListener('click', () => this.mm.show('settings', { back: 'pause' }));
    guide.addEventListener('click', () => {
      this.mm.resume();
      this.mm.ctx.ui.controls.open({ tab: 'guide' });
    });
    exit.addEventListener('click', () => this.mm.exitToMenu());
    quit.addEventListener('click', () => this.mm.quit());

    save.disabled = !this.mm.available.has('saves') || this.mm.legacyMode;
    load.disabled = !this.mm.available.has('saves') || this.mm.legacyMode;
    // THE DAYS ARE TURNING (plans/the-span.md §2): while a span is open the
    // world is mid-stride, and a save would catch it half-stepped. Greyed
    // with its reason — aria-disabled rather than disabled, so the pointer
    // still finds the tooltip (a disabled button takes no hover).
    if (document.body.classList.contains('span-live')) {
      for (const b of [save, load]) {
        if (b.disabled) continue;
        b.setAttribute('aria-disabled', 'true');
        b.classList.add('mm-btn-held');
        b.title = 'The days are turning';
      }
    }
    settings.disabled = !this.mm.available.has('settings');

    nav.append(resume, save, load, settings, guide, exit, quit);
    wrap.append(nav);
    host.append(wrap);
  }
}
