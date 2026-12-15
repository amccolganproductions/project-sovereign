/**
 * WHO THE STREET HOLDS STILL, AND FOR WHOM (Towns B4 fix G4) - pure, so a node check can run it.
 *
 * Two doors walk the lord up to people in a town street: a hail (SettlementTier engage) and
 * Join on an overheard bubble (joinStreetTalk). Each freezes the souls it walks to. They used
 * to share one bare Set, so the one that lost cleared the other's holds: Join, then clicking
 * one of the speakers to hail her, cancelled the Join's stroll and its `finally` deleted the
 * very speaker the hail was walking up to (she wandered off mid-hail); a hail that failed
 * cleared everything, the Join's speakers too.
 *
 * Now every approach takes a TOKEN (begin). The newest approach is the current one: an older
 * one that wakes from an await sees it is no longer current and stands down, and begin()
 * lets go of the superseded approach's holds at once. Holds are kept per token and `ids` is
 * their union, so releasing one approach never frees a soul another approach (or an open
 * parley) still holds. An approach that opened its parley is settled: its holds stay until
 * the parley ends (endParley), which frees every settled hold but never the holds of an
 * approach still under way.
 */
export class ApproachHolds {
  /** Every soul held, by anyone: the street's frozen set (read with has()). */
  readonly ids = new Set<string>();
  private token = 0;
  /** The approach still under way (walking, awaiting the server), 0 when none. */
  private live = 0;
  private readonly by = new Map<number, Set<string>>();

  /** A new approach: it is the current one; the one it supersedes lets go. */
  begin(): number {
    if (this.live) this.release(this.live);
    this.token += 1;
    this.live = this.token;
    return this.token;
  }

  /** Is this approach still the newest? (Check after every await.) */
  current(t: number): boolean {
    return t === this.token;
  }

  /** Hold a soul for this approach. A superseded approach holds no one. */
  hold(t: number, cid: string): boolean {
    if (!this.current(t)) return false;
    let s = this.by.get(t);
    if (!s) this.by.set(t, (s = new Set<string>()));
    s.add(cid);
    this.ids.add(cid);
    return true;
  }

  /** The approach opened its parley: its holds last until the parley ends. */
  settle(t: number): void {
    if (this.live === t) this.live = 0;
  }

  /** The approach stood down: only ITS holds go. */
  release(t: number): void {
    if (this.live === t) this.live = 0;
    if (!this.by.delete(t)) return;
    this.rebuild();
  }

  /** A parley is over: every settled hold goes; an approach still under way keeps its own. */
  endParley(): void {
    for (const t of [...this.by.keys()]) if (t !== this.live) this.by.delete(t);
    this.rebuild();
  }

  /** One soul is out of the talk (led away, sent off) while it goes on: she alone goes. */
  unhold(cid: string): void {
    for (const s of this.by.values()) s.delete(cid);
    this.rebuild();
  }

  has(cid: string): boolean {
    return this.ids.has(cid);
  }

  /** Held by the approach still WALKING UP (not yet settled into a talk). Once the talk is
   *  open the street reads its live membership instead (on-foot P1.4b, swarm S2.5): a soul
   *  invited in is held, one who leaves walks off - the settled holds only stand in when no
   *  talk is showing. */
  walkingUp(cid: string): boolean {
    return this.live !== 0 && !!this.by.get(this.live)?.has(cid);
  }

  private rebuild(): void {
    this.ids.clear();
    for (const s of this.by.values()) for (const cid of s) this.ids.add(cid);
  }
}
