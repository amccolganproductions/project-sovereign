import type { BackendAPI, CouncilIntel, EconomyLoanOffer, EconomyStores, EconomyTitle, EconomyView, EndowKind, FeastOptions, FeastQuote, GatheringGuestRow, HuntOptions, PlayerWalkPeek, TourneyOptions, WeddingTerm, FinanceMotion, FinanceResult, PortionKin, VehicleView, WorkDoes } from '../net/BackendAPI';
import { dayNo, ymdOf } from './CalendarSheet';
import { worldDateKey } from '../core/timeBus';
import { fmtLSD } from '../core/money';
import { afterFootTravel } from '../core/tierCrossing';
import { fetchPendingProposals, openLetterGate, overruleBatch, proposeBatch, withdrawBatch, type PendingBatch, type ProposalOp, type TreasuryRoomInfo } from '../net/officerProposals';
import { getBooksState, replaceLostBook, type EconomyBookFields, type StatecraftBookSummary } from '../net/statecraftBooksApi';
import { FolioWindow, cap, dateText, esc, ico, sentence, type InfoCard } from './folioWindow';
import { iconSvg } from './icons';
import { landWhereHeld, withSally } from './sally';
import { workArt } from './workArt';
import { pageLine, ridingWords } from './orderByLetter';
import { sortByLabel } from './listToolbar';

/** Local narrow extension for active-work visit metadata (harmonized in BackendAPI.ts in Wave 2). */
export interface ActiveWorkVisit {
  where_text?: string; place_id?: string | null; place_name?: string | null;
  visit_id?: string | null; slot_index?: number | null; build_stage?: number;
}

/** Local narrow extension for county producing & military buildings breakdown. */
export interface CountyBuildingRow {
  key: string; name: string; category: string; source: string;
  level?: number; condition?: number; benefit: string;
}

/** Smart Visit-site (<= 30 min walk) / Plan-a-trip (> 30 min) chip for an active construction site. */
export function workSiteBtnHtml(
  visitId: string | null | undefined, placeName: string, slotIndex: number | null | undefined,
  peek: PlayerWalkPeek | null | undefined, busy: boolean,
): string {
  if (!visitId || visitId.startsWith('xing:')) return '';
  const slotAttr = slotIndex != null && Number.isFinite(slotIndex) ? ` data-slot="${slotIndex}"` : '';
  const attrs = ` data-visit-id="${esc(visitId)}" data-place-name="${esc(placeName)}"${slotAttr}`;
  if (peek?.walk) {
    const label = !peek.same_place && peek.minutes != null && peek.minutes > 0 ? `Visit site (~${peek.minutes} min)` : 'Visit site';
    return `<button type="button" class="tp-chip ew-gold" data-act="work-visit"${attrs} ${busy ? 'disabled' : ''}>${ico('travel')}<span>${esc(label)}</span></button>`;
  }
  return `<button type="button" class="tp-chip" data-act="work-plan"${attrs} ${busy ? 'disabled' : ''}>${ico('travel')}<span>Plan a trip</span></button>`;
}

/** Visit (on-foot, carrying parley companions) or open RoutePlanner aimed at an active build site. */
export async function goToWorkSite(
  api: BackendAPI, pushEvent: (t: string) => void, closePanel: () => void,
  mode: 'visit' | 'plan', visitId: string, placeName: string, slotIndex?: number | null,
): Promise<void> {
  if (!visitId || visitId.startsWith('xing:')) return;
  const host = window as Window & { __sovereignFocusPlotSlot?: { placeId: string; slot: number } };
  if (slotIndex != null && Number.isFinite(slotIndex)) {
    host.__sovereignFocusPlotSlot = { placeId: visitId, slot: slotIndex };
  } else {
    delete host.__sovereignFocusPlotSlot;
  }
  closePanel();
  if (mode === 'visit') {
    try {
      const r = await withSally((c) => api.playerTravel(visitId, 'foot', c), {
        toName: placeName || 'the build site', say: (t) => pushEvent(`(${t})`), land: () => landWhereHeld(api),
      });
      if (!r) { delete host.__sovereignFocusPlotSlot; return; }
      if (!r.journey) { afterFootTravel(r, { say: pushEvent }); return; }
    } catch { /* walk refused (e.g. too_far race) — fall back to trip planner */ }
  }
  window.dispatchEvent(new CustomEvent('sovereign:plan-journey', { detail: { destinationId: visitId, destinationName: placeName || '' } }));
}

/**
 * The Economy book (Finances II, D9; the folio uplift 2026-10-18) — the
 * steward's account, laid open in the folio windows' language.
 *
 * WRITTEN FOR THE LORD WHO HAS NEVER KEPT A BOOK. The left page answers the
 * three questions a new player has, in order, and nothing else: what have I
 * got (the purse and the treasury, side by side), where does it go (next
 * month as two bars, coming in and going out, with the chest after), and
 * what wants me (one line per trouble, each a door to the leaf that answers
 * it). A fold beneath it says how the account works, open on the first
 * visit and remembered shut after.
 *
 * The right page turns by icon tabs. Every leaf opens with one sentence of
 * what it is for; every control says what it does beside it — a choice
 * shows its consequence under the capsule, a work what it is FOR, a term of
 * art (render, tallage, gage, corvée) its meaning on hover.
 *
 * The book law (folioWindow): it SHOWS and the lord may ACT on it, but it
 * never PROMPTS — an irreversible act (abandoning a work, refusing the
 * king) is a two-step armed chip, every answer is written inline beside its
 * control. It shows what the steward REPORTS, so a skim is simply absent.
 * Every sum is pence on the wire and goes through fmtLSD here.
 *
 * LedgerPanel.ts re-exports this class so the HUD's open path (the coffers
 * tab, G) is unchanged.
 */

type Tab = 'coffers' | 'demesne' | 'stores' | 'trade' | 'roads' | 'household' | 'debts' | 'arms' | 'council';

const TABS: { id: Tab; label: string; icon: string; intro: string }[] = [
  { id: 'coffers', label: 'Coffers', icon: 'coffers', intro: 'Your personal purse, your unified Realm Treasury, county tax rates, and monthly account rolls.' },
  { id: 'demesne', label: 'Demesne', icon: 'hamlet', intro: 'County unrest, road safety, monthly render, and the works you can build.' },
  { id: 'stores', label: 'Stores', icon: 'satchel', intro: 'Household barns, county food reserves until harvest, market prices, and workshops.' },
  { id: 'trade', label: 'Trade', icon: 'haggle', intro: 'Your wains and cog, plus goods bought and sold at your markets.' },
  { id: 'roads', label: 'Roads', icon: 'travel', intro: 'Road banditry, knights on patrol, tolls, and active merchant trains.' },
  { id: 'household', label: 'Household', icon: 'house', intro: 'Monthly spending envelopes, wages, kin portions, castellans, audits, and feasts.' },
  { id: 'debts', label: 'Debts', icon: 'quill', intro: 'Active loans, court judgments, and lenders willing to advance coin.' },
  { id: 'arms', label: 'Arms', icon: 'swords', intro: 'Monthly cost of your household knights, companies, and drill (manage knights in Military, X).' },
  { id: 'council', label: 'Council', icon: 'council', intro: 'Treasury motions before the council, officer requests, and past fiscal decisions.' },
];

/** The steward's envelopes (finance_policy._CHOICES), in the book's order. */
const ENVELOPES: {
  key: 'table' | 'repairs' | 'alms' | 'works_auto' | 'focus';
  label: string;
  icon: string;
  what: string;
  choices: { id: string; label: string; does: string }[];
}[] = [
  {
    key: 'table', label: 'The table', icon: 'eat', what: 'Food and candles for the hall.',
    choices: [
      { id: 'lean', label: 'Lean', does: '−30% food, −40% candles. Steward and Marshal opinion −1/month.' },
      { id: 'customary', label: 'Customary', does: 'Standard upkeep for your rank. No opinion change.' },
      { id: 'lordly', label: 'Lordly', does: '+50% food and candles. Steward and Marshal opinion +1/month.' },
    ],
  },
  {
    key: 'repairs', label: 'Repairs', icon: 'keep', what: 'Monthly upkeep of completed works.',
    choices: [
      { id: 'deferred', label: 'Deferred', does: '0 cost, but built works lose 15% condition/month (50% benefit below 40%).' },
      { id: 'customary', label: 'Customary', does: '0.25% of build cost/month; holds condition steady.' },
      { id: 'full', label: 'Full', does: '0.5% of build cost/month; mends +5% condition/month.' },
    ],
  },
  {
    key: 'alms', label: 'Alms', icon: 'hand', what: 'Share of coin render given to the poor.',
    choices: [
      { id: 'none', label: 'None', does: '0% given. No unrest relief or piety gain.' },
      { id: 'customary', label: 'Customary', does: '1% of coin render. County unrest −1 and piety +1/month.' },
      { id: 'open', label: 'Open-handed', does: '3% of coin render. County unrest −2 and piety +2/month.' },
    ],
  },
  {
    key: 'works_auto', label: 'Works without you', icon: 'quill', what: 'Whether the steward may start affordable works automatically.',
    choices: [
      { id: 'off', label: 'Ask me first', does: 'No work starts without your approval; suggestions appear under Council.' },
      { id: 'pick', label: 'The steward’s choice', does: 'Starts needed works automatically when the treasury can cover full cost plus 3 months of bills.' },
    ],
  },
  {
    key: 'focus', label: 'First care', icon: 'quill', what: 'Your steward’s top priority (pick 1 of 3).',
    choices: [
      { id: 'accounts', label: 'The accounts', does: 'Focuses on collecting full render and keeping clean rolls; trade is left to merchants.' },
      { id: 'trade', label: 'The trade', does: 'Sponsors 1 merchant train/week in your chosen good using treasury funds; less oversight on render.' },
      { id: 'stores', label: 'The stores', does: 'Takes more render in food, doubles barn reserves, and buys grain when lean; less coin reaches the chest.' },
    ],
  },
];

/** The commodities a steward may be told to deal in (econ_catalog.GOODS). */
const COMMODITIES: [string, string][] = [
  ['grain_sack', 'Grain'], ['flour_sack', 'Flour'], ['bread_batch', 'Bread'], ['ale_cask', 'Ale'],
  ['fresh_fish_load', 'Fresh fish'], ['fish_barrel', 'Salt fish'], ['salt_sack', 'Salt'], ['wool_sack', 'Wool'],
  ['cloth_bolt', 'Cloth'], ['timber_load', 'Timber'], ['charcoal_load', 'Charcoal'], ['stone_load', 'Stone'],
  ['ore_load', 'Iron ore'], ['iron_bar', 'Iron'], ['tools_crate', 'Tools'], ['arms_crate', 'Arms'],
  // the luxuries (scarcity: wants and named cravings) - unlisted, their keys leaked onto the page (comb u4)
  ['wine_cask', 'Wine'], ['furs_bale', 'Furs'], ['spice_box', 'Spices'],
];

/** The food bands (econ_catalog FOOD_BANDS): the word the tally shows, and what it means. */
/** The measure each good is counted in (user 10-25: "1 arms" - 1 what?). The catalogue key names
 *  it (grain_SACK, ale_CASK); loads of timber, stone, ore and charcoal are cartloads. */
const GOOD_UNIT: Record<string, [string, string]> = {
  grain_sack: ['sack', 'sacks'], flour_sack: ['sack', 'sacks'], salt_sack: ['sack', 'sacks'], wool_sack: ['sack', 'sacks'],
  fresh_fish_load: ['basket', 'baskets'], fish_barrel: ['barrel', 'barrels'],
  ale_cask: ['cask', 'casks'], wine_cask: ['cask', 'casks'],
  timber_load: ['cartload', 'cartloads'], stone_load: ['cartload', 'cartloads'], ore_load: ['cartload', 'cartloads'],
  charcoal_load: ['cartload', 'cartloads'], iron_bar: ['bar', 'bars'], cloth_bolt: ['bolt', 'bolts'],
  bread_batch: ['batch', 'batches'], tools_crate: ['crate', 'crates'], arms_crate: ['crate', 'crates'],
  furs_bale: ['bale', 'bales'], spice_box: ['box', 'boxes'],
};
const unitOf = (key: string, n: number): string => {
  const u = GOOD_UNIT[key] ?? ['lot', 'lots'];
  return Math.round(n) === 1 ? u[0] : u[1];
};
/** "4,292 sacks" */
const countOf = (key: string, n: number): string => `${Math.round(n).toLocaleString('en-GB')} ${unitOf(key, n)}`;
/** "6 crates of tools" */
const countOfGood = (key: string, n: number, name: string): string => `${countOf(key, n)} of ${name.toLowerCase()}`;

/** A good's little glyph (icons.ts 'good-<key>'), or nothing for a good without one. */
const goodIco = (key?: string): string => (key && iconSvg(`good-${key}`) ? ico(`good-${key}`, 'ew-gico') : '');

/** Scarcity v2.15 P4: what the lord gives a kinsman (portions.SETTING_MULT). */
/** The standing order for the lord's barns (finance_policy `barn_sales`, 2026-10-26). */
const BARN_CHOICES: { id: string; label: string; does: string }[] = [
  { id: 'keep', label: 'Keep it all', does: 'Sell nothing automatically; unconsumed surplus eventually spoils.' },
  { id: 'surplus_12', label: 'Sell above a year', does: 'Keep 12 months of household food and sell the surplus at market each month.' },
  { id: 'surplus_6', label: 'Sell above half a year', does: 'Keep 6 months of household food and sell the rest monthly for extra coin.' },
];

const SEED_CHOICES: { id: string; label: string; does: string }[] = [
  { id: 'free', label: 'Lend it free', does: 'Lend seed grain at 0% interest when a county eats its seed; repaid at harvest and remembered warmly.' },
  { id: 'customary', label: 'The customary quarter', does: 'Lend seed grain at +25% interest at harvest (forgiven if the next harvest also fails).' },
  { id: 'refuse', label: 'Lend none', does: 'Keep your grain; counties short of seed sow less and reap a smaller harvest.' },
];

const PORTION_CHOICES: { id: string; label: string; does: string }[] = [
  { id: 'cut', label: 'Cut off', does: '0% paid. Causes deep resentment.' },
  { id: 'pin', label: 'Pin money', does: '25% of expected allowance. Leaves them pinched.' },
  { id: 'customary', label: 'Customary', does: '100% of what their rank and birth expect.' },
  { id: 'generous', label: 'Generous', does: '150% of expected allowance. Earns gratitude.' },
];

const KIN_MOOD: Record<string, { word: string; cls: string }> = {
  grateful: { word: 'grateful', cls: 'good' },
  content: { word: 'content', cls: '' },
  pinched: { word: 'pinched', cls: 'warn' },
  aggrieved: { word: 'aggrieved', cls: 'bad' },
};

const FOOD_BAND: Record<string, { word: string; does: string; bad?: boolean }> = {
  plenty: { word: 'Plenty', does: 'More food than needed until harvest; population grows and unrest eases.' },
  enough: { word: 'Enough', does: 'Stores will last until harvest.' },
  lean: { word: 'Lean', does: 'Food will run tight before harvest; growth stalls and unrest rises.' },
  dearth: { word: 'Dearth', does: 'Severe shortage; people die or flee, unrest climbs, and banditry grows.', bad: true },
  famine: { word: 'Famine', does: 'Starvation; rapid population loss and high risk of riot.', bad: true },
};

const TAX_RATES: { id: 'light' | 'customary' | 'harsh'; label: string; does: string }[] = [
  { id: 'light', label: 'Light', does: '80% coin render; county unrest −3/month.' },
  { id: 'customary', label: 'Customary', does: '100% coin render; county unrest −1/month.' },
  { id: 'harsh', label: 'Harsh', does: '125% coin render; county unrest +3/month. Requires council approval.' },
];

/** What a work DOES, as the server reads it from the engine's own numbers (finance_works.work_benefits,
 *  bugs/triaged/20261120-120256-it-would-be-good-to-list-the-benefits-of): one short line each, then its
 *  upkeep. `cls` is the panel's text class. An older payload with no `benefits` falls back to WORK_DOES. */
export function workDoesHtml(w: WorkDoes | null | undefined, key: string, cls: string, worn = false): string {
  const lines = w?.benefits ?? [];
  if (!lines.length) return WORK_DOES[key] ? `<p class="${cls}">${esc(WORK_DOES[key])}</p>` : '';
  // a worn work's list is what it does WHEN SOUND; its upkeep is charged either way, so it stays outside (review N12/C14)
  return (worn ? `<p class="${cls}" style="margin:0">When sound:</p>` : '') +
    `<ul class="${cls}" style="margin:0;padding-left:1.1em">${lines.map((l) => `<li>${esc(l)}.</li>`).join('')}</ul>` +
    (w?.upkeep ? `<p class="${cls}" style="margin:0"><em>${esc(w.upkeep)}.</em></p>` : '');
}

export const WORK_DOES: Record<string, string> = {
  mill: 'Grinds village grain, raising monthly render.',
  market_charter: 'Opens a chartered market: raises render and lets merchant trains trade here.',
  mine_works: 'Works the county mine for extra coin render (richer seams pay more).',
  walls: 'Adds +1 wall level (max 3): +15 days siege supply and −5 resting banditry.',
  barracks: '+1 company slot, +1 man-at-arms per knight’s lance, and lower larder use.',
  muster_yard: '+1 company slot and +25% levy combat strength.',
  armoury: '+50% levy combat strength and −7 days muster time.',
  stables: '+25% army march speed and unlocks horse companies.',
  toll_house: 'Collects 1–4d per traveller crossing county bridges or ferries.',
};

const PAY_ORDER = ['debts', 'household wages and candles', 'knights’ wages', 'kin portions', 'missions', 'works', 'drill', 'repairs', 'alms'];

const BAND_HINT: Record<string, string> = {
  empty: 'Under 0.5 months of bills in the treasury.',
  lean: 'Under 2 months of bills in the treasury.',
  sound: '2–6 months of bills in the treasury.',
  rich: 'Over 6 months of bills in the treasury.',
};

const UNREST_STEPS = ['Quiet', 'Grumbling', 'Thieving', 'Riot'];

const TERMS: Record<string, string> = {
  render: 'Monthly county rents and dues (60% coin to treasury, 40% food to larder). Paid from what common folk earn; unpaid shortfalls raise unrest.',
  treasury: 'Your realm’s single unified treasury chest. Income from all your held lands and vassals arrives here, and all monthly bills are paid from it.',
  purse: 'Coin carried on your person for personal spending and gifts.',
  account: 'Settled on the 1st of each month: render comes in and monthly bills are paid in order.',
  tallage: 'One-off emergency levy equal to 1 month’s coin render (180-day cooldown, requires unrest < 40, adds +15 unrest).',
  geld: 'One-off crown tax demanded on top of monthly tribute.',
  corvee: 'Village labour owed to the lord; reduces food render by 25% while active.',
  gage: 'County coin render pledged to an unpaid creditor until the debt is cleared.',
  unrest: 'County discontent (Quiet → Grumbling → Thieving → Riot). Higher unrest cuts coin render.',
  banditry: 'Outlaw activity on county roads; steals a share of coin render and robs merchant trains.',
  drill: 'Monthly combat training for household knights and hired companies.',
  envelope: 'Standing monthly budget rule for your steward; changes take effect after the next 1st-of-month account.',
};

const INFO: Record<string, InfoCard> = {
  purse: {
    title: 'Privy purse',
    what: 'Personal coin carried on you for direct purchases, travel, and gifts.',
    how: [
      'Separate from the treasury; transfer coin while standing at your treasury chest.',
      'Court fines are deducted automatically on the 1st of each month (always leaving at least 12d).',
      'Currency: 12d = 1s; 20s = £1 (240d).',
    ],
  },
  treasury: {
    title: 'Realm Treasury',
    what: 'One unified chest for your entire realm. Demesne renders and vassal tributes from all held titles land here, and all monthly bills and works draw from it.',
    how: [
      'Use the title selector above as a county/title lens to inspect each county’s taxes, works, stores, and roads.',
      'Runway bands: Empty (< 0.5 months of bills), Lean (< 2 months), Sound (2–6 months), Rich (> 6 months).',
      'The band is only an indicator; penalties happen only when a bill goes unpaid.',
    ],
  },
  month: {
    title: 'Next month',
    what: 'Forecast for the 1st of next month based on last month’s income and current bills.',
    how: [
      'Payment order: liege tribute, debts, household wages/candles, knights’ wages, kin portions, missions, works, drill, repairs, alms.',
      'When funds run out, remaining bills go unpaid. Unpaid staff or knight wages create arrears (knights may leave from month 2).',
      'Tax changes apply on the 1st of next month; envelope changes apply the month after.',
    ],
  },
  alerts: {
    title: 'Wants your eye',
    what: 'Urgent financial issues across all tabs. Click any row to jump to its tab.',
    how: ['Flags unanswered geld, wage arrears, empty treasury, overdue debts, stalled/worn works, unrest ≥ 50, road losses ≥ 10%, audit thefts, and council motions.'],
  },
  tidings: { title: 'This week', what: 'The 6 most recent financial events from the past 7 days.' },
  geld: {
    title: 'The king’s geld',
    what: 'One-off tax demanded by your realm’s top ruler (2 months of normal coin render, minimum 60d), separate from monthly tribute.',
    how: [
      'Usually called around 25 March (35% chance of a second around 29 September). Gaged counties are exempt.',
      'Pay it: paid from treasury (liege opinion −5 if short).',
      'Plead poverty (once): stewardship check to halve the sum; failure costs −5 liege opinion.',
      'Squeeze the hundreds: treasury pays now, next month’s render rises +25%, county unrest +10.',
      'Refuse: pay 0; liege opinion −20. Unanswered after 30 days, the reeve seizes available treasury coin.',
    ],
  },
  'geld-call': {
    title: 'Calling a geld',
    what: 'As sovereign, demand up to 2 months of coin render from every vassal county (once per year).',
    how: ['Raises unrest by +8 in each taxed county; vassal lords’ opinion does not change.'],
  },
  move: {
    title: 'Move coin',
    what: 'Transfers coin between your personal purse and your unified Realm Treasury chest while you stand in your seat’s treasury room.',
    how: [
      'You can also click the physical chest in that room to draw or deposit coin.',
      'Drawing over 25% of the month’s starting treasury lowers Steward opinion by 10 (max once/month).',
      'First deposit each month raises Steward opinion by 2.',
    ],
  },
  tax: {
    title: 'The tax on the county',
    what: 'Sets how hard reeves collect county render on the 1st of next month.',
    how: [
      'Light: 80% render, unrest −3/month (no extra benefit once unrest is 0).',
      'Customary: 100% render, unrest −1/month.',
      'Harsh: 125% render, unrest +3/month (requires council vote).',
    ],
  },
  rolls: {
    title: 'The rolls',
    what: 'Monthly account ledgers and purse transfers, newest first.',
    how: ['Embezzlement by a dishonest steward hides as lower reported render; run an Audit (Household tab) to uncover it.'],
  },
  render: {
    title: 'Render',
    what: 'Monthly county income: 60% coin into the treasury, 40% food into your seat’s larder.',
    how: [
      'Scales with settlements, wealth, September harvest (70%–125%), tax rate, steward skill (85%–115%), and built works.',
      'Unrest and banditry reduce coin render only (capped at −50% combined).',
      '10% of net coin render goes to your liege as tribute unless you are sovereign.',
    ],
  },
  produce: { title: 'Produce', what: 'Goods produced locally that merchant trains export to other markets.' },
  gage: {
    title: 'Gage',
    what: 'Pledged county coin render seized each month by an overdue lender until the debt is paid.',
    how: ['Clears immediately once repaid (use Repay early on the Debts tab).'],
  },
  tallage: {
    title: 'Tallage',
    what: 'One-off emergency levy equal to 1 month of coin render, collected immediately.',
    how: ['180-day cooldown per county; requires unrest < 40; adds +15 unrest for 91 days.'],
  },
  unrest: {
    title: 'The county’s temper',
    what: 'Public discontent (0–100 scale): Quiet (< 50), Grumbling (50–69, −10% coin), Thieving (70–84, −25% coin), Riot (85+, −50% coin for 90 days).',
    how: ['Monthly shifts: Tax (Light −3, Customary −1, Harsh +3), Alms (Customary −1, Open-handed −2). Tallage adds +15; geld squeeze +10.'],
  },
  banditry: {
    title: 'Banditry',
    what: 'Road lawlessness (0–100). Outlaws steal half the banditry score as % of coin render (e.g. 40 banditry = 20% lost, max 50%).',
    how: ['Drifts 5%/week toward resting level (~30, lowered −4 per patrolling lance and −5 per wall level; raised by unrest ≥ 50 or robberies).'],
  },
  kept: {
    title: 'Render kept',
    what: 'Percentage of coin render that reaches you past road outlaws (100% − half of banditry, minimum 50%).',
    how: ['Food render is never lost to outlaws.'],
  },
  'work-live': {
    title: 'A work being built',
    what: 'Construction progresses 1 week per week and is paid in monthly instalments.',
    how: [
      'Missed instalments stall progress; 3 missed months in a row abandons the project and forfeits all coin paid.',
      'Corvée works (mill, mine, walls, armoury) cut county food render by 25% during construction.',
    ],
  },
  built: {
    title: 'Built works',
    what: 'Completed county buildings. Full benefit at ≥ 40% condition, 50% below 40%, 0% at 0%.',
    how: ['Repairs (Household tab): Deferred −15%/month (free), Customary holds steady (0.25%/month), Full +5%/month (0.5%/month).'],
  },
  feasts: {
    title: 'Feasts, weddings and gifts',
    what: 'Spend treasury coin and larder food to impress guests, household, and vassals.',
    how: [
      'Tiers: Modest, Customary, Great, Lavish. Serving below your rank’s expectation insults guests; Great/Lavish also feeds the county and lowers unrest.',
      'Holding multiple feasts within 90 days gives diminishing returns; feasting during famine angers people.',
    ],
  },
  wedding: {
    title: 'Weddings to come',
    what: 'The house paying the dowry hosts and chooses the wedding feast tier beforehand.',
    how: ['Dowry is paid on the wedding day (falling short insults the other house). Unchosen feast tiers default to what the treasury can afford.'],
  },
  endow: { title: 'A gift to the holy house', what: 'Annual gift of coin (plus stone/timber for a chapel) for piety and clergy opinion (max 1/year).' },
  works: {
    title: 'Works you might begin',
    what: 'County buildings that boost monthly render or military strength (max 1 active construction per county).',
    how: [
      'Paid in instalments (first down payment on start, monthly instalments, remainder on completion; camps pay 100% upfront).',
      'Market charters require royal licence (granted if crown opinion ≥ 0; 90-day retry on refusal).',
    ],
  },
  graft: {
    title: 'The reeves',
    what: 'Share of collected dues skimmed by local reeves and bailiffs, as estimated by your steward.',
    how: ['High-skill honest stewards report exact problem counties; corrupt stewards downplay graft. Audits and high diligence curb it.'],
  },
  spyhome: {
    title: 'Your spymaster at home',
    what: 'Domestic intelligence on reeve corruption, embezzlers, and rival claimants (paused while spymaster is abroad).',
  },
  lifeline: {
    title: 'The steward asks',
    what: 'Emergency foreign cog cargo offered when the realm lacks a critical good. Unanswered offers sail away after a few days.',
  },
  wants: {
    title: 'What the folk want',
    what: 'County supply of Needs (timber, salt, cloth, tools), Comforts (ale, bread, salt fish), and town Cravings (wine, furs, spices).',
    how: ['Unmet Needs raise unrest; met Comforts calm unrest and aid growth; met Cravings boost workshop output up to +10%.'],
  },
  untapped: {
    title: 'Untapped',
    what: 'Natural resources in this county (ore, timber, game, harbour coast) awaiting construction on the Demesne tab.',
  },
  patrol: {
    title: 'Men on the roads',
    what: 'Household knights assigned on the Military book’s Knights tab to patrol roads or escort merchant trains.',
    how: [
      'Patrol: ~10 days out, 4 days resting; each seasoned lance lowers resting banditry by ~4.',
      'Knights on patrol or escort still draw monthly wages and do not join army musters.',
    ],
  },
  tolls: {
    title: 'Tolls and market dues',
    what: 'Bridge/ferry tolls (1–4d per traveller, reduced by banditry) and market dues (10% of arriving merchant train cargo, paid monthly).',
  },
  trains: {
    title: 'Merchant trains',
    what: 'Wagon trains hauling goods between markets (up to 6 active realm-wide).',
    how: [
      'Arriving trains pay 10% cargo value in market dues; sponsored trains return up to 140% if they arrive safely.',
      'Bandits may rob trains each leg (100% cargo loss); assigning any guard halves robbery risk.',
    ],
  },
  'env:table': {
    title: 'The table',
    what: 'Monthly hall food and candle standard.',
    how: ['Lean: 70% food / 60% candles, Steward & Marshal −1/month. Customary: 100%. Lordly: 150%, Steward & Marshal +1/month.'],
  },
  'env:repairs': {
    title: 'Repairs',
    what: 'Monthly maintenance for built works.',
    how: ['Deferred: 0 cost, −15% condition/month. Customary: 0.25% cost/month, steady. Full: 0.5% cost/month, +5% condition/month.'],
  },
  'env:alms': {
    title: 'Alms',
    what: 'Monthly poor relief paid last from coin render.',
    how: ['None: 0%. Customary: 1% render, unrest −1, piety +1/month. Open-handed: 3% render, unrest −2, piety +2/month.'],
  },
  'env:works_auto': {
    title: 'Works without you',
    what: 'Controls whether the steward starts affordable county works automatically on the 1st of each month.',
    how: ['Requires enough treasury coin to cover the full work cost plus 3 months of bills.'],
  },
  wages: {
    title: 'Wages and board',
    what: 'Staff wages, knight wages, candles, and larder food consumed at the last monthly account.',
    how: ['Filled by the 40% food share of render; if the larder runs short, the steward buys grain at 1d per person-day.'],
  },
  audit: {
    title: 'The audit',
    what: '7-day inspection of the steward’s rolls to uncover embezzlement from the past 180 days.',
    how: [
      'Dishonest stewards skim 10%–20% of monthly coin render.',
      'Base detection is ~42% at equal skill (±4% per stewardship point difference; lower if the auditor likes the steward).',
      'Uncovers proof only — dismiss or prosecute the steward separately.',
    ],
  },
  owed: { title: 'Owed, all told', what: 'Total balance of all active loans plus unpaid court judgments.' },
  loan: {
    title: 'How this loan is repaid',
    what: 'Billed at 1/3 of principal per monthly account, with any remainder due on the quarter day.',
    how: [
      'Monthly interest: Abbey/Neighbour 0% (Abbey adds a 10% gift on payoff), Burgess 1.5%, Moneylender 3%.',
      '30 days past the quarter-day deadline, the lender seizes county coin render (gage) until repaid. Early repayment has no penalty.',
    ],
  },
  judgment: {
    title: 'A court judgment',
    what: 'Court-ordered fine deducted automatically from your personal purse on the 1st of each month (leaving 12d minimum).',
  },
  lend: {
    title: 'Who would lend',
    what: 'Available creditors (max 1 active loan per lender type).',
    how: [
      'Abbey: up to 3 months render, 0% interest (+10% payoff gift).',
      'Burgess: up to 2 months render, 1.5%/month (default triggers lawsuit).',
      'Neighbour (opinion ≥ 20): up to 4 months render, 0% interest (default costs −40 opinion).',
    ],
  },
  retinue: {
    title: 'Household knights',
    what: 'Sworn knights and their lances of men-at-arms, paid monthly to defend your seat, patrol roads, and fight in your host.',
    how: [
      'Base knight wage is 2s 6d (30d)/month plus lance men-at-arms wages and 15 person-days of larder food per head.',
      'Manage individual knights in the Military book (X). Only knights in the hall join a muster or garrison (+25 garrison per seasoned lance).',
      'Unpaid knights sulk after 1 month and may desert from month 2, damaging your reputation as a paymaster.',
    ],
  },
  tier_retinue: {
    title: 'Standing retinue',
    what: 'Permanent banner force kept by Dukes, Kings, and Emperors, scalable from 0% to 100% on the Muster Roll.',
    how: [
      'Upkeep is paid monthly per banner; changes take effect on the 1st of next month.',
      'Missed wage months erode fighting strength (70% after 1 month, 35% after 2, 0% after 3) until arrears are cleared.',
    ],
  },
  drill: {
    title: 'Drill',
    what: 'Flat monthly combat training fee covering all household knights and hired companies (0 cost if you keep no knights).',
    how: ['None: free (+0 edge). Some: 10s (120d)/month (+0.5 edge). Hard: £1 10s (360d)/month (+1.0 edge). Applies after next account.'],
  },
  walls: {
    title: 'Walls',
    what: 'Stone fortifications up to level 3 (built under Demesne). Each level adds +15 siege supply days and −5 resting banditry.',
  },
  bill: {
    title: 'The bill',
    what: 'Monthly cost of household knights, standing retinue, and drill on the 1st of next month versus after pending changes take effect.',
  },
  agenda: {
    title: 'First on the agenda',
    what: 'Next fiscal motion queued for council vote (Mondays and Wednesdays at 09:00).',
    how: ['Decreeing it here enacts it immediately at no opinion cost; overruling a lost vote in chamber costs −5 officer opinion.'],
  },
  matter: { title: 'The matter at the board', what: 'Urgent crisis placed before the council by the treasury (such as riot or wage arrears).' },
  asks: {
    title: 'What the officers ask',
    what: 'Monthly recommendations from your Steward and Marshal (ignoring them costs nothing; “Put to the council” queues them).',
  },
  decided: {
    title: 'Decided',
    what: 'Last 24 fiscal decisions across your titles (“failed” means approved but blocked at execution, e.g. insufficient coin).',
  },
};

/** The cards the Military book shares (retinue, drill, patrol, walls, bill):
 *  one card per mechanic, never two copies drifting apart. */
export const ECONOMY_INFO = INFO;

/** Short server tokens -> the steward's words. Anything else is shown as sent. */
const REASON_WORDS: Record<string, string> = {
  short_coin: 'treasury cannot cover the first instalment',
  already_active: 'another work is already under construction here',
  already_built: 'already built',
  no_river: 'requires a river in this county',
  all_tolled: 'every bridge and ferry here already has a toll house',
  no_crossing: 'no bridge or ferry crossing in this county',
  no_town: 'requires a town to hold a market',
  needs_licence: 'requires a royal market licence',
  no_mine: 'no mine site in this county',
  no_fort: 'requires a fort to wall',
  no_site: 'no fort or village here to house stables',
  not_yours: 'that title is not yours',
  no_active: 'no work under construction here',
  unknown_work: 'unknown work',
  no_such_motion: 'motion not found on the council agenda',
  no_officer: 'that council seat is vacant',
  cooldown: 'tallage cooldown is still active',
  unrest: 'county unrest is too high (must be under 40)',
  failed: 'could not be completed',
  asked_this_quarter: 'already requested a licence this quarter',
};

const MOTION_DRILL: Record<string, string> = { none: 'no drill', some: 'some drill', hard: 'hard drill' };

const BAND_WORD: Record<string, string> = { empty: 'Empty', lean: 'Lean', sound: 'Sound', rich: 'Rich' };

/** One thing that wants the lord, and the leaf that answers it. */
interface Alert {
  icon: string;
  text: string;
  tab: Tab;
  bad: boolean;
  section?: string;
}

/** The month's bills, one coloured segment each. */
interface Line {
  label: string;
  d: number;
  tone: number;
  hint: string;
}

const PRIMER_KEY = 'sovereign.economy.primer';

type FixtureHost = Window & { __economyFixture?: (payload: EconomyView) => void };

export class EconomyPanel extends FolioWindow {
  private view: EconomyView | null = null;
  private failed = false;
  private tab: Tab = 'coffers';
  /** Project-loan offers fetched for one work card ("<county>:<key>"), scarcity v2.7. */
  private workLoans = new Map<string, EconomyLoanOffer[]>();
  /** Scarcity v2.6/v2.10: the feast menu, the weddings in hand and the gifts to the church (Household tab). */
  /** A feast tier the player was warned about (a hungry county): the next press confirms it. */
  private feastConfirm = '';
  private sinks: { occasion: string; feast?: FeastOptions; weddings?: WeddingTerm[]; endow?: EndowKind[]; tourney?: TourneyOptions; hunt?: HuntOptions; guests?: GatheringGuestRow[]; gPicked?: Set<string>; gLead?: number; gEarliest?: number; loading?: boolean; stamp?: number } = { occasion: 'feast' };
  private titleIdx = 0;
  private titleDropOpen = false;
  private staged = new Map<string, ProposalOp>();
  private pendingBatches: PendingBatch[] = [];
  private propBanner: { text: string; ok: boolean } | null = null;
  private showPrimer = true;
  private showOlderRolls = false;
  private openBuildings = new Set<string>();
  private missingBooks: StatecraftBookSummary[] = [];
  private walkPeeks = new Map<string, PlayerWalkPeek | null>();
  private walkPending = new Set<string>();

  constructor(parent: HTMLElement) {
    super(parent, { cls: 'economy-panel', prefix: 'ew', label: 'The Economy', kicker: 'The Economy' });
    try {
      this.showPrimer = window.localStorage.getItem(PRIMER_KEY) !== '0';
    } catch {
      /* storage unavailable: the primer stays open */
    }
    // The live smoke's door: feed a captured /api/finance/economy payload
    // and the book draws it without a fetch (no webdriver can reach G).
    (window as FixtureHost).__economyFixture = (payload: EconomyView) => {
      this.show();
      this.seq++;
      this.missingBooks = [];
      this.renderFromPayload(payload);
    };
  }

  toggle(): void {
    if (this.isOpen()) this.close();
    else this.open();
  }

  open(): void {
    if (!this.api) return;
    if (this.show()) this.propBanner = null;
    this.titleDropOpen = false;
    this.walkPeeks.clear();
    this.walkPending.clear();
    const mine = ++this.seq;
    this.paint();
    void this.refresh(mine);
  }

  protected override onClosed(): void {
    this.titleDropOpen = false;
  }

  /** Draw the book from a payload as /api/finance/economy returns it. */
  renderFromPayload(v: EconomyView): void {
    const RANK: Record<string, number> = { Emperor: 4, Empire: 4, King: 3, Kingdom: 3, Duke: 2, Duchy: 2, Count: 1, County: 1 };
    const curId = this.view?.titles[this.titleIdx]?.id;
    const titles = [...(v.titles ?? [])].sort((a, b) => (RANK[b.tier] ?? 0) - (RANK[a.tier] ?? 0));
    this.view = { ...v, titles };
    this.failed = false;
    const found = curId ? titles.findIndex((x) => x.id === curId) : -1;
    this.titleIdx = found >= 0 ? found : (this.titleIdx < titles.length ? this.titleIdx : 0);
    this.paint();
  }

  private async refresh(mine = this.seq): Promise<void> {
    if (!this.api) return;
    void getBooksState(this.api).then((r) => {
      if (mine !== this.seq || !r.ok) return;
      const next = (r.books ?? []).filter((b) => (b.lost || b.where === 'missing') && (b.book_type === 'ledger' || b.book_type === 'muster_roll') && !!b.title_id);
      const keyOf = (xs: StatecraftBookSummary[]): string => xs.map((b) => `${b.title_id}:${b.book_type}`).join('|');
      if (keyOf(next) !== keyOf(this.missingBooks)) {
        this.missingBooks = next;
        if (this.view && this.isOpen()) this.paintOne('left');
      }
    }).catch(() => undefined);
    try {
      const [v, batches] = await Promise.all([
        this.api.economy(),
        fetchPendingProposals(this.api, 'finance').catch((): PendingBatch[] => []),
      ]);
      if (mine !== this.seq) return;
      this.walkPeeks.clear();
      this.walkPending.clear();
      this.pendingBatches = batches;
      this.renderFromPayload(v);
    } catch (err) {
      console.warn('[economy] the rolls unread:', err);
      if (mine !== this.seq) return;
      this.failed = !this.view;
      this.paint();
    }
  }

  private title(): EconomyTitle | null {
    return this.view?.titles[this.titleIdx] ?? null;
  }

  /** Unified Realm Treasury title (always the highest-ranked held title). */
  private realmTitle(v: EconomyView): EconomyTitle | null {
    return v.titles[0] ?? null;
  }

  private ensureWalkPeek(visitId: string | null | undefined): void {
    if (!visitId || visitId.startsWith('xing:') || !this.api || this.walkPeeks.has(visitId) || this.walkPending.has(visitId)) return;
    const mine = this.seq;
    this.walkPending.add(visitId);
    void this.api.playerWalk(visitId)
      .then((peek) => {
        if (mine !== this.seq) return;
        this.walkPeeks.set(visitId, peek);
        if (this.isOpen() && this.tab === 'demesne') this.paintOne('right');
      })
      .catch(() => {
        if (mine !== this.seq) return;
        this.walkPeeks.set(visitId, null);
      })
      .finally(() => {
        this.walkPending.delete(visitId);
      });
  }

  // -------------------------------------------------------------------------
  // Drawing
  // -------------------------------------------------------------------------

  private paint(keepRight = true): void {
    if (!this.isOpen()) return;
    const v = this.view;
    if (!v) {
      const msg = this.failed ? 'The rolls cannot be found just now.' : 'The steward brings the rolls…';
      this.setSub(msg);
      this.paintPage('left', `<div class="lw-wait">${esc(msg)}</div>`, false);
      this.paintPage('right', `<div class="lw-blank">${ico('coffers')}<div>${esc(msg)}</div></div>`, false);
      return;
    }
    const t = this.title();
    const alerts = t ? this.alerts(v, t) : [];
    this.paintSub(v, t, alerts);
    this.paintPage('left', this.leftPage(v, t, alerts));
    this.paintPage('right', this.rightPage(v, t, alerts), keepRight);
  }

  /** Repaint one page only (a fold), keeping the other's typed sums. */
  private paintOne(which: 'left' | 'right'): void {
    const v = this.view;
    if (!v || !this.isOpen()) return;
    const t = this.title();
    const alerts = t ? this.alerts(v, t) : [];
    if (which === 'left') this.paintPage('left', this.leftPage(v, t, alerts));
    else this.paintPage('right', this.rightPage(v, t, alerts));
  }

  private paintSub(v: EconomyView, t: EconomyTitle | null, alerts: Alert[]): void {
    if (!t) {
      this.setSub('You hold no seal; there is no treasury to keep');
      return;
    }
    const bits = [t.name];
    const band = t.policy?.band;
    if (band) bits.push(`the coffers ${BAND_WORD[band]?.toLowerCase() ?? band}`);
    bits.push(alerts.length ? `${alerts.length} thing${alerts.length === 1 ? '' : 's'} want${alerts.length === 1 ? 's' : ''} your eye` : 'the books in hand');
    if (v.geld) bits.push('the king’s geld stands');
    this.setSub(bits.join(' · '));
  }

  private note(key: string): string {
    return this.noteHtml(key);
  }

  protected override infoCard(key: string): InfoCard | null {
    return INFO[key] ?? null;
  }

  /** A term of art with its meaning on hover. */
  private term(word: string, key: keyof typeof TERMS | string): string {
    const def = TERMS[key];
    return def ? `<span class="ew-term" title="${esc(def)}">${esc(word)}</span>` : esc(word);
  }

  // ---- the left page: what you have, where it goes, what wants you ------

  private leftPage(v: EconomyView, t: EconomyTitle | null, alerts: Alert[]): string {
    const top = this.realmTitle(v);
    let html = '';
    if (v.titles.length > 1 && t) {
      html +=
        '<div class="ew-titledrop">' +
        `<button type="button" class="ew-td-btn" data-act="title-drop" aria-expanded="${this.titleDropOpen}" title="Switch county/title lens for Demesne, Stores, Works, and Roads">` +
        `${ico(rankIcon(t.tier))}<span class="ew-td-name">${esc(t.name)}</span>` +
        `<span class="ew-td-bal">${esc(t.tier)} lens</span>` +
        `${ico(this.titleDropOpen ? 'chevron-down' : 'chevron-right', 'ew-td-chev')}</button>` +
        (this.titleDropOpen
          ? '<div class="ew-td-menu" role="listbox" aria-label="Realm & county lens">' +
            v.titles
              .map(
                (x, i) =>
                  `<button type="button" class="ew-td-opt${i === this.titleIdx ? ' on' : ''}" role="option" aria-selected="${i === this.titleIdx}" data-act="title" data-i="${i}">` +
                  `${ico(rankIcon(x.tier))}<span class="ew-td-name">${esc(x.name)}</span><span class="ew-td-bal">${esc(x.tier)}</span></button>`,
              )
              .join('') +
            '</div>'
          : '') +
        '</div>';
    }

    // 1. What you have (ALWAYS unified Realm Treasury across all lenses).
    const band = top?.policy?.band ?? t?.policy?.band ?? null;
    html +=
      '<div class="ew-coins">' +
      '<div class="ew-coin">' +
      `<div class="ew-coin-k">${ico('purse')}<span>Privy purse</span>${this.info('purse')}</div>` +
      `<div class="ew-coin-v">${esc(fmtLSD(v.purse_d))}</div>` +
      '<div class="ew-coin-c">Your own coin</div></div>' +
      (top
        ? `<div class="ew-coin ew-chest${band ? ` band-${band}` : ''}">` +
          `<div class="ew-coin-k">${ico('coffers')}<span>Realm Treasury</span>${this.info('treasury')}</div>` +
          `<div class="ew-coin-v">${esc(fmtLSD(top.treasury_d))}</div>` +
          `<div class="ew-coin-c">${band ? `<span class="ew-band band-${band}" title="${esc(BAND_HINT[band] ?? '')}">${esc(BAND_WORD[band] ?? band)}</span>` : esc(v.titles.length > 1 ? 'One chest for all held lands' : 'The seat’s chest')}</div></div>`
        : '') +
      '</div>';
    if (top?.policy?.band_fact) html += `<p class="ew-bandfact">${esc(sentence(top.policy.band_fact))}</p>`;
    const bf = this.bookFields(v, top);
    if (top && bf.book_reconciled_day && bf.book_reconciled_day > 0) {
      html += `<div class="ew-book-stamp">${ico('scroll')}<span>Steward’s book balance · last reconciled ${esc(dateText(bf.book_reconciled_day))}</span></div>`;
    }
    if (top && (bf.shortfall_known_d ?? 0) > 0) {
      html += `<div class="ew-shortfall-banner">${ico('warn')}<div><b>Treasury shortfall (${esc(fmtLSD(bf.shortfall_known_d!))})</b>${bf.shortfall_note ? `<span>${esc(sentence(bf.shortfall_note))}</span>` : ''}</div></div>`;
    }
    const missingHere = top ? this.missingBooks.filter((b) => b.title_id === top.id || (t && b.title_id === t.id)) : [];
    if (top && missingHere.length) {
      html += `<div class="ew-shortfall-banner">${ico('warn')}<div><b>Missing statecraft ${missingHere.length === 1 ? 'book' : 'books'}</b>` +
        '<span>Your clerks can draft fresh copies from the realm’s rolls.</span>' +
        '<div class="ew-act" style="margin-top:4px">' +
        missingHere.map((b) => {
          const bt = b.book_type === 'muster_roll' ? 'muster_roll' : 'ledger';
          const lbl = bt === 'muster_roll' ? 'Re-draft missing muster roll' : 'Re-draft missing ledger';
          return `<button type="button" class="tp-chip ew-gold" data-act="redraft-book" data-tid="${esc(b.title_id)}" data-bt="${bt}" ${this.busy ? 'disabled' : ''}>${ico('quill')}<span>${esc(lbl)}</span></button>`;
        }).join('') +
        `</div>${this.note('redraft-book')}</div></div>`;
    }

    // 2. Where it goes (unified realm-wide forecast).
    if (top) html += this.monthHtml(v, top);

    // 3. What wants you.
    html += `<section class="lw-sec ew-sec">${this.head('warn', 'Wants your eye', alerts.length ? String(alerts.length) : '', 'alerts')}`;
    if (!alerts.length) {
      html += '<div class="lw-quiet">Nothing. The steward has the books in hand.</div>';
    } else {
      html += '<div class="ew-alerts">';
      for (const a of alerts) {
        const sec = a.section ? ` data-section="${esc(a.section)}"` : '';
        html +=
          `<button type="button" class="ew-alert${a.bad ? ' bad' : ''}" data-act="tab" data-tab="${a.tab}"${sec} title="Open ${esc(tabLabel(a.tab))}">` +
          `${ico(a.icon)}<span>${esc(a.text)}</span>${ico('chevron-right', 'ew-go')}</button>`;
      }
      html += '</div>';
    }
    html += '</section>';

    // 4. How the account works — open the first time, remembered after.
    html +=
      `<button type="button" class="ew-fold" data-act="primer" aria-expanded="${this.showPrimer}">` +
      `${ico(this.showPrimer ? 'chevron-down' : 'chevron-right')}<span>How the steward keeps the account</span></button>`;
    if (this.showPrimer) html += this.primerHtml(v.is_crown);

    // 5. The week's tidings, newest first.
    const tidings = [...(v.tidings ?? [])].reverse();
    html += `<section class="lw-sec ew-sec">${this.head('journal', 'This week', '', 'tidings')}`;
    html += tidings.length
      ? `<ul class="ew-tidings">${tidings.slice(0, 6).map((x) => `<li>${esc(sentence(x))}</li>`).join('')}</ul>`
      : '<div class="lw-quiet">Nothing out of the way this week.</div>';
    return html + '</section>';
  }

  /** Next month: unified realm income, bills, and Realm Treasury balance after. */
  private monthHtml(v: EconomyView, top: EconomyTitle): string {
    const all = v.titles;
    const ins: Line[] = [];
    let anyRender = false;
    let totalRender = 0;
    for (const x of all) {
      const r = renderLine(v, x.id);
      if (r) {
        anyRender = true;
        totalRender += r.amount;
        const cname = x.name.replace(/^County of\s+/i, '');
        ins.push({
          label: all.length > 1 ? `Render of ${cname}${r.harvest ? `, ${r.harvest}` : ''}` : `The render${r.harvest ? `, ${r.harvest}` : ''}`,
          d: r.amount,
          tone: 0,
          hint: `What ${cname} paid into your Realm Treasury at the last account${r.terms ? ` — ${r.terms}` : ''}. ${TERMS.render}`,
        });
      }
    }
    const short = all.reduce((s, x) => s + (x.render_short_d ?? 0), 0);
    const shortDue = all.reduce((s, x) => s + (x.render_due_d ?? 0), 0);
    const sold = all.reduce((s, x) => s + (x.trains?.trade_last_month?.out_d ?? 0), 0);
    if (sold > 0) ins.push({ label: 'Goods sold abroad', d: sold, tone: 1, hint: 'What merchants paid your counties for surplus last month, as their trains loaded.' });
    const allLast = all.flatMap((x) => latestMonth(v, x.id));
    const vassals = allLast.filter((l) => /tribute from/i.test(l.label)).reduce((s, l) => s + Math.max(0, l.amount_d), 0);
    if (vassals > 0) ins.push({ label: 'Tribute from your vassals', d: vassals, tone: 1, hint: 'What your vassals sent up into your Realm Treasury at the last account.' });

    const outs: Line[] = [];
    const tribute = -allLast.filter((l) => /tribute owed/i.test(l.label)).reduce((s, l) => s + Math.min(0, l.amount_d), 0);
    if (tribute > 0) {
      outs.push({ label: 'Tribute to your liege', d: tribute, tone: 4, hint: 'A tenth of county render goes up to your liege at each account.' });
    }
    const loans = all.flatMap((x) => (x.debts?.debts ?? []).filter((d) => d.is_loan));
    const debt = loans.reduce((s, d) => s + (d.next_due_d || 0), 0);
    const retinue = all.reduce((s, x) => s + (x.arms?.bill?.retinue ?? 0), 0);
    const retinueCount = all.reduce((s, x) => s + (x.arms?.retinue ?? 0), 0);
    const drill = all.reduce((s, x) => s + (x.arms?.bill?.drill ?? 0), 0);
    const portions = v.portions?.is_head ? (v.portions.next_total_d ?? 0) : 0;
    const seenWorkCounties = new Set<string>();
    const activeWorkCounties: NonNullable<EconomyTitle['works']>['counties'] = [];
    for (const x of all) {
      for (const c of x.works?.counties ?? []) {
        if (c.active && !seenWorkCounties.has(c.county_id)) {
          seenWorkCounties.add(c.county_id);
          activeWorkCounties.push(c);
        }
      }
    }
    const instalments = activeWorkCounties
      .filter((c) => c.active && c.active.next_on !== 'finish')
      .reduce((s, c) => s + (c.active?.next_d ?? 0), 0);
    const companies = all.reduce((s, x) => s + (x.arms?.company_bill ?? 0), 0);
    const tierRetinue = all.reduce((s, x) => s + (x.arms?.tier_retinue && x.arms.tier_retinue.max_banners > 0 ? (x.arms.tier_retinue.cost_month || 0) : 0), 0);
    const tierRetinueBanners = all.reduce((s, x) => s + (x.arms?.tier_retinue && x.arms.tier_retinue.max_banners > 0 ? (x.arms.tier_retinue.banners || 0) : 0), 0);
    const tierRetinueMax = all.reduce((s, x) => s + (x.arms?.tier_retinue && x.arms.tier_retinue.max_banners > 0 ? x.arms.tier_retinue.max_banners : 0), 0);
    const tierRetinueMissed = all.reduce((m, x) => Math.max(m, x.arms?.tier_retinue && x.arms.tier_retinue.max_banners > 0 ? (x.arms.tier_retinue.missed_months || 0) : 0), 0);
    const lastRest = -allLast
      .filter((l) => l.amount_d < 0 && !/tribute|retinue|sworn|knights['’] wages|drill|loan|debt|gage|compan|portion|instal/i.test(l.label))
      .reduce((s, l) => s + l.amount_d, 0);
    const totalEst = all.reduce((s, x) => s + (x.expenses_est_d || 0), 0);
    const rest = allLast.length ? lastRest
      : Math.max(0, totalEst - debt - retinue - drill - portions - instalments - companies - tierRetinue);
    const gaged = all.flatMap((x) => (x.debts?.debts ?? []).filter((d) => d.gage_active));
    if (gaged.length) {
      const lastGage = -allLast.filter((l) => /gage/i.test(l.label)).reduce((s, l) => s + Math.min(0, l.amount_d), 0);
      const owed = gaged.reduce((s, d) => s + d.owed_d, 0);
      const gage = lastGage || Math.min(Math.max(0, totalRender - tribute), owed);
      if (gage > 0) outs.push({ label: 'To the creditor (the gage)', d: gage, tone: 1, hint: TERMS.gage });
    }
    if (debt) outs.push({ label: 'Debt service', d: debt, tone: 1, hint: 'What the lenders are owed at the account (Debts).' });
    if (retinue) {
      outs.push({
        label: `The knights’ wages (${knightsWord(retinueCount)})`,
        d: retinue,
        tone: 2,
        hint: 'The household knights’ wages, lances and all (Arms).',
      });
    }
    if (tierRetinue) {
      outs.push({
        label: tierRetinueMax
          ? `Standing retinue (${tierRetinueBanners}/${tierRetinueMax} banners${tierRetinueMissed > 0 ? ' · eroded' : ''})`
          : 'Standing retinue',
        d: tierRetinue,
        tone: 2,
        hint: tierRetinueMissed > 0
          ? `Monthly wages of your tier standing retinue (${tierRetinueMissed} month${tierRetinueMissed === 1 ? '' : 's'} unpaid — eroded strength).`
          : 'Monthly wages of your tier standing retinue (Arms / Muster Roll).',
      });
    }
    if (drill) outs.push({ label: 'Drill', d: drill, tone: 3, hint: 'The cost of the drill you set (Arms).' });
    if (companies) outs.push({ label: 'Hired companies', d: companies, tone: 3, hint: 'The wages of the companies you keep (Arms).' });
    if (portions) outs.push({ label: 'Portions to the kin', d: portions, tone: 2, hint: 'What your kin are owed at the next account, as you have set it (Household).' });
    if (instalments) outs.push({ label: 'Instalments on works', d: instalments, tone: 1, hint: 'What the works under way want at the next account (Demesne).' });
    if (rest > 0) {
      outs.splice(tribute > 0 ? 1 : 0, 0, {
        label: 'The household and the rest',
        d: rest,
        tone: 0,
        hint: 'Wages and candles, the table, works, repairs and alms (Household).',
      });
    }

    let html = `<section class="lw-sec ew-sec">${this.head('scroll', 'Next month', '', 'month')}`;
    if (!anyRender && !outs.length) {
      return html + `<div class="lw-quiet">The steward has struck no ${this.term('account', 'account')} yet. That is done on the first of each month.</div></section>`;
    }
    const inD = ins.reduce((s, l) => s + l.d, 0);
    const outD = outs.reduce((s, l) => s + l.d, 0);
    const scale = Math.max(inD, outD, 1);
    const seg = (ls: Line[], kind: 'in' | 'out'): string =>
      ls.map((l) => `<i class="ew-seg ${kind}-${l.tone}" style="width:${pct(l.d, scale)}%" title="${esc(`${l.label}: ${fmtLSD(l.d)}`)}"></i>`).join('');
    html +=
      '<div class="ew-flow">' +
      `<div class="ew-frow"><span class="ew-fl">Comes in</span><span class="ew-fbar">${seg(ins, 'in')}</span><span class="ew-fv pos">${esc(fmtLSD(inD))}</span></div>` +
      `<div class="ew-frow"><span class="ew-fl">Goes out</span><span class="ew-fbar">${outs.length ? seg(outs, 'out') : `<i class="ew-seg out-0" style="width:${pct(outD, scale)}%"></i>`}</span><span class="ew-fv neg">${esc(fmtLSD(outD))}</span></div>` +
      '</div>';
    html += '<ul class="ew-lines">';
    for (const l of ins) html += `<li title="${esc(l.hint)}"><i class="ew-sw in-${l.tone}"></i><span>${esc(l.label)}</span><b class="pos">+${esc(fmtLSD(l.d))}</b></li>`;
    for (const l of outs) html += `<li title="${esc(l.hint)}"><i class="ew-sw out-${l.tone}"></i><span>${esc(l.label)}</span><b class="neg">−${esc(fmtLSD(l.d))}</b></li>`;
    html += '</ul>';
    const after = top.treasury_d + inD - outD;
    const net = inD - outD;
    if (after < 0) {
      html += `<div class="ew-net bad">${ico('warn')}<span>The Realm Treasury falls <b>${esc(fmtLSD(-after))}</b> short. The bills are paid in order; the last go unpaid.</span></div>`;
    } else {
      html +=
        `<div class="ew-net${net < 0 ? ' down' : ''}">${ico('coffers')}<span>Realm Treasury after the account: <b>${esc(fmtLSD(after))}</b>` +
        ` <em class="ew-delta">(${net >= 0 ? '+' : '−'}${esc(fmtLSD(Math.abs(net)))})</em></span></div>`;
    }
    if (short > 0) {
      html += `<div class="ew-fact bad">${ico('warn')}<span>The reeves could not gather <b>${esc(fmtLSD(short))}</b> of the ${esc(fmtLSD(shortDue || short))} due: your commons had not the coin. A county that cannot pay grows restless.</span></div>`;
    }
    const works = activeWorkCounties.filter((c) => c.active && c.active.remaining_d > 0);
    for (const c of works) {
      const ac = c.active!;
      const nxt = ac.next_d ?? 0;
      const when = ac.next_on === 'owed' ? 'now — it is owed' : ac.next_on === 'finish' ? 'when it is finished' : 'at the next account';
      html += `<div class="ew-fine">${ico('minute')}<span>The ${esc(ac.name)} at ${esc(c.name)} wants ${esc(fmtLSD(nxt || ac.remaining_d))} ${esc(when)}${nxt && ac.remaining_d > nxt ? ` (${esc(fmtLSD(ac.remaining_d))} in all still to pay)` : ''}.</span></div>`;
    }
    html += `<div class="ew-fine">${anyRender ? 'Reckoned across all held lands on last month’s render; a poor harvest or a restless county brings in less.' : 'No render has come in yet.'}</div>`;
    return html + '</section>';
  }

  private primerHtml(crown: boolean): string {
    const step = (n: number, icon: string, head: string, body: string): string =>
      `<li class="ew-step"><span class="ew-stepn">${n}</span><div><div class="ew-steph">${ico(icon)}<span>${esc(head)}</span></div><p>${body}</p></div></li>`;
    return (
      '<ol class="ew-primer">' +
      step(1, 'hamlet', 'One Realm Treasury', `On the 1st of each month, every held county’s ${this.term('render', 'render')} (60% coin${crown ? '' : ', minus 10% tribute to your liege'}) and every vassal’s tribute flow into one unified Realm Treasury, while 40% arrives in food.`) +
      step(2, 'scroll', 'Bills paid in priority order', `${esc(cap(PAY_ORDER.join(', ')))}. If coin runs out, remaining bills go unpaid and unpaid wages enter arrears.`) +
      step(3, 'purse', 'Purse vs treasury', 'Your purse is personal coin carried on you; transfer coin while standing at your seat’s treasury chest. Use the title dropdown above to switch county lenses for taxes, works, stores, and roads.') +
      step(4, 'council', 'Orders to your steward', `Stage tax, work, or ${this.term('envelope', 'envelope')} changes and send a proposal to your steward.`) +
      '</ol>'
    );
  }

  // ---- what wants the lord ------------------------------------------------

  private bookFields(v: EconomyView, t: EconomyTitle | null): EconomyBookFields {
    const tb = (t ?? {}) as EconomyBookFields; const vb = v as EconomyView & EconomyBookFields;
    return { book_balance_d: tb.book_balance_d ?? vb.book_balance_d, book_reconciled_day: tb.book_reconciled_day ?? vb.book_reconciled_day,
      shortfall_known_d: tb.shortfall_known_d ?? vb.shortfall_known_d, shortfall_note: tb.shortfall_note ?? vb.shortfall_note };
  }

  private alerts(v: EconomyView, t: EconomyTitle): Alert[] {
    const out: Alert[] = [];
    const top = this.realmTitle(v) ?? t;
    const sf = this.bookFields(v, top).shortfall_known_d ?? 0;
    if (sf > 0) out.push({ icon: 'warn', text: `Treasury chest short by ${fmtLSD(sf)}`, tab: 'coffers', bad: true });
    if (v.geld) out.push({ icon: 'sceptre', text: `The king’s geld: ${v.geld.amount_s} wants answering`, tab: 'coffers', bad: true });
    if (top.arms?.arrears_months || top.arrears_months) {
      const n = top.arrears_months || top.arms?.arrears_months || 0;
      out.push({ icon: 'warn', text: `Wages ${n} month${n === 1 ? '' : 's'} in arrears`, tab: 'household', bad: true });
    }
    const band = top.policy?.band;
    if (band === 'empty') out.push({ icon: 'coffers', text: 'The treasury is empty', tab: 'coffers', bad: true });
    for (const s of t.stores ?? []) {
      if (s.band === 'dearth' || s.band === 'famine') {
        out.push({ icon: 'eat', text: `${s.band === 'famine' ? 'Famine' : 'Dearth'} in ${s.name}`, tab: 'stores', bad: true });
      }
    }
    for (const d of t.debts?.debts ?? []) {
      if (d.pressed) out.push({ icon: 'moot', text: `${d.creditor} presses the debt at the shire`, tab: 'debts', bad: true });
      else if (d.missed_day != null) out.push({ icon: 'quill', text: `A payment to ${d.creditor} was missed`, tab: 'debts', bad: true });
    }
    for (const c of t.works?.counties ?? []) {
      if (c.active?.stalled) out.push({ icon: 'minute', text: `The ${c.active.name} at ${c.name} has stalled`, tab: 'demesne', bad: false });
      const worn = c.built.filter((b) => !b.effect_intact);
      if (worn.length) {
        out.push({
          icon: 'keep',
          text: worn.length === 1 ? `The ${worn[0].name} at ${c.name} is in disrepair` : `${worn.length} works at ${c.name} are in disrepair`,
          tab: 'demesne',
          bad: false,
        });
      }
    }
    if ((t.unrest ?? 0) >= 50) out.push({ icon: 'banner', text: `${cap(unrestWord(t.unrest ?? 0))}`, tab: 'demesne', bad: (t.unrest ?? 0) >= 70 });
    for (const r of t.roads?.counties ?? []) {
      const hurt = r.render_mult != null ? r.render_mult < 0.9 : r.band === 'lawless' || r.band === 'overrun';
      if (hurt || r.trend > 0) {
        out.push({
          icon: 'travel',
          text: r.trend > 0
            ? `Outlaws grow bolder on the roads of ${r.name}`
            : r.render_mult != null
              ? `Outlaws take ${100 - Math.round(r.render_mult * 100)}% of ${r.name}’s render`
              : `The roads of ${r.name} are ${ROAD_WORD[r.band ?? ''] ?? 'unsafe'}`,
          tab: 'roads',
          bad: false,
        });
      }
    }
    for (const o of t.lifeline_offers ?? []) {
      out.push({ icon: 'travel', text: `A foreign cog offers ${countOfGood(o.good, o.units, o.name)} at ${o.county_name} — your steward asks`, tab: 'stores', bad: false });
    }
    if (t.audit?.found_count) {
      out.push({
        icon: 'quill',
        text: `${t.audit.found_count} false entr${t.audit.found_count === 1 ? 'y' : 'ies'} found in the rolls`,
        tab: 'household',
        section: 'audit',
        bad: true,
      });
    }
    const matter = v.matters?.[t.id];
    if (matter) out.push({ icon: 'council', text: `Before the council: ${motionText(matter, namesOf(t))}`, tab: 'council', bad: false });
    return out;
  }

  // ---- the right page: the leaves ----------------------------------------

  private rightPage(v: EconomyView, t: EconomyTitle | null, alerts: Alert[]): string {
    const per = new Map<Tab, number>();
    for (const a of alerts) per.set(a.tab, (per.get(a.tab) ?? 0) + 1);
    let html = '<div class="fo-tabrow ew-tabs" role="tablist">';
    for (const x of TABS) {
      const n = per.get(x.id) ?? 0;
      html +=
        `<button type="button" class="fo-tab ew-tab${x.id === this.tab ? ' active' : ''}" data-act="tab" data-tab="${x.id}" role="tab" aria-selected="${x.id === this.tab}">` +
        `${ico(x.icon)}<span class="ew-tabl">${esc(x.label)}</span>${n ? `<span class="ew-dot" title="${n} wanting your eye">${n}</span>` : ''}</button>`;
    }
    html += '</div>';
    const meta = TABS.find((x) => x.id === this.tab) ?? TABS[0];
    html += `<p class="ew-intro">${esc(meta.intro)}</p>`;

    let leaf: string;
    if (this.tab === 'coffers') leaf = this.coffersLeaf(v);
    else if (!t) leaf = '<div class="lw-quiet">You hold no seal; there is no book to keep.</div>';
    else if (this.tab === 'demesne') leaf = this.demesneLeaf(v, t);
    else if (this.tab === 'stores') leaf = this.barnsBlock() + this.storesLeaf(t);
    else if (this.tab === 'trade') leaf = this.tradeLeaf(t);
    else if (this.tab === 'roads') leaf = this.roadsLeaf(v, t);
    else if (this.tab === 'household') leaf = this.householdLeaf(v, t);
    else if (this.tab === 'debts') leaf = this.debtsLeaf(t);
    else if (this.tab === 'arms') leaf = this.armsLeaf(t);
    else leaf = this.councilLeaf(v, t);
    return html + `<div class="ew-leaf fw-scroll">${this.proposalsTopHtml()}${leaf}</div>${this.proposalBarHtml()}`;
  }

  private stageOp(key: string, op: ProposalOp | null): void {
    if (!op) this.staged.delete(key);
    else this.staged.set(key, op);
    this.propBanner = null;
    this.paint();
  }

  private stagedTag(key: string): string {
    const op = this.staged.get(key);
    return op ? `<div class="ew-pending ew-staged">${ico('quill')}<span>Staged for Steward: ${esc(op.label)}</span></div>` : '';
  }

  private proposalsTopHtml(): string {
    let html = '';
    if (this.propBanner) {
      html += `<div class="ew-prop-banner ${this.propBanner.ok ? 'ok' : 'bad'}">${ico(this.propBanner.ok ? 'voice' : 'warn')}<span>${esc(this.propBanner.text)}</span></div>`;
    }
    for (const b of this.pendingBatches) {
      const sum = b.summary || (b.ops ?? []).map((o) => o.label).join('; ');
      if (b.status === 'pushed_back') {
        html +=
          '<div class="ew-card ew-alarm ew-pushback">' +
          `<div class="ew-ch">${ico('warn')}<span class="ew-cht">${esc(b.officer_name || 'Your Steward')} pushes back</span><span class="ew-tag">${esc(b.officer_role || 'Steward')}</span></div>` +
          (sum ? `<div class="ew-fine">Proposed orders: ${esc(sum)}</div>` : '') +
          `<p class="ew-p ew-quote">“${esc(b.reply)}”</p>` +
          '<div class="ew-act">' +
          `<button type="button" class="tp-chip ew-grave" data-act="batch-overrule" data-batch="${esc(b.batch_id)}" ${this.busy ? 'disabled' : ''}>Overrule — Do as ordered</button>` +
          `<button type="button" class="tp-chip" data-act="batch-withdraw" data-batch="${esc(b.batch_id)}" ${this.busy ? 'disabled' : ''}>Withdraw / Revise</button>` +
          '</div></div>';
      } else if (b.status === 'in_transit') {
        html += `<div class="ew-prop-banner ok">${ico('send')}<span>In transit to ${esc(b.officer_name || 'your Steward')}${sum ? `: ${esc(sum)}` : ''}.</span></div>`;
      }
    }
    return html;
  }

  private proposalBarHtml(): string {
    const n = this.staged.size;
    if (!n) return '';
    const labels = [...this.staged.values()].map((o) => o.label).join(' · ');
    return (
      '<div class="ew-prop-bar">' +
      `<div class="ew-prop-info"><b>${n} pending ${n === 1 ? 'order' : 'orders'} for Steward</b><span>${esc(labels)}</span></div>` +
      '<div class="ew-prop-btns">' +
      `<button type="button" class="tp-chip ew-gold" data-act="prop-send" ${this.busy ? 'disabled' : ''}>Send Proposal</button>` +
      `<button type="button" class="tp-chip" data-act="prop-discard" ${this.busy ? 'disabled' : ''}>Discard</button>` +
      '</div></div>'
    );
  }

  private countyPromptHtml(v: EconomyView): string {
    const counties = v.titles
      .map((x, i) => ({ x, i }))
      .filter(({ x }) => x.tier === 'Count' || x.tier === 'County' || !!x.county_id || (x.works?.counties?.length ?? 0) > 0);
    return (
      '<div class="ew-card"><p class="ew-p">Select a county from the title dropdown above to view its taxes and works.</p>' +
      (counties.length
        ? `<div class="ew-act">${counties.map(({ x, i }) => `<button type="button" class="tp-chip" data-act="title" data-i="${i}">${ico('keep')}<span>${esc(x.name)}</span></button>`).join('')}</div>`
        : '') +
      '</div>'
    );
  }

  /** A choice capsule with the chosen option's consequence written under it. */
  private capsule(
    act: string,
    choices: { id: string; label: string; does: string }[],
    now: string,
    then: string,
    extra: Record<string, string> = {},
    at: 'next' | 'after' = 'after',
  ): string {
    const data = Object.entries(extra)
      .map(([k, val]) => ` data-${k}="${esc(val)}"`)
      .join('');
    const shown = choices.find((c) => c.id === then) ?? choices.find((c) => c.id === now);
    return (
      `<div class="fo-cap ew-cap" role="radiogroup">${choices
        .map(
          (c) =>
            `<button type="button" class="fo-copt${c.id === then ? ' on' : ''}" data-act="${act}" data-v="${esc(c.id)}"${data} role="radio" aria-checked="${c.id === then}" title="${esc(c.does)}" ${this.busy ? 'disabled' : ''}>${esc(c.label)}</button>`,
        )
        .join('')}</div>` +
      (shown ? `<div class="ew-does">${esc(shown.does)}</div>` : '') +
      (then !== now
        ? `<div class="ew-pending">${ico('minute')}<span>${esc(
            at === 'next'
              ? `${cap(labelOf(choices, then))} from the next account.`
              : `${cap(labelOf(choices, now))} still at the next account; ${labelOf(choices, then).toLowerCase()} once it is struck.`,
          )}</span></div>`
        : '')
    );
  }

  /** A sum box with its £sd echo. */
  private sumBox(echoKey: string, cls: string, value: number | '' = '', extra = ''): string {
    return (
      `<span class="ew-sum"><input class="ew-input ${cls}" data-echo="${esc(echoKey)}" type="number" min="0" step="1" inputmode="numeric" placeholder="pence" value="${value}" ${extra}/>` +
      `<span class="ew-echo" data-echo-for="${esc(echoKey)}">${typeof value === 'number' && value > 0 ? `= ${esc(fmtLSD(value))}` : ''}</span></span>`
    );
  }

  // ---- Coffers ----------------------------------------------------------

  private coffersLeaf(v: EconomyView): string {
    let html = '';
    if (v.geld) {
      html +=
        '<section class="ew-card ew-alarm">' +
        `<div class="ew-ch">${ico('sceptre')}<span class="ew-cht">The King’s Geld</span>${this.info('geld')}<b class="neg">${esc(v.geld.amount_s)}</b></div>` +
        '<p class="ew-p">Crown tax demanded on your lands. If unanswered within 30 days, the reeve seizes what the treasury holds.</p>' +
        '<div class="ew-choices">' +
        this.choiceBtn('geld', 'pay', 'Pay it', 'Paid from the treasury (liege opinion −5 if funds fall short).') +
        this.choiceBtn('geld', 'plead', 'Plead poverty', v.geld.pled ? 'Already pleaded.' : 'Stewardship check to halve the tax; failure costs −5 liege opinion.', !!v.geld.pled) +
        this.choiceBtn('geld', 'squeeze', 'Squeeze the hundreds', 'Pay now and recover +25% render next month; county unrest +10.') +
        this.choiceBtn('geld', 'refuse', 'Refuse', 'Pay 0; liege opinion −20.', false, true) +
        '</div>' +
        this.note('geld') +
        '</section>';
    }
    if (v.is_crown && v.titles.length) {
      html +=
        `<div class="ew-row ew-crownrow">${ico('sceptre')}<span>As sovereign, you may levy an annual ${this.term('geld', 'geld')} on every vassal county (+8 unrest each).</span>${this.info('geld-call')}` +
        `<button type="button" class="tp-chip" data-act="geld-call">Call a geld</button></div>${this.note('geld-call')}`;
    }

    const top = this.realmTitle(v);
    if (top) {
      const tr = (top as EconomyTitle & { treasury_room?: TreasuryRoomInfo }).treasury_room;
      const away = !!tr && !tr.player_here;
      const dis = away || this.busy ? 'disabled' : '';
      html += `<section class="ew-card"><div class="ew-ch">${ico('coffers')}<span class="ew-cht">Move coin</span>${this.info('move')}</div>`;
      html +=
        '<div class="ew-valve">' +
        `<div class="ew-vend">${ico('purse')}<span>Your purse</span><b>${esc(fmtLSD(v.purse_d))}</b></div>` +
        '<div class="ew-vmid">' +
        `<span class="ew-sum"><input class="ew-input lg-amt" data-i="0" type="number" min="1" step="1" inputmode="numeric" placeholder="pence" ${dis} /><span class="ew-echo lg-amt-echo" data-i="0"></span></span>` +
        '<div class="ew-quick">' +
        `<button type="button" class="tp-chip ew-q" data-act="quick" data-i="0" data-v="12" ${dis}>1s</button>` +
        `<button type="button" class="tp-chip ew-q" data-act="quick" data-i="0" data-v="60" ${dis}>5s</button>` +
        `<button type="button" class="tp-chip ew-q" data-act="quick" data-i="0" data-v="240" ${dis}>£1</button>` +
        `<button type="button" class="tp-chip ew-q" data-act="quick" data-i="0" data-v="1200" ${dis}>£5</button>` +
        '</div>' +
        '<div class="ew-vbtns">' +
        `<button type="button" class="tp-chip lg-draw" data-act="draw" data-i="0" title="Realm Treasury → your purse" ${dis}>${ico('chevron-left')}<span>Draw</span></button>` +
        `<button type="button" class="tp-chip lg-dep" data-act="deposit" data-i="0" title="Your purse → Realm Treasury" ${dis}><span>Pay in</span>${ico('chevron-right')}</button>` +
        '</div></div>' +
        `<div class="ew-vend">${ico('coffers')}<span>Realm Treasury</span><b>${esc(top.treasury_s)}</b></div>` +
        '</div>' +
        (away && tr
          ? `<div class="ew-fact bad">${ico('keep')}<span>${esc(`Go to ${tr.room_name} at ${tr.fort_name} to move coin between your purse and your Realm Treasury.`)}</span></div>`
          : '<p class="ew-fine">Transfer coin directly while standing at your seat’s chest. Drawing over 25% of the month’s starting treasury lowers Steward opinion by 10.</p>') +
        this.note('move:0') +
        '</section>';
    }

    v.titles.forEach((t, i) => {
      if (v.titles.length > 1 && i !== this.titleIdx) return;
      const hasDirectCounty = !!t.county_id || (t.works?.counties?.length ?? 0) > 0;
      if (!hasDirectCounty && v.titles.length > 1) {
        html += `<section class="ew-sec2"><div class="ew-subh">${ico('scroll')}<span>The tax on the county</span>${this.info('tax')}</div>${this.countyPromptHtml(v)}</section>`;
        return;
      }
      const tnext = (t as EconomyTitle & { tax_next?: string | null }).tax_next ?? null;
      const stagedTax = this.staged.get(`set_tax:${t.id}`)?.args.rate as string | undefined;
      const shownTax = stagedTax || tnext || t.tax_rate;
      html +=
        `<section class="ew-card"><div class="ew-ch">${ico('scroll')}<span class="ew-cht">The tax on the county</span>${this.info('tax')}</div>` +
        `<p class="ew-p">Collection rate for monthly county ${this.term('render', 'render')} (applies on the 1st of next month).</p>` +
        this.capsule('tax', TAX_RATES, tnext || t.tax_rate, shownTax, { i: String(i) }, 'next') +
        this.stagedTag(`set_tax:${t.id}`) +
        (shownTax !== 'harsh'
          ? '<div class="ew-act">' +
            `<button type="button" class="tp-chip" data-act="tax-queue" data-i="${i}" ${this.busy ? 'disabled' : ''}>Put a harsh tax to the council</button>` +
            '<span class="ew-does">Harsh tax requires a council vote before it can take effect.</span></div>'
          : '') +
        this.note(`tax:${i}`) +
        '</section>';
    });

    // Expandable Buildings & Works breakdown per county in the Ledger/Coffers view.
    const bldgCounties: { cid: string; name: string; rows: CountyBuildingRow[] }[] = [];
    const seenBldgCid = new Set<string>();
    const addTitleBldgs = (x: EconomyTitle) => {
      for (const wc of x.works?.counties ?? []) {
        const rows = (wc as typeof wc & { buildings?: CountyBuildingRow[] }).buildings ?? [];
        if (wc.county_id && rows.length && !seenBldgCid.has(wc.county_id)) {
          seenBldgCid.add(wc.county_id);
          bldgCounties.push({ cid: wc.county_id, name: wc.name || x.name.replace(/^County of\s+/i, ''), rows });
        }
      }
      const tb = (x as EconomyTitle & { county_buildings?: CountyBuildingRow[] }).county_buildings ?? [];
      if (x.county_id && tb.length && !seenBldgCid.has(x.county_id)) {
        seenBldgCid.add(x.county_id);
        bldgCounties.push({ cid: x.county_id, name: x.name.replace(/^County of\s+/i, ''), rows: tb });
      }
    };
    const selTitle = v.titles[this.titleIdx];
    if (selTitle) addTitleBldgs(selTitle);
    if (!bldgCounties.length) v.titles.forEach(addTitleBldgs);
    if (bldgCounties.length) {
      html += `<section class="ew-card"><div class="ew-ch">${ico('keep')}<span class="ew-cht">Buildings &amp; Works</span></div>` +
        bldgCounties.map((b) => this.buildingsFoldHtml(b.cid, b.name, b.rows, bldgCounties.length > 1)).join('') +
        '</section>';
    }

    // The rolls: each struck account, the newest open, the older folded.
    const titleNames = v.titles.length > 1 ? new Map(v.titles.map((x) => [x.id, x.name])) : null;
    html += `<section class="ew-sec2">${this.head('journal', 'The rolls', v.accounts.length ? String(v.accounts.length) : '', 'rolls')}`;
    if (!v.accounts.length) {
      html += '<div class="lw-quiet">No rolls yet. The steward strikes the account on the first of each month.</div>';
    } else {
      const shown = this.showOlderRolls ? v.accounts : v.accounts.slice(0, 3);
      for (const a of shown) html += rollHtml(a, titleNames?.get(a.title_id));
      if (v.accounts.length > 3) {
        html +=
          `<button type="button" class="ew-fold ew-fold-sm" data-act="older" aria-expanded="${this.showOlderRolls}">` +
          `${ico(this.showOlderRolls ? 'chevron-down' : 'chevron-right')}<span>${this.showOlderRolls ? 'Fold the older rolls' : `${v.accounts.length - 3} older roll${v.accounts.length - 3 === 1 ? '' : 's'}`}</span></button>`;
      }
    }
    return html + '</section>';
  }

  /** Expandable/collapsible list of all prebuilt & built producing/military buildings in a county. */
  private buildingsFoldHtml(cid: string, countyName: string, rows: CountyBuildingRow[], showCounty = false): string {
    if (!rows.length) return '';
    const open = this.openBuildings.has(cid);
    const label = `${showCounty ? `${countyName} — ` : ''}Buildings & Works (${rows.length})`;
    let html =
      `<button type="button" class="ew-fold ew-fold-sm" data-act="bldg-fold" data-county="${esc(cid)}" aria-expanded="${open}">` +
      `${ico(open ? 'chevron-down' : 'chevron-right')}<span>${esc(label)}</span></button>`;
    if (open) {
      html += '<div class="ew-rolllines">' + rows.map((b) => {
        const lvl = (b.level ?? 1) > 1 ? ` (Lv. ${b.level})` : '';
        return `<div class="ew-rl"><span>${esc(b.name)}${esc(lvl)} <span class="ew-tag">${esc(b.category)}</span> <span class="ew-tag">${esc(b.source)}</span></span><span class="ew-fine">${esc(b.benefit)}</span></div>`;
      }).join('') + '</div>';
    }
    return html;
  }

  /** A choice button with its consequence written beside it. */
  private choiceBtn(act: string, c: string, label: string, does: string, disabled = false, armed = false): string {
    return (
      `<div class="ew-choice"><button type="button" class="tp-chip${armed ? ' ew-grave' : ''}" data-act="${act}" data-c="${c}"${armed ? ' data-armed-act="1"' : ''} ${disabled || this.busy ? 'disabled' : ''}>${esc(label)}</button>` +
      `<span class="ew-does">${esc(does)}</span></div>`
    );
  }

  // ---- Demesne ----------------------------------------------------------

  private demesneLeaf(v: EconomyView, t: EconomyTitle): string {
    const counties = t.works?.counties ?? [];
    const ids = counties.length ? counties.map((c) => c.county_id) : t.county_id ? [t.county_id] : [];
    if (!ids.length) return this.countyPromptHtml(v);
    const render = renderLine(v, t.id);
    // a work's price against the seal's last coin render, per county held (scarcity v2.4)
    const renderD = render && render.amount > 0 ? render.amount / Math.max(1, ids.length) : 0;
    const unrest = t.unrest ?? 0;
    const cnames = new Map<string, string>(counties.map((c) => [c.county_id, c.name] as [string, string]));
    const spyHome = this.spyHomeBlock(v.intel ?? null, cnames);
    const gages = (t.debts?.debts ?? []).filter((d) => d.gage_active);
    return spyHome + ids
      .map((cid) => {
        const c = counties.find((x) => x.county_id === cid);
        const road = t.roads?.counties.find((x) => x.county_id === cid);
        const tall = t.policy?.tallage?.[cid];
        const surv = t.policy?.survey?.[cid];
        const survOk = !surv || surv.available;
        const survWhy = !surv || surv.available
          ? 'Reassess county render on the 1st of next month based on current wealth and earnings.'
          : surv.reason === 'ordered' ? 'Survey already ordered for the next monthly account.'
            : 'Surveyed recently; wait before ordering another.';
        const gage = gages.find((d) => d.gage_county === cid);
        const name = c?.name ?? road?.name ?? cid;
        const produce = c?.produce?.length ? c.produce : (t as EconomyTitle & { produce?: string[] }).produce;

        let html = `<section class="ew-county"><div class="ew-cohead">${ico('hamlet')}<span>${esc(name)}</span></div>`;
        html += '<div class="ew-meters">';
        html += temper(unrest, this.info('unrest'));
        if (road) html += roadMeter(road, this.info('banditry'));
        html += this.graftMeter(v.intel ?? null, cid);
        html += '</div>';
        if (render) html += `<div class="ew-fact">${ico('coffers')}<span>Rendered <b>${esc(fmtLSD(render.amount))}</b> at the last account${render.terms ? ` — ${esc(render.terms)}` : ''}.</span>${this.info('render')}</div>`;
        if (produce?.length) html += `<div class="ew-fact">${ico('satchel')}<span>Produces ${produce.map((p) => `<span class="ew-tag">${esc((COMMODITIES.find((c) => c[0] === p)?.[1] ?? p.replace(/_/g, ' ')).toLowerCase())}</span>`).join(' ')}</span>${this.info('produce')}</div>`;
        if (gage) html += `<div class="ew-fact bad">${ico('warn')}<span>Coin render pledged to ${esc(gage.creditor)} (${this.term('gage', 'gage')}).</span>${this.info('gage')}</div>`;
        const bldgs = (c as typeof c & { buildings?: CountyBuildingRow[] } | undefined)?.buildings
          ?? (cid === t.county_id ? (t as EconomyTitle & { county_buildings?: CountyBuildingRow[] }).county_buildings : undefined)
          ?? [];
        if (bldgs.length) html += this.buildingsFoldHtml(cid, name, bldgs);

        if (tall) {
          html +=
            '<div class="ew-act">' +
            `<button type="button" class="tp-chip${this.staged.has(`tallage:${cid}`) ? ' active' : ''}" data-act="tallage" data-county="${esc(cid)}" ${tall.available && !this.busy ? '' : 'disabled'}>Levy a tallage</button>` +
            `<button type="button" class="tp-chip${this.staged.has(`survey:${cid}`) ? ' active' : ''}" data-act="survey" data-county="${esc(cid)}" ${survOk && !this.busy ? '' : 'disabled'} title="${esc(survWhy)}">${surv?.ordered ? 'Survey ordered' : 'Order a survey'}</button>` +
            `<span class="ew-does">${
              tall.available
                ? `${this.term('Tallage', 'tallage')}: collect 1 month’s coin render now (+15 unrest for 91 days).`
                : esc(cap(tall.reason === 'cooldown' ? `cooldown: ${tall.days_left} days left` : words(tall.reason)))
            }</span>${this.info('tallage')}</div>${this.stagedTag(`tallage:${cid}`)}${this.stagedTag(`survey:${cid}`)}${this.note(`tallage:${cid}`)}`;
        }

        // The work in hand.
        const a = c?.active;
        if (a) {
          const av = a as typeof a & ActiveWorkVisit;
          const visitId = av.visit_id ?? (av.place_id && !av.place_id.startsWith('xing:') ? av.place_id : null);
          const placeName = av.place_name || name;
          this.ensureWalkPeek(visitId);
          const visitBtn = workSiteBtnHtml(visitId, placeName, av.slot_index, visitId ? this.walkPeeks.get(visitId) : undefined, this.busy);
          html +=
            `<div class="ew-card ew-work-live"><div class="ew-ch">${ico('minute')}<span class="ew-cht">Building: the ${esc(a.name)}</span>${this.info('work-live')}<span class="ew-chr">${a.weeks_done} of ${a.weeks} weeks</span></div>` +
            (workArt(a.key) ? `<div class="ew-wart live" aria-hidden="true">${workArt(a.key)}</div>` : '') +
            progress(a.weeks_done, a.weeks) +
            (av.where_text ? `<div class="ew-fine">${ico('travel')}<span>Site: ${esc(cap(av.where_text))}.</span></div>` : '') +
            workDoesHtml(a, a.key, 'ew-p') +
            `<div class="ew-kv"><span>Paid</span><b>${esc(fmtLSD(a.paid_d))}</b><span>Still to pay</span><b>${esc(fmtLSD(a.remaining_d))}</b></div>` +
            (a.next_d
              ? `<div class="ew-fine">${ico('coffers')}<span>Next: <b>${esc(fmtLSD(a.next_d))}</b> ${a.next_on === 'owed' ? 'owed now' : a.next_on === 'finish' ? 'on final week' : 'on 1st of next month'}${a.months && a.months > 1 ? ` — ${a.inst_n ?? 0} of ${a.months} instalments paid` : ''}.</span></div>`
              : '') +
            (a.corvee ? `<div class="ew-fine">${ico('hand')}<span>Uses village ${this.term('labour', 'corvee')}: food render −25% during construction.</span></div>` : '') +
            (a.stalled ? `<div class="ew-fact bad">${ico('warn')}<span>Stalled: ${a.stalled} missed instalment${a.stalled > 1 ? 's' : ''}${a.due_d ? ` (${esc(fmtLSD(a.due_d))} owed)` : ''}. Abandoned after 3 missed months.</span></div>` : '') +
            '<div class="ew-act">' +
            visitBtn +
            `<button type="button" class="tp-chip ew-grave${this.staged.has(`work_abandon:${cid}`) ? ' active' : ''}" data-act="work-abandon" data-armed-act="1" data-county="${esc(cid)}" ${this.busy ? 'disabled' : ''}>Abandon it</button>` +
            '<span class="ew-does">Forfeits all coin and progress invested so far.</span></div>' +
            this.stagedTag(`work_abandon:${cid}`) +
            this.note(`abandon:${cid}`) +
            '</div>';
        }

        // What stands.
        const built = c?.built ?? [];
        if (built.length) {
          html += `<div class="ew-subh">${ico('keep')}<span>Built</span>${this.info('built')}</div><div class="ew-built">`;
          for (const b of built) {
            html +=
              `<div class="ew-brow${b.effect_intact ? '' : ' worn'}">` +
              (workArt(b.key) ? `<span class="ew-bart" aria-hidden="true">${workArt(b.key)}</span>` : '') +
              `<span class="ew-bname">The ${esc(b.name)}</span>` +
              `<span class="ew-cond">${progress(b.condition, 100, true)}<em>${b.condition}%</em></span>` +
              // a worn work still says so first; what it does (at full repair) follows (bugs/triaged/20261120-120256-...)
              (b.effect_intact && !b.benefits?.length ? `<span class="ew-bnote">${esc(WORK_DOES[b.key] ?? 'In good repair.')}</span>` : '') +
              (b.effect_intact ? '' : `<span class="ew-bnote">${b.condition <= 0 ? 'Ruined — gives nothing. Set Repairs to Full (Household).' : 'In disrepair — gives half its worth. Set Repairs higher (Household).'}</span>`) +
              (b.benefits?.length ? workDoesHtml(b, b.key, 'ew-bnote', !b.effect_intact) : '') +
              '</div>';
          }
          html += '</div>';
        }

        // What may be begun (hide the active work; while builders are busy, say so once above the list).
        const startable = Object.entries(c?.startable ?? {}).filter(
          ([key, s]) => key !== a?.key && s.reason !== 'already_built' && s.reason !== 'unknown_work',
        );
        if (startable.length) {
          html += `<div class="ew-subh">${ico('quill')}<span>${a ? 'Works to begin when the builders are free' : 'Works you might begin'}</span>${this.info('works')}</div>`;
          if (a) html += `<p class="ew-fine">None can begin until work on the ${esc(a.name)} is done.</p>`;
          html += '<div class="ew-works">';
          for (const [key, s] of startable) {
            const why = s.ok || (s.reason === 'already_active' && !!a) ? '' : cap(words(s.reason ?? ''));
            html +=
              `<div class="ew-work${s.ok ? '' : ' off'}${workArt(key) ? ' has-art' : ''}">` +
              (workArt(key) ? `<div class="ew-wart" aria-hidden="true">${workArt(key)}</div>` : '') +
              `<div class="ew-wh"><span class="ew-wn">The ${esc(s.name)}</span></div>` +
              workDoesHtml(s, key, 'ew-wd') +
              (s.where_text ? `<p class="ew-wd"><em>It would stand ${esc(s.where_text)}.</em></p>` : '') +
              '<div class="ew-wcost">' +
              `<span title="${esc(s.months && s.months > 1 ? `Paid in ${s.months} instalments as it rises` : 'Paid in full to begin')}">${ico('coffers')}${esc(fmtLSD(s.cost_d))}</span>` +
              (renderD > 0 ? `<span class="ew-months" title="Against this county’s last coin render">≈ ${esc(monthsWord(s.cost_d / renderD))} of its render</span>` : '') +
              `<span>${ico('minute')}${s.weeks} weeks</span>` +
              (s.corvee ? `<span title="${esc(TERMS.corvee)}">${ico('hand')}labour</span>` : '') +
              '</div>' +
              (why ? `<div class="ew-why">${esc(why)}</div>` : '') +
              '<div class="ew-wbtns">' +
              `<button type="button" class="tp-chip ew-gold${this.staged.get(`work_start:${cid}`)?.args.key === key ? ' active' : ''}" data-act="work-start" data-county="${esc(cid)}" data-key="${esc(key)}" ${s.ok && !this.busy ? '' : 'disabled'} title="${esc(s.months && s.months > 1 ? `Pay ${fmtLSD(s.half_d)} upfront, then monthly instalments` : `Pay ${fmtLSD(s.half_d)} upfront (full cost)`)}">Begin (${esc(fmtLSD(s.half_d))} now)</button>` +
              `<button type="button" class="tp-chip" data-act="work-queue" data-county="${esc(cid)}" data-key="${esc(key)}" ${(s.ok || s.reason === 'short_coin') && !this.busy ? '' : 'disabled'} title="Add to the council’s agenda">Put to the council</button>` +
              (s.reason === 'needs_licence' ? `<button type="button" class="tp-chip" data-act="licence" data-county="${esc(cid)}">Ask the king’s licence</button>` : '') +
              ((s.ok || s.reason === 'short_coin') && s.cost_d >= 2000
                ? `<button type="button" class="tp-chip" data-act="work-borrow" data-county="${esc(cid)}" data-key="${esc(key)}" ${this.busy ? 'disabled' : ''} title="Check lender offers for this project">Borrow for it</button>`
                : '') +
              '</div>' +
              (this.staged.get(`work_start:${cid}`)?.args.key === key ? this.stagedTag(`work_start:${cid}`) : '') +
              this.workLoanRows(cid, key) +
              this.note(`work:${cid}:${key}`) +
              (s.reason === 'needs_licence' ? this.note(`licence:${cid}`) : '') +
              '</div>';
          }
          html += '</div>';
        }
        return html + '</section>';
      })
      .join('');
  }

  // ---- Roads ------------------------------------------------------------

  private roadsLeaf(v: EconomyView, t: EconomyTitle): string {
    let html = '';
    const roads = t.roads?.counties ?? [];
    if (roads.length) {
      html += '<div class="ew-roads">';
      for (const r of roads) {
        const kept = r.render_mult != null ? Math.round(r.render_mult * 100) : null;
        html +=
          '<div class="ew-road">' +
          `<div class="ew-cohead">${ico('travel')}<span>${esc(r.name)}</span><span class="ew-trend ${r.trend > 0 ? 'up' : r.trend < 0 ? 'down' : ''}">${esc(trendWord(r.trend))}</span></div>` +
          roadMeter(r, this.info('banditry'), true) +
          '<div class="ew-stats">' +
          stat('swords', r.patrol, 'on patrol') +
          stat('keep', r.walls, 'walls') +
          stat('warn', r.robbed_month, 'robbed this month') +
          (kept != null ? stat('coffers', `${kept}%`, 'of the render kept') : '') +
          '</div></div>';
      }
      html += '</div>';
    }
    const a = t.arms;
    html +=
      `<div class="ew-fact">${ico('swords')}<span>Knights out of the hall: <b>${a?.patrol ?? 0}</b> on patrol, <b>${a?.escort ?? 0}</b> to guard trade trains.</span>${this.info('patrol')}` +
      '<button type="button" class="ew-link" data-act="knights">Post them on the Knights leaf</button></div>';
    const tolls = v.accounts
      .filter((x) => x.title_id === t.id)
      .flatMap((x) => x.lines)
      .filter((l) => l.label === 'toll')
      .reduce((s, l) => s + l.amount_d, 0);
    const tr = t.trains;
    html += `<div class="ew-fact">${ico('coffers')}<span>Tolls in the recent rolls <b>${esc(fmtLSD(tolls))}</b></span>${this.info('tolls')}</div>`;
    const ask = goalsOf(t).find((g) => g.officer === 'marshal') ?? (t.arms?.marshal_ask ? { ...t.arms.marshal_ask, officer: 'marshal' } : null);
    if (ask) html += this.goalRow(t, ask);

    html += `<section class="ew-sec2">${this.head('satchel', 'Merchant trains', `${tr?.live.length ?? 0} of ${tr?.max_trains ?? 0}`, 'trains')}`;
    html += '<p class="ew-p">Trains carry goods between markets and pay dues where they arrive. Outlaws may rob them; a guard halves the chance. Sponsor one at a market’s counter, or through the Warden.</p>';
    const live = tr?.live ?? [];
    if (!live.length) html += '<div class="lw-quiet">No train is on your roads.</div>';
    for (const j of live) {
      const legs = Math.max(1, j.legs);
      html +=
        `<div class="ew-card ew-train${j.mine ? ' mine' : ''}">` +
        `<div class="ew-ch">${ico('satchel')}<span class="ew-cht">${esc(j.good_name)} × ${j.lots} lot${j.lots === 1 ? '' : 's'}</span>${j.mine ? '<span class="ew-tag">yours</span>' : ''}<b>${esc(fmtLSD(j.value_d))}</b></div>` +
        `<div class="ew-route"><span>${esc(j.origin_name ?? j.origin_county)}</span><span class="ew-legs">${Array.from({ length: legs }, (_, k) => `<i class="${k < j.leg ? 'on' : ''}"></i>`).join('')}</span><span>${esc(j.dest_name ?? j.dest_county)}</span></div>` +
        `<div class="ew-fine">${ico(j.escort ? 'swords' : 'warn')}<span>${j.escort ? `${j.escort} riding guard` : 'Unguarded'} · leg ${j.leg} of ${j.legs}</span></div>` +
        (j.mine
          ? '<div class="ew-act">' +
            `<span class="ew-sum"><input class="ew-input eco-escort" data-trip="${esc(j.trip_id)}" type="number" min="0" max="12" value="${j.escort}" /></span>` +
            `<button type="button" class="tp-chip" data-act="train-escort" data-trip="${esc(j.trip_id)}">Set the guard</button>` +
            '<span class="ew-does">Knights set to guard trains ride with it, with their lances; they still draw their wage.</span></div>' +
            this.note(`escort:${j.trip_id}`)
          : '') +
        '</div>';
    }
    const logList = (head: string, icon: string, xs: { line: string }[] | undefined): string =>
      `<div class="ew-subh">${ico(icon)}<span>${esc(head)}</span></div>` +
      (xs?.length ? `<ul class="ew-tidings">${xs.map((x) => `<li>${esc(sentence(x.line))}</li>`).join('')}</ul>` : '<div class="lw-quiet">None.</div>');
    html += logList('Robbed this month', 'warn', tr?.robbed_month) + logList('Come in this month', 'arrive', tr?.arrived_month);
    return html + '</section>';
  }

  // ---- Stores (the reeve's tally) ------------------------------------------

  /** The lord's barns (2026-10-26): what each holds against what his household keeps back, the standing
   *  order for the surplus, and a sale by hand. The barns are his; the county's store is the folk's. */
  private barnsBlock(): string {
    const b = this.view?.barns;
    if (!b || !b.barns.length) return '';
    const months = (pd: number, heads: number) => {
      const m = heads > 0 ? pd / (heads * 15) : 0;    // a head eats 15 person-days of board a month (finance_model.EAT_DAYS_PER_HEAD_M)
      return m >= 1 ? `${Math.round(m)} month${Math.round(m) === 1 ? '' : 's'}` : 'less than a month';
    };
    let html = `<section class="ew-sec2">${this.head('house', 'Your barns', `${b.barns.length}`, '')}`;
    html += '<p class="ew-p">Food render and mill multure fill your barns to feed the household; surplus above your reserve can be sold at the county market.</p>';
    const bt = b.title_id || this.title()?.id || '';
    const stBarn = (this.staged.get(`policy:${bt}:barn_sales`)?.args.changes as Record<string, string> | undefined)?.barn_sales;
    const barnBase = String(b.barn_sales_next ?? b.barn_sales ?? 'keep');
    html += this.capsule('pol', BARN_CHOICES, String(b.barn_sales || 'keep'), stBarn || barnBase, { pol: 'barn_sales' }) +
      this.stagedTag(`policy:${bt}:barn_sales`) + this.note('pol:barn_sales');
    if (b.stores_focus) html += `<div class="ew-fine">${ico('minute')}<span>First care is on stores: double reserve is held back.</span></div>`;
    html += '<p class="ew-p">Seed corn (sown in November and April): counties that ate their seed grain can borrow surplus from your barn.</p>';
    const stSeed = (this.staged.get(`policy:${bt}:seed_loans`)?.args.changes as Record<string, string> | undefined)?.seed_loans;
    const seedBase = String(b.seed_loans_next ?? b.seed_loans ?? 'customary');
    html += this.capsule('pol', SEED_CHOICES, String(b.seed_loans || 'customary'), stSeed || seedBase, { pol: 'seed_loans' }) +
      this.stagedTag(`policy:${bt}:seed_loans`) + this.note('pol:seed_loans');
    for (const r of b.barns) {
      const goods = Object.entries(r.goods).filter(([, n]) => n >= 0.5).sort((a, z) => a[0].localeCompare(z[0]));
      html += `<div class="ew-card ew-barn"><div class="ew-ch">${ico('house')}<span class="ew-cht">${esc(r.name)}</span><span class="ew-chr">${esc(r.county_name)}</span></div>`;
      if (!goods.length) {
        html += '<div class="lw-quiet">The barn stands empty.</div></div>';
        continue;
      }
      html += '<div class="ew-rolllines">' + goods.map(([g, n]) => {
        const price = r.sell_price[g];
        return `<div class="ew-rl"><span class="ew-good">${goodIco(g)}${esc(cap(COMMODITIES.find((c) => c[0] === g)?.[1] ?? words(g)))}</span><span class="ew-units">${esc(countOf(g, n))}</span>${price ? `<b class="ew-price">${esc(fmtLSD(price))} <i>a ${esc(unitOf(g, 1))}</i></b>` : ''}</div>`;
      }).join('') + '</div>';
      html += `<div class="ew-fine">${ico('eat')}<span>Feeds ${r.heads} people. Reserve: ~${esc(months(r.reserve_pd, r.heads))}; surplus: ~${esc(months(r.surplus_pd, r.heads))}.</span></div>`;
      html += `<div class="ew-fine">${ico('purse')}<span>${esc(r.county_name)} market buyers can spend up to <b>${esc(fmtLSD(r.folk_can_pay_d))}</b> this month.</span></div>`;
      const opts = goods.map(([g]) => `<option value="${esc(g)}">${esc(cap(COMMODITIES.find((c) => c[0] === g)?.[1] ?? words(g)))}</option>`).join('');
      const stSell = [...this.staged.keys()].filter((k) => k.startsWith(`barn_sell:${r.fort_id}:`)).map((k) => this.stagedTag(k)).join('');
      html += '<div class="ew-act">' +
        `<select class="ew-select eco-barn-good" data-fort="${esc(r.fort_id)}" aria-label="What to sell">${opts}</select>` +
        `<input type="number" min="1" class="ew-input eco-barn-units" data-fort="${esc(r.fort_id)}" placeholder="how many" aria-label="How many">` +
        `<button type="button" class="tp-chip" data-act="barn-sell" data-fort="${esc(r.fort_id)}" ${this.busy ? 'disabled' : ''} title="Sell at the county market price up to local demand.">Sell now</button>` +
        '</div>' + stSell + this.note(`barn:${r.fort_id}`) + '</div>';
    }
    return html + '</section>';
  }

  private storesLeaf(t: EconomyTitle): string {
    const stores = t.stores ?? [];
    if (!stores.length) return this.lifelineBlock(t) + '<div class="lw-quiet">No tally has been kept yet. It is struck each week.</div>';
    let html = this.lifelineBlock(t);
    for (const s of stores) {
      const fb = FOOD_BAND[s.band] ?? FOOD_BAND.enough;
      const left = Math.max(0, Math.round(s.weeks_left));
      const toHarvest = Math.max(1, Math.round(s.weeks_to_harvest));
      // The gauge: weeks of food against weeks to harvest (full = it lasts the year out).
      const fill = Math.max(0, Math.min(100, Math.round((left / toHarvest) * 100)));
      html += `<section class="ew-county ew-stores"><div class="ew-cohead">${ico('hamlet')}<span>${esc(s.name)}</span>` +
        `<span class="ew-band${fb.bad ? ' bad' : ''}">${esc(fb.word)}</span></div>`;
      html += `<div class="ew-gauge" title="Weeks of food in store against weeks to harvest"><div class="ew-gauge-fill${fb.bad ? ' bad' : ''}" style="width:${fill}%"></div></div>`;
      html += `<div class="ew-fact${fb.bad ? ' bad' : ''}">${ico('eat')}<span>Food for about <b>${left}</b> week${left === 1 ? '' : 's'}; the harvest is <b>${toHarvest}</b> week${toHarvest === 1 ? '' : 's'} off. ${esc(fb.does)}</span></div>`;
      // Economy round 2: the season and the steward, where the player can see them.
      const garden = s.gardens_pct ?? 0;
      if (garden > 0) html += `<div class="ew-fine">${ico('hamlet')}<span>Gardens and the hedgerows feed the folk about <b>${garden}%</b> of their want this month; the store need feed only the rest.</span></div>`;
      const rotCut = s.rot_cut_pct ?? 0;
      if (rotCut > 0) html += `<div class="ew-fine">${ico('satchel')}<span>Your steward keeps the store dry and turned: about <b>${rotCut}%</b> less spoils than under no one's care.</span></div>`;
      html += this.wantsBlock(s);
      html += this.folkBlock(s);

      const stock = [...(s.stock ?? [])].filter((g) => g.units >= 0.5).sort((a, b) => a.name.localeCompare(b.name));
      if (stock.length) {
        html += `<div class="ew-subh">${ico('satchel')}<span>In store, and the price at market</span></div><div class="ew-rolllines">`;
        for (const g of stock) {
          const arrow = g.trend > 0 ? '▲' : g.trend < 0 ? '▼' : '';
          html += `<div class="ew-rl"><span class="ew-good">${goodIco(g.good)}${esc(cap(g.name))}</span><span class="ew-units">${esc(countOf(g.good, g.units))}${arrow ? ` <i class="ew-trend ${g.trend > 0 ? 'up' : 'down'}">${arrow}</i>` : ''}</span><b class="ew-price">${esc(fmtLSD(g.price_d))} <i>a ${esc(unitOf(g.good, 1))}</i></b></div>`;
        }
        html += '</div>';
      }

      const inds = s.industries ?? [];
      if (inds.length) {
        html += `<div class="ew-subh">${ico('hand')}<span>The works</span></div><div class="ew-rolllines">`;
        for (const w of inds) {
          const where = w.settlement ? ` at ${esc(w.settlement)}` : '';
          let state = w.manned ? (w.idle_days ? `${w.idle_days} idle day${w.idle_days === 1 ? '' : 's'} this week` : 'at work') : 'no master — it stands cold';
          if (w.lacks?.length) state = `short of ${w.lacks.map((k) => (COMMODITIES.find((c) => c[0] === k)?.[1] ?? k).toLowerCase()).join(' and ')}`;
          const bad = !w.manned || (w.lacks?.length ?? 0) > 0;
          html += `<div class="ew-rl${bad ? ' bad' : ''}"><span>${esc(cap(UNTAPPED_NAME[w.kind] ?? words(w.kind)))}${where}${w.level > 1 ? ` (${w.level})` : ''}</span><span>${esc(state)}</span></div>`;
        }
        html += '</div>';
      }
      html += this.untappedBlock(s);
      html += '</section>';
    }
    return html;
  }

  /** Scarcity v2.11: the chain's graft in one county, as the steward reports it. */
  private graftMeter(intel: CouncilIntel | null, cid: string): string {
    if (!intel) return '';
    const row = intel.corruption.find((r) => r.county_id === cid);
    if (!row) return '';
    if (!row.band) {
      const said = row.rumour === 'rife' ? 'the folk say the reeves steal openly' : row.rumour === 'suspect' ? 'the folk suspect the reeves' : 'no steward keeps the books';
      return `<div class="ew-meter ew-temper"><div class="ew-mh"><span>The reeves</span>${this.info('graft')}<b>Unknown</b></div><div class="ew-mw">${esc(cap(said))}</div></div>`;
    }
    const at = Math.max(0, GRAFT_BANDS.indexOf(row.band));
    let word = row.vague ? 'the accounts seem thin, and no reason can be given' : GRAFT_WORD[row.band] ?? row.band;
    if (row.trend != null && !row.vague) word += row.trend > 0 ? '; worse of late' : row.trend < 0 ? '; better of late' : '';
    // "Worst" needs two counties to be worst of (bug inbox 10-29).
    if (row.worst && intel.corruption.length > 1) word += ' — the worst of your lands';
    return steps('The reeves', GRAFT_BANDS, at, word, at >= 2 ? 'bad' : at === 1 ? 'warn' : 'ok', this.info('graft'));
  }

  /** Scarcity v2.11: what the spymaster finds at home. */
  private spyHomeBlock(intel: CouncilIntel | null, names: Map<string, string>): string {
    const sp = intel?.spymaster;
    if (!sp) return '';
    const bits: string[] = [];
    if (sp.worst) {
      // With one county there is no "worst" (bug inbox 10-29: "this isn't too
      // helpful if there's only one county"): say what the collecting hands
      // keep back there instead of ranking it.
      const where = names.get(sp.worst.county_id) ?? 'your county';
      const take = `${TAKE_WORD[sp.worst.take_band] ?? sp.worst.take_band}${sp.worst.take_about_d ? ` — about ${fmtLSD(sp.worst.take_about_d)} a month` : ''}`;
      bits.push((intel?.corruption?.length ?? 0) > 1
        ? `the hands that gather your render steal most in ${where}, taking ${take}`
        : `the hands that gather your render in ${where} keep some back, taking ${take}`);
    }
    if (sp.culprit) bits.push(`${sp.culprit.name || 'your steward'} is named as the one who profits; an audit now would go hard`);
    for (const c of sp.claims) bits.push(`${c.name || 'someone'} holds a claim on your lands`);
    if (!bits.length) bits.push(sp.at_home ? 'nothing is found amiss at home' : 'the spymaster is abroad, and hears little of home');
    return `<div class="ew-fact">${ico('pry')}<span>Your spymaster: ${esc(bits.join('; '))}.</span>${this.info('spyhome')}</div>`;
  }

  /** Scarcity v2.12: the steward asks before a foreign cargo is bought. */
  private lifelineBlock(t: EconomyTitle): string {
    const offers = t.lifeline_offers ?? [];
    if (!offers.length) return '';
    let html = `<div class="ew-subh">${ico('travel')}<span>The steward asks</span>${this.info('lifeline')}</div>`;
    for (const o of offers) {
      const short = o.afford_units < o.units;
      html += `<div class="ew-card ew-offer"><div class="ew-ch">${ico('travel')}<span class="ew-cht">A foreign cog at ${esc(o.county_name)}</span><span class="ew-chr">${o.days_left > 0 ? `${o.days_left} day${o.days_left === 1 ? '' : 's'} to answer` : 'today'}</span></div>` +
        `<p class="ew-p">She carries ${esc(countOfGood(o.good, o.units, o.name))} — a thing the whole land lacks — at ${esc(fmtLSD(o.unit_d))} a ${esc(unitOf(o.good, 1))}, ${esc(fmtLSD(o.total_d))} in all. The coin goes over the sea.${short ? ` The treasury could take only ${esc(countOf(o.good, o.afford_units))} (${esc(fmtLSD(o.pay_d))}).` : ''}</p>` +
        '<div class="ew-act">' +
        `<button type="button" class="tp-chip ew-gold" data-act="lifeline-accept" data-id="${esc(o.id)}" ${this.busy || o.afford_units <= 0 ? 'disabled' : ''}>Buy ${short ? o.afford_units : 'it'}</button>` +
        `<button type="button" class="tp-chip" data-act="lifeline-refuse" data-id="${esc(o.id)}" ${this.busy ? 'disabled' : ''}>Let her sail on</button>` +
        '</div>' + this.note(`lifeline:${o.id}`) + '</div>';
    }
    return html;
  }

  /** Scarcity v2.7: the lenders' terms for one work, under its card once asked for. */
  private workLoanRows(cid: string, key: string): string {
    const offers = this.workLoans.get(`${cid}:${key}`);
    if (!offers) return '';
    const live = offers.filter((o) => !o.refuses && !o.work_error && o.ceiling_d > 0);
    if (!live.length) {
      const why = offers.find((o) => o.work_error)?.work_error;
      return `<div class="ew-fine">${ico('warn')}<span>No one will lend for it${why ? ` (${esc(words(why))})` : ''}.</span></div>`;
    }
    let html = '<div class="ew-loanrows">';
    for (const o of live) {
      const svc = o.monthly_service_d ? `${fmtLSD(o.monthly_service_d)} a month` : '';
      const term = o.instalments ? `${o.instalments} instalments` : o.term_days ? `${Math.round(o.term_days / 30)} months` : '';
      html +=
        '<div class="ew-loanrow">' +
        `<span class="ew-ln">${esc(o.lender_name || o.name)}</span>` +
        `<span class="ew-lt">up to <b>${esc(fmtLSD(o.ceiling_d))}</b>${svc ? ` · ${esc(svc)}` : ''}${term ? ` · ${esc(term)}` : ''}${o.rate ? ` · ${(o.rate * 100).toFixed(1)}% a month` : ''}</span>` +
        `<button type="button" class="tp-chip ew-gold" data-act="work-loan-take" data-county="${esc(cid)}" data-key="${esc(key)}" data-kind="${esc(o.kind)}" data-sum="${o.ceiling_d}" ${this.busy ? 'disabled' : ''} title="Borrow it for this work; it is repaid month by month whether or not the work is finished">Borrow ${esc(fmtLSD(o.ceiling_d))}</button>` +
        '</div>';
    }
    return html + '<div class="ew-fine">The debt stands even if the work is abandoned.</div></div>';
  }

  /** Scarcity v2.5: what the county's folk need, enjoy and crave, and whether they have it. */
  private wantsBlock(s: EconomyStores): string {
    const w = s.wants;
    if (!w) return '';
    const mark = (met: boolean) => `<i class="ew-want-mark ${met ? 'met' : 'unmet'}">${met ? '✓' : '✗'}</i>`;
    const chips = (items: { good?: string; name: string; met: boolean }[]) =>
      items.map((it) => `<span class="ew-want${it.met ? ' met' : ''}">${mark(it.met)}${goodIco(it.good)}${esc(cap(it.name))}</span>`).join('');
    let html = `<div class="ew-subh">${ico('hamlet')}<span>What the folk want</span>${this.info('wants')}</div><div class="ew-wants">`;
    html += `<div class="ew-wrow"><span class="ew-wtier">Needs</span><span class="ew-wlist">${chips(w.needs.items)}</span>` +
      `<span class="ew-wsay${w.needs.met >= 3 ? '' : ' bad'}">${w.needs.met >= 3 ? 'well enough supplied' : w.needs.met >= 2 ? 'they make do' : 'they go without, and grumble'}</span></div>`;
    html += `<div class="ew-wrow"><span class="ew-wtier">Comforts</span><span class="ew-wlist">${chips(w.comforts.items)}</span>` +
      `<span class="ew-wsay">${w.comforts.met ? 'a little ease: they are quieter, and their families grow' : 'none to spare'}</span></div>`;
    if (w.luxuries.length) {
      const lux = w.luxuries.map((it) => {
        const how = it.met ? 'they have it' : it.site === 'built' ? 'your own works make it, not yet enough' : it.site === 'potential' ? 'the land could make it — the works list shows how' : 'only trade brings it';
        return `<span class="ew-want lux${it.met ? ' met' : ''}" title="${esc(how)}">${mark(it.met)}${goodIco(it.good)}${esc(cap(it.name))}</span>`;
      }).join('');
      html += `<div class="ew-wrow"><span class="ew-wtier">Craves</span><span class="ew-wlist">${lux}</span>` +
        `<span class="ew-wsay">${w.luxuries_met ? 'the town is content' : 'the town longs for it; its price here is high'}</span></div>`;
    }
    // 2026-10-26 (user): contentment raises what the county's craftsmen earn, not the lord's take
    // v2.19: contentment raises what the county's workshops turn out (econ_step: `wage_pct` now means output)
    const outPct = w.wage_pct ?? w.render_pct;
    if (outPct) html += `<div class="ew-fine">${ico('coffers')}<span>A content county works the harder: its workshops turn out <b>${outPct > 0 ? '+' : ''}${outPct}%</b> this month, and its folk have the more to sell.</span></div>`;
    return html + '</div>';
  }

  /** Scarcity v2.15 B / v2.19: the county's common folk - what they hold, what their workshops made,
   *  whether they could buy their bread. Fixed narration; the numbers are the folk_view's. */
  private folkBlock(s: EconomyStores): string {
    const f = s.folk;
    if (!f) return '';
    let html = `<div class="ew-subh">${ico('purse')}<span>The common folk</span></div>`;
    html += `<div class="ew-fact">${ico('coffers')}<span>Their purse holds <b>${esc(fmtLSD(f.folk_d))}</b>; the holy house holds <b>${esc(fmtLSD(f.church_d))}</b>.</span></div>`;
    if (!f.month) {
      return html + '<div class="ew-fine">' + ico('minute') + '<span>Their month is reckoned in the first week of the next; none has been reckoned yet.</span></div>';
    }
    // v2.19: the market is the folk's - their workshops' wares are theirs to sell, the town buys its bread of
    // the villages, and the lord takes his dues on what they buy
    const made = Number(f.va_d ?? f.month_va_d ?? 0);
    const wares = made
      ? `their workshops made <b>${esc(fmtLSD(made))}</b> of wares, theirs to sell at market`
      : 'their workshops made nothing to sell: the county works no trade';
    const bread = f.food_bill_d
      ? `; the town bought <b>${esc(fmtLSD(f.food_bill_d))}</b> of bread and ale of the villages`
      : '';
    html += `<div class="ew-fact">${ico('eat')}<span>Last month ${wares}${bread}.</span></div>`;
    if (f.short) {
      html += `<div class="ew-fact bad">${ico('warn')}<span>They could not pay <b>${esc(fmtLSD(f.short_d))}</b> of what was asked of them. They are poor, and it shows in their temper.</span></div>`;
    } else if (f.comforts_d) {
      html += `<div class="ew-fine">${ico('hamlet')}<span>Your market took <b>${esc(fmtLSD(f.comforts_d))}</b> in dues on what they bought there.</span></div>`;
    }
    return html;
  }

  /** Scarcity v2.4: what the land could carry that nobody has built. */
  private untappedBlock(s: EconomyStores): string {
    const pot = s.potential ?? [];
    const harb = s.harbour === 'potential';
    if (!pot.length && !harb) return '';
    const name = (k: string) => {
      const ore = s.potential_ore?.[k];
      if (k === 'mine') return ore ? `a ${ore === 'gemstone' ? 'gem' : ore} mine` : 'a mine';
      return `a ${UNTAPPED_NAME[k] ?? k.replace(/_/g, ' ')}`;
    };
    const items = pot.map((k) => `<span class="ew-tag">${esc(name(k))}</span>`);
    if (harb) items.push(`<span class="ew-tag">a harbour</span>`);
    return `<div class="ew-subh">${ico('quill')}<span>Untapped</span>${this.info('untapped')}</div>` +
      `<div class="ew-fact">${ico('hand')}<span>The land here could carry ${items.join(' ')} — none is built. The Demesne tab’s works list raises them.</span></div>`;
  }

  // ---- Trade (commodities W2-3: the lord's wains and cog) ---------------

  /** One wain or cog: whose it is, where it stands, its last run. */
  private vehicleRow(w: VehicleView, sea: boolean, sellable: boolean): string {
    const good = (k?: string) => (k ? (COMMODITIES.find((c) => c[0] === k)?.[1] ?? k).toLowerCase() : '');
    const who = sea ? (w.master_name ? `Master ${w.master_name}` : 'No master yet') : (w.carter_name ? `${w.carter_name}’s wain` : 'A wain');
    let state: string;
    let bad = false;
    if (w.state === 'out') state = `${sea ? 'at sea' : 'on the road'}${w.good ? ` with ${good(w.good)}` : ''}${w.where ? `, near ${w.where}` : ''}`;
    else if (w.state === 'returning') state = sea ? 'sailing home' : 'coming home empty';
    else if (w.state === 'idle_no_carter') { state = sea ? 'no master — the steward is finding one' : 'no carter — the steward is finding one'; bad = true; }
    else state = sea ? 'at the quay' : 'at home';
    let html = `<div class="ew-rl${bad ? ' bad' : ''}"><span>${esc(who)}</span><span>${esc(state)}</span><b>${esc(fmtLSD(Number(w.earned_d ?? 0)))}</b></div>`;
    const last = w.last;
    if (last && last.good) {
      const robbed = /rob|lost|wreck|pirat/i.test(String(last.outcome ?? ''));
      const net = Number(last.net_d ?? 0);
      const route = last.from && last.to ? ` from ${last.from} to ${last.to}` : '';
      const tail = robbed ? ` — ${sea ? 'lost at sea or to pirates' : 'taken by outlaws on the road'}` : net ? ` — ${net >= 0 ? 'cleared' : 'lost'} ${fmtLSD(Math.abs(net))}` : '';
      html += `<div class="ew-does${robbed ? ' bad' : ''}">Last: ${esc(countOfGood(last.good, Number(last.units ?? 0), good(last.good)))}${esc(route)}${esc(tail)}${w.runs ? `; ${w.runs} run${w.runs === 1 ? '' : 's'} in all` : ''}.</div>`;
    }
    if (sea) {
      const can = !!w.sellable;
      html += `<div class="ew-act"><button type="button" class="tp-chip${this.staged.has(`cog_sell:${w.id}`) ? ' active' : ''}" data-act="cog-sell" data-cog="${esc(w.id)}" ${!can || this.busy ? 'disabled' : ''} title="${can ? `Port merchants offer ${fmtLSD(Number(w.sale_d ?? 0))}.` : 'Must be idle at its quay to sell.'}">Sell this cog</button>${this.stagedTag(`cog_sell:${w.id}`)}${this.note(`cog:${w.id}`)}</div>`;
    } else if (sellable) {
      const away = w.state === 'out' || w.state === 'returning';
      html += `<div class="ew-act"><button type="button" class="tp-chip${this.staged.has(`cart_sell:${w.id}`) ? ' active' : ''}" data-act="cart-sell" data-cart="${esc(w.id)}" ${away || this.busy ? 'disabled' : ''} title="${away ? 'Must be home to sell.' : 'Refunds 50% of purchase price.'}">Sell this wain</button>${this.stagedTag(`cart_sell:${w.id}`)}${this.note(`cart:${w.id}`)}</div>`;
    }
    return html;
  }

  private tradeLeaf(t: EconomyTitle): string {
    const cv = t.carts ?? null;
    const wains = cv?.carts ?? [];
    let html = '<p class="ew-p">Each wain carries 2 lots. Your steward dispatches them by priority: food to hungry counties (or your barn), inputs your workshops lack, your chosen trade good, then the most profitable route.</p>';
    html += `<section class="ew-sec2">${this.head('haggle', 'Your wains', wains.length ? `${wains.length}` : '', '')}`;
    if (wains.length) {
      html += '<div class="ew-rolllines">';
      for (const w of wains) html += this.vehicleRow(w, false, true);
      html += '</div>';
    } else {
      html += '<div class="lw-quiet">No wains owned. Goods move only when private merchants haul them.</div>';
    }
    if (cv) {
      const cap = Number(cv.cap ?? 0);
      const full = cap > 0 && wains.length >= cap;
      html +=
        '<div class="ew-act">' +
        `<button type="button" class="tp-chip ew-gold${this.staged.has(`cart_buy:${t.id}`) ? ' active' : ''}" data-act="cart-buy" ${full || this.busy ? 'disabled' : ''}>Buy a wain — ${esc(fmtLSD(Number(cv.cost_d ?? 0)))}</button>` +
        `<span class="ew-does">${full ? `Limit reached (${cap} max).` : `Oxen and carter; ${esc(fmtLSD(Number(cv.upkeep_d ?? 0)))}/week upkeep${cap ? ` (limit ${cap})` : ''}.`}</span>` +
        '</div>' + this.stagedTag(`cart_buy:${t.id}`) + this.note('cart-buy');
    }
    html += '</section>';

    html += this.tradeMonthBlock(t);
    const cogs = t.cogs?.cogs ?? [];
    html += `<section class="ew-sec2">${this.head('travel', 'Your cog', '', '')}`;
    if (cogs.length) {
      html += '<div class="ew-rolllines">';
      for (const c of cogs) html += this.vehicleRow(c, true, false);
      html += '</div>';
    } else {
      html += '<div class="lw-quiet">You have no cog. One is built at a port: start the cog work in a coastal county (Demesne). It wants timber, iron and sailcloth.</div>';
    }
    return html + '</section>';
  }

  /** Trade pays its way (10-25): what the county bought at market and sold abroad, in lots and
   *  coin, this month so far and last month. */
  private tradeMonthBlock(t: EconomyTitle): string {
    const tr = t.trains;
    if (!tr || (!tr.imports_month && !tr.trade_last_month)) return '';
    const lotsTxt = (lots: number) => {
      const r = Math.round(lots * 10) / 10;
      return r ? ` <i class="ew-dim">${r} lot${r === 1 ? '' : 's'}</i>` : '';
    };
    const row = (label: string, lots: number, d: number, paid: boolean) =>
      `<div class="ew-rl"><span>${esc(label)}${lotsTxt(lots)}</span><b class="${paid ? 'neg' : ''}">${esc(fmtLSD(d))}</b></div>`;
    const last = tr.trade_last_month;
    let html = `<section class="ew-sec2">${this.head('coffers', 'The market', '', '')}`;
    html += '<p class="ew-p">Merchants buy what your county has to spare and pay your coffers as their trains load; your coffers pay for what comes in, keeping your dues out of the price. A poor chest buys less.</p>';
    const outNow = tr.exports_month?.pence ?? 0;
    const inNow = tr.imports_month?.pence ?? 0;
    html += '<div class="ew-subh"><span>This month so far</span></div>';
    html += outNow || inNow
      ? '<div class="ew-rolllines">' +
        row('Goods sold abroad', tr.exports_month?.lots ?? 0, outNow, false) +
        row('Goods bought at market', tr.imports_month?.lots ?? 0, inNow, true) + '</div>'
      : '<div class="lw-quiet">No merchant has bought from your county or sold to it yet this month.</div>';
    if (last && (last.in_d || last.out_d)) {
      html += '<div class="ew-subh"><span>Last month</span></div><div class="ew-rolllines">' +
        row('Goods sold abroad', last.out_lots, last.out_d, false) +
        row('Goods bought at market', last.in_lots, last.in_d, true) + '</div>';
    }
    return html + '</section>';
  }

  // ---- Household --------------------------------------------------------

  private householdLeaf(v: EconomyView, t: EconomyTitle): string {
    const pol = t.policy;
    const cur = pol?.policy;
    const next = pol?.policy_next ?? null;
    let html = '';
    if (!cur) {
      html += '<div class="lw-quiet">No household envelopes exist for this title.</div>';
    } else {
      html += `<p class="ew-p">Each ${this.term('envelope', 'envelope')} sets a standing monthly budget rule. Stage changes and send a proposal to your steward.</p>`;
      for (const e of ENVELOPES) {
        const now = String(cur[e.key]);
        const base = next && next[e.key] != null && e.choices.some((c) => c.id === String(next[e.key])) ? String(next[e.key]) : now;
        const stVal = (this.staged.get(`policy:${t.id}:${e.key}`)?.args.changes as Record<string, string> | undefined)?.[e.key];
        html +=
          '<div class="ew-env">' +
          `<div class="ew-envh">${ico(e.icon)}<span class="ew-envn">${esc(e.label)}</span>${this.info(`env:${e.key}`)}<span class="ew-envw">${esc(e.what)}</span></div>` +
          this.capsule('pol', e.choices, now, stVal || base, { pol: e.key }) +
          this.stagedTag(`policy:${t.id}:${e.key}`) +
          this.note(`pol:${e.key}`) +
          '</div>';
      }
      const tgNow = String(cur.trade_good ?? '');
      const tgBase = next && next.trade_good != null ? String(next.trade_good) : tgNow;
      const stTg = (this.staged.get(`policy:${t.id}:trade_good`)?.args.changes as Record<string, string> | undefined)?.trade_good;
      const tgThen = stTg !== undefined ? stTg : tgBase;
      const tgName = (k: string) => COMMODITIES.find((c) => c[0] === k)?.[1] ?? k;
      html +=
        '<div class="ew-env">' +
        `<div class="ew-envh">${ico('satchel')}<span class="ew-envn">The trade worked</span><span class="ew-envw">${tgThen ? esc(tgName(tgThen)) : 'the steward’s own judgement'}${tgThen !== tgNow ? ' from next account' : ''}</span></div>` +
        '<div class="ew-act">' +
        `<select class="ew-select eco-tradegood" aria-label="The good the steward deals in"><option value="">The steward’s own judgement</option>${COMMODITIES.map(
          ([k, n]) => `<option value="${k}"${k === tgThen ? ' selected' : ''}>${esc(n)}</option>`,
        ).join('')}</select>` +
        '<button type="button" class="tp-chip" data-act="trade-good">Set the trade</button></div>' +
        '<div class="ew-does">When First care is set to The trade, your steward imports this good when scarce or exports it when abundant (blank = biggest local shortage).</div>' +
        this.stagedTag(`policy:${t.id}:trade_good`) +
        this.note('pol:trade_good') +
        '</div>';
    }

    const wages = latestMonth(v, t.id).filter((l) => /wages|candles/i.test(l.label));
    html += `<section class="ew-sec2">${this.head('purse', 'Wages and board, at the last account', '', 'wages')}`;
    html += wages.length
      ? `<div class="ew-rolllines">${wages.map((l) => `<div class="ew-rl"><span>${esc(cap(l.label))}</span><b class="neg">${esc(fmtLSD(Math.abs(l.amount_d)))}</b></div>`).join('')}</div>`
      : '<div class="lw-quiet">No monthly account settled yet.</div>';
    html += this.wagesPaidBlock(v);
    if (t.arms) html += `<div class="ew-fact">${ico('swords')}<span>Each household knight draws <b>${esc(fmtLSD(t.arms.wage_each))}</b>/month plus lance men-at-arms wages.</span></div>`;
    html += `<div class="ew-fact">${ico('eat')}<span>${t.larder ? `Larder: ${esc(t.larder)}.` : 'No larder at this seat.'}</span></div>`;
    html += '</section>';

    html += this.kinSection(v);
    html += this.castlesSection(v);

    // The audit.
    const aud = t.audit;
    html += `<section class="ew-sec2" data-section="audit">${this.head('quill', 'The audit', '', 'audit')}`;
    html += '<p class="ew-p">A 7-day audit inspects the rolls for any render skimmed by a dishonest steward over the past 180 days.</p>';
    const last = aud?.last_audit;
    if (last) {
      html += `<div class="ew-fact${last.clean ? '' : ' bad'}">${ico(last.clean ? 'lozenge' : 'warn')}<span>Last gone over ${esc(dateText(last.day))}: ${
        last.clean ? 'the rolls were found in order' : `${esc(fmtLSD(last.total_pence))} unaccounted for`
      }.</span></div>`;
    }
    if (aud && aud.found_count) {
      // What he KNOWS, by any road (finance_audit.view counts known
      // embezzlement deeds) - said so when no audit has been made, or the
      // line reads as an audit's finding (bug inbox 10-29).
      const byWord = aud.last_audit ? '' : ' — by word only; no audit has been made';
      html += `<div class="ew-fact bad">${ico('warn')}<span>You know of ${aud.found_count} false entr${aud.found_count === 1 ? 'y' : 'ies'}, ${esc(fmtLSD(aud.found_total_pence))} in all${byWord}.</span></div>`;
    }
    const auditors = aud?.auditors ?? [];
    const chancellor = aud?.chancellor_cid ?? '';
    if (aud?.audit_pending) {
      html += `<div class="ew-fact">${ico('minute')}<span>The rolls are being gone over${aud.audit_due_day != null ? `; done by ${esc(dateText(aud.audit_due_day))}` : ''}.</span></div>`;
    } else if (chancellor || auditors.length) {
      html +=
        '<div class="ew-act">' +
        (chancellor
          ? `<span class="ew-does">by ${esc(aud?.chancellor_name ?? 'the chancellor')}</span>`
          : `<select class="ew-select eco-auditor" aria-label="Who goes over the rolls">${sortByLabel(auditors, (a) => a.name)
              .map((a) => `<option value="${esc(a.cid)}">${esc(a.name)}${a.office ? ` (${esc(a.office)})` : ''}</option>`)
              .join('')}</select>`) +
        `<button type="button" class="tp-chip" data-act="audit" ${this.busy ? 'disabled' : ''}>Audit the accounts</button></div>`;
    } else {
      html += '<div class="ew-act"><button type="button" class="tp-chip" disabled>Audit the accounts</button><span class="ew-does">Ask your chancellor in person — the book does not know who would go over the rolls.</span></div>';
    }
    return html + this.note('audit') + '</section>' + this.sinksSection();
  }

  /** Scarcity v2.15 P4: the kin of the house - where each lives, what his station expects, what the
   *  lord gives him (binding at the next account), and how he takes it; a gift moves at once. */
  private kinSection(v: EconomyView): string {
    const p = v.portions;
    if (!p) return '';
    let html = `<section class="ew-sec2">${this.head('hamlet', 'Kin of the house', p.is_head && p.total_d ? p.total_s : '', '')}`;
    if (p.is_head) {
      html += '<p class="ew-p">Landless kin draw a monthly allowance from you based on their rank (applies on the 1st of next month; direct gifts transfer immediately).</p>';
      const drawing = p.kin.filter((k) => !k.reason);
      const none = p.kin.filter((k) => k.reason);
      if (!drawing.length) html += '<div class="lw-quiet">No kin currently draw a portion from you.</div>';
      for (const k of drawing) html += this.kinCard(k);
      if (drawing.length > 1) {
        const stAll = this.staged.get('portion_set:*')?.args.level as string | undefined;
        const allBase = String(p.house_setting_next ?? p.house_setting ?? 'customary');
        html += '<div class="ew-env"><div class="ew-envh">' + ico('hand') + '<span class="ew-envn">All of them at once</span></div>' +
          this.capsule('portion', PORTION_CHOICES, String(p.house_setting ?? 'customary'),
            stAll || allBase, { cid: '*' }, 'next') +
          this.stagedTag('portion_set:*') +
          this.note('portion:*') + '</div>';
      }
      if (p.next_total_d !== p.total_d) {
        html += `<div class="ew-fact">${ico('minute')}<span>From the next account the portions come to <b>${esc(p.next_total_s)}</b> a month.</span></div>`;
      }
      if (none.length) {
        html += `<div class="ew-subh">${ico('quill')}<span>Who draws nothing from you</span></div><div class="ew-rolllines">`;
        for (const k of none) html += `<div class="ew-rl"><span>${esc(k.name)} <i class="ew-dim">${esc(k.relation)}</i></span><span class="ew-dim">${esc(k.reason)}</span></div>`;
        html += '</div>';
      }
    }
    for (const r of p.received ?? []) {
      html += `<div class="ew-fact">${ico('purse')}<span>${esc(r.from)}, ${esc(r.relation)}, sent you <b>${esc(fmtLSD(r.paid_d))}</b> last month; your station expects ${esc(fmtLSD(r.expected_d))}.</span></div>`;
    }
    return html + '</section>';
  }

  /** Scarcity v2.17: the castles beyond the seat - who keeps each for the lord, its garrison and
   *  servants, its guests; the lord names the castellan (the steward's pick stands until he does). */
  private castlesSection(v: EconomyView): string {
    const list = v.castles?.castles ?? [];
    if (!list.length) return '';
    const KIND: Record<string, string> = { kin: 'of your blood', knight: 'your knight', officer: 'your officer', player: '' };
    const tally = (q: Record<string, number>, p: Record<string, number>) => {
      const want = Object.values(q).reduce((a, b) => a + b, 0);
      const have = Object.keys(q).reduce((a, k) => a + Math.min(p[k] ?? 0, q[k]), 0);
      return { want, have };
    };
    let html = `<section class="ew-sec2">${this.head('keep', 'Your other castles', `${list.length}`, '')}`;
    html += '<p class="ew-p">Castles outside your primary seat are run by a castellan with a paid garrison and staff (your steward picks one until you assign someone).</p>';
    for (const c of list) {
      const g = tally(c.garrison.quota, c.garrison.present);
      const s = tally(c.servants.quota, c.servants.present);
      const k = c.castellan;
      html += `<div class="ew-card ew-castle"><div class="ew-ch">${ico('keep')}<span class="ew-cht">${esc(c.fort)}</span><span class="ew-chr">${esc(c.county)}</span></div>`;
      html += k
        ? `<div class="ew-fact">${ico('hand')}<span>Kept by <b>${esc(k.name)}</b>${KIND[k.kind] ? `, ${esc(KIND[k.kind])}` : ''}${k.chosen_by === 'you' ? '' : ' — steward’s pick'}. Wage: ${esc(fmtLSD(c.wage_d))}/month.</span></div>`
        : c.candidates.length
          ? `<div class="ew-fact">${ico('minute')}<span>No castellan assigned yet; your steward will name one on the 1st of next month unless you choose below.</span></div>`
          : `<div class="ew-fact bad">${ico('warn')}<span>No eligible castellan available.</span></div>`;
      html += `<div class="ew-fine">${ico('swords')}<span>Garrison ${g.have}/${g.want} · servants ${s.have}/${s.want} · ${c.heads} fed at board.</span></div>`;
      if (c.guests.length) {
        html += `<div class="ew-fine">${ico('hamlet')}<span>Guests lodging here: ${esc(c.guests.map((x) => x.name).join(', '))}.</span></div>`;
      }
      if (c.candidates.length) {
        const stCid = this.staged.get(`castellan:${c.fort_id}`)?.args.cid as string | undefined;
        const selCid = stCid !== undefined ? stCid : (k?.cid ?? '');
        const opts = sortByLabel(c.candidates, (x) => x.name)
          .map((x) => `<option value="${esc(x.cid)}"${selCid === x.cid ? ' selected' : ''}>${esc(x.name)} (${esc(x.relation || KIND[x.kind] || x.kind)}${x.age ? `, ${x.age}` : ''})</option>`)
          .join('');
        html += '<div class="ew-act">' +
          `<select class="ew-select eco-castellan" data-fort="${esc(c.fort_id)}" aria-label="Who keeps ${esc(c.fort)}">${opts}</select>` +
          `<button type="button" class="tp-chip" data-act="castellan" data-fort="${esc(c.fort_id)}" ${this.busy ? 'disabled' : ''}>Name castellan</button>` +
          (k && k.chosen_by === 'you'
            ? `<button type="button" class="tp-chip" data-act="castellan-steward" data-fort="${esc(c.fort_id)}" ${this.busy ? 'disabled' : ''}>Leave it to the steward</button>`
            : '') +
          '</div>';
      }
      html += this.stagedTag(`castellan:${c.fort_id}`) + this.note(`castle:${c.fort_id}`) + '</div>';
    }
    return html + '</section>';
  }

  private kinCard(k: PortionKin): string {
    const mood = KIN_MOOD[(k.gift_d && k.mood_next) ? k.mood_next : k.mood] ?? KIN_MOOD.content;
    const now = k.setting == null ? 'customary' : String(k.setting);
    const base = k.next_setting == null ? now : String(k.next_setting);
    const stLevel = this.staged.get(`portion_set:${k.cid}`)?.args.level as string | undefined;
    const paid = k.paid_d || k.owed_d
      ? `Last month: <b>${esc(k.paid_s)}</b>${k.wage_d ? ` (+${esc(fmtLSD(k.wage_d))} office wage)` : ''}.`
      : 'Nothing paid yet.';
    return (
      `<div class="ew-card ew-kin"><div class="ew-ch">${ico('hamlet')}<span class="ew-cht">${esc(k.name)}</span>` +
      `<span class="ew-chr"><span class="ew-mood ${mood.cls}">${esc(mood.word)}</span></span></div>` +
      `<div class="ew-fine">${ico('travel')}<span>${esc(cap(k.relation))}, ${esc(k.where)}. Expects <b>${esc(k.expected_s)}</b>/month. ${paid}</span></div>` +
      (k.gift_d ? `<div class="ew-fine">${ico('purse')}<span>Gift this month: <b>${esc(k.gift_s ?? fmtLSD(k.gift_d))}</b>.</span></div>` : '') +
      (k.concerns?.goal ? `<div class="ew-fine">${ico('coffers')}<span>${esc(k.concerns.goal.line)}.</span></div>` : '') +
      (k.concerns?.unmet?.length ? `<div class="ew-fine">${ico('warn')}<span>Lacking: ${esc(k.concerns.unmet.join('; ').toLowerCase())}.</span></div>` : '') +
      this.capsule('portion', PORTION_CHOICES, now, stLevel || base, { cid: k.cid }, 'next') +
      this.stagedTag(`portion_set:${k.cid}`) +
      '<div class="ew-act">' +
      this.sumBox(`gift:${k.cid}`, 'eco-amt') +
      `<button type="button" class="tp-chip" data-act="portion-gift" data-cid="${esc(k.cid)}" data-src="purse" ${this.busy ? 'disabled' : ''}>Give from your purse</button>` +
      `<button type="button" class="tp-chip" data-act="portion-gift" data-cid="${esc(k.cid)}" data-src="chest" ${this.busy ? 'disabled' : ''}>from the chest</button>` +
      '</div>' + this.note(`portion:${k.cid}`) + '</div>'
    );
  }

  /** Scarcity v2.15 P3: who the wages reached at the last account, who is owed back wages, and
   *  what the servants sent home to their villages (wages_pay.view). */
  private wagesPaidBlock(v: EconomyView): string {
    const w = v.wages;
    if (!w || !w.month) return '';
    const KIND: Record<string, string> = { council: 'of your council', herald: 'your herald', knight: 'your knight', envoy: 'your envoy', attendant: 'attends you', staff: '' };
    let html = '';
    const paid = [...(w.paid ?? [])].sort((a, b) => b.paid_d - a.paid_d || a.name.localeCompare(b.name));
    if (paid.length) {
      html += `<div class="ew-subh">${ico('hand')}<span>Who was paid</span></div><div class="ew-rolllines">`;
      for (const p of paid) {
        const who = [p.role ? cap(p.role) : '', KIND[p.kind] ?? ''].filter(Boolean).join(', ');
        const home = p.sent_home_d && p.home ? ` · sent ${esc(fmtLSD(p.sent_home_d))} home to ${esc(p.home)}` : '';
        const owed = p.owed_d ? ` · <span class="neg">owed ${esc(fmtLSD(p.owed_d))}</span>` : '';
        html += `<div class="ew-rl"><span>${esc(p.name)}${who ? ` <i class="ew-dim">${esc(who)}</i>` : ''}${home}${owed}</span><b>${esc(fmtLSD(p.paid_d))}</b></div>`;
      }
      html += '</div>';
    }
    if (w.to_common_folk_d) {
      html += `<div class="ew-fact">${ico('hamlet')}<span>The rest of the household, <b>${esc(fmtLSD(w.to_common_folk_d))}</b>, went to servants of the town and village: it is spent at your market.</span></div>`;
    }
    if (w.arrears_total_d) {
      const n = (w.arrears ?? []).length;
      html += `<div class="ew-fact bad">${ico('warn')}<span>You owe <b>${esc(w.arrears_total_s || fmtLSD(w.arrears_total_d))}</b> in back wages to ${n} of your people. Each month unpaid sours them; back wages are paid first when the chest allows.</span></div>`;
    }
    if (w.sent_home_total_d) {
      const places = (w.sent_home ?? []).filter((r) => r.county).map((r) => `${r.county} (${r.amount_s || fmtLSD(r.amount_d)})`);
      html += `<div class="ew-fine">${ico('travel')}<span>Your servants sent <b>${esc(fmtLSD(w.sent_home_total_d))}</b> home to their families${places.length ? `: ${esc(places.join(', '))}` : ''}.</span></div>`;
    }
    return html;
  }

  // ---- Debts ------------------------------------------------------------

  private debtsLeaf(t: EconomyTitle): string {
    const d = t.debts;
    if (!d) return '<div class="lw-quiet">The steward keeps no roll of debts for this seal.</div>';
    let html =
      `<div class="ew-owed${d.total_owed_d > 0 ? '' : ' clear'}">${ico('quill')}<span>Owed, all told</span>${this.info('owed')}<b>${esc(fmtLSD(d.total_owed_d))}</b></div>`;
    if (!d.debts.length) html += '<div class="lw-quiet">You owe no one.</div>';
    for (const x of d.debts) {
      const marks = [
        x.gage_active ? `the coin render of ${esc(x.gage_name || 'the county')} is in the creditor’s hand` : '',
        x.missed_day != null ? 'a payment missed' : '',
        x.pressed ? 'pressed before the shire' : '',
      ].filter(Boolean);
      html += `<div class="ew-card ew-debt${marks.length ? ' bad' : ''}">`;
      html += `<div class="ew-ch">${ico(x.is_loan ? 'quill' : 'moot')}<span class="ew-cht">${esc(x.creditor)}</span><b class="neg">${esc(fmtLSD(x.owed_d))}</b></div>`;
      if (x.is_loan) {
        const paid = Math.max(0, x.principal_d - x.owed_d);
        html += x.principal_d > 0 && paid > 0 ? progress(paid, x.principal_d) + `<div class="ew-fine">${esc(fmtLSD(paid))} of ${esc(fmtLSD(x.principal_d))} paid back</div>` : '';
        html +=
          '<div class="ew-terms">' +
          this.info('loan') +
          `<span class="ew-tag">${esc(x.kind)}</span>` +
          `<span class="ew-tag">borrowed ${esc(fmtLSD(x.principal_d))}</span>` +
          `<span class="ew-tag">${x.rate ? `${(x.rate * 100).toFixed(1)}% a month` : 'no interest'}</span>` +
          (x.day_due != null ? `<span class="ew-tag">all by ${esc(dateText(x.day_due))}</span>` : '') +
          (x.gift_d ? `<span class="ew-tag">a gift of ${esc(fmtLSD(x.gift_d))} when cleared</span>` : '') +
          (x.instalments && x.instalments > 3 ? `<span class="ew-tag">${x.instalments} monthly instalments</span>` : '') +
          '</div>' +
          (x.work_name
            ? `<div class="ew-fine">${ico('quill')}<span>Borrowed for the ${esc(x.work_name)}${
                x.work_status === 'built' ? ', which stands' : x.work_status === 'building' ? ', which is rising' : ' — not yet begun, or given up; the debt stands either way'
              }.</span></div>`
            : '');
      } else {
        html += `<div class="ew-fine">A judgment of the court.${this.info('judgment')}</div>`;
      }
      if (marks.length) html += `<div class="ew-fact bad">${ico('warn')}<span>${cap(marks.join(' · '))}.</span></div>`;
      if (x.is_loan) {
        html +=
          `<div class="ew-fact">${ico('minute')}<span>Due at the next account: <b>${esc(fmtLSD(x.next_due_d))}</b></span></div>` +
          '<div class="ew-act">' +
          this.sumBox(`repay:${x.key}`, 'eco-amt') +
          `<button type="button" class="tp-chip" data-act="loan-repay" data-key="${esc(x.key)}" ${this.busy ? 'disabled' : ''}>Repay early</button>` +
          '<span class="ew-does">Paid from the treasury now; less owed means less interest.</span></div>' +
          this.note(`repay:${x.key}`);
      }
      html += '</div>';
    }
    if (d.tidings?.length) html += `<ul class="ew-tidings">${d.tidings.map((x) => `<li>${esc(sentence(x))}</li>`).join('')}</ul>`;

    html += `<section class="ew-sec2">${this.head('hand', 'Who would lend', '', 'lend')}`;
    html +=
      `<p class="ew-p">A loan is billed in thirds at the monthly accounts, and whatever is left falls due on the quarter day in its terms. ` +
      `Every lender holds your county’s coin render as a ${this.term('gage', 'gage')}: miss the day, and after a month’s grace the lender collects it in person until the debt is paid.</p>`;
    if (d.no_lender_note) html += `<div class="ew-fact bad">${ico('warn')}<span>${esc(sentence(d.no_lender_note))}</span></div>`;
    else if (!d.offers.length) html += '<div class="lw-quiet">No one near will lend.</div>';
    for (const o of d.offers) {
      // A lender lends what he holds (coin conservation, 10-25): one with nothing in hand is shown
      // as such, without a sum box to ask in.
      const empty = !o.refuses && o.ceiling_d <= 0;
      html +=
        `<div class="ew-card ew-offer${o.refuses || empty ? ' off' : ''}">` +
        `<div class="ew-ch">${ico('hand')}<span class="ew-cht">${esc(o.name)}</span><span class="ew-chr">${empty ? 'nothing to lend' : `up to <b>${esc(fmtLSD(o.ceiling_d))}</b>`}</span></div>` +
        `<p class="ew-p">${esc(sentence(o.terms_text))}</p>` +
        (o.lender_short && !o.refuses && !empty
          ? `<div class="ew-fine">${ico('purse')}<span>Only ${esc(fmtLSD(o.capacity_d ?? o.ceiling_d))} to lend just now: a lender lends what is in hand.</span></div>`
          : '') +
        (empty
          ? `<div class="ew-fine">${ico('purse')}<span>Nothing in hand to lend just now; repayments and income may change that.</span></div>`
          : o.refuses
          ? `<div class="ew-fact bad">${ico('warn')}<span>Will lend you nothing more.</span></div>`
          : '<div class="ew-act">' +
            this.sumBox(`loan:${o.kind}`, 'eco-amt') +
            `<button type="button" class="tp-chip" data-act="loan-take" data-kind="${esc(o.kind)}" ${this.busy ? 'disabled' : ''}>Ask for it</button>` +
            '<span class="ew-does">Counted into the treasury at once.</span></div>' +
            this.note(`loan:${o.kind}`)) +
        '</div>';
    }
    return html + '</section>';
  }

  // ---- Arms -------------------------------------------------------------

  private armsLeaf(t: EconomyTitle): string {
    const a = t.arms;
    if (!a) return '<div class="lw-quiet">The marshal keeps no roll for this seal.</div>';
    const pending = a.retinue_next != null && a.retinue_next !== a.retinue;
    // No cap since Knights II K1: the count and what it costs, never pips.
    const cost = a.cost_month ?? a.bill.retinue;
    let html = '<div class="ew-card">';
    html += `<div class="ew-ch">${ico('swords')}<span class="ew-cht">Household knights</span>${this.info('retinue')}<span class="ew-chr"><b>${a.retinue}</b> ${a.retinue === 1 ? 'knight' : 'knights'}</span></div>`;
    if (pending) html += `<div class="ew-pending">${ico('minute')}<span>${a.retinue_next} once the next account is struck.</span></div>`;
    html += `<div class="ew-fact">${ico('coffers')}<span>Their wages: <b>${esc(fmtLSD(cost))}</b> a month, lances and all</span></div>`;
    // One surface for the knights: they are taken, posted and let go by name
    // in the Military book's Knights leaf, never by count here.
    html +=
      '<div class="ew-act">' +
      `<span class="ew-does">A knight’s own wage is ${esc(fmtLSD(a.wage_each))} a month, and each man-at-arms of the lance is paid besides. Your knights are taken, posted and let go by name in the Military book.</span>` +
      '<button type="button" class="ew-link" data-act="knights">The Knights leaf</button></div>' +
      `<div class="ew-fine">${a.in_hall} in the hall${a.barracks ? ' · the barracks keep a man more in every lance' : ''}</div>` +
      this.note('arms:retinue') +
      '</div>';

    const tr = a.tier_retinue && a.tier_retinue.max_banners > 0 ? a.tier_retinue : null;
    if (tr) {
      html +=
        `<div class="ew-card"><div class="ew-ch">${ico('banner')}<span class="ew-cht">Standing Retinue</span>${this.info('tier_retinue')}<span class="ew-chr"><b>${tr.banners}</b> / ${tr.max_banners} banners</span></div>` +
        '<div class="ew-act">' +
        `<span class="ew-does"><b>${tr.pct}%</b> muster · <b>${esc(fmtLSD(tr.cost_month))}</b>/month (${esc(fmtLSD(tr.wage_per_banner))}/banner). Scale standing banners in the Military book.</span>` +
        '<button type="button" class="ew-link" data-act="military-muster">Adjust on the Muster Roll</button></div>' +
        (tr.pct_next != null && tr.pct_next !== tr.pct
          ? `<div class="ew-pending">${ico('minute')}<span>${tr.pct}% until the 1st of next month, then ${tr.pct_next}% (${esc(fmtLSD(tr.cost_month_after))}/month).</span></div>`
          : '') +
        (tr.missed_months > 0
          ? `<div class="ew-fact bad">${ico('warn')}<span>Arrears erosion: ${tr.missed_months} month${tr.missed_months === 1 ? '' : 's'} unpaid (${Math.round(tr.erosion_mult * 100)}% strength).</span></div>`
          : '') +
        '</div>';
    }

    const dNow = a.drill;
    const dThen = a.drill_next ?? a.drill;
    const dLevel = a.drill_levels.find((l) => l.key === dThen) ?? a.drill_levels.find((l) => l.key === dNow);
    const dDoes = dLevel
      ? `${fmtLSD(dLevel.cost)}/month${dLevel.edge ? ` · combat edge ${dLevel.edge > 0 ? '+' : ''}${dLevel.edge}` : ' · no combat edge'}.`
      : '';
    html +=
      `<div class="ew-card"><div class="ew-ch">${ico('banner')}<span class="ew-cht">Drill</span>${this.info('drill')}<span class="ew-chr"><b>${esc(cap(dThen))}</b></span></div>` +
      '<div class="ew-act">' +
      `<span class="ew-does">${esc(dDoes || 'Set drill orders for your Marshal in the Military book.')}</span>` +
      '<button type="button" class="ew-link" data-act="military-muster">Set drill on the Muster Roll</button></div>' +
      (dThen !== dNow
        ? `<div class="ew-pending">${ico('minute')}<span>${esc(cap(dNow))} until the 1st of next month, then ${esc(dThen.toLowerCase())}.</span></div>`
        : '') +
      '</div>';

    // Read-only (R4 N1): an integer "Send them" here posted a bare count and
    // reshuffled the per-knight duties set by name on the Knights leaf.
    html +=
      `<div class="ew-card"><div class="ew-ch">${ico('travel')}<span class="ew-cht">Out of the hall</span>${this.info('patrol')}</div>` +
      '<div class="ew-act">' +
      `<span class="ew-does"><b>${a.patrol}</b> on patrol · <b>${a.escort}</b> to guard trade trains · <b>${a.in_hall}</b> in the hall</span>` +
      '<button type="button" class="ew-link" data-act="knights">Post them on the Knights leaf</button></div>' +
      '<div class="ew-does">Patrols ride the county and push banditry down on its roads, the more the stronger the lance. Knights set to guard trains are held back until a train takes them on its own card (Roads). Knights away still draw their wage, and are not at a muster.</div>' +
      '</div>';

    html +=
      `<div class="ew-fact">${ico('keep')}<span>Walls <b>${a.walls}</b> of ${a.walls_max}</span>${this.info('walls')}` +
      '<button type="button" class="ew-link" data-act="tab" data-tab="demesne">Raised as a work, in Demesne</button></div>';

    const trNow = tr ? tr.cost_month : 0;
    const trAfter = tr ? tr.cost_month_after : 0;
    html +=
      `<section class="ew-sec2">${this.head('coffers', 'The bill', '', 'bill')}` +
      '<table class="ew-table"><thead><tr><th></th><th>The coming account</th><th>After your changes</th></tr></thead><tbody>' +
      `<tr><td>The knights’ wages</td><td>${esc(fmtLSD(a.bill.retinue))}</td><td>${esc(fmtLSD(a.bill_after.retinue))}</td></tr>` +
      (tr ? `<tr><td>Standing retinue</td><td>${esc(fmtLSD(trNow))}</td><td>${esc(fmtLSD(trAfter))}</td></tr>` : '') +
      `<tr><td>Drill</td><td>${esc(fmtLSD(a.bill.drill))}</td><td>${esc(fmtLSD(a.bill_after.drill))}</td></tr>` +
      `<tr class="ew-total"><td>All told</td><td>${esc(fmtLSD(a.bill.total + trNow))}</td><td>${esc(fmtLSD(a.bill_after.total + trAfter))}</td></tr>` +
      '</tbody></table>';
    if (a.arrears_months) html += `<div class="ew-fact bad">${ico('warn')}<span>The knights are ${a.arrears_months} month${a.arrears_months > 1 ? 's' : ''} unpaid.</span></div>`;
    for (const f of a.facts) html += `<div class="ew-fine">${esc(sentence(f))}</div>`;
    const ask = goalsOf(t).find((g) => g.officer === 'marshal') ?? (a.marshal_ask ? { ...a.marshal_ask, officer: 'marshal' } : null);
    if (ask) html += this.goalRow(t, ask);
    return html + '</section>';
  }

  // ---- Council ----------------------------------------------------------

  private councilLeaf(v: EconomyView, t: EconomyTitle): string {
    const names = namesOf(t);
    const p = t.proposal;
    let html = `<section class="ew-sec2">${this.head('council', 'First on the agenda', '', 'agenda')}`;
    if (p) {
      html +=
        `<div class="ew-card"><div class="ew-ch">${ico('scroll')}<span class="ew-cht">${esc(capital(motionText(p, names)))}</span></div>` +
        '<p class="ew-p">The council hears it at its next sitting. You may take it off, or decide it now on your own word.</p>' +
        '<div class="ew-act">' +
        `<button type="button" class="tp-chip ew-gold" data-act="proposal-decide" ${this.busy ? 'disabled' : ''}>Decree it yourself</button>` +
        `<button type="button" class="tp-chip" data-act="proposal-clear" ${this.busy ? 'disabled' : ''}>Take it off the agenda</button></div>` +
        this.note('proposal') +
        '</div>';
    } else {
      html += `<div class="lw-quiet">Nothing of the treasury’s waits for the council.</div>${this.note('proposal')}`;
    }
    html += `<button type="button" class="fo-btn ew-agbtn" data-act="agenda">${ico('journal')}<span>The whole agenda, in Before You (B)</span></button>`;
    html += '</section>';
    const matter = v.matters?.[t.id];
    if (matter) {
      html +=
        `<section class="ew-sec2">${this.head('warn', 'The matter at the board', '', 'matter')}` +
        `<div class="ew-fact">${ico('council')}<span>${esc(capital(motionText(matter, names)))}</span></div></section>`;
    }
    const goals = goalsOf(t);
    html += `<section class="ew-sec2">${this.head('voice', 'What the officers ask', '', 'asks')}`;
    html += goals.length ? goals.map((g) => this.goalRow(t, g)).join('') : '<div class="lw-quiet">The officers ask nothing of you.</div>';
    html += '</section>';
    const log = [...(v.decisions ?? [])].filter((d) => d.title_id === t.id).reverse();
    html += `<section class="ew-sec2">${this.head('scroll', 'Decided', log.length ? String(log.length) : '', 'decided')}`;
    html += log.length
      ? '<div class="ew-decided">' +
        log
          .map(
            (d) =>
              `<div class="ew-dec${d.ok ? '' : ' failed'}"><span class="ew-decd">${esc(dateText(d.day))}</span><span>${esc(capital(motionText(d, names)))}</span>` +
              `<span class="ew-tag${d.ok ? '' : ' bad'}">${d.by === 'decree' ? 'by your word' : `by ${esc(d.by)}`}${d.ok ? '' : ', failed'}</span></div>`,
          )
          .join('') +
        '</div>'
      : '<div class="lw-quiet">Nothing decided yet.</div>';
    return html + '</section>';
  }

  private goalRow(t: EconomyTitle, g: FinanceMotion): string {
    const who = g.officer === 'marshal' ? 'The marshal' : g.officer === 'steward' ? 'The steward' : `The ${g.officer ?? 'steward'}`;
    const key = `goal:${g.officer ?? 'steward'}`;
    return (
      `<div class="ew-ask">${ico('voice')}<span><b>${esc(who)} asks:</b> ${esc(motionText(g, namesOf(t)))}${g.why ? ` <em>(${esc(words(g.why))})</em>` : ''}</span>` +
      `<button type="button" class="tp-chip" data-act="goal-queue" data-officer="${esc(g.officer ?? 'steward')}" ${this.busy ? 'disabled' : ''}>Put to the council</button></div>` +
      this.note(key)
    );
  }

  // -------------------------------------------------------------------------
  // Acting
  // -------------------------------------------------------------------------

  // ---- Feasts, weddings, gifts (scarcity v2.6 / v2.10) -------------------

  /** Fetch the feast menu, the weddings and the endowments (once per paint of the tab, then on acts). */
  private loadSinks(force = false): void {
    if (!this.api || this.sinks.loading) return;
    if (!force && this.sinks.stamp && Date.now() - this.sinks.stamp < 20_000) return;
    const api = this.api;
    this.sinks.loading = true;
    void Promise.allSettled([api.feastOptions(this.sinks.occasion), api.weddingTerms(), api.endowOptions(), api.tourneyOptions(), api.huntOptions(), api.gatheringGuests(), api.gatheringLead([...(this.sinks.gPicked ?? [])])])
      .then(([f, w, e, t, h, g, l]) => {
        if (f.status === 'fulfilled' && f.value.ok) this.sinks.feast = f.value;
        if (w.status === 'fulfilled') this.sinks.weddings = w.value.terms ?? [];
        if (e.status === 'fulfilled') this.sinks.endow = e.value.kinds ?? [];
        if (t.status === 'fulfilled' && (t.value.ok || (t.value.tiers?.length ?? 0) > 0)) this.sinks.tourney = t.value;
        if (h.status === 'fulfilled' && h.value.ok) this.sinks.hunt = h.value;
        if (g.status === 'fulfilled') this.sinks.guests = (Array.isArray(g.value) ? g.value : (g.value.guests ?? g.value.items ?? [])).filter((r) => r?.cid && r.ok !== false);
        if (l.status === 'fulfilled') {
          if (typeof l.value.min_lead_days === 'number') this.sinks.gLead = l.value.min_lead_days;
          if (typeof l.value.earliest_day_ord === 'number' && l.value.earliest_day_ord > 0) this.sinks.gEarliest = l.value.earliest_day_ord;
        }
      })
      .finally(() => {
        this.sinks.loading = false;
        this.sinks.stamp = Date.now();
        if (this.tab === 'household') this.paint();
      });
  }

  private sinksSection(): string {
    this.loadSinks();
    let html = `<section class="ew-sec2">${this.head('eat', 'Feasts, weddings and gifts', '', 'feasts')}`;
    const f = this.sinks.feast;
    if (!f) return html + '<div class="lw-quiet">The steward is reckoning the larder…</div></section>';
    const occ = f.occasions ?? ['feast'];
    html += '<div class="ew-act">' +
      `<select class="ew-select eco-occasion" aria-label="The occasion">${occ
        .map((o) => `<option value="${esc(o)}"${o === this.sinks.occasion ? ' selected' : ''}>${esc(OCCASION_WORD[o] ?? cap(words(o)))}</option>`)
        .join('')}</select>` +
      `<span class="ew-does">Your rank expects a ${esc(TIER_WORD[f.expected] ?? f.expected)} table.${
        f.recent ? ` You have feasted ${f.recent} time${f.recent === 1 ? '' : 's'} these three months: the guests are less moved (×${f.mult.toFixed(2)}).` : ''
      }</span></div>`;
    html += '<div class="ew-tiers">' + (f.quotes ?? []).map((q) => this.feastTier(q, 'feast-hold')).join('') + '</div>';
    html += this.note('feast');
    const tr = this.sinks.tourney, hu = this.sinks.hunt;
    if (tr || hu) {
      const ymd = ymdOf(worldDateKey()), todayOrd = ymd ? dayNo(ymd) + 719163 : 0;
      const lead = Math.max(1, this.sinks.gLead ?? 0, tr?.min_lead_days ?? 0, hu?.min_lead_days ?? 0);
      const earliest = todayOrd ? todayOrd + lead : (this.sinks.gEarliest ?? lead);
      const picked = this.sinks.gPicked ?? new Set<string>();
      const dayOpts = [0, 3, 7, 14, 21, 30].map((d) => `<option value="${earliest + d}">${esc(earliest > 1000 ? `${dateText(earliest + d)} (+${lead + d}d)` : `In ${lead + d} days`)}</option>`).join('');
      const canGrand = (hu?.modes ?? []).includes('grand');
      const guestHtml = (this.sinks.guests ?? []).slice(0, 10).map((g) => `<label class="rw-box" style="margin-right:8px"><input type="checkbox" data-act="gather-guest" data-cid="${esc(g.cid)}"${picked.has(g.cid) ? ' checked' : ''} /><span>${esc(g.name + (g.road_days ? ` (${g.road_days}d)` : ''))}</span></label>`).join('');
      html += `<div class="ew-subh">${ico('swords')}<span>Proclaim Tournament &amp; Arrange Grand Hunt</span></div>` +
        `<div class="ew-act"><select class="ew-select eco-gday" aria-label="Gathering day">${dayOpts}</select><span class="ew-does">Lead: ${lead}d for invited lords to ride in.</span></div>` +
        (guestHtml ? `<div class="ew-fine" style="flex-wrap:wrap;gap:4px">${guestHtml}</div>` : '') + '<div class="ew-tiers">' +
        (tr?.tiers ?? []).map((q) => `<div class="ew-tier${q.ok ? '' : ' off'}"><div class="ew-wn">${esc(cap(q.tier))} Tournament</div><div class="ew-wcost"><span>${ico('coffers')}${esc(fmtLSD(q.coin_d))}</span><span>Prize ${esc(fmtLSD(q.prize_d))}</span></div>${q.ok ? '' : `<div class="ew-why">${esc(q.reason || 'treasury or peace required')}</div>`}<button type="button" class="tp-chip ew-gold" data-act="tourney-proclaim" data-tier="${esc(q.tier)}" ${q.ok && !this.busy ? '' : 'disabled'}>Proclaim Tournament</button></div>`).join('') +
        (hu ? `<div class="ew-tier${canGrand ? '' : ' off'}"><div class="ew-wn">Grand Hunt</div><div class="ew-wcost"><span>${ico('coffers')}${esc(fmtLSD(hu.grand_cost_d ?? 0))}</span><span>${hu.min_lead_days ?? lead}d lead</span></div><div class="ew-tsay">${canGrand ? 'Summon invited nobles to the hunting camp.' : 'Requires a peaceful castle seat.'}</div><button type="button" class="tp-chip ew-gold" data-act="grand-hunt" ${canGrand && !this.busy ? '' : 'disabled'}>Arrange Grand Hunt</button></div>` : '') +
        '</div>' + this.note('gathering');
    }

    const ws = this.sinks.weddings ?? [];
    if (ws.length) {
      html += `<div class="ew-subh">${ico('hamlet')}<span>Weddings to come</span>${this.info('wedding')}</div>`;
      for (const w of ws) {
        const who = `${esc(w.a_name || 'one')} and ${esc(w.b_name || 'another')}`;
        const dow = w.dowry_d
          ? w.you_pay ? `your house pays a dowry of <b>${esc(fmtLSD(w.dowry_d))}</b>${w.dowry_chest_ok === false ? ' — more than the chest holds' : ''}`
            : `a dowry of <b>${esc(fmtLSD(w.dowry_d))}</b> comes to your house`
          : 'no dowry was named';
        html += `<div class="ew-card ew-wedding"><div class="ew-ch">${ico('hamlet')}<span class="ew-cht">${who}</span><span class="ew-chr">${
          w.days_to > 0 ? `in ${w.days_to} day${w.days_to === 1 ? '' : 's'}` : 'today'
        }</span></div><div class="ew-fine">${ico('coffers')}<span>${cap(dow)}.</span></div>`;
        if (w.you_host) {
          const stWed = this.staged.get(`wedding_tier:${w.a}:${w.b}`)?.args.tier as string | undefined;
          const cur = stWed || w.tier || '';
          html += `<div class="ew-fine">${ico('eat')}<span>You host the wedding feast: ${
            cur ? `a ${esc(TIER_WORD[cur] ?? cur)} table` : `steward’s default (${esc(TIER_WORD[w.default_tier ?? ''] ?? (w.default_tier || 'modest'))})`
          }.</span></div>`;
          html += '<div class="ew-tiers">' + (w.options?.quotes ?? []).map((q) => this.feastTier(q, 'wedding-tier', w, cur === q.tier)).join('') + '</div>';
          html += this.stagedTag(`wedding_tier:${w.a}:${w.b}`);
        } else {
          html += '<div class="ew-fine">The other house hosts the feast.</div>';
        }
        html += this.note(`wedding:${w.a}:${w.b}`) + '</div>';
      }
    }

    const en = this.sinks.endow ?? [];
    if (en.length) {
      html += `<div class="ew-subh">${ico('quill')}<span>A gift to the holy house</span>${this.info('endow')}</div><div class="ew-works">`;
      for (const k of en) {
        const mats = [k.stone ? `${k.stone} stone` : '', k.timber ? `${k.timber} timber` : ''].filter(Boolean).join(' and ');
        html += `<div class="ew-work${k.ok ? '' : ' off'}"><div class="ew-wh"><span class="ew-wn">${esc(ENDOW_WORD[k.kind] ?? cap(words(k.kind)))}</span></div>` +
          `<div class="ew-wcost"><span>${ico('coffers')}${esc(fmtLSD(k.coin_d))}</span>${mats ? `<span>${ico('hand')}${esc(mats)}</span>` : ''}</div>` +
          `<p class="ew-wd">Piety and the clergy’s regard (${k.piety >= 20 ? 'much' : k.piety >= 10 ? 'some' : 'a little'}).</p>` +
          (k.ok ? '' : `<div class="ew-why">${esc(cap(ENDOW_WHY[k.reason ?? ''] ?? words(k.reason ?? '')))}</div>`) +
          `<div class="ew-wbtns"><button type="button" class="tp-chip ew-gold" data-act="endow" data-kind="${esc(k.kind)}" ${k.ok && !this.busy ? '' : 'disabled'}>Give it</button></div></div>`;
      }
      html += '</div>' + this.note('endow');
    }
    return html + '</section>';
  }

  /** One tier of a feast menu: its cost, its food, how the guests will take it, and the button. */
  private feastTier(q: FeastQuote, act: 'feast-hold' | 'wedding-tier', w?: WeddingTerm, chosen = false): string {
    const say = q.below ? 'beneath your rank — an insult to the guests' : q.above ? 'above your rank — they will speak of it' : 'what your rank expects';
    const open = q.heads_open ? ` · the county eats too (${q.heads_open} mouths)` : '';
    const why = q.ok ? '' : q.reason === 'store' ? 'the larder cannot feed it' : 'the chest cannot meet it';
    const data = act === 'wedding-tier' && w ? `data-a="${esc(w.a)}" data-b="${esc(w.b)}"` : '';
    return `<div class="ew-tier${q.ok ? '' : ' off'}${q.below ? ' low' : ''}${chosen ? ' on' : ''}">` +
      `<div class="ew-wn">${esc(cap(TIER_WORD[q.tier] ?? q.tier))}</div>` +
      `<div class="ew-wcost"><span>${ico('coffers')}${esc(fmtLSD(q.total_d))}</span><span title="person-days of food from the seat's store">${ico('eat')}${Math.round(q.food_pd)} days’ food</span></div>` +
      `<div class="ew-tsay${q.below ? ' bad' : ''}">${esc(say)}${esc(open)}</div>` +
      (q.dearth?.length ? `<div class="ew-why">${esc(`a hungry season in ${q.dearth.join(', ')} — it will be remembered`)}</div>` : '') +
      (why ? `<div class="ew-why">${esc(why)}</div>` : '') +
      `<button type="button" class="tp-chip ew-gold" data-act="${act}" data-tier="${esc(q.tier)}" ${data} ${q.ok && !this.busy ? '' : 'disabled'}>${
        act === 'feast-hold' ? 'Hold it' : chosen ? 'Chosen' : 'Keep this table'
      }</button></div>`;
  }

  private num(selector: string): number {
    const inp = this.q<HTMLInputElement>(selector);
    return Math.max(0, Math.trunc(Number(inp?.value ?? 0)));
  }

  /** One route, its answer written beside the control, then the book redrawn. */
  private async act(key: string, call: () => Promise<FinanceResult>, okText: (r: FinanceResult) => string): Promise<void> {
    if (this.busy || !this.api) return;
    this.busy = true;
    try {
      const r = await call();
      this.notes.set(key, r.ok ? { text: okText(r), ok: true } : { text: reasonOf(r), ok: false });
      if (r.ok) window.dispatchEvent(new CustomEvent('sovereign:coin'));
      else if ((r as FinanceResult & { shortfall_discovered?: boolean }).shortfall_discovered) {
        this.pushEvent(`(${reasonOf(r)})`);
        window.dispatchEvent(new Event('sovereign:tick'));
      }
    } catch {
      this.notes.set(key, { text: 'The steward is not at the books.', ok: false });
    } finally {
      this.busy = false;
    }
    await this.refresh();
  }

  /** act() for the sinks routes (their answers are not FinanceResults): note, then reload the menu. */
  private async actPlain(key: string, call: () => Promise<{ ok: boolean; reason?: string; error?: string; lines?: string[] }>,
    okText: (r: { ok: boolean; lines?: string[] }) => string): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    try {
      const r = await call();
      this.notes.set(key, r.ok ? { text: okText(r), ok: true } : { text: FEAST_WHY[r.reason ?? ''] ?? (r.error || r.reason || 'It cannot be done.'), ok: false });
      if (r.ok) window.dispatchEvent(new CustomEvent('sovereign:coin'));
    } catch {
      this.notes.set(key, { text: 'The steward is not at the books.', ok: false });
    } finally {
      this.busy = false;
    }
    this.loadSinks(true);
    await this.refresh();
  }

  private queue(key: string, kind: string, args: Record<string, unknown>): void {
    const t = this.title();
    if (!t || !this.api) return;
    const api = this.api;
    void this.act(key, () => api.financeProposal(t.id, kind, args), () => 'Put on the council’s agenda.');
  }

  private async sendProposals(): Promise<void> {
    const api = this.api;
    const t = this.title() ?? this.view?.titles[0] ?? null;
    if (!api || !t || !this.staged.size || this.busy) return;
    this.busy = true;
    this.propBanner = null;
    this.paint();
    try {
      const r = await proposeBatch(api, 'finance', t.id, [...this.staged.values()]);
      this.busy = false;
      if (openLetterGate(r, () => {
        this.staged.clear();
        this.propBanner = { text: ridingWords(r.letter_to?.name || '', 'officer_batch'), ok: true };
        this.paint();
      })) {
        this.paint();
        return;
      }
      if (r.status === 'accepted') {
        this.staged.clear();
        this.propBanner = { text: r.officer_name ? `${r.officer_name}: “${r.reply || 'As you command.'}”` : (r.reply || 'Your orders stand.'), ok: true };
        window.dispatchEvent(new CustomEvent('sovereign:coin'));
        this.loadSinks(true);
      } else if (r.status === 'in_transit' || r.delivery === 'by_page') {
        this.staged.clear();
        this.propBanner = { text: r.reply || pageLine(r) || `Your page carries your orders to ${r.officer_name || 'your Steward'}.`, ok: true };
      } else if (r.status === 'pushed_back') {
        this.staged.clear();
        if (r.batch) this.pendingBatches = [r.batch, ...this.pendingBatches.filter((x) => x.batch_id !== r.batch!.batch_id)];
      } else if (!r.ok) {
        this.propBanner = { text: reasonOf(r as FinanceResult), ok: false };
        this.paint();
        return;
      }
    } catch {
      this.busy = false;
      this.propBanner = { text: 'The steward could not be reached.', ok: false };
      this.paint();
      return;
    }
    await this.refresh();
  }

  private async decideBatch(batchId: string, overrule: boolean): Promise<void> {
    if (!this.api || !batchId || this.busy) return;
    this.busy = true;
    this.paint();
    try {
      const r = overrule ? await overruleBatch(this.api, 'finance', batchId) : await withdrawBatch(this.api, 'finance', batchId);
      this.busy = false;
      this.propBanner = r.ok
        ? { text: overrule ? (r.reply || 'Your word is final; the orders stand.') : 'Proposal withdrawn.', ok: true }
        : { text: reasonOf(r as FinanceResult), ok: false };
      if (r.ok && overrule) {
        window.dispatchEvent(new CustomEvent('sovereign:coin'));
        this.loadSinks(true);
      }
    } catch {
      this.busy = false;
      this.propBanner = { text: 'The steward could not be reached.', ok: false };
    }
    await this.refresh();
  }

  protected onAct(el: HTMLElement, d: DOMStringMap): void {
    if (!this.view) return;
    if (d.armedAct === '1' && !this.armed(el, 'Again to do it')) return;
    const api = this.api;
    const t = this.title();
    switch (d.act) {
      case 'tab': {
        this.tab = (d.tab as Tab) ?? 'coffers';
        this.paint(false);
        const sec = d.section;
        if (sec) {
          const target = this.q<HTMLElement>(`section[data-section="${CSS.escape(sec)}"]`);
          target?.scrollIntoView({ block: 'start', behavior: 'smooth' });
        }
        return;
      }
      case 'title-drop':
        this.titleDropOpen = !this.titleDropOpen;
        this.paintOne('left');
        return;
      case 'title':
        this.titleIdx = Number(d.i ?? 0);
        this.titleDropOpen = false;
        this.paint(false);
        return;
      case 'prop-send':
        void this.sendProposals();
        return;
      case 'prop-discard':
        this.staged.clear();
        this.propBanner = null;
        this.paint();
        return;
      case 'batch-overrule':
        void this.decideBatch(d.batch ?? '', true);
        return;
      case 'batch-withdraw':
        void this.decideBatch(d.batch ?? '', false);
        return;
      case 'primer':
        this.showPrimer = !this.showPrimer;
        try {
          window.localStorage.setItem(PRIMER_KEY, this.showPrimer ? '1' : '0');
        } catch {
          /* storage unavailable: the fold lasts this open only */
        }
        this.paintOne('left');
        return;
      case 'older':
        this.showOlderRolls = !this.showOlderRolls;
        this.paintOne('right');
        return;
      case 'bldg-fold': {
        const cid = d.county ?? '';
        if (cid) {
          if (this.openBuildings.has(cid)) this.openBuildings.delete(cid);
          else this.openBuildings.add(cid);
          this.paintOne('right');
        }
        return;
      }
      case 'agenda':
        window.dispatchEvent(new CustomEvent('sovereign:open-matters', { detail: { agenda: true } }));
        return;
      case 'knights':
        window.dispatchEvent(new CustomEvent('sovereign:open-military', { detail: { tab: 'knights' } }));
        return;
      case 'military-muster':
        window.dispatchEvent(new CustomEvent('sovereign:open-military', { detail: { tab: 'muster' } }));
        return;
      case 'redraft-book': {
        if (!api || !d.tid || this.busy) return;
        const bt = d.bt === 'muster_roll' ? 'muster_roll' : 'ledger';
        this.busy = true;
        this.paintOne('left');
        void replaceLostBook(api, d.tid, bt).then(async (r) => {
          const msg = r.message || (r.ok ? `Re-drafted missing ${bt === 'muster_roll' ? 'muster roll' : 'ledger'}.` : (r.reason || 'Could not re-draft book.'));
          this.notes.set('redraft-book', { text: msg, ok: r.ok });
          this.pushEvent(`(${msg})`);
          if (r.ok) window.dispatchEvent(new CustomEvent('sovereign:coin'));
          window.dispatchEvent(new Event('sovereign:inventory'));
          window.dispatchEvent(new Event('sovereign:tick'));
          this.busy = false;
          await this.refresh();
        }).catch(() => {
          this.busy = false;
          this.notes.set('redraft-book', { text: 'The clerks could not be reached just now.', ok: false });
          this.paintOne('left');
        });
        return;
      }
      case 'quick': {
        const inp = this.q<HTMLInputElement>(`.lg-amt[data-i="${d.i}"]`);
        if (inp) {
          inp.value = d.v ?? '0';
          inp.dispatchEvent(new Event('input', { bubbles: true }));
        }
        return;
      }
      case 'draw':
      case 'deposit':
        void this.move(d.i ?? '0', d.act);
        return;
      case 'tax': {
        const i = Number(d.i ?? '0');
        const title = this.view.titles[i];
        if (!title) return;
        const rate = (d.v ?? 'customary') as 'light' | 'customary' | 'harsh';
        const live = ((title as EconomyTitle & { tax_next?: string | null }).tax_next ?? null) || title.tax_rate;
        this.stageOp(`set_tax:${title.id}`, rate === live ? null : {
          kind: 'set_tax', label: `${title.name}: ${rate} tax`, args: { title_id: title.id, rate },
        });
        return;
      }
      case 'tax-queue': {
        const i = Number(d.i ?? '0');
        const title = this.view.titles[i];
        if (!title || !api) return;
        void this.act(`tax:${i}`, () => api.financeProposal(title.id, 'set_tax', { rate: 'harsh' }), () => 'Put on the council’s agenda.');
        return;
      }
      case 'geld':
        if (!api) return;
        void this.act(
          'geld',
          () => api.financeGeld((d.c ?? 'pay') as 'pay' | 'plead' | 'squeeze' | 'refuse'),
          (r) => {
            if (r.note) this.pushEvent(`(${r.note})`);
            return r.note ?? 'It is answered.';
          },
        );
        return;
      case 'geld-call':
        if (!api) return;
        void this.act('geld-call', () => api.financeGeldCall(), (r) => {
          const line = `A geld is called: ${String(r.taken_s ?? '')} rendered from ${Number(r.counties ?? 0)} counties.`;
          this.pushEvent(`(${line})`);
          return line;
        });
        return;
    }
    if (!t || !api) return;
    switch (d.act) {
      case 'castellan':
      case 'castellan-steward': {
        const fort = d.fort ?? '';
        if (!fort) return;
        const cid = d.act === 'castellan'
          ? this.q<HTMLSelectElement>(`.eco-castellan[data-fort="${cssEsc(fort)}"]`)?.value ?? ''
          : '';
        const castle = this.view.castles?.castles.find((c) => c.fort_id === fort);
        const cname = cid ? (castle?.candidates.find((x) => x.cid === cid)?.name ?? 'castellan') : 'steward’s pick';
        this.stageOp(`castellan:${fort}`, {
          kind: 'castellan', label: `${castle?.fort || 'Castle'}: ${cname}`, args: { fort_id: fort, cid },
        });
        return;
      }
      case 'portion': {
        const cid = d.cid ?? '';
        if (!cid) return;
        const level = d.v ?? 'customary';
        const kin = this.view.portions?.kin.find((k) => k.cid === cid);
        const live = cid === '*'
          ? String(this.view.portions?.house_setting_next ?? this.view.portions?.house_setting ?? 'customary')
          : String(kin?.next_setting ?? kin?.setting ?? 'customary');
        const who = cid === '*' ? 'All kin' : (kin?.name || 'Kin');
        this.stageOp(`portion_set:${cid}`, level === live ? null : {
          kind: 'portion_set', label: `${who}: ${level} portion`, args: { cid, level, setting: level },
        });
        return;
      }
      case 'portion-gift': {
        const cid = d.cid ?? '';
        const n = this.num(`.eco-amt[data-echo="gift:${cssEsc(cid)}"]`);
        if (!cid || n <= 0) {
          this.notes.set(`portion:${cid}`, { text: 'Name a sum first.', ok: false });
          this.paint();
          return;
        }
        const src = d.src === 'chest' ? 'chest' : 'purse';
        void this.act(`portion:${cid}`, () => api.financePortionGift(cid, n, src), (r) =>
          String(r.note ?? `${fmtLSD(Number(r.moved_d ?? n))} given.`),
        );
        return;
      }
      case 'barn-sell': {
        const fort = d.fort ?? '';
        const g = this.q<HTMLSelectElement>(`.eco-barn-good[data-fort="${fort}"]`)?.value ?? '';
        const n = this.num(`.eco-barn-units[data-fort="${fort}"]`);
        if (!g || n <= 0) {
          this.notes.set(`barn:${fort}`, { text: 'Choose a good and amount to sell.', ok: false });
          this.paint();
          return;
        }
        const bt = this.view?.barns?.title_id || t.id;
        const gname = COMMODITIES.find((c) => c[0] === g)?.[1] ?? words(g);
        this.notes.delete(`barn:${fort}`);
        this.stageOp(`barn_sell:${fort}:${g}`, {
          kind: 'barn_sell', label: `Sell ${countOfGood(g, n, gname)}`, args: { title_id: bt, fort_id: fort, good: g, qty: n, units: n },
        });
        return;
      }
      case 'pol': {
        const pol = d.pol ?? '';
        if (!pol) return;
        const val = d.v ?? '';
        const isBarn = pol === 'barn_sales' || pol === 'seed_loans';
        const polTid = isBarn ? (this.view?.barns?.title_id || t.id) : t.id;
        const curPol = t.policy?.policy;
        const nxtPol = t.policy?.policy_next;
        const live = pol === 'barn_sales'
          ? String(this.view?.barns?.barn_sales_next ?? this.view?.barns?.barn_sales ?? 'keep')
          : pol === 'seed_loans'
            ? String(this.view?.barns?.seed_loans_next ?? this.view?.barns?.seed_loans ?? 'customary')
            : String((nxtPol && nxtPol[pol as keyof typeof nxtPol]) ?? (curPol && curPol[pol as keyof typeof curPol]) ?? '');
        const envName = ENVELOPES.find((e) => e.key === pol)?.label ?? words(pol);
        this.stageOp(`policy:${polTid}:${pol}`, val === live ? null : {
          kind: 'policy', label: `${envName}: ${words(val)}`, args: { title_id: polTid, changes: { [pol]: val } },
        });
        return;
      }
      case 'work-start': {
        const cid = d.county ?? '';
        const key = d.key ?? '';
        const prev = this.staged.get(`work_start:${cid}`)?.args.key;
        const county = t.works?.counties.find((c) => c.county_id === cid);
        const wname = county?.startable?.[key]?.name ?? words(key);
        this.stageOp(`work_start:${cid}`, prev === key ? null : {
          kind: 'work_start', label: `Begin ${wname} (${county?.name || cid})`, args: { title_id: t.id, county_id: cid, key },
        });
        return;
      }
      case 'lifeline-accept':
      case 'lifeline-refuse': {
        const id = d.id ?? '';
        const accept = d.act === 'lifeline-accept';
        void this.actPlain(`lifeline:${id}`, () => (accept ? api.lifelineAccept(id) : api.lifelineRefuse(id)) as Promise<{ ok: boolean; reason?: string }>, (r) =>
          accept ? `Bought; ${fmtLSD(Number((r as { paid_d?: number }).paid_d ?? 0))} paid.` : 'She sails on.',
        );
        return;
      }
      case 'feast-hold': {
        if (this.busy) return;
        const tier = d.tier ?? '';
        const occ = this.q<HTMLSelectElement>('.eco-occasion')?.value || this.sinks.occasion;
        this.sinks.occasion = occ;
        const confirm = this.feastConfirm === tier;
        this.busy = true;
        void api.feastHold(tier, occ, confirm)
          .then((r) => {
            if (r.ok) {
              this.feastConfirm = '';
              this.notes.set('feast', { text: (r.lines ?? []).join(' ') || `The ${TIER_WORD[tier] ?? tier} feast is held.`, ok: true });
              window.dispatchEvent(new CustomEvent('sovereign:coin'));
            } else if (r.reason === 'dearth' && r.needs_confirm) {
              this.notes.set('feast', { text: 'A county of yours is hungry. Press the tier again to confirm.', ok: false });
              this.feastConfirm = tier;
            } else {
              this.notes.set('feast', { text: FEAST_WHY[r.reason ?? ''] ?? (r.error || r.reason || 'It cannot be held.'), ok: false });
            }
          })
          .catch(() => this.notes.set('feast', { text: 'The steward is not at the books.', ok: false }))
          .finally(() => { this.busy = false; this.loadSinks(true); void this.refresh(); });
        return;
      }
      case 'wedding-tier': {
        const a = d.a ?? '';
        const b = d.b ?? '';
        const tier = d.tier ?? '';
        const wed = this.sinks.weddings?.find((x) => x.a === a && x.b === b);
        this.stageOp(`wedding_tier:${a}:${b}`, tier === (wed?.tier || '') ? null : {
          kind: 'wedding_tier', label: `Wedding table: ${TIER_WORD[tier] ?? tier}`, args: { a, b, tier },
        });
        return;
      }
      case 'endow': {
        void this.actPlain('endow', () => api.endowGive(d.kind ?? ''), (r) => (r.lines ?? []).join(' ') || 'The gift is made.');
        return;
      }
      case 'gather-guest': {
        const cid = d.cid ?? ''; if (!cid) return;
        const set = (this.sinks.gPicked ??= new Set());
        if (set.has(cid)) set.delete(cid); else set.add(cid);
        void api.gatheringLead([...set]).then((r) => {
          if (typeof r.min_lead_days === 'number') this.sinks.gLead = r.min_lead_days;
          if (typeof r.earliest_day_ord === 'number' && r.earliest_day_ord > 0) this.sinks.gEarliest = r.earliest_day_ord;
        }).finally(() => { if (this.tab === 'household') this.paint(); });
        return;
      }
      case 'tourney-proclaim':
      case 'grand-hunt': {
        const dayOrd = Number(this.q<HTMLSelectElement>('.eco-gday')?.value || 0), guestIds = [...(this.sinks.gPicked ?? [])];
        const isT = d.act === 'tourney-proclaim';
        void this.actPlain('gathering', isT ? () => api.tourneyProclaim({ tier: d.tier ?? 'local', day_ord: dayOrd, guest_ids: guestIds }) : () => api.huntStart({ mode: 'grand', day_ord: dayOrd, guest_ids: guestIds }), (r) => {
          window.dispatchEvent(new Event('sovereign:calendar-changed')); window.dispatchEvent(new Event('sovereign:gathering'));
          return (r.lines ?? []).join(' ') || (isT ? 'The heralds cry your tournament across the realm.' : 'Messengers ride out to summon the grand hunt.');
        });
        return;
      }
      case 'work-borrow': {
        if (this.busy) return;
        const ck = `${d.county}:${d.key}`;
        this.busy = true;
        void api.financeLoanOffers(t.id, d.key ?? '', d.county ?? '')
          .then((r) => { this.workLoans.set(ck, r.creditors ?? []); })
          .catch(() => { this.notes.set(`work:${ck}`, { text: 'No lender could be reached.', ok: false }); })
          .finally(() => { this.busy = false; this.paint(); });
        return;
      }
      case 'work-loan-take': {
        const ck = `${d.county}:${d.key}`;
        const n = Math.max(0, Math.trunc(Number(d.sum ?? 0)));
        void this.act(`work:${ck}`, () => api.financeLoanTake(t.id, d.kind ?? '', n, d.key ?? '', d.county ?? ''), () => {
          this.workLoans.delete(ck);
          return `${fmtLSD(n)} borrowed and added to the treasury.`;
        });
        return;
      }
      case 'licence': {
        const lkey = `licence:${d.county}`;
        void this.act(lkey, async () => {
          const r = await api.financeDecide(t.id, 'ask_licence', { county_id: d.county });
          if (openLetterGate(r, () => {
            this.notes.set(lkey, { text: ridingWords((r as { letter_to?: { name?: string } }).letter_to?.name || '', 'ask_licence'), ok: true });
            this.paint();
          })) return { ...r, ok: true, _letter: true } as FinanceResult;
          return r;
        }, (r) => {
          if ((r as { _letter?: boolean })._letter) return 'Your order is written: seal the letter and it goes.';
          const pl = pageLine(r);
          if (pl) return sentence(pl);
          return r.granted ? 'The licence is granted.' : 'Refused this season.';
        });
        return;
      }
      case 'cart-buy':
        this.stageOp(`cart_buy:${t.id}`, this.staged.has(`cart_buy:${t.id}`) ? null : {
          kind: 'cart_buy', label: 'Buy a wain', args: { title_id: t.id },
        });
        return;
      case 'cog-sell': {
        const cog = d.cog ?? '';
        this.stageOp(`cog_sell:${cog}`, this.staged.has(`cog_sell:${cog}`) ? null : {
          kind: 'cog_sell', label: 'Sell cog', args: { title_id: t.id, cog_id: cog },
        });
        return;
      }
      case 'cart-sell': {
        const cart = d.cart ?? '';
        this.stageOp(`cart_sell:${cart}`, this.staged.has(`cart_sell:${cart}`) ? null : {
          kind: 'cart_sell', label: 'Sell wain', args: { title_id: t.id, cart_id: cart },
        });
        return;
      }
      case 'work-queue':
        this.queue(`work:${d.county}:${d.key}`, 'start_work', { title_id: t.id, county_id: d.county, key: d.key });
        return;
      case 'work-visit':
      case 'work-plan': {
        const visitId = d.visitId ?? '';
        const placeName = d.placeName ?? '';
        const slot = d.slot != null && d.slot !== '' ? Number(d.slot) : null;
        void goToWorkSite(api, this.pushEvent, () => this.close(), d.act === 'work-visit' ? 'visit' : 'plan', visitId, placeName, slot);
        return;
      }
      case 'work-abandon': {
        const cid = d.county ?? '';
        const cname = t.works?.counties.find((c) => c.county_id === cid)?.name ?? cid;
        this.stageOp(`work_abandon:${cid}`, this.staged.has(`work_abandon:${cid}`) ? null : {
          kind: 'work_abandon', label: `Abandon work (${cname})`, args: { title_id: t.id, county_id: cid },
        });
        return;
      }
      case 'survey': {
        const cid = d.county ?? '';
        const cname = t.works?.counties.find((c) => c.county_id === cid)?.name ?? cid;
        this.stageOp(`survey:${cid}`, this.staged.has(`survey:${cid}`) ? null : {
          kind: 'survey', label: `Survey ${cname}`, args: { title_id: t.id, county_id: cid },
        });
        return;
      }
      case 'tallage': {
        const cid = d.county ?? '';
        const cname = t.works?.counties.find((c) => c.county_id === cid)?.name ?? cid;
        this.stageOp(`tallage:${cid}`, this.staged.has(`tallage:${cid}`) ? null : {
          kind: 'tallage', label: `Levy tallage (${cname})`, args: { title_id: t.id, county_id: cid },
        });
        return;
      }
      case 'trade-good': {
        const g = this.q<HTMLSelectElement>('.eco-tradegood')?.value ?? '';
        const live = String(t.policy?.policy_next?.trade_good ?? t.policy?.policy?.trade_good ?? '');
        const gname = g ? (COMMODITIES.find((c) => c[0] === g)?.[1] ?? g) : 'steward’s judgement';
        this.stageOp(`policy:${t.id}:trade_good`, g === live ? null : {
          kind: 'policy', label: `Trade good: ${gname}`, args: { title_id: t.id, changes: { trade_good: g } },
        });
        return;
      }
      case 'audit': {
        const cid = t.audit?.chancellor_cid || this.q<HTMLSelectElement>('.eco-auditor')?.value || '';
        void this.act('audit', async () => {
          const r = await api.financeAudit(t.id, cid);
          if (openLetterGate(r, () => {
            this.notes.set('audit', { text: ridingWords((r as { letter_to?: { name?: string } }).letter_to?.name || '', 'audit'), ok: true });
            this.paint();
          })) return { ...r, ok: true, _letter: true } as FinanceResult;
          return r;
        }, (r) => {
          if ((r as { _letter?: boolean })._letter) return 'Your order is written: seal the letter and it goes.';
          const line = pageLine(r);
          if (line) return sentence(line);
          return r.due_day != null ? `Audit begun; finishes by ${dateText(Number(r.due_day))}.` : 'Audit begun.';
        });
        return;
      }
      case 'loan-take': {
        const kind = d.kind ?? '';
        const n = this.num(`.eco-amt[data-echo="loan:${cssEsc(kind)}"]`);
        if (n <= 0) {
          this.notes.set(`loan:${kind}`, { text: 'Name a sum first.', ok: false });
          this.paint();
          return;
        }
        void this.act(`loan:${kind}`, () => api.financeLoanTake(t.id, kind, n), () => `${fmtLSD(n)} is counted into the treasury.`);
        return;
      }
      case 'loan-repay': {
        const key = d.key ?? '';
        const n = this.num(`.eco-amt[data-echo="repay:${cssEsc(key)}"]`);
        if (n <= 0) {
          this.notes.set(`repay:${key}`, { text: 'Name a sum first.', ok: false });
          this.paint();
          return;
        }
        void this.act(`repay:${key}`, () => api.financeLoanRepay(t.id, key, n), (r) =>
          r.cleared ? 'The debt is cleared.' : `${fmtLSD(Number(r.paid ?? n))} paid; ${fmtLSD(Number(r.owed_d ?? 0))} still owed.`,
        );
        return;
      }
      case 'train-escort': {
        const trip = d.trip ?? '';
        const men = this.num(`.eco-escort[data-trip="${cssEsc(trip)}"]`);
        void this.act(`escort:${trip}`, () => api.financeTrainEscort(t.id, trip, men), () =>
          men ? `${men} ride with the train.` : 'The guard is called home.',
        );
        return;
      }
      case 'proposal-clear':
        void this.act('proposal', () => api.financeProposal(t.id, '', {}), () => 'Taken off the agenda.');
        return;
      case 'proposal-decide': {
        const p = t.proposal;
        if (!p) return;
        void this.act(
          'proposal',
          // /api/finance/decide settles the decreed motion on the agenda
          // itself; untabling the front here as well took the NEXT item off.
          () => api.financeDecide(t.id, p.kind, p.args),
          () => 'Done, on your word.',
        );
        return;
      }
      case 'goal-queue': {
        const g =
          goalsOf(t).find((x) => (x.officer ?? 'steward') === d.officer) ??
          (d.officer === 'marshal' && t.arms?.marshal_ask ? t.arms.marshal_ask : null);
        if (g) this.queue(`goal:${d.officer}`, g.kind, g.args ?? {});
        return;
      }
    }
  }

  protected onInput(e: Event): void {
    const el = e.target as HTMLInputElement;
    const n = Math.max(0, Math.trunc(Number(el.value || 0)));
    let echo: HTMLElement | null = null;
    if (el.classList.contains('lg-amt')) echo = this.q(`.lg-amt-echo[data-i="${el.dataset.i}"]`);
    else if (el.dataset.echo) echo = this.q(`[data-echo-for="${cssEsc(el.dataset.echo)}"]`);
    if (echo) echo.textContent = n > 0 ? `= ${fmtLSD(n)}` : '';
  }

  /** The valve — always moves coin against the unified Realm Treasury (v.titles[0]). */
  private async move(i: string, op: 'draw' | 'deposit'): Promise<void> {
    if (this.busy || !this.api || !this.view) return;
    const amount = this.num(`.lg-amt[data-i="${i}"]`);
    const title = this.realmTitle(this.view) ?? this.view.titles[Number(i)];
    if (!title || amount <= 0) {
      this.notes.set(`move:${i}`, { text: 'Name a sum first.', ok: false });
      this.paint();
      return;
    }
    const api = this.api;
    await this.act(`move:${i}`, () => api.treasuryMove(title.id, op, amount), (r) => {
      this.pushEvent(
        op === 'draw'
          ? `(${fmtLSD(amount)} drawn from your Realm Treasury.)`
          : `(${fmtLSD(amount)} paid into your Realm Treasury.)`,
      );
      if (r.noticed) this.pushEvent(`(${String(r.noticed)})`);
      return op === 'draw' ? `${fmtLSD(amount)} drawn.` : `${fmtLSD(amount)} paid in.`;
    });
  }
}

// ---------------------------------------------------------------------------
// Small readers
// ---------------------------------------------------------------------------

function cssEsc(s: string): string {
  return s.replace(/["\\]/g, '\\$&');
}

function rankIcon(tier: string): string {
  if (/emperor|empire/i.test(tier)) return 'sceptre';
  if (/king|kingdom/i.test(tier)) return 'realms';
  if (/duke|duchy/i.test(tier)) return 'banner';
  return 'keep';
}

function capital(s: string): string {
  return cap(s);
}

function tabLabel(tab: Tab): string {
  return TABS.find((x) => x.id === tab)?.label ?? tab;
}

function labelOf(choices: { id: string; label: string }[], id: string): string {
  return choices.find((c) => c.id === id)?.label ?? id;
}

function pct(d: number, of: number): number {
  return of > 0 ? Math.max(0, Math.min(100, (d / of) * 100)) : 0;
}

/** A server token ('short_coin') in the steward's words. (The Towns book reads it too.) */
export function words(token: string): string {
  if (!token) return '';
  if (REASON_WORDS[token]) return REASON_WORDS[token];
  return /^[a-z0-9_:]+$/.test(token) ? token.replace(/[_:]/g, ' ') : token;
}

function reasonOf(r: FinanceResult): string {
  return capital(words(String(r.reason || r.error || ''))) || 'It cannot be done.';
}

/** A progress bar; `cond` colours it by the condition it shows. */
function progress(done: number, of: number, cond = false): string {
  const p = Math.round(pct(done, of));
  const cls = cond ? (p < 40 ? 'low' : p < 70 ? 'mid' : 'high') : 'gold';
  return `<span class="ew-bar ${cls}"><i style="width:${p}%"></i></span>`;
}

/** A labelled meter with ticks at its thresholds and its word beneath. */
/** Scarcity v2.11: a reading as four steps, the one it stands on lit (no number). */
function steps(label: string, words: string[], at: number, word: string, tone: 'ok' | 'warn' | 'bad', info: string): string {
  return (
    `<div class="ew-meter ew-temper ${tone}">` +
    `<div class="ew-mh"><span>${esc(label)}</span>${info}<b>${esc(cap(words[at] ?? ''))}</b></div>` +
    `<span class="ew-steps">${words.map((w, i) => `<i class="${i <= at ? 'on' : ''}${i === at ? ' at' : ''}" title="${esc(w)}"></i>`).join('')}</span>` +
    `<div class="ew-mw">${esc(cap(word))}</div></div>`
  );
}

const TAKE_WORD: Record<string, string> = { trifle: 'a trifle', modest: 'a modest sum', heavy: 'a heavy toll', ruinous: 'a ruinous share' };
const ROAD_BANDS = ['quiet', 'uneasy', 'lawless', 'overrun'];
const ROAD_WORD: Record<string, string> = { quiet: 'quiet', uneasy: 'uneasy', lawless: 'lawless', overrun: 'overrun by outlaws' };
const GRAFT_BANDS = ['clean', 'some', 'heavy', 'rotten'];
const GRAFT_WORD: Record<string, string> = {
  clean: 'the reeves render what they collect', some: 'something sticks to the reeves’ fingers',
  heavy: 'the reeves keep back a good part of the dues', rotten: 'the chain is rotten: much never reaches you',
};

/** The roads as the marshal reports them: the number at high martial, else the band (scarcity v2.11). */
function roadMeter(r: { banditry: number | null; baseline: number | null; trend: number; band?: string | null; stale?: boolean }, info: string, trendShown = false): string {
  if (r.banditry != null) {
    const tw = trendShown ? '' : trendWord(r.trend);
    const settle = r.baseline != null ? `settles toward ${r.baseline}` : '';
    return meter('Banditry', r.banditry, 100, [tw, settle].filter(Boolean).join('; '), r.banditry >= 50 ? 'bad' : r.banditry >= 25 ? 'warn' : 'ok', info);
  }
  const at = Math.max(0, ROAD_BANDS.indexOf(r.band ?? 'quiet'));
  const word = r.stale ? 'as it is told, a season late — you have no marshal' : trendShown ? 'as your marshal tells it' : trendWord(r.trend);
  return steps('The roads', ROAD_BANDS, at, word, at >= 2 ? 'bad' : at === 1 ? 'warn' : 'ok', info);
}

function meter(label: string, value: number, of: number, word: string, tone: 'ok' | 'warn' | 'bad', info: string, ticks: number[] = []): string {
  const p = Math.round(pct(value, of));
  return (
    `<div class="ew-meter ${tone}">` +
    `<div class="ew-mh"><span>${esc(label)}</span>${info}<b>${esc(String(value))}${of === 100 && label === 'Render kept' ? '%' : ''}</b></div>` +
    `<span class="ew-mbar"><i style="width:${p}%"></i>${ticks.map((t) => `<s style="left:${pct(t, of)}%"></s>`).join('')}</span>` +
    `<div class="ew-mw">${esc(cap(word))}</div></div>`
  );
}

/** A county's temper as four steps, the one it stands on lit (no number:
 *  unrest is the server's internal figure, never a meter). */
function temper(u: number, info: string): string {
  const at = u >= 85 ? 3 : u >= 70 ? 2 : u >= 50 ? 1 : 0;
  const tone = at >= 2 ? 'bad' : at === 1 ? 'warn' : 'ok';
  return (
    `<div class="ew-meter ew-temper ${tone}">` +
    `<div class="ew-mh"><span>The county’s temper</span>${info}<b>${esc(UNREST_STEPS[at])}</b></div>` +
    `<span class="ew-steps">${UNREST_STEPS.map((w, i) => `<i class="${i <= at ? 'on' : ''}${i === at ? ' at' : ''}" title="${esc(w)}"></i>`).join('')}</span>` +
    `<div class="ew-mw">${esc(cap(unrestWord(u)))}</div></div>`
  );
}

function knightsWord(n: number): string {
  return `${n} ${n === 1 ? 'knight' : 'knights'}`;
}

function stat(icon: string, n: number | string, label: string): string {
  return `<span class="ew-stat">${ico(icon)}<b>${esc(String(n))}</b><span>${esc(label)}</span></span>`;
}

function rollHtml(a: EconomyView['accounts'][number], titleName?: string): string {
  const icon = a.kind === 'month' ? 'scroll' : a.kind === 'draw' ? 'purse' : 'coffers';
  const baseKind = a.kind === 'month' ? 'The month’s account' : a.kind === 'draw' ? 'Drawn by you' : 'Paid in';
  const kind = titleName ? `${baseKind} · ${titleName}` : baseKind;
  return (
    `<div class="ew-roll"><div class="ew-rollh">${ico(icon)}<span>${esc(kind)}</span><span class="ew-rolld">${esc(a.date_s)}</span>` +
    `<b class="${a.net_d > 0 ? 'pos' : a.net_d < 0 ? 'neg' : ''}">${esc(a.net_s)}</b></div>` +
    '<div class="ew-rolllines">' +
    a.lines
      .map(
        (l) =>
          `<div class="ew-rl"><span>${esc(cap(l.label))}</span><b class="${l.amount_d > 0 ? 'pos' : l.amount_d < 0 ? 'neg' : 'nil'}">${l.amount_d === 0 ? '—' : esc(l.amount_s)}</b></div>`,
      )
      .join('') +
    '</div></div>'
  );
}

function trendWord(trend: number): string {
  return trend > 0 ? '▲ rising' : trend < 0 ? '▼ falling' : '— steady';
}

function unrestWord(u: number): string {
  if (u >= 85) return 'the county is in riot';
  if (u >= 70) return 'the county turns to theft';
  if (u >= 50) return 'the county grumbles';
  return 'the county is quiet';
}

/** The latest monthly account's lines for a title. */
function latestMonth(v: EconomyView, titleId: string): { label: string; amount_d: number }[] {
  const a = v.accounts.find((x) => x.title_id === titleId && x.kind === 'month');
  return a ? a.lines : [];
}

/** The render line of the latest account: 'Render of X — a fair harvest (customary rate)'. */
/** Scarcity v2.6/v2.10: words for the feast tiers, occasions, gifts and refusals. */
const TIER_WORD: Record<string, string> = { modest: 'modest', customary: 'customary', grand: 'great', lavish: 'lavish' };
const OCCASION_WORD: Record<string, string> = {
  feast: 'A feast for its own sake', holy_day: 'A holy day', victory: 'A victory', knighting: 'A knighting', guest: 'An honoured guest',
};
const ENDOW_WORD: Record<string, string> = { bell: 'A bell for the holy house', chapel: 'A chapel', glebe: 'A glebe (land for its holy man)' };
const ENDOW_WHY: Record<string, string> = {
  given_this_year: 'you have given this year', chest: 'the chest cannot meet it', store: 'the store lacks the stone or timber',
};
const FEAST_WHY: Record<string, string> = {
  chest: 'The chest cannot meet it.', store: 'The larder cannot feed so many.', already_today: 'A feast is held already today.',
  dearth: 'A county of yours is hungry.', no_such_tier: 'No such table.',
};

/** Plain names for an unbuilt trade (scarcity v2.4 potentials). */
const UNTAPPED_NAME: Record<string, string> = {
  woodcutter: 'logging camp', shepherds: 'sheep walk', fishery: 'fishery', kiln: 'charcoal kiln',
  quarry: 'quarry', saltern: 'saltern', salter: 'salting house', mill: 'mill', bakery: 'bakery',
  brewery: 'brewery', weaver: 'weaver’s shop', smith: 'smithy', hunting_lodge: 'hunting lodge',
  vineyard: 'vineyard',
};

/** "about 3 months" / "about a month" / "over a year" for a cost against a monthly render. */
function monthsWord(m: number): string {
  if (!(m > 0)) return '';
  if (m < 0.75) return 'under a month';
  if (m < 1.5) return 'a month';
  if (m >= 12) return `${(m / 12).toFixed(m >= 24 ? 0 : 1)} years`;
  return `${Math.round(m)} months`;
}

function renderLine(v: EconomyView, titleId: string): { amount: number; harvest: string; terms: string } | null {
  const l = latestMonth(v, titleId).find((x) => x.label.startsWith('Render of'));
  if (!l) return null;
  const terms = l.label.split(' — ').slice(1).join(' — ');
  const harvest = (terms.match(/^(.*?harvest)/) ?? [])[1] ?? '';
  return { amount: l.amount_d, harvest, terms };
}

/** The officers' standing asks, whichever shape the state holds them in. */
function goalsOf(t: EconomyTitle): FinanceMotion[] {
  const g = t.officer_goals;
  if (!g) return [];
  if (Array.isArray(g)) return g;
  return Object.entries(g).map(([officer, m]) => ({ ...m, officer: m.officer ?? officer }));
}

function namesOf(t: EconomyTitle | null): Record<string, string> {
  const out: Record<string, string> = {};
  for (const c of t?.works?.counties ?? []) out[c.county_id] = c.name;
  for (const c of t?.roads?.counties ?? []) out[c.county_id] = c.name;
  return out;
}

/** A structured motion in the book's words (fixed narration; never spoken). */
function motionText(m: { kind: string; args?: Record<string, unknown> }, names: Record<string, string>): string {
  const a = m.args ?? {};
  const county = names[String(a.county_id ?? '')] ?? 'the county';
  switch (m.kind) {
    case 'start_work':
      return `start the ${words(String(a.key ?? 'work'))} at ${county}`;
    case 'build_walls':
      return `raise walls at ${county}`;
    case 'abandon_work':
      return `abandon the work at ${county}`;
    case 'take_loan':
      return `borrow ${a.principal_d ? `${fmtLSD(Number(a.principal_d))} ` : ''}from the ${String(a.creditor_kind ?? a.kind ?? 'lender')}`;
    case 'repay_loan':
      return `pay down a debt${a.pence ? ` by ${fmtLSD(Number(a.pence))}` : ''}`;
    case 'set_tax':
      return `set the tax ${String(a.rate ?? 'customary')}`;
    case 'set_policy':
      return (
        Object.entries(a)
          .filter(([k]) => k !== 'title_id')
          .map(([k, val]) => (k === 'wage_cap' ? `cap the wages at ${fmtLSD(Number(val))}` : `set ${words(k)} ${String(val)}`))
          .join(', ') || 'change the household’s envelopes'
      );
    case 'raise_retinue':
      // The marshal asks for "one more" (by); the book sets a number (n).
      return a.by != null
        ? `take ${Number(a.by)} more household ${Number(a.by) === 1 ? 'knight' : 'knights'}`
        : `keep ${Number(a.n ?? 0)} household knights`;
    case 'cut_table':
      return `set the table to ${String(a.table ?? 'customary')}`;
    case 'set_drill':
      return `put the men to ${MOTION_DRILL[String(a.level ?? 'none')] ?? 'drill'}`;
    case 'patrol_road':
      return `send knights to patrol the roads of ${county}`;
    case 'hunt_road':
      return `hunt the outlaws on the roads of ${county}`;
    case 'sponsor_train':
      return 'sponsor a merchant train';
    case 'escort_train':
      return 'put a guard on a merchant train';
    case 'raise_toll':
      return 'raise the tolls';
    case 'ask_licence':
      return `ask the king’s licence for a market at ${county}`;
    case 'tallage':
      return `levy a tallage on ${county}`;
    case 'pay_geld':
      return 'pay the king’s geld';
    case 'audit':
      return 'have the accounts gone over';
    case 'dismiss_officer':
      return `dismiss the ${String(a.office ?? 'steward')}`;
    case 'riot':
      return `the riot in ${county}`;
    // The kinds the other books and the docket table (matters epic A1.7):
    // never again "prisoner fate" with no prisoner and no fate.
    case 'prisoner_fate':
      return `decide the fate of ${String(a.name ?? 'a prisoner')}: ${words(String(a.fate ?? 'a fate'))}`;
    case 'press_claim':
      return `press the claim upon ${String(a.def_name ?? 'a rival')}`;
    case 'press_independence':
      return `renounce the oath to ${String(a.def_name ?? 'the liege')}`;
    case 'press_case':
      return `bring ${String(a.doer_name ?? 'the accused')} to answer for ${String(a.matter ?? 'a wrong')}`;
    case 'pardon_case':
      return `pardon ${String(a.name ?? 'the accused')} of ${String(a.matter ?? 'the charge')}`;
    case 'release_sentence':
      return `release ${String(a.name ?? 'a prisoner')} from the gaol`;
    case 'answer_instrument':
      return `answer ${String(a.from_name ?? 'a letter')}: ${words(String(a.choice ?? 'an answer'))}`;
    case 'answer_petition':
      return `${a.choice === 'refuse' ? 'refuse' : 'grant'} ${String(a.name ?? 'a petitioner')}’s petition`;
    case 'settle_feud':
      return `command an end to ${String(a.name ?? 'a')}’s quarrel`;
    case 'succession_clause':
      return `decide whether ${String(a.name ?? 'the child')} stands in the succession ${a.clause === 'full' ? 'by age' : 'behind the trueborn'}`;
    default:
      return words(m.kind);
  }
}
