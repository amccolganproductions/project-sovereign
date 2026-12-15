import type { BackendAPI } from '../net/BackendAPI';
import type { MenuItem } from '../ui/ContextMenu';
import type { UIOverlay } from '../ui/UIOverlay';
import { isUnidentified, TOO_DARK_TO_MAKE_OUT } from './darkSight';

/**
 * THE DRAMA VERBS LEFT THE PERSON'S MENU (action surfaces, 2026-10-04): they
 * are the matter of a conversation, so they live as chips on the parley's
 * Matters tab now (DialoguePanel.setDramaVerbs), armed like every deed. The
 * right-click card and the rail card keep the world and the walk.
 */

/**
 * Open one tab of the live parley's folio aimed at a person: "Give an
 * order…" (the Command tab, To = them) and the wheel's "Offer…". The talk
 * must already stand — the tiers open it through their own orchestrator
 * (talkTo / engage) first, then call this.
 *
 * `openCommand(cid)` is the folio's contract for this epic. `openOffer(cid)`
 * is asked for the same way; until the panel carries it, the Offer drawer
 * is opened by its own tab key (aimed at whoever the talk addresses).
 */
export function openParleyTab(ui: UIOverlay, tab: 'command' | 'offer' | 'asks', cid: string): void {
  const d = ui.dialogue as unknown as {
    openCommand?(cid: string): void;
    openOffer?(cid: string): void;
    openAsks?(cid: string): void;
    openTab?(tab: string): void;
  };
  // GOSSIP… (The Word W4c): the book's one docked page on them (crime-flow G: no drawer) -
  // "With <name>", the asks, the deeds he knows with Tell. There is no fallback tab to open.
  if (tab === 'asks') {
    d.openAsks?.(cid);
    return;
  }
  if (tab === 'command') {
    if (d.openCommand) d.openCommand(cid);
    else d.openTab?.('command');
    return;
  }
  if (d.openOffer) d.openOffer(cid);
  else d.openTab?.('offer');
}

/**
 * The follow-request verbs, shared by every surface that offers them: the
 * 3D right-click menus (interior + settlement), and the parley rail's
 * card menu. One wording, one behaviour.
 */

/**
 * "Request they follow" — the manual arm for the walk-and-talk. The ask
 * goes to the soul's own mind (their full context, memories and all) as a
 * DECISION, not a parley turn: no prose lands in any transcript. Accepted →
 * they fall in at your heel (the next roster wears the chip); refused →
 * their in-character line arrives as a small note in your hand.
 */
export function requestFollow(
  ui: UIOverlay,
  api: BackendAPI,
  npc: { id: string; name: string },
  refresh?: () => void,
): void {
  void (async () => {
    try {
      const r = await api.followRequest(npc.id);
      if (r.already) {
        ui.pushEvent(`(${npc.name} already walks with you.)`);
        return;
      }
      if (r.accepted) {
        ui.pushEvent(`(${npc.name} falls in at your heel.)`);
        refresh?.();
      } else {
        ui.note.show(npc.name, r.note || 'I had better keep to my own day.');
      }
    } catch {
      ui.pushEvent('(No answer comes.)');
    }
  })();
}

/**
 * "Bring them into the talk" — the player's half of the NPCs' own
 * `[invite <name>]`. Offered in place of "Speak with them" whenever a parley
 * is already open, because opening a SECOND conversation over the first one
 * never worked: the box was re-titled and its transcript wiped while the
 * server kept the old talk running, so the previous partner answered under
 * the newcomer's name. A conversation is a thing you add to; to speak with
 * someone apart, take your leave of this one first.
 */
export function inviteToParley(
  ui: UIOverlay,
  api: BackendAPI,
  npc: { id: string; name: string },
): void {
  void (async () => {
    try {
      const r = await api.parleyInvite(
        npc.id,
        ui.dialogue.members.map((m) => m.cid),
      );
      if (r.roster) ui.dialogue.setRoster(r.roster);
      if (r.already) {
        ui.dialogue.addNarration(`(${r.name ?? npc.name} is already in the talk.)`);
        return;
      }
      ui.dialogue.addNarration(`— ${r.name ?? npc.name} joins the conversation.`);
    } catch (err) {
      // 409 (no parley live) / 404 (they left the room) both read the same
      // way from where the player is standing.
      ui.pushEvent('(They cannot be called over just now.)');
      console.error('[parley] invite failed:', err);
    }
  })();
}

/** "Bid them stay" — release a tail; any live parley carries on. */
export function releaseFollow(
  ui: UIOverlay,
  api: BackendAPI,
  npc: { id: string; name: string },
  refresh?: () => void,
): void {
  void (async () => {
    try {
      let r = await api.followRelease(npc.id);
      // (P3.3, SPEC_WAVE3) the pump gate held (an idle pulse at work): asked once more
      // (w2+3 review carbon-C25 - the busy answer was dropped, and the companion kept following)
      if (r?.busy) {
        await new Promise<void>((done) => window.setTimeout(done, 300));
        r = await api.followRelease(npc.id);
      }
      if (r?.released) ui.pushEvent(`(${npc.name} stays behind.)`);
      refresh?.();
    } catch {
      /* the next roster self-heals the chip either way */
    }
  })();
}

/**
 * The parley rail's card menu — the walk, an order, and the dossier. The
 * rail passes what it knows (whether they walk with you); the tiers' own 3D
 * menus keep their richer, scene-aware item lists. No drama verbs (the
 * Matters tab) and no "Request they follow" (Command › Follow me): the rail
 * card stands INSIDE the conversation, whose folio carries both.
 */
export function railMenuItems(
  ui: UIOverlay,
  api: BackendAPI,
  npc: { id: string; name: string },
  state: { followingYou: boolean },
  hooks: { openDossier(cid: string): void; refresh?: () => void },
): MenuItem[] {
  const items: MenuItem[] = [];
  items.push({
    label: 'Give an order…',
    icon: 'sceptre',
    action: () => openParleyTab(ui, 'command', npc.id),
  });
  if (state.followingYou) {
    items.push({
      label: 'Bid them stay',
      icon: 'as-you-were',
      action: () => releaseFollow(ui, api, npc, hooks.refresh),
    });
  }
  // A shape in the dark he cannot put a name to has no card to open (the
  // room lighting epic; IDENTITY since doors WP4 — a known voice opens it).
  if (isUnidentified(npc.id)) items.push({ label: TOO_DARK_TO_MAKE_OUT, disabled: true, group: 'card' });
  else items.push({ label: 'Dossier', icon: 'scroll', group: 'card', action: () => hooks.openDossier(npc.id) });
  return items;
}
