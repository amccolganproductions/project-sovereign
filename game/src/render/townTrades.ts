import type { LayoutBuilding } from '../net/BackendAPI';

/**
 * WHAT A TOWN'S BUILDING IS FOR (Living Towns WP-F) — the ONE reading of a
 * settlement slot that the hanging signs (render/townSigns.ts), the names in
 * the air (ui/TownLabels.ts), the town's directory (ui/TownDirectory.ts) and
 * the building menu's counter gate (SettlementTier.looksLikeShop) all ask, so
 * they cannot disagree about which buildings work and what each one shows.
 *
 * Read from the slot's KIND (`slotKind`: the server's charter subcategory,
 * sent as `kind` since Living Towns WP-J, else the slot's NAME) and its
 * district — never from its title, so a shop called "Dewi's" or "The Old
 * Crank" keeps its sign and its counter. A slot is named either by the catalog
 * (`Blacksmith`, `Tavern`) or by the charter (`Blacksmith Forge`, `Tavern #2`,
 * `The Cozy Inn`, `Fletcher & Bowyer Shop`), and a holy building by its
 * county's faith (`Parish Church`, `Hof`, `Synagogue` — religion_catalog's
 * `buildings` table). The rules run most particular first.
 */

/** The emblems the one atlas paints (render/townSigns.ts draws each). */
export type Emblem =
  | 'anvil' | 'loaf' | 'alebush' | 'tankard' | 'shears' | 'boot' | 'fish' | 'horseshoe'
  | 'key' | 'pestle' | 'scales' | 'hammer' | 'barrel' | 'candle' | 'quill' | 'wheel'
  | 'coin' | 'bed' | 'needle' | 'pot' | 'arrow' | 'skep' | 'sheaf';

export const EMBLEMS: readonly Emblem[] = [
  'anvil', 'loaf', 'alebush', 'tankard', 'shears', 'boot', 'fish', 'horseshoe',
  'key', 'pestle', 'scales', 'hammer', 'barrel', 'candle', 'quill', 'wheel',
  'coin', 'bed', 'needle', 'pot', 'arrow', 'skep', 'sheaf',
];

/** The directory's groups, in the order the card lists them. */
export type TownGroup =
  | 'Market' | 'Food and drink' | 'Crafts' | 'Arms and horses' | 'Lodging'
  | 'Faith' | "The town's business" | 'Health';

export const TOWN_GROUPS: readonly TownGroup[] = [
  'Market', 'Food and drink', 'Crafts', 'Arms and horses', 'Lodging', 'Health',
  "The town's business", 'Faith',
];

/** What hangs by the door: a painted emblem, a plain lettered board (a kind
 *  with no fitting picture), a civic banner, or nothing (a church's own
 *  architecture says what it is; a mill's sails; a hut with no shopfront). */
export type SignKind = 'emblem' | 'lettered' | 'banner' | 'none';

export interface TownTrade {
  /** A working building (shop, craft, venue, civic, faith); false: a dwelling. */
  working: boolean;
  /** The kind in plain words ("Smithy", "Alehouse"), for the directory's line. */
  kind: string;
  group: TownGroup | null;
  sign: SignKind;
  /** The picture, for an emblem sign (and the directory's and the labels'
   *  icon); null for a lettered board, a banner, or nothing. */
  emblem: Emblem | null;
  /** The word a lettered board is painted with ("Glass", "Salt"). */
  word: string | null;
  /** The keeper trades at a counter (the old TRADE_WORDS gate, kept exactly:
   *  a quiet menu gate only, the server's charter subcategory is the truth). */
  counter: boolean;
}

/** Building-name words that suggest a counter (finances M2) — unchanged from
 *  the tier's old TRADE_WORDS, so "Trade at the counter" shows where it did. */
const TRADE_WORDS = [
  'blacksmith', 'smithy', 'forge', 'bakery', 'tavern', 'inn', 'weaver',
  'tanner', 'cooper', 'carpenter', 'jeweler', 'scribe', 'fletcher',
  'glassblower', 'potter', 'brewery', 'stable', 'granary', 'storehouse',
  'fish market', 'market', 'farmstead', 'apiary',
  'tailor', 'draper', 'mercer',
];

interface Rule {
  re: RegExp;
  kind: string;
  group: TownGroup;
  sign: SignKind;
  emblem?: Emblem;
  word?: string;
}

/** The faiths' holy buildings (religion_catalog `buildings`, every faith). */
const FAITH_RE =
  /church|chapel|cathedral|abbey|priory|minster|shrine|monastery|mosque|masjid|musalla|synagogue|mikveh|beth midrash|yeshiva|madrasa|\bhof\b|h[öo]rgr|\bv[ée]\b|bl[óo]t hall|temple|ovoo|spirit tent|ancestor lodge|meeting house|gathering hall|hospice of the perfect|chur post|kapishche|sacred grove|sisterhouse|kirk/i;

/** Most particular first: "Great Merchant Guildhall" is a guildhall, not a
 *  merchant's; "Merchant's Inn" an inn; "Fish Market" not the market square. */
const RULES: Rule[] = [
  { re: /guild ?hall/i, kind: 'Guildhall', group: "The town's business", sign: 'banner' },
  { re: /town hall|city hall|moot ?hall/i, kind: 'Town hall', group: "The town's business", sign: 'banner' },
  { re: /port authority/i, kind: 'Harbour office', group: "The town's business", sign: 'banner' },
  { re: /customs/i, kind: 'Customs house', group: "The town's business", sign: 'banner' },
  { re: /gaol|jail|prison/i, kind: 'Gaol', group: "The town's business", sign: 'emblem', emblem: 'key' },
  { re: /post ?house/i, kind: 'Post house', group: "The town's business", sign: 'emblem', emblem: 'horseshoe' },
  { re: /poor ?house|almshouse/i, kind: 'Poorhouse', group: "The town's business", sign: 'lettered', word: 'Alms' },
  { re: /well ?house/i, kind: 'Well', group: "The town's business", sign: 'none' },
  { re: /academy/i, kind: 'Academy', group: "The town's business", sign: 'emblem', emblem: 'quill' },
  { re: /fish ?market/i, kind: 'Fish market', group: 'Market', sign: 'emblem', emblem: 'fish' },
  { re: /market/i, kind: 'Market square', group: 'Market', sign: 'none' },
  { re: /\bbank\b|money ?changer/i, kind: 'Moneychanger', group: 'Market', sign: 'emblem', emblem: 'coin' },
  { re: /jewel/i, kind: 'Jeweller', group: 'Market', sign: 'emblem', emblem: 'scales' },
  { re: /store ?house|warehouse/i, kind: 'Storehouse', group: 'Market', sign: 'emblem', emblem: 'barrel' },
  { re: /granary/i, kind: 'Granary', group: 'Market', sign: 'emblem', emblem: 'sheaf' },
  { re: /\binn\b|hostel/i, kind: 'Inn', group: 'Lodging', sign: 'emblem', emblem: 'bed' },
  { re: /brothel|stews/i, kind: 'Bawdy house', group: 'Lodging', sign: 'lettered', word: 'Stews' },
  { re: /brew|distill/i, kind: 'Brewhouse', group: 'Food and drink', sign: 'emblem', emblem: 'alebush' },
  { re: /tavern|alehouse/i, kind: 'Alehouse', group: 'Food and drink', sign: 'emblem', emblem: 'tankard' },
  { re: /bak(er|ery|ehouse)/i, kind: 'Bakery', group: 'Food and drink', sign: 'emblem', emblem: 'loaf' },
  { re: /fisher|fishing/i, kind: 'Fisher', group: 'Food and drink', sign: 'emblem', emblem: 'fish' },
  { re: /apiary|bee/i, kind: 'Beekeeper', group: 'Food and drink', sign: 'emblem', emblem: 'skep' },
  { re: /water ?mill/i, kind: 'Watermill', group: 'Food and drink', sign: 'emblem', emblem: 'wheel' },
  { re: /wind ?mill|\bmill\b/i, kind: 'Windmill', group: 'Food and drink', sign: 'none' },
  { re: /chandler|candle/i, kind: 'Chandler', group: 'Crafts', sign: 'emblem', emblem: 'candle' },
  { re: /smith|forge/i, kind: 'Smithy', group: 'Crafts', sign: 'emblem', emblem: 'anvil' },
  { re: /draper/i, kind: 'Draper', group: 'Crafts', sign: 'emblem', emblem: 'needle' },
  { re: /mercer/i, kind: 'Mercer', group: 'Crafts', sign: 'emblem', emblem: 'needle' },
  { re: /weaver|cloth/i, kind: 'Weaver', group: 'Crafts', sign: 'emblem', emblem: 'needle' },
  { re: /tailor|seamst/i, kind: 'Tailor', group: 'Crafts', sign: 'emblem', emblem: 'needle' },
  { re: /tann|cobbler|cordwain|shoe/i, kind: 'Tannery', group: 'Crafts', sign: 'emblem', emblem: 'boot' },
  { re: /cooper/i, kind: 'Cooperage', group: 'Crafts', sign: 'emblem', emblem: 'barrel' },
  { re: /wheelwright|cartwright/i, kind: 'Wheelwright', group: 'Crafts', sign: 'emblem', emblem: 'wheel' },
  { re: /carpent|joiner/i, kind: 'Carpenter', group: 'Crafts', sign: 'emblem', emblem: 'hammer' },
  { re: /mason|stone ?cutter|quarry/i, kind: 'Mason', group: 'Crafts', sign: 'emblem', emblem: 'hammer' },
  { re: /potter/i, kind: 'Potter', group: 'Crafts', sign: 'emblem', emblem: 'pot' },
  { re: /glass/i, kind: 'Glassblower', group: 'Crafts', sign: 'lettered', word: 'Glass' },
  { re: /scribe|scriptor|cartograph/i, kind: 'Scribe', group: 'Crafts', sign: 'emblem', emblem: 'quill' },
  { re: /salt/i, kind: 'Salt pans', group: 'Crafts', sign: 'lettered', word: 'Salt' },
  { re: /boat ?house|dockyard|docks|wharf|pier/i, kind: 'Boatyard', group: 'Crafts', sign: 'lettered', word: 'Boats' },
  { re: /woodcutter/i, kind: 'Woodcutter', group: 'Crafts', sign: 'none' },
  { re: /charcoal/i, kind: 'Charcoal burner', group: 'Crafts', sign: 'none' },
  { re: /hunter/i, kind: 'Hunter', group: 'Crafts', sign: 'none' },
  { re: /shepherd/i, kind: 'Shepherd', group: 'Crafts', sign: 'none' },
  { re: /fletcher|bowyer/i, kind: 'Fletcher', group: 'Arms and horses', sign: 'emblem', emblem: 'arrow' },
  { re: /armou?ry/i, kind: 'Armoury', group: 'Arms and horses', sign: 'emblem', emblem: 'arrow' },
  { re: /stable/i, kind: 'Stables', group: 'Arms and horses', sign: 'emblem', emblem: 'horseshoe' },
  { re: /barracks|guard ?house|training yard/i, kind: 'Guardhouse', group: 'Arms and horses', sign: 'none' },
  { re: /watch ?tower|gatehouse/i, kind: 'The watch', group: 'Arms and horses', sign: 'none' },
  { re: /lighthouse/i, kind: 'Lighthouse', group: "The town's business", sign: 'none' },
  { re: /alchemist|apothecar|herbal/i, kind: 'Apothecary', group: 'Health', sign: 'emblem', emblem: 'pestle' },
  { re: /barber|surgeon|leech/i, kind: 'Barber-surgeon', group: 'Health', sign: 'emblem', emblem: 'shears' },
  { re: /infirmary|hospital|hospice/i, kind: 'Infirmary', group: 'Health', sign: 'emblem', emblem: 'pestle' },
  { re: /bath ?house/i, kind: 'Bathhouse', group: 'Health', sign: 'lettered', word: 'Baths' },
];

/** Plain dwellings, whatever their quarter. */
const DWELLING_RE = /\b(small|big|large) (farm ?)?house\b|farm ?house|farmhouse|farmstead|cottage(?!.*(stone|mason))|^house\b|manor|hall house|croft|dwelling/i;

const DWELLING: TownTrade = {
  working: false, kind: 'Dwelling', group: null, sign: 'none', emblem: null, word: null, counter: false,
};

/** What a building IS: the server's kind, else (an older server, a failed
 *  lookup) the slot's own name, as this classifier always read it. */
export const slotKind = (slot: LayoutBuilding): string => slot.kind || slot.name || '';

/** What a building is CALLED, wherever the player reads it: its own title
 *  ("Dewi's Bakery"), else the slot's name exactly as before. */
export const slotCalled = (slot: LayoutBuilding): string => slot.title || slot.name;

const cache = new WeakMap<LayoutBuilding, TownTrade>();

/** The one answer for a slot (cached per slot object). */
export function townTradeOf(slot: LayoutBuilding): TownTrade {
  const hit = cache.get(slot);
  if (hit) return hit;
  const out = classify(slot);
  cache.set(slot, out);
  return out;
}

function classify(slot: LayoutBuilding): TownTrade {
  // (review B3) a castle's garden is ground, not a business: no label, no directory entry, no sign - nor one the
  // palisade dropped (db/palisade.fit_gardens), which is not there at all
  if (slot.dropped || (slot.fort_lot && slot.shape === 'garden')) return { ...DWELLING, kind: slotKind(slot) };
  const name = slotKind(slot);
  const lower = name.toLowerCase();
  const counter = slot.district !== 'Residential' && TRADE_WORDS.some((w) => lower.includes(w));
  // Holy buildings first, by any faith's name — but a priest's house is a
  // house, and a stonecutter's cottage a workshop.
  if (FAITH_RE.test(name) && !/house\b/i.test(name.replace(/meeting house/i, ''))) {
    return { working: true, kind: 'House of worship', group: 'Faith', sign: 'none', emblem: null, word: null, counter };
  }
  for (const r of RULES) {
    if (r.re.test(name)) {
      return {
        working: true, kind: r.kind, group: r.group, sign: r.sign,
        emblem: r.emblem ?? null, word: r.word ?? null, counter,
      };
    }
  }
  if (DWELLING_RE.test(name) || slot.district === 'Residential') return { ...DWELLING, counter };
  // A working building of a kind nothing above knows: a lettered board with
  // its own first word, never a wrong picture.
  const word = (name.replace(/^the\s+/i, '').split(/[\s#&,]+/)[0] || 'Shop').slice(0, 9);
  return { working: true, kind: name, group: "The town's business", sign: 'lettered', emblem: null, word, counter };
}

/** The menu's counter gate (SettlementTier.looksLikeShop). */
export const looksLikeShop = (slot: LayoutBuilding): boolean => townTradeOf(slot).counter;
