/** THE TOWN-RAISING HOLD, ONE ref-counted owner. While a raise call is out
 *  (JourneyBar's charter and people steps, SettlementTier's raise behind the
 *  arrival veil) the world must stand still: `body.town-raising` holds the
 *  HUD's Wait and "a minute" (UIOverlay). Two holders overlap in play (a ride
 *  arrives while a step is out), so neither may clear the class directly. */
let depth = 0;

export function holdTownRaising(on: boolean): void {
  depth = Math.max(0, depth + (on ? 1 : -1));
  document.body.classList.toggle('town-raising', depth > 0);
}

/** For checks: the current hold count. */
export function townRaisingDepth(): number {
  return depth;
}
