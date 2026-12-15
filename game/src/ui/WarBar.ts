import type { BackendAPI, CampActionId, HuntState, TickPayload, TourneyState, WarFieldActResult, WarFieldState } from '../net/BackendAPI';
import type { WarFieldScenes } from './WarField';
import { iconSvg } from './icons';

const CAMP_ACTION_TIP: Partial<Record<CampActionId, string>> = {
  bribe_gate: 'Send coin to a wavering gatekeeper to unbar the postern.',
  raid_supply_carts: 'Send raiders to ambush an enemy supply train in flight.',
};
const CAMP_ACTION_OK: Partial<Record<CampActionId, string>> = {
  bribe_gate: 'Word and coin go to the gatekeeper.',
  raid_supply_carts: 'Your raiders slip out against the enemy supply carts.',
};

/**
 * The war strip (war epic M6/M8) — the JourneyBar's grammar for the war's
 * scenes: one banner line and at most one opt-in chip. Two lanes share it:
 * the witnessed FIELD (M6) and the LEAGUER at the player's own walls (M8);
 * the field outranks the leaguer when both stand. Between scene phases the
 * player walks free; this strip is the way back in. Hidden whenever no
 * scene concerns him.
 */
export class WarBar {
  private readonly el: HTMLElement;
  private readonly line: HTMLElement;
  private readonly controls: HTMLElement;
  private readonly note: HTMLElement;
  private api: BackendAPI | null = null;
  private runner: WarFieldScenes | null = null;
  private leaguerRunner: WarFieldScenes | null = null;
  private gatheringRunner: WarFieldScenes | null = null;
  private openTourneyFolio: (() => void) | null = null;
  private gatheringKind: 'tournament' | 'hunt' | null = null;
  private gatheringChip = 'resume';
  private pushEvent: (text: string) => void = () => undefined;
  private lastPhase: string | null = null;
  private lastLeaguerPhase: string | null = null;
  private lastPoll = 0;
  private campBusy = false;
  private noteTimer: number | null = null;

  constructor(parent: HTMLElement) {
    this.el = document.createElement('div');
    this.el.className = 'war-bar';
    this.el.style.display = 'none';
    this.line = document.createElement('div');
    this.line.className = 'wb-line';
    this.controls = document.createElement('div');
    this.controls.className = 'wb-controls';
    this.note = document.createElement('div');
    this.note.className = 'wb-note';
    this.note.style.cssText = 'display:none;font-size:12px;margin-top:4px;opacity:0.92;';
    this.el.append(this.line, this.controls, this.note);
    parent.appendChild(this.el);

    window.addEventListener('sovereign:tick', (e) => {
      const detail = (e as CustomEvent<TickPayload>).detail;
      // Only chase the backend when a scene is plausibly live: the bar
      // is already up, or a fresh game event arrived. Every poll is a
      // REAL network GET (the 15s figure on warField() is a timeout, not
      // a cache) — the refresh() 4s floor is the only throttle, so keep
      // the triggers meaningful.
      if (this.el.style.display !== 'none' || (detail?.events?.length ?? 0) > 0) {
        void this.refresh();
      } else if (Date.now() - this.lastPoll > 30_000) {
        void this.refresh();
      }
    });
    window.addEventListener('sovereign:warfield', () => void this.refresh(true));
    window.addEventListener('sovereign:gathering', () => void this.refresh(true));
    // C8: a fight at the hall doors ended - the server has settled the day
    // (held, or taken with the castle): read the leaguer afresh.
    window.addEventListener('sovereign:fight-view', ((e: CustomEvent<{ ended?: boolean } | null>) => {
      if (e.detail?.ended) void this.refresh(true);
    }) as EventListener);
    window.addEventListener('sovereign:tier', () => void this.refresh());
    window.__sovereignFieldPhase = () => this.lastPhase;
    window.__sovereignLeaguerPhase = () => this.lastLeaguerPhase;
  }

  connect(
    api: BackendAPI,
    runner: WarFieldScenes,
    leaguerRunner: WarFieldScenes,
    pushEvent?: (text: string) => void,
  ): void {
    this.api = api;
    this.runner = runner;
    this.leaguerRunner = leaguerRunner;
    if (pushEvent) this.pushEvent = pushEvent;
    window.setTimeout(() => void this.refresh(), 5000);
    // Heartbeat: dawn can break while the player never touches the Wait
    // button (a long parley, a background catch-up) — the bar must wake
    // on its own. One real GET per 20s at worst; the refresh() guard
    // drops anything under 4s.
    window.setInterval(() => void this.refresh(), 20_000);
  }

  connectGathering(runner: WarFieldScenes, openTourneyFolio: () => void): void { this.gatheringRunner = runner; this.openTourneyFolio = openTourneyFolio; }
  actGathering(action: string, words?: string): Promise<WarFieldActResult> {
    if (!this.api) return Promise.resolve({ ok: false, reason: 'No connection.' });
    return (this.gatheringKind === 'hunt' ? this.api.huntAct(action, words) : this.api.tourneyAct(action, words)).finally(() => window.dispatchEvent(new Event('sovereign:gathering')));
  }
  async resumeGathering(kind?: 'tournament' | 'hunt'): Promise<void> {
    if (!this.api || !this.gatheringRunner) return;
    if (kind) this.gatheringKind = kind;
    const st = await (this.gatheringKind === 'hunt' ? this.api.huntState() : this.api.tourneyState()).catch(() => null);
    if (st?.building_id) this.gatheringRunner.setBuilding(st.building_id);
    this.gatheringChip = st?.chip?.id ?? this.gatheringChip ?? 'resume';
    await this.gatheringRunner.begin(this.gatheringChip);
  }

  async refresh(force = false): Promise<void> {
    if (!this.api) return;
    if (!force && Date.now() - this.lastPoll < 4000) return;
    this.lastPoll = Date.now();
    let st: (WarFieldState & { active?: boolean; chip_label?: string }) | null = null;
    let lane: 'field' | 'leaguer' | 'gathering' = 'field';
    const alive = (s: (WarFieldState & { active?: boolean }) | null | undefined) => !!(s?.live || s?.active) && s.phase !== 'none' && s.phase !== 'done';
    try {
      st = await this.api.warField();
      this.lastPhase = st?.phase ?? null;
      // 'camp' (your own host about you — orders by word of mouth) is the
      // field lane's quietest offer: the leaguer at your own walls outranks it.
      if (!alive(st) || st?.phase === 'camp') {
        const lg = await this.api.warLeaguer();
        this.lastLeaguerPhase = lg?.phase ?? null;
        if (alive(lg)) {
          st = lg;
          lane = 'leaguer';
        }
      }
      if (!alive(st) && this.gatheringRunner) {
        const [tr, hu] = await Promise.allSettled([this.api.tourneyState(), this.api.huntState()]);
        const t = tr.status === 'fulfilled' ? (tr.value as TourneyState) : null, h = hu.status === 'fulfilled' ? (hu.value as HuntState) : null;
        if (alive(t)) { st = t; lane = 'gathering'; this.gatheringKind = 'tournament'; }
        else if (alive(h)) { st = h; lane = 'gathering'; this.gatheringKind = 'hunt'; }
      }
    } catch {
      return; // backend napping — leave the bar as-is
    }
    const sceneLive = alive(st);
    const fieldLive = sceneLive && lane === 'field' && st?.phase !== 'camp';
    // While a FIELD stands before you, the "Travel here" / "The road home"
    // chips are noise — and they floated over the vignette card's own
    // chips, stealing clicks. Stand them down for the duration. (The
    // leaguer keeps them: the 423 refusal is its own teacher.)
    document.body.classList.toggle('war-field', fieldLive);
    // While the scene card is open the bar stands down — it was sitting on
    // top of the card's own chips. Take Leave closes the card and the bar
    // returns as the way back in.
    const dlg = document.querySelector('.dialogue-panel') as HTMLElement | null;
    const dlgOpen = !!dlg && dlg.style.display !== 'none';
    // Nor while a fight is on the strip (C8: the hall doors) - the strip IS
    // the scene then; the bar returns as the way back if the strip is lost.
    const fs = document.querySelector('.fight-strip') as HTMLElement | null;
    const fightOpen = !!fs && fs.style.display !== 'none';
    if (!sceneLive || dlgOpen || fightOpen || !st) {
      this.el.style.display = 'none';
      return;
    }
    const active = lane === 'field' ? this.runner : lane === 'leaguer' ? this.leaguerRunner : this.gatheringRunner;
    active?.setBuilding(st.building_id ?? null);
    const hasCampActions = lane === 'leaguer' && (st.camp_actions?.length ?? 0) > 0;
    const offensive = hasCampActions && st.mode === 'offensive';
    this.el.style.display = '';
    this.line.innerHTML = `<span class="fo-ico">${iconSvg(lane === 'gathering' ? (this.gatheringKind === 'tournament' ? 'swords' : 'camp') : lane === 'field' || offensive ? 'war' : 'keep')}</span>`;
    const headTitle = st.title ?? (lane === 'gathering' ? (this.gatheringKind === 'tournament' ? 'The Lists' : 'The Hunt') : offensive ? 'Siege camp' : 'The field');
    this.line.appendChild(document.createTextNode(st.banner_line ? `${headTitle} — ${st.banner_line}` : headTitle));
    this.controls.replaceChildren();
    if (hasCampActions && st.camp_actions) {
      const warId = st.war_id;
      for (const act of st.camp_actions) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = act.id === 'lift_siege' ? 'wb-btn wb-ghost' : 'wb-btn';
        b.dataset.campAction = act.id;
        b.textContent = act.label;
        b.disabled = !!act.disabled || this.campBusy;
        if (b.disabled) b.style.opacity = '0.5';
        const tip = act.title || CAMP_ACTION_TIP[act.id];
        if (tip) b.title = tip;
        b.addEventListener('click', () => void this.runCampAction(act.id, warId));
        this.controls.appendChild(b);
      }
    }
    const chip = st.chip ?? (lane === 'gathering' ? { id: 'resume', label: st.chip_label || (this.gatheringKind === 'tournament' ? 'Step into the Lists' : 'Return to the Hunt') } : null);
    if (chip) {
      if (lane === 'gathering') this.gatheringChip = chip.id;
      const b = document.createElement('button'); b.className = 'wb-btn'; b.textContent = chip.label;
      const chipId = chip.id; b.addEventListener('click', () => void active?.begin(chipId)); this.controls.appendChild(b);
    }
    if (lane === 'gathering' && this.gatheringKind === 'tournament' && this.openTourneyFolio) {
      const fBtn = document.createElement('button'); fBtn.className = 'wb-btn wb-ghost'; fBtn.textContent = 'Tournament Folio';
      fBtn.addEventListener('click', () => this.openTourneyFolio?.()); this.controls.appendChild(fBtn);
    }
    // Realm Statecraft 1.4: at the eve the orders ride beside the shriving.
    if (lane === 'field' && st.orders_chip) {
      const o = document.createElement('button');
      o.className = 'wb-btn';
      o.textContent = st.orders_chip.label;
      const oid = st.orders_chip.id;
      o.addEventListener('click', () => void active?.begin(oid));
      this.controls.appendChild(o);
    }
    // "Walk the ground" only AFTER the server has placed you (any phase
    // past dawn) — entering the field building before take_your_place
    // fires an entrance-travel that relocates you and mis-records the
    // way home (the audit's goto-before-placement seam). Field lane only.
    const placed =
      lane === 'field' && !['none', 'eve', 'dawn', 'too_late', 'camp'].includes(st.phase);
    const bg = st.battleground;
    const useSettlement = bg?.tier === 'settlement' && !!bg.loc_id && (!!bg.is_siege || !st.building_id);
    const fallbackId = st.building_id || (bg?.tier === 'interior' ? bg.loc_id : null);
    if (placed && (useSettlement || fallbackId)) {
      const g = document.createElement('button');
      g.className = 'wb-btn wb-ghost';
      g.textContent = 'Walk the ground';
      const targetTier = useSettlement ? 'settlement' : 'interior';
      const targetId = useSettlement ? bg!.loc_id : fallbackId!;
      g.addEventListener('click', () => void window.__sovereign?.goto?.(targetTier, { id: targetId }));
      this.controls.appendChild(g);
    }
  }

  private showCampNote(text: string, ok: boolean): void {
    if (this.noteTimer !== null) window.clearTimeout(this.noteTimer);
    this.note.textContent = text;
    this.note.style.color = ok ? '' : 'var(--fo-rubric,#d9725a)';
    this.note.style.display = '';
    this.noteTimer = window.setTimeout(() => {
      this.note.style.display = 'none';
      this.noteTimer = null;
    }, 6000);
  }

  private async runCampAction(action: CampActionId, warId?: string): Promise<void> {
    if (!this.api || this.campBusy) return;
    this.campBusy = true;
    for (const btn of this.controls.querySelectorAll('button')) btn.disabled = true;
    try {
      const r = await this.api.warCampAction(action, warId);
      const text = r?.ok ? (r.message || CAMP_ACTION_OK[action]) : (r?.reason || r?.message);
      if (text) {
        this.pushEvent(r?.ok ? text : `(${text})`);
        this.showCampNote(text, !!r?.ok);
      }
    } catch {
      this.showCampNote('The siege camp did not answer.', false);
    } finally {
      this.campBusy = false;
      window.dispatchEvent(new Event('sovereign:warfield'));
      window.dispatchEvent(new Event('sovereign:coin'));
    }
  }
}
