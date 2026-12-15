import type { ContractParty, Matter, MatterStake, MatterVerb, MattersView, ParleyMatter } from '../net/BackendAPI';
import { UNKNOWN_NAME, cap, dateText, days, esc, faceSlot, ico, sentence, type InfoCard } from './folioWindow';

/**
 * A MATTER'S PAGE (one Matters window, user 11-24) - the docket's chapter for
 * one matter, as plain functions, shared the way the case file is
 * (caseFileView.ts): the Matters window draws it free over the world (the
 * docket's own card) and docked beside a talk (the talk's row, mapped by
 * talkMatter), and any other book may draw it with its own hooks. It assumes
 * no list, no talk and no docket: every input is the matter and the hooks.
 *
 * In order: what it is (kicker, heading, dates, the drop-capped lede, the
 * source's own facts - a match, an appeal, a night, the council's
 * ultimatum), who brings it (a talk's row), who stands where (known-gated:
 * what the lord could not know is a count, never invented; a sitting adds
 * its table's leans as it can know them, `leans`), what letting it lie
 * costs, the council's vote, what he may do (every verb shown; one he cannot
 * take is disabled WITH its reason, never hidden), its place on the agenda
 * and a link to its own book. The council chamber draws it too (`facts`,
 * `leans`; no verbs: a sitting's acts are its step controls).
 */

/** A seated soul's lean on the matter, ONLY as the lord can know it (the
 *  council chamber's table: a stake he knows of, or his own sounding). */
export interface PageLean {
  cid: string;
  name: string;
  /** 'for' | 'against'; anything else is a lean he cannot tell. */
  lean: string;
  why: string;
}

/** A matter as its page draws it: the docket's card, or another book's row
 *  mapped onto it (only `id`, `line` and `verbs` are needed). */
export type PageMatter = Pick<Matter, 'id' | 'line' | 'verbs'> & Partial<Omit<Matter, 'id' | 'line' | 'verbs'>> & {
  /** Who brings it before him (a talk's row): drawn as "Who asks". */
  asks?: { cid: string; name: string; line: string }[];
  /** What a sitting holds of it (the council chamber's matter_facts): drawn
   *  as "What the table has before it", less what the page already says. */
  facts?: string[];
  /** THE TABLE'S LEANS (the council chamber), every seated soul: given,
   *  Who stands where is "as you know it" - a seat beside its stake, a known
   *  lean with no stake in its column, the rest named as not to be told,
   *  each why on hover. Absent: the stakes alone, as the docket draws them. */
  leans?: PageLean[];
};

export interface MatterPageHooks {
  /** The window's section head (FolioWindow.head: icon, words, a count, an (i)). */
  head: (icon: string, text: string, count?: string, info?: string) => string;
  /** The inline answer note kept under `key` ('' for none). */
  note: (key: string) => string;
  /** The day's ordinal (its dates, the due words, Defer's spans); 0 = not known. */
  today: number;
  /** The verb whose choices are open ('' = none). */
  open: string;
  /** An act in flight: every chip waits (the docket). */
  busy?: boolean;
  /** IN A TALK: `${matter}|${verb}|${choice}` armed over the pen ('' = none) -
   *  a choice ARMS a chip and the Send does it. Absent: the docket, where an
   *  irreversible verb is a two-step chip and Defer offers its spans. */
  armed?: string;
  /** When the council sits (Defer's first span, the agenda line). */
  council?: MattersView['council'] | null;
  /** Its place on the agenda (absent or -1: not on it). */
  agendaPos?: number;
  /** A soul's row opens their dossier (data-act="dossier"). */
  dossier?: boolean;
  /** A match's "Write to…" doors (data-act="letter"). */
  letters?: boolean;
  /** The foot link to its own book (data-act="source"). */
  sourceLink?: boolean;
  /** False: no "What you may do" (the council chamber - a sitting's acts are
   *  its step controls, and the matter's own verbs are Before You's). */
  verbs?: boolean;
  /** The foot's door to the whole matter in Before You (data-act="before-you"). */
  beforeYou?: boolean;
}

/** The verb a matter's primary (gilt) chip should be, in this order. */
const PRIMARY_ORDER = ['seal', 'let_stand', 'answer', 'consent', 'open_case', 'decree', 'hear', 'table'];
export const ORDINALS = ['first', 'second', 'third', 'fourth', 'fifth', 'sixth', 'seventh', 'eighth', 'ninth', 'tenth'];
const WEEKDAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
const NUMBER_WORDS = ['no', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve'];

export function numberWord(n: number): string {
  return NUMBER_WORDS[n] ?? String(n);
}

/** Python's date.weekday() of an ordinal (Monday = 0). */
export function weekdayOf(ord: number): string {
  // ordinal 1 (1 Jan 0001) was a Monday
  return WEEKDAYS[(((ord - 1) % 7) + 7) % 7];
}

/** "today" | "tomorrow" | "Thursday" | "9 days" | "" — the due chip's words. */
export function dueText(due: number, today: number): string {
  if (!due || !today) return '';
  const n = due - today;
  if (n < 0) return 'overdue';
  if (n === 0) return 'today';
  if (n === 1) return 'tomorrow';
  if (n <= 6) return weekdayOf(due);
  return days(n);
}

/** The glyph a matter wears (the server names it; the source is the fallback)
 *  mapped onto the icon set the folio books already use. */
const GLYPH_ICON: Record<string, string> = {
  seal: 'letter',
  scales: 'moot',
  coin: 'coffers',
  sword: 'swords',
  keys: 'door',
  scroll: 'scroll',
  crown: 'sceptre',
  // C7: a blackmail demand wears the dagger (the server's glyph; 'violence' is the point-down blade)
  dagger: 'violence',
  // a talk's council recommendation (talkMatter)
  council: 'council',
};
const SOURCE_GLYPH: Record<string, string> = {
  finance: 'coin',
  justice: 'scales',
  dungeon: 'keys',
  statecraft: 'seal',
  military: 'sword',
  agenda: 'scroll',
  petition: 'scroll',
  household: 'scroll',
  drama: 'scales',
  succession: 'crown',
  council_turning: 'crown',
  rising: 'crown',
};
const SOURCE_LABEL: Record<string, string> = {
  finance: 'The Treasury',
  justice: 'Your court',
  dungeon: 'The cells',
  statecraft: 'A letter',
  military: 'The war council',
  agenda: 'The council’s agenda',
  petition: 'A petition',
  household: 'The household',
  drama: 'Your household',
  succession: 'The succession',
  contract: 'A match',
  night: 'A night',
  intrigue: 'A quiet word',
  // C7: a demand that came by letter (the server sends the same words)
  blackmail: 'Word from afar',
  // C8: the council's ultimatum (the server sends the same words)
  council_turning: 'Your council',
  rising: 'A rising',
};

/** The matter's own book, by source — the foot link's words. */
const SOURCE_BOOK: Record<string, string> = {
  finance: 'Open the Economy book',
  statecraft: 'Open the Letters window',
  justice: 'Open the Moot Roll',
  dungeon: 'Open the Prisoners window',
  military: 'Open the Military book',
  // C5: a plot invitation's own book
  intrigue: 'Open the Intrigue Book',
  // C6: the spymaster's staff, the envoys
  spies: 'Open the Intrigue Book at Spies',
  // C7: a demand on him, beside what he holds over others
  blackmail: 'Open the Intrigue Book at Leverage',
  envoys: 'Open the Council window at the envoys',
};

export function glyphOf(m: { source?: string; glyph?: string }): string {
  // deed reactions P6: a match wears the joined hands (the Deeds window's
  // betrothal glyph), a night the heart - the server's seal / scroll would
  // read as a letter or a petition.
  if (m.source === 'contract') return 'hold-hands';
  if (m.source === 'night') return 'heart';
  return GLYPH_ICON[m.glyph ?? ''] ?? GLYPH_ICON[SOURCE_GLYPH[m.source ?? ''] ?? 'scroll'] ?? 'scroll';
}

/** The matter's kicker: its source's words. */
export function kickerOf(m: { source?: string; source_label?: string }): string {
  return cap(m.source_label || SOURCE_LABEL[m.source ?? ''] || 'A matter');
}

/** A TALK'S ROW (GET /api/parley/matters) as its page draws it: the whole
 *  line its lede, its source label the kicker, who brings it (and whom it
 *  concerns, when that is another soul), the council's vote. The row carries
 *  no dates, stakes or cost: those sections are simply not drawn. */
export function talkMatter(m: ParleyMatter): PageMatter {
  const asks = m.asks && m.asks.cid ? m.asks : { cid: m.cid, name: m.name };
  const who = [{ cid: asks.cid, name: asks.name, line: m.is_rec ? 'brings you the council’s advice' : 'brings it before you' }];
  if (m.cid && m.cid !== asks.cid) who.push({ cid: m.cid, name: m.name, line: 'it concerns them' });
  const v = m.vote;
  return {
    id: m.id,
    line: m.line,
    verbs: m.verbs ?? [],
    kind: m.kind,
    lede: m.full,
    source_label: m.source || (m.is_rec ? 'The council' : ''),
    glyph: m.is_rec ? 'council' : 'scroll',
    asks: who,
    council_rec: v
      ? { key: v.key, verdict: v.verdict, line: v.line, tally: v.tally ?? { for: 0, against: 0, abstain: 0 }, voters: v.voters ?? [], advised: v.advised, advised_day: 0, by: '' }
      : null,
  };
}

/** The (i) cards of a match, an appeal and a night: plain words, the
 *  backend's own rules (db/contracts.py), never the book's voice. */
export const MATTER_INFO: Record<string, InfoCard> = {
  binding: {
    title: 'When a match binds',
    what: 'A match binds when every party has answered and the last reply has reached the one who proposed it.',
    how: [
      'The two rulers always answer: the one who proposes it, and the house that is asked.',
      'Those to be promised, and a parent who answers for a child under eighteen, answer once they have been told.',
      'One who has not been told is not waited on. It binds without them, and they may appeal when they hear of it.',
      'Word on its way to one of them (a letter, an envoy) holds it open until it arrives.',
      'Unsettled by its day, it lapses and nothing binds.',
    ],
  },
  answers: {
    title: 'Who must answer',
    what: 'Every soul the match touches, and where each stands, as far as you know it.',
    how: [
      'An answer is yours to see only once it has reached you.',
      'The other house tells its own; what its souls make of the match you learn when their answer comes.',
      'Glad, dutiful or untroubled, they consent. Reluctant or unwilling, they appeal to the ruler who made the match for their side.',
      'No one may refuse a match their ruler makes: only the ruler can give it up.',
      'How they were told colours how they take it: face to face is best, then by an envoy, then by letter; hearing it from others is worst.',
    ],
  },
  telling: {
    title: 'Telling them of it',
    what: 'You choose who hears of the match, and how, and in what order.',
    how: [
      'Face to face: they must stand before you. In a talk with them, the match is among the matters.',
      'By envoy: your chancellor or your herald rides to them, tells them, and brings their answer back.',
      'By letter: write to them with the match attached; their answer rides back by post.',
      'Tell them before it binds and they may appeal before it binds.',
    ],
  },
  appeal: {
    title: 'Answering an appeal',
    what: 'One of your household begs you against a match you are making. Only you can give it up.',
    how: [
      'Hold firm: the match goes on and they must bear it. One set against it bears you a grudge.',
      'Relent: before it binds, the match is given up; after, it is broken off, and that is a jilting.',
      'Bargain: terms soften them a step. If they are still set against it, the appeal stays before you.',
      'Unanswered, the match waits on it until its day passes.',
    ],
  },
  night: {
    title: 'Another night',
    what: 'After a night with one who is not your lover, each of you says whether there should be another.',
    how: [
      'Both of you wanting it makes you lovers.',
      'If they want it and you do not, they take it ill.',
      'If you want it and they do not, nothing comes of it.',
      'Their answer is given already, and you will not see it.',
      'Left unanswered for a week, it was once and no more.',
    ],
  },
};

/** The whole page: the chapter head, then the leaf body (closed here). */
export function matterPage(m: PageMatter, h: MatterPageHooks): string {
  const ref = m.ref ?? {};
  let html =
    '<div class="mw-chapter">' +
    `<div class="mw-kick">${ico(glyphOf(m))}<span>${esc(kickerOf(m))}</span></div>` +
    `<h2 class="mw-ttl pmw-ttl">${esc(cap(m.line))}</h2>` +
    `<div class="mw-div"><i></i>${ico('lozenge')}<i></i></div>` +
    datesHtml(m, h) +
    '</div><div class="mw-leafbody fw-scroll">';

  // 1. The matter — the source's own facts, drop-capped. A lede that only
  // restates the heading says nothing: it is left out.
  if (m.lede && norm(m.lede) !== norm(m.line)) html += `<p class="mw-passage">${esc(sentence(m.lede))}</p>`;

  // 1a. What a sitting holds of it (the council chamber): its facts, less any
  // the heading, the lede or the cost of letting it lie already says.
  const said = new Set([m.line, m.lede ?? '', m.cost_of_ignoring ?? ''].map(norm));
  const facts = (m.facts ?? []).map((f) => String(f ?? '').trim()).filter((f) => f && !said.has(norm(f)));
  if (facts.length) {
    html += `<section class="mw-sec">${h.head('scroll', 'What the table has before it')}` +
      `<ul class="mw-facts">${facts.map((f) => `<li>${esc(sentence(f))}</li>`).join('')}</ul></section>`;
  }

  // 1b. DEED REACTIONS (P6): a match in the making, an appeal against one,
  // a night that asks for another - each its own facts, in the leaf's dress.
  if (m.source === 'contract') html += contractHtml(m, h);
  else if (m.kind === 'appeal' && (ref.cid || ref.name)) html += appealHtml(m, h);
  else if (m.source === 'night') html += nightHtml(m, h);
  else if (m.source === 'council_turning') html += turningHtml(m, h);
  else if (m.source === 'rising') html += risingHtml(m, h);
  else if (m.kind === 'war_threat_warning') html += threatHtml(m, h);

  // 1c. Who asks it — and whom it concerns, when that is another soul (a talk's row).
  if (m.asks?.length) {
    html += `<section class="mw-sec">${h.head('known', 'Who asks')}<div class="pmw-souls">` +
      m.asks.map((a) => voterRow(a.cid, a.name, a.line)).join('') + '</div></section>';
  }

  // 2-3b. Who stands where, if you let it lie, the council's vote.
  html += standsHtml(m, h) + costHtml(m, h) + voteHtml(m, h);

  // 4. What you may do. (An appeal and a night are answered: "Your answer".)
  if (h.verbs === false) return html + matterFoot(m, h) + '</div>';
  const answering = m.kind === 'appeal' || m.source === 'night';
  const doHead = answering
    ? h.head('quill', 'Your answer', '', m.kind === 'appeal' ? 'appeal' : 'night')
    : h.head('quill', 'What you may do', '',
      m.source === 'contract' && (m.verbs ?? []).some((v) => v.id === 'tell' || v.id === 'envoy') ? 'telling' : '');
  html += `<section class="mw-sec">${doHead}${postHtml(m)}${verbsHtml(m, h)}${m.source === 'contract' ? contractDoors(m, h) : ''}</section>`;
  return html + matterFoot(m, h) + '</div>';
}

const norm = (s: string): string => s.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();

/** The chapter's dates line (raised, due, sealed or lapsed, set aside), '' when it has none. */
export function datesHtml(m: PageMatter, h: MatterPageHooks): string {
  const t = h.today;
  const dates: string[] = [];
  // A match is proposed (or told him, when it is made for him) and lapses
  // unsettled; a sealed or lapsed one says when.
  const match = m.source === 'contract';
  const ref = m.ref ?? {};
  if (m.raised_day) dates.push(`${match ? (ref.own ? 'Told you' : 'Proposed') : 'Raised'} ${dateText(m.raised_day)}`);
  if (m.due_day) {
    const d = dueText(m.due_day, t);
    dates.push(`${match || m.kind === 'appeal' ? 'lapses unsettled' : 'falls due'} ${dateText(m.due_day)}${d && !/^\d/.test(d) ? ` (${d})` : ''}`);
  }
  if (match && ref.ended_day && (ref.state === 'sealed' || ref.state === 'lapsed')) {
    dates.push(`${ref.state} ${dateText(ref.ended_day)}`);
  }
  if ((m.deferred_until ?? 0) > t) dates.push(`set aside until ${dateText(m.deferred_until ?? 0)}`);
  return dates.length ? `<div class="mw-dates">${esc(cap(dates.join(' · ')))}</div>` : '';
}

/** 2. WHO STANDS WHERE (a sitting's: its table's leans with the stakes), '' when no one is known. */
export function standsHtml(m: PageMatter, h: MatterPageHooks): string {
  const seats = new Map((m.leans ?? []).filter((l) => l.cid).map((l) => [l.cid, l]));
  const staked = new Set((m.stakes ?? []).map((s) => s.cid));
  const known = (l: PageLean): boolean => l.lean === 'for' || l.lean === 'against';
  const stakes: MatterStake[] = [...(m.stakes ?? []), ...[...seats.values()]
    .filter((l) => known(l) && !staked.has(l.cid))
    .map((l) => ({ cid: l.cid, name: l.name, side: l.lean as MatterStake['side'], why: l.why }))];
  const pro = stakes.filter((s) => s.side === 'for');
  const con = stakes.filter((s) => s.side === 'against');
  const unknown = m.unknown_stakes ?? 0;
  const untold = [...seats.values()].filter((l) => !known(l) && !staked.has(l.cid));
  if (!(pro.length || con.length || unknown || untold.length)) return '';
  let html = `<section class="mw-sec">${h.head('known', m.leans ? 'Who stands where, as you know it' : 'Who stands where')}`;
  // a sitting where no stake is known by name (none, or only unnamed ones): no empty columns
  if (pro.length || con.length || !m.leans) {
    html += `<div class="mw-stakes">${stakeCol('For it', pro, h, seats)}${stakeCol('Against it', con, h, seats)}</div>`;
  }
  if (unknown) {
    html += `<div class="mw-unknown">${esc(
      unknown === 1 ? 'Someone you cannot name has a stake in it.' : `${cap(numberWord(unknown))} more you cannot name have a stake in it.`,
    )}</div>`;
  }
  if (untold.length) {
    const names = untold.map((l) => `<span class="mw-untold" title="${esc(l.why ? sentence(l.why) : 'You cannot tell how they lean.')}">${esc(cap(l.name))}</span>`);
    html += `<div class="mw-unknown">At the table, you cannot tell how ${listOf(names)} ${untold.length === 1 ? 'leans' : 'lean'}.</div>`;
  }
  return html + '</section>';
}

/** 3. IF YOU LET IT LIE, '' when the card says nothing of it. */
export function costHtml(m: PageMatter, h: MatterPageHooks): string {
  return m.cost_of_ignoring
    ? `<section class="mw-sec">${h.head('minute', 'If you let it lie')}<p class="mw-cost">${esc(sentence(m.cost_of_ignoring))}</p></section>`
    : '';
}

/** 3b. THE COUNCIL'S VOTE (an absent sitting put it and divided on it, and
 *  left it for the lord's seal): the verdict, then who voted which way and
 *  in their own words why. Read before the verbs it answers to. */
export function voteHtml(m: PageMatter, h: MatterPageHooks): string {
  const rec = m.council_rec;
  if (!rec) return '';
  const voters = rec.voters ?? [];
  const col = (title: string, side: string): string => {
    const rows = voters.filter((v) => v.vote === side);
    if (!rows.length) return '';
    let c = `<div class="mw-scol"><div class="mw-sh">${esc(title)}</div>`;
    for (const v of rows) {
      c += `<div class="mw-stake mw-voter"><span class="mw-sn"><span class="mw-sname">${esc(v.name)}</span>` +
        (v.reason ? `<span class="mw-swhy">${esc(sentence(v.reason))}</span>` : '') + '</span></div>';
    }
    return c + '</div>';
  };
  const tl = rec.tally ?? { for: 0, against: 0, abstain: 0 };
  const count = `${tl.for} for · ${tl.against} against${tl.abstain ? ` · ${tl.abstain} abstaining` : ''}`;
  return `<section class="mw-sec">${h.head('council', 'The council’s vote', count)}` +
    (rec.line ? `<p class="mw-cost">${esc(sentence(rec.line))}</p>` : '') +
    `<div class="mw-stakes">${col('For it', 'for')}${col('Against it', 'against')}</div>` +
    (tl.abstain ? col('Held their peace', 'abstain') : '') +
    (rec.advised ? `<div class="mw-dates">${esc(cap(rec.advised))}</div>` : '') +
    '</section>';
}

/** THE POST (bf1104 WP-A), drawn over the verbs: an answer that came back
 *  undone, then how the answer travels - in the post already, or written to whom. */
export function postHtml(m: PageMatter): string {
  const road = m.on_road
    ? `<div class="mw-road">${ico('letter')}<span>${esc((m.on_road.days_left ?? 0) > 0
      ? `Your answer rides to ${m.on_road.to_name} — ${m.on_road.days_left} day${m.on_road.days_left === 1 ? '' : 's'} on the road.`
      : m.on_road.letter_id?.startsWith('page:')
        ? `Your page is carrying your answer to ${m.on_road.to_name}.`
        : `Your answer is in the post to ${m.on_road.to_name}.`)}</span></div>`
    : m.letter_to?.cid
      ? `<div class="mw-road mw-road-to">${ico('quill')}<span>${esc(`Your answer is written to ${m.letter_to.name || 'them'}, and holds when the letter reaches them.`)}</span></div>`
      : '';
  // an answer that reached its person and could not be done comes back to him (Argon 11-04)
  const failed = m.answer_failed && !m.on_road
    ? `<div class="mw-road mw-road-fail">${ico('letter')}<span>${esc(`Your answer reached ${m.answer_failed.to_name || 'them'}, but it could not be done${m.answer_failed.reason ? `: ${m.answer_failed.reason.replace(/[.\s]+$/, '')}` : ''}.`)}</span></div>`
    : '';
  return failed + road;
}

/** The page's foot: its place on the agenda, and a link to its own book. */
export function matterFoot(m: PageMatter, h: MatterPageHooks): string {
  let html = '';
  // 5. Its place on the agenda.
  const pos = h.agendaPos ?? -1;
  if (pos >= 0) {
    const c = h.council;
    const when = c?.next_day ? (c.days_away === 0 ? 'today’s sitting' : `${c.day_name || dateText(c.next_day)}’s sitting`) : 'the next sitting';
    html += `<div class="mw-onagenda">${ico('lozenge')}<span>${esc(`On the agenda, ${ORDINALS[pos] ?? `number ${pos + 1}`} — ${when}.`)}</span></div>`;
  }
  // 6. The matter's own book.
  const book = h.sourceLink ? SOURCE_BOOK[m.source ?? ''] : '';
  if (book) html += `<button type="button" class="fo-btn mw-srcbtn" data-act="source">${ico('journal')}<span>${esc(book)}</span></button>`;
  // 7. The whole matter in Before You (the council chamber's door).
  if (h.beforeYou && m.id) {
    html += `<div class="tp-chips mw-verbs"><button type="button" class="tp-chip" data-act="before-you" data-id="${esc(m.id)}"` +
      ' title="Open the whole matter in Before You">Before You ›</button></div>';
  }
  return html;
}

/** WHAT YOU MAY DO: every verb as a chip, the open one's choices beneath,
 *  and every verb or choice he cannot take with its reason - never hidden. */
export function verbsHtml(m: PageMatter, h: MatterPageHooks): string {
  const verbs = m.verbs ?? [];
  if (!verbs.length) return '<div class="lw-quiet">There is nothing to do about it yet.</div>';
  const talk = h.armed !== undefined;
  const primary = PRIMARY_ORDER.map((id) => verbs.find((v) => v.id === id && v.enabled)).find(Boolean)?.id ?? '';
  const [aM, aV, aC] = (h.armed ?? '').split('|');
  let html = '<div class="tp-chips mw-verbs">';
  for (const v of verbs) {
    const cls = ['tp-chip', 'mw-verb'];
    if (v.id === primary) cls.push('mw-primary');
    if (h.open === v.id) cls.push('active');
    // The docket's Defer opens its spans; in a talk a choice ARMS over the pen.
    const opens = !!(v.choices && v.choices.length) || (!talk && v.id === 'defer');
    if (talk && aM === m.id && aV === v.id) cls.push('pmw-on');
    const armed = !!(v.armed || v.id === 'yield_crown' || v.id === 'war_warn_rival');
    if (talk && !opens && armed) cls.push('pmw-warn');
    const off = !v.enabled || (!talk && h.busy);
    const tip = !v.enabled && v.why_not ? v.why_not : talk && v.enabled && armed && !opens ? 'Witnessed and not to be undone' : v.hint ?? '';
    html +=
      `<button type="button" class="${cls.join(' ')}" data-act="${opens ? 'open-verb' : 'verb'}" data-id="${esc(m.id)}" data-verb="${esc(v.id)}"` +
      `${!talk && armed ? ' data-armed-verb="1"' : ''} ${off ? 'disabled' : ''}${tip ? ` title="${esc(tip)}"` : ''}>` +
      `${esc(v.label)}${opens ? '…' : ''}</button>`;
  }
  html += '</div>';
  // The open verb's choices, inline beneath.
  const open = verbs.find((v) => v.id === h.open && v.enabled);
  if (open) html += choicesHtml(m, open, h, talk, aM, aV, aC);
  // A verb's plain line of what it does (a brought crime's Open a case / Let it lie / Keep it quiet).
  const hints = verbs.filter((v) => v.enabled && v.hint).map((v) => `<li><b>${esc(v.label)}</b> — ${esc(sentence(v.hint ?? ''))}</li>`);
  if (hints.length) html += `<ul class="mw-whynot mw-hints">${hints.join('')}</ul>`;
  // Every verb and choice he cannot take, with its reason — never hidden.
  const off: string[] = [];
  for (const v of verbs) {
    if (!v.enabled && v.why_not) off.push(`<li><b>${esc(v.label)}</b> — ${esc(sentence(v.why_not))}</li>`);
    if (v.enabled && v.id === h.open) {
      for (const ch of v.choices ?? []) {
        if (ch.enabled === false && ch.why_not) off.push(`<li><b>${esc(ch.label)}</b> — ${esc(sentence(ch.why_not))}</li>`);
      }
    }
  }
  if (off.length) html += `<ul class="mw-whynot">${off.join('')}</ul>`;
  html += h.note(m.id);
  return html;
}

function choicesHtml(m: PageMatter, v: MatterVerb, h: MatterPageHooks, talk: boolean, aM: string, aV: string, aC: string): string {
  let html = '<div class="tp-chips mw-choices">';
  if (!talk && v.id === 'defer') {
    const t = h.today;
    const c = h.council;
    html += `<button type="button" class="tp-chip" data-act="verb" data-id="${esc(m.id)}" data-verb="defer">${esc(
      c?.next_day ? `Until the council sits (${c.day_name || dateText(c.next_day)})` : 'For a few days',
    )}</button>`;
    if (t) {
      html += `<button type="button" class="tp-chip" data-act="verb" data-id="${esc(m.id)}" data-verb="defer" data-until="${t + 7}">For a week</button>`;
      html += `<button type="button" class="tp-chip" data-act="verb" data-id="${esc(m.id)}" data-verb="defer" data-until="${t + 30}">For a month</button>`;
    }
  } else {
    for (const ch of v.choices ?? []) {
      // A choice that needs its own argument (the sum of a priced ransom)
      // is the Prisoners window's to ask: the foot link opens it.
      if (ch.options && ch.options.length) continue;
      // A choice may carry its own arming (a witnessed deed: only pressing
      // it is irreversible - "Look away" must not take two clicks) and its
      // own reason for being shut.
      const armedCh = !!(ch.armed ?? v.armed);
      const ok = ch.enabled !== false && (talk || !h.busy);
      const on = talk && aM === m.id && aV === v.id && aC === ch.id;
      const tip = ch.enabled === false && ch.why_not ? ch.why_not : talk && armedCh && ok ? 'Witnessed and not to be undone' : '';
      const cls = talk ? `tp-chip${armedCh ? ' pmw-warn' : ''}${on ? ' pmw-on' : ''}` : `tp-chip${armedCh ? ' mw-armable' : ''}`;
      html +=
        `<button type="button" class="${cls}" data-act="verb" data-id="${esc(m.id)}" data-verb="${esc(v.id)}" data-choice="${esc(ch.id)}"` +
        `${!talk && armedCh ? ' data-armed-verb="1"' : ''}${tip ? ` title="${esc(tip)}"` : ''} ${ok ? '' : 'disabled'}>${esc(ch.label)}</button>`;
    }
  }
  html += '<button type="button" class="tp-chip mw-cancel" data-act="close-verb">Not this</button></div>';
  return html;
}

/** A soul who brings or voted on it: a face and a line, no door. */
function voterRow(cid: string, name: string, line: string): string {
  return (
    '<div class="mw-stake mw-voter">' +
    faceSlot(cid, name, 'sm') +
    `<span class="mw-sn"><span class="mw-sname">${esc(cap(name || 'someone'))}</span>` +
    (line ? `<span class="mw-swhy">${esc(line)}</span>` : '') +
    '</span></div>'
  );
}

/** A stake column; a soul seated at a sitting's table wears "At the table",
 *  its lean's why on hover (`seats`: the page's leans by cid). */
function stakeCol(title: string, rows: MatterStake[], h: MatterPageHooks, seats: Map<string, PageLean>): string {
  let html = `<div class="mw-scol"><div class="mw-sh">${esc(title)}</div>`;
  if (!rows.length) {
    html += '<div class="lw-quiet">No one you know of.</div>';
  }
  for (const s of rows) {
    // The seat's OWN lean, never the stake's side (Neon on step 2): a soul staked on
    // both sides, or one whose lean he cannot tell, is not shown leaning his way.
    const seat = seats.get(s.cid);
    const lean = seat?.lean === 'for' ? 'Leans for' : seat?.lean === 'against' ? 'Leans against' : 'Lean unknown';
    const inner = faceSlot(s.cid, s.name, 'sm') +
      `<span class="mw-sn"><span class="mw-sname">${esc(s.name)}</span><span class="mw-swhy">${esc(s.why)}</span>` +
      (seat ? `<span class="mw-st mw-seat" title="${esc(`${lean}${seat.why ? `: ${sentence(seat.why)}` : '.'}`)}">At the table</span>` : '') +
      '</span>';
    // No dossier door (the chamber): a plain row, so its chip's hover is not a disabled button's.
    html += h.dossier
      ? `<button type="button" class="mw-stake" data-act="dossier" data-cid="${esc(s.cid)}" >${inner}</button>`
      : `<div class="mw-stake mw-voter">${inner}</div>`;
  }
  return html + '</div>';
}

// ---------------------------------------------------------------------------
// Deed reactions P6: the match, the appeal, the night; C8: the ultimatum
// ---------------------------------------------------------------------------

/** A soul of a match as a stake row: their face, their name, a line under
 *  it; their dossier when the lord can open one. "You" is you. */
function soulRow(h: MatterPageHooks, cid: string, name: string, line: string, you: boolean, chip = ''): string {
  const shown = you ? 'You' : cap(name || 'someone');
  const inner =
    faceSlot(cid, you ? shown : name, 'sm') +
    `<span class="mw-sn"><span class="mw-sname${you ? ' mw-you' : ''}">${esc(shown)}</span>` +
    (line ? `<span class="mw-swhy">${esc(line)}</span>` : '') +
    '</span>' +
    chip;
  if (!you && cid && h.dossier && name !== UNKNOWN_NAME) {
    return `<button type="button" class="mw-stake mw-party" data-act="dossier" data-cid="${esc(cid)}">${inner}</button>`;
  }
  return `<div class="mw-stake mw-party mw-plain">${inner}</div>`;
}

/** A MATCH IN THE MAKING (contracts.cards): its state when no longer open,
 *  the two to be promised and who made it, and every soul who must answer -
 *  told how, word in flight, answered and what - known only as the lord
 *  knows it (the server's own summary; nothing guessed here). */
function contractHtml(m: PageMatter, h: MatterPageHooks): string {
  const ref = m.ref ?? {};
  const parties = ref.parties ?? [];
  const state = String(ref.state || 'open');
  const prop = parties.find((p) => p.role === 'proposer');
  const asked = parties.find((p) => p.role === 'counterparty');
  // The lord's own side of it: his row's (he proposed, was asked, or it is
  // made for him).
  const mySide = parties.find((p) => p.is_you)?.side ?? 'ours';
  // The pair is [proposer's side, the asked house's] (a match made FOR him:
  // [his own, the other] already): his own on the left.
  const pair = !ref.own && mySide === 'theirs' ? [...(ref.pair ?? [])].reverse() : ref.pair ?? [];
  let html = '';

  // Its state, when it is open no longer: sealed (still untold of his
  // side), lapsed, void.
  if (state !== 'open') {
    const untold = parties.filter((p) => (p.role === 'subject' || p.role === 'guardian') && !p.knows && !p.is_you);
    const ours = untold.filter((p) => p.side === mySide);
    const text =
      state === 'sealed'
        ? `Sealed: it binds. ${ours.length ? `${listNames(ours.map((p) => p.name))} ${ours.length === 1 ? 'has' : 'have'} not yet been told of it.` : ''}`
        : state === 'lapsed'
          ? 'It lapsed: not every answer came in before its day. Nothing binds.'
          : state === 'void'
            ? 'It is void: it cannot stand as things are now.'
            : `It is ${state}.`;
    html += `<div class="mw-state mw-state-${esc(state)}">${ico(state === 'sealed' ? 'hold-hands' : 'warn')}<span>${esc(text.trim())}</span></div>`;
  }

  const kind = String(ref.kind || 'betrothal');
  const isConc = kind === 'concubinage';
  // The two to be promised, and who made the match of whom.
  if (pair.length === 2) {
    html +=
      `<section class="mw-sec">${h.head('hold-hands', isConc ? 'The offer' : 'The match', '', 'binding')}` +
      '<div class="mw-match">' +
      soulRow(h, pair[0].cid, pair[0].name, '', !!pair[0].is_you) +
      `<span class="mw-match-and" aria-hidden="true"><i></i>${ico('lozenge')}<i></i></span>` +
      soulRow(h, pair[1].cid, pair[1].name, '', !!pair[1].is_you) +
      '</div>';
    if (prop && asked) {
      const by = prop.is_you ? 'you' : prop.name;
      const to = asked.is_you ? 'you' : asked.name;
      html += `<div class="mw-arranged">${esc(cap(`proposed by ${by}, to ${to}`))}.</div>`;
    }
    html += '</section>';
  }

  // Every soul who must answer, and where each stands.
  const must = parties.filter((p) => p.role !== 'proposer');
  if (must.length) {
    // counted as he can count them: the two rulers, direct counterparties,
    // his own side's told, and any answer that has reached him
    const seen = (p: ContractParty): boolean => !!p.answered && (!!p.reached || !!p.is_you);
    const waited = parties.filter((p) => {
      const ep = p as ContractParty & { is_cp?: boolean; considering?: boolean };
      return p.role === 'proposer' || p.role === 'counterparty' || !!ep.is_cp || !!ep.considering
        || seen(p) || (p.side === mySide && (p.knows || p.in_flight));
    });
    const done = waited.filter(seen).length;
    html +=
      `<section class="mw-sec">${h.head('known', 'Who must answer', `${done} of ${waited.length}`, 'answers')}` +
      '<div class="mw-parties">' +
      parties.map((p) => partyRow(h, p, mySide, kind)).join('') +
      '</div></section>';
  }
  return html;
}

/** One party's row: who they are to the match, and where they stand. */
function partyRow(h: MatterPageHooks, p: ContractParty, mySide: string, kind = 'betrothal'): string {
  const ep = p as ContractParty & { is_cp?: boolean; considering?: boolean };
  const directConc = kind === 'concubinage' && (!!ep.is_cp || !!ep.considering);
  const side = p.role === 'proposer' || p.role === 'counterparty' || p.is_you || directConc ? '' : p.side === mySide ? 'your side' : 'their side';
  const role =
    p.role === 'proposer'
      ? (kind === 'concubinage' ? 'made the offer' : 'made the match')
      : directConc
        ? 'offered concubinage'
        : p.role === 'counterparty'
          ? 'is asked for an answer'
          : p.role === 'guardian'
            ? `answers for ${p.for_name || 'a child'}`
            : p.minor
              ? 'to be promised, too young to answer'
              : (kind === 'concubinage' ? 'offered concubinage' : 'to be promised');
  // NO OMNISCIENCE: the other house tells its own souls; what they make of
  // it is the lord's to see only when their answer has reached him.
  const hidden = !directConc && (p.role === 'subject' || p.role === 'guardian') && !p.is_you && p.side !== mySide && !(p.answered && p.reached);
  const told = !hidden && p.knows && p.channel && p.channel !== 'own' ? CHANNEL_WORDS[p.channel] ?? '' : '';
  const line = [role, side, told].filter(Boolean).join(' · ');
  const [label, tone]: [string, string] = hidden
    ? ['Theirs to tell', 'dim']
    : directConc && !p.answered
      ? [ep.considering ? 'Considering your offer' : 'Waiting on their answer', 'amber']
      : partyStanding(p);
  const chip = label ? `<span class="mw-st mw-st-${tone}">${esc(label)}</span>` : '';
  return soulRow(h, p.cid, p.name, cap(line), !!p.is_you, chip);
}

/** The doors a match has beyond its verbs: a letter to each of his side
 *  still untold (the Letters window, the match attached), and the plain
 *  rule of the face-to-face telling. */
function contractDoors(m: PageMatter, h: MatterPageHooks): string {
  const tell = (m.verbs ?? []).find((v) => v.id === 'tell' && v.enabled);
  const names = (tell?.choices ?? []).filter((c) => c.enabled !== false);
  if (!names.length) return '';
  let html =
    '<p class="mw-hint">To tell one face to face, they must stand before you; in a talk with them the match is ' +
    'among the matters. A letter tells them where they are, and their answer rides back.</p>';
  // not while a letter is set aside for this window: 'Write to ...' would open a NEW letter
  // over the one he left (review 11-04: his words were lost) - the caller says so in `letters`
  if (h.letters) {
    html += '<div class="tp-chips mw-doors">';
    for (const c of names) {
      html += `<button type="button" class="tp-chip mw-door" data-act="letter" data-cid="${esc(c.id)}" data-id="${esc(m.id)}">${ico('letter')}<span>${esc(`Write to ${c.label}…`)}</span></button>`;
    }
    html += '</div>';
  }
  return html;
}

/** AN APPEAL (petitions kind 'appeal'): who begs, about what match, and
 *  where they stand, in plain words - they came before him and said it. */
function appealHtml(m: PageMatter, h: MatterPageHooks): string {
  const ref = m.ref ?? {};
  const name = String(ref.name || 'They');
  const st = String(ref.stance || '');
  const words = APPEAL_STANCE[st] ?? '';
  const why = (st === 'reluctant' || st === 'unwilling') && ref.why ? WHY_WORDS[String(ref.why)] ?? '' : '';
  const forWhom = ref.child_name ? `for ${ref.child_name}, too young to plead` : '';
  let html = `<section class="mw-sec">${h.head('face', 'Where they stand')}<div class="mw-parties">`;
  const line = [String(ref.role || ''), forWhom].filter(Boolean).join(' · ');
  const chip = words ? `<span class="mw-st mw-st-${st === 'unwilling' ? 'bad' : 'amber'}">${esc(cap(st))}</span>` : '';
  html += soulRow(h, String(ref.cid || ''), name, cap(line), false, chip);
  html += '</div>';
  if (words) {
    html += `<p class="mw-stance">${esc(`${cap(name)} ${words}${why ? `: ${why}` : ''}.`)}</p>`;
  }
  const about = String(ref.target_name || '');
  if (about) {
    html += `<div class="mw-arranged">${esc(`The match is with ${about}${ref.sealed ? ', and it is sealed already' : ''}.`)}</div>`;
  }
  if (Number(ref.appeal_seq) > 0) {
    html += `<div class="mw-arranged">${esc('You have bargained with them once already; it softened them, but not enough.')}</div>`;
  }
  return html + '</section>';
}

/** THE NIGHT (contracts.night_cards): with whom, and the one question. The
 *  other's answer is given and never shown. */
function nightHtml(m: PageMatter, h: MatterPageHooks): string {
  const ref = m.ref ?? {};
  const name = String(ref.name || '');
  if (!name) return '';
  return (
    `<section class="mw-sec">${h.head('heart', 'With whom')}<div class="mw-parties">` +
    soulRow(h, String(ref.cid || ''), name, 'Not your lover. Whether they would come again, they keep to themselves.', false) +
    '</div></section>'
  );
}

/** THE COUNCIL'S ULTIMATUM (C8, db/plot_depose.answer_council_turning):
 *  the men of his own table who turned, then what each answer costs - the
 *  weight of it on the page before the two chips. Fixed narration; the
 *  answer itself is his chip, and it is final. */
function turningHtml(m: PageMatter, h: MatterPageHooks): string {
  const ref = m.ref ?? {};
  const cids = Array.isArray(ref.bloc_cids) ? (ref.bloc_cids as unknown[]).map(String) : [];
  const names = Array.isArray(ref.bloc_names) ? (ref.bloc_names as unknown[]).map(String) : [];
  let html = '';
  if (names.length) {
    html += `<section class="mw-sec">${h.head('council', 'Those who turned')}<div class="mw-parties">`;
    html += cids.length === names.length
      ? names.map((n, i) => soulRow(h, cids[i], n, 'Sits at your table, and stands against you.', false)).join('')
      : names.map((n) => soulRow(h, '', n, 'Sits at your table, and stands against you.', false)).join('');
    html += '</div></section>';
  }
  html +=
    `<section class="mw-sec mw-turning">${h.head('sceptre', 'The seat itself')}` +
    '<p class="mw-passage">This is no motion to be tabled or set aside. It is your seat they ask for, and the answer is yours alone.</p>' +
    '<ul class="mw-whynot">' +
    '<li><b>Yield the seat</b> — it passes from you, and it does not come back by asking. If it was the last seat you held, your days as a lord end with it.</li>' +
    '<li><b>Defy the table</b> — you keep the seat, and those who turned refuse you their fealty and become your enemies. One with land and men behind the claim may take it to war.</li>' +
    '</ul></section>';
  return html;
}

/** A RISING CRISIS (OI-2281): claimant or popular revolt against the lord's seat. */
function risingHtml(m: PageMatter, h: MatterPageHooks): string {
  const ref = m.ref ?? {};
  const isClaimant = String(ref.rising_kind || '') !== 'popular';
  const cid = String(ref.claimant_id || '');
  const cname = String(ref.claimant_name || '');
  const tname = String(ref.title_name || ref.county_name || 'your seat');
  let html = '';
  if (isClaimant && cname) {
    html += `<section class="mw-sec">${h.head('sceptre', 'The claimant')}<div class="mw-parties">` +
      soulRow(h, cid, cname, `Lays claim to ${tname}.`, false) + '</div></section>';
  }
  html += `<section class="mw-sec mw-turning">${h.head('swords', isClaimant ? 'The rising' : 'The revolt')}` +
    `<p class="mw-passage">${esc(isClaimant ? `This rising threatens ${tname} directly and cannot be tabled.` : `Unrest in ${tname} has broken into open revolt.`)}</p>` +
    '<ul class="mw-whynot">' +
    '<li><b>Crush the rising</b> — send your men to break them by force; defeat risks the seat or ravaged stores.</li>' +
    '<li><b>Concede to their demands</b> — lighten taxes and open alms to buy peace without bloodshed.</li>' +
    (isClaimant ? '<li><b>Yield the seat</b> — irreversible: you surrender the title to the claimant.</li>' : '') +
    '</ul></section>';
  return html;
}

/** A WAR THREAT WARNING (OI-2213 P5): sensed rival war preparations from committed intel. */
function threatHtml(m: PageMatter, h: MatterPageHooks): string {
  const ref = m.ref ?? {};
  const rcid = String(ref.attacker_ruler_id || '');
  const rname = String(ref.attacker_ruler_name || '');
  const aname = String(ref.attacker_name || 'a neighbour');
  const lvl = String(ref.level || 'signs');
  const signs = Array.isArray(ref.signs) ? (ref.signs as unknown[]).map(String).filter(Boolean) : [];
  let html = '';
  if (rname) {
    html += `<section class="mw-sec">${h.head('swords', 'The rival')}<div class="mw-parties">` +
      soulRow(h, rcid, rname, `Ruler of ${aname} (${lvl} word).`, false) + '</div></section>';
  }
  html += `<section class="mw-sec">${h.head('warn', 'What your word shows')}` +
    `<p class="mw-passage">Certainty: <b>${esc(lvl)}</b>${ref.cause_word ? ` · Cause: ${esc(String(ref.cause_word))}` : ''}${signs.length ? ` · Signs: ${esc(signs.join(', '))}` : ''}.</p>` +
    '<ul class="mw-whynot">' +
    '<li><b>Send formal warning</b> — irreversible: confront them openly once you hold sure word of their aim.</li>' +
    '<li><b>Prepare defences</b> — double border watches and alert the garrison.</li>' +
    '<li><b>Dismiss the report</b> — set this report aside for thirty days.</li>' +
    '</ul></section>';
  return html;
}

/** How a soul was told of a match (contracts.CHANNEL_TERM's channels). */
const CHANNEL_WORDS: Record<string, string> = {
  talk: 'told face to face',
  envoy: 'told by your envoy',
  letter: 'told by letter',
  word: 'heard it from others',
};

/** A party's standing as a chip: [label, tone]. Only what the lord knows: an
 *  answer is shown once it has REACHED him; until then it is still awaited. */
function partyStanding(p: ContractParty): [string, string] {
  if (p.role === 'proposer') return [p.is_you ? 'Your proposal' : 'Proposed it', 'ok'];
  if (p.appeal === 'open') return [p.is_you ? 'You appeal' : 'Appeals against it', 'bad'];
  if (p.answered) {
    if (!p.reached && !p.is_you) return [p.role === 'counterparty' ? 'Awaits the answer' : 'Told; no answer yet', 'amber'];
    if (p.answer === 'yes') return [p.is_you ? 'You consent' : 'Consents', 'ok'];
    if (p.answer === 'submitted') return ['Submits to it', 'amber'];
    if (p.answer === 'bargained') return ['Agreed, on terms', 'ok'];
    if (p.answer === 'no') return ['Refuses', 'bad'];
    return ['Answered', 'ok'];
  }
  if (p.knows) {
    if (p.minor) return ['Told; too young to answer', 'dim'];
    return [p.is_you ? 'Awaits your answer' : 'Told; no answer yet', 'amber'];
  }
  if (p.in_flight) return ['Word rides to them', 'amber'];
  if (p.role === 'counterparty') return [p.is_you ? 'Awaits your answer' : 'Awaits the answer', 'amber'];
  return ['Not yet told', 'dim'];
}

/** An appellant's stance, in the third person (deeds.STANCE_WORDS). */
const APPEAL_STANCE: Record<string, string> = {
  reluctant: 'would go along with it only reluctantly',
  unwilling: 'is set against it',
  neutral: 'takes no side in it',
  dutiful: 'accepts it as a duty',
  glad: 'is glad of it',
};

/** The reason a soul gives for a stance against a match (deeds._weigh_bond's
 *  keys and contracts.CHANNEL_TERM's), as they would put it to the lord. */
const WHY_WORDS: Record<string, string> = {
  no_desire: 'they feel nothing for the one chosen',
  opinion: 'they think ill of the one chosen',
  age_gap: 'too many years lie between them',
  faith: 'the one chosen keeps another faith',
  set_aside_lover: 'they would have to give up one they love',
  by_letter: 'they were told of it by letter, not to their face',
  last_to_know: 'they were the last to hear of it',
};

function listNames(names: string[]): string {
  return listOf(names.map((x) => cap(x)));
}

/** "A", "A and B", "A, B and C". */
function listOf(n: string[]): string {
  if (n.length <= 1) return n.join('');
  return `${n.slice(0, -1).join(', ')} and ${n[n.length - 1]}`;
}
