/** Shared contract for the three-layer in-game tutorial & Royal Codex. */

export const TUTORIAL_ACTION_EVENT = 'sovereign:tutorial-action';

export type WorldTemplateKind = 'tutoria' | 'tutrix' | null;
export type TutorialMode = 'idle' | 'welcome' | 'tour' | 'compass' | 'done' | 'dismissed';
export type CodexTab = 'guide' | 'tour' | 'controls';
export type SpoilerGate = 'vampire' | 'witchcraft';

export type TutorialActionKind =
  | 'camera_move' | 'player_walk' | 'floor_or_wall' | 'world_interact'
  | 'open_dossier' | 'advance_time' | 'open_calendar' | 'call_page'
  | 'parley_open' | 'parley_send' | 'parley_chip' | 'parley_leave'
  | 'open_matters' | 'open_council' | 'open_economy' | 'open_deeds'
  | 'open_map_overlay' | 'map_mode_change' | 'return_from_map'
  | 'enter_settlement' | 'roof_labels' | 'open_council_chamber'
  | 'open_moot_hearing' | 'open_intrigue' | 'open_towns' | 'open_military'
  | 'open_span' | 'open_route_planner' | 'open_letters' | 'toggle_sneak'
  | 'open_gathering' | 'sleep_bed' | 'trade_or_inn' | 'open_wardrobe';

export interface TutorialContextFlags {
  isVampire: boolean;
  hasWitchcraft: boolean;
}

export interface TutorialChapter {
  id: string;
  roman: string;
  title: string;
  summary: string;
}

export interface TutorialStep {
  id: string;
  chapterId: string;
  title: string;
  /** Plain English with inline `[[Key]]` tokens rendered as `<kbd class="cm-kbd">`. */
  instruction: string;
  /** Short pitfall / why-it-matters note. */
  tip: string;
  /** Optional CSS selector inside `#ui` to ring in gold. */
  highlightSelector?: string;
  /** Codex entry id for "Read more". */
  codexId: string;
  /** Any of these action kinds completes the step. */
  completeOn: readonly TutorialActionKind[];
  /** Contextual guide ids suppressed while this step is active. */
  suppressGuides?: readonly string[];
}

export interface CompassMilestone {
  id: string;
  title: string;
  hint: string;
  codexId: string;
  completeOn: readonly TutorialActionKind[];
}

export interface ContextualGuide {
  id: string;
  kicker: string;
  title: string;
  /** 2–3 short bullet lines (supports `[[Key]]` tokens). */
  bullets: readonly string[];
  codexId: string;
  requires?: SpoilerGate;
}

export interface CodexCategory {
  id: string;
  title: string;
  icon: string;
}

export interface CodexEntry {
  id: string;
  categoryId: string;
  title: string;
  summary: string;
  /** Short paragraphs/bullets (supports `[[Key]]` tokens). */
  sections: ReadonlyArray<{ heading?: string; body: readonly string[] }>;
  keywords: readonly string[];
  requires?: SpoilerGate;
}

export interface PitfallItem {
  problem: string;
  answer: string;
}

export interface TutorialSnapshot {
  worldId: string | null;
  worldTemplate: WorldTemplateKind;
  playerName: string | null;
  seatName: string | null;
  mode: TutorialMode;
  stepIndex: number;
  totalSteps: number;
  currentStep: TutorialStep | null;
  currentChapter: TutorialChapter | null;
  completedSteps: readonly string[];
  skippedSteps: readonly string[];
  compassDone: readonly string[];
  collapsed: boolean;
  activeContextual: ContextualGuide | null;
  tipsEnabled: boolean;
  seenGuides: readonly string[];
  contextFlags: TutorialContextFlags;
}

export interface TutorialProfileState {
  seenGuides: string[];
  completedTourOnce: boolean;
  lastCodexId: string | null;
}

export interface TutorialWorldState {
  mode: TutorialMode;
  stepIndex: number;
  completedSteps: string[];
  skippedSteps: string[];
  compassDone: string[];
  collapsed: boolean;
  worldTemplate: WorldTemplateKind;
}

export interface TutorialControllerOptions {
  getContextFlags?: () => TutorialContextFlags;
  readTipsEnabled?: () => boolean;
  writeTipsEnabled?: (v: boolean) => void;
}

export interface TutorialWorldEnterOptions {
  worldId: string;
  isFresh: boolean;
  tutorialOf?: string | null;
  playerName?: string | null;
  seatName?: string | null;
}

export interface TutorialActionEventDetail {
  kind: TutorialActionKind;
  detail?: Record<string, unknown>;
}

/** Dispatch a tutorial progress action on `window` for `TutorialController`. */
export function emitTutorialAction(kind: TutorialActionKind, detail?: Record<string, unknown>): void {
  if (typeof window === 'undefined') return;
  window.dispatchEvent(new CustomEvent<TutorialActionEventDetail>(TUTORIAL_ACTION_EVENT, { detail: { kind, detail } }));
}
