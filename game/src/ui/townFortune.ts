import type { TownsFortune } from '../net/BackendAPI';

/**
 * A TOWN'S FORTUNE IN WORDS (the Towns book; user 11-15: the book says WHY a town grows or
 * shrinks). db/town_growth.py stamps, once a month, a state (THRIVING / HOLDING / FAILING) and the
 * short reason keys it weighed; this turns them into one calm line in the book's voice. Fixed UI
 * wording (narration, never a soul's speech); no numbers.
 *
 * The main cause comes first: a failing town names what fails it, worst first; a town holding its
 * own names what holds it back, then the one thing in its favour; a thriving town names its goods,
 * then the one thing against it. A key this table does not know is passed over, never guessed at.
 */

/** The state as a plain word (the page) and as a short one (the list). */
export const FORTUNE_WORD: Record<TownsFortune['state'], { page: string; list: string }> = {
  THRIVING: { page: 'Thriving', list: 'thriving' },
  HOLDING: { page: 'Holding its own', list: 'holding' },
  FAILING: { page: 'Failing', list: 'failing' },
};

/** What tells against a town, in the order they weigh: first what fails it outright (the county at
 *  war, hunger, uproar, the roads, empty purses), then its own knocks, then what only holds it back. */
const ILLS: [string, string][] = [
  ['siege', 'the enemy is in the county'],
  ['occupied', 'the enemy holds the county'],
  ['ravaged', 'a host has lately ravaged the county'],
  ['hungry', 'its folk go hungry'],
  ['riot', 'its streets are in uproar'],
  ['thieving', 'want has turned men to thieving'],
  ['bandits', 'bandits hold the roads'],
  ['poor', 'its purses are empty'],
  ['blockade', 'its harbour is blockaded'],
  ['burnt_quarter', 'the folk of its burnt quarter still sleep under other roofs'],
  ['lean', 'bread is dear'],
  ['grumbling', 'there is grumbling in its streets'],
  ['no_comforts', 'few can afford any comfort'],
  ['refused_liberty', 'a charter you refused still rankles'],
  ['reeve_overruled', 'the reeve you overruled is not forgotten'],
];

/** What brings it trade, the weightiest first. */
const TRADE: [string, string][] = [
  ['trade_road', 'the king’s road brings trade'],
  ['port', 'ships put in at its quay'],
  ['fair', 'its fair draws buyers from afar'],
  ['market', 'its market draws the country round'],
  ['river', 'the river carries its goods'],
  ['merchants', 'its own merchants trade abroad'],
  ['coast', 'the sea is at its door'],
];

/** "a", "a and b", "a, b and c". */
const joinList = (xs: string[]): string =>
  xs.length <= 1 ? (xs[0] ?? '') : `${xs.slice(0, -1).join(', ')} and ${xs[xs.length - 1]}`;

const cap = (s: string): string => (s ? s[0].toUpperCase() + s.slice(1) : s);

/** The sentence after the state word ('' when the stamp carried no reason it can word). */
export function fortuneSentence(f: TownsFortune): string {
  const has = new Set(f.reasons ?? []);
  const ills = ILLS.filter(([k]) => has.has(k)).map(([, w]) => w);
  const trade = TRADE.filter(([k]) => has.has(k)).map(([, w]) => w);
  const adj = [has.has('fed') ? 'fed' : '', has.has('quiet') ? 'quiet' : ''].filter(Boolean);
  const purse = has.has('purse') ? (has.has('comforts') ? 'with coin to spare' : 'with coin enough') : '';

  let s = '';
  if (f.state === 'FAILING') {
    s = joinList(ills.slice(0, 3));
  } else if (f.state === 'HOLDING') {
    // what holds it back, then the one thing in its favour
    const good = trade[0] ?? (adj.length ? `it is ${adj.join(' and ')}` : purse ? 'its folk have coin enough' : '');
    s = joinList(ills.slice(0, 2));
    if (s && good) s += `, though ${good}`;
    else if (!s) s = good;
  } else {
    // its goods (fed and quiet, the purse, then up to two of its trades), then the one thing against it
    const lead = [adj.join(' and '), purse].filter(Boolean).join(', ');
    const tr = joinList(trade.slice(0, 2));
    s = lead && tr ? `${lead}, and ${tr}` : lead || tr;
    if (s && ills.length) s += `, though ${ills[0]}`;
    else if (!s) s = ills[0] ?? '';
  }
  return s ? `${cap(s)}.` : '';
}

/** What the state means for its houses, said only where it shows: a failing town raises none and
 *  lets the long-empty ones fall (town_growth._settlers / _decay). */
export function fortuneNote(f: TownsFortune): string {
  return f.state === 'FAILING' ? 'While it fails, no house is raised, and those left empty fall in time.' : '';
}
