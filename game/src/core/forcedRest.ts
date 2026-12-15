/**
 * Forced collapse/faint modal rest has been retired in favour of the natural
 * Energy vital and Exhausted condition. Exports remain as backward-compatible
 * no-ops so SceneManager, InteriorTier, and SettlementTier need no churn.
 */
import type { TierContext } from './SceneManager';
import type { FightState } from '../net/BackendAPI';

/** Retained tier hook shape for backward compatibility. */
export interface ForcedRestHooks {
  wakeToAmbush?(fight: FightState, events: string[]): Promise<void>;
  flushPendingRefresh?(): void;
  paused?(on: boolean): void;
}

/** No-op hook registration; returns an empty remover. */
export function setForcedRestHooks(_hooks: ForcedRestHooks): () => void {
  return () => {};
}

/** No-op service installer — forced collapse/faint no longer hijacks the clock. */
export function installForcedRest(_ctx: Pick<TierContext, 'ui' | 'api'>): void {}
