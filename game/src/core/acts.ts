import type { ActResult, BackendAPI } from '../net/BackendAPI';
import type { UIOverlay } from '../ui/UIOverlay';
import { narrateRoll } from './parley';
import { announceTimeAdvance } from './timeBus';

/**
 * The act lane, client side (The Stage): one funnel for physical verbs —
 * sit, lie, kneel, stand now; doors, listening and mats as they land.
 * Identical in and out of parley; only where the words go differs (gold
 * deed line in the transcript vs the event feed). The server is the only
 * authority: refusals come back in-fiction and render grey.
 *
 * Focus law: this lane NEVER touches the input focus — an act mid-parley
 * must not steal the caret from the canvas or the box (setBusy's refocus
 * belongs to conversational turns only).
 */

export interface ActCall {
  act: string;
  target_id?: string | null;
  door_to?: string | null;
  x?: number;
  z?: number;
  walked?: number;
  /** 'floor' | 'ground': a sit/lie/kneel on the bare floor (action surfaces). */
  ground?: string | null;
  /** The house's board (Living Inn H): the cup or bite a `drink` / `eat`
   *  asks for inside a venue (a `venue_menu` key). */
  item?: string | null;
  /** A kneel's manner: 'pray' | 'homage' (absent = the plain kneel). */
  manner?: string | null;
  /** Pay homage: the soul a homage kneel is paid before (a Character id in his room). */
  before_id?: string | null;
}

export interface ActHooks {
  /** Stage the motion NOW (walk the wisp, claim the spot) — optimistic,
   *  exactly like today's sitAt staging. */
  stage?: () => void;
  /** The act came back refused — release whatever the staging claimed. */
  onRefused?: () => void;
  /** Server-confirmed result — tiers apply door state etc. (M2+). */
  onDone?: (r: ActResult) => void;
}

let inFlight = false;

/** THE TIER'S BODY APPLIER for an act's bind (bed-council BA1, B3.3/B4.3):
 *  the partner a Lie / Rise / Kneel brought along, or the hold it ended
 *  (act_payload's `bind`), staged by the same applier a talk's turn uses -
 *  every caller of performAct, the lord's rise included. Set by the tier
 *  that draws the bodies; null when none does. */
let actBodyHook: ((r: ActResult) => void) | null = null;
export function setActBodyHook(fn: ((r: ActResult) => void) | null,
                               owner?: (r: ActResult) => void): void {
  // A tier clearing its own hook (`owner`) never clears a newer tier's.
  if (fn === null && owner && actBodyHook !== owner) return;
  actBodyHook = fn;
}

/** True = the world truly enacted it. */
export async function performAct(
  ui: UIOverlay,
  api: BackendAPI,
  req: ActCall,
  hooks: ActHooks = {},
): Promise<boolean> {
  if (inFlight) return false;
  inFlight = true;
  try {
    hooks.stage?.();
    let r: ActResult;
    try {
      r = await api.act(req);
    } catch {
      // The act endpoint isn't there (older server): pose verbs still land
      // through /api/pose — the world knows, only the gold ink is thinner.
      if (['sit', 'lie', 'kneel', 'warm', 'gaze', 'stand'].includes(req.act)) {
        try {
          await api.setPose(
            req.x ?? 0,
            req.z ?? 0,
            req.act === 'stand' ? undefined : (req.target_id ?? undefined),
            req.walked ?? 0,
          );
          console.warn('[acts] /api/act unavailable — fell back to /api/pose');
          return true;
        } catch {
          /* fall through to the honest nothing */
        }
      }
      if (ui.dialogue.isOpen) ui.dialogue.addNarration('(Nothing comes of it.)');
      else ui.pushEvent('(Nothing comes of it.)');
      hooks.onRefused?.();
      return false;
    }

    if (r.refused || !r.ok) {
      // In-fiction refusal — grey, no parens (parens are meta asides).
      if (ui.dialogue.isOpen) ui.dialogue.addNarration(r.narration);
      else ui.pushEvent(`(${r.narration})`);
      hooks.onRefused?.();
      hooks.onDone?.(r);
      return false;
    }

    // Enacted: the gold line — the whole discoverability grammar. (A lap or
    // astride act has none of its own: its line is the bind gate's, below.)
    if (r.narration) {
      if (ui.dialogue.isOpen) ui.dialogue.addDeed(r.narration);
      else ui.pushEvent(`(${r.narration})`);
    }
    narrateRoll(ui, r.roll);
    // The bind gate's own lines (she lies down beside him; the hold ends):
    // the server files them in the record, and the box showed only the act.
    // They come as stage directions (*...*): a deed row shows them bare.
    for (const raw of r.bind?.lines ?? []) {
      const ln = (raw ?? '').replace(/^\*+|\*+$/g, '').trim();
      if (!ln || ln === r.narration) continue;
      if (ui.dialogue.isOpen) ui.dialogue.addDeed(ln);
      else ui.pushEvent(`(${ln})`);
    }
    if (r.current_date && r.current_time && (r.minutes ?? 0) > 0) {
      ui.setClock(r.current_date, r.current_time);
      announceTimeAdvance({ date: r.current_date, time: r.current_time });
    }
    for (const e of (r.events ?? []).slice(0, 6)) ui.pushEvent(e);
    // The listener's prize (M3): words through the wood, faceless.
    for (const ln of (r.overheard?.lines ?? []).slice(0, 3)) {
      const heard = `Through the wood — “${ln}”`;
      if (ui.dialogue.isOpen) ui.dialogue.addNarration(heard);
      else ui.pushEvent(`(${heard})`);
    }
    // The room's eyes (bystanders glance, 2026-11-02): the tier turns the
    // nearest heads for a conspicuous act. Visual only.
    window.dispatchEvent(new CustomEvent('sovereign:act-done', { detail: { act: r.act || req.act } }));
    hooks.onDone?.(r);
    actBodyHook?.(r);
    return true;
  } finally {
    inFlight = false;
  }
}
