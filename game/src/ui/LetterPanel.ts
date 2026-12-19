import type {
  BackendAPI,
  BetrayPurse,
  FoundLetter,
  LetterBetrayOffer,
  LetterBookEntry,
  LetterFelt,
  LetterFeltMove,
  LetterForm,
  LetterMatterAnswer,
  LetterMatterRow,
  LetterThread,
  LettersBook,
  Matter,
  MatterActResult,
  PendingAnswer,
  PlotInviteCard,
  SellableTarget,
  StatecraftResult,
  TellableDeed,
  VisitOptions,
} from '../net/BackendAPI';
import { dayWords, ordOfYmd } from './span/SpanCalendar';
import { ymdOf } from './CalendarSheet';
import { fmtLSD } from '../core/money';
import { settings } from '../core/settings';
import { blackmailPrices, type BlackmailDeed, type LetterBlackmailView } from '../net/intrigue';
import { ModalFrame } from './ModalFrame';
import type { MatterLetterAnswer } from './MattersWindow';
import { mountEditorWarning } from './editorWarning';
import { deedRowHtml } from './deedRow';
import { emitLettersChanged, openAnswerByLetter, orderWords, ordersSealed } from './orderByLetter';
import { queryMatches, sortByLabel } from './listToolbar';
import { iconSvg } from './icons';
import { fetchOffers, offerIcon, offerNarration, openOfferForm, type OfferItem } from './offerForms';
import { sealSvg, shieldSvg, type ArmsSpec } from './heraldry/index';
import { armsOf, armsTitle, sealArmsOf, titleArmsOf } from './heraldry/armsResolver';

/**
 * THE LETTERS WINDOW (realm statecraft 1.6) — the writing desk's book, drawn
 * in the parley window's own language (the folio: `fo-frame`, the gilt
 * corners, the small-caps kicker over the lozenge rule, rubric names, the
 * serif hand, the wax seal that sends).
 *
 *   LEFT PAGE — the correspondence: pinned "Awaiting your answer" (the one
 *               pending-answers list, diplomacy.pending_for) and "On the
 *               road" (his letters and instruments still riding), then a
 *               thread per correspondent with their face and unread seals.
 *   RIGHT PAGE — the selected thread: personal letters as written pages,
 *               instruments as sealed documents with their answer chips in
 *               place (`tp-chip`s posting {action:'answer'} to
 *               /api/statecraft/act); or THE COMPOSER — a letter (the post's
 *               intents, 2500 characters, the server's light and editor
 *               rules) or an instrument (a hook later phases fill).
 *
 * The public face is unchanged — connect / openCompose / openReader / close —
 * so the desk, the satchel and the room's "Read it" all still open it.
 * openReader reads through the physical door (/api/letter/{id}: held or
 * before him, and light to read by) exactly as before, then shows the letter
 * in its thread when it belongs to his correspondence.
 *
 * The book law: it SHOWS, and the lord may ACT on it, but it never prompts —
 * an answer is a two-step armed chip, its envelope written inline beside it;
 * a redraw keeps both pages' scroll.
 */

const INTENTS = [
  { key: 'news', label: 'News' },
  { key: 'request', label: 'Request' },
  { key: 'warning', label: 'Warning' },
  { key: 'affection', label: 'Affection' },
  { key: 'summons', label: 'Summons' },
  { key: 'proposal', label: 'Proposal' },
] as const;

// Room to breathe (user, 2026-11-03; was 600): a letter is a slow
// conversation to roleplay in. Mirrors post_engine.BODY_MAX.
const BODY_MAX = 2500;
/** Deeds one letter may make known (post_api caps the same). */
const KNOWN_MAX = 3;
/** Answers one letter may carry (db/matter_post.MAX_ANSWERS). */
const MATTERS_MAX = 5;
/** bf1107 F-LETTER-2: how long (ms) a read of the book, the recipients and the docket stands
 *  for the next door opened (the book only while the window stays open). Every act that changes them reads afresh regardless. */
const BOOK_FRESH_MS = 120_000;
const RECIPIENTS_FRESH_MS = 60_000;
const DOCKET_FRESH_MS = 60_000;
const ETA_WORDS = ['', 'a day', 'two days', 'three days', 'four days', 'five days', 'six days', 'a week'];

/** How long a letter rides, from the recipients list's travel_days (user 11-03: "it would be
 *  really nice to know how long it will take to send"). Unknown or no road: say nothing. */
function sendEtaWords(days: number | null | undefined): string {
  if (days === null || days === undefined || days < 0) return '';
  // bf1107 F-LETTER-1 (user 11-06: "5 days to arrive, but 6 days later, they come back? is it
  // 5 days one way?"): the figure is ONE WAY - an answer rides its own road back.
  if (days === 0) return 'reaches them by today’s post, one way';
  return `reaches them in about ${ETA_WORDS[days] ?? `${days} days`}, one way`;
}

/** What "Tell of a match" does, on its button (user 11-03: "no idea what it does or did"). */
const MATCH_TIP =
  'A match you are making names this soul. A party must be told before it binds: choose it here and they learn of it when this letter reaches them; their answer rides back to you.';

/** diplomacy.label_of's mask for a name the lord does not know. */
const UNKNOWN_NAME = 'a name unknown to you';

/** Instrument kinds in the lord's words. The summons is wave 0's; the rest
 *  arrive with the later wave-1 phases — anything unlisted reads as its own
 *  kind, de-underscored. */
const KIND_LABEL: Record<string, string> = {
  letter: 'A letter',
  summons: 'The summons to war',
  peace_offer: 'Terms of peace',
  peace_terms: 'Terms of peace',
  offer_terms: 'Terms of peace',
  match: 'A proposal of marriage',
  propose_match: 'A proposal of marriage',
  alliance: 'An offer of alliance',
  offer_alliance: 'An offer of alliance',
  call_to_arms: 'A call to arms',
  // Realm Statecraft wave 3: the kinds as diplomacy registers them.
  match_offer: 'A proposal of marriage',
  match_reply: 'An answer to a proposal',
  alliance_offer: 'An offer of alliance',
  alliance_reply: 'An answer to an offer of alliance',
  call_reply: 'An answer to a call to arms',
  ransom: 'A ransom demand',
  ransom_demand: 'A ransom demand',
  price_demand: 'Terms for release',
  price_reply: 'An answer on terms of release',
  war_warning: 'A formal war warning',
  war_warning_reply: 'An answer to a war warning',
  war_declaration: 'A declaration of war',
  rising_warning: 'A warning of unrest',
  rising_demand: 'A claimant’s demand',
  liege_bankrupt: 'Word of your liege’s receivership',
  kings_peace: 'The King’s Peace',
  kings_peace_reply: 'An answer to the King’s Peace',
  forged_pretext_caught: 'A forged pretext uncovered',
  recall: 'A recall',
  host_orders: 'Orders to the host',
  envoy: 'An envoy posted',
  // the contract kinds (contracts.CONTRACT_KINDS) - "Service" alone meant nothing (report 213443)
  service: 'An offer of a post',
  concubinage: 'An offer of concubinage',
  fosterage: 'An offer of fosterage',
  proposal: 'A proposal',
  conversion: 'A call to convert',
  betrothal: 'A betrothal',
};

/**
 * THE INSTRUMENT TAB'S HOOK. Wave 1's later phases (peace terms, a match, an
 * alliance, a call to arms, orders, a recall, posting an envoy) set this to
 * draw their composer into `host`; until one does, the tab says only that
 * instruments are drawn up elsewhere. `recipientCid` is the name picked on
 * the letter tab (or null); `done` closes the composer back to the thread.
 */
export type InstrumentComposerHook = (
  host: HTMLElement,
  ctx: { api: BackendAPI; recipientCid: string | null; done: () => void },
) => void;

type ReadLetter = Awaited<ReturnType<BackendAPI['readLetter']>> & {
  refused?: boolean;
  narration?: string;
};

interface Recipient {
  cid: string;
  name: string;
  hint: string;
  role: string;
  /** whole days until it is in their hands (0 = today's post); null = no road */
  travel_days?: number | null;
}

type View =
  | { mode: 'home' }
  | { mode: 'thread'; cid: string; focus: string | null }
  /** An answer with no letter in any thread (the war summons). */
  | { mode: 'pending'; item: PendingAnswer }
  /** A letter outside his correspondence (snooped, or someone else's). */
  | { mode: 'reader'; letterId: string }
  | { mode: 'compose' };

interface Note {
  text: string;
  ok: boolean;
}

type FixtureHost = Window & {
  __lettersFixture?: (payload: LettersBook, opts?: {
    compose?: boolean; cid?: string; focus?: string; answering?: MatterLetterAnswer;
    desk?: { roomId: string; deskId: string; deskName: string }; found?: FoundLetter;
  }) => void;
};

const esc = (s: string | null | undefined): string =>
  String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');

const ico = (name: string, cls = ''): string =>
  `<span class="fo-ico${cls ? ` ${cls}` : ''}" aria-hidden="true">${iconSvg(name)}</span>`;

const cap = (s: string): string => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);

const corners = (): string =>
  `<span class="fo-corner fo-corner-l" aria-hidden="true">${iconSvg('flourish')}</span>` +
  `<span class="fo-corner fo-corner-r" aria-hidden="true">${iconSvg('flourish')}</span>`;

export function kindLabel(kind: string): string {
  if (KIND_LABEL[kind]) return KIND_LABEL[kind];
  const words = kind.replace(/_/g, ' ').trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : 'A sealed instrument';
}

/** THE ANSWER CHIPS of one pending answer — the Letters window's renderer,
 *  shared with the Span's Chronicle ("Awaiting your answer"). Each chip is
 *  a `tp-chip` with data-act="answer", data-inst and data-choice; a press
 *  goes through armAnswerChip before it answers. */
export function answerChipsHtml(p: PendingAnswer): string {
  return `<div class="lw-answers tp-chips">${p.answers
    .map(
      (a) =>
        `<button type="button" class="tp-chip lw-answer" data-act="answer" data-inst="${esc(p.inst_id)}" data-choice="${esc(a.id)}">${esc(a.label)}</button>`,
    )
    .join('')}</div>`;
}

/** A PLOT INVITATION's card on its letter (C5, plot_schemes.letter_invite_cards):
 *  what is asked, in plain words, and the answer chips (Join / Back it /
 *  Refuse / Inform on them) with any why-not; once answered, that the answer
 *  rides. Each chip is a two-step (data-act="plot-answer"). */
export function plotInviteHtml(c: PlotInviteCard, letterId: string): string {
  const nm = (n: { name: string; known: boolean } | null | undefined, f: string): string =>
    n && n.known && n.name ? n.name : f;
  const leader = nm(c.leader, 'The writer');
  const tgt = nm(c.target, 'someone unknown to you');
  const aim = c.aim_label ? ` (${c.aim_label.toLowerCase()})` : '';
  const ask = c.offered_role === 'recruit'
    ? `${leader} would have you join a scheme against ${tgt}${aim}${c.offered_job_label ? `, taking this part: ${c.offered_job_label.toLowerCase()}` : ''}.`
    : `${leader} would have you lend your name, quietly, to a scheme against ${tgt}${aim}.`;
  let html = `<div class="lw-plotinv"><div class="lw-plotask">${ico('sneak')}<span>${esc(ask)}</span></div>`;
  if (c.state === 'reply_riding') {
    html += '<div class="lw-aside">Your answer rides to them. You are not counted in until it is read.</div>';
  } else if (c.choices.length) {
    html += '<div class="lw-answers tp-chips">' + c.choices.map((ch) =>
      `<button type="button" class="tp-chip lw-answer${ch.id === 'report' ? ' pmw-warn' : ''}" data-act="plot-answer" data-letter="${esc(letterId)}" data-plot="${esc(c.plot_id)}" data-choice="${esc(ch.id)}"` +
      `${ch.enabled ? '' : ` disabled title="${esc(ch.why_not)}"`}>${esc(ch.label)}</button>`).join('') + '</div>';
    const off = c.choices.filter((ch) => !ch.enabled && ch.why_not);
    if (off.length) html += off.map((ch) => `<div class="lw-aside">${esc(`${ch.label}: ${ch.why_not}`)}</div>`).join('');
    html += '<div class="lw-aside">Your answer rides back to them by letter. To inform on them sends word to their quarry, or to those who would act on it.</div>';
  }
  return html + '</div>';
}

/** What became of a demand, in words (the letter's card once it is answered). */
const BM_STATE: Record<string, string> = {
  reply_in_flight: 'Your answer rides to them. Nothing is paid or told until it reaches them.',
  complied: 'You yielded to it.',
  refused: 'You refused it.',
  lapsed: 'It lapsed unanswered.',
};
const BM_SENT_STATE: Record<string, string> = {
  in_flight: 'Your demand is on the road to them.',
  open: 'It has reached them. Their answer has yet to come.',
  reply_in_flight: 'Their answer is on the road to you.',
  complied: 'They yielded to it.',
  refused: 'They refused it, and what you knew went to those it would hurt most.',
  lapsed: 'It lapsed: the letter never reached them, or they never answered.',
};

/** A BLACKMAIL letter's card (C7, blackmail.letter_view), once it is read:
 *  the demand's terms - the instrument's own third-person words, never a
 *  voice - and, while it stands open, Comply / Refuse (two steps each, the
 *  first greyed with its why when he cannot meet it). His own demand shows
 *  how it stands; an answer to his shows its terms. A sealed letter carries
 *  no card at all. */
export function blackmailCardHtml(v: LetterBlackmailView, letterId: string, dueText = '', body = ''): string {
  // The instrument's body IS its terms: said once on the page, not twice.
  const said = !!v.terms && body.replace(/\s+/g, ' ').includes(v.terms.replace(/\s+/g, ' ').trim());
  let html = '<div class="lw-plotinv lw-bm">' +
    (said ? '' : `<div class="lw-plotask">${ico('pry')}<span>${esc(v.terms)}</span></div>`);
  if (v.kind === 'demand') {
    if (v.status === 'open') {
      const off = v.can_comply ? '' : ` disabled title="${esc(v.why_cannot || 'You cannot meet it.')}"`;
      html += '<div class="lw-answers tp-chips">' +
        `<button type="button" class="tp-chip lw-answer" data-act="bm-answer" data-letter="${esc(letterId)}" data-choice="comply"${off}>Comply</button>` +
        `<button type="button" class="tp-chip lw-answer pmw-warn" data-act="bm-answer" data-letter="${esc(letterId)}" data-choice="refuse">Refuse</button>` +
        '</div>';
      if (!v.can_comply) html += `<div class="lw-aside">${esc(`Comply: ${v.why_cannot || 'You cannot meet it.'}`)}</div>`;
      html += '<div class="lw-aside">Your answer rides back by letter, under your seal: nothing is paid and nothing told until it reaches them. ' +
        'Refused, they mean to carry what they know to those it would hurt most' +
        (dueText ? `, and left unanswered past ${esc(dueText)} it counts as refused.` : '; left unanswered, it counts as refused in the end.') +
        ' It waits in Before You as well.</div>';
    } else if (v.status && BM_STATE[v.status]) {
      html += `<div class="lw-aside">${esc(BM_STATE[v.status])}</div>`;
    }
  } else if (v.kind === 'demand_sent') {
    const st = v.status ? BM_SENT_STATE[v.status] : '';
    if (st) html += `<div class="lw-aside">${esc(st)}</div>`;
  }
  return html + '</div>';
}

/** What became of a traitor's offer once it was answered (C8). */
const BO_STATE: Record<string, string> = {
  paying: 'Your silver rides to them with your letter.',
  paid: 'You paid what they asked.',
  spurned: 'You let it lie.',
  exposed: 'You sent word of the treachery to the one it was meant to hurt.',
  over: 'The offer no longer stands.',
};

/** A TRAITOR'S OFFER (C8, plot_betray.offer_letter_view), once it is read:
 *  what he asks and whose secrets; while it stands, three chips - pay the
 *  price, let it lie, or send the proof of his treachery to the lord he
 *  betrays (two steps each; pay greyed with its why when the purse is short
 *  or the seller is gone). Nothing is revealed at the paying: what was sold
 *  rides back as a letter. The words above it are the seller's own. */
export function betrayCardHtml(v: LetterBetrayOffer, letterId: string): string {
  if (v.status === 'packet') return '';
  const whose = v.target_known && v.target_name ? `of ${v.target_name}` : 'of one you cannot name';
  const price = fmtLSD(v.price_d);
  let html = '<div class="lw-plotinv lw-bm lw-bo">' +
    `<div class="lw-plotask">${ico('pry')}<span>${esc(`They would sell you what they know ${whose}, for ${price}.`)}</span></div>`;
  if (v.status === 'open' || !v.status) {
    // He chooses the purse each time he sends coin (user ruling): one Send per
    // purse, each greyed with its own why. An older card with no purses says
    // nothing of them, and the server's own purse rule pays.
    const purses: [BetrayPurse | '', string][] = v.purses
      ? [['privy', 'from your purse'], ['treasury', 'from the treasury']]
      : [['', '']];
    const whys: string[] = [];
    html += '<div class="lw-answers tp-chips">';
    for (const [key, from] of purses) {
      const p = key ? v.purses?.[key] : { can: v.can_pay !== false, why: v.why_cannot_pay ?? '' };
      const can = !!p?.can;
      const label = `Send ${price}${from ? ` ${from}` : ''}`;
      if (!can && p?.why) whys.push(`${cap(label)}: ${p.why}`);
      html += `<button type="button" class="tp-chip lw-answer" data-act="bo-answer" data-letter="${esc(letterId)}" data-choice="pay" data-purse="${key}"` +
        `${can ? '' : ` disabled title="${esc(p?.why || 'You cannot pay it.')}"`}>${esc(label)}</button>`;
    }
    html +=
      `<button type="button" class="tp-chip lw-answer" data-act="bo-answer" data-letter="${esc(letterId)}" data-choice="spurn">Spurn</button>` +
      `<button type="button" class="tp-chip lw-answer pmw-warn" data-act="bo-answer" data-letter="${esc(letterId)}" data-choice="expose">Expose to their lord</button>` +
      '</div>';
    for (const w of whys) html += `<div class="lw-aside">${esc(w)}</div>`;
    html += '<div class="lw-aside">' + esc(
      (v.preview_only ? 'What they sell stays in their hands until it is paid for; paid, it comes back to you by their courier. ' : '') +
      'The silver leaves the purse you choose when your letter is sealed, rides with your rider, and is theirs when it reaches them; ' +
      'if the letter comes back, so does the silver. ' +
      'Exposed, the proof of the sale goes under your seal to the one it betrays.') + '</div>';
  } else if (v.status && BO_STATE[v.status]) {
    html += `<div class="lw-aside">${esc(BO_STATE[v.status])}</div>`;
  }
  return html + '</div>';
}

/** plot_betray's refusal keys for an answer, in words. */
const BO_REFUSAL: Record<string, string> = {
  cannot_pay: 'That purse does not hold what they ask.',
  not_an_offer: 'There is nothing in it to answer.',
  no_letter: 'Your rider could not be sent just now.',
  bad_choice: 'That is no answer to it.',
};

/** plot_betray's refusal keys for a sale, in words. */
const SELL_REFUSAL: Record<string, string> = {
  no_target: 'There is no one left to sell.',
  nothing_to_sell: 'You hold nothing of theirs worth selling now.',
  no_letter: 'The letter could not be sealed just now.',
};

/** The answer's two-step: the first press arms the chip for six seconds and
 *  returns false; a press on an armed chip returns true (answer it). */
export function armAnswerChip(el: HTMLElement): boolean {
  if (el.dataset.armed === '1') return true;
  const label = el.textContent ?? '';
  el.dataset.armed = '1';
  el.classList.add('armed');
  el.textContent = 'Again to seal it';
  window.setTimeout(() => {
    if (!el.isConnected) return;
    el.dataset.armed = '';
    el.classList.remove('armed');
    el.textContent = label;
  }, 6000);
  return false;
}

/** A sellable soul in words: what the lord has on them. */
function sellWhat(t: SellableTarget): string {
  const n = t.secrets;
  const sec = n === 1 ? 'a secret' : n > 1 ? `${n === 2 ? 'two' : 'three'} secrets` : '';
  const what = [sec, t.intel ? 'the figures of their house' : ''].filter(Boolean).join(' and ');
  return `${t.target_name}: ${what || 'what you know'}`;
}

/** The prices he may ask (plot_betray clamps 24..180d): below, at and above
 *  what such knowledge fetches. */
function sellPrices(fair: number): [number, string][] {
  const clamp = (x: number): number => Math.max(24, Math.min(180, Math.round(x)));
  const out: [number, string][] = [];
  for (const [p, l] of [[fair * 0.5, 'cheaply, to be sure of a buyer'], [fair, 'what it fetches'], [fair * 1.5, 'dearly']] as [number, string][]) {
    const c = clamp(p);
    if (!out.some(([q]) => q === c)) out.push([c, l]);
  }
  return out;
}

function intentLabel(intent: string): string {
  return INTENTS.find((i) => i.key === intent)?.label ?? '';
}

/** A python date ordinal as "3 March 1067" (the economy book's reckoning). */
function dateText(ord: number | null | undefined): string {
  if (ord == null || !Number.isFinite(ord) || ord <= 0) return '';
  const d = new Date(Date.UTC(1970, 0, 1) + (ord - 719163) * 86_400_000);
  const months = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August',
    'September', 'October', 'November', 'December'];
  return `${d.getUTCDate()} ${months[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
}

const TITLE_NOUN = /^(the\s+)?(empire|kingdom|duchy|county|earldom|barony|march|principality|lordship)\s+of\s+/i;

/** The seal's letter: the first of the title's PLACE ("Earldom of Aldmere"
 *  seals with A), else of the name. '' for a masked or lowercase label
 *  ("your liege", a name unknown) — the seal then bears the crown's mark. */
/** A seal's drawn size, by its class (folio.css .lw-wax*). */
function sealPx(size: string): number {
  return size === 'sm' ? 28 : size === 'lg' ? 58 : 40;
}

/** The legend round a large seal: SIGILLVM and the title's place. */
function sealLegend(title: string, name: string): string {
  const src = (title ? title.replace(TITLE_NOUN, '') : name === UNKNOWN_NAME ? '' : name).trim();
  return src ? `Sigillum ${src}` : '';
}

function sealInitial(title: string, name: string): string {
  const src = (title ? title.replace(TITLE_NOUN, '') : name === UNKNOWN_NAME ? '' : name).trim();
  const c = src.charAt(0);
  return c && c === c.toUpperCase() && c !== c.toLowerCase() ? c : '';
}

/** The seal's face as markup: its letter, or the sceptre when it has none. */
export function sealFace(title: string, name: string): string {
  const c = sealInitial(title, name);
  return c ? esc(c) : iconSvg('sceptre');
}

/** "Earldom of Aldmere" reads "the Earldom of Aldmere" after "of". */
function titlePhrase(title: string): string {
  return TITLE_NOUN.test(title) && !/^the\s/i.test(title) ? `the ${title}` : title;
}

/** bf1107 F-LETTER-1: an outgoing letter's days left are the road TO them (one way). */
function etaWords(daysLeft: number | null): string {
  if (daysLeft == null) return 'on the road';
  if (daysLeft <= 0) return 'reaches them today';
  if (daysLeft === 1) return 'reaches them tomorrow';
  return `reaches them in ${daysLeft} days`;
}

/** The body's paragraphs (a blank line parts them; db/letter_form.py). */
function paragraphs(body: string): string[] {
  return String(body ?? '')
    .replace(/\r\n?/g, '\n')
    .split(/\n\s*\n/)
    .map((p) => p.replace(/\s+/g, ' ').trim())
    .filter(Boolean);
}

/** The written page: paragraphs, the first opened by a drop capital (CSS
 *  initial-letter on .lw-p-first — it spans two lines and hugs its word,
 *  where the old floated capital stood apart from it). */
function handHtml(body: string): string {
  const ps = paragraphs(body);
  if (!ps.length) return '<p class="lw-p"><span class="lw-blankpage">The page is blank.</span></p>';
  return ps.map((p, i) => `<p class="lw-p${i === 0 ? ' lw-p-first' : ''}">${esc(p)}</p>`).join('');
}

/** A council's minutes as a form (an absent sitting, db/council_cover.py):
 *  the clerk's record of each matter and how the table divided — fixed words,
 *  not anyone's voice. The verbs are the docket's, not the letter's. */
const MINUTE_VERDICT: Record<string, string> = {
  carried: 'Carried', rejected: 'Turned down', tied: 'Evenly divided',
};
function minutesHtml(f: LetterForm): string {
  const date = f.day ? `${f.day} ${f.month} ${f.year}` : '';
  const sat = (f.sat ?? []).filter(Boolean);
  const names = (xs: string[]): string => (xs.length ? xs.map(esc).join(', ') : '—');
  const rows = (f.items ?? [])
    .map((it) => {
      const v = MINUTE_VERDICT[it.verdict] ?? it.verdict;
      const sum = `${it.for.length}–${it.against.length}`;
      return (
        '<div class="lw-fitem">' +
        `<div class="lw-frow lw-fnote"><span class="lw-flabel">${esc(it.motion || it.matter)}</span>` +
        `<span class="lw-fsum">${esc(`${v} ${sum}`)}</span></div>` +
        `<div class="lw-fvotes"><span>For: ${names(it.for)}</span><span>Against: ${names(it.against)}</span>` +
        (it.abstained.length ? `<span>Held their peace: ${names(it.abstained)}</span>` : '') +
        '</div>' +
        (it.effect ? `<div class="lw-fvotes"><span>${esc(it.effect)}</span></div>` : '') +
        '</div>'
      );
    })
    .join('');
  return (
    '<div class="lw-form lw-minutes">' +
    `<div class="lw-fhead">The minutes of the council${f.title ? ` · ${esc(f.title)}` : ''}</div>` +
    (date ? `<div class="lw-fsub">${esc(date)}</div>` : '') +
    (sat.length ? `<div class="lw-fsub">${esc(`At the board: ${sat.join(', ')}`)}</div>` : '') +
    rows +
    '<div class="lw-frow lw-fnet"><span class="lw-flabel">Each matter waits on your seal — below, or in Before You (B)</span><span class="lw-fsum"></span></div>' +
    '</div>'
  );
}

/** An account set down as a form: the clerk's ledger, not anyone's voice. */
function formHtml(f: LetterForm | null | undefined): string {
  if (f && f.kind === 'minutes') return minutesHtml(f);
  if (!f || !Array.isArray(f.lines)) return '';
  let net = 0;
  const rows = f.lines
    .map((l) => {
      const amt = Math.abs(Number(l.amount) || 0);
      if (l.dir === 'in') net += amt;
      else if (l.dir === 'out') net -= amt;
      const sum = l.dir ? `${l.dir === 'out' ? '−' : ''}${esc(fmtLSD(amt))}` : '';
      return (
        `<div class="lw-frow${l.dir ? ` lw-f${l.dir}` : ' lw-fnote'}">` +
        `<span class="lw-flabel">${esc(l.label)}</span><span class="lw-fsum">${sum}</span></div>`
      );
    })
    .join('');
  const head = [f.title, f.house].filter(Boolean).join(' of ');
  return (
    '<div class="lw-form">' +
    `<div class="lw-fhead">The account${head ? ` · ${esc(head)}` : ''}</div>` +
    `<div class="lw-fsub">${esc(`${f.day} ${f.month} ${f.year}`)}</div>` +
    rows +
    `<div class="lw-frow lw-fnet"><span class="lw-flabel">The month comes to</span>` +
    `<span class="lw-fsum">${net < 0 ? '−' : ''}${esc(fmtLSD(Math.abs(net)))}</span></div>` +
    '</div>'
  );
}

/** bf1105 (user 11-04): beneath the lord's own letter, how its reader took it - the line the
 *  parley prints when a heart moves (post_engine.felt_payload words it), tinted like the
 *  parley's notices. In debug (Show rolls / debug dossier) the numbers follow: each feeling
 *  and how far it truly moved, and what held a short move (its bound, or the day's cap). */
function feltHtml(line: string | undefined, tone: string | undefined, felt: LetterFelt | null | undefined): string {
  const t = (line ?? '').trim();
  if (!t) return '';
  let nums = '';
  if ((settings.current.showRolls || settings.current.debugDossier) && felt?.moves?.length) {
    // bf1107 F-LETTER-3 (user 11-05: "I don't get the asked section?"): a move the day's cap
    // held back says so in plain words, not "(asked +1)". Still debug-only.
    // bf1107b P5: and WHICH limit, now the server says (post_engine `why`) - a score already at
    // its bound is not the day's cap. An older record without `why` keeps the general words.
    const held = (m: LetterFeltMove): string => {
      if (m.why === 'bound') return m.asked > 0 ? 'already at its height' : 'already at its depth';
      if (m.why === 'day_cap') return "held at the day's limit";
      if (m.why === 'turn_cap') return "held at the letter's limit";
      return 'held at a limit';
    };
    nums = felt.moves
      .map((m) => `${m.stat} ${m.moved > 0 ? '+' : ''}${m.moved}${m.moved !== m.asked ? ` (${m.asked > 0 ? '+' : ''}${m.asked} asked; ${held(m)})` : ''}`)
      .join(', ');
  }
  const cls = tone === 'good' || tone === 'bad' ? ` lw-felt-${tone}` : '';
  // bf1107 F-LETTER-3 (user 11-05: "formatting problem ... clipping"): one wrapping block under
  // the signature (was a no-wrap flex row that ran off the sheet and under the wax seal)
  return `<div class="lw-felt${cls}"><span class="lw-felt-t">${esc(t)}</span>${nums ? ` <span class="lw-felt-nums">[${esc(nums)}]</span>` : ''}</div>`;
}

/** The closing as a line: it ends on a comma before the name, as the hand
 *  would set it down, unless the writer ended it otherwise. */
/** How many of a letter's matters still wait on the lord (bf1104d, user: "I would like to be
 *  able to see if there is a matter attached to a letter"). A sealed letter's are not sent. */
function openMatters(l: LetterBookEntry): number {
  return (l.matters ?? []).filter((m) => !m.on_road).length;
}

/** The small mark a letter's row wears while a matter in it waits on him. */
const MATTER_MARK = `<span class="lw-mattertag" title="A matter waits on your answer">${ico('lozenge')}</span>`;

function closingLine(c: string): string {
  const t = (c ?? '').trim();
  if (!t) return '';
  return /[,.!?;:]$/.test(t) ? t : `${t},`;
}

/** What the Letters window opens beyond itself (UIOverlay wires it). */
export interface LetterLinks {
  dossier?: (cid: string) => void;
  /** bf1105 (user 11-04): the composer's 'matters to answer' opens the Matters window - its
   *  whole account of each matter - for THIS letter's reader; an answer chosen there is added
   *  to the letter and the composer returns as it was (LetterPanel.resumeCompose). */
  answerInMatters?: (o: { cid: string; name: string; ids: string[] }) => void;
  /** bf1104d (user 11-04): a letter's matter opens in Before You at that very card - its whole
   *  account; an answer chosen there is written to the right soul as any docket answer is. */
  openMatter?: (id: string) => void;
}

export class LetterPanel {
  links: LetterLinks = {};
  /** Set by the later wave-1 phases; see InstrumentComposerHook. */
  static instrumentComposer: InstrumentComposerHook | null = null;

  private readonly modal: ModalFrame;
  private readonly frame: HTMLElement;
  private api: BackendAPI | null = null;
  private pushEvent: (text: string) => void = () => undefined;

  private book: LettersBook | null = null;
  private bookFailed = false;
  private view: View = { mode: 'home' };
  /** The focus last scrolled to — a redraw that keeps it keeps the scroll. */
  private scrolledFor: string | null = null;
  /** Letters read through the physical door this session, by id. */
  private readonly opened = new Map<string, ReadLetter>();
  private readonly notes = new Map<string, Note>();
  private readonly portraitless = new Set<string>();
  private busy = false;
  /** Callers awaiting the next close (whenClosed). */
  private readonly closeWaiters: (() => void)[] = [];
  /** Bumped on every open/close: a late fetch from an old open is dropped. */
  private seq = 0;

  // The composer's draft (kept while the window is open; openCompose resets).
  private recipients: Recipient[] | null = null;
  private recipientsFailed = false;
  private targetCid: string | null = null;
  /** The thread a reply composer is mounted under ('' = a whole-page composer). */
  private splitFor = '';
  /** bf1104 WP-A (user 11-04): matters answered IN this letter - all to its recipient;
   *  nothing happens until it is sealed, and a deferred answer holds when it arrives. */
  private answering: MatterLetterAnswer[] = [];
  /** The open matters whose answer goes to the recipient in hand ('Matters to answer'). */
  private mattersFor: LetterMatterRow[] | null = null;
  private mattersForCid = '';
  private mattersForOpen = false;
  private intent = 'news';
  private draft = '';
  /** The letter's own greeting and closing lines (db/letter_form.py). */
  private greetDraft = '';
  private closeDraft = '';
  /** Make known…: the deeds he may set down, and the ones chosen. */
  private knowable: TellableDeed[] | null = null;
  private knowableFailed = false;
  private knownOpen = false;
  private readonly madeKnown = new Set<string>();
  /** A VISIT (11-05): this letter bids its reader come to the lord ('invite') or
   *  asks leave to go to them ('ask'). What may be proposed is read per recipient
   *  (/api/visits/options); the day the calendar was opened on is kept as a wish
   *  until a recipient is chosen. Days are the server's ordinals. */
  private visitOpen = false;
  private visitMode: 'invite' | 'ask' | null = null;
  private visitOpts: VisitOptions | null = null;
  private visitFor: string | null = null;
  private visitFailed = false;
  private visitDay: number | null = null;
  private visitWantDay: number | null = null;
  private visitStay = 3;
  private visitPurpose: string | null = null;
  /** R11/D3: what hosting them would cost - read per (recipient, stay) when he bids
   *  them come; a warning line when his larder or purse cannot bear it. */
  private visitCostKey = '';
  private visitWarn: '' | 'larder' | 'purse' | 'both' = '';
  /** TELL OF A MATCH (deed reactions P6): the docket's matches - read once
   *  per composer - and the ones this letter carries (instrument ids). A
   *  match goes only to an untold soul of the lord's own side (the docket's
   *  "tell" choices are exactly contracts.letter_ok's souls). */
  private matches: Matter[] | null = null;
  private matchesFailed = false;
  private matchesOpen = false;
  private matchesLoading = false;
  /** bf1107 F-LETTER-2 (reports 112241/112406: opening a letter or pressing Respond fired 6-8
   *  requests that queue behind Kuzu's one lock, 5-12 s each). When each read last landed
   *  (performance.now()), so a door opened moments after another reuses it; and the
   *  composer's matters_for in flight, which the full-docket read waits behind. */
  private bookAt = 0;
  private booksInFlight = 0;
  private recipientsAt = 0;
  /** were the names above read with from_stand (the letter carried an order / an answer)? */
  private recipientsFromStand = false;
  private matchesAt = 0;
  private mattersForP: Promise<void> | null = null;
  private readonly chosenMatches = new Set<string>();
  /** MAKE AN OFFER (Knights U2): the offers that stand to the recipient by
   *  letter (GET /api/offers, eligibility-filtered by the server, which
   *  leaves knighting out of a letter), read once per recipient; and the
   *  offers made from this composer. offers.make sends each one under its
   *  own seal the moment it is confirmed (a courier instrument, or the
   *  petition answered), so none rides in the letter's contract_ids -
   *  contracts.letter_ok carries word only to the lord's OWN side, and the
   *  soul an offer is made to is the other side - and the server has no
   *  door that calls one back. */
  private offers: OfferItem[] | null = null;
  private offersFor: string | null = null;
  private offersFailed = false;
  private offersLoading = false;
  private offersOpen = false;
  private offersSeq = 0;
  /** The offer leaf raised from here (its token, 0 when none): while it is
   *  up it owns the keys, and a second leaf is not raised over it. */
  private offerLeaf = 0;
  private offerLeafSeq = 0;
  /** Bumped by openCompose: an answer that lands after the composer was
   *  reset is told in the log but not listed on the new page. */
  private composeGen = 0;
  private readonly madeOffers: { cid: string; label: string; lines: string[] }[] = [];
  /** PUT A PRICE ON YOUR SILENCE (C7): the secrets he holds on the recipient
   *  (GET /api/letters/leverage, read once per recipient), the one picked and
   *  its price, and the demands sealed from this composer. A demand goes as
   *  its OWN signed letter the moment it is sealed (POST /api/letters/blackmail)
   *  - it never rides inside the letter being written. */
  private bmDeeds: BlackmailDeed[] | null = null;
  private bmFor: string | null = null;
  private bmOpen = false;
  private bmSeq = 0;
  private bmDeed: string | null = null;
  private bmPrice: string | null = null;
  private bmNote: { text: string; ok: boolean } | null = null;
  private readonly madeDemands: { cid: string; line: string }[] = [];
  /** SELL WHAT YOU KNOW (C8): whom he could sell to this recipient (GET
   *  /api/letters/sellable, read once per recipient), the one chosen and the
   *  price asked. Unlike a demand, the sale rides INSIDE the letter being
   *  written: his words are the pitch, and it goes when the letter is sealed. */
  private boTargets: SellableTarget[] | null = null;
  private boFor: string | null = null;
  private boSeq = 0;
  private boOpen = false;
  private boPick: string | null = null;
  private boPrice: number | null = null;
  /** C8: the cards of the traitor's offers he has opened (GET
   *  /api/letters/betray_views), read with the book. */
  private readonly boViews = new Map<string, LetterBetrayOffer>();
  private filter = '';
  private composeTab: 'letter' | 'instrument' = 'letter';
  private bookScope: 'all' | 'desk' | 'satchel' = 'all';
  private deskCtx: { roomId: string; deskId: string; deskName: string } | null = null;
  private loadedScopeKey = '';
  private locFilter: 'all' | 'desk' | 'satchel' | 'unread' = 'all';
  private folderFilter: 'all' | 'incoming' | 'diplomacy' | 'matters' | 'archive' = 'all';
  private threadFilter = '';
  private threadSort: 'newest' | 'oldest' | 'sender' | 'unread' = 'newest';
  /** The standing warning over the page — torn down with the composer, or
   *  its subscription outlives the markup and leaks per open. */
  private editorWarn: { destroy(): void } | null = null;

  constructor(parent: HTMLElement) {
    this.modal = new ModalFrame(parent, { extraClass: 'letter-panel', maxWidth: 1440 });
    this.frame = this.modal.frame;
    this.frame.classList.add('fo-frame', 'lw');
    this.frame.setAttribute('role', 'dialog');
    this.frame.setAttribute('aria-label', 'Letters');
    this.frame.tabIndex = -1;
    // THE BACKDROP AND THE ✕ CLOSE THE MODAL DIRECTLY. The hook fires on ANY
    // close path, so the editor warning's teardown belongs here. (It must NOT
    // call this.close() — ModalFrame.close() is what invokes this.)
    this.modal.onClose(() => {
      this.teardownEditorWarn();
      this.seq++;
      this.bookScope = 'all';
      this.deskCtx = null;
      this.locFilter = 'all';
      this.folderFilter = 'all';
      this.threadFilter = '';
      this.threadSort = 'newest';
      // Whoever waits on the window (the Span's letter wake) hears it close.
      const waiting = this.closeWaiters.splice(0);
      for (const w of waiting) w();
    });
    // One set of delegated listeners: the frame survives every redraw.
    this.frame.addEventListener('click', (e) => this.onClick(e));
    this.frame.addEventListener('input', (e) => this.onInput(e));
    // A face the walls hold no portrait of: the initial disc stands in.
    this.frame.addEventListener(
      'error',
      (e) => {
        const img = e.target as HTMLElement | null;
        if (!(img instanceof HTMLImageElement) || !img.closest('.lw-ring')) return;
        const cid = img.dataset.cid ?? '';
        if (cid) this.portraitless.add(cid);
        const disc = document.createElement('span');
        disc.className = 'lw-disc';
        disc.textContent = img.dataset.initial || '?';
        if (cid && img.dataset.initial !== '?') disc.dataset.arms = cid;
        img.replaceWith(disc);
        const host = disc.closest('.lw-left, .lw-right') as HTMLElement | null;
        if (host) this.hydrateSeals(host);
      },
      true,
    );
    // THE KEYBOARD. Escape closes the window (MenuManager lists .letter-panel
    // as a transient layer, so it does not pause over it); while it is up the
    // window owns the keys — nothing fires in the world beneath a pen.
    window.addEventListener('keydown', (e) => this.onKey(e), true);
    // a matter settled in Before You leaves the letter that brought it: the rows cached
    // at the seal are dropped and the book read again (Argon on bf1104d)
    window.addEventListener('sovereign:matters-changed', () => {
      for (const r of this.opened.values()) {
        if ((r as { matters?: unknown }).matters) delete (r as { matters?: unknown }).matters;
      }
      // bf1107 F-LETTER-2: a docket kept for reuse is stale now
      this.matchesAt = 0;
      if (this.isOpen()) void this.load(this.seq).then(() => this.paint());
    });
    (window as FixtureHost).__lettersFixture = (payload, opts) => this.fixture(payload, opts);
  }

  connect(api: BackendAPI, pushEvent: (text: string) => void): void {
    this.api = api;
    this.pushEvent = pushEvent;
  }

  isOpen(): boolean {
    return this.modal.isOpen();
  }

  close(): void {
    this.modal.close();
  }

  /** bf1105: the reader of the letter set aside while its matters were weighed in the
   *  Matters window ('' = none). */
  private parkedFor = '';

  /** bf1105: back from the Matters window to the letter set aside, exactly as he left it
   *  (words, greeting, closing, answers already attached), with `a` added when he chose an
   *  answer there. An answer for someone else, or no letter set aside, opens a new letter
   *  to its person as before. */
  resumeCompose(a?: MatterLetterAnswer): void {
    const cid = this.parkedFor;
    this.parkedFor = '';
    if (!cid || (a && a.cid !== cid)) {
      if (a) this.openCompose({ to: a.cid, answering: a });
      return;
    }
    if (!this.isOpen()) {
      this.mattersForCid = '';   // the docket has moved: read the reader's matters afresh
      this.mattersFor = null;
      this.begin({ mode: 'compose' });
    }
    if (a) this.addAnswer(a);
  }

  /** Is a letter set aside for the Matters window (to `cid`, or to anyone)? */
  isParked(cid?: string): boolean {
    return !!this.parkedFor && (!cid || this.parkedFor === cid);
  }

  /** Resolves when the window next closes, by any path (✕, backdrop,
   *  Escape, code); at once when it is not open. The Span's letter wake
   *  waits on this: the days turn on when the lord sets the letter down. */
  whenClosed(): Promise<void> {
    if (!this.isOpen()) return Promise.resolve();
    return new Promise((resolve) => this.closeWaiters.push(resolve));
  }

  private resetScope(scope: 'all' | 'desk' | 'satchel' = 'all', desk: { roomId: string; deskId: string; deskName: string } | null = null): void {
    this.bookScope = scope; this.deskCtx = desk;
    this.locFilter = 'all'; this.folderFilter = 'all'; this.threadFilter = ''; this.threadSort = 'newest';
  }

  /** Open on the correspondence (no thread chosen) — the door the Span's
   *  "while you are away" ledger uses. */
  openHome(): void { if (!this.api) return; this.resetScope(); this.begin({ mode: 'home' }); }

  openDesk(ctx: { roomId: string; deskId: string; deskName: string }): void {
    if (!this.api) return; this.resetScope('desk', ctx); this.begin({ mode: 'home' });
  }

  openCarried(): void { if (!this.api) return; this.resetScope('satchel'); this.begin({ mode: 'home' }); }

  /** Open on one answer awaited (an instrument by id): in its thread when
   *  it has a letter there, else on its own page — the same resolution as
   *  a click on its row under "Awaiting your answer". */
  openPending(instId: string): void {
    if (!this.api) return;
    this.resetScope();
    const mine = this.begin({ mode: 'home' }, true);   // bf1107 F-LETTER-2: one book read, below
    void (async () => {
      await this.load(mine);
      if (mine !== this.seq) return;
      if (this.showPending(instId)) this.paint();
    })();
  }

  /** Point the view at a pending answer; false when it is not (or no longer) awaited. */
  private showPending(instId: string): boolean {
    const item = this.pendingFor(instId) as (PendingAnswer & { letter_id?: string; unread?: boolean }) | null;
    const match = (l: LetterBookEntry): boolean => l.instrument_id === instId || (!!item?.letter_id && l.id === item.letter_id);
    const t = this.book?.threads.find((x) => x.letters.some(match));
    const letter = t?.letters.find(match);
    if (t && letter) {
      this.view = { mode: 'thread', cid: t.cid, focus: letter.id };
      return true;
    }
    if (!item) return false;
    if (item.unread && item.letter_id) { this.openSealed(item.letter_id); return false; }
    if (item.unread) return false;
    this.view = { mode: 'pending', item };
    return true;
  }

  /** Drop the warning's subscription. Idempotent. */
  private teardownEditorWarn(): void {
    this.editorWarn?.destroy();
    this.editorWarn = null;
  }

  private onKey(e: KeyboardEvent): void {
    if (!this.isOpen()) return;
    const body = document.body.classList;
    // The pause menu and the Controls page sit above every panel: theirs.
    if (body.contains('menu-open') || body.contains('controls-open')) return;
    // An offer leaf raised from the composer sits above the window: its own
    // handler takes the keys (Escape closes the leaf, not the letter).
    if (this.offerLeaf) return;
    // A book opened OVER the letter (Before You from "See it in Before You", a dossier)
    // takes the key: Escape closes it, not the letter beneath (Argon on bf1104d).
    const _veil = document.querySelector<HTMLElement>('.char-card-veil');
    if (_veil && _veil.style.display !== 'none') return;
    for (let n = this.modal.root.nextElementSibling; n; n = n.nextElementSibling) {
      if (n.classList.contains('fw-panel') && (n as HTMLElement).style.display !== 'none') return;
    }
    if ([...document.querySelectorAll<HTMLElement>('.ctx-menu, .radial-menu')].some((m) => m.style.display !== 'none')) return;
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopImmediatePropagation();
      this.close();
      return;
    }
    if (/^F\d+$/.test(e.key)) return;
    const t = e.target as HTMLElement | null;
    const typing = !!t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable);
    if (!typing && e.key === '?') return;
    // The default still runs: a typed letter still lands on the page.
    e.stopImmediatePropagation();
  }

  // -------------------------------------------------------------------------
  // The doors
  // -------------------------------------------------------------------------

  /** The composer. `to` names the recipient and `contract` a match the letter
   *  carries (Before You's "Write to …": deed reactions P6). */
  openCompose(o?: { to?: string; contract?: string; answering?: MatterLetterAnswer; visitIso?: string }): void {
    if (!this.api) return;
    if (!this.isOpen()) {
      this.bookScope = 'all';
      this.deskCtx = null;
    }
    // a visit belongs to the letter it was set beside; a fresh page starts without one,
    // unless the calendar opened it on a day ("Invite someone on this day")
    this.resetVisit();
    if (o?.visitIso) {
      const v = ymdOf(o.visitIso);
      if (v) {
        this.visitWantDay = ordOfYmd(v);
        this.visitOpen = true;
      }
    }
    // A second answer to the soul already in hand joins the open letter (two matters for
    // the same steward ride one page) rather than tearing it up.
    if (o?.answering && this.isOpen() && this.view.mode === 'compose' && this.targetCid === o.answering.cid) {
      // (an order from a book opened over the letter: the letter comes back to the top)
      this.modal.root.parentElement?.appendChild(this.modal.root);
      this.modal.root.style.zIndex = '';
      this.addAnswer(o.answering);
      return;
    }
    // bf1107 H-REQ-3: "Write" from the dossier of the soul whose letter is already on the
    // page keeps that page (his words are not torn up); the window comes back to the top.
    if (o?.to && !o.answering && !o.contract && !o.visitIso && this.isOpen()
        && this.view.mode === 'compose' && this.targetCid === o.to) {
      this.modal.root.parentElement?.appendChild(this.modal.root);
      this.modal.root.style.zIndex = '';
      return;
    }
    this.targetCid = o?.to ?? o?.answering?.cid ?? null;
    this.intent = 'news';
    this.draft = '';
    this.answering = [];
    this.mattersFor = null;
    this.mattersForCid = '';
    this.mattersForOpen = false;
    if (o?.answering) {
      this.answering = [o.answering];
      this.draft = o.answering.prefill || '';
    }
    this.greetDraft = '';
    this.closeDraft = '';
    if (o?.answering?.prefill) this.fillCourtesies();
    this.madeKnown.clear();
    this.knownOpen = false;
    this.knowable = null;      // what he knows may have grown since
    this.chosenMatches.clear();
    // the docket may have moved since - but one read moments ago stands (bf1107 F-LETTER-2: the
    // full /api/matters scan ran again beside matters_for on every Respond). Sending a letter, an
    // offer, or a matter settled elsewhere (sovereign:matters-changed) drops it outright.
    if (performance.now() - this.matchesAt > DOCKET_FRESH_MS) this.matches = null;
    this.matchesOpen = false;
    if (o?.contract) {
      this.chosenMatches.add(o.contract);
      this.matchesOpen = true;
    }
    // what may be offered is read afresh for this composer
    this.resetComposeOffers();
    this.filter = '';
    this.composeTab = 'letter';
    this.notes.delete('send');
    this.begin({ mode: 'compose' });
    if (o?.contract) void this.loadMatches();
  }

  /** Drop what the composer knew of offers: the list read for a recipient
   *  and the offers already sent beside this letter. Every door to a NEW
   *  letter calls it (openCompose, a sealed send, "Write to them") - else an
   *  offer sent beside the last letter showed as "Sent already" on the next
   *  one (R4 N3). An answer still in flight is told in the log only. */
  private resetComposeOffers(): void {
    this.offers = null;
    this.offersFor = null;
    this.offersFailed = false;
    this.offersOpen = false;
    this.madeOffers.length = 0;
    // C7: a demand sealed beside the last letter is not this letter's
    this.bmDeeds = null;
    this.bmFor = null;
    this.bmOpen = false;
    this.bmDeed = null;
    this.bmPrice = null;
    this.bmNote = null;
    this.madeDemands.length = 0;
    // C8: a sale chosen for the last letter is not this letter's
    this.boTargets = null;
    this.boFor = null;
    this.boOpen = false;
    this.boPick = null;
    this.boPrice = null;
    this.composeGen++;
  }

  openReader(letterId: string, scope?: 'satchel' | 'desk' | 'all'): void {
    if (!this.api) return;
    if (scope) {
      this.bookScope = scope;
      if (scope !== 'desk') this.deskCtx = null;
    } else if (!this.isOpen()) {
      this.bookScope = 'all';
      this.deskCtx = null;
    }
    const mine = this.begin({ mode: 'reader', letterId }, true);   // bf1107 F-LETTER-2: the seal first, then one book read
    void (async () => {
      await this.readThrough(letterId);
      if (mine !== this.seq) return;
      this.placeReader(letterId);
      this.paint();
      // Read, it is no longer unopened: the thread's seal count follows.
      void this.load(mine);
    })();
  }

  /** CASES C6b: a letter found in a search of another's chamber, as the search read it
   *  (POST /api/cases/search/letter: /api/letter/{id} would refuse a letter in another's
   *  keeping, and mark it read). Drawn as any letter not his: the reader's page. */
  openFound(r: FoundLetter): void {
    if (!this.api) return;
    this.bookScope = 'all';
    this.deskCtx = null;
    const mine = this.begin({ mode: 'reader', letterId: r.id }, true);
    this.opened.set(r.id, { ...r, intent: '', state: '', returned: false, yours: false });
    this.notes.delete(r.id);
    this.paint();
    void this.load(mine);
  }

  /** The window on a letter's thread with the letter still SEALED: the lord breaks the seal
   *  himself (report 20261104-002038: a span's letter 'just popped open'). Falls back to the
   *  reader when the letter is in no thread. */
  openSealed(letterId: string): void {
    if (!this.api) return;
    this.bookScope = 'all';
    this.deskCtx = null;
    this.bookAt = 0;
    const mine = this.begin({ mode: 'reader', letterId }, true);   // bf1107 F-LETTER-2: one book read, below
    void (async () => {
      await this.load(mine);
      if (mine !== this.seq) return;
      if (!this.threadOf(letterId)) {
        this.openReader(letterId);
        return;
      }
      this.placeReader(letterId);
      this.scrolledFor = null;
      this.paint();
    })();
  }

  /** Show the window on a view and fetch the book (and the names, for the pen).
   *  bf1107 F-LETTER-2: `noBook` when the caller reads the book itself right after (the
   *  reader: it breaks the seal first, then reads the book once); a book read moments ago
   *  stands for a composer opened from it (Respond / Reply), and the names likewise. */
  private begin(view: View, noBook = false): number {
    const fresh = !this.isOpen();
    if (fresh) {
      this.opened.clear();
      this.notes.clear();
      this.locFilter = 'all';
      this.folderFilter = 'all';
      this.threadFilter = '';
      this.threadSort = 'newest';
    }
    this.view = view;
    this.scrolledFor = null;
    // To the top of the books (bf1104c, reports 172324/172441/173107): the
    // books share z 70 and the last in the DOM wins, so a letter opened from
    // the Council's matter ("Set a new day") lay under the Council. And a
    // dossier opened earlier may have stepped this window down (inline z 44,
    // UIOverlay's dossier) - a letter the player asks for is never under the
    // Span or another book.
    this.modal.root.parentElement?.appendChild(this.modal.root);
    this.modal.root.style.zIndex = '';
    this.modal.show();
    this.mount();
    // Every door opens a fresh right page: a composer left standing from an
    // earlier open would keep its old words (and lack its editor warning).
    this.q('.lw-right')?.replaceChildren();
    this.paint();
    this.frame.focus({ preventScroll: true });
    const mine = ++this.seq;
    // a read still in flight belongs to the old door (its answer is dropped): read again then
    const scopeKey = `${this.bookScope}:${this.deskCtx?.deskId ?? ''}`;
    const bookFresh = !fresh && scopeKey === this.loadedScopeKey && !!this.book && !this.booksInFlight && performance.now() - this.bookAt < BOOK_FRESH_MS;
    if (!noBook && !bookFresh) void this.load(mine);
    if (view.mode === 'compose') void this.loadRecipients(mine);
    return mine;
  }

  /** The bench's door: draw a captured /api/letters/book payload, no fetch
   *  (the desk is not reachable under webdriver). */
  private fixture(payload: LettersBook, opts?: {
    compose?: boolean; cid?: string; focus?: string; answering?: MatterLetterAnswer;
    desk?: { roomId: string; deskId: string; deskName: string }; found?: FoundLetter;
  }): void {
    if (opts?.found) { this.openFound(opts.found); return; }
    // to the top of the books, as begin() does (bf1104c)
    this.modal.root.parentElement?.appendChild(this.modal.root);
    this.modal.root.style.zIndex = '';
    this.modal.show();
    this.resetScope(opts?.desk ? 'desk' : (payload.scope ?? 'all'), opts?.desk ?? null);
    this.book = payload;
    this.bookFailed = false;
    this.mount();
    this.q('.lw-right')?.replaceChildren();
    const mine = ++this.seq;
    if (opts?.compose) {
      this.targetCid = opts.cid ?? null;
      this.answering = opts.answering ? [opts.answering] : [];
      this.draft = opts.answering?.prefill ?? '';
      this.mattersForCid = opts.cid ?? '';   // the bench has no docket to ask
      this.mattersFor = [];
      this.view = { mode: 'compose' };
      void this.loadRecipients(mine);
    } else if (opts?.cid) {
      this.view = { mode: 'thread', cid: opts.cid, focus: opts.focus ?? null };
    } else {
      this.view = { mode: 'home' };
    }
    this.scrolledFor = null;
    this.paint();
  }

  private async load(mine = this.seq): Promise<void> {
    if (!this.api) return;
    this.booksInFlight++;
    const scopeKey = `${this.bookScope}:${this.deskCtx?.deskId ?? ''}`;
    const bookOpts = this.bookScope === 'desk'
      ? { scope: 'desk' as const, deskId: this.deskCtx?.deskId }
      : this.bookScope === 'satchel'
        ? { scope: 'satchel' as const }
        : undefined;
    try {
      const [b, bv] = await Promise.all([
        this.api.lettersBook(bookOpts),
        this.api.lettersBetrayViews().catch(() => null),
      ]);
      if (mine !== this.seq) return;
      this.book = b;
      this.loadedScopeKey = scopeKey;
      this.bookAt = performance.now();
      this.bookFailed = false;
      if (bv) {
        this.boViews.clear();
        for (const [id, v] of Object.entries(bv.views ?? {})) this.boViews.set(id, v);
      }
    } catch (err) {
      console.warn('[letters] book unread:', err);
      if (mine !== this.seq) return;
      this.bookFailed = !this.book;
    } finally {
      this.booksInFlight--;
    }
    // A thread that is gone (or a reader whose letter now sits in one).
    const v = this.view;
    if (v.mode === 'thread' && !this.thread(v.cid)) this.view = { mode: 'home' };
    if (v.mode === 'reader') this.placeReader(v.letterId);
    this.paint();
  }

  private async loadRecipients(mine: number): Promise<void> {
    if (!this.api) return;
    try {
      // bf1107 F-LETTER-2: the names read moments ago stand (the list walks every known soul's
      // road, ~2 s behind the lock); a minute old, they are read again
      // an order or a matter's answer rides from the keep he stands in (from_stand): its ride
      // times differ from a plain letter's, so the cache is kept per kind of letter
      const fromStand = this.answering.length > 0;
      if (!this.recipients || fromStand !== this.recipientsFromStand
          || performance.now() - this.recipientsAt > RECIPIENTS_FRESH_MS) {
        const res = await this.api.letterRecipients(fromStand);
        if (mine !== this.seq) return;
        this.recipients = res.recipients;
        this.recipientsAt = performance.now();
        this.recipientsFromStand = fromStand;
      }
      this.recipientsFailed = false;
      // a reply a matter filled before the names were read gets its greeting now
      if (this.answering.some((a) => a.cid === this.targetCid && a.prefill)) this.fillCourtesies();
    } catch {
      if (mine !== this.seq) return;
      this.recipientsFailed = !this.recipients;
    }
    if (this.view.mode === 'compose') {
      this.paintPeople();
      this.refreshSend();
    }
  }

  private emitMailSync(inventory = true): void {
    window.dispatchEvent(new CustomEvent('sovereign:room-changed'));
    if (inventory) window.dispatchEvent(new Event('sovereign:inventory'));
  }

  /** The physical door: the letter must be held or lie before him, and the
   *  room lit. Marks it read and teaches a signed hand, as it always has. */
  private async readThrough(letterId: string): Promise<void> {
    if (!this.api) return;
    try {
      const r = (await this.api.readLetter(letterId, this.deskCtx?.deskId)) as ReadLetter;
      if (r.refused) {
        this.notes.set(letterId, { text: r.narration ?? 'It is too dark to read.', ok: false });
        return;
      }
      this.opened.set(letterId, r);
      this.bookAt = 0;
      this.notes.delete(letterId);
      this.emitMailSync(true);
      emitLettersChanged(letterId);
    } catch (err) {
      // 409 on_desk (2026-10-19): it lies on his writing desk, unopened.
      const onDesk = String(err).includes('HTTP 409');
      this.notes.set(letterId, {
        text: onDesk
          ? 'It lies unopened on your desk — gather your letters there.'
          : 'The letter is not before you — hold it, or stand where it lies.',
        ok: false,
      });
    }
  }

  /** A read letter that belongs to a thread is shown in that thread. */
  private placeReader(letterId: string): void {
    const th = this.threadOf(letterId);
    if (th) this.view = { mode: 'thread', cid: th.cid, focus: letterId };
  }

  private thread(cid: string): LetterThread | null {
    return this.book?.threads.find((t) => t.cid === cid) ?? null;
  }

  private threadOf(letterId: string): LetterThread | null {
    return this.book?.threads.find((t) => t.letters.some((l) => l.id === letterId)) ?? null;
  }

  private pendingFor(instId: string | undefined): PendingAnswer | null {
    if (!instId) return null;
    return this.book?.pending.find((p) => p.inst_id === instId) ?? null;
  }

  // -------------------------------------------------------------------------
  // Drawing
  // -------------------------------------------------------------------------

  /** The frame's skeleton — once per open; the pages repaint inside it. */
  private mount(): void {
    if (this.frame.querySelector('.lw-book')) return;
    this.frame.innerHTML =
      corners() +
      '<button class="lw-close" type="button" data-act="close" title="Close (Esc)" aria-label="Close">✕</button>' +
      '<header class="lw-title"><div class="fo-kicker">Letters</div>' +
      `<div class="fo-div">${ico('lozenge')}</div>` +
      '<div class="fo-sub lw-sub"></div></header>' +
      '<div class="lw-book">' +
      '<section class="lw-page lw-left" aria-label="Your correspondence"></section>' +
      '<section class="lw-page lw-right"></section>' +
      '</div>';
  }

  private q<T extends HTMLElement = HTMLElement>(sel: string): T | null {
    return this.frame.querySelector(sel) as T | null;
  }

  private paint(): void {
    if (!this.isOpen()) return;
    this.mount();
    this.paintSub();
    this.paintLeft();
    this.paintRight();
  }

  private paintSub(): void {
    const sub = this.q('.lw-sub');
    if (!sub) return;
    const b = this.book;
    if (!b) {
      sub.textContent = this.bookFailed ? 'Your letters cannot be found just now' : 'Gathering your letters…';
      return;
    }
    const bits: string[] = [];
    if (b.pending.length) bits.push(`${b.pending.length} ${b.pending.length === 1 ? 'awaits' : 'await'} your answer`);
    if (b.on_the_road.length) bits.push(`${b.on_the_road.length} on the road`);
    const n = b.threads.length;
    bits.push(n ? `${n} correspondent${n === 1 ? '' : 's'}` : 'no correspondence yet');
    sub.textContent = bits.join(' · ');
  }

  /** A wax seal, drawn at once with today's face (an initial, the sceptre),
   *  marked with whose arms it should bear: `tid` a title (a paper is under a
   *  title's seal), `cid` a soul's house. hydrateSeals presses the arms in
   *  when they come (heraldry P3); the server's gate decides whether they may.
   *  `blind`: an unsigned letter - its wax tells nothing, not even a letter. */
  private sealHtml(o: {
    face: string; size?: '' | 'sm' | 'lg'; extra?: string; cid?: string; tid?: string;
    yours?: boolean; legend?: string; blind?: boolean; arms?: ArmsSpec | null;
  }): string {
    const size = o.size ?? '';
    const cls = `lw-wax${size ? ` lw-wax-${size}` : ''}${o.yours ? ' lw-wax-yours' : ''}` +
      `${o.extra ? ` ${o.extra}` : ''}`;
    if (o.blind) return `<span class="${cls}" aria-hidden="true"></span>`;
    if (o.arms) {
      return `<span class="${cls} lw-wax-arms" aria-hidden="true">` +
        sealSvg(o.arms, { px: sealPx(size), wax: o.yours ? 'blue' : 'red', legend: o.legend }) + '</span>';
    }
    const want = [o.tid ? `t|${o.tid}` : '', o.cid ? `p|${o.cid}` : ''].filter(Boolean).join(' ');
    return `<span class="${cls}" aria-hidden="true"` +
      (want ? ` data-seal="${esc(want)}"` : '') +
      (o.legend ? ` data-legend="${esc(o.legend)}"` : '') + `>${o.face}</span>`;
  }

  /** Press the arms into every seal under `host` that asks for them: the
   *  title's first, the house's if the title has none to give. */
  private hydrateSeals(host: HTMLElement): void {
    const base = this.api?.base;
    if (!base) return;
    for (const disc of host.querySelectorAll<HTMLElement>('.lw-disc[data-arms]:not([data-sealed])')) {
      disc.dataset.sealed = '1';
      const ring = disc.closest('.lw-ring');
      const px = ring?.classList.contains('lw-ring-sm') ? 30 : ring?.classList.contains('lw-ring-lg') ? 56 : 40;
      void armsOf(base, disc.dataset.arms ?? '', true).then((e) => {
        if (!e || !disc.isConnected) return;
        disc.classList.add('lw-disc-arms');
        disc.title = armsTitle(e);
        disc.innerHTML = shieldSvg(e.arms, Math.round(px * 0.74));
      });
    }
    for (const el of host.querySelectorAll<HTMLElement>('.lw-wax[data-seal]:not([data-sealed])')) {
      el.dataset.sealed = '1';
      const wants = (el.dataset.seal ?? '').split(' ').filter(Boolean);
      const size = el.classList.contains('lw-wax-sm') ? 'sm' : el.classList.contains('lw-wax-lg') ? 'lg' : '';
      void (async () => {
        for (const w of wants) {
          const [kind, id] = w.split('|');
          // The wax shows its device to whoever holds it, known writer or
          // not; the hover names the house only once he can name the writer.
          const e = kind === 't' ? await titleArmsOf(base, id) : await sealArmsOf(base, id);
          if (!e) continue;
          if (!el.isConnected) return;
          el.classList.add('lw-wax-arms');
          el.title = e.house ? armsTitle(e) : e.blazon;
          el.removeAttribute('aria-hidden');
          el.innerHTML = sealSvg(e.arms, {
            px: sealPx(size), wax: el.classList.contains('lw-wax-yours') ? 'blue' : 'red',
            legend: el.dataset.legend,
          });
          return;
        }
      })();
    }
  }

  private face(cid: string, name: string, portrait: string | null | undefined, size = ''): string {
    const unknown = !name || name === UNKNOWN_NAME;
    const initial = unknown ? '?' : name.trim().charAt(0).toUpperCase() || '?';
    const cls = `lw-ring${size ? ` lw-ring-${size}` : ''}`;
    // A name he does not know shows no face: the portrait would say who.
    const arms = unknown ? '' : ` data-arms="${esc(cid)}"`;
    if (unknown || !this.api || this.portraitless.has(cid)) {
      return `<span class="${cls}"><span class="lw-disc${unknown ? ' lw-disc-unknown' : ''}"${arms}>${esc(initial)}</span></span>`;
    }
    // The book's `portrait` is the server's permission (met + named), not a URL to
    // trust: the backend's path is origin-relative, so the API client builds it.
    // Thread rows carry it; a letter's own face (portrait undefined) keeps the old fetch.
    if (portrait === null) {
      return `<span class="${cls}"><span class="lw-disc"${arms}>${esc(initial)}</span></span>`;
    }
    const src = this.api.portraitUrl(cid, 'avatar');
    return `<span class="${cls}"><img alt="" loading="lazy" src="${esc(src)}" data-cid="${esc(cid)}" data-initial="${esc(initial)}"></span>`;
  }

  private head(icon: string, text: string, count = ''): string {
    return `<div class="lw-h">${ico(icon)}<span>${esc(text)}</span>${count ? `<span class="lw-count">${esc(count)}</span>` : ''}</div>`;
  }

  private paintLeft(): void {
    const host = this.q('.lw-left');
    if (!host) return;
    const keep = host.scrollTop;
    const b = this.book;
    const v = this.view;
    const writing = v.mode === 'compose';
    let html =
      `<button type="button" class="fo-btn lw-write${writing ? ' on' : ''}" data-act="compose">` +
      `${ico('quill')}<span>Write a letter</span></button>`;

    if (!b) {
      html += `<div class="lw-wait">${this.bookFailed ? 'Your letters cannot be found just now.' : 'Gathering your letters…'}</div>`;
      host.innerHTML = html;
      return;
    }

    // Awaiting your answer — pinned.
    html += `<section class="lw-sec">${this.head('scroll', 'Awaiting your answer', b.pending.length ? String(b.pending.length) : '')}`;
    if (!b.pending.length) {
      html += '<div class="lw-quiet">Nothing awaits your answer.</div>';
    } else {
      for (const p of b.pending) {
        const px = p as PendingAnswer & { letter_id?: string; unread?: boolean };
        const sealed = !!px.unread && (!px.letter_id || !this.opened.has(px.letter_id));
        const on =
          (v.mode === 'pending' && v.item.inst_id === p.inst_id) ||
          (v.mode === 'thread' && !!v.focus && (this.entryInst(v.focus) === p.inst_id || (!!px.letter_id && v.focus === px.letter_id)));
        const from = [p.from_name, p.from_title_name].filter(Boolean).join(' · ');
        html +=
          `<button type="button" class="lw-row lw-pend${on ? ' on' : ''}" data-act="pending" data-inst="${esc(p.inst_id)}">` +
          this.sealHtml({ face: sealFace(p.from_title_name, p.from_name), size: 'sm',
                          tid: p.from_title_id, cid: p.from_cid }) +
          `<span class="lw-rn"><span class="lw-name">${esc(sealed ? 'A sealed dispatch' : kindLabel(p.kind))}</span>` +
          `<span class="lw-role">${esc(from)}</span></span></button>`;
      }
    }
    html += '</section>';

    // On your desk (2026-10-19): his unopened letters lie on his writing
    // desk, to be read there — or taken with him.
    const carriedCount = b.carried_count ?? b.threads.reduce((n, t) => n + t.letters.filter((l) => l.carried).length, 0);
    const carryCap = b.carry_cap ?? 10;
    const carriedReadIds = b.threads.flatMap((t) => t.letters.filter((l) => l.carried && !l.unread && l.id.startsWith('ltr_')).map((l) => l.id));
    if (this.deskCtx || this.bookScope !== 'all' || b.threads.length) {
      const whereTxt = this.deskCtx
        ? (b.at_own_desk === false ? "Another's desk — carried mail only" : `At ${this.deskCtx.deskName}`)
        : this.bookScope === 'satchel' ? 'Carried on your person' : 'All correspondence';
      const locs = this.bookScope === 'satchel'
        ? ([['all', 'All'], ['unread', 'Unread']] as const)
        : ([['all', 'All'], ['desk', 'In Desk'], ['satchel', `Carried (${carriedCount}/${carryCap})`], ['unread', 'Unread']] as const);
      const folders = ['all', 'incoming', 'diplomacy', 'matters', 'archive'] as const;
      const sorts = [['newest', 'Newest'], ['oldest', 'Oldest'], ['sender', 'Sender'], ['unread', 'Unread']] as const;
      html += '<section class="lw-sec lw-org">' +
        `<div class="lw-org-bar"><span class="lw-org-where">${esc(whereTxt)}</span>` +
        `<span class="lw-org-cap">Satchel: ${carriedCount} / ${carryCap}</span></div>` +
        `<div class="lw-pills">${locs.map(([k, lbl]) =>
          `<button type="button" class="fo-pill${this.locFilter === k ? ' on' : ''}" data-act="loc-filter" data-k="${k}">${esc(lbl)}</button>`).join('')}</div>` +
        (this.bookScope !== 'satchel' ? `<div class="lw-pills">${folders.map((f) =>
          `<button type="button" class="fo-pill${this.folderFilter === f ? ' on' : ''}" data-act="folder-filter" data-k="${f}">${esc(cap(f))}</button>`).join('')}</div>` : '') +
        `<input class="appt-input lw-org-find lw-thread-find" type="search" placeholder="Search correspondence…" aria-label="Search correspondence" spellcheck="false" autocomplete="off" value="${esc(this.threadFilter)}">` +
        `<div class="lw-pills lw-sort">${sorts.map(([k, lbl]) =>
          `<button type="button" class="fo-pill${this.threadSort === k ? ' on' : ''}" data-act="sort-threads" data-k="${k}">${esc(lbl)}</button>`).join('')}</div>` +
        (this.deskCtx && b.at_own_desk !== false && carriedReadIds.length
          ? `<button type="button" class="fo-btn lw-gather" data-act="store-read">${ico('scroll')}<span>Store read in desk (${carriedReadIds.length})</span></button>` : '') +
        this.noteHtml('store') + '</section>';
    }

    const onDesk: { l: LetterBookEntry; t: LetterThread }[] = [];
    for (const t of b.threads) for (const l of t.letters) if (l.on_desk) onDesk.push({ l, t });
    if (onDesk.length) {
      html += `<section class="lw-sec lw-sec-desk">${this.head('quill', 'On your desk', String(onDesk.length))}`;
      for (const { l, t } of onDesk) {
        const on = v.mode === 'thread' && v.focus === l.id;
        const sealed = !!l.unread && !this.opened.has(l.id);
        html +=
          `<button type="button" class="lw-row lw-deskrow${on ? ' on' : ''}" data-act="desk" data-cid="${esc(t.cid)}" data-id="${esc(l.id)}">` +
          this.sealHtml({ face: sealFace(t.title_name, t.name), size: 'sm',
                          tid: l.instrument_id ? l.from_title_id || t.title_id : undefined, cid: t.cid,
                          blind: !l.instrument_id && l.signed === false }) +
          `<span class="lw-rn"><span class="lw-name">${esc(t.name)}</span>` +
          `<span class="lw-role">${esc([l.instrument_id ? (sealed ? 'A sealed dispatch' : kindLabel(l.kind ?? '')) : '', dateText(l.day), sealed ? 'sealed' : 'opened'].filter(Boolean).join(' · '))}</span></span>` +
          (openMatters(l) ? MATTER_MARK : '') + '</button>';
      }
      html +=
        `<button type="button" class="fo-btn lw-gather" data-act="gather">${ico('hand')}<span>Take them with you</span></button>` +
        this.noteHtml('gather') +
        '</section>';
    }

    // On the road — pinned.
    html += `<section class="lw-sec">${this.head('travel', 'On the road', b.on_the_road.length ? String(b.on_the_road.length) : '')}`;
    if (!b.on_the_road.length) {
      html += '<div class="lw-quiet">Nothing of yours is on the road.</div>';
    } else {
      for (const r of b.on_the_road) {
        html +=
          `<div class="lw-row lw-road"><span class="lw-ri">${iconSvg(r.kind === 'letter' ? 'letter' : 'scroll')}</span>` +
          `<span class="lw-rn"><span class="lw-name">${esc(kindLabel(r.kind))}</span>` +
          `<span class="lw-role">to ${esc(r.to_name)}</span></span>` +
          `<span class="lw-eta">${esc(etaWords(r.days_left))}</span></div>`;
      }
    }
    html += '</section>';

    // The correspondence, filtered and ordered by active controls.
    html += `<section class="lw-sec lw-sec-threads">${this.threadsHtml(b, v)}</section>`;
    host.innerHTML = html;
    this.hydrateSeals(host);
    host.scrollTop = keep;
  }

  private entryMatchesFilters(l: LetterBookEntry): boolean {
    if (this.locFilter === 'desk' && !l.on_desk) return false;
    if (this.locFilter === 'satchel' && !l.carried) return false;
    if (this.locFilter === 'unread' && (!l.unread || this.opened.has(l.id))) return false;
    if (this.folderFilter !== 'all' && (l.folder || 'incoming') !== this.folderFilter) return false;
    return true;
  }

  private threadsHtml(b: LettersBook, v: View): string {
    let html = this.head('letter', 'Correspondence');
    if (!b.threads.length) return html + '<div class="lw-quiet">No letters have passed between you and anyone.</div>';
    const q = this.threadFilter.trim();
    const unreadOf = (t: LetterThread): number => t.letters.every((l) => l.unread !== undefined)
      ? t.letters.filter((l) => l.dir === 'in' && l.unread && !this.opened.has(l.id)).length
      : Math.max(0, t.unread - t.letters.filter((l) => l.dir === 'in' && this.opened.has(l.id)).length);
    const filtered = b.threads.filter((t) => {
      if (q) {
        const hay = `${t.name} ${t.title_name ?? ''} ${t.letters
          .filter((l) => !l.unread || this.opened.has(l.id))
          .map((l) => `${l.body ?? ''} ${l.intent ?? ''} ${l.narration ?? ''}`).join(' ')}`.toLowerCase();
        if (!queryMatches(hay, q)) return false;
      }
      return (this.locFilter === 'all' && this.folderFilter === 'all') || t.letters.some((l) => this.entryMatchesFilters(l));
    });
    if (!filtered.length) return html + '<div class="lw-quiet">No matching correspondence.</div>';
    const lastDay = (t: LetterThread): number => t.letters.reduce((m, l) => Math.max(m, l.day || 0), 0);
    const list = this.threadSort === 'sender'
      ? sortByLabel(filtered, (t) => t.name)
      : [...filtered].sort((a, c) => {
          if (this.threadSort === 'oldest') return lastDay(a) - lastDay(c);
          if (this.threadSort === 'unread') {
            const ua = unreadOf(a), uc = unreadOf(c);
            return (uc > 0 ? 1 : 0) - (ua > 0 ? 1 : 0) || uc - ua || lastDay(c) - lastDay(a);
          }
          return lastDay(c) - lastDay(a);
        });
    html += '<div class="lw-thread-list">';
    for (const t of list) {
      const on = v.mode === 'thread' && v.cid === t.cid;
      const last = t.letters[t.letters.length - 1];
      const sub = [t.title_name, last ? dateText(last.day) : ''].filter(Boolean).join(' · ');
      const u = unreadOf(t);
      html +=
        `<button type="button" class="lw-row lw-thread${on ? ' on' : ''}" data-act="thread" data-cid="${esc(t.cid)}">` +
        this.face(t.cid, t.name, t.portrait) +
        `<span class="lw-rn"><span class="lw-name">${esc(t.name)}</span>` +
        `<span class="lw-role">${esc(sub)}</span></span>` +
        (t.letters.some((l) => l.dir === 'in' && openMatters(l)) ? MATTER_MARK : '') +
        (u > 0 ? `<span class="lw-unread" title="${u} unopened">${u}</span>` : '') +
        '</button>';
    }
    html += '</div>';
    return html;
  }

  private paintThreads(): void {
    const sec = this.q('.lw-sec-threads');
    if (!sec || !this.book) return;
    sec.innerHTML = this.threadsHtml(this.book, this.view);
    this.hydrateSeals(sec);
  }

  private entryInst(letterId: string): string | undefined {
    for (const t of this.book?.threads ?? []) {
      const l = t.letters.find((x) => x.id === letterId);
      if (l) return l.instrument_id;
    }
    return undefined;
  }

  private paintRight(): void {
    const host = this.q('.lw-right');
    if (!host) return;
    const v = this.view;
    if (v.mode === 'compose') {
      // A REPLY sits under its thread (user 11-04: 'the reply box should fall under the letter
      // threads'; report 20261103-233935): the letters so far above, the pen below, so the
      // letter being answered can be read while writing. A letter to someone new keeps the
      // whole page and its 'To' list.
      const t = this.targetCid ? this.thread(this.targetCid) : null;
      const splitFor = t && t.letters.length ? t.cid : '';
      if (!host.querySelector('.lw-compose') || splitFor !== this.splitFor) {
        this.splitFor = splitFor;
        if (t && splitFor) {
          host.innerHTML =
            '<div class="lw-split">' +
            `<div class="lw-split-head">${this.face(t.cid, t.name, t.portrait, '')}` +
            `<div class="lw-tn"><div class="lw-tname">${esc(t.name)}</div>` +
            `<div class="lw-ttitle">${esc(t.title_name || '')}</div></div>` +
            `<button type="button" class="fo-btn lw-unsplit" data-act="thread" data-cid="${esc(t.cid)}">${ico('letter')}<span>Back to the letters</span></button></div>` +
            `<div class="lw-leaves lw-split-thread">${this.leaves(t, null)}</div>` +
            '<div class="lw-split-compose"></div></div>';
          this.hydrateSeals(host);
          const lv = host.querySelector('.lw-split-thread') as HTMLElement | null;
          if (lv) lv.scrollTop = lv.scrollHeight;  // the letter being answered, at the foot
          const pen = host.querySelector('.lw-split-compose') as HTMLElement | null;
          if (pen) this.mountCompose(pen);
        } else {
          this.mountCompose(host);
        }
      } else {
        this.paintPeople();
        this.hydrateComposerSeal();
        // the letters above the pen repaint too: a seal broken there, a note left on a letter
        const lv = host.querySelector('.lw-split-thread') as HTMLElement | null;
        if (lv && t) {
          const keep = lv.scrollTop;
          lv.innerHTML = this.leaves(t, null);
          this.hydrateSeals(lv);
          lv.scrollTop = keep;
        }
      }
      return;
    }
    this.splitFor = '';
    // Leaving the composer: its warning goes with its markup.
    this.teardownEditorWarn();
    const keep = host.querySelector('.lw-leaves')?.scrollTop ?? 0;
    const sameFocus = this.scrolledFor === this.focusKey();
    let html = '';
    if (v.mode === 'thread') html = this.threadPage(v.cid, v.focus);
    else if (v.mode === 'pending') html = this.pendingPage(v.item);
    else if (v.mode === 'reader') html = this.readerPage(v.letterId);
    else html = this.blankPage();
    host.innerHTML = html;
    this.hydrateSeals(host);
    const leaves = host.querySelector('.lw-leaves') as HTMLElement | null;
    if (!leaves) return;
    if (sameFocus) {
      leaves.scrollTop = keep;
      return;
    }
    this.scrolledFor = this.focusKey();
    const focus = v.mode === 'thread' && v.focus ? leaves.querySelector(`[data-letter="${CSS.escape(v.focus)}"]`) : null;
    if (focus) (focus as HTMLElement).scrollIntoView({ block: 'center' });
    else leaves.scrollTop = leaves.scrollHeight; // the newest at the foot, as a talk reads
  }

  private focusKey(): string {
    const v = this.view;
    if (v.mode === 'thread') return `t:${v.cid}:${v.focus ?? ''}`;
    if (v.mode === 'pending') return `p:${v.item.inst_id}`;
    if (v.mode === 'reader') return `r:${v.letterId}`;
    return v.mode;
  }

  private blankPage(): string {
    const b = this.book;
    const words = !b
      ? this.bookFailed
        ? 'Your letters cannot be found just now.'
        : 'Gathering your letters…'
      : b.threads.length || b.pending.length
        ? 'Choose a correspondent, or an answer that waits on you.'
        : 'No letters have passed yet. Write one, and it will wait for the courier.';
    return `<div class="lw-blank">${ico('letter')}<div>${esc(words)}</div></div>`;
  }

  private threadPage(cid: string, focus: string | null): string {
    const t = this.thread(cid);
    if (!t) return this.blankPage();
    const known = t.name !== UNKNOWN_NAME;
    const sentNote = this.notes.get(`sent:${cid}`);
    const leaves = this.leaves(t, focus);
    return (
      '<div class="lw-thead">' +
      this.face(t.cid, t.name, t.portrait, 'lg') +
      `<div class="lw-tn"><div class="lw-tname">${esc(t.name)}</div>` +
      `<div class="lw-ttitle">${esc(t.title_name || (known ? '' : 'Their hand is strange to you'))}</div></div>` +
      // who wrote this? their dossier, from the letter (report 20261103-233715)
      (known && this.links.dossier
        ? `<button type="button" class="fo-btn lw-dossier" data-act="dossier" data-cid="${esc(t.cid)}">${ico('known')}<span>Dossier</span></button>`
        : '') +
      (known
        ? `<button type="button" class="fo-btn lw-reply" data-act="compose" data-cid="${esc(t.cid)}">${ico('quill')}<span>${t.letters.some((l) => l.dir === 'in') ? 'Reply' : 'Write'}</span></button>`
        : '') +
      '</div>' +
      (sentNote ? `<div class="lw-note ${sentNote.ok ? 'ok' : 'err'} lw-sentnote">${esc(sentNote.text)}</div>` : '') +
      `<div class="lw-leaves">${leaves}</div>`
    );
  }

  /** Which of the thread's incoming letters are still unopened. The payload
   *  counts them per thread but does not mark them, so the newest incoming
   *  ones carry the count (the post delivers in order). */
  private unopened(t: LetterThread): Set<string> {
    const out = new Set<string>();
    // The payload marks each letter now (statecraft_api: `unread`); the
    // newest-first count stays for an older payload that does not.
    if (t.letters.every((l) => l.unread !== undefined)) {
      for (const l of t.letters) if (l.dir === 'in' && l.unread) out.add(l.id);
      return out;
    }
    let n = t.unread;
    for (let i = t.letters.length - 1; i >= 0 && n > 0; i--) {
      const l = t.letters[i];
      if (l.dir !== 'in') continue;
      out.add(l.id);
      n--;
    }
    return out;
  }

  private leaves(t: LetterThread, focus: string | null): string {
    if (!t.letters.length) return '<div class="lw-quiet">No letters yet.</div>';
    const sealed = this.unopened(t);
    return t.letters
      .map((l) => {
        const on = focus === l.id;
        // The seal first (2026-10-19): an unopened instrument shows its seal,
        // never its terms, until he breaks it.
        if (l.dir === 'in' && sealed.has(l.id) && !this.opened.has(l.id)) return this.sealedLeaf(l, t, on);
        if (l.instrument_id) return this.instrumentLeaf(l, t, on);
        return this.letterLeaf(l, t, on);
      })
      .join('');
  }

  private entryById(id: string): LetterBookEntry | undefined {
    for (const t of this.book?.threads ?? []) {
      const l = t.letters.find((x) => x.id === id);
      if (l) return l;
    }
    return undefined;
  }

  private letterBarHtml(id: string): string {
    const e = id.startsWith('ltr_') ? this.entryById(id) : undefined;
    if (!e || (!e.carried && !e.on_desk)) return '';
    const cur = e.folder || 'incoming';
    const badge = e.carried ? 'Carried in satchel' : `In desk · ${cap(cur)}`;
    let btns = '';
    if (this.deskCtx && this.book?.at_own_desk !== false && e.carried) {
      btns += `<button type="button" class="fo-pill lw-lact" data-act="store-one" data-id="${esc(id)}">Store in desk</button>`;
    } else if (this.deskCtx && e.on_desk) {
      btns += `<button type="button" class="fo-pill lw-lact" data-act="take-one" data-id="${esc(id)}">Take into satchel</button>`;
    }
    const fChips = (['incoming', 'diplomacy', 'matters', 'archive'] as const).map((f) =>
      `<button type="button" class="fo-pill lw-fchip${cur === f ? ' on' : ''}" data-act="set-folder" data-id="${esc(id)}" data-folder="${f}">${esc(cap(f))}</button>`
    ).join('');
    return `<div class="lw-lbar"><span class="lw-locbadge">${esc(badge)}</span><div class="lw-lactions">${btns}${fChips}</div></div>`;
  }

  private noteHtml(key: string): string {
    const n = this.notes.get(key);
    return n ? `<div class="lw-note ${n.ok ? 'ok' : 'err'}">${esc(n.text)}</div>` : '';
  }

  /** A personal letter, as a letter: on its page the place and the date it
   *  was written, the writer's greeting, the text in paragraphs, an account's
   *  form, the closing words, the name beneath, the seal (2026-10-19). */
  private letterLeaf(l: LetterBookEntry, t: LetterThread, on: boolean): string {
    const read = this.opened.get(l.id);
    return this.letterPage({
      id: l.id,
      dir: l.dir,
      on,
      // No labels a letter would not carry (user, 10-19): the date line
      // and the thread say whose and when.
      kicker: '',
      intent: intentLabel(read?.intent ?? l.intent),
      date: read?.date || dateText(l.day),
      writtenAt: read?.written_at ?? l.written_at ?? '',
      greeting: read?.greeting ?? l.greeting ?? '',
      body: read ? read.body : (l.body ?? ''),
      form: read?.form ?? l.form ?? null,
      bodyIsForm: read?.body_is_form ?? l.body_is_form ?? false,
      closing: read?.closing ?? l.closing ?? '',
      madeKnown: read?.made_known ?? l.made_known ?? [],
      // C5: the book's entry is read afresh after an answer; the reading's is not
      plotInvites: l.dir === 'in' ? (l.plot_invites ?? read?.plot_invites ?? []) : [],
      // C7: the book's card is read afresh after an answer, as the invites are
      blackmail: l.blackmail ?? read?.blackmail ?? null,
      // C8: the book's card is read afresh after an answer, as the others are
      betrayOffer: l.dir === 'in' ? (this.boViews.get(l.id) ?? l.betray_offer ?? read?.betray_offer ?? null) : null,
      matters: l.dir === 'in' ? (l.matters ?? read?.matters ?? []) : [],
      answers: l.dir === 'out' ? (l.matter_answers ?? read?.matter_answers ?? []) : [],
      // bf1105: how the reader took it (the book's entry is read afresh; the reading may be older)
      feltLine: l.dir === 'out' ? (l.felt_line ?? read?.felt_line ?? '') : '',
      feltTone: l.dir === 'out' ? (l.felt_tone ?? read?.felt_tone ?? 'none') : 'none',
      felt: l.dir === 'out' ? (l.felt ?? read?.felt ?? null) : null,
      // The lord's own letters are signed with his name (report 20261103-235028).
      signature: l.dir === 'out' ? (this.book?.me_name || '')
        : t.name !== UNKNOWN_NAME && (read ? read.signed : l.signed !== false) ? t.name : '',
      seal: l.dir === 'in'
        ? this.sealHtml({ face: sealFace(t.title_name, t.name), size: 'sm', extra: 'lw-lseal',
                          cid: t.cid, blind: read ? !read.signed : l.signed === false })
        : this.sealHtml({ face: iconSvg('sceptre'), size: 'sm', extra: 'lw-lseal', yours: true,
                          cid: this.book?.me }),
      unsigned: !!read && !read.signed,
      returned: !!read?.returned,
      notMine: false,
    });
  }

  private letterPage(p: {
    id: string;
    dir: 'in' | 'out';
    on: boolean;
    kicker: string;
    intent: string;
    date: string;
    writtenAt: string;
    greeting: string;
    body: string;
    form: LetterForm | null;
    bodyIsForm: boolean;
    closing: string;
    /** Deeds the letter makes known, in plain words. */
    madeKnown?: string[];
    /** C5: a read plot invitation's answer cards. */
    plotInvites?: PlotInviteCard[];
    /** C7: a read blackmail letter's card. */
    blackmail?: LetterBlackmailView | null;
    /** C8: a read traitor's offer. */
    betrayOffer?: LetterBetrayOffer | null;
    /** bf1104 WP-A: the open matters this letter brings before the lord. */
    matters?: LetterMatterRow[];
    /** bf1104: on his own letter, the answers it carried (landed or not). */
    answers?: LetterMatterAnswer[];
    /** bf1105 (user 11-04): on his own letter, how its reader took it - the line the parley
     *  prints, its tone, and the moves (their numbers shown in debug). */
    feltLine?: string;
    feltTone?: 'good' | 'bad' | 'none';
    felt?: LetterFelt | null;
    signature: string;
    seal: string;
    unsigned: boolean;
    returned: boolean;
    notMine: boolean;
  }): string {
    const tail: string[] = [];
    if (p.unsigned) tail.push('The letter bears no signature.');
    if (p.returned) tail.push('It came back undelivered — its recipient is dead.');
    if (p.notMine) tail.push('This letter was never meant for your eyes.');
    const dateline = [p.writtenAt, p.date].filter(Boolean).join(', ');
    // An account whose steward wrote no note yet: the form IS the letter.
    const text = p.form && p.bodyIsForm ? '' : handHtml(p.body);
    return (
      `<article class="lw-sheet lw-letter lw-${p.dir}${p.on ? ' lw-focus' : ''}" data-letter="${esc(p.id)}">` +
      '<header class="lw-lhead">' +
      // No intent label: a letter does not say "News" on it (user, 10-19).
      // The kicker remains only for a letter that is not his (snooped).
      `<span class="lw-kick">${esc(p.kicker)}</span>` +
      `<span class="lw-dateline">${esc(dateline)}</span>` +
      '</header>' +
      (p.matters && p.matters.some((m) => !m.on_road)
        ? `<div class="lw-mattermark" title="It brings a matter before you - see the foot of the letter">${ico('lozenge')}<span>It brings a matter before you</span></div>`
        : '') +
      (p.greeting ? `<div class="lw-greet">${esc(p.greeting)}</div>` : '') +
      (text ? `<div class="lw-hand">${text}</div>` : '') +
      formHtml(p.form) +
      (p.madeKnown && p.madeKnown.length
        ? '<div class="lw-made-known"><div class="lw-fhead">Set down to make it known</div><ul>' +
          p.madeKnown.map((m) => `<li>${esc(m)}</li>`).join('') + '</ul></div>'
        : '') +
      (p.closing || p.signature
        ? '<footer class="lw-lfoot">' +
          (p.closing ? `<div class="lw-closing">${esc(closingLine(p.closing))}</div>` : '') +
          (p.signature ? `<div class="lw-sign">${esc(p.signature)}</div>` : '') +
          '</footer>'
        : '') +
      p.seal +
      tail.map((x) => `<div class="lw-aside">${esc(x)}</div>`).join('') +
      (p.plotInvites ?? []).map((c) => plotInviteHtml(c, p.id)).join('') +
      (p.blackmail ? blackmailCardHtml(p.blackmail, p.id, p.blackmail.due_day ? dateText(p.blackmail.due_day) : '', p.body) : '') +
      (p.betrayOffer ? betrayCardHtml(p.betrayOffer, p.id) : '') +
      (p.matters && p.matters.length
        ? `<div class="lw-made-known lw-ltr-matters"><div class="lw-fhead">${p.matters.length === 1 ? 'The matter it brings before you' : 'The matters it brings before you'}</div>` +
          p.matters.map((m) => this.matterRowHtml(m, 'ltr-ans', p.id)).join('') +
          '<div class="lw-ans-hint">Your answer is written back, and holds when it reaches them.</div></div>'
        : '') +
      this.carriedHtml('The answers it carries', (p.answers ?? []).filter((a) => !a.order), (a) => a.line || a.verb) +
      // ORDERS TRAVEL: the orders his letter carried, listed as its answers are
      this.carriedHtml('The orders it carries', (p.answers ?? []).filter((a) => !!a.order),
        (a) => `Your order ${orderWords(a.kind || a.verb)}`) +
      feltHtml(p.feltLine, p.feltTone, p.felt) +
      this.letterBarHtml(p.id) +
      this.noteHtml(p.id) +
      '</article>'
    );
  }

  /** What his own letter carried (answers, or orders), each with whether it landed. */
  private carriedHtml(head: string, list: LetterMatterAnswer[], words: (a: LetterMatterAnswer) => string): string {
    if (!list.length) return '';
    return `<div class="lw-made-known lw-ltr-matters"><div class="lw-fhead">${esc(head)}</div><ul>` +
      list.map((a) => `<li>${esc(words(a))}${a.failed
        ? ` <span class="lw-ans-road">— it reached them, but could not be done${typeof a.failed === 'string' && a.failed ? `: ${esc(a.failed.replace(/[.\s]+$/, ''))}` : ''}.</span>`
        : a.landed ? ' <span class="lw-ans-road">— it has reached them.</span>' : ' <span class="lw-ans-road">— on its way.</span>'}</li>`).join('') +
      '</ul></div>';
  }

  /** An incoming letter not yet opened: folded under its seal, and the door
   *  to break it — or where it lies, when it waits on his desk. */
  private sealedLeaf(l: LetterBookEntry, t: LetterThread, on: boolean): string {
    const kind = l.instrument_id ? 'A sealed dispatch' : '';
    const meta = [dateText(l.day), kind].filter(Boolean).join(' · ');
    const where = l.on_desk ? 'unopened on your desk' : 'unopened';
    return (
      `<article class="lw-sheet lw-in lw-sealed${on ? ' lw-focus' : ''}" data-letter="${esc(l.id)}">` +
      this.sealHtml({ face: sealFace(t.title_name, t.name),
                      tid: l.instrument_id ? l.from_title_id || t.title_id : undefined, cid: t.cid,
                      blind: !l.instrument_id && l.signed === false }) +
      `<div class="lw-sealed-tx"><div class="lw-from">${esc(t.name)}</div>` +
      `<div class="lw-date">${esc(meta)}${meta ? ' · ' : ''}${where}</div></div>` +
      `<button type="button" class="fo-btn lw-break" data-act="break" data-id="${esc(l.id)}">Break the seal</button>` +
      this.letterBarHtml(l.id) +
      this.noteHtml(l.id) +
      '</article>'
    );
  }

  /** An instrument: a sealed document — the seal, the terms, the answer. */
  private instrumentLeaf(l: LetterBookEntry, t: LetterThread, on: boolean): string {
    const p = l.dir === 'in' ? this.pendingFor(l.instrument_id) : null;
    const kind = p ? kindLabel(p.kind) : 'A sealed instrument';
    const under =
      l.dir === 'out'
        ? 'Under your seal'
        : `Under the seal of ${titlePhrase(p?.from_title_name || t.title_name) || t.name}`;
    return this.documentHtml({
      dataLetter: l.id,
      instId: l.instrument_id ?? '',
      dir: l.dir,
      on,
      seal: l.dir === 'out'
        ? this.sealHtml({ face: iconSvg('sceptre'), size: 'lg', yours: true,
                          tid: l.from_title_id, cid: this.book?.me })
        : this.sealHtml({
          face: esc(sealInitial(p?.from_title_name || t.title_name, t.name)) || iconSvg('sceptre'),
          size: 'lg', tid: l.from_title_id || p?.from_title_id || t.title_id, cid: t.cid,
          legend: sealLegend(p?.from_title_name || t.title_name, t.name) }),
      kind,
      under: [under, dateText(l.day)].filter(Boolean).join(' · '),
      terms: l.narration ?? p?.line ?? '',
      pending: p,
    });
  }

  private documentHtml(d: {
    dataLetter: string;
    instId: string;
    dir: 'in' | 'out';
    on: boolean;
    /** Markup, from sealHtml. */
    seal: string;
    kind: string;
    under: string;
    terms: string;
    pending: PendingAnswer | null;
  }): string {
    const answers = d.pending ? answerChipsHtml(d.pending) : '';
    return (
      `<article class="lw-doc lw-${d.dir}${d.pending ? ' lw-await' : ''}${d.on ? ' lw-focus' : ''}"` +
      ` data-letter="${esc(d.dataLetter)}" data-inst="${esc(d.instId)}">` +
      `<div class="lw-doc-seal">${d.seal}</div>` +
      `<div class="lw-doc-kind">${esc(d.kind)}</div>` +
      `<div class="lw-doc-under">${esc(d.under)}</div>` +
      `<div class="fo-div lw-doc-rule">${ico('lozenge')}</div>` +
      `<div class="lw-terms">${esc(d.terms) || '<span class="lw-blankpage">Its terms are not set down.</span>'}</div>` +
      (d.pending ? `<div class="lw-ask">${ico('quill')}<span>Your answer is awaited</span></div>` : '') +
      answers +
      this.letterBarHtml(d.dataLetter) +
      this.noteHtml(d.instId) +
      '</article>'
    );
  }

  /** An answer with no letter in any thread — the war summons. */
  private pendingPage(item: PendingAnswer): string {
    const live = this.pendingFor(item.inst_id);
    const from = item.from_name || 'A sender';
    return (
      '<div class="lw-thead">' +
      `<div class="lw-tn"><div class="lw-tname">${esc(from.charAt(0).toUpperCase() + from.slice(1))}</div>` +
      `<div class="lw-ttitle">${esc(item.from_title_name)}</div></div></div>` +
      '<div class="lw-leaves">' +
      this.documentHtml({
        dataLetter: item.inst_id,
        instId: item.inst_id,
        dir: 'in',
        on: true,
        seal: this.sealHtml({
          face: esc(sealInitial(item.from_title_name, from)) || iconSvg('sceptre'), size: 'lg',
          tid: item.from_title_id, cid: item.from_cid,
          legend: sealLegend(item.from_title_name, from) }),
        kind: kindLabel(item.kind),
        under: [`Under the seal of ${titlePhrase(item.from_title_name) || from}`, dateText(item.arrived_day)]
          .filter(Boolean)
          .join(' · '),
        terms: item.line,
        pending: live,
      }) +
      '</div>'
    );
  }

  /** A letter outside his correspondence: read where it lies. */
  private readerPage(letterId: string): string {
    const r = this.opened.get(letterId);
    const note = this.notes.get(letterId);
    if (!r) {
      return (
        `<div class="lw-leaves"><article class="lw-sheet lw-in lw-sealed lw-focus" data-letter="${esc(letterId)}">` +
        '<span class="lw-wax" aria-hidden="true">✠</span>' +
        `<div class="lw-sealed-tx"><div class="lw-from">A letter</div><div class="lw-date">${
          note ? '' : 'The seal parts…'
        }</div></div>` +
        this.noteHtml(letterId) +
        '</article></div>'
      );
    }
    return (
      '<div class="lw-thead lw-thead-plain">' +
      `<div class="lw-tn"><div class="lw-tname">From ${esc(r.sender)}</div>` +
      `<div class="lw-ttitle">to ${esc(r.recipient)}${r.date ? ` · ${esc(r.date)}` : ''}</div></div></div>` +
      '<div class="lw-leaves">' +
      this.letterPage({
        id: letterId,
        dir: 'in',
        on: true,
        kicker: r.yours ? '' : `A letter to ${r.recipient}`,
        intent: intentLabel(r.intent),
        date: r.date,
        writtenAt: r.written_at ?? '',
        greeting: r.greeting ?? '',
        body: r.body,
        form: r.form ?? null,
        bodyIsForm: !!r.body_is_form,
        closing: r.closing ?? '',
        madeKnown: r.made_known ?? [],
        plotInvites: r.yours ? (r.plot_invites ?? []) : [],
        blackmail: r.yours ? (r.blackmail ?? null) : null,
        betrayOffer: r.yours ? (this.boViews.get(letterId) ?? r.betray_offer ?? null) : null,
        signature: r.signed ? r.sender : '',
        seal: this.sealHtml({ face: sealFace('', r.sender), size: 'sm', extra: 'lw-lseal',
                              blind: !r.signed && !r.yours, arms: r.sender_arms ?? null }),
        unsigned: !r.signed,
        returned: !!r.returned,
        notMine: !r.yours,
      }) +
      '</div>'
    );
  }

  // -------------------------------------------------------------------------
  // The composer
  // -------------------------------------------------------------------------

  private mountCompose(host: HTMLElement): void {
    this.teardownEditorWarn();
    const tab = this.composeTab;
    host.innerHTML =
      '<div class="lw-compose">' +
      '<div class="lw-chead">' +
      '<div class="fo-cap lw-ctabs" role="tablist">' +
      `<button type="button" class="fo-copt${tab === 'letter' ? ' on' : ''}" data-act="ctab" data-tab="letter">${ico('quill')}<span>A letter</span></button>` +
      `<button type="button" class="fo-copt${tab === 'instrument' ? ' on' : ''}" data-act="ctab" data-tab="instrument">${ico('scroll')}<span>An instrument</span></button>` +
      '</div></div>' +
      `<div class="lw-cpane lw-cpane-letter"${tab === 'letter' ? '' : ' hidden'}>` +
      '<div class="lw-ccol lw-cwho">' +
      `${this.head('known', 'To')}` +
      `<input class="appt-input lw-find" type="search" placeholder="Find a name" aria-label="Find a name" value="${esc(this.filter)}">` +
      '<div class="lw-people"></div>' +
      '</div>' +
      '<div class="lw-ccol lw-cpen">' +
      // No intent bar (News / Request / ...): the reader takes the letter by its words
      // (user, report 20261104-214301: "this bar ... doesn't change anything I'm writing").
      `<div class="lw-h">${ico('quill')}<span>Your hand</span><span class="lw-count lw-chars"></span></div>` +
      '<div class="lw-mans"></div>' +
      '<div class="lw-paper">' +
      `<input class="lw-greet-in" type="text" maxlength="120" spellcheck="true" placeholder="How you greet them…" aria-label="Your greeting">` +
      `<textarea class="lw-pen" maxlength="${BODY_MAX}" spellcheck="true" placeholder="In your own hand…" aria-label="Your letter"></textarea>` +
      `<input class="lw-close-in" type="text" maxlength="120" spellcheck="true" placeholder="How you close…" aria-label="Your closing">` +
      '<div class="lw-paper-sign">Your name and seal are set beneath.</div>' +
      '</div>' +
      '<div class="lw-known"></div>' +
      '<div class="lw-cfoot"><div class="lw-cto"></div>' +
      `<span class="lw-seal-l">Seal &amp; send</span>` +
      `<button type="button" class="lw-sealbtn" data-act="send" title="Seal &amp; send" aria-label="Seal and send">${iconSvg('send')}</button>` +
      '</div>' +
      '</div>' +
      '</div>' +
      `<div class="lw-cpane lw-cpane-instrument"${tab === 'instrument' ? '' : ' hidden'}>` +
      '<div class="lw-instrument-hook" data-hook="instrument-composer"></div>' +
      '</div>' +
      '</div>';
    const pen = host.querySelector('.lw-pen') as HTMLTextAreaElement;
    pen.value = this.draft;
    (host.querySelector('.lw-greet-in') as HTMLInputElement).value = this.greetDraft;
    (host.querySelector('.lw-close-in') as HTMLInputElement).value = this.closeDraft;
    // A hand that is not his own writes a letter that is not the one he
    // meant — say so over the page, not after it is sealed.
    if (pen.parentElement) this.editorWarn = mountEditorWarning(pen.parentElement, { before: pen });
    this.paintPeople();
    this.paintKnown();
    this.paintAnswers();
    this.paintInstrumentHook();
    this.hydrateComposerSeal();
    this.refreshSend();
  }

  /** OI-2580: press the lord's own wax seal onto the composer's "Seal & send"
   *  button in place of the generic send icon (re-checked once `this.book` loads). */
  private hydrateComposerSeal(): void {
    const btn = this.q<HTMLButtonElement>('.lw-sealbtn');
    const base = this.api?.base, me = this.book?.me;
    if (!btn || !base || !me || btn.dataset.sealed === me) return;
    btn.dataset.sealed = me;
    void sealArmsOf(base, me).then((e) => {
      if (!e || !btn.isConnected || btn.dataset.sealed !== me) return;
      btn.classList.add('lw-wax-arms');
      Object.assign(btn.style, { background: 'none', border: 'none', boxShadow: 'none' });
      btn.title = `Seal & send (${armsTitle(e)})`;
      btn.innerHTML = sealSvg(e.arms, { px: sealPx('lg'), wax: 'blue', legend: sealLegend('', this.book?.me_name ?? '') });
      const svg = btn.querySelector('svg');
      if (svg) Object.assign(svg.style, { width: '100%', height: '100%', display: 'block', filter: 'drop-shadow(0 2px 3px rgba(0,0,0,0.45))' });
    });
  }

  // -------------------------------------------------------------------------
  // bf1104 WP-A: matters answered by letter
  // -------------------------------------------------------------------------

  /** What this letter answers, and the door to the recipient's other open matters. */
  private paintAnswers(): void {
    const host = this.q('.lw-mans');
    if (!host) return;
    const cid = this.targetCid;
    if (cid && this.mattersForCid !== cid) {
      this.mattersForCid = cid;
      this.mattersFor = null;
      this.mattersForP = this.loadMattersFor(cid);   // bf1107 F-LETTER-2: the docket read waits behind it
    }
    let html = '';
    if (this.answering.length) {
      // ORDERS TRAVEL: an order rides as an answer does (its row, its drop); dropped, it is not sent
      const carries = this.answering.some((a) => a.order);
      html += `<div class="lw-fhead">${ico('scroll')}<span>${carries ? 'This letter carries' : 'This letter answers'}</span></div>` +
        this.answering.map((a, i) => {
          const out = a.order ? 'Take this order out' : 'Take this answer out';
          return `<div class="lw-ans${a.order ? ' lw-ans-order' : ''}"><div class="lw-ans-t"><span class="lw-ans-line">${esc(a.line || 'A matter')}</span>` +
            `<span class="lw-ans-v">${esc(a.label)}</span></div>` +
            `<button type="button" class="lw-ans-x" data-act="ans-drop" data-i="${i}" title="${out}" aria-label="${out}">✕</button></div>`;
        }).join('');
    }
    const open = (this.mattersFor ?? []).filter((m) => !this.answering.some((a) => a.matter_id === m.id));
    if (cid && open.length) {
      html += `<button type="button" class="fo-btn lw-ans-btn${this.mattersForOpen ? ' on' : ''}" data-act="ans-open">` +
        `${ico('lozenge')}<span>${open.length === 1 ? 'A matter to answer' : `${open.length} matters to answer`}</span></button>`;
      if (this.mattersForOpen) {
        html += '<div class="lw-ans-list">' + open.map((m) => this.matterRowHtml(m, 'ans-pick', '')).join('') + '</div>';
      }
    }
    const note = this.notes.get('answers');
    if (note) html += `<div class="lw-note ${note.ok ? 'ok' : 'err'}">${esc(note.text)}</div>`;
    host.innerHTML = html;
    host.hidden = !html;
  }

  /** One matter with its answers as chips (the composer's list and a letter's own). */
  private matterRowHtml(m: LetterMatterRow, act: string, letterId: string): string {
    const chips: string[] = [];
    if (m.on_road) {
      chips.push(`<span class="lw-ans-road">${esc((m.on_road.days_left ?? 0) > 0
        ? `Your answer rides to ${m.on_road.to_name}.`
        : m.on_road.letter_id?.startsWith('page:')
          ? `Your page is carrying your answer to ${m.on_road.to_name}.`
          : `Your answer is in the post to ${m.on_road.to_name}.`)}</span>`);
    } else {
      for (const v of m.verbs ?? []) {
        if (!v.enabled) continue;
        const choices = (v.choices ?? []).filter((c) => c.enabled !== false);
        const one = (label: string, choice: string): string =>
          `<button type="button" class="tp-chip lw-ans-chip" data-act="${act}" data-id="${esc(m.id)}" data-verb="${esc(v.id)}"` +
          (choice ? ` data-choice="${esc(choice)}"` : '') + (letterId ? ` data-letter="${esc(letterId)}"` : '') +
          ` data-line="${esc(m.line)}" data-label="${esc(label)}">${esc(label)}</button>`;
        if (choices.length) for (const c of choices) chips.push(one(c.label, c.id));
        else chips.push(one(v.label, ''));
      }
    }
    if (act === 'ltr-ans' && this.links.openMatter) {
      chips.push(`<button type="button" class="tp-chip lw-ans-open" data-act="open-matter" data-id="${esc(m.id)}" title="The whole of it, in Before You">${ico('lozenge')}<span>See it in Before You</span></button>`);
    }
    return `<div class="lw-ans-row"><div class="lw-ans-line">${esc(m.line)}</div>` +
      // a lede that only repeats the line is not printed twice (report 214739)
      (m.lede && m.lede.trim() !== m.line.trim() ? `<div class="lw-ans-lede">${esc(m.lede)}</div>` : '') +
      `<div class="lw-ans-chips">${chips.join('')}</div></div>`;
  }

  private async loadMattersFor(cid: string): Promise<void> {
    if (!this.api) return;
    try {
      const r = await this.api.lettersMattersFor(cid);
      if (this.mattersForCid !== cid) return;
      this.mattersFor = r.matters ?? [];
    } catch {
      if (this.mattersForCid !== cid) return;
      this.mattersFor = [];
    }
    this.paintAnswers();
  }

  /** An answer joins the letter in hand: its line is set down on the page (his to edit). */
  private addAnswer(a: MatterLetterAnswer): void {
    const i = this.answering.findIndex((x) => x.matter_id === a.matter_id);
    if (i >= 0) this.answering.splice(i, 1, a);
    else if (this.answering.length >= MATTERS_MAX) {
      this.notes.set('answers', { text: `One letter carries at most ${MATTERS_MAX} answers.`, ok: false });
      this.paintAnswers();
      return;
    } else this.answering.push(a);
    if (this.recipients && !this.recipientsFromStand) void this.loadRecipients(this.seq);   // ride times from where he stands
    if (a.prefill && !this.draft.includes(a.prefill)) {
      this.draft = this.draft.trim() ? `${this.draft.trimEnd()}\n\n${a.prefill}` : a.prefill;
      const pen = this.q<HTMLTextAreaElement>('.lw-pen');
      if (pen) pen.value = this.draft;
      this.fillCourtesies();
    }
    this.notes.delete('answers');
    this.mattersForOpen = false;
    this.paintAnswers();
    this.refreshSend();
  }

  /** A matter answered from a letter or the composer's list: the server says how it travels.
   *  Nothing happens to the world here unless the soul stands before him (face to face). */
  private async answerMatter(d: DOMStringMap, from: 'composer' | 'letter'): Promise<void> {
    if (!this.api || this.busy || !d.id || !d.verb) return;
    const args: Record<string, unknown> = d.choice ? { choice: d.choice } : {};
    const noteKey = from === 'letter' && d.letter ? d.letter : 'answers';
    this.busy = true;
    let r: MatterActResult;
    try {
      r = await this.api.mattersAct({ matter_id: d.id, verb: d.verb, args });
    } catch {
      r = { ok: false, reason: 'It could not be answered just now.' };
    } finally {
      this.busy = false;
    }
    if (!r.ok && r.reason === 'by_letter' && r.letter_to?.cid) {
      const a: MatterLetterAnswer = {
        cid: r.letter_to.cid, name: r.letter_to.name, matter_id: r.matter_id || d.id,
        verb: r.verb || d.verb, choice: r.choice ?? d.choice ?? null, args,
        prefill: r.prefill || '', line: d.line || '', label: d.label || d.verb,
      };
      if (from === 'composer' && a.cid !== this.targetCid) {
        this.notes.set('answers', { text: `That answer goes to ${a.name}, not to this letter's reader.`, ok: false });
        this.paintAnswers();
        return;
      }
      if (from === 'composer') this.addAnswer(a);
      else this.openCompose({ to: a.cid, answering: a });
      return;
    }
    if (!r.ok && r.reason === 'by_pending' && r.inst_id) {
      this.openPending(r.inst_id);
      return;
    }
    const why = r.ok ? (r.lines?.[0] || 'It is done.') : (r.reason || 'It could not be answered.');
    if (r.ok) this.matchesAt = 0;   // bf1107 F-LETTER-2: a settled matter moves the docket
    this.notes.set(noteKey, { text: why, ok: r.ok });
    if (from === 'composer') {
      this.mattersForCid = '';  // read afresh
      this.paintAnswers();
    } else {
      await this.load();
      this.paint();
    }
  }

  /** MAKE KNOWN (user, 2026-10-19): up to three deeds he knows, set down
   *  in the letter; whoever reads it learns them. The list is fetched the
   *  first time the picker opens. */
  private paintKnown(): void {
    const host = this.q('.lw-known');
    if (!host) return;
    const chosen = [...this.madeKnown];
    const byId = new Map((this.knowable ?? []).map((d) => [d.deed_id, d]));
    let html =
      `<button type="button" class="fo-btn lw-known-btn${this.knownOpen ? ' on' : ''}" data-act="known">` +
      `${ico('scroll')}<span>Make known…</span>${chosen.length ? `<span class="lw-count">${chosen.length}</span>` : ''}</button>`;
    if (chosen.length) {
      html += '<ul class="lw-known-chosen">' + chosen
        .map((id) => `<li>${esc(byId.get(id)?.text ?? 'A deed you know')}</li>`)
        .join('') + '</ul>';
    }
    if (this.knownOpen) {
      if (this.knowable === null) {
        html += `<div class="lw-wait">${this.knowableFailed ? 'Nothing comes to mind just now.' : 'Calling to mind what you know…'}</div>`;
      } else if (!this.knowable.length) {
        html += '<div class="lw-wait">You know of nothing worth setting down.</div>';
      } else {
        html += '<div class="lw-known-list">' + this.knowable
          .map((d) => {
            const on = this.madeKnown.has(d.deed_id);
            const full = !on && this.madeKnown.size >= KNOWN_MAX;
            // The shared deed row (deedRow.ts), its tick first, with the
            // how-I-know stamp from the row's own `via` (none sent: no stamp, never a guess).
            return deedRowHtml({
              id: d.deed_id, kind: '', kindLabel: '', head: cap(d.text), date: '',
              via: d.via, belief: d.via ? d.belief : undefined,
            }, {
              selected: on, cls: 'lw-known-row', compact: true,
              attrs: `data-act="know" data-id="${esc(d.deed_id)}"${full ? ' disabled' : ''}`,
              lead: `<span class="lw-known-tick" aria-hidden="true">${on ? '✓' : ''}</span>`,
            });
          })
          .join('') + '</div>';
      }
    }
    html += this.visitHtml();
    html += this.matchesHtml();
    html += this.offersHtml();
    html += this.blackmailHtml();
    html += this.sellHtml();
    host.innerHTML = html;
  }

  // -------------------------------------------------------------------------
  // A VISIT (11-05): the letter he writes IS the invitation. Its day, stay and
  // purpose are set here; sealing it sends /api/visits/invite or /ask with his
  // own words as the body. Clicks only (no free text beyond the letter itself).
  // -------------------------------------------------------------------------

  private resetVisit(): void {
    this.visitOpen = false;
    this.visitMode = null;
    this.visitOpts = null;
    this.visitFor = null;
    this.visitFailed = false;
    this.visitDay = null;
    this.visitWantDay = null;
    this.visitStay = 3;
    this.visitPurpose = null;
    this.visitCostKey = '';
    this.visitWarn = '';
  }

  /** The visit is set and may be sealed with this letter. */
  private visitArmed(): boolean {
    const o = this.visitOpts;
    return this.visitOpen && !!o && !!this.targetCid && this.visitFor === this.targetCid
      && !!this.visitMode && !!o.modes[this.visitMode]?.ok
      && !!this.visitPurpose && this.visitDay != null;
  }

  private async loadVisitOpts(cid: string): Promise<void> {
    if (!this.api) return;
    try {
      const o = await this.api.visitsOptions(cid);
      if (this.visitFor !== cid) return;   // he turned to another recipient meanwhile
      this.visitOpts = o;
      this.visitStay = o.stay?.default ?? 3;
    } catch (err) {
      if (this.visitFor !== cid) return;
      this.visitFailed = true;
      console.error('[letters] visit options failed:', err);
    }
    this.paintKnown();
    this.refreshSend();
  }

  private visitHtml(): string {
    const cid = this.targetCid;
    if (!cid) {
      // opened from the calendar: the day waits for him to choose whom to bid
      return this.visitWantDay != null
        ? `<div class="lw-wait">Choose whom to bid come on ${esc(dayWords(this.visitWantDay))}.</div>`
        : '';
    }
    if (this.visitFor !== cid) {
      this.visitFor = cid;
      this.visitOpts = null;
      this.visitFailed = false;
      this.visitMode = null;
      this.visitPurpose = null;
      this.visitDay = null;
      if (this.visitOpen) void this.loadVisitOpts(cid);
    }
    const armed = this.visitArmed();
    let html =
      `<button type="button" class="fo-btn lw-known-btn${this.visitOpen ? ' on' : ''}" data-act="visit">` +
      `${ico('travel')}<span>A visit…</span>${armed ? '<span class="lw-count">1</span>' : ''}</button>`;
    if (!this.visitOpen) return html;
    const o = this.visitOpts;
    if (!o) {
      return html + `<div class="lw-wait">${this.visitFailed ? 'No visit can be named just now.' : 'Reckoning the roads…'}</div>`;
    }
    const modes: Array<['invite' | 'ask', string]> = [['invite', 'Bid them come to you'], ['ask', 'Ask to go to them']];
    const avail = modes.filter(([m]) => o.modes[m]?.ok);
    if (!avail.length) {
      const why = o.modes.invite?.reason || o.modes.ask?.reason || 'No visit can be arranged with them.';
      return html + `<div class="lw-wait">${esc(why)}</div>`;
    }
    if (!this.visitMode || !o.modes[this.visitMode]?.ok) this.visitMode = avail[0][0];
    const m = o.modes[this.visitMode];
    const earliest = m.earliest_arrive_day ?? o.today + 1;
    const latest = o.today + 180;
    if (this.visitDay == null) this.visitDay = Math.max(earliest, this.visitWantDay ?? earliest);
    this.visitDay = Math.min(latest, Math.max(earliest, this.visitDay));
    const purposes = m.purposes ?? [];
    if (!this.visitPurpose || !purposes.some((p) => p.id === this.visitPurpose)) {
      this.visitPurpose = purposes[0]?.id ?? null;
    }
    const day = this.visitDay;
    const step = (n: number, label: string, off: boolean): string =>
      `<button type="button" class="fo-pill lw-visit-step" data-act="visit-day" data-id="${n}"${off ? ' disabled' : ''}>${label}</button>`;
    const stayStep = (n: number, label: string, off: boolean): string =>
      `<button type="button" class="fo-pill lw-visit-step" data-act="visit-stay" data-id="${n}"${off ? ' disabled' : ''}>${label}</button>`;
    html += '<div class="lw-visit">';
    if (avail.length > 1) {
      html += '<div class="lw-visit-row">' + avail
        .map(([k, label]) =>
          `<button type="button" class="fo-pill lw-visit-pill${this.visitMode === k ? ' on' : ''}" data-act="visit-mode" data-id="${k}">${esc(label)}</button>`)
        .join('') + '</div>';
    } else {
      html += `<div class="lw-visit-row"><span class="lw-visit-k">${esc(avail[0][1])}</span></div>`;
    }
    html += `<div class="lw-visit-row"><span class="lw-visit-k">${this.visitMode === 'invite' ? 'To come on' : 'To arrive on'}</span>` +
      step(-7, '«', day - 7 < earliest) + step(-1, '‹', day - 1 < earliest) +
      `<span class="lw-visit-v">${esc(dayWords(day))}</span>` +
      step(1, '›', day + 1 > latest) + step(7, '»', day + 7 > latest) + '</div>';
    const s = this.visitStay;
    html += `<div class="lw-visit-row"><span class="lw-visit-k">To stay</span>` +
      stayStep(-1, '−', s <= o.stay.min) +
      `<span class="lw-visit-v">${s} ${s === 1 ? 'day' : 'days'}</span>` +
      stayStep(1, '+', s >= o.stay.max) + '</div>';
    if (purposes.length) {
      html += '<div class="lw-visit-row lw-visit-wrap"><span class="lw-visit-k">For</span>' + purposes
        .map((p) =>
          `<button type="button" class="fo-pill lw-visit-pill${this.visitPurpose === p.id ? ' on' : ''}" data-act="visit-purpose" data-id="${esc(p.id)}">${esc(p.label)}</button>`)
        .join('') + '</div>';
    }
    if (this.visitWantDay != null && this.visitWantDay < earliest) {
      html += `<div class="lw-wait">The road will not allow ${esc(dayWords(this.visitWantDay))}; ${esc(dayWords(earliest))} is the soonest.</div>`;
    }
    if (this.visitMode === 'invite') {
      const key = `${cid}|${s}`;
      if (key !== this.visitCostKey) {
        this.visitCostKey = key;
        this.visitWarn = '';
        void this.loadVisitCost(cid, s, key);
      }
      const warn = {
        larder: 'Your larder will not feed their train so long.',
        purse: 'Your purse will not keep their table so long.',
        both: 'Neither your larder nor your purse will bear their train so long.',
      }[this.visitWarn as 'larder' | 'purse' | 'both'];
      if (warn) html += `<div class="lw-wait lw-visit-warn">${esc(warn)}</div>`;
    }
    html += '</div>';
    return html;
  }

  private async loadVisitCost(cid: string, stay: number, key: string): Promise<void> {
    if (!this.api) return;
    try {
      const c = await this.api.visitsCost(cid, stay);
      if (this.visitCostKey !== key) return;   // he changed the stay or the recipient meanwhile
      this.visitWarn = c.warn || '';
      if (this.visitWarn) this.paintKnown();
    } catch {
      /* an older server: no warning */
    }
  }

  /** Seal the letter as a visit: its body is his own words (may be bare: the
   *  server sets down the plain terms). A visit rides alone - other papers set
   *  beside this letter would be lost, so they must be set aside first. */
  private async sendVisit(cid: string, body: string): Promise<void> {
    if (!this.api || !this.visitMode || this.visitDay == null || !this.visitPurpose) return;
    const carriesMore = this.answering.some((a) => a.cid === cid) || this.madeKnown.size > 0
      || this.chosenMatches.size > 0;
    if (carriesMore) {
      this.notes.set('send', { text: 'A visit goes in a letter of its own: set the other papers aside.', ok: false });
      this.refreshSend();
      return;
    }
    this.busy = true;
    this.notes.delete('send');
    this.refreshSend();
    try {
      const res = await this.api.visitsPropose(this.visitMode, {
        cid, arrive_day: this.visitDay, stay_days: this.visitStay, purpose: this.visitPurpose,
        body, greeting: this.greetDraft.trim(), closing: this.closeDraft.trim(),
      });
      if (!res.ok) {
        this.notes.set('send', { text: res.reason || 'It cannot be arranged.', ok: false });
        this.pushEvent(`(${res.reason || 'It cannot be arranged.'})`);
        return;
      }
      window.dispatchEvent(new CustomEvent('sovereign:visits-changed'));
      this.emitMailSync(true);
      if (res.narration) this.pushEvent(`(${res.narration})`);
      this.notes.set(`sent:${cid}`, { text: res.narration || 'The letter is sealed.', ok: true });
      this.draft = '';
      this.greetDraft = '';
      this.closeDraft = '';
      this.knownOpen = false;
      this.targetCid = null;
      this.intent = 'news';
      this.resetComposeOffers();
      this.resetVisit();
      this.busy = false;
      this.view = { mode: 'thread', cid, focus: res.letter_id || null };
      this.scrolledFor = null;
      await this.load();
      if (!this.thread(cid)) this.view = { mode: 'home' };
      this.paint();
    } catch (err) {
      const detail = (err as { detail?: unknown }).detail;
      const text = typeof detail === 'string' && detail ? detail : 'The letter would not seal — try again.';
      this.notes.set('send', { text, ok: false });
      this.pushEvent(`(${text})`);
      console.error('[letters] visit send failed:', err);
    } finally {
      this.busy = false;
      this.refreshSend();
    }
  }

  /** PUT A PRICE ON YOUR SILENCE (C7), in the Make known dress: shown only
   *  when he holds a secret on the recipient. The secret, then the price,
   *  then a two-step seal - and it goes at once, as its own letter, signed
   *  (a demand is never anonymous), with what that means said beside it. */
  private blackmailHtml(): string {
    const cid = this.targetCid;
    if (!cid) return '';
    if (this.bmFor !== cid) {
      this.bmFor = cid;
      this.bmDeeds = null;
      this.bmOpen = false;
      this.bmDeed = null;
      this.bmPrice = null;
      this.bmNote = null;
      void this.loadLeverage(cid);
    }
    const deeds = (this.bmDeeds ?? []).filter((d) => blackmailPrices(d, fmtLSD).length > 0);
    const made = this.madeDemands.filter((m) => m.cid === cid);
    if (!deeds.length && !made.length && !this.bmNote) return '';
    let html = '';
    if (deeds.length) {
      html +=
        `<button type="button" class="fo-btn lw-known-btn${this.bmOpen ? ' on' : ''}" data-act="bm-open">` +
        `${ico('pry')}<span>Put a price on your silence…</span>${made.length ? `<span class="lw-count">${made.length}</span>` : ''}</button>`;
    }
    if (made.length) {
      html += '<ul class="lw-known-chosen lw-offer-made">' + made.map((m) => `<li>${esc(m.line)}</li>`).join('') + '</ul>' +
        '<div class="lw-known-note">Sealed and sent already, under its own seal and your name: it does not wait on this letter, and it cannot be called back.</div>';
    }
    if (this.bmNote) html += `<div class="lw-note ${this.bmNote.ok ? 'ok' : 'err'}">${esc(this.bmNote.text)}</div>`;
    if (!this.bmOpen || !deeds.length) return html;
    const deed = deeds.find((d) => d.deed_id === this.bmDeed) ?? (deeds.length === 1 ? deeds[0] : null);
    if (!deed) {
      html += '<div class="lw-known-note">What do you hold over them?</div>' +
        '<div class="lw-known-list">' + deeds.map((d) =>
          `<button type="button" class="lw-row lw-known-row" data-act="bm-deed" data-id="${esc(d.deed_id)}">` +
          `${ico('known', 'lw-known-tick')}<span class="lw-rn"><span class="lw-name">${esc(d.sentence)}</span></span></button>`).join('') +
        '</div>';
      return html;
    }
    const prices = blackmailPrices(deed, fmtLSD);
    html += '<ul class="lw-known-chosen"><li>' + esc(deed.sentence) + '</li></ul>';
    if (deeds.length > 1) {
      html += `<button type="button" class="fo-btn lw-known-btn" data-act="bm-deed" data-id="">${ico('chevron-left')}<span>Another secret</span></button>`;
    }
    html += `<div class="lw-known-note">Your price for keeping it${deed.extort_count > 0
      ? ` (you have pressed them on it ${deed.extort_count === 1 ? 'once' : `${deed.extort_count} times`} before)` : ''}:</div>`;
    let group = '';
    html += '<div class="lw-known-list">';
    for (const p of prices) {
      if (p.group !== group) {
        group = p.group;
        html += `<div class="lw-known-note lw-bm-group">${esc(group)}</div>`;
      }
      const on = this.bmPrice === p.key;
      html += `<button type="button" class="lw-row lw-known-row${on ? ' on' : ''}" data-act="bm-price" data-key="${esc(p.key)}">` +
        `<span class="lw-known-tick" aria-hidden="true">${on ? '✓' : ''}</span>` +
        `<span class="lw-rn"><span class="lw-name">${esc(p.label)}</span></span></button>`;
    }
    html += '</div>';
    if (prices.some((p) => p.key === this.bmPrice)) {
      html += `<button type="button" class="fo-btn lw-known-btn lw-bm-seal" data-act="bm-send" data-id="${esc(deed.deed_id)}">` +
        `${ico('pry')}<span>Attach demand to this letter</span></button>`;
    }
    html += '<div class="lw-known-note">It rides in this letter under your seal: they will know it is you who asks. ' +
      'A letter can be taken on the road, and whoever reads it learns the secret and that you put a price on it, which is extortion. ' +
      'Paid, the secret stays yours; refused, it goes to those it would hurt most.</div>';
    return html;
  }

  /** SELL WHAT YOU KNOW (C8), in the Make known dress: shown only when he
   *  has something to sell this recipient (secrets he holds, or figures he
   *  sees from his seat). The soul, then the price; the sale rides in the
   *  letter he is writing and is minted when it is sealed. */
  private sellHtml(): string {
    const cid = this.targetCid;
    if (!cid) return '';
    if (this.boFor !== cid) {
      this.boFor = cid;
      this.boTargets = null;
      this.boOpen = false;
      this.boPick = null;
      this.boPrice = null;
      void this.loadSellable(cid);
    }
    const ts = this.boTargets ?? [];
    if (!ts.length) return '';
    const pick = ts.find((t) => t.target_cid === this.boPick) ?? null;
    const label = ts.length === 1 ? `Sell what you know of ${ts[0].target_name}…` : 'Sell what you know…';
    let html =
      `<button type="button" class="fo-btn lw-known-btn${this.boOpen ? ' on' : ''}" data-act="bo-open">` +
      `${ico('pry')}<span>${esc(label)}</span>${pick && this.boPrice ? '<span class="lw-count">1</span>' : ''}</button>`;
    if (pick && this.boPrice) {
      html += '<ul class="lw-known-chosen"><li>' +
        esc(`What you know of ${pick.target_name}, for ${fmtLSD(this.boPrice)}`) + '</li></ul>';
    }
    if (!this.boOpen) return html;
    if (ts.length > 1 || !pick) {
      html += '<div class="lw-known-note">Whose secrets?</div><div class="lw-known-list">' + ts.map((t) => {
        const on = t.target_cid === this.boPick;
        return `<button type="button" class="lw-row lw-known-row${on ? ' on' : ''}" data-act="bo-pick" data-id="${esc(t.target_cid)}">` +
          `<span class="lw-known-tick" aria-hidden="true">${on ? '✓' : ''}</span>` +
          `<span class="lw-rn"><span class="lw-name">${esc(cap(sellWhat(t)))}</span></span></button>`;
      }).join('') + '</div>';
    }
    if (pick) {
      html += '<div class="lw-known-note">Your price:</div><div class="lw-known-list">';
      for (const [p, l] of sellPrices(pick.price_d)) {
        const on = this.boPrice === p;
        html += `<button type="button" class="lw-row lw-known-row${on ? ' on' : ''}" data-act="bo-price" data-key="${p}">` +
          `<span class="lw-known-tick" aria-hidden="true">${on ? '✓' : ''}</span>` +
          `<span class="lw-rn"><span class="lw-name">${esc(`${fmtLSD(p)} — ${l}`)}</span></span></button>`;
      }
      html += '</div>';
      if (this.boPrice) {
        html += `<button type="button" class="fo-btn lw-known-btn" data-act="bo-clear">${ico('chevron-left')}<span>Sell nothing</span></button>`;
      }
    }
    html += '<div class="lw-known-note">It rides in this letter, under your seal: your words are the offer, and what you sell goes with it. ' +
      'They learn it when they read it, and send the silver back by their courier if they will pay. ' +
      'A letter can be taken on the road, and whoever reads it learns that you sold your knowledge of them, which is treason.</div>';
    return html;
  }

  private async loadSellable(cid: string): Promise<void> {
    if (!this.api) return;
    const mine = ++this.boSeq;
    try {
      const r = await this.api.lettersSellable(cid);
      if (mine !== this.boSeq || this.boFor !== cid) return;
      this.boTargets = r?.targets ?? [];
    } catch (err) {
      if (mine !== this.boSeq || this.boFor !== cid) return;
      console.warn('[letters] sellable unread:', err);
      this.boTargets = [];
    }
    if (this.view.mode === 'compose') this.paintKnown();
  }

  /** A traitor's offer answered from its letter (POST /api/letter/send with
   *  betray_answer): the answer is written on the letter, the book is read
   *  afresh, and the card turns to how it stands. */
  private async answerBetray(letterId: string, choice: 'pay' | 'spurn' | 'expose', purse?: BetrayPurse): Promise<void> {
    if (!this.api || this.busy) return;
    this.busy = true;
    let ok = false;
    let why = '';
    try {
      const r = await this.api.letterBetrayAnswer(letterId, choice, purse);
      ok = r.status === 'ok';
    } catch (err) {
      const detail = (err as { detail?: unknown }).detail;
      why = typeof detail === 'string' ? (BO_REFUSAL[detail] ?? detail) : 'It could not be answered just now.';
    } finally {
      this.busy = false;
    }
    if (ok) {
      const text = choice === 'pay'
        ? `The silver is counted out of ${purse === 'treasury' ? 'the treasury' : 'your purse'} and sealed in with your letter.`
        : choice === 'spurn' ? 'You let it lie.'
          : 'Word of the treachery goes under your seal to the one it betrays.';
      this.notes.set(letterId, { text, ok: true });
      this.pushEvent(`(${text})`);
      const status = choice === 'pay' ? 'paying' : choice === 'spurn' ? 'spurned' : 'exposed';
      const read = this.opened.get(letterId);
      if (read?.betray_offer) this.opened.set(letterId, { ...read, betray_offer: { ...read.betray_offer, status } });
      const seen = this.boViews.get(letterId);
      if (seen) this.boViews.set(letterId, { ...seen, status });
    } else {
      this.notes.set(letterId, { text: why.charAt(0).toUpperCase() + why.slice(1) + (/[.!?]$/.test(why) ? '' : '.'), ok: false });
    }
    await this.load();
  }

  private async loadLeverage(cid: string): Promise<void> {
    if (!this.api) return;
    const mine = ++this.bmSeq;
    try {
      const r = await this.api.lettersLeverage(cid);
      if (mine !== this.bmSeq || this.bmFor !== cid) return;
      this.bmDeeds = r?.deeds ?? [];
    } catch (err) {
      if (mine !== this.bmSeq || this.bmFor !== cid) return;
      console.warn('[letters] leverage unread:', err);
      this.bmDeeds = [];
    }
    if (this.view.mode === 'compose') this.paintKnown();
  }

  /** Seal the demand (POST /api/letters/blackmail): its answer is written
   *  under the button, never a pop-up. */
  private async sendDemand(deedId: string): Promise<void> {
    const cid = this.targetCid;
    const deed = (this.bmDeeds ?? []).find((d) => d.deed_id === deedId);
    const price = deed ? blackmailPrices(deed, fmtLSD).find((p) => p.key === this.bmPrice) : undefined;
    if (!this.api || !cid || !deed || !price || this.busy) return;
    this.busy = true;
    const gen = this.composeGen;
    let r: { ok: boolean; reason?: string; narration?: string };
    try {
      r = await this.api.lettersBlackmail(cid, price.spec);
    } catch {
      r = { ok: false, reason: 'The letter could not be sealed just now.' };
    } finally {
      this.busy = false;
    }
    if (gen !== this.composeGen) return;
    if (r.ok) {
      this.madeDemands.push({ cid, line: `${cap(price.short)}, for keeping quiet that ${deed.sentence.replace(/[.]+$/, '')}.` });
      this.bmNote = { text: r.narration || 'You seal the letter and leave it for the post.', ok: true };
      this.bmOpen = false;
      this.bmDeed = null;
      this.bmPrice = null;
      // the secret now has a demand riding: it leaves the list
      void this.loadLeverage(cid);
      void this.load();
    } else {
      const why = r.reason || 'it could not be sealed';
      this.bmNote = { text: why.charAt(0).toUpperCase() + why.slice(1) + (/[.!?]$/.test(why) ? '' : '.'), ok: false };
    }
    if (this.isOpen() && this.view.mode === 'compose') this.paintKnown();
  }

  /** The matches this letter may tell its recipient of: those on the docket
   *  whose telling names him (contracts.cards' untold of the lord's side, no
   *  word already riding to them). */
  private tellableMatches(): { iid: string; line: string }[] {
    const cid = this.targetCid;
    if (!cid) return [];
    const out: { iid: string; line: string }[] = [];
    for (const m of this.matches ?? []) {
      if (m.source !== 'contract') continue;
      const tell = (m.verbs ?? []).find((v) => v.id === 'tell' && v.enabled);
      const iid = String(m.ref?.iid ?? '');
      if (iid && tell?.choices?.some((c) => c.id === cid && c.enabled !== false)) out.push({ iid, line: m.line });
    }
    return out;
  }

  /** TELL OF A MATCH (deed reactions P6), in the Make known dress: a button,
   *  the matches chosen, and the list. Only for a recipient one may be told
   *  to; a match chosen for another recipient falls away. */
  private matchesHtml(): string {
    const can = this.tellableMatches();
    if (this.matches !== null) {
      for (const id of [...this.chosenMatches]) if (!can.some((x) => x.iid === id)) this.chosenMatches.delete(id);
    }
    if (this.matches !== null && !can.length) return '';
    if (this.matches === null && !this.matchesOpen && !this.chosenMatches.size) {
      // Unread yet: read the docket as soon as a recipient is chosen (as the offers do), and
      // show the button only once it is known a match stands to tell THEM. It used to show for
      // everyone and vanish when pressed with nothing to tell — the player never learned what
      // it was (user 11-03). A docket that could not be read keeps the button, to ask again.
      if (!this.targetCid) return '';
      if (!this.matchesFailed) {
        void this.loadMatches();
        return '';
      }
      return `<button type="button" class="fo-btn lw-known-btn" data-act="matches" title="${esc(MATCH_TIP)}">${ico('hold-hands')}<span>Tell of a match…</span></button>`;
    }
    const chosen = can.filter((x) => this.chosenMatches.has(x.iid));
    let html =
      `<button type="button" class="fo-btn lw-known-btn${this.matchesOpen ? ' on' : ''}" data-act="matches" title="${esc(MATCH_TIP)}">` +
      `${ico('hold-hands')}<span>Tell of a match…</span>${chosen.length ? `<span class="lw-count">${chosen.length}</span>` : ''}</button>`;
    if (chosen.length) {
      html += '<ul class="lw-known-chosen">' + chosen.map((x) => `<li>${esc(cap(x.line))}</li>`).join('') + '</ul>';
    }
    if (this.matchesOpen) {
      if (this.matches === null) {
        html += `<div class="lw-wait">${this.matchesFailed ? 'The docket cannot be read just now.' : 'Reading the docket…'}</div>`;
      } else {
        html += '<div class="lw-known-list">' + can
          .map((x) => {
            const on = this.chosenMatches.has(x.iid);
            return `<button type="button" class="lw-row lw-known-row${on ? ' on' : ''}" data-act="match" data-id="${esc(x.iid)}">` +
              `<span class="lw-known-tick" aria-hidden="true">${on ? '✓' : ''}</span>` +
              `<span class="lw-rn"><span class="lw-name">${esc(cap(x.line))}</span></span></button>`;
          })
          .join('') + '</div>' +
          '<div class="lw-known-note">They are told of it when the letter reaches them, and their answer rides back to you.</div>';
      }
    }
    return html;
  }

  private async loadMatches(): Promise<void> {
    if (!this.api || this.matches !== null || this.matchesLoading) return;
    this.matchesLoading = true;
    try {
      // bf1107 F-LETTER-2: the whole docket (6 s behind the lock in report 112241) no longer
      // races the recipient's own matters_for: the page's answers come first, then this.
      await new Promise((r) => setTimeout(r, 0));
      if (this.mattersForP) await this.mattersForP;
      const v = await this.api.matters();
      this.matches = v.matters ?? [];
      this.matchesAt = performance.now();
      this.matchesFailed = false;
    } catch {
      this.matchesFailed = true;
    } finally {
      this.matchesLoading = false;
    }
    this.paintKnown();
  }

  /** MAKE AN OFFER (Knights U2), in the Make known dress: a button, the
   *  offers already made to this recipient, and the list. The list is read
   *  as soon as a recipient is chosen, so the button shows only when
   *  something stands to them by letter (and when the clerk could not say,
   *  so the lord may ask again). */
  private offersHtml(): string {
    const cid = this.targetCid;
    if (!cid) return '';
    if (this.offersFor !== cid) {
      // a new name: what stood to the last one is nothing to this one
      this.offersFor = cid;
      this.offers = null;
      this.offersFailed = false;
      this.offersOpen = false;
      void this.loadOffers(cid);
    }
    const list = this.offers ?? [];
    const made = this.madeOffers.filter((m) => m.cid === cid);
    const canAsk = list.length > 0 || this.offersFailed;
    if (!canAsk && !made.length) return '';
    let html = '';
    if (canAsk) {
      html +=
        `<button type="button" class="fo-btn lw-known-btn${this.offersOpen ? ' on' : ''}" data-act="offers">` +
        `${ico('quill')}<span>Make an offer…</span>${made.length ? `<span class="lw-count">${made.length}</span>` : ''}</button>`;
    }
    if (made.length) {
      html += '<ul class="lw-known-chosen lw-offer-made">' + made
        .map((m) => `<li><span class="lw-offer-k">${esc(m.label)}</span>${m.lines.length ? ` — ${esc(m.lines.join(' '))}` : ''}</li>`)
        .join('') + '</ul>' +
        '<div class="lw-known-note">Sent already, under its own seal: it does not wait on this letter, it cannot be called back, and setting the letter aside does not recall it.</div>';
    }
    if (this.offersOpen && canAsk) {
      if (this.offersFailed) {
        html += `<div class="lw-wait">${this.offersLoading ? 'Asking your clerk…' : 'Your clerk cannot say just now what may be offered. Press again to ask.'}</div>`;
      } else {
        html += '<div class="lw-known-list">' + list
          .map((o, i) =>
            `<button type="button" class="lw-row lw-known-row lw-offer-row" data-act="offer" data-i="${i}" data-kind="${esc(o.kind)}"${this.offerLeaf ? ' disabled' : ''}>` +
            `${ico(offerIcon(o.kind), 'lw-known-tick')}` +
            `<span class="lw-rn"><span class="lw-name">${esc(o.label)}</span></span></button>`)
          .join('') + '</div>' +
          '<div class="lw-known-note">Confirmed, an offer is sealed and sent at once, under its own seal, ahead of this letter.</div>';
      }
    }
    return html;
  }

  private async loadOffers(cid: string): Promise<void> {
    if (!this.api) return;
    const mine = ++this.offersSeq;
    this.offersLoading = true;
    try {
      const list = await fetchOffers(this.api, cid, 'letter');
      if (mine !== this.offersSeq || this.offersFor !== cid) return;
      // the server leaves knighting out of a letter; never draw one regardless
      this.offers = list.filter((o) => o.kind !== 'knighting');
      this.offersFailed = false;
    } catch (err) {
      if (mine !== this.offersSeq || this.offersFor !== cid) return;
      console.warn('[letters] offers unread:', err);
      // a refresh that fails keeps the list it had (the leaf's Confirm is
      // checked by the server again, and says why when it no longer stands)
      if (this.offers === null) this.offersFailed = true;
    }
    this.offersLoading = false;
    if (this.view.mode === 'compose') this.paintKnown();
  }

  /** A matter's answer written into the pen also sets the courtesies he left blank: their
   *  name to greet them and a plain sign-off (user, report 20261104-214829: "when autofilling
   *  a letter, include their name and a sign-off"). Never over what he typed himself. */
  private fillCourtesies(): void {
    const cid = this.targetCid;
    if (!cid) return;
    if (!this.greetDraft.trim()) {
      const name = this.recipients?.find((r) => r.cid === cid)?.name
        || (this.book?.threads ?? []).find((t) => t.cid === cid)?.name
        || this.answering.find((a) => a.cid === cid)?.name || '';
      if (name) this.greetDraft = `${name},`;
    }
    if (!this.closeDraft.trim()) this.closeDraft = 'By my hand';
    const g = this.q<HTMLInputElement>('.lw-greet-in');
    if (g) g.value = this.greetDraft;
    const c = this.q<HTMLInputElement>('.lw-close-in');
    if (c) c.value = this.closeDraft;
  }

  /** The name the offer leaf writes ("By letter, to …"). */
  private recipientName(cid: string): string {
    return this.recipients?.find((r) => r.cid === cid)?.name
      || (this.book?.threads ?? []).find((t) => t.cid === cid)?.name
      || 'your correspondent';
  }

  /** One listed offer into its leaf (offerForms.openOfferForm). The leaf
   *  posts the offer itself; what comes back is listed under the button. */
  private openOffer(i: number, kind: string): void {
    const cid = this.targetCid;
    const item = this.offers?.[i];
    if (!this.api || !cid || !item || item.kind !== kind || this.offerLeaf) return;
    const name = this.recipientName(cid);
    const gen = this.composeGen;
    const mine = ++this.offerLeafSeq;
    this.offerLeaf = mine;
    this.shieldVeil();
    try {
      openOfferForm(item, {
        targetId: cid,
        targetName: name,
        channel: 'letter',
        api: this.api,
        onDone: (r) => {
          const lines = offerNarration(r, item, name);
          for (const line of lines) this.pushEvent(`(${line})`);
          if (gen !== this.composeGen) return;
          this.madeOffers.push({ cid, label: item.label, lines });
          // what stands to them may have changed with it
          if (this.offersFor === cid) void this.loadOffers(cid);
          // ...and the docket: an offer of a match may have made one to tell (Argon 11-03)
          if (!this.chosenMatches.size && !this.matchesOpen) this.matches = null;
          if (this.isOpen() && this.view.mode === 'compose') this.paintKnown();
        },
        onClose: () => {
          if (this.offerLeaf !== mine) return;
          this.offerLeaf = 0;
          if (this.isOpen() && this.view.mode === 'compose') this.paintKnown();
        },
      });
    } catch (err) {
      console.error('[letters] the offer leaf would not open:', err);
      if (this.offerLeaf === mine) this.offerLeaf = 0;
    }
    if (this.offerLeaf === mine) this.paintKnown();
  }

  /** A double-click on an offer row: its second press must not land on the
   *  leaf's veil just raised (ModalFrame closes on a backdrop pointerdown). */
  private shieldVeil(): void {
    const stop = (e: Event): void => {
      const t = e.target as HTMLElement | null;
      if (t?.classList.contains('ofr-panel')) {
        e.preventDefault();
        e.stopPropagation();
      }
    };
    window.addEventListener('pointerdown', stop, true);
    window.setTimeout(() => window.removeEventListener('pointerdown', stop, true), 400);
  }

  private async loadKnowable(): Promise<void> {
    if (!this.api || this.knowable !== null) return;
    const forCid = this.targetCid;
    try {
      const r = await this.api.lettersTellable(forCid);
      if (forCid !== this.targetCid) return;   // the reader changed while it loaded
      this.knowable = r.deeds ?? [];
      this.knowableFailed = false;
    } catch {
      this.knowableFailed = true;
    }
    this.paintKnown();
  }

  /** THE INSTRUMENT HOOK — empty until a later phase sets the composer. */
  private paintInstrumentHook(): void {
    const host = this.q('.lw-instrument-hook');
    if (!host || this.composeTab !== 'instrument' || host.dataset.drawn === '1') return;
    host.dataset.drawn = '1';
    const hook = LetterPanel.instrumentComposer;
    if (hook && this.api) {
      hook(host, {
        api: this.api,
        recipientCid: this.targetCid,
        done: () => {
          void this.load();
          this.view = { mode: 'home' };
          this.paint();
        },
      });
      return;
    }
    host.innerHTML =
      `<div class="lw-blank">${ico('scroll')}<div>Terms, matches, alliances and calls to arms are drawn up from the books that concern them.</div></div>`;
  }

  /** The names he can put on a letter: his correspondents who hold a title
   *  first, then his other correspondents, then everyone else he knows. */
  private orderedRecipients(): Recipient[] {
    const list = this.recipients ?? [];
    const rank = new Map<string, number>();
    for (const t of this.book?.threads ?? []) rank.set(t.cid, t.title_name ? 0 : 1);
    return [...list].sort((a, b) => {
      const ra = rank.get(a.cid) ?? 2;
      const rb = rank.get(b.cid) ?? 2;
      return ra - rb || a.name.localeCompare(b.name);
    });
  }

  private paintPeople(): void {
    const host = this.q('.lw-people');
    if (!host) return;
    const keep = host.scrollTop;
    if (this.recipients === null) {
      host.innerHTML = `<div class="lw-wait">${this.recipientsFailed ? 'No names come to mind.' : 'Calling the names to mind…'}</div>`;
      return;
    }
    const q = this.filter.trim().toLowerCase();
    const shown = this.orderedRecipients()
      .filter((r) => !q || r.name.toLowerCase().includes(q) || r.hint.toLowerCase().includes(q) || r.role.toLowerCase().includes(q))
      .slice(0, 60);
    if (!shown.length) {
      host.innerHTML = `<div class="lw-wait">${q ? 'No such name among those you know.' : 'You know no one to write to.'}</div>`;
      return;
    }
    host.innerHTML = shown
      .map((r) => {
        const on = this.targetCid === r.cid;
        const sub = [r.role, r.hint].filter(Boolean).join(' · ');
        return (
          `<button type="button" class="lw-row lw-person${on ? ' on' : ''}" data-act="to" data-cid="${esc(r.cid)}">` +
          this.face(r.cid, r.name, undefined, 'sm') +
          `<span class="lw-rn"><span class="lw-name">${esc(r.name)}</span>` +
          `<span class="lw-role">${esc(sub)}</span></span></button>`
        );
      })
      .join('');
    this.hydrateSeals(host);
    host.scrollTop = keep;
  }

  private refreshSend(): void {
    const btn = this.q<HTMLButtonElement>('.lw-sealbtn');
    const pen = this.q<HTMLTextAreaElement>('.lw-pen');
    if (!btn || !pen) return;
    // an answer attached seals even a bare page: its line stands for the letter (WP-A)
    btn.disabled = this.busy || !this.targetCid
      || (pen.value.trim().length === 0 && !this.answering.some((a) => a.cid === this.targetCid)
        && !this.visitArmed());   // a visit's terms stand for a bare page too
    btn.classList.toggle('busy', this.busy);
    const chars = this.q('.lw-chars');
    if (chars) chars.textContent = `${pen.value.length} / ${BODY_MAX}`;
    const to = this.q('.lw-cto');
    if (to) {
      const who = this.recipients?.find((r) => r.cid === this.targetCid);
      const whoName = who?.name || this.answering.find((a) => a.cid === this.targetCid)?.name || (this.targetCid ? this.thread(this.targetCid)?.name : '');
      const note = this.notes.get('send');
      to.innerHTML = note
        ? `<span class="lw-note ${note.ok ? 'ok' : 'err'}">${esc(note.text)}</span>`
        : whoName
          ? `<span class="lw-cto-l">To</span> <span class="lw-cto-n">${esc(whoName)}</span>` +
            (sendEtaWords(who?.travel_days) ? ` <span class="lw-cto-eta">· ${sendEtaWords(who?.travel_days)}</span>` : '')
          : '<span class="lw-cto-l">Choose whom it is for</span>';
    }
  }

  private async send(): Promise<void> {
    if (!this.api || !this.targetCid || this.busy) return;
    const body = this.draft.trim();
    if (this.visitArmed()) {
      await this.sendVisit(this.targetCid, body);
      return;
    }
    const answers = this.answering.filter((a) => a.cid === this.targetCid);
    if (!body && !answers.length) return;
    const cid = this.targetCid;
    this.busy = true;
    this.notes.delete('send');
    this.refreshSend();
    try {
      const carried = this.tellableMatches().filter((x) => this.chosenMatches.has(x.iid)).map((x) => x.iid);
      const sale = this.boPick && this.boPrice && this.boFor === cid
        ? { target_cid: this.boPick, price_d: this.boPrice } : null;
      const res = await this.api.sendLetter(
        cid, body, this.intent, this.greetDraft.trim(), this.closeDraft.trim(), [...this.madeKnown], carried, sale,
        answers.filter((a) => !a.order)
          .map((a) => ({ matter_id: a.matter_id, verb: a.verb, choice: a.choice ?? null, args: a.args ?? {} })),
        // ORDERS TRAVEL (orderByLetter.ts): the orders it carries act when it reaches him
        answers.flatMap((a) => (a.order ? [a.order] : [])),
      );
      // notify every caller whose order or matter answer rode this letter
      ordersSealed(answers.map((a) => (a.order ? a.order.key : a.matter_id)));
      this.bookAt = 0;
      const movedState = answers.some((a) => /^(?:gate:)?(statecraft|rising|betray):|^inst:/.test(a.matter_id));
      const resExt = res as { game_over?: unknown; succession?: unknown; moved?: boolean };
      this.answering = [];
      this.mattersFor = null;
      this.mattersForCid = '';
      this.mattersForOpen = false;
      window.dispatchEvent(new CustomEvent('sovereign:matters-changed'));
      if (movedState || resExt.moved) window.dispatchEvent(new CustomEvent('sovereign:moved'));
      if (resExt.game_over) window.dispatchEvent(new CustomEvent('sovereign:gameover', { detail: resExt.game_over }));
      else if (resExt.succession) window.dispatchEvent(new CustomEvent('sovereign:succession', { detail: resExt.succession }));
      this.emitMailSync(true);
      emitLettersChanged(res.letter_id || undefined);
      for (const [k, v] of this.opened) if (v.matters) this.opened.set(k, { ...v, matters: undefined });
      this.pushEvent(`(${res.narration})`);
      this.notes.set(`sent:${cid}`, { text: res.narration, ok: true });
      this.draft = '';
      this.greetDraft = '';
      this.closeDraft = '';
      this.madeKnown.clear();
      this.knownOpen = false;
      this.chosenMatches.clear();
      this.matchesOpen = false;
      this.matches = null;
      this.targetCid = null;
      this.intent = 'news';
      this.resetComposeOffers();
      this.busy = false;
      // The sealed letter, in its thread (and on the road).
      this.view = { mode: 'thread', cid, focus: res.letter_id || null };
      this.scrolledFor = null;
      await this.load();
      if (!this.thread(cid)) this.view = { mode: 'home' };
      this.paint();
    } catch (err) {
      // A refusal in the world's words (the room lighting epic: "It is too
      // dark to write.") rides the 409's detail — show it beside the seal,
      // and keep the page open with the letter still on it.
      const detail = (err as { detail?: unknown }).detail;
      const text = typeof detail === 'string' && detail
        ? (SELL_REFUSAL[detail] ?? detail) : 'The letter would not seal — try again.';
      this.notes.set('send', { text, ok: false });
      this.pushEvent(`(${text})`);
      console.error('[letters] send failed:', err);
    } finally {
      this.busy = false;
      this.refreshSend();
    }
  }

  // -------------------------------------------------------------------------
  // Acting
  // -------------------------------------------------------------------------

  /** "Take them with you": the desk's letters into his hand (he must stand
   *  at his desk; the server says when he does not). */
  private async gather(): Promise<void> {
    if (!this.api || this.busy) return;
    this.busy = true;
    let synced = false;
    try {
      const r = await this.api.gatherDesk(this.deskCtx ? { deskId: this.deskCtx.deskId } : undefined);
      if (!r.ok && r.reason === 'satchel_full') {
        this.notes.set('gather', { text: r.message || 'Your satchel already holds 10 letters — store some at a desk first.', ok: false });
      } else if (!r.ok) {
        this.notes.set('gather', { text: r.message || 'Your letters are on the desk in your chamber — take them up there.', ok: false });
      } else if (!r.count) {
        this.notes.set('gather', { text: 'No letters wait on the desk.', ok: false });
      } else {
        const text = r.partial
          ? (r.message || `You take up ${r.count} letter${r.count === 1 ? '' : 's'}; ${r.left_on_desk ?? 'the rest'} remain on the desk.`)
          : (r.count === 1 ? 'You take up the letter.' : `You take up the ${r.count} letters.`);
        this.notes.set('gather', { text, ok: true });
        this.pushEvent(`(${text})`);
        synced = true;
      }
    } catch (err) {
      console.warn('[letters] gather failed:', err);
      this.notes.set('gather', { text: 'The letters could not be gathered — try again.', ok: false });
    } finally {
      this.busy = false;
    }
    if (synced) this.emitMailSync(true);
    await this.load();
  }

  private async deskAct(noteKey: string, failText: string, fn: () => Promise<{ ok?: boolean; count?: number; message?: string }>, syncInv = true): Promise<void> {
    if (!this.api || this.busy) return;
    this.busy = true;
    try {
      const r = await fn();
      const ok = r.ok !== false && (r.count === undefined || r.count > 0);
      if (r.message || !ok) this.notes.set(noteKey, { text: r.message || failText, ok });
      if (ok) this.emitMailSync(syncInv);
    } catch { this.notes.set(noteKey, { text: failText, ok: false }); }
    finally { this.busy = false; }
    await this.load();
  }

  private async answer(instId: string, choice: string): Promise<void> {
    if (!this.api || this.busy) return;
    this.busy = true;
    let r: StatecraftResult;
    try {
      r = await this.api.statecraftAct({ action: 'answer', inst_id: instId, choice });
    } catch {
      r = { ok: false, reason: 'the clerks dropped the ledger', lines: [] };
    } finally {
      this.busy = false;
    }
    if (r.ok) {
      for (const line of r.lines ?? []) this.pushEvent(`(${line})`);
      this.notes.set(instId, { text: (r.lines ?? []).join(' ') || 'Your answer is sealed and sent.', ok: true });
      window.dispatchEvent(new CustomEvent('sovereign:moved'));
      if (r.game_over) {
        window.dispatchEvent(new CustomEvent('sovereign:gameover', { detail: r.game_over }));
        return;
      }
      if (r.succession) {
        window.dispatchEvent(new CustomEvent('sovereign:succession', { detail: r.succession }));
        return;
      }
    } else {
      const why = r.reason || r.error || 'it could not be answered';
      this.notes.set(instId, { text: why.charAt(0).toUpperCase() + why.slice(1) + '.', ok: false });
    }
    await this.load();
  }

  /** A plot invitation answered from its letter (POST /api/intrigue/answer):
   *  the answer is written on the letter, never a pop-up; the book is read
   *  afresh, so the card turns to "Your answer rides to them". */

  private onClick(e: Event): void {
    const el = (e.target as HTMLElement | null)?.closest('[data-act]') as HTMLElement | null;
    if (!el || (el as HTMLButtonElement).disabled) return;
    const d = el.dataset;
    switch (d.act) {
      case 'close':
        this.close();
        return;
      case 'dossier':
        if (d.cid) this.links.dossier?.(d.cid);
        return;
      // ---- bf1104 WP-A: matters answered by letter ----
      case 'ans-open': {
        // bf1105 (user 11-04): the matter is weighed in the Matters window, which tells all of
        // it (the account, what letting it lie costs, who stands where); the inline list says
        // one line. During a Span the Letters window must not close (the turning waits on it),
        // so the list stays inline there.
        const open = (this.mattersFor ?? []).filter((m) => !this.answering.some((a) => a.matter_id === m.id));
        const cid = this.targetCid;
        if (this.links.answerInMatters && cid && open.length && !document.body.classList.contains('span-live')) {
          this.parkedFor = cid;
          const name = open.find((m) => m.letter_to?.name)?.letter_to?.name ?? '';
          this.links.answerInMatters({ cid, name, ids: open.map((m) => m.id) });
          return;
        }
        this.mattersForOpen = !this.mattersForOpen;
        this.paintAnswers();
        return;
      }
      case 'ans-drop': {
        const i = Number(d.i);
        if (Number.isInteger(i) && i >= 0 && i < this.answering.length) {
          const [gone] = this.answering.splice(i, 1);
          if (!this.answering.length && this.recipients && this.recipientsFromStand) void this.loadRecipients(this.seq);
          // its line leaves the page too, if he left it as it was set down
          if (gone?.prefill && this.draft.includes(gone.prefill)) {
            this.draft = this.draft.replace(gone.prefill, '').replace(/\n{3,}/g, '\n\n').trim();
            const pen = this.q<HTMLTextAreaElement>('.lw-pen');
            if (pen) pen.value = this.draft;
          }
        }
        this.paintAnswers();
        this.refreshSend();
        return;
      }
      case 'ans-pick':
        void this.answerMatter(d, 'composer');
        return;
      case 'ltr-ans':
        void this.answerMatter(d, 'letter');
        return;
      case 'open-matter':
        if (d.id) this.links.openMatter?.(d.id);
        return;
      case 'compose':
        if (d.cid) {
          // answers are written to their own soul: another correspondent takes them out (Argon 11-04)
          if (d.cid !== this.targetCid) {
            this.answering = [];
            this.mattersFor = null;
            this.mattersForCid = '';
            this.mattersForOpen = false;
          }
          this.targetCid = d.cid;
          this.filter = '';
          this.composeTab = 'letter';
          // a letter to someone new starts with nothing set down
          this.madeKnown.clear();
          this.knownOpen = false;
          this.knowable = null;
          // the docket is read afresh: a match arranged since must be tellable (Argon 11-03)
          this.chosenMatches.clear();
          this.matches = null;
          this.matchesFailed = false;
          this.matchesOpen = false;
          // ...and no offer sent beside an earlier letter (R4 N3). Without a
          // name the page in hand resumes, and so does its record of offers.
          this.resetComposeOffers();
        }
        this.notes.delete('send');
        this.view = { mode: 'compose' };
        if (this.recipients === null) void this.loadRecipients(this.seq);
        // A fresh composer for a fresh name; the draft's words stay.
        this.q('.lw-compose')?.remove();
        this.paint();
        (this.q('.lw-pen') as HTMLTextAreaElement | null)?.focus({ preventScroll: true });
        return;
      case 'thread':
        if (!d.cid) return;
        this.view = { mode: 'thread', cid: d.cid, focus: null };
        this.paint();
        return;
      case 'desk':
        if (!d.cid) return;
        this.view = { mode: 'thread', cid: d.cid, focus: d.id ?? null };
        this.scrolledFor = null;
        this.paint();
        return;
      case 'gather':
        void this.gather();
        return;
      case 'loc-filter':
        if (d.k) { this.locFilter = d.k as typeof this.locFilter; this.paintLeft(); }
        return;
      case 'folder-filter':
        if (d.k) { this.folderFilter = d.k as typeof this.folderFilter; this.paintLeft(); }
        return;
      case 'sort-threads':
        if (d.k === 'newest' || d.k === 'oldest' || d.k === 'sender' || d.k === 'unread') {
          this.threadSort = d.k;
          this.paintLeft();
        }
        return;
      case 'store-read': {
        const ids = (this.book?.threads ?? []).flatMap((t) => t.letters.filter((l) => l.carried && !l.unread && l.id.startsWith('ltr_')).map((l) => l.id));
        if (this.deskCtx && this.book?.at_own_desk !== false && ids.length) void this.deskAct('store', 'Could not store at this desk.', () => this.api!.storeDesk(ids, this.deskCtx!.deskId));
        return;
      }
      case 'store-one':
        if (d.id && this.deskCtx && this.book?.at_own_desk !== false) void this.deskAct(d.id, 'Could not store at this desk.', () => this.api!.storeDesk([d.id!], this.deskCtx!.deskId));
        return;
      case 'take-one':
        if (d.id && this.deskCtx) void this.deskAct(d.id, 'Your satchel already holds 10 letters.', () => this.api!.takeFromDesk(d.id!, this.deskCtx!.deskId));
        return;
      case 'set-folder':
        if (d.id && d.folder) void this.deskAct(d.id, 'Could not file this letter.', () => this.api!.organizeLetters([d.id!], d.folder!), false);
        return;
      case 'known':
        this.knownOpen = !this.knownOpen;
        this.paintKnown();
        if (this.knownOpen) void this.loadKnowable();
        return;
      case 'visit':
        this.visitOpen = !this.visitOpen;
        if (this.visitOpen && this.targetCid && this.visitFor === this.targetCid && !this.visitOpts) {
          void this.loadVisitOpts(this.targetCid);
        }
        this.paintKnown();
        this.refreshSend();
        return;
      case 'visit-mode':
        if (d.id === 'invite' || d.id === 'ask') {
          this.visitMode = d.id;
          this.visitDay = null;    // the soonest day differs by who must ride
          this.visitPurpose = null;
        }
        this.paintKnown();
        this.refreshSend();
        return;
      case 'visit-day':
        if (this.visitDay != null) this.visitDay += Number(d.id) || 0;
        this.paintKnown();
        return;
      case 'visit-stay': {
        const o = this.visitOpts;
        if (o) this.visitStay = Math.min(o.stay.max, Math.max(o.stay.min, this.visitStay + (Number(d.id) || 0)));
        this.paintKnown();
        return;
      }
      case 'visit-purpose':
        this.visitPurpose = d.id ?? null;
        this.paintKnown();
        this.refreshSend();
        return;
      case 'know': {
        const id = d.id ?? '';
        if (!id) return;
        if (this.madeKnown.has(id)) this.madeKnown.delete(id);
        else if (this.madeKnown.size < KNOWN_MAX) this.madeKnown.add(id);
        this.paintKnown();
        return;
      }
      case 'pending': {
        if (!this.showPending(d.inst ?? '')) return;
        this.paint();
        return;
      }
      case 'answer': {
        if (!d.inst || !d.choice) return;
        const p = this.pendingFor(d.inst);
        void openAnswerByLetter({ source: 'statecraft', ref_id: d.inst, choice: d.choice },
          () => this.answer(d.inst!, d.choice!), () => { void this.load(); },
          { base: this.api?.base, line: p?.line || kindLabel(p?.kind ?? ''), label: el.textContent?.trim() || d.choice,
            onError: (why) => { this.notes.set(d.inst!, { text: cap(why) + (/[.!?]$/.test(why) ? '' : '.'), ok: false }); this.paint(); } });
        return;
      }
      case 'plot-answer':
        if (!d.plot || !d.choice || !d.letter) return;
        void this.answerMatter({ id: `plot_invite:${d.plot}`, verb: 'answer', choice: d.choice,
          letter: d.letter, line: 'The scheme they sound you out on', label: el.textContent?.trim() || d.choice }, 'letter');
        return;
      // ---- C7: blackmail ----
      case 'bm-answer': {
        if (!d.letter || (d.choice !== 'comply' && d.choice !== 'refuse')) return;
        const bm = (this.opened.get(d.letter)?.blackmail ?? this.entryById(d.letter)?.blackmail) as
          { matter_id?: string; bm_id?: string } | null | undefined;
        const mid = bm?.matter_id || (bm?.bm_id ? `blackmail:${bm.bm_id}` : '');
        if (!mid) { this.notes.set(d.letter, { text: 'The demand could not be answered just now.', ok: false }); this.paint(); return; }
        void this.answerMatter({ id: mid, verb: d.choice, letter: d.letter,
          line: 'Their demand for your silence', label: d.choice === 'comply' ? 'Meet the demand' : 'Refuse' }, 'letter');
        return;
      }
      // ---- C8: a traitor's offer, and selling what he knows ----
      case 'bo-answer': {
        if (!d.letter || (d.choice !== 'pay' && d.choice !== 'spurn' && d.choice !== 'expose')) return;
        const ch = d.choice, purse = d.purse === 'privy' || d.purse === 'treasury' ? d.purse : undefined;
        void openAnswerByLetter({ source: 'betray', ref_id: d.letter, choice: ch, args: purse ? { purse } : {} },
          () => this.answerBetray(d.letter!, ch, purse), () => { void this.load(); },
          { base: this.api?.base, line: 'A traitor’s offer', label: el.textContent?.trim() || ch,
            onError: (why) => { this.notes.set(d.letter!, { text: BO_REFUSAL[why] ?? why, ok: false }); this.paint(); } });
        return;
      }
      case 'bo-open':
        this.boOpen = !this.boOpen;
        if (this.boOpen && !this.boPick && (this.boTargets ?? []).length === 1) this.boPick = this.boTargets![0].target_cid;
        this.paintKnown();
        return;
      case 'bo-pick':
        this.boPick = this.boPick === d.id ? null : (d.id ?? null);
        this.boPrice = null;
        this.paintKnown();
        return;
      case 'bo-price':
        this.boPrice = this.boPrice === Number(d.key) ? null : (Number(d.key) || null);
        if (this.boPrice) this.boOpen = false;
        this.paintKnown();
        return;
      case 'bo-clear':
        this.boPick = (this.boTargets ?? []).length === 1 ? this.boPick : null;
        this.boPrice = null;
        this.paintKnown();
        return;
      case 'bm-open':
        this.bmOpen = !this.bmOpen;
        this.bmNote = null;
        this.paintKnown();
        return;
      case 'bm-deed':
        this.bmDeed = d.id || null;
        this.bmPrice = null;
        this.paintKnown();
        return;
      case 'bm-price':
        this.bmPrice = this.bmPrice === d.key ? null : (d.key ?? null);
        this.paintKnown();
        return;
      case 'bm-send': {
        const cid = this.targetCid, deed = d.id ? (this.bmDeeds ?? []).find((x) => x.deed_id === d.id) : undefined;
        const price = deed ? blackmailPrices(deed, fmtLSD).find((p) => p.key === this.bmPrice) : undefined;
        if (!cid || !deed || !price) return;
        void openAnswerByLetter({ source: 'blackmail_demand', ref_id: deed.deed_id, choice: price.spec.demand, target_cid: cid, args: { ...price.spec } },
          () => this.sendDemand(deed.deed_id), () => { void this.loadLeverage(cid); },
          { base: this.api?.base, line: `${cap(price.short)}, for keeping quiet`, label: 'Blackmail demand',
            onError: (why) => { this.bmNote = { text: cap(why) + (/[.!?]$/.test(why) ? '' : '.'), ok: false }; this.paintKnown(); } },
        ).then((res) => { if (res === 'by_letter') { this.bmOpen = false; this.bmDeed = null; this.bmPrice = null; this.paintKnown(); } });
        return;
      }
      case 'break':
        if (!d.id) return;
        el.setAttribute('disabled', '');
        void (async () => {
          const id = d.id!;
          await this.readThrough(id);
          const v = this.view;
          if (v.mode === 'thread') this.view = { mode: 'thread', cid: v.cid, focus: id };
          await this.load();
        })();
        return;
      case 'ctab':
        this.composeTab = d.tab === 'instrument' ? 'instrument' : 'letter';
        for (const b of this.frame.querySelectorAll<HTMLElement>('.lw-ctabs .fo-copt')) {
          b.classList.toggle('on', b.dataset.tab === this.composeTab);
        }
        this.q('.lw-cpane-letter')?.toggleAttribute('hidden', this.composeTab !== 'letter');
        this.q('.lw-cpane-instrument')?.toggleAttribute('hidden', this.composeTab !== 'instrument');
        this.paintInstrumentHook();
        return;
      case 'to':
        // what may be told depends on WHO reads it (report 20261103-234112): a new reader
        // drops the old list and anything set down for the old one
        if ((d.cid ?? null) !== this.targetCid) {
          this.knowable = null;
          this.madeKnown.clear();
          if (this.knownOpen) void this.loadKnowable();
          // an answer is written to its own soul: another reader takes them out (WP-A)
          if (this.answering.length) {
            this.answering = [];
            this.notes.set('answers', { text: 'The answers were for another; they are taken out of this letter.', ok: false });
          }
          this.mattersForOpen = false;
        }
        this.targetCid = d.cid ?? null;
        this.notes.delete('send');
        this.paintPeople();
        // a match is told only to its own untold soul: the picker follows
        this.paintKnown();
        this.paintAnswers();
        this.refreshSend();
        return;
      case 'matches':
        this.matchesOpen = !this.matchesOpen;
        this.paintKnown();
        if (this.matchesOpen) void this.loadMatches();
        return;
      case 'match': {
        const id = d.id ?? '';
        if (!id) return;
        if (this.chosenMatches.has(id)) this.chosenMatches.delete(id);
        else this.chosenMatches.add(id);
        this.paintKnown();
        return;
      }
      case 'offers':
        this.offersOpen = !this.offersOpen;
        // the clerk could not say before: ask again
        if (this.offersOpen && this.offersFailed && !this.offersLoading && this.targetCid) {
          void this.loadOffers(this.targetCid);
        }
        this.paintKnown();
        return;
      case 'offer':
        this.openOffer(Number(d.i), d.kind ?? '');
        return;
      case 'intent':
        this.intent = d.key ?? 'news';
        return;
      case 'send':
        void this.send();
        return;
    }
  }

  private onInput(e: Event): void {
    const t = e.target as HTMLElement | null;
    if (!t) return;
    if (t.classList.contains('lw-org-find') || t.classList.contains('lw-thread-find')) {
      this.threadFilter = (t as HTMLInputElement).value;
      this.paintThreads();
    } else if (t.classList.contains('lw-find')) {
      this.filter = (t as HTMLInputElement).value;
      this.paintPeople();
    } else if (t.classList.contains('lw-pen')) {
      this.draft = (t as HTMLTextAreaElement).value;
      this.notes.delete('send');
      this.refreshSend();
    } else if (t.classList.contains('lw-greet-in')) {
      this.greetDraft = (t as HTMLInputElement).value;
    } else if (t.classList.contains('lw-close-in')) {
      this.closeDraft = (t as HTMLInputElement).value;
    }
  }
}
