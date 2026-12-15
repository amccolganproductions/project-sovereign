/**
 * THE CHARTER WAIT (Towns, JourneyBar.layCharter) - pure, so a node check can run it.
 *
 * The law it keeps (commit 3e6d7c93): the world stands still under a build; a tick never
 * runs while a raise call holds the build. layCharter asks /api/raise-ahead (charterOnly)
 * until the charter stands. A `busy` answer means ANOTHER raise holds the build lock (a city
 * charter step is 45-63 s), so busy polls are waiting, not steps: they do not count against
 * the step bound (a 60-step bound with 500 ms polls fell out after 30 s - mid-build - and
 * the ride ticked into the build). Waiting has a wall-clock limit instead, and running out
 * of either bound is NOT ready: the caller must not let the clock move.
 */

export interface CharterAnswer {
  ok: boolean;
  done?: boolean;
  busy?: boolean;
  charter?: boolean;
}

/** 'done': raised (or nothing to raise); 'charter': the charter stands; 'timeout': neither. */
export type CharterOutcome<R> =
  | { kind: 'done'; r: R }
  | { kind: 'charter'; r: R }
  | { kind: 'timeout' };

/** How long a busy build may hold the charter before the ride gives up waiting (>= 180 s). */
export const CHARTER_WAIT_MS = 240_000;
/** Real steps (non-busy answers): drawing the streets, then the laying, is two or three. */
export const CHARTER_MAX_STEPS = 60;
export const CHARTER_BUSY_POLL_MS = 500;

export async function awaitCharter<R extends CharterAnswer>(
  step: () => Promise<R>,
  opts: {
    sleep: (ms: number) => Promise<void>;
    now: () => number;
    onAnswer?: (r: R) => void;
    maxSteps?: number;
    limitMs?: number;
    busyMs?: number;
  },
): Promise<CharterOutcome<R>> {
  const maxSteps = opts.maxSteps ?? CHARTER_MAX_STEPS;
  const limitMs = opts.limitMs ?? CHARTER_WAIT_MS;
  const busyMs = opts.busyMs ?? CHARTER_BUSY_POLL_MS;
  const start = opts.now();
  let steps = 0;
  while (steps < maxSteps && opts.now() - start < limitMs) {
    const r = await step();
    opts.onAnswer?.(r);
    if (!r.ok || r.done) return { kind: 'done', r };
    if (r.busy) {
      await opts.sleep(busyMs);
      continue; // waiting on another holder of the build: not a step
    }
    steps += 1;
    if (r.charter) return { kind: 'charter', r };
  }
  return { kind: 'timeout' };
}
