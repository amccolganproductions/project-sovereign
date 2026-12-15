/**
 * THE IDLE ENGINE'S REAL-TIME DRIP — the ONE client pulse loop (on-foot P1.3, swarm S4.4).
 *
 * The keep's loop (InteriorTier) and the grounds' (core/groundsPulse, a0678d8b: "mirrors
 * InteriorTier's own pulse gate for gate and is deliberately NOT a refactor of it") drifted:
 * every feature wired into the keep's since 2026-09-23 - the page chip's sovereign:idle-pulse,
 * fight sync, the span-book gate, a fetched soul stepping into the open talk - never reached
 * the street. One driver now; each tier hands it only its own callbacks.
 *
 * Playtest 2026-09-23 (why the grounds pulse at all): the lord went down to the muster at the
 * gate and his party never came - the gathering runs on the idle pulse, and only the keep sent
 * one. The castle grounds count as the castle; towns drip too (Living Towns, 2026-11-10).
 *
 *   - OFF under automation (navigator.webdriver). Never remove this gate: specs and
 *     screenshots need a still world, and the offline probes and scenario_harness reach
 *     /api/idle/pulse directly anyway.
 *   - skipped while the tab is hidden, a full-screen menu is open (body.menu-open: the pause
 *     menu freezes the drip), the Span's book holds the days (body.span-book-open: it steps
 *     them itself), the tier's own pause (the keep: the lord asleep), or a pulse is in flight;
 *   - THE CONDUCTOR (2026-10-06): the server says when to come back (`next_pulse_ms`: the
 *     in-flight job's expected finish, 1.5-10 s, or 20 s when nothing at all can act), and the
 *     loop follows it, strictly serial. A pulse with no such field (an error, a throttled
 *     answer, a pulse that ran no fort pump) keeps the old cadence: 6 s while the household
 *     works, lazing to 20 s after three quiet pulses. `perk` (time moved) snaps it back to 6 s;
 *     `wake` (a threshold crossed) pulses at once.
 *
 * The pulse buys no time, ever (main.idle_pulse). Deliberately kept running mid-parley: that
 * is how someone can come knocking on your audience.
 */
import type { TierContext } from './SceneManager';
import type { ChatTurnPayload } from '../net/BackendAPI';
import type { PulseHeardCry, PulseSceneTalk } from './sceneTalk';
import { rosterInActiveParley } from './parley';

/**
 * WHAT HE OVERHEARD, handed to the tier (Towns B4). The pulse carries `scene_talk`
 * (npc_scene.pop_scene_talk) and `heard_cries`; the driver only forwards them: the tier owns
 * the bodies, so the tier decides who is in earshot and where a bubble hangs (core/sceneTalk).
 */
export interface GroundsHeard {
  sceneTalk?: PulseSceneTalk;
  heardCries?: PulseHeardCry[];
}

type Pulse = Awaited<ReturnType<TierContext['api']['idlePulse']>>;

export interface IdlePulseHooks {
  /** The tier's own pause besides the shared gates (the keep: the lord asleep). Also read
   *  when a pulse lands: one in flight when he lay down is stale by morning. */
  paused?(): boolean;
  /** The drawn bodies for the server's drift detector (body authority P4). */
  bodySnapshot?(): Record<string, [string | null, string, boolean]> | undefined;
  /** What he overheard (the tier owns the bodies). */
  onHeard?(heard: GroundsHeard): void;
  /** The tier's own business before the events are shown (the hall's reception, a guest's
   *  stay, the editor switch). */
  beforeEvents?(p: Pulse): void;
  /** ...and after (the knock at his door). */
  afterEvents?(p: Pulse): void;
  /** `refresh`: someone moved, spoke or took a pose - re-read the tier's people. */
  onRefresh(): void;
  /** Souls the server's drift detector names (pose_drift). */
  onDrift?(cids: string[]): void;
}

export interface IdlePulseDriver {
  stop(): void;
  /** Time moved: cooldowns may have lapsed — the drip perks back up. */
  perk(): void;
  /** A threshold crossed: ask the world at once (the lazy cadence is for a lord standing still). */
  wake(): void;
}

const PULSE_MS = 6_000;
const PULSE_LAZY_MS = 20_000;

export function startIdlePulse(ctx: Pick<TierContext, 'api' | 'ui'>, hooks: IdlePulseHooks): IdlePulseDriver {
  let stopped = false;
  let busy = false;
  let quiet = 0;
  let nextMs: number | undefined;
  let timer: number | undefined;

  const schedule = (ms: number): void => {
    if (navigator.webdriver || stopped) return;
    window.clearTimeout(timer);
    timer = window.setTimeout(pulseOnce, ms);
  };

  const pulseOnce = (): void => {
    if (stopped) return;
    // menu-open: the pause menu (or any full-screen menu) freezes the drip.
    // span-book-open: the Span's book holds the days (it steps them itself).
    // map-overlay-open: the ground scene is frozen beneath the map overlay.
    // tutorial-pause-pulse: a contextual tutorial card is open for reading.
    const body = document.body.classList;
    if (document.hidden || busy || hooks.paused?.() || body.contains('menu-open')
        || body.contains('span-book-open') || body.contains('map-overlay-open')
        || body.contains('tutorial-pause-pulse')) {
      schedule(PULSE_MS);
      return;
    }
    busy = true;
    nextMs = undefined;
    void (async () => {
      try {
        const p = await ctx.api.idlePulse(hooks.bodySnapshot?.());
        if (stopped || hooks.paused?.() || document.body.classList.contains('map-overlay-open')) return;
        if (typeof p.next_pulse_ms === 'number' && Number.isFinite(p.next_pulse_ms)) {
          nextMs = Math.max(500, Math.min(30_000, p.next_pulse_ms));
        }
        // THE DRIP IS WHERE HIS HUNGER SHOWS. No clock moves here, but his bars drain in
        // game minutes and the strip would otherwise stand still until he next spoke or walked.
        ctx.ui.applyNeeds(p);
        // The page's Call chip (on an errand / here / coming) follows the pulse.
        window.dispatchEvent(new Event('sovereign:idle-pulse'));
        // WHAT THE LORD HEARD (conductor phase 3): the bubbles of a talk he is not in carry a
        // Join button only while none is open. A parley opened by any door finds the buttons
        // gone within a pulse.
        if (ctx.ui.dialogue.isOpen) ctx.ui.bubbles.stripJoins();
        const heard = p as typeof p & { scene_talk?: PulseSceneTalk; heard_cries?: PulseHeardCry[] };
        if (hooks.onHeard && (heard.scene_talk || heard.heard_cries?.length)) {
          try {
            hooks.onHeard({ sceneTalk: heard.scene_talk, heardCries: heard.heard_cries });
          } catch (err) {
            console.warn('[pulse] overheard talk not voiced:', err);
          }
        }
        hooks.beforeEvents?.(p);
        for (const line of p.events ?? []) ctx.ui.pushEvent(line);
        // A FETCHED SOUL STEPPED INTO HIS TALK on this pump (afk-1129 rev1):
        // her tile on the cast rail and her join line, as a turn's would.
        const pj = p as typeof p & {
          parley_roster?: ChatTurnPayload['roster'];
          roster_events?: ChatTurnPayload['roster_events'];
        };
        if (pj.roster_events?.length && ctx.ui.dialogue.isOpen) {
          rosterInActiveParley({ roster: pj.parley_roster, roster_events: pj.roster_events });
        }
        hooks.afterEvents?.(p);
        // No pause during a parley: the people keep moving and are redrawn on every refresh;
        // everyone IN the talk is held by the tier's own placement.
        if (p.refresh) hooks.onRefresh();
        const drifted = (p as typeof p & { pose_drift?: { cids?: string[] } }).pose_drift?.cids;
        if (drifted?.length) hooks.onDrift?.(drifted);
        // A FIGHT BROUGHT TO HIM (Epic B): a soul who strikes the lord on the pulse starts an
        // interactive fight server-side; the strip converges on it the moment there is news.
        if (!ctx.ui.fight.live && (p.refresh || (p.events?.length ?? 0) > 0)) {
          void ctx.ui.fight.sync();
        }
        quiet = p.worked === false ? quiet + 1 : 0;
      } catch {
        /* best-effort: a missed pulse costs nothing */
      } finally {
        busy = false;
        schedule(nextMs ?? (quiet >= 3 ? PULSE_LAZY_MS : PULSE_MS));
      }
    })();
  };

  schedule(PULSE_MS);
  return {
    stop: () => {
      stopped = true;
      window.clearTimeout(timer);
    },
    perk: () => {
      quiet = 0;
      schedule(PULSE_MS);
    },
    wake: () => {
      quiet = 0;
      schedule(0);
    },
  };
}
