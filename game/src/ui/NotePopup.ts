import { zFloat, type ZHandle } from './zorder';

/**
 * A small parchment note in the player's hand — an in-character line that
 * is NOT parley prose: a refusal ("I need to be elsewhere right now"), a
 * word sent back with a page. Dismisses on the button, a click elsewhere,
 * Escape, or quietly on its own after a while.
 */
export class NotePopup {
  private readonly root: HTMLElement;
  private readonly title: HTMLElement;
  private readonly body: HTMLElement;
  private readonly z: ZHandle;
  private fadeTimer: number | undefined;

  constructor(parent: HTMLElement) {
    this.root = document.createElement('div');
    this.root.className = 'note-pop';
    this.root.style.display = 'none';
    this.root.innerHTML =
      `<div class="np-title"></div><div class="np-body"></div>` +
      `<button class="np-dismiss" type="button">So be it</button>`;
    parent.appendChild(this.root);
    this.title = this.root.querySelector('.np-title') as HTMLElement;
    this.body = this.root.querySelector('.np-body') as HTMLElement;
    this.z = zFloat(this.root);

    (this.root.querySelector('.np-dismiss') as HTMLButtonElement).addEventListener(
      'click',
      () => this.hide(),
    );
    document.addEventListener(
      'pointerdown',
      (e) => {
        if (this.isOpen && !this.root.contains(e.target as Node)) this.hide();
      },
      { capture: true },
    );
    document.addEventListener(
      'keydown',
      (e) => {
        if (e.key === 'Escape' && this.isOpen) {
          e.stopPropagation();
          this.hide();
        }
      },
      { capture: true },
    );
  }

  get isOpen(): boolean {
    return this.root.style.display !== 'none';
  }

  /** `speaker` heads the note ("Wynflæd begs off"); `text` is their line. */
  show(speaker: string, text: string): void {
    this.title.textContent = speaker;
    this.body.textContent = `“${text}”`;
    this.root.style.display = '';
    this.z.raise();
    if (this.fadeTimer) window.clearTimeout(this.fadeTimer);
    this.fadeTimer = window.setTimeout(() => this.hide(), 12_000);
  }

  hide(): void {
    this.root.style.display = 'none';
    if (this.fadeTimer) {
      window.clearTimeout(this.fadeTimer);
      this.fadeTimer = undefined;
    }
  }
}
