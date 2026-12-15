/**
 * Single mount facade for the entire tutorial & Royal Codex UI layer inside `#ui`.
 */
import type { TutorialController, TutorialSnapshot } from '../../core/tutorial';
import { CodexWindow, type CodexOpenOptions } from './CodexWindow';
import { ContextualGuideCard } from './ContextualGuideCard';
import { TutorialHighlight } from './TutorialHighlight';
import { TutorialTracker } from './TutorialTracker';

export { CodexWindow, type CodexOpenOptions } from './CodexWindow';
export { ContextualGuideCard } from './ContextualGuideCard';
export { TutorialHighlight, renderRichText, setRichText } from './TutorialHighlight';
export { TutorialTracker } from './TutorialTracker';

export class TutorialSystem {
  readonly controller: TutorialController;
  readonly codex: CodexWindow;
  readonly highlight: TutorialHighlight;
  readonly tracker: TutorialTracker;
  readonly contextual: ContextualGuideCard;
  private readonly unsub: () => void;

  constructor(parent: HTMLElement, controller: TutorialController) {
    this.controller = controller;
    this.codex = new CodexWindow(parent, controller);
    this.highlight = new TutorialHighlight(parent);

    const openCodex = (opts: CodexOpenOptions): void => this.codex.open(opts);
    this.tracker = new TutorialTracker(parent, controller, openCodex);
    this.contextual = new ContextualGuideCard(parent, controller, (entryId) =>
      this.codex.open({ tab: 'guide', entryId }),
    );

    this.unsub = controller.subscribe((snap) => this.sync(snap));
    this.sync(controller.snapshot);
  }

  private sync(snap: TutorialSnapshot): void {
    this.tracker.update(snap);
    this.contextual.update(snap);
    this.codex.update(snap);

    const showRing =
      snap.mode === 'tour' &&
      !snap.collapsed &&
      !snap.activeContextual &&
      !!snap.currentStep?.highlightSelector;
    this.highlight.setTarget(showRing ? snap.currentStep!.highlightSelector! : null);
  }

  destroy(): void {
    this.unsub();
    this.highlight.destroy();
    this.tracker.destroy();
    this.contextual.destroy();
    this.codex.destroy();
  }
}
