/**
 * THE STAY (visits epic P4, 11-05) — the lord's side of a guest's visit, by
 * chips only (the player acts by chips; never a typed line):
 *
 *   in a talk with a guest who is STAYING:
 *     "Ask X to stay two days more" / "... a week more"     → /extend
 *     "Ask X to leave sooner" → a reason (or none)           → /shorten
 *     X asked to stay on / to go early: grant or refuse      → /guest_ask_answer
 *   in a talk with a guest who is LEAVING today:
 *     "Bid X farewell" (and "Ride home with X" when offered) → /farewell, /ride_with
 *   an UNBIDDEN party held at the gate (a notice card, while he is under the roof):
 *     "Let them in" / "Bar the gates"                        → /let_in, /bar
 *
 * The guest's answer is their own model's line when their mind spoke (shown as
 * their speech); otherwise only the outcome's narration. State is read from the
 * server at most every READ_EVERY_MS and re-offered from that read each pulse.
 */
import type { BackendAPI, VisitGateParty, VisitOptions, VisitStay, VisitStayAnswer } from '../net/BackendAPI';
import { dayWords } from './span/SpanCalendar';
import type { UIOverlay } from './UIOverlay';

const STAY_CHIPS = 'visit-stay';

/** A face-to-face visit being set by chips: purpose, then day, then stay. */
interface HereFlow {
  cid: string;
  name: string;
  mode: 'invite' | 'ask';
  purpose: string | null;
  day: number | null;
}
const READ_EVERY_MS = 15_000;

/** A reason he may give for cutting a stay short (visits.STAY_REASONS). The
 *  server checks it against the world; a false one costs more. */
const REASON_LABELS: Record<string, string> = {
  war: 'Plead the war',
  plague: 'Plead sickness in the house',
  famine: 'Plead the want of bread',
  death: 'Plead a death in the house',
  duty: 'Plead pressing duties',
  none: 'Give no reason',
};

export class VisitStayChips {
  private stays: VisitStay[] = [];
  private gate: VisitGateParty[] = [];
  private lastRead = 0;
  private reading = false;
  private busy = false;
  /** The guest whose "leave sooner" reasons are on offer (a second step). */
  private shortenFor: string | null = null;
  private chipSig = '';
  private readonly gateShown = new Set<string>();
  private readonly gateSetAside = new Set<string>();
  /** Visit options for souls in this talk (face to face), read once each. */
  private readonly hereOpts = new Map<string, VisitOptions | 'loading' | 'none'>();
  private flow: HereFlow | null = null;

  constructor(private readonly api: BackendAPI, private readonly ui: UIOverlay) {}

  /** Each pulse: re-read when due, then offer from the last read. */
  tend(): void {
    if (Date.now() - this.lastRead > READ_EVERY_MS) void this.read();
    this.offer();
  }

  /** Something changed (an answer, a farewell): read again at once. */
  private async read(): Promise<void> {
    if (this.reading) return;
    this.reading = true;
    this.lastRead = Date.now();
    try {
      const [s, g] = await Promise.all([
        this.api.visitsStays().catch(() => null),
        this.api.visitsGate().catch(() => null),
      ]);
      this.stays = s?.stays ?? [];
      this.gate = g?.gate ?? [];
    } finally {
      this.reading = false;
    }
    this.offer();
  }

  private say(line: string): void {
    if (!line) return;
    if (this.ui.dialogue.isOpen) this.ui.dialogue.addNarration(line);
    else this.ui.pushEvent(line);
  }

  private answered(name: string, res: VisitStayAnswer, fallback: string): void {
    if (!res.ok) {
      this.say(`(${res.narration || fallback})`);
      return;
    }
    if (res.line && this.ui.dialogue.isOpen) this.ui.dialogue.addSpeechLine(name, res.line);
    if (res.narration) this.say(res.narration.startsWith('(') ? res.narration : `(${res.narration})`);
  }

  private offer(): void {
    this.offerGate();
    this.offerTalk();
  }

  // ---- the gate ---------------------------------------------------------------

  private gateKey(id: string): string {
    return `visit-gate:${id}`;
  }

  private offerGate(): void {
    const want = this.gate.filter((g) => !this.gateSetAside.has(g.id));
    for (const id of [...this.gateShown]) {
      if (!want.some((g) => g.id === id)) {
        this.ui.clearPrompt(this.gateKey(id));
        this.gateShown.delete(id);
      }
    }
    for (const g of want) {
      const key = this.gateKey(g.id);
      const text = `${g.name} waits unbidden at your gate.`;
      if (this.gateShown.has(g.id) && this.ui.updatePrompt(key, text)) continue;
      this.gateShown.add(g.id);
      this.ui.pushPrompt(
        text,
        [
          { label: 'Let them in', onPick: () => void this.atGate(g, true) },
          { label: 'Bar the gates', hint: 'They will not forget it', onPick: () => void this.atGate(g, false) },
        ],
        key,
        () => this.gateSetAside.add(g.id),
      );
    }
  }

  private async atGate(g: VisitGateParty, letIn: boolean): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    this.ui.clearPrompt(this.gateKey(g.id));
    this.gateShown.delete(g.id);
    this.gate = this.gate.filter((x) => x.id !== g.id);
    try {
      const res = letIn ? await this.api.visitsLetIn(g.id) : await this.api.visitsBar(g.id);
      this.say(res.narration ? `(${res.narration.replace(/^\(|\)$/g, '')})` : '');
    } catch {
      this.say('(It cannot be done just now.)');
    } finally {
      this.busy = false;
      void this.read();
    }
  }

  // ---- the talk ---------------------------------------------------------------

  private offerTalk(): void {
    const d = this.ui.dialogue;
    if (!d.isOpen || !d.inParley) {
      if (this.chipSig) d.clearTaggedChips(STAY_CHIPS);
      this.chipSig = '';
      this.shortenFor = null;
      this.flow = null;
      this.hereOpts.clear();
      return;
    }
    const here = this.stays.filter((s) => d.hasMember(s.cid));
    // FACE TO FACE (11-05): souls in this talk who live elsewhere may be bidden to come, or
    // asked to receive him - read once per soul per talk (options with here=true)
    const guests = new Set(this.stays.map((s) => s.cid));
    const others = d.members.filter((m) => !guests.has(m.cid)).slice(0, 3);
    for (const m of others) {
      if (!this.hereOpts.has(m.cid)) {
        this.hereOpts.set(m.cid, 'loading');
        void this.api.visitsOptions(m.cid, true)
          .then((o) => { this.hereOpts.set(m.cid, o); this.chipSig = ''; this.offer(); })
          .catch(() => { this.hereOpts.set(m.cid, 'none'); });
      }
    }
    const askable = others.filter((m) => {
      const o = this.hereOpts.get(m.cid);
      return o && typeof o === 'object' && o.here !== false && (o.modes.invite.ok || o.modes.ask.ok);
    });
    const flow = this.flow;
    const sig = here.map((s) => `${s.id}:${s.state}:${s.ask?.kind ?? ''}:${s.days_left}:${s.farewell?.ride_offer ? 1 : 0}`)
      .join('|') + `#${this.shortenFor ?? ''}#${askable.map((m) => m.cid).join(',')}`
      + `#${flow ? `${flow.cid}:${flow.mode}:${flow.purpose ?? ''}:${flow.day ?? ''}` : ''}`;
    if (sig === this.chipSig && ((here.length === 0 && !askable.length) || d.hasTaggedChips(STAY_CHIPS))) return;
    this.chipSig = sig;
    if (!here.length && !askable.length) {
      d.clearTaggedChips(STAY_CHIPS);
      return;
    }
    const chips: { label: string; hint?: string; onPick: () => void }[] = [];
    if (flow) {
      this.flowChips(flow, chips);
      d.pushTaggedChips(STAY_CHIPS, chips);
      return;
    }
    for (const m of askable) {
      const o = this.hereOpts.get(m.cid) as VisitOptions;
      if (o.modes.invite.ok) {
        chips.push({ label: `Bid ${m.name} come and visit`, onPick: () => this.startFlow(m.cid, m.name, 'invite') });
      }
      if (o.modes.ask.ok) {
        chips.push({ label: `Ask to visit ${m.name}`, onPick: () => this.startFlow(m.cid, m.name, 'ask') });
      }
    }
    for (const s of here) {
      if (this.shortenFor === s.id) {
        // the second step: what he gives as his reason
        const shortBy = Math.max(1, s.days_left - 1);
        for (const r of s.reasons) {
          const label = REASON_LABELS[r];
          if (label) chips.push({ label, onPick: () => void this.shorten(s, shortBy, r) });
        }
        chips.push({ label: 'Let it be', onPick: () => { this.shortenFor = null; this.chipSig = ''; this.offer(); } });
        continue;
      }
      if (s.state === 'leaving' && s.farewell) {
        chips.push({ label: `Bid ${s.name} farewell`, onPick: () => void this.farewell(s) });
        if (s.farewell.ride_offer) {
          chips.push({ label: `Ride home with ${s.name}`, onPick: () => void this.rideWith(s) });
        }
        continue;
      }
      if (s.state !== 'staying') continue;
      if (s.ask) {
        const stayOn = s.ask.kind === 'stay';
        chips.push({
          label: stayOn ? `Let ${s.name} stay on` : `Let ${s.name} go early`,
          onPick: () => void this.answerAsk(s, true),
        });
        chips.push({
          label: stayOn ? `Ask ${s.name} to keep to the day agreed` : `Ask ${s.name} to stay as agreed`,
          onPick: () => void this.answerAsk(s, false),
        });
        continue;
      }
      chips.push({ label: `Ask ${s.name} to stay two days more`, onPick: () => void this.extend(s, 2) });
      chips.push({ label: `Ask ${s.name} to stay a week more`, onPick: () => void this.extend(s, 7) });
      if (s.days_left > 1) {
        chips.push({
          label: `Ask ${s.name} to leave sooner`,
          hint: 'A host who sends a guest away early had better have a reason',
          onPick: () => { this.shortenFor = s.id; this.chipSig = ''; this.offer(); },
        });
      }
    }
    d.pushTaggedChips(STAY_CHIPS, chips);
  }

  // ---- face to face: purpose -> day -> stay, then they answer at once ----------

  private startFlow(cid: string, name: string, mode: 'invite' | 'ask'): void {
    this.flow = { cid, name, mode, purpose: null, day: null };
    this.chipSig = '';
    this.offer();
  }

  private endFlow(): void {
    this.flow = null;
    this.chipSig = '';
    this.offer();
  }

  private flowChips(f: HereFlow, chips: { label: string; hint?: string; onPick: () => void }[]): void {
    const o = this.hereOpts.get(f.cid);
    const m = o && typeof o === 'object' ? o.modes[f.mode] : null;
    if (!m || !m.ok) {
      this.flow = null;
      return;
    }
    if (!f.purpose) {
      for (const p of m.purposes ?? []) {
        chips.push({ label: `For ${p.label.charAt(0).toLowerCase()}${p.label.slice(1)}`,
          onPick: () => { f.purpose = p.id; this.chipSig = ''; this.offer(); } });
      }
    } else if (f.day == null) {
      const e = m.earliest_arrive_day ?? 0;
      for (const [label, day] of [[`At the soonest, ${dayWords(e)}`, e], [`A week after, ${dayWords(e + 7)}`, e + 7],
        [`A fortnight after, ${dayWords(e + 14)}`, e + 14]] as const) {
        chips.push({ label, onPick: () => { f.day = day; this.chipSig = ''; this.offer(); } });
      }
    } else {
      for (const [label, n] of [['To stay two days', 2], ['To stay three days', 3], ['To stay a week', 7]] as const) {
        chips.push({ label, onPick: () => void this.sendHere(f, n) });
      }
    }
    chips.push({ label: 'Let it be', onPick: () => this.endFlow() });
  }

  private async sendHere(f: HereFlow, stay: number): Promise<void> {
    if (this.busy || !f.purpose || f.day == null) return;
    this.busy = true;
    this.ui.dialogue.clearTaggedChips(STAY_CHIPS);
    try {
      const res = await this.api.visitsProposeHere(f.mode, {
        cid: f.cid, arrive_day: f.day, stay_days: stay, purpose: f.purpose,
      });
      const text = res.narration || res.reason || (res.ok ? '' : 'It cannot be arranged.');
      if (text) this.say(text.startsWith('(') ? text : `(${text})`);
      if (res.ok) window.dispatchEvent(new CustomEvent('sovereign:visits-changed'));
    } catch {
      this.say('(It cannot be arranged just now.)');
    } finally {
      this.busy = false;
      this.flow = null;
      this.hereOpts.delete(f.cid);   // a promise now stands between them: read afresh
      this.chipSig = '';
      void this.read();
    }
  }

  private async act(fn: () => Promise<void>): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    this.ui.dialogue.clearTaggedChips(STAY_CHIPS);
    this.chipSig = '';
    try {
      await fn();
    } catch {
      this.say('(It cannot be done just now.)');
    } finally {
      this.busy = false;
      this.shortenFor = null;
      void this.read();
    }
  }

  private extend(s: VisitStay, days: number): Promise<void> {
    return this.act(async () => {
      this.answered(s.name, await this.api.visitsExtend(s.id, days), 'They cannot answer that now.');
    });
  }

  private shorten(s: VisitStay, days: number, reason: string): Promise<void> {
    return this.act(async () => {
      this.answered(s.name, await this.api.visitsShorten(s.id, days, reason), 'They cannot answer that now.');
    });
  }

  private answerAsk(s: VisitStay, yes: boolean): Promise<void> {
    return this.act(async () => {
      this.answered(s.name, await this.api.visitsGuestAsk(s.id, yes), 'The ask has passed.');
    });
  }

  private farewell(s: VisitStay): Promise<void> {
    return this.act(async () => {
      const res = await this.api.visitsFarewell(s.id);
      if (res.narration) this.say(res.narration.startsWith('(') ? res.narration : `(${res.narration})`);
    });
  }

  private rideWith(s: VisitStay): Promise<void> {
    return this.act(async () => {
      const res = await this.api.visitsRideWith(s.id);
      if (res.message) this.say(res.message.startsWith('(') ? res.message : `(${res.message})`);
    });
  }
}
