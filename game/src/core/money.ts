/**
 * money.ts — £sd formatting, a line-for-line mirror of
 * backend/db/finance_model.py (fmt_lsd / fmt_lsd_compact).
 *
 * The base unit everywhere is the SILVER PENNY (d), an integer.
 * £1 = 20s = 240d. Golden cases (duplicated in probe_finances.py so
 * drift between the two implementations is visible):
 *   fmtLSD(0)    === "0d"
 *   fmtLSD(7)    === "7d"
 *   fmtLSD(30)   === "2s 6d"
 *   fmtLSD(240)  === "£1"
 *   fmtLSD(530)  === "£2 4s 2d"
 *   fmtLSD(4800) === "£20"
 *   fmtLSD(-30)  === "-2s 6d"
 *   fmtLSDCompact(1120)  === "£4 13s"
 *   fmtLSDCompact(24000) === "£100"
 */

export const PENCE_PER_SHILLING = 12;
export const PENCE_PER_POUND = 240;

/** '£2 4s 2d' — zero components omitted ('£2 6d', never '£2 0s 6d'). */
export function fmtLSD(pence: number): string {
  let p = Math.trunc(Number.isFinite(pence) ? pence : 0);
  const sign = p < 0 ? "-" : "";
  p = Math.abs(p);
  const pounds = Math.floor(p / PENCE_PER_POUND);
  const rem = p % PENCE_PER_POUND;
  const shillings = Math.floor(rem / PENCE_PER_SHILLING);
  const pennies = rem % PENCE_PER_SHILLING;
  const parts: string[] = [];
  if (pounds) parts.push(`£${pounds}`);
  if (shillings) parts.push(`${shillings}s`);
  if (pennies || parts.length === 0) parts.push(`${pennies}d`);
  return sign + parts.join(" ");
}

/** HUD form: '7d' / '4s 6d' / '£2 4s' (pence dropped) / '£120' (>= £100). */
export function fmtLSDCompact(pence: number): string {
  let p = Math.trunc(Number.isFinite(pence) ? pence : 0);
  const sign = p < 0 ? "-" : "";
  p = Math.abs(p);
  const pounds = Math.floor(p / PENCE_PER_POUND);
  const rem = p % PENCE_PER_POUND;
  const shillings = Math.floor(rem / PENCE_PER_SHILLING);
  const pennies = rem % PENCE_PER_SHILLING;
  if (pounds >= 100) return `${sign}£${pounds}`;
  if (pounds) return shillings ? `${sign}£${pounds} ${shillings}s` : `${sign}£${pounds}`;
  if (shillings) return pennies ? `${sign}${shillings}s ${pennies}d` : `${sign}${shillings}s`;
  return `${sign}${pennies}d`;
}
