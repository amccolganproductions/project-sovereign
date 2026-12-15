/**
 * Contextual First-Time Guide Card (Layer 2).
 *
 * Anchored bottom-center clear of the HUD tab bar and clock. Handles Escape
 * in capture phase so the card dismisses before MenuManager opens Pause Menu.
 */
import type { ContextualGuide, TutorialController, TutorialSnapshot } from '../../core/tutorial';
import {
  appendFolioCorners,
  createFolioDivider,
  foIconEl,
  mkBtn,
  mkEl,
  setRichText,
} from './TutorialHighlight';

export class ContextualGuideCard {
  private card: HTMLDivElement | null = null;
  private currentId: string | null = null;

  private readonly onKeyDown = (e: KeyboardEvent): void => {
    if (!this.card || e.key !== 'Escape') return;
    const b = document.body.classList;
    if (b.contains('menu-open') || b.contains('controls-open') || b.contains('codex-open')) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    this.controller.dismissContextual(false);
  };

  constructor(
    private readonly parent: HTMLElement,
    private readonly controller: TutorialController,
    private readonly onOpenCodex: (entryId: string) => void,
  ) {
    window.addEventListener('keydown', this.onKeyDown, true);
  }

  update(snap: TutorialSnapshot): void {
    const guide = snap.activeContextual;
    const nextId = guide?.id ?? null;
    if (nextId === this.currentId) return;
    this.card?.remove();
    this.card = null;
    this.currentId = nextId;
    if (!guide) return;
    this.card = this.build(guide);
    this.parent.appendChild(this.card);
  }

  destroy(): void {
    window.removeEventListener('keydown', this.onKeyDown, true);
    this.card?.remove();
    this.card = null;
    this.currentId = null;
  }

  private build(guide: ContextualGuide): HTMLDivElement {
    const card = mkEl('div', 'tut-ctx-card fo-frame');
    card.setAttribute('role', 'dialog');
    card.setAttribute('aria-label', guide.title);
    card.dataset.guideId = guide.id;
    appendFolioCorners(card);

    const head = mkEl('div', 'tut-ctx-head');
    const titleWrap = mkEl('div');
    const kicker = mkEl('div', 'tut-ctx-kicker');
    kicker.append(foIconEl('lantern'), mkEl('span', '', guide.kicker));
    titleWrap.append(kicker, mkEl('h3', 'tut-ctx-title', guide.title));

    const closeBtn = mkBtn(
      'tut-icon-btn',
      '✕',
      () => this.controller.dismissContextual(false),
      'Dismiss (Esc)',
    );
    closeBtn.setAttribute('aria-label', 'Dismiss');
    head.append(titleWrap, closeBtn);

    const list = mkEl('ul', 'tut-ctx-bullets');
    for (const bullet of guide.bullets) {
      const li = mkEl('li');
      setRichText(li, bullet);
      list.appendChild(li);
    }

    const actions = mkEl('div', 'tut-ctx-actions');
    actions.append(
      mkBtn('fo-btn fo-btn-gold', 'Got it', () => this.controller.dismissContextual(false)),
      mkBtn('fo-btn', 'Read in Codex', () => {
        this.controller.dismissContextual(false);
        this.onOpenCodex(guide.codexId);
      }),
      mkBtn(
        'tut-link-btn',
        'Mute tips',
        () => this.controller.dismissContextual(true),
        'Silence first-time guide cards (re-enable in Codex or Settings)',
      ),
    );

    card.append(head, createFolioDivider(), list, actions);
    return card;
  }
}
