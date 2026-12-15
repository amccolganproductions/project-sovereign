/**
 * Layer 1 Tutorial Surfaces:
 * - Welcome Opt-In Card (`mode === 'welcome'`)
 * - Docked Guided Tour Tracker / collapsed pill (`mode === 'tour'`)
 * - Collapsible First-Week Compass checklist (`mode === 'compass'`)
 */
import {
  COMPASS_MILESTONES,
  WORLD_WELCOME_COPY,
  type CodexTab,
  type TutorialController,
  type TutorialSnapshot,
} from '../../core/tutorial';
import {
  appendFolioCorners,
  createFolioDivider,
  foIconEl,
  mkBtn,
  mkEl,
  setRichText,
} from './TutorialHighlight';

export class TutorialTracker {
  private node: HTMLElement | null = null;
  private lastKey = '';
  private readonly onKeyDown = (e: KeyboardEvent): void => {
    if (!this.node?.classList.contains('tut-welcome-veil')) return;
    const b = document.body.classList;
    if (b.contains('menu-open') || b.contains('controls-open') || b.contains('codex-open') || b.contains('bug-open')) {
      return;
    }
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopImmediatePropagation();
      this.controller.acceptWelcome('tips_only');
      return;
    }
    if (e.key === 'F1' || e.key === 'F8' || e.key === 'F3' || (e.key === '?' && !e.ctrlKey && !e.altKey && !e.metaKey)) {
      return;
    }
    // Keep keyboard activation inside the Welcome card working while blocking
    // world/HUD hotkeys (H, Space, C, B, 1-7, etc.) behind the modal veil.
    const inCard = !!(e.target as HTMLElement | null)?.closest?.('.tut-welcome-card');
    if (inCard && (e.key === 'Tab' || e.key === 'Enter' || e.key === ' ')) {
      e.stopImmediatePropagation();
      return;
    }
    e.preventDefault();
    e.stopImmediatePropagation();
  };

  constructor(
    private readonly parent: HTMLElement,
    private readonly controller: TutorialController,
    private readonly onOpenCodex: (opts: { tab?: CodexTab; entryId?: string }) => void,
  ) {
    window.addEventListener('keydown', this.onKeyDown, true);
  }

  update(snap: TutorialSnapshot): void {
    const key = [
      snap.mode,
      snap.stepIndex,
      snap.totalSteps,
      snap.currentStep?.id ?? '',
      snap.collapsed ? '1' : '0',
      snap.worldTemplate ?? 'custom',
      snap.playerName ?? '',
      snap.seatName ?? '',
      snap.completedSteps.length,
      snap.compassDone.join(','),
    ].join('|');
    if (key === this.lastKey) return;
    this.lastKey = key;

    this.node?.remove();
    this.node = null;

    if (snap.mode === 'welcome') {
      this.node = this.buildWelcome(snap);
    } else if (snap.mode === 'tour' && snap.currentStep) {
      this.node = snap.collapsed ? this.buildTourPill(snap) : this.buildTourCard(snap);
    } else if (snap.mode === 'compass') {
      this.node = snap.collapsed ? this.buildCompassPill(snap) : this.buildCompassCard(snap);
    }

    if (this.node) this.parent.appendChild(this.node);
  }

  destroy(): void {
    window.removeEventListener('keydown', this.onKeyDown, true);
    this.node?.remove();
    this.node = null;
    this.lastKey = '';
  }

  private buildWelcome(snap: TutorialSnapshot): HTMLElement {
    const copy = WORLD_WELCOME_COPY[snap.worldTemplate ?? 'custom'] ?? WORLD_WELCOME_COPY.custom;
    const veil = mkEl('div', 'tut-welcome-veil');
    const card = mkEl('div', 'tut-welcome-card fo-frame');
    card.setAttribute('role', 'dialog');
    card.setAttribute('aria-label', copy.title);
    appendFolioCorners(card);

    card.append(
      mkEl('div', 'tut-welcome-kicker', copy.kicker),
      mkEl('h2', 'tut-welcome-title', copy.title),
      createFolioDivider(),
    );

    if (snap.playerName || snap.seatName) {
      const parts = [snap.playerName, snap.seatName ? `at ${snap.seatName}` : null].filter(Boolean);
      card.appendChild(mkEl('div', 'tut-welcome-meta', parts.join(' · ')));
    }

    const body = mkEl('p', 'tut-welcome-body');
    setRichText(body, copy.body);

    const actions = mkEl('div', 'tut-welcome-actions');
    actions.append(
      mkBtn('fo-btn fo-btn-gold', 'Begin Guided Tour', () => this.controller.acceptWelcome('tour')),
      mkBtn('fo-btn', 'Play Free (Keep First-Time Tips)', () =>
        this.controller.acceptWelcome('tips_only'),
      ),
      mkBtn('tut-link-btn', 'No Tips', () => this.controller.acceptWelcome('silent')),
    );

    card.append(body, actions);
    veil.appendChild(card);
    return veil;
  }

  private buildTourPill(snap: TutorialSnapshot): HTMLElement {
    const step = snap.currentStep!;
    const btn = mkEl('button', 'tut-pill fo-pill');
    btn.type = 'button';
    btn.title = 'Expand Guided Tour';
    btn.setAttribute('aria-label', 'Expand Guided Tour');
    btn.append(
      foIconEl('journal'),
      mkEl('span', 'tut-pill-text', `Step ${snap.stepIndex + 1}/${snap.totalSteps} · ${step.title}`),
      foIconEl('chevron-down'),
    );
    btn.addEventListener('click', () => this.controller.setCollapsed(false));
    return btn;
  }

  private buildTourCard(snap: TutorialSnapshot): HTMLElement {
    const step = snap.currentStep!;
    const ch = snap.currentChapter;
    const total = Math.max(1, snap.totalSteps);
    const num = Math.min(total, snap.stepIndex + 1);

    const card = mkEl('aside', 'tut-tracker fo-frame');
    card.setAttribute('aria-label', 'Guided Tour');
    card.dataset.stepId = step.id;

    const head = mkEl('div', 'tut-head');
    head.append(
      mkEl('span', 'tut-ch-label', ch ? `Ch. ${ch.roman} · ${ch.title}` : 'Guided Tour'),
      mkEl('span', 'tut-count', `${num} / ${total}`),
    );

    const bar = mkEl('div', 'tut-progress');
    const fill = mkEl('div', 'tut-progress-fill');
    fill.style.width = `${Math.round((num / total) * 100)}%`;
    bar.appendChild(fill);

    const body = mkEl('div', 'tut-step-body');
    setRichText(body, step.instruction);
    card.append(head, bar, mkEl('div', 'tut-step-title', step.title), body);

    if (step.tip) {
      const tip = mkEl('div', 'tut-step-tip');
      setRichText(tip, step.tip);
      card.appendChild(tip);
    }

    const backBtn = mkBtn('fo-btn', 'Back', () => this.controller.prevStep());
    backBtn.disabled = snap.stepIndex <= 0;
    const actions = mkEl('div', 'tut-actions');
    actions.append(
      backBtn,
      mkBtn('fo-btn', 'Skip', () => this.controller.skipCurrentStep()),
      mkBtn('fo-btn', 'Codex', () => this.onOpenCodex({ tab: 'guide', entryId: step.codexId })),
      mkBtn('fo-btn', 'Collapse', () => this.controller.setCollapsed(true)),
      mkBtn('tut-link-btn', 'End tour', () => this.controller.endTour(false)),
    );
    card.appendChild(actions);
    return card;
  }

  private buildCompassPill(snap: TutorialSnapshot): HTMLElement {
    const btn = mkEl('button', 'tut-pill fo-pill');
    btn.type = 'button';
    btn.title = 'Expand First-Week Compass';
    btn.setAttribute('aria-label', 'Expand First-Week Compass');
    btn.append(
      foIconEl('map'),
      mkEl(
        'span',
        'tut-pill-text',
        `First-Week Compass · ${snap.compassDone.length}/${COMPASS_MILESTONES.length}`,
      ),
      foIconEl('chevron-down'),
    );
    btn.addEventListener('click', () => this.controller.setCollapsed(false));
    return btn;
  }

  private buildCompassCard(snap: TutorialSnapshot): HTMLElement {
    const doneSet = new Set(snap.compassDone);
    const card = mkEl('aside', 'tut-compass fo-frame');
    card.setAttribute('aria-label', 'First-Week Compass');

    const head = mkEl('div', 'tut-head');
    const right = mkEl('div', 'tut-head-right');
    const collapseBtn = mkEl('button', 'tut-icon-btn');
    collapseBtn.type = 'button';
    collapseBtn.title = 'Collapse';
    collapseBtn.setAttribute('aria-label', 'Collapse compass');
    collapseBtn.appendChild(foIconEl('chevron-up'));
    collapseBtn.addEventListener('click', () => this.controller.setCollapsed(true));
    right.append(
      mkEl('span', 'tut-count', `${doneSet.size} / ${COMPASS_MILESTONES.length}`),
      collapseBtn,
    );
    head.append(mkEl('span', 'tut-ch-label', 'First-Week Compass'), right);

    const list = mkEl('ul', 'tut-compass-list');
    for (const m of COMPASS_MILESTONES) {
      const done = doneSet.has(m.id);
      const li = mkEl('li', done ? 'tut-compass-item done' : 'tut-compass-item');
      li.dataset.milestoneId = m.id;
      const check = mkEl('span', 'tut-compass-check', done ? '✓' : '');
      check.setAttribute('aria-hidden', 'true');

      const btn = mkEl('button', 'tut-compass-btn');
      btn.type = 'button';
      btn.title = 'Read in Codex';
      const hint = mkEl('span', 'tut-compass-hint');
      setRichText(hint, m.hint);
      btn.append(mkEl('span', 'tut-compass-title', m.title), hint);
      btn.addEventListener('click', () => this.onOpenCodex({ tab: 'guide', entryId: m.codexId }));

      li.append(check, btn);
      list.appendChild(li);
    }

    const actions = mkEl('div', 'tut-actions');
    actions.append(
      mkBtn('fo-btn', 'Codex', () => this.onOpenCodex({ tab: 'tour' })),
      mkBtn('tut-link-btn', 'Dismiss', () => this.controller.dismissCompass()),
    );
    card.append(head, list, actions);
    return card;
  }
}
