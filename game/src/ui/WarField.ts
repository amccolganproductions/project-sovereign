import type { BackendAPI, FightState, WarFieldActResult, WarFieldScene } from '../net/BackendAPI';
import type { DialoguePanel } from './DialoguePanel';
import { herePlace, isHere } from '../core/placeHere';

const SURRENDER_CHIPS = new Set(['confirm_yield']);
const SURRENDER_ARM_LABEL = 'Click again to surrender the castle';

/**
 * The witnessed field's scene runner (war epic M6). Deliberately dumb:
 * it renders whatever scene block the server hands it — narration,
 * spoken lines, casualty micro-beats, chips — and posts chip ids back.
 * All mechanics live server-side; phase state survives refresh/crash
 * because the session is the server's, not this class's.
 *
 * The same runner carries M8's leaguer, sortie and escalade — new
 * content keys, same contract.
 */
export class WarFieldScenes {
  private dialogue: DialoguePanel | null = null;
  private pushEvent: (text: string) => void = () => undefined;
  private poster: ((action: string, words?: string) => Promise<WarFieldActResult>) | null = null;
  private busy = false;
  private buildingId: string | null = null;
  private lastScene: WarFieldScene | null = null;
  private armedChip: { id: string; timer: number } | null = null;
  /** C8: hand a fight the scene began (or resumed) to the fight strip. A
   *  null state means "re-read the server's fight" (a resume carries none). */
  private onFight: ((fight: FightState | null) => void) | null = null;

  connect(
    api: BackendAPI,
    dialogue: DialoguePanel,
    pushEvent: (t: string) => void,
    poster?: (action: string, words?: string) => Promise<WarFieldActResult>,
    onFight?: (fight: FightState | null) => void,
  ): void {
    this.dialogue = dialogue;
    this.pushEvent = pushEvent;
    this.onFight = onFight ?? null;
    // The same dumb runner serves the field (M6) and the leaguer (M8) —
    // only the endpoint differs.
    this.poster = poster ?? ((action, words) => api.warFieldAct(action, words));
  }

  setBuilding(id: string | null): void {
    this.buildingId = id;
  }

  /** Open (or resume) the scene by firing the WarBar's chip action. */
  async begin(action: string): Promise<void> {
    const res = await this.act(action);
    // Taking your place means standing there: the server has now placed
    // you on the field, so walk the camera onto it and re-open the card
    // over the ground. Order matters — enter AFTER the placement (else the
    // entry would relocate you and mis-record your way home), and re-open
    // AFTER the tier switch (which closes the dialogue). A refused or
    // failed act must NOT walk anywhere — the audit found a stale card
    // could smuggle the player onto the ground of a day already done.
    if (action === 'take_your_place' && res?.ok && res.scene) {
      await this.walkOntoField();
    }
  }

  /** Enter the 3D field and re-open the current card on top of it. A tier
   *  switch closes the dialogue, so re-render once it settles. */
  private async walkOntoField(): Promise<void> {
    if (!this.buildingId || !this.lastScene) return;
    try {
      await window.__sovereign?.goto?.('interior', { id: this.buildingId });
      await new Promise((r) => setTimeout(r, 300));
      if (this.lastScene) this.render(this.lastScene);
      // Tell the WarBar at once — a slow tier build otherwise leaves the
      // strip painted over the freshly re-opened card until its next poll.
      window.dispatchEvent(new CustomEvent('sovereign:warfield'));
    } catch {
      /* the card already carries the scene */
    }
  }

  private async act(action: string, words?: string): Promise<WarFieldActResult | null> {
    if (!this.poster || !this.dialogue || this.busy) return null;
    this.clearArm();
    this.busy = true;
    this.dialogue.setBusy(true);
    try {
      const res = await this.poster(action, words);
      if (!res.ok) {
        // A deflection must be SEEN — on the card when it is open, in the
        // event feed when the chip came from the bar with no card up.
        const line = res.line ?? res.reason ?? '';
        if (line) {
          if (this.dialogue.isOpen) this.dialogue.addNarration(line);
          else this.pushEvent(line);
        }
        return res;
      }
      // THE BETRAYED GATE (C8, user c8.1): the ladders came in through a
      // gate opened from within, and he fights at the hall doors. The fight
      // is Epic B's, not a card: the scene's fixed lines go to the margin
      // (newest last, the thing he reads as the strip opens), the card
      // closes, and the strip takes the screen. A resume of that phase
      // carries no fight - the strip re-reads the server's. When the fight
      // ends the server settles the day (war_leaguer.on_gate_fight_ended)
      // and the bar reads it afresh.
      if (res.fight || res.scene?.phase === 'esc_fight') {
        this.lastScene = null;
        for (const n of res.scene?.narration ?? []) this.pushEvent(n);
        if (this.dialogue.isOpen) this.dialogue.close();
        if (this.onFight) this.onFight(res.fight ?? null);
        window.dispatchEvent(new CustomEvent('sovereign:warfield'));
        return res;
      }
      if (res.scene) {
        this.lastScene = res.scene;
        // Casualty micro-beats ride the event feed ONCE, when the scene
        // first arrives — render() may replay the same block many times.
        for (const m of res.scene.micro ?? []) this.pushEvent(m);
        this.render(res.scene);
        // The field-after re-dresses the ground under your feet — if you
        // are standing ON the field (in its tier), re-enter to see it
        // change, then the card returns on top.
        if (res.scene.reenter && this.isOnField()) await this.walkOntoField();
      }
      window.dispatchEvent(new CustomEvent('sovereign:warfield'));
      // A blow on the field may have killed the lord (Epic A): the HUD's
      // refresh raises the succession or the end screen if it did.
      window.dispatchEvent(new CustomEvent('sovereign:moved'));
      return res;
    } catch (err) {
      console.error('[field] act failed:', err);
      const line = '(The field is lost in noise for a moment — try again.)';
      if (this.dialogue?.isOpen) this.dialogue.addNarration(line);
      else this.pushEvent(line);
      return null;
    } finally {
      this.busy = false;
      this.dialogue?.setBusy(false);
    }
  }

  private isOnField(): boolean {
    try {
      if (window.__sovereign?.tier?.() !== 'interior') return false;
      // Any interior is not the field — only the field's own ground is.
      // (P3.10) the place on screen is core/placeHere's: the field's own building, or no roof registered
      const here = herePlace('interior');
      return !here || !this.buildingId ? true : isHere({ interior: this.buildingId });
    } catch {
      return false;
    }
  }

  private clearArm(): void {
    if (!this.armedChip) return;
    window.clearTimeout(this.armedChip.timer);
    this.armedChip = null;
  }

  private armChip(scene: WarFieldScene, id: string): void {
    this.clearArm();
    const timer = window.setTimeout(() => {
      if (this.armedChip?.id !== id) return;
      this.armedChip = null;
      if (this.lastScene === scene && this.dialogue?.isOpen) this.renderChips(scene);
    }, 6000);
    this.armedChip = { id, timer };
    this.renderChips(scene);
  }

  private renderChips(scene: WarFieldScene): void {
    const dlg = this.dialogue;
    if (!dlg) return;
    const raw = (scene.chips ?? []).filter((c) => !(!!scene.input && c.id === 'add_words'));
    const chips = raw.map((c) => {
      const isSurrender = !scene.done && SURRENDER_CHIPS.has(c.id);
      const isArmed = isSurrender && this.armedChip?.id === c.id;
      const baseLabel = c.note ? `${c.label} — ${c.note}` : c.label;
      return {
        label: isArmed ? SURRENDER_ARM_LABEL : baseLabel,
        title: isSurrender ? (isArmed ? 'Press again to yield the keys and surrender' : 'Press twice to surrender the castle') : undefined,
        onPick: scene.done
          ? () => { this.clearArm(); dlg.close(); }
          : isSurrender
            ? () => { if (this.armedChip?.id !== c.id) { this.armChip(scene, c.id); return; } this.clearArm(); void this.act(c.id); }
            : () => { this.clearArm(); void this.act(c.id); },
      };
    });
    if (scene.done && !chips.length) chips.push({ label: 'Enough', title: undefined, onPick: () => dlg.close() });
    dlg.setChips(chips);
    const btns = document.querySelectorAll<HTMLButtonElement>('.dialogue-panel .dlg-chip');
    raw.forEach((c, idx) => {
      const btn = btns[idx];
      if (!btn || scene.done || !SURRENDER_CHIPS.has(c.id)) return;
      btn.dataset.arm = SURRENDER_ARM_LABEL;
      if (this.armedChip?.id === c.id) { btn.dataset.armed = '1'; btn.classList.add('armed'); }
    });
  }

  private render(scene: WarFieldScene): void {
    const dlg = this.dialogue;
    if (!dlg) return;
    this.clearArm();
    const wantsWords = !!scene.input;
    dlg.openChoice(scene.title, {
      // Take Leave closes the card WITHOUT losing phase — the WarBar's
      // chip re-opens the scene exactly where it stood. Never lock.
      onLeave: () => {
        this.clearArm();
        dlg.close();
        window.dispatchEvent(new CustomEvent('sovereign:warfield'));
      },
      onSend: wantsWords ? (msg: string) => void this.act('add_words', msg) : undefined,
      placeholder: scene.input?.placeholder,
    });
    for (const n of scene.narration ?? []) dlg.addNarration(n);
    for (const s of scene.speech ?? []) dlg.addSpeechLine(s.name, s.text);
    for (const m of scene.micro ?? []) dlg.addNarration(m);
    this.renderChips(scene);
  }
}
