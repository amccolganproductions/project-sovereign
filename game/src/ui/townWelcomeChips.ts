/**
 * THE HALL'S HOSPITALITY (inn & arrival W7, 2026-11-12): when the reeve (a
 * city's mayor) of one of his towns came out to meet him as he rode in, and
 * he is in a talk with that head, the parley offers one chip: "Accept the
 * hall's hospitality" — the town hall's guest chamber for tonight (free), his
 * company placed by rank, a same-day inn bed in that town given up and
 * refunded before dark, and the supper laid at 19:00 with the first families.
 * The reeve's words are his own model's; this is only the lord's chip (the
 * player acts by chips). Works in the street and indoors alike: it polls on
 * its own clock while a parley is open, so neither tier has to tend it.
 */
import type { BackendAPI } from '../net/BackendAPI';
import type { UIOverlay } from './UIOverlay';

const TAG = 'town-welcome';
const POLL_MS = 3000;
/** The offer is re-read from the server at most this often. */
const READ_EVERY_MS = 15_000;

let started = false;

export function startTownWelcomeChips(api: BackendAPI, ui: UIOverlay): void {
  if (started) return;
  started = true;
  let offer: { settlement_id: string; head: string; label: string; kind?: string } | null = null;
  let lastRead = 0;
  let shown = false;
  let busy = false;

  const read = async (): Promise<void> => {
    lastRead = Date.now();
    try {
      offer = (await api.townHallOffer()).offer ?? null;
    } catch {
      offer = null;
    }
  };

  const tick = async (): Promise<void> => {
    const d = ui.dialogue;
    if (!d.isOpen || !d.inParley) {
      if (shown) d.clearTaggedChips(TAG);
      shown = false;
      lastRead = 0;   // the next talk reads the offer at once
      return;
    }
    if (Date.now() - lastRead > READ_EVERY_MS) await read();
    const want = !!offer && d.hasMember(offer.head);
    if (!want) {
      if (shown) d.clearTaggedChips(TAG);
      shown = false;
      return;
    }
    if (shown && d.hasTaggedChips(TAG)) return;
    const o = offer!;
    d.pushTaggedChips(TAG, [{
      label: o.label,
      hint: o.kind === 'reeve_house' ? 'A bed under the reeve\'s own roof tonight' : 'The town hall\'s guest chamber tonight',
      onPick: () => {
        if (busy) return;
        busy = true;
        void api.acceptTownHall(o.settlement_id)
          .then((r) => {
            d.clearTaggedChips(TAG);
            shown = false;
            offer = null;
            const where = (r.offer ?? o.kind) === 'reeve_house' ? 'under the reeve\'s roof' : 'at the town hall';
            d.addNarration(`(You accept the hospitality: tonight you lodge ${where}${r.supper_laid ? ', and supper is at seven' : ''}.)`);
            window.dispatchEvent(new CustomEvent('sovereign:coin'));
          })
          .catch((err: { detail?: string | { message?: string } }) => {
            const m = typeof err.detail === 'string' ? err.detail : err.detail?.message;
            d.addNarration(`(${m ?? 'It cannot be done just now.'})`);
          })
          .finally(() => { busy = false; void read(); });
      },
    }]);
    shown = true;
  };

  window.setInterval(() => { void tick(); }, POLL_MS);
}
