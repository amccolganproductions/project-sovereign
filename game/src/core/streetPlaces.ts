/**
 * THE FOLIO'S "WALK TO..." OUT OF DOORS (on-foot P1.4c, R15).
 *
 * Indoors the folio's places are the keep's other rooms (InteriorTier's folioHere). On a street
 * they are the buildings he can walk to and go in at, by the ids the backend's place-aware walk
 * knows (P1.2b, move_engine.walk_reachable): a building's Structure id, or `lot:<i>` for a lot the
 * world has not raised yet. Only a building with a door in the payload (the street can perform the
 * walk: SettlementTier.performStreetWalk walks to `payload.doors[id]` and in), never a plot with
 * nothing standing on it, and in a strange town only the lots he has learned (Towns M6 P10: an
 * unread sign is no name to walk to).
 *
 * `withLots` = the Walk to... list. A command's `go` (send her there) takes only real places: the
 * server resolves a go's place by its LocationNode (main._execute_player_tokens) and has no
 * `lot:<i>`, so an unraised lot is no place to send anyone.
 */
import type { LayoutBuilding, SettlementPayload } from '../net/BackendAPI';

export function streetPlaces(
  payload: SettlementPayload,
  opts: {
    known: (lot: number) => boolean;
    called: (slot: LayoutBuilding) => string;
    noDoor: readonly string[];
    withLots: boolean;
  },
): { id: string; name: string }[] {
  const out: { id: string; name: string }[] = [];
  const seen = new Set<string>();
  payload.layout.buildings.forEach((slot, lot) => {
    if (!opts.known(lot) || opts.noDoor.includes(slot.plot_state ?? '')) return;
    // An unraised lot by its index only where the server's layout has that index: a town castle's
    // lots are the client's own indices (PLAN_CT2 T6b) and a hamlet cottage is raised by the server only.
    const id = slot.structure_id
      || (opts.withLots && !slot.fort_lot && !slot.hamlet_lot && !slot.estate_mill ? `lot:${lot}` : '');
    // (the door by this very id: the street's walk looks it up so - performStreetWalk)
    if (!id || seen.has(id) || !payload.doors[id]) return;
    const name = opts.called(slot).trim();
    if (!name) return;
    seen.add(id);
    out.push({ id, name });
  });
  return out.sort((a, b) => a.name.localeCompare(b.name));
}
