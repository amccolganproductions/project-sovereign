/**
 * Reactive TutorialController: coordinates the Guided Opening Tour, First-Week
 * Compass, Contextual First-Time Guides, persistence, and `tutorial-pause-pulse`.
 */
import { getContextualGuideById, isSpoilerSatisfied } from './codexData';
import { COMPASS_MILESTONES, TUTORIAL_STEPS, getChapterById, getStepIndexForChapter } from './curriculum';
import { defaultWorldState, normalizeWorldTemplate, readProfile, readWorldState, writeProfile, writeWorldState } from './store';
import {
  TUTORIAL_ACTION_EVENT,
  type ContextualGuide, type TutorialActionEventDetail, type TutorialActionKind,
  type TutorialContextFlags, type TutorialControllerOptions, type TutorialProfileState,
  type TutorialSnapshot, type TutorialWorldEnterOptions, type TutorialWorldState,
} from './types';

const SUPPRESS_CARRY_MS = 1500;

function clampStep(index: number): number {
  return TUTORIAL_STEPS.length === 0 ? 0 : Math.max(0, Math.min(TUTORIAL_STEPS.length - 1, Math.floor(index)));
}

function isWebdriverAutoStartSuppressed(): boolean {
  if (typeof navigator === 'undefined' || !navigator.webdriver) return false;
  try { return new URLSearchParams(window.location.search).get('tutorial') !== '1'; } catch { return true; }
}

export class TutorialController {
  private readonly opts: TutorialControllerOptions;
  private profile: TutorialProfileState;
  private worldId: string | null = null;
  private worldState: TutorialWorldState = defaultWorldState(null);
  private playerName: string | null = null;
  private seatName: string | null = null;
  private activeContextual: ContextualGuide | null = null;
  private recentSuppressed: { ids: readonly string[]; until: number } | null = null;
  private contextFlags: TutorialContextFlags = { isVampire: false, hasWitchcraft: false };
  private tipsEnabled: boolean;
  private readonly listeners = new Set<(snap: TutorialSnapshot) => void>();
  private cachedSnap: TutorialSnapshot | null = null;
  private destroyed = false;
  private readonly onActionEvent: (e: Event) => void;

  constructor(opts: TutorialControllerOptions = {}) {
    this.opts = opts;
    this.profile = readProfile();
    this.tipsEnabled = opts.readTipsEnabled ? !!opts.readTipsEnabled() : true;
    this.readContextFlags();
    this.onActionEvent = (e: Event): void => {
      if (this.destroyed) return;
      const d = (e as CustomEvent<TutorialActionEventDetail | undefined>).detail;
      if (d?.kind) this.notifyAction(d.kind, d.detail);
    };
    if (typeof window !== 'undefined') window.addEventListener(TUTORIAL_ACTION_EVENT, this.onActionEvent);
  }

  get snapshot(): TutorialSnapshot {
    if (this.cachedSnap) return this.cachedSnap;
    const stepIndex = clampStep(this.worldState.stepIndex);
    const currentStep = this.worldState.mode === 'tour' ? (TUTORIAL_STEPS[stepIndex] ?? null) : null;
    this.cachedSnap = {
      worldId: this.worldId,
      worldTemplate: this.worldState.worldTemplate,
      playerName: this.playerName,
      seatName: this.seatName,
      mode: this.worldState.mode,
      stepIndex,
      totalSteps: TUTORIAL_STEPS.length,
      currentStep,
      currentChapter: currentStep ? getChapterById(currentStep.chapterId) : null,
      completedSteps: [...this.worldState.completedSteps],
      skippedSteps: [...this.worldState.skippedSteps],
      compassDone: [...this.worldState.compassDone],
      collapsed: this.worldState.collapsed,
      activeContextual: this.activeContextual,
      tipsEnabled: this.tipsEnabled,
      seenGuides: [...this.profile.seenGuides],
      contextFlags: { ...this.contextFlags },
    };
    return this.cachedSnap;
  }

  subscribe(fn: (snap: TutorialSnapshot) => void): () => void {
    this.listeners.add(fn);
    return () => { this.listeners.delete(fn); };
  }

  onWorldEntered(opts: TutorialWorldEnterOptions): void {
    if (this.destroyed) return;
    this.worldId = opts.worldId;
    this.playerName = opts.playerName ?? null;
    this.seatName = opts.seatName ?? null;
    this.activeContextual = null;
    this.recentSuppressed = null;
    this.profile = readProfile();
    if (this.opts.readTipsEnabled) this.tipsEnabled = !!this.opts.readTipsEnabled();
    this.readContextFlags();

    const template = normalizeWorldTemplate(opts.tutorialOf);
    if (opts.isFresh) {
      this.worldState = defaultWorldState(template);
      if (!isWebdriverAutoStartSuppressed()) {
        this.worldState.mode = template === 'tutoria' ? 'tour' : 'welcome';
        this.persistWorld();
      }
    } else {
      const saved = readWorldState(opts.worldId);
      if (saved) {
        saved.stepIndex = clampStep(saved.stepIndex);
        if (saved.worldTemplate === null && template !== null) saved.worldTemplate = template;
        this.worldState = saved;
      } else {
        this.worldState = defaultWorldState(template);
      }
    }
    this.emit();
  }

  startTour(chapterId?: string): void {
    if (this.destroyed) return;
    this.activeContextual = null;
    this.recentSuppressed = null;
    if (chapterId) {
      const idx = getStepIndexForChapter(chapterId);
      this.worldState.stepIndex = idx >= 0 ? idx : 0;
    } else if (
      this.worldState.mode !== 'tour' &&
      (this.worldState.mode !== 'dismissed' || this.worldState.completedSteps.length >= TUTORIAL_STEPS.length)
    ) {
      this.worldState.stepIndex = 0;
    } else {
      this.worldState.stepIndex = clampStep(this.worldState.stepIndex);
    }
    this.worldState.mode = 'tour';
    this.worldState.collapsed = false;
    this.persistWorld();
    this.emit();
  }

  acceptWelcome(choice: 'tour' | 'tips_only' | 'silent'): void {
    if (this.destroyed) return;
    this.activeContextual = null;
    this.worldState.collapsed = false;
    if (choice === 'tour') {
      this.worldState.mode = 'tour';
      this.worldState.stepIndex = 0;
    } else {
      this.worldState.mode = 'dismissed';
      const wantTips = choice === 'tips_only';
      if (this.tipsEnabled !== wantTips) {
        this.tipsEnabled = wantTips;
        this.opts.writeTipsEnabled?.(wantTips);
      }
    }
    this.persistWorld();
    this.emit();
  }

  skipCurrentStep(): void {
    if (this.destroyed || this.worldState.mode !== 'tour') return;
    const step = TUTORIAL_STEPS[clampStep(this.worldState.stepIndex)];
    if (!step) return;
    if (!this.worldState.completedSteps.includes(step.id) && !this.worldState.skippedSteps.includes(step.id)) {
      this.worldState.skippedSteps = [...this.worldState.skippedSteps, step.id];
    }
    this.advanceAfterStep();
    this.persistWorld();
    this.emit();
  }

  prevStep(): void {
    if (this.destroyed || this.worldState.mode !== 'tour' || this.worldState.stepIndex <= 0) return;
    this.worldState.stepIndex = clampStep(this.worldState.stepIndex - 1);
    this.persistWorld();
    this.emit();
  }

  endTour(showCompass = false): void {
    if (this.destroyed) return;
    this.activeContextual = null;
    this.recentSuppressed = null;
    this.worldState.mode = showCompass ? 'compass' : 'dismissed';
    if (showCompass) this.worldState.collapsed = false;
    this.persistWorld();
    this.emit();
  }

  setCollapsed(collapsed: boolean): void {
    if (this.destroyed || this.worldState.collapsed === !!collapsed) return;
    this.worldState.collapsed = !!collapsed;
    this.persistWorld();
    this.emit();
  }

  dismissCompass(): void {
    if (this.destroyed) return;
    const allDone = COMPASS_MILESTONES.every((m) => this.worldState.compassDone.includes(m.id));
    this.worldState.mode = allDone ? 'done' : 'dismissed';
    this.persistWorld();
    this.emit();
  }

  completeCompassMilestone(id: string): void {
    if (this.destroyed || !COMPASS_MILESTONES.some((m) => m.id === id) || this.worldState.compassDone.includes(id)) return;
    this.worldState.compassDone = [...this.worldState.compassDone, id];
    this.persistWorld();
    this.emit();
  }

  notifyAction(kind: TutorialActionKind, detail?: Record<string, unknown>): void {
    void detail;
    if (this.destroyed) return;
    let changed = false;
    for (const m of COMPASS_MILESTONES) {
      if (m.completeOn.includes(kind) && !this.worldState.compassDone.includes(m.id)) {
        this.worldState.compassDone = [...this.worldState.compassDone, m.id];
        changed = true;
      }
    }
    if (this.worldState.mode === 'tour') {
      const step = TUTORIAL_STEPS[clampStep(this.worldState.stepIndex)];
      if (step && step.completeOn.includes(kind)) {
        if (step.suppressGuides?.length) {
          this.recentSuppressed = { ids: step.suppressGuides, until: Date.now() + SUPPRESS_CARRY_MS };
        }
        if (!this.worldState.completedSteps.includes(step.id)) {
          this.worldState.completedSteps = [...this.worldState.completedSteps, step.id];
        }
        if (this.worldState.skippedSteps.includes(step.id)) {
          this.worldState.skippedSteps = this.worldState.skippedSteps.filter((s) => s !== step.id);
        }
        this.advanceAfterStep();
        changed = true;
      }
    }
    if (changed) { this.persistWorld(); this.emit(); }
  }

  triggerContextual(guideId: string): boolean {
    if (this.destroyed || !this.tipsEnabled || this.activeContextual !== null || this.worldState.mode === 'welcome') return false;
    const guide = getContextualGuideById(guideId);
    if (!guide || this.profile.seenGuides.includes(guide.id)) return false;

    this.readContextFlags();
    if (!isSpoilerSatisfied(guide.requires, this.contextFlags)) return false;

    if (this.worldState.mode === 'tour') {
      const step = TUTORIAL_STEPS[clampStep(this.worldState.stepIndex)];
      if (step?.suppressGuides?.includes(guide.id)) return false;
    }
    if (this.recentSuppressed && Date.now() <= this.recentSuppressed.until && this.recentSuppressed.ids.includes(guide.id)) {
      return false;
    }

    this.activeContextual = guide;
    this.saveProfile({ seenGuides: [...this.profile.seenGuides, guide.id] });
    this.emit();
    return true;
  }

  dismissContextual(muteAll = false): void {
    if (this.destroyed || (!this.activeContextual && !muteAll)) return;
    this.activeContextual = null;
    if (muteAll && this.tipsEnabled) {
      this.tipsEnabled = false;
      this.opts.writeTipsEnabled?.(false);
    }
    this.emit();
  }

  resetAllTips(): void {
    if (this.destroyed) return;
    this.recentSuppressed = null;
    this.saveProfile({ seenGuides: [] });
    this.activeContextual = null;
    this.emit();
  }

  setTipsEnabled(enabled: boolean): void {
    if (this.destroyed) return;
    const next = !!enabled;
    if (this.tipsEnabled === next && (next || this.activeContextual === null)) return;
    this.tipsEnabled = next;
    this.opts.writeTipsEnabled?.(next);
    if (!next) this.activeContextual = null;
    this.emit();
  }

  refreshContextFlags(): void {
    if (this.destroyed) return;
    const prevV = this.contextFlags.isVampire;
    const prevW = this.contextFlags.hasWitchcraft;
    this.readContextFlags();
    let changed = prevV !== this.contextFlags.isVampire || prevW !== this.contextFlags.hasWitchcraft;
    if (this.activeContextual && !isSpoilerSatisfied(this.activeContextual.requires, this.contextFlags)) {
      this.activeContextual = null;
      changed = true;
    }
    if (changed) this.emit();
  }

  destroy(): void {
    if (this.destroyed) return;
    this.destroyed = true;
    if (typeof window !== 'undefined') window.removeEventListener(TUTORIAL_ACTION_EVENT, this.onActionEvent);
    this.activeContextual = null;
    this.recentSuppressed = null;
    this.listeners.clear();
    this.syncPulsePause();
  }

  private advanceAfterStep(): void {
    const nextIdx = this.worldState.stepIndex + 1;
    if (nextIdx >= TUTORIAL_STEPS.length) {
      this.worldState.stepIndex = clampStep(TUTORIAL_STEPS.length - 1);
      this.worldState.mode = 'compass';
      this.worldState.collapsed = false;
      if (!this.profile.completedTourOnce) this.saveProfile({ completedTourOnce: true });
    } else {
      this.worldState.stepIndex = nextIdx;
    }
  }

  private saveProfile(patch: Partial<TutorialProfileState>): void {
    const base = readProfile();
    this.profile = {
      seenGuides: patch.seenGuides ?? [...this.profile.seenGuides],
      completedTourOnce: patch.completedTourOnce ?? this.profile.completedTourOnce,
      lastCodexId: patch.lastCodexId !== undefined ? patch.lastCodexId : base.lastCodexId,
    };
    writeProfile(this.profile);
  }

  private readContextFlags(): void {
    try {
      const f = this.opts.getContextFlags?.();
      if (f) this.contextFlags = { isVampire: f.isVampire === true, hasWitchcraft: f.hasWitchcraft === true };
    } catch { /* ignore transient provider errors */ }
  }

  private persistWorld(): void { if (this.worldId) writeWorldState(this.worldId, this.worldState); }

  private syncPulsePause(): void {
    if (typeof document === 'undefined' || !document.body) return;
    document.body.classList.toggle('tutorial-pause-pulse', !this.destroyed && (this.activeContextual !== null || this.worldState.mode === 'welcome'));
  }

  private emit(): void {
    this.cachedSnap = null;
    this.syncPulsePause();
    const snap = this.snapshot;
    for (const fn of [...this.listeners]) fn(snap);
  }
}
