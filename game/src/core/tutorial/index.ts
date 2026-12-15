/** Barrel export for the Tutorial State Engine, Curriculum, Compass & Royal Codex data. */
export {
  TUTORIAL_ACTION_EVENT, emitTutorialAction,
  type CodexCategory, type CodexEntry, type CodexTab, type CompassMilestone,
  type ContextualGuide, type PitfallItem, type SpoilerGate, type TutorialActionEventDetail,
  type TutorialActionKind, type TutorialChapter, type TutorialContextFlags,
  type TutorialControllerOptions, type TutorialMode, type TutorialProfileState,
  type TutorialSnapshot, type TutorialStep, type TutorialWorldEnterOptions,
  type TutorialWorldState, type WorldTemplateKind,
} from './types';

export {
  PROFILE_STORAGE_KEY, WORLD_STORAGE_PREFIX, clearWorldState, defaultProfileState,
  defaultWorldState, normalizeWorldTemplate, readProfile, readWorldState,
  worldStorageKey, writeProfile, writeWorldState,
} from './store';

export {
  COMPASS_MILESTONES, TUTORIAL_CHAPTERS, TUTORIAL_STEPS, WORLD_WELCOME_COPY,
  getChapterById, getStepIndexForChapter,
} from './curriculum';

export {
  CODEX_CATEGORIES, CODEX_ENTRIES, CONTEXTUAL_GUIDES, PITFALL_ITEMS,
  getCodexEntryById, getContextualGuideById, isSpoilerSatisfied,
  visibleCodexEntries, visibleContextualGuides,
} from './codexData';

export { TutorialController } from './controller';
