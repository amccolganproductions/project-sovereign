/** Safe `localStorage` persistence for profile-wide and per-world tutorial state. */
import type { TutorialMode, TutorialProfileState, TutorialWorldState, WorldTemplateKind } from './types';

export const PROFILE_STORAGE_KEY = 'sovereign:tutorial:profile';
export const WORLD_STORAGE_PREFIX = 'sovereign:tutorial:world:';

const VALID_MODES = new Set<TutorialMode>(['idle', 'welcome', 'tour', 'compass', 'done', 'dismissed']);

export function normalizeWorldTemplate(raw: string | null | undefined): WorldTemplateKind {
  const s = (raw ?? '').trim().toLowerCase();
  return s === 'tutoria' ? 'tutoria' : s === 'tutrix' ? 'tutrix' : null;
}

export function defaultProfileState(): TutorialProfileState {
  return { seenGuides: [], completedTourOnce: false, lastCodexId: null };
}

export function defaultWorldState(worldTemplate: WorldTemplateKind = null): TutorialWorldState {
  return { mode: 'idle', stepIndex: 0, completedSteps: [], skippedSteps: [], compassDone: [], collapsed: false, worldTemplate };
}

function cleanList(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const item of raw) {
    if (typeof item === 'string' && item.length > 0 && !seen.has(item)) {
      seen.add(item);
      out.push(item);
    }
  }
  return out;
}

function readJson(key: string): Record<string, unknown> | null {
  try {
    if (typeof localStorage === 'undefined') return null;
    const raw = localStorage.getItem(key);
    if (!raw) return null;
    const parsed: unknown = JSON.parse(raw);
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? (parsed as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

function writeJson(key: string, value: unknown): void {
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* storage denied or full — in-memory state keeps working for this session */
  }
}

export function readProfile(): TutorialProfileState {
  const d = readJson(PROFILE_STORAGE_KEY);
  if (!d) return defaultProfileState();
  return {
    seenGuides: cleanList(d.seenGuides),
    completedTourOnce: d.completedTourOnce === true,
    lastCodexId: typeof d.lastCodexId === 'string' && d.lastCodexId ? d.lastCodexId : null,
  };
}

export function writeProfile(profile: TutorialProfileState): void {
  writeJson(PROFILE_STORAGE_KEY, {
    seenGuides: cleanList(profile.seenGuides),
    completedTourOnce: !!profile.completedTourOnce,
    lastCodexId: profile.lastCodexId ?? null,
  });
}

export function worldStorageKey(worldId: string): string {
  return `${WORLD_STORAGE_PREFIX}${worldId}`;
}

export function readWorldState(worldId: string): TutorialWorldState | null {
  if (!worldId) return null;
  const d = readJson(worldStorageKey(worldId));
  if (!d) return null;
  const rawMode = typeof d.mode === 'string' ? (d.mode as TutorialMode) : 'idle';
  const stepIndex = typeof d.stepIndex === 'number' && Number.isFinite(d.stepIndex) ? Math.max(0, Math.floor(d.stepIndex)) : 0;
  return {
    mode: VALID_MODES.has(rawMode) ? rawMode : 'idle',
    stepIndex,
    completedSteps: cleanList(d.completedSteps),
    skippedSteps: cleanList(d.skippedSteps),
    compassDone: cleanList(d.compassDone),
    collapsed: d.collapsed === true,
    worldTemplate: normalizeWorldTemplate(typeof d.worldTemplate === 'string' ? d.worldTemplate : null),
  };
}

export function writeWorldState(worldId: string, state: TutorialWorldState): void {
  if (!worldId) return;
  writeJson(worldStorageKey(worldId), {
    mode: state.mode,
    stepIndex: Math.max(0, Math.floor(state.stepIndex)),
    completedSteps: cleanList(state.completedSteps),
    skippedSteps: cleanList(state.skippedSteps),
    compassDone: cleanList(state.compassDone),
    collapsed: !!state.collapsed,
    worldTemplate: state.worldTemplate,
  });
}

export function clearWorldState(worldId: string): void {
  if (!worldId) return;
  try {
    if (typeof localStorage !== 'undefined') localStorage.removeItem(worldStorageKey(worldId));
  } catch {
    /* ignore storage errors */
  }
}
