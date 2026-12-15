import { fightSettling } from '../core/fightStaging';
import { openParley } from '../core/parley';
import { createParleyHooks } from '../core/parleyHooks';
import { emitPresence, resetPresence, type PresencePlayer, type PresenceRow } from '../core/presenceFeed';
import { switchSeq } from '../core/SceneManager';
import { tollWheelItem } from '../core/wheelMenu';
import type { BackendAPI, TollChipState, TravelEventChoice, TravelEventInfo } from '../net/BackendAPI';
import type { DialoguePanel } from './DialoguePanel';
import type { UIOverlay } from './UIOverlay';

// A toll talk is open OR STARTING (Atlas phase 4c): set the moment Speak is
// clicked, cleared once the talk's own dismount has been sent. RoadTier reads
// it so its dispose never sends the column off under a keeper parley — a
// toll interrupts a ride & talk ~1.6 s before the road scene is disposed, and
// a Speak clicked inside that window lost its column. The server holds the
// same line (travel_column ignores any "off" but the toll talk's own while
// the keeper stands at the bar), so the two requests may land in any order.
let tollTalk = false;
/** How often a keeper talk's end looks again for a fight's end (afterKeeper). */
const FIGHT_WAIT_MS = 500;

/** True while a toll-keeper parley is open or being opened. */
export function tollTalkActive(): boolean {
  return tollTalk;
}

/**
 * Road events (travel epic M3) — the choice scene when the outriders signal
 * a halt: bandits, traders, weather, tollgates, watched borders. Rendered
 * over the DialoguePanel; the server owns all stakes and outcomes, this only
 * shows what it is handed and posts the choice back.
 *
 * A toll bar (Atlas phase 4b) offers "Speak with the keeper": a real parley
 * at the roadside, the column seated and halted and the keeper brought to
 * the bar (/api/travel/column). The journey stays held throughout; the talk
 * settles the toll's flag server-side, and when it ends the prompt comes
 * back with whatever the talk left to choose.
 */
export class RoadEvents {
  private api: BackendAPI | null = null;
  private dialogue: DialoguePanel | null = null;
  private ui: UIOverlay | null = null;
  private pushEvent: (text: string) => void = () => undefined;
  private busy = false;
  /** The toll's flag while a keeper parley is open (what the chip reads). */
  private toll: TollChipState | null = null;
  /** The tier's own ⊕ handler, restored when the keeper talk ends — and
   *  ours, so a tier created meanwhile keeps the handler it set. */
  private priorCompose: (() => void) | null = null;
  private ownCompose: (() => void) | null = null;

  connect(api: BackendAPI, dialogue: DialoguePanel, pushEvent: (t: string) => void, ui?: UIOverlay): void {
    this.api = api;
    this.dialogue = dialogue;
    this.pushEvent = pushEvent;
    this.ui = ui ?? null;
    // (on-foot P3.9: the 'sovereign:tier' listener that closed a keeper talk on a switch is gone -
    // SceneManager.switchTo closes every live talk itself, the server told, and afterKeeper keys
    // on the switch sequence; see there)
  }

  /** Play an event scene; onDone fires after the player rides on. */
  show(ev: TravelEventInfo, onDone: () => void): void {
    if (!this.api || !this.dialogue) return;
    const dlg = this.dialogue;
    dlg.openChoice(ev.title);
    dlg.addNarration(ev.narration);
    if (ev.stakes) dlg.addNarration(ev.stakes);
    dlg.setChips(
      ev.choices
        // The keeper parley needs the overlay (it runs the one parley loop).
        .filter((c) => c.id !== 'speak' || this.ui !== null)
        .map((c) => ({
          label: c.note ? `${c.label} — ${c.note}` : c.label,
          onPick: () => void (c.id === 'speak' ? this.speak(c, onDone) : this.resolve(c.id, onDone)),
        })),
    );
  }

  /** "Speak with the keeper": seat the halted column, bring the keeper to
   *  the bar, and talk it out through the one parley loop. While the talk
   *  lasts the toll can be handed over from a chip or the ⊕ wheel's Toll
   *  wedge, and the wheel arms a haggle, a bribe or a threat as a token. */
  private async speak(choice: TravelEventChoice, onDone: () => void): Promise<void> {
    if (!this.api || !this.dialogue || !this.ui || this.busy) return;
    this.busy = true;
    // The toll talk is STARTING: from this moment RoadTier's dispose must
    // not send the column off (see tollTalkActive).
    tollTalk = true;
    const api = this.api;
    const ui = this.ui;
    // THE SWITCH THIS TALK OPENS UNDER (on-foot P3.9, R-W3 #5): afterKeeper compares it.
    const seq = switchSeq();
    let keeper = choice.keeper ?? null;
    // The column at the bar (the riders, then the keeper - P3.7), the lord apart, and his block.
    let rows: PresenceRow[] = [];
    let player: PresencePlayer | null = null;
    try {
      const col = await api.travelColumn(true);
      keeper = col.keeper ?? keeper;
      this.toll = col.toll ?? null;
      rows = (col.present ?? []).slice(1);
      player = col.player ?? null;
    } catch (err) {
      tollTalk = false;
      console.error('[road-event] the keeper could not be reached:', err);
      const detail = (err as { detail?: { message?: string } }).detail;
      if (switchSeq() === seq) this.dialogue.addNarration(detail?.message ?? '(The moment passes strangely — try again.)');
      return;
    } finally {
      this.busy = false;
    }
    // LEFT WHILE THE KEEPER WAS FETCHED (on-foot w2+3 review, neon C2 / carbon C10): a switch
    // during the seating opens no keeper talk over the new tier, takes neither its presence nor
    // its wheel - the column the seating mounted is dismounted by the toll talk's own "off" (the
    // keeper home), and the event waits on the server for the JourneyBar's "Face what waits".
    if (switchSeq() !== seq) {
      this.toll = null;
      void api.travelColumn(false, true).catch(() => undefined).finally(() => { tollTalk = false; });
      return;
    }
    if (!keeper) {
      tollTalk = false;
      this.dialogue.addNarration('(The moment passes strangely — try again.)');
      return;
    }
    const k = keeper;
    // WHO STANDS AT THE BAR (on-foot P3.9, G#32): the rail and the folio hear the keeper and the
    // column through the one presence emitter, not the last tier's people.
    emitPresence({ npcs: rows, player });
    // The ⊕ composer belongs to the toll talk while it lasts (the tier's
    // own handler comes back when it ends).
    this.priorCompose = ui.dialogue.composeHandler;
    this.ownCompose = () => {
      if (!this.toll || this.toll.decisive) return;
      ui.radial.show(
        Math.round(window.innerWidth / 2),
        Math.round(window.innerHeight / 2),
        'Compose',
        [tollWheelItem(k, {
          owedLabel: this.toll.owed_label,
          payToll: () => void this.handOver(),
          armToken: (t) => ui.dialogue.armToken(t),
        })],
      );
    };
    ui.dialogue.composeHandler = this.ownCompose;
    // The ONE hooks factory (core/parleyHooks, on-foot P3.9): the column's rows name a bystander.
    openParley(ui, api, k, createParleyHooks({
      playerName: () => null,
      // No wisps out here to hang bubbles on: the box carries the talk.
      playerAnchor: () => null,
      npcAnchor: () => null,
      cidByName: (name) => rows.find((r) => r.name === name)?.id ?? null,
      rows: () => rows,
      player: () => player,
    }, {}, {
      bubbles: false,
      // The toll's flag rides every turn: read it before the loop redraws
      // the chip row (standingChips below).
      onTurn: (turn) => {
        if (turn.toll) this.toll = turn.toll;
      },
      standingChips: () => this.tollChips(),
      onEnded: () => void this.afterKeeper(onDone, seq, rows.filter((r) => r.id !== k.id), player),
    }));
  }

  /** "Hand over the toll (8d)" while it is unsettled; nothing once it is. */
  private tollChips(): { label: string; onPick: () => void }[] {
    const t = this.toll;
    if (!t || t.decisive) return [];
    return [{ label: `Hand over the toll (${t.owed_label})`, onPick: () => void this.handOver() }];
  }

  /** The one hand-over door, for the chip and the Toll wedge alike: the
   *  server re-checks everything and charges once. */
  private async handOver(): Promise<void> {
    if (!this.api || !this.ui || this.busy) return;
    this.busy = true;
    const dlg = this.ui.dialogue;
    // THE TALK MAY END WHILE HE PAYS (neon C20 / carbon C10): Leave clicked behind the hand-over
    // runs afterKeeper, whose toll prompt then holds the box - the late answer writes into the
    // talk only while that talk is still the one up (the purse is refreshed either way).
    const talk = this.ownCompose;
    const stillTalk = (): boolean => tollTalk && this.ownCompose === talk && talk !== null && dlg.inParley;
    try {
      const r = await this.api.travelTollHandOver();
      // The purse moves when he pays (on-foot P3.9, G#32): the HUD's coin listener refreshes it.
      if (r.ok) window.dispatchEvent(new CustomEvent('sovereign:coin'));
      if (!stillTalk()) return;
      if (r.toll) this.toll = r.toll;
      if (r.ok && r.beat) {
        // The beat as it joined the transcript, read as the box's narration.
        dlg.addNarration(r.beat.replace(/^\*|\*$/g, ''));
      } else if (r.reason) {
        dlg.addNarration(`(${r.reason})`);
      }
      dlg.setChips(this.tollChips());
    } catch (err) {
      console.error('[road-event] hand-over failed:', err);
      if (stillTalk()) dlg.addNarration('(The moment passes strangely — try again.)');
    } finally {
      this.busy = false;
    }
  }

  /** The talk is over: dismount the column (the keeper goes home) and put
   *  the toll back in front of the player, as the talk left it.
   *
   *  LEFT MID-TALK (on-foot P3.9, R-W3 #5): a breadcrumb, the map, any switch closes the talk
   *  (SceneManager.switchTo), and this runs after the awaited server leave - before or after the
   *  new tier is named, so the tier cannot be tested. The switch SEQUENCE can: changed since
   *  speak() -> the column is still dismounted (the toll talk's own), but nothing is shown over
   *  the new tier and the road does not ride on. The event stays pending on the server: the
   *  JourneyBar's "Face what waits" shows it when he comes back to it. */
  private async afterKeeper(
    onDone: () => void, seq: number, column: PresenceRow[], player: PresencePlayer | null,
  ): Promise<void> {
    if (!this.api) return;
    const left = (): boolean => switchSeq() !== seq;
    if (this.ui && this.ui.dialogue.composeHandler === this.ownCompose) {
      // (a tier left meanwhile took its own wheel with it: never hand back a dead scene's ring)
      this.ui.dialogue.composeHandler = left() ? null : this.priorCompose;
    }
    this.priorCompose = null;
    this.ownCompose = null;
    this.toll = null;
    // A FIGHT AT THE BAR HOLDS THE COLUMN (on-foot P2.5, G#8): starting a fight ENDS the keeper
    // talk (Epic B), and the fighters stand in the column room - its dismount (the keeper home,
    // the party set down) and the toll's prompt wait for the fight's end, then go as ever. The
    // toll talk keeps the column meanwhile (tollTalk stays set: the road's dispose sends no "off").
    // (neon C1 / carbon C04) The talk a fight ends is closed INSIDE takeFight, a breath before the
    // strip is handed the fight: this runs in that close, so the strip is read a turn later or
    // it reads no fight and the column is dismounted under the blows. And the fight's end is its
    // SETTLING, not the strip's last exchange: the last blows played on the bodies, then the talk
    // after the fight (the keeper still before him) - the prompt comes back when that talk ends.
    await new Promise<void>((res) => window.setTimeout(res, 0));
    let fought = false;
    while (this.ui && (this.ui.fight.live || fightSettling() || (fought && this.ui.dialogue.inParley))) {
      fought = true;
      await new Promise<void>((res) => window.setTimeout(res, FIGHT_WAIT_MS));
    }
    try {
      // The toll talk's OWN dismount: the server ignores any other "off"
      // while the keeper stands at the bar.
      await this.api.travelColumn(false, true);
    } catch (err) {
      console.warn('[road-event] dismounting the column failed:', err);
    } finally {
      tollTalk = false;
    }
    if (left()) return;
    // The keeper has gone home: the road's rail keeps its riders, any other tier its nobody.
    if (window.__sovereign?.tier?.() === 'road') emitPresence({ npcs: column, player });
    else resetPresence();
    try {
      const ev = (await this.api.travelEvent()).event;
      if (left()) return;
      this.show(ev, onDone);
    } catch (err) {
      // Nothing holds the party any more: ride on.
      console.warn('[road-event] no event after the keeper parley:', err);
      if (!left()) onDone();
    }
  }

  private async resolve(choice: string, onDone: () => void): Promise<void> {
    if (!this.api || !this.dialogue || this.busy) return;
    this.busy = true;
    const dlg = this.dialogue;
    // (neon C20 / carbon C10) Left meanwhile, or the choice box gone: the outcome stands on the
    // server and its lines reach the margin; nothing is written into a box that is not this one.
    const seq = switchSeq();
    const here = (): boolean => switchSeq() === seq && dlg.inChoice;
    try {
      const out = await this.api.travelEventResolve(choice);
      if (!here()) {
        for (const e of out.effects) this.pushEvent(e);
        window.dispatchEvent(new CustomEvent('sovereign:moved'));
        return;
      }
      dlg.addNarration(out.narration);
      for (const e of out.effects) {
        dlg.addNarration(e);
        this.pushEvent(e);
      }
      // The road may have killed the rider (Epic A): the HUD's refresh raises
      // the succession or the end screen if it did.
      window.dispatchEvent(new CustomEvent('sovereign:moved'));
      dlg.setChips([
        {
          label: 'Ride on',
          onPick: () => {
            dlg.close();
            onDone();
          },
        },
      ]);
    } catch (err) {
      console.error('[road-event] resolve failed:', err);
      if (here()) dlg.addNarration('(The moment passes strangely — try again.)');
    } finally {
      this.busy = false;
    }
  }
}
