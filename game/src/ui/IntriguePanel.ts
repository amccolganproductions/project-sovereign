import type {
  IntrigueBook, IntrigueName, IntrigueTargetView, KinAbroadEntry, KinAbroadList, PlotBacking, PlotEnded,
  PlotInvitation, PlotMemberRef, PlotRef, PlotRunning, SpyAgentView, SpyStaffView, StatecraftActBody, WarFavourKind,
} from '../net/BackendAPI';
import { fmtLSD } from '../core/money';
import { DEMAND_STATE, blackmailPrices, type BlackmailRecord } from '../net/intrigue';
import { FolioWindow, cap, cleanStyle, dateText, days, esc, faceSlot, ico, sentence, type InfoCard } from './folioWindow';
import { deedRowHtml, type DeedRowView } from './deedRow';
import { openAnswerByLetter } from './orderByLetter';

/**
 * THE INTRIGUE BOOK (Epic C phase C5) — the lord's own plots, and every plot
 * he knows of, in the folio windows' language: the Deeds window's sibling
 * (it wears .ew and the Deeds window's rows), with the docket's chapter on
 * the right.
 *
 * The LEFT page is the buckets the user agreed: the schemes he leads, the
 * invitations that wait on his answer, the schemes he backs, those against
 * him and his, those he knows of elsewhere, what he holds over others
 * (leverage, C7) and what is ended — empty ones step aside, the first two
 * keep a quiet line. A second leaf, Spies, holds his spymaster, the agents
 * he has placed abroad and the informers who carry him word (C6, read from
 * spy_staff.book_view), and his kin married or sent into other houses, with
 * the asks he may put to them (kin_abroad). The RIGHT page is the chosen plot: how it stands in
 * WORDS (ripeness, odds, secrecy — never a number), who is in it, what it
 * still needs, and the chips the server allows, each with its why-not.
 *
 * A third right page is the TARGET view, opened from a soul's dossier
 * ("Scheme…"): the schemes he may lay against them, each with its reason
 * when it cannot be, and — when he already leads one — the way to draw them
 * into it by letter (a soul under his own roof is sounded out face to face,
 * in a talk's Asks drawer; the server says so, and so does the page).
 *
 * The book law: it SHOWS, and the lord ACTS by chips; an act that cannot be
 * unsaid is a two-step armed chip, its answer written inline beside it, never
 * a pop-up and never a toast. A strike far off says only that word has gone:
 * how it went comes back as word, at the speed of word.
 */

type Leaf = 'plots' | 'spies';
type BucketKey = 'running' | 'invitations' | 'backing' | 'against_you' | 'known_elsewhere' | 'leverage' | 'held' | 'ended';

/** The selection on the right: a bucket's plot, or the target view. */
type Pick =
  | { kind: 'plot'; bucket: BucketKey; id: string }
  | { kind: 'target'; cid: string; name: string }
  | { kind: 'spymaster' }
  // C6: the Spies leaf
  | { kind: 'agent'; id: string }
  | { kind: 'informer'; id: string }
  | { kind: 'kin'; cid: string }
  // C7: a row of the Leverage buckets (its key: secret:/mine:/vote:/sil:/fav:/on:/done:/swore:/bound:/owe:)
  | { kind: 'lev'; key: string }
  | null;

/** C7: one row of the Leverage buckets, and its right page's makings. */
interface LevItem {
  key: string;
  bucket: 'leverage' | 'held';
  glyph: string;
  line: string;
  meta: string;
  st: [string, string] | null;
  kicker: string;
  title: string;
  /** the passage: what it is, in plain words */
  passage: string[];
  /** the soul it concerns (their dossier) */
  soul?: { cid: string; name: string; role: string };
  /** further sections, already drawn */
  more?: string;
  /** a secret held IS a deed: drawn by the shared deed row (deedRow.ts) */
  deed?: DeedRowView;
  /** whom a secret held is over, shown in the row (one secret, two souls: two rows that differ) */
  over?: string;
}

/** The book's doors to the other windows (UIOverlay sets them). */
export interface IntrigueLinks {
  dossier?: (cid: string) => void;
  /** Before You at a matter (an invitation also waits there). */
  matters?: (id: string) => void;
  /** The Letters window on a letter (the invitation's own letter). */
  letter?: (letterId: string) => void;
  /** The Deeds window on a deed (a known plot's deed: lay it before the court). */
  deeds?: (deedId: string) => void;
  /** The Council window at the spymaster's seat. */
  council?: () => void;
  /** C6: the Rulers window at a realm (what an agent there has learned). */
  rulers?: (tid: string) => void;
  /** A strike drew steel: the fight strip takes the screen. */
  fight?: () => void;
  /** C7: the Letters composer, to one soul (put a price on a secret by letter). */
  write?: (cid: string) => void;
}

const BUCKETS: { key: BucketKey; icon: string; label: string; info: string; always?: boolean; empty?: string }[] = [
  { key: 'running', icon: 'sneak', label: 'Your schemes', info: 'schemes', always: true,
    empty: 'You lead no scheme. Open the dossier of the one you would bring down and choose Scheme.' },
  { key: 'invitations', icon: 'letter', label: 'Invitations', info: 'invitations', always: true,
    empty: 'No one has sounded you out.' },
  { key: 'backing', icon: 'hold-hands', label: 'Schemes you back', info: 'backing' },
  { key: 'against_you', icon: 'warn', label: 'Against you and yours', info: 'against' },
  { key: 'known_elsewhere', icon: 'known', label: 'Known elsewhere', info: 'elsewhere' },
  { key: 'leverage', icon: 'pry', label: 'What you hold over others', info: 'leverage' },
  // C7: the demands that have reached him, and what he swore or owes for them
  { key: 'held', icon: 'warn', label: 'What others hold over you', info: 'held' },
  { key: 'ended', icon: 'scroll', label: 'Ended', info: 'ended' },
];

/** The tasks each scheme has, as plot_schemes.JOBS_FOR_AIM words them (the
 *  member rows carry only the key). */
const JOBS: Record<string, [string, string][]> = {
  'kill/poison': [['food', 'A hand at the board or kitchen'], ['hand', 'A quiet hand']],
  'kill/blade': [['blade', 'A second blade'], ['key', 'A key to the door'], ['hand', 'A quiet hand']],
  'undermine/council': [['voice', 'A voice at their board'], ['hand', 'A quiet hand']],
  'undermine/dues': [['payer', 'Tamper with the render'], ['hand', 'A quiet hand']],
  'undermine/slander': [['voice', 'Carry word through the hall'], ['hand', 'A quiet hand']],
  'undermine/skim': [['hand', 'Bleed the tallies']],
  // C8: a depose plot's one task (plot_schemes.JOBS_FOR_AIM)
  'depose/rising': [['hand', 'Stand with the claim']],
  'depose/council': [['hand', 'Stand with the claim']],
  'depose/vassal': [['hand', 'Stand with the claim']],
};

/** What the task NEEDS, in a line, for the "What it needs" section: the
 *  strike's own gate (plot_strike.can_strike_now) in plain words. */
const AIM_NEEDS: Record<string, string> = {
  'kill/poison': 'Someone of yours must come near their food or cup.',
  'kill/blade': 'Blades of yours near enough to strike, and a way to their door.',
  'undermine/council': 'Someone of yours who sits at their council.',
  'undermine/dues': 'Someone of yours who owes them a render.',
  'undermine/slander': 'Tongues to carry the tale.',
  'undermine/skim': 'A hand on their tallies.',
  // C8 (plot_depose.strike_depose): what each way of unseating them needs
  'depose/rising': 'Men behind the claim: a landed backer to raise the banners, or enough of their own household to take the seat.',
  'depose/council': 'Most of those who sit at their council, turned and still seated when it is put to them.',
  'depose/vassal': 'Their vassals, pledged to break from them together.',
  // the traitor's plots, seen from outside (plot_betray)
  'betray/sell_secrets': 'A seat where their secrets are kept, and a buyer who hates them.',
  'betray/open_gate': 'A hand at the gate while the siege stands.',
};

const jobLabel = (kind: string, aim: string, job: string): string =>
  (JOBS[`${kind}/${aim}`] ?? []).find(([k]) => k === job)?.[1] ?? '';

const ODDS: Record<string, string> = {
  faint: 'Faint — as things stand it would most likely fail.',
  doubtful: 'Doubtful — more against it than for it.',
  even: 'Even — it could go either way.',
  promising: 'Promising — it leans your way.',
  strong: 'Strong — it should carry.',
};
const SECRECY: Record<string, string> = {
  tight: 'Tight — few could know of it.',
  guarded: 'Guarded — it keeps, for now.',
  fraying: 'Fraying — word of it is getting about.',
  leaky: 'Leaky — it is all but known.',
};
const RIPENESS: Record<string, string> = {
  'days yet': 'Days yet — it is not ready to strike.',
  soon: 'Soon — a day or two more.',
  ready: 'Ready — it may be struck.',
};
const ENDED: Record<string, string> = {
  succeeded: 'Carried out',
  failed: 'It failed',
  exposed: 'Laid bare',
  abandoned: 'Abandoned',
  struck: 'Struck',
  thwarted: 'Thwarted',
};
const ROLE: Record<string, string> = { leader: 'Leads it', recruit: 'Has a part in it', supporter: 'Backs it' };

/** The pending invitation's state, as the lord would say it. */
const INVITE_STATE: Record<string, string> = {
  riding: 'Your word rides to them',
  awaiting: 'They have it, and have not answered',
  reply_riding: 'Their answer rides back to you',
};
const WAR_FAVOURS: readonly [WarFavourKind, string, string][] = [
  ['refuse_muster', 'Refuse muster', 'Bind them to refuse their liege’s muster for 180 days (and pull back banners in the field).'],
  ['sit_out_alliance', 'Sit out alliance', 'Bind them to sit out allies’ calls to arms for 180 days.'],
  ['open_gate', 'Open gate', 'If they keep a gate in a besieged fort, force them to unbar it.'],
];
const WAR_FAVOUR_OK: Record<WarFavourKind, string> = {
  refuse_muster: 'You call it in: they will refuse their liege’s muster.',
  sit_out_alliance: 'You call it in: they will sit out their allies’ calls to arms.',
  open_gate: 'You call it in: the gate will stand unbarred for your men.',
};

/** The keep strike's refusal codes (plot_strike.can_strike_now / strike_plot)
 *  in words; the remote gate already speaks a sentence. */
const STRIKE_WHY: Record<string, string> = {
  not_ripe: 'The scheme is not yet ripe.',
  already_tried_today: 'You have tried once today. Try again tomorrow.',
  leader_dead: 'You are beyond it.',
  target_dead: 'Your quarry is beyond you.',
  no_conspirators: 'No one stands with you in it yet.',
  target_away: 'Your quarry is not within these walls just now.',
  already_poisoned: 'The poison is already in their cup.',
  no_food_access: 'No one of yours can come near their food or cup. Find a hand at the board or kitchen.',
  no_attackers: 'No blade of yours is near enough to strike.',
  no_target_room: 'You cannot tell where your quarry lies.',
  awaiting_sleep: 'It is set for the night: the blow falls when they sleep.',
  target_in_fight: 'Your quarry is already fighting.',
  too_crowded: 'Too many are about them to strike unseen.',
  no_councillor: 'No one of yours sits at their council.',
  no_payers: 'No one of yours owes them a render.',
  lockpick_failed: 'The lock held. Try another day.',
  door_locked: 'Their door is shut against you.',
  honour_forbids_lie: 'Your honour will not let you spread a lie.',
  unsupported_plot: 'This scheme cannot be struck from here.',
  not_c2_plot: 'This scheme cannot be struck from here.',
  no_plot: 'That scheme is over.',
};

/** A server reason as a sentence: a code is worded, a sentence kept. */
function why(reason: string | null | undefined, fallback = 'It cannot be done just now.'): string {
  const r = (reason ?? '').trim();
  if (!r) return fallback;
  if (STRIKE_WHY[r]) return STRIKE_WHY[r];
  if (/^[a-z0-9_:]+$/.test(r)) return fallback;
  return sentence(r);
}

const INFO: Record<string, InfoCard> = {
  schemes: {
    title: 'Your schemes',
    what: 'The scheme you lead. You may lead one at a time.',
    how: [
      'A scheme ripens: in days when you and your quarry share a keep, in weeks against another court.',
      'It is struck only when ripe, and only from within their walls, or through a sworn hand who lives inside them.',
      'Each soul drawn in makes it stronger, and each who knows of it is another tongue that may let it slip.',
      'Ask those under your roof face to face, in a talk (the Asks drawer). Write to those far off: their answer rides back by letter.',
    ],
  },
  invitations: {
    title: 'Invitations',
    what: 'Schemes others have put to you, once you have heard them: a letter whose seal you broke, or a word in person.',
    how: [
      'They also wait in Before You. Unanswered for three weeks, they lapse.',
      'An answer by letter rides back to the one who asked. Until it is read, you are not counted in.',
      'A letter can be lost or taken on the road, and your answer read by other eyes.',
      'To inform on them sends word to their quarry, or to those who would act on it.',
    ],
  },
  backing: {
    title: 'Schemes you back',
    what: 'Schemes you have joined or lent your name to.',
    how: [
      'You may withdraw before it strikes. What you pledged stays on record.',
      'Far from the one who leads it, your withdrawal rides by letter, and holds when it is read.',
    ],
  },
  against: {
    title: 'Against you and yours',
    what: 'Schemes you have uncovered against you, your spouse, your children or your heirs.',
    how: ['Only what you have learned is here, and only those you know to be in it.', 'Open the deed to lay it before a court, or to have those under your roof seized.'],
  },
  elsewhere: {
    title: 'Known elsewhere',
    what: 'Schemes you know of that touch others.',
    how: ['Only those you know to be in them are named.'],
  },
  leverage: {
    title: 'What you hold over others',
    what: 'Secrets you hold that could be pressed, the prices you have asked, and what was yielded to you for them.',
    how: [
      'Press a secret face to face, in a talk (Asks, Press them), or by letter (Put a price on your silence).',
      'Spoken where others can hear, or found in a letter on the road, a price put on a secret is extortion: a crime.',
      'Paid, the secret stays yours, and they will not love you for it. Refused, what you know goes to those it would hurt most.',
    ],
  },
  held: {
    title: 'What others hold over you',
    what: 'Demands that have reached you, and what you swore, owe or are bound to for them.',
    how: [
      'A demand made face to face is answered in a talk with them; one made by letter, on its letter or in Before You.',
      'Refused, or left unanswered past its day, they mean to carry what they know to those it would hurt most.',
      'Yielding does not unmake what they know.',
    ],
  },
  ended: {
    title: 'Ended',
    what: 'Schemes you led or took part in that are over: carried out, failed, laid bare or abandoned.',
  },
  standing: {
    title: 'How it stands',
    what: 'Your own reckoning of the scheme, in words.',
    how: [
      'Ripeness: whether it may be struck yet.',
      'Odds: its strength against your quarry’s guard (their wits, their spymaster, their nature).',
      'Secrecy: how close it is held. Every soul you sound out lowers it; a refusal lowers it more.',
    ],
  },
  start: {
    title: 'Laying a scheme',
    what: 'Choose how you would bring them down. You lead it; it starts with you alone.',
    how: [
      'You may lead only one scheme at a time.',
      'Against one who shares your keep it ripens in days; against another court, in weeks.',
      'Starting it is known to you alone. Every soul you draw in is another who knows.',
    ],
  },
  letter: {
    title: 'An invitation by letter',
    what: 'Your own words, sealed and sent. They answer by letter.',
    how: [
      'A soul under your own roof is sounded out face to face, in a talk.',
      'A letter may be lost or taken on the road; whoever reads it learns of your scheme.',
    ],
  },
  spies: {
    title: 'Spies',
    what: 'Your spymaster, the agents placed at other courts, and the informers who carry you word.',
    how: [
      'Agents are placed, ordered and called home from the Council window, at the spymaster’s seat.',
      'The spymaster can keep a hand on only so many; past that every task goes harder and every agent is easier caught.',
      'An agent works for a set time, then sends a report home by carrier. You know how it went only when it reaches you.',
      'An agent abroad can be caught. An envoy cannot.',
    ],
  },
  kin: {
    title: 'Kin abroad',
    what: 'Your kin wed or sent into other houses, and theirs in yours.',
    how: [
      'They write home now and then, and a letter rides the road like any other.',
      'You may ask one for an envoy’s errand, on their own skill with words; it carries no danger to them.',
      'You may ask one to spy. It rests on their own heart, and if they are caught the house that keeps them may confine them.',
      'At war, kin abroad may be held as hostages.',
    ],
  },
};

const nameOf = (n: IntrigueName | null | undefined, fallback = 'someone unknown to you'): string =>
  n && n.known && n.name ? n.name : fallback;

const KIND_WORD: Record<string, string> = {
  kill: 'A scheme to kill',
  undermine: 'A scheme to undermine',
  // C8
  depose: 'A scheme to unseat',
  betray: 'A betrayal',
};
const KIND_GLYPH: Record<string, string> = { kill: 'die', undermine: 'voice-whisper', depose: 'sceptre', betray: 'pry' };
const kindWord = (kind: string): string => KIND_WORD[kind] ?? 'A scheme';
const glyphOf = (kind: string): string => KIND_GLYPH[kind] ?? 'voice-whisper';

// ---- C6: the Spies leaf's words --------------------------------------------

/** How a task came out, as the report that reached him tells it. */
const RESULT: Record<string, string> = {
  success: 'it went well',
  partial: 'it went in part',
  failure: 'it came to nothing',
};
const STATION: Record<string, string> = {
  low: 'A servant of that house',
  mid: 'One of that household',
  high: 'One close to the head of its house',
};
const INF_SEAL: Record<string, [string, string]> = {
  sounding: ['Being sounded', 'amber'],
  active: ['Sends word', 'ok'],
  paused: ['Lying low', 'dim'],
  caught: ['Taken', 'bad'],
  defected: ['Turned', 'bad'],
};
const INF_LINE: Record<string, string> = {
  sounding: 'A go-between is sounding the informer out. The answer comes back by the road.',
  active: 'Word of that house comes to you, now and then.',
  paused: 'The informer keeps a head down for now; their watch is close.',
  caught: 'Their court has taken the informer.',
  defected: 'The informer has gone over to them.',
};
/** The envoy errands a kinsman may be asked without naming a soul or a
 *  purse (the others are an envoy's, from the Council window). */
const KIN_ENVOY_TASKS = new Set(['improve_relations', 'sound_out_alliance']);

function pickKeyOf(p: Pick): string {
  if (!p) return '';
  switch (p.kind) {
    case 'plot': return `${p.bucket}:${p.id}`;
    case 'target': return `target:${p.cid}`;
    case 'agent': return `agent:${p.id}`;
    case 'informer': return `informer:${p.id}`;
    case 'kin': return `kin:${p.cid}`;
    case 'lev': return `lev:${p.key}`;
    default: return 'spymaster';
  }
}

/** Where an agent stands, as the lord knows it - never ahead of the word
 *  (a finished task whose report has not come reads as work still). */
function agentStanding(a: SpyAgentView, today: number): string {
  const court = cleanStyle(a.target_name) || 'their court';
  switch (a.state) {
    case 'travelling': {
      const n = a.arrive_day && today ? a.arrive_day - today : 0;
      return `on the road to ${court}${n > 0 ? `, there in ${days(n)}` : ''}`;
    }
    case 'running':
      return a.days_left > 0 ? `at work; the report is due in ${days(a.days_left)}` : 'at work; the report is due';
    case 'awaiting_orders':
      return a.awaiting_ready ? `${RESULT[a.last_result] ?? 'the task is done'}; word waits on you` : 'the task should be done; no word of it yet';
    case 'recalling':
      return 'your recall rides after the agent';
    case 'riding_home':
      return 'riding home';
    case 'caught':
      return `taken at ${court}`;
    case 'defected':
      return `gone over to ${court}`;
    default:
      return a.state;
  }
}

function agentSeal(a: SpyAgentView): [string, string] | null {
  if (a.state === 'caught') return ['Taken', 'bad'];
  if (a.state === 'defected') return ['Turned', 'bad'];
  if (a.state === 'awaiting_orders' && a.awaiting_ready) return ['Awaits you', 'amber'];
  if (a.state === 'riding_home' || a.state === 'recalling') return ['Coming home', 'dim'];
  return null;
}

function kinCourt(k: KinAbroadEntry): string {
  return cleanStyle(k.court_name || '') || (k.court_ruler_name ? `${k.court_ruler_name}’s court` : 'another court');
}

function kinMode(k: KinAbroadEntry): string {
  if (k.held) return 'held there';
  if (k.pending_task) return 'your request rides to them';
  switch (k.mode) {
    case 'envoy_task': return k.task_label ? `on an errand: ${k.task_label.toLowerCase()}` : 'on an errand';
    case 'spy_work': return 'watching for you';
    case 'silent': return 'no letters come';
    default: return 'writes home';
  }
}

function kinStanding(k: KinAbroadEntry): string {
  const court = kinCourt(k);
  if (k.held) return `held at ${court} while the war lasts`;
  if (k.awaiting_continue) return `their errand is done (${RESULT[k.last_outcome] ?? 'done'}), and they wait on your word`;
  if (k.pending_task) return 'your request rides to them; they answer by their own heart when it comes';
  const due = k.due_day ? `, until about ${dateText(k.due_day)}` : '';
  switch (k.mode) {
    case 'envoy_task': return `on an envoy’s errand at ${court}: ${(k.task_label || 'an errand').toLowerCase()}${due}. Word of it comes home by letter`;
    case 'spy_work': return `watching ${court} for you${due}. What they learn comes home by letter, and they may be caught at it`;
    case 'silent': return `at ${court}, and no letters come from them`;
    default: return `at ${court}; they write home now and then, and their letters ride the road`;
  }
}

export class IntriguePanel extends FolioWindow {
  links: IntrigueLinks = {};
  private book: IntrigueBook | null = null;
  private failed = false;
  private leaf: Leaf = 'plots';
  private pick: Pick = null;
  /** The target view's read (per open, per soul). */
  private target: IntrigueTargetView | null = null;
  private targetState: 'none' | 'wait' | 'ok' | 'fail' = 'none';
  /** Folded buckets (Ended starts folded). */
  private readonly folded = new Set<string>(['ended']);
  /** The invitation-by-letter composer on the target page. */
  private compose: { role: 'recruit' | 'supporter'; job: string; body: string } | null = null;
  private loadSeq = 0;
  // ---- C6: the Spies leaf's reads (spy_staff_view, kin_abroad_list) -------
  private staff: SpyStaffView | null = null;
  private kin: KinAbroadList | null = null;
  private spiesState: 'none' | 'wait' | 'ok' | 'fail' = 'none';
  /** The ask being put to a kinsman: the mode and the task. */
  private kinAsk: { cid: string; mode: 'envoy_task' | 'spy_work'; task: string; answer?: boolean } | null = null;

  constructor(parent: HTMLElement) {
    super(parent, { cls: 'intrigue-panel', prefix: 'iw', label: 'The Intrigue Book', kicker: 'Intrigue' });
    this.frame.classList.add('ew');
    // The bench's door (look bench): the book and a page from payloads.
    (window as Window & {
      __intrigueFixture?: (b: IntrigueBook, o?: {
        plot?: string; leaf?: Leaf; target?: { cid: string; name: string; view: IntrigueTargetView };
        staff?: SpyStaffView; kin?: KinAbroadList; pick?: Pick;
      }) => void;
    }).__intrigueFixture = (b, o) => {
      this.show();
      this.seq++;
      this.loadSeq++;
      this.book = b;
      this.failed = false;
      this.leaf = o?.leaf ?? 'plots';
      this.pick = null;
      if (o?.staff || o?.kin) {
        this.staff = o.staff ?? null;
        this.kin = o.kin ?? null;
        this.spiesState = 'ok';
      }
      if (o?.pick) this.pick = o.pick;
      if (o?.plot) this.pick = this.findPlot(o.plot);
      if (o?.target) {
        this.pick = { kind: 'target', cid: o.target.cid, name: o.target.name };
        this.target = o.target.view;
        this.targetState = 'ok';
        this.compose = null;
      }
      this.render();
    };
  }

  toggle(): void {
    if (this.isOpen()) this.close();
    else this.open();
  }

  /** Open the book — on a plot (any bucket holding it), on the target view
   *  for one soul (from their dossier), or on a leaf. */
  open(o: { plot?: string | null; target?: { cid: string; name: string } | null; leaf?: Leaf; lev?: string | null } = {}): void {
    if (!this.api) return;
    const fresh = this.show();
    if (fresh) {
      this.pick = null;
      this.leaf = 'plots';
      this.compose = null;
    }
    if (o.leaf) this.leaf = o.leaf;
    // C7: at one row of the Leverage buckets (the docket's foot link)
    if (o.lev) {
      this.leaf = 'plots';
      this.pick = { kind: 'lev', key: o.lev };
      this.folded.delete('held');
      this.folded.delete('leverage');
    }
    if (o.target) {
      this.leaf = 'plots';
      this.pick = { kind: 'target', cid: o.target.cid, name: o.target.name };
      this.compose = null;
      void this.loadTarget(o.target.cid);
    }
    this.render();
    void this.load(o.plot ?? null);
    if (this.leaf === 'spies') void this.loadSpies();
  }

  protected override infoCard(key: string): InfoCard | null {
    return INFO[key] ?? null;
  }

  protected override onClosed(): void {
    this.loadSeq++;
  }

  // ---- the wire ------------------------------------------------------------

  private async load(focus: string | null = null): Promise<void> {
    const api = this.api;
    if (!api) return;
    const mine = ++this.loadSeq;
    try {
      const b = await api.intrigueBook();
      if (mine !== this.loadSeq || !this.isOpen()) return;
      this.book = b && b.buckets ? b : null;
      this.failed = !this.book;
    } catch (err) {
      if (mine !== this.loadSeq || !this.isOpen()) return;
      console.warn('[intrigue] the book could not be read:', err);
      this.failed = !this.book;
    }
    if (focus) {
      const p = this.findPlot(focus);
      if (p) this.pick = p;
    }
    // A plot that has left its bucket (answered, struck, ended): follow it;
    // one gone from the book entirely keeps its page, to say so beside the
    // answer that sent it.
    if (this.pick?.kind === 'plot' && !this.plotIn(this.pick.bucket, this.pick.id)) {
      this.pick = this.findPlot(this.pick.id) ?? this.pick;
    }
    this.render();
  }

  /** C6: the Spies leaf's two reads - the staff (the council book's own
   *  spy_staff.book_view) and the kin abroad. Read each time the leaf opens. */
  private async loadSpies(): Promise<void> {
    const api = this.api;
    if (!api) return;
    const seq = this.seq;
    if (this.spiesState !== 'ok') this.spiesState = 'wait';
    this.paintLeft();
    const [st, kn] = await Promise.all([
      api.statecraftAct({ action: 'spy_staff_view' }).catch((): null => null),
      api.statecraftAct({ action: 'kin_abroad_list' }).catch((): null => null),
    ]);
    if (seq !== this.seq || !this.isOpen()) return;
    const sv = st as unknown as (SpyStaffView & { ok?: boolean }) | null;
    this.staff = sv && sv.ok !== false && Array.isArray(sv.agents) ? sv : null;
    const kv = kn as unknown as KinAbroadList | null;
    this.kin = kv && kv.ok !== false ? kv : null;
    this.spiesState = this.staff || this.kin ? 'ok' : 'fail';
    this.paintLeft();
    this.paintRight();
  }

  private async loadTarget(cid: string): Promise<void> {
    const api = this.api;
    if (!api) return;
    this.target = null;
    this.targetState = 'wait';
    const seq = this.seq;
    try {
      const v = await api.intrigueTarget(cid);
      if (seq !== this.seq || this.pick?.kind !== 'target' || this.pick.cid !== cid) return;
      this.target = v && v.ok !== false ? v : null;
      this.targetState = this.target ? 'ok' : 'fail';
      if (!this.target && v?.reason) this.notes.set('target', { text: why(v.reason), ok: false });
    } catch (err) {
      if (seq !== this.seq) return;
      console.warn('[intrigue] the target could not be read:', err);
      this.targetState = 'fail';
    }
    this.paintRight();
  }

  // ---- finding things --------------------------------------------------------

  private list(key: BucketKey): { id: string }[] {
    const b = this.book?.buckets;
    if (!b) return [];
    if (key === 'leverage' || key === 'held') return [];   // C7: not plots (levItems)
    if (key === 'invitations') return (b.invitations ?? []).map((i) => ({ ...i, id: i.plot_id }));
    return (b[key] ?? []) as { id: string }[];
  }

  private plotIn(bucket: BucketKey, id: string): boolean {
    return this.list(bucket).some((p) => p.id === id);
  }

  private findPlot(id: string): Pick {
    for (const bk of BUCKETS) if (this.plotIn(bk.key, id)) return { kind: 'plot', bucket: bk.key, id };
    return null;
  }

  private running(id: string): PlotRunning | null {
    return (this.book?.buckets.running ?? []).find((p) => p.id === id) ?? null;
  }

  // ---- drawing ---------------------------------------------------------------

  private render(): void {
    if (!this.isOpen()) return;
    this.setSub(this.subLine());
    this.paintLeft();
    this.paintRight();
  }

  private subLine(): string {
    const b = this.book?.buckets;
    if (!b) return this.failed ? 'The book cannot be read.' : 'Opening the book…';
    const bits: string[] = [];
    const run = b.running?.length ?? 0;
    const inv = b.invitations?.length ?? 0;
    const back = b.backing?.length ?? 0;
    bits.push(run ? 'You lead a scheme' : 'You lead no scheme');
    if (back) bits.push(back === 1 ? 'you back another' : `you back ${back} others`);
    if (inv) bits.push(inv === 1 ? 'one invitation waits on you' : `${inv} invitations wait on you`);
    // C7: a demand that has reached him
    const dem = b.leverage?.held_on_you?.open?.length ?? b.leverage?.demands_on_you?.length ?? 0;
    if (dem) bits.push(dem === 1 ? 'a demand waits on your answer' : `${dem} demands wait on your answer`);
    return bits.join(' · ');
  }

  private paintLeft(): void {
    const tabs =
      '<div class="dw-tools iw-tools"><div class="dw-filters" role="tablist">' +
      (['plots', 'spies'] as Leaf[]).map((l) =>
        `<button type="button" class="dw-filter${this.leaf === l ? ' on' : ''}" data-act="leaf" data-leaf="${l}" role="tab" aria-selected="${this.leaf === l}">${l === 'plots' ? 'Plots' : 'Spies'}</button>`,
      ).join('') +
      '</div></div>';
    if (!this.book) {
      const msg = this.failed ? 'The book cannot be read just now.' : 'Opening the book…';
      this.paintPage('left', tabs + `<div class="${this.failed ? 'lw-quiet dw-fail' : 'lw-wait'}">${esc(msg)}</div>`, false);
      return;
    }
    const body = this.leaf === 'spies' ? this.spiesList() : this.bucketsHtml();
    this.paintPage('left', tabs + `<div class="dw-list iw-list fw-scroll">${body}</div>`);
  }

  private bucketsHtml(): string {
    const b = this.book?.buckets;
    if (!b) return '';
    let html = '';
    for (const bk of BUCKETS) {
      const rows = this.rowsOf(bk.key);
      if (!rows.length && !bk.always) continue;
      const folded = this.folded.has(bk.key);
      html +=
        `<section class="dw-sec iw-sec${folded ? ' folded' : ''}">` +
        '<div class="lw-h dw-h">' +
        `<button type="button" class="dw-fold" data-act="fold" data-key="${bk.key}" aria-expanded="${!folded}" title="${folded ? 'Open' : 'Fold'} this group">` +
        `${ico(folded ? 'chevron-right' : 'chevron-down', 'dw-chev')}${ico(bk.icon)}<span>${esc(bk.label)}</span></button>` +
        `${this.info(bk.info)}<span class="lw-count">${rows.length}</span></div>`;
      if (!folded) html += rows.length ? rows.join('') : `<div class="lw-quiet">${esc(bk.empty ?? 'None.')}</div>`;
      html += '</section>';
    }
    return html;
  }

  private rowsOf(key: BucketKey): string[] {
    const b = this.book?.buckets;
    if (!b) return [];
    switch (key) {
      case 'running':
        return (b.running ?? []).map((p) => this.row(key, p.id, p.kind, `${p.aim_label}, against ${nameOf(p.target)}`,
          `Ripeness: ${p.ripeness?.band || 'days yet'} · Odds: ${p.odds_band}`,
          p.ripeness?.ripe ? ['Ready', 'ok'] : ['Brewing', 'dim']));
      case 'invitations':
        return (b.invitations ?? []).map((i) => this.row(key, i.plot_id, i.kind,
          `${nameOf(i.leader)} sounds you out against ${nameOf(i.target)}`,
          `${i.aim_label}${i.via === 'letter' ? ' · by letter' : i.via === 'knock' ? ' · in person' : ''}`,
          ['Awaits you', 'amber']));
      case 'backing':
        return (b.backing ?? []).map((p) => this.row(key, p.id, p.kind, `${p.aim_label}, against ${nameOf(p.target)}`,
          `Led by ${nameOf(p.leader)}`,
          p.membership_state === 'reply_riding' ? ['Your answer rides', 'amber'] : [p.my_role === 'recruit' ? 'A part' : 'Backing', 'dim']));
      case 'against_you':
        return (b.against_you ?? []).map((p) => this.row(key, p.id, p.kind, `${p.aim_label}, against ${nameOf(p.target, 'you')}`,
          this.knownLine(p), ['Against you', 'bad']));
      case 'known_elsewhere':
        return (b.known_elsewhere ?? []).map((p) => this.row(key, p.id, p.kind, `${p.aim_label}, against ${nameOf(p.target)}`,
          this.knownLine(p), null));
      case 'ended':
        return (b.ended ?? []).map((p) => this.row(key, p.id, p.kind, `${p.aim_label}, against ${nameOf(p.target)}`,
          ROLE[p.my_role] ? `You: ${ROLE[p.my_role].toLowerCase()}` : '', [ENDED[p.state] ?? cap(p.state), 'dim']));
      case 'leverage':
      case 'held':
        return this.levItems().filter((it) => it.bucket === key).map((it) => this.levRow(it));
      default:
        return [];
    }
  }

  // ---- C7: the Leverage buckets ------------------------------------------------

  /** Every row of the two Leverage buckets, from the book's leverage block
   *  (blackmail.player_leverage_view / demands_on_player_view). */
  private levItems(): LevItem[] {
    const lv = this.book?.buckets.leverage;
    if (!lv) return [];
    const hold = lv.you_hold ?? {};
    const on = lv.held_on_you ?? {};
    const out: LevItem[] = [];
    const strip = (s: string | undefined): string => (s ?? '').replace(/[.]+$/, '');
    const theirPrice = (r: BlackmailRecord): string => {
      switch (r.demand_kind) {
        case 'coin': return fmtLSD(r.amount);
        case 'vote': return `their voice ${r.vote_side === 'against' ? 'against' : 'for'} ${strip(r.motion_line) || 'a motion'}`;
        case 'silence': return 'their silence';
        case 'favour': return r.plot_id ? 'their backing for your scheme' : 'a favour owed';
        case 'tell': {        // cases C6a: "that you tell all you know of X", worded for the lord
          const m = strip(r.demand_line).match(/know of (.+)$/);
          return m ? `all they know of ${m[1]}` : 'all they know of a matter';
        }
        default: return 'a price';
      }
    };
    // -- what he holds: the secrets he could press ------------------------------
    for (const d of hold.secrets ?? lv.secrets_held ?? []) {
      const prices = blackmailPrices(d, fmtLSD);
      const asked = !!d.active_demand_id;
      let more = `<section class="mw-sec">${this.head('purse', 'What you could ask')}`;
      if (asked) {
        more += '<p class="dw-how">You have put a price on it already; their answer has yet to come.</p>';
      } else if (prices.length) {
        const groups = new Map<string, string[]>();
        for (const p of prices) groups.set(p.group, [...(groups.get(p.group) ?? []), p.label]);
        more += '<ul class="mw-whynot iw-hows">' + [...groups].map(([g, ls]) =>
          `<li><b>${esc(g)}</b> — ${esc(ls.join('; '))}</li>`).join('') + '</ul>';
      } else {
        more += '<p class="dw-how">There is nothing you could ask of them for it just now.</p>';
      }
      more += '</section>' +
        `<section class="mw-sec iw-act">${this.head('pry', 'How to press it', '', 'leverage')}` +
        '<p class="dw-how">Face to face: in a talk with them, the Asks tab, Press them. Whisper it, or anyone near may overhear it, and a price put on a secret, overheard, is extortion.</p>' +
        '<p class="dw-how">By letter: write to them and choose Put a price on your silence. It goes under your name and seal, and a letter can be taken on the road.</p>' +
        (this.links.write && !asked
          ? `<button type="button" class="fo-btn dw-awaitbtn" data-act="write" data-cid="${esc(d.target_cid)}">${ico('letter')}<span>Write to ${esc(d.target_name)}</span>${ico('chevron-right')}</button>`
          : '') +
        '</section>';
      const meta = `Over ${d.target_name}${d.extort_count ? ` · pressed ${d.extort_count === 1 ? 'once' : `${d.extort_count} times`} before` : ''}`;
      out.push({
        deed: {
          id: d.deed_id, kind: d.kind, kindLabel: '', head: cap(d.sentence), date: '', via: d.via, belief: d.belief,
          title: `${cap(d.sentence)} · ${meta}`,
        },
        key: `secret:${d.deed_id}:${d.target_cid}`, bucket: 'leverage', glyph: 'known',
        line: d.sentence, meta,
        st: asked ? ['Price asked', 'amber'] : null, over: d.target_name,
        kicker: 'A secret you hold', title: d.target_name, passage: [sentence(d.sentence)],
        soul: { cid: d.target_cid, name: d.target_name, role: 'The one it touches' }, more,
      });
    }
    // -- the prices he has asked -------------------------------------------------
    for (const r of hold.demands ?? []) {
      const who = r.to_name || 'someone';
      const st = DEMAND_STATE[r.status] ?? cap(r.status);
      const tone = r.status === 'complied' ? 'ok' : r.status === 'refused' ? 'bad' : r.status === 'lapsed' ? 'dim' : 'amber';
      const passage = [
        `You asked ${who} for ${theirPrice(r)}${r.deed_line ? `, for keeping quiet that ${strip(r.deed_line)}` : ''}.`,
        `${r.via === 'letter' ? 'By letter, under your seal.' : 'Face to face.'} ${st}.`,
      ];
      if (r.status === 'refused') passage.push('What you knew went to those it would hurt most.');
      out.push({
        key: `mine:${r.id}`, bucket: 'leverage', glyph: 'pry',
        line: `Asked of ${who}: ${theirPrice(r)}`, meta: r.deed_line ? `For keeping quiet that ${strip(r.deed_line)}` : '',
        st: [st, tone], kicker: 'Your price', title: `${cap(theirPrice(r))} from ${who}`, passage,
        soul: { cid: r.to_cid, name: who, role: 'Pressed by you' },
      });
    }
    // -- what was yielded to him -----------------------------------------------
    for (const v of hold.votes ?? []) {
      const who = v.voter_name || 'A councillor';
      out.push({
        key: `vote:${v.voter}|${v.title_id}|${v.motion_key}`, bucket: 'leverage', glyph: 'council',
        line: `${who} votes ${v.side === 'against' ? 'against' : 'for'} ${strip(v.motion_line)}`, meta: 'Their voice is yours on it',
        st: ['Bound', 'ok'], kicker: 'A voice bound to you', title: who,
        passage: [`${who} is bound to vote ${v.side === 'against' ? 'against' : 'for'} ${strip(v.motion_line)}, at your price. It is spent when the motion is counted.`],
        soul: { cid: v.voter, name: who, role: 'Bound to you' },
      });
    }
    for (const s of hold.silences ?? []) {
      const who = s.silenced_name || 'Someone';
      out.push({
        key: `sil:${s.silenced}|${s.silence_deed_id}`, bucket: 'leverage', glyph: 'voice-whisper',
        line: `${who} keeps silent for you`, meta: s.silence_line ? `On ${strip(s.silence_line)}` : '',
        st: s.broken ? ['Broken', 'bad'] : ['Sworn', 'ok'], kicker: 'A silence sworn to you', title: who,
        passage: [`${who} swore to say nothing${s.silence_line ? ` of ${strip(s.silence_line)}` : ''}, at your price.${s.broken ? ' They have broken it.' : ''}`],
        soul: { cid: s.silenced, name: who, role: 'Sworn to silence' },
      });
    }
    for (const f of hold.favours ?? []) {
      const who = f.debtor_name || 'Someone';
      // CALL IT IN (C7 leftover, blackmail.redeem_favour): for a scheme of
      // his the debtor could join, or for the debtor's voice on a motion
      // before a council he sits on. Spent once called; a refusal is said.
      const fk = `fav:${f.debtor}`;
      const off = this.busy ? ' disabled' : '';
      const plotsFor = f.plots ?? [];
      const motions = f.motions ?? [];
      let more = `<section class="mw-sec iw-act">${this.head('hand', 'Call it in')}`;
      if (plotsFor.length) {
        more += '<div class="iw-grade"><span>For your scheme</span></div><div class="tp-chips iw-chips">' + plotsFor.map((p) =>
          `<button type="button" class="tp-chip mw-armable" data-act="favour" data-cid="${esc(f.debtor)}" data-plot="${esc(p.plot_id)}"${off}` +
          ` title="They will stand in it">${esc(`${p.aim_label}${p.target_name ? `, against ${p.target_name}` : ''}`)}</button>`).join('') + '</div>';
      }
      if (motions.length) {
        more += '<div class="iw-grade"><span>For their voice at your council</span></div>';
        for (const m of motions) {
          more += `<p class="dw-how">${esc(sentence(m.line))}</p><div class="tp-chips iw-chips">` +
            (['for', 'against'] as const).map((side) =>
              `<button type="button" class="tp-chip mw-armable" data-act="favour" data-cid="${esc(f.debtor)}" data-title="${esc(m.title_id)}"` +
              ` data-motion="${esc(m.motion_key)}" data-side="${side}"${off}>${side === 'for' ? 'Their voice for it' : 'Their voice against it'}</button>`).join('') +
            '</div>';
        }
      }
      more += '<div class="iw-grade"><span>In war and siege</span></div><div class="tp-chips iw-chips">' +
        WAR_FAVOURS.map(([kind, label, tip]) =>
          `<button type="button" class="tp-chip mw-armable" data-act="favour" data-cid="${esc(f.debtor)}" data-kind="${kind}"${off}` +
          ` title="${esc(tip)}">${label}</button>`).join('') + '</div>';
      more += '<p class="dw-how">Called in, it is spent: they owe you nothing after.</p>' + this.noteHtml(fk) + '</section>';
      out.push({
        key: fk, bucket: 'leverage', glyph: 'hand',
        line: `${who} owes you a favour`, meta: 'The price of your silence', st: ['Owed', 'ok'],
        kicker: 'A favour owed to you', title: who,
        passage: [`${who} owes you a favour, the price of your silence.`],
        soul: { cid: f.debtor, name: who, role: 'In your debt' }, more,
      });
    }
    // -- what others hold over him ------------------------------------------------
    for (const d of on.open ?? lv.demands_on_you ?? []) {
      const who = d.from_name || 'Someone';
      const due = d.due_day ? dateText(d.due_day) : '';
      const how = d.via === 'letter'
        ? 'It came by letter. Answer it on its letter or in Before You: your answer rides back, signed, and nothing is paid or told until it reaches them.'
        : 'It was put to you face to face. Answer it in a talk with them: Comply or Refuse stands on the talk’s chips.';
      const more =
        `<section class="mw-sec iw-act">${this.head('quill', 'Your answer', '', 'held')}` +
        `<p class="dw-how">${esc(how)}</p>` +
        (d.can_comply ? '' : `<p class="dw-how">${esc(`You cannot yield to it as it stands: ${d.why_cannot || 'you cannot meet it.'}`)}</p>`) +
        `<p class="dw-how">${esc(`Refused${due ? `, or left unanswered past ${due}` : ''}, they mean to carry what they know to those it would hurt most.`)}</p>` +
        (d.via === 'letter' && d.matter_id && this.links.matters
          ? `<button type="button" class="fo-btn dw-awaitbtn" data-act="matter" data-id="${esc(d.matter_id)}">${ico('scroll')}<span>Answer it in Before You</span>${ico('chevron-right')}</button>`
          : '') +
        '</section>';
      out.push({
        key: `on:${d.id}`, bucket: 'held', glyph: 'pry',
        line: `${who} demands ${strip(d.demand_line)}`, meta: `${d.via === 'letter' ? 'By letter' : 'Face to face'}${due ? ` · answer by ${due}` : ''}`,
        st: ['Awaits you', 'amber'], kicker: 'A demand on you', title: `${who} demands ${strip(d.demand_line)}`,
        passage: [d.terms], soul: { cid: d.from_cid, name: who, role: 'Holds it over you' }, more,
      });
    }
    for (const r of on.settled ?? []) {
      const who = r.from_name || 'Someone';
      const st = DEMAND_STATE[r.status] ?? cap(r.status);
      out.push({
        key: `done:${r.id}`, bucket: 'held', glyph: 'pry',
        line: `${who} demanded ${strip(r.demand_line) || 'a price'}`, meta: r.deed_line ? `For keeping quiet that ${strip(r.deed_line)}` : '',
        st: [st, r.status === 'refused' ? 'bad' : 'dim'], kicker: 'A demand made of you', title: `${who} demanded ${strip(r.demand_line) || 'a price'}`,
        passage: [`${st}.${r.status === 'refused' ? ' They meant to carry what they knew to those it would hurt most.' : ''}`],
        soul: { cid: r.from_cid, name: who, role: 'Held it over you' },
      });
    }
    for (const s of on.silences ?? []) {
      const who = s.by_name || 'Someone';
      out.push({
        key: `swore:${s.silence_deed_id}`, bucket: 'held', glyph: 'voice-whisper',
        line: `You swore silence to ${who}`, meta: s.silence_line ? `On ${strip(s.silence_line)}` : '',
        st: s.broken ? ['Broken', 'bad'] : ['Sworn', 'dim'], kicker: 'A silence you swore', title: `Silence, sworn to ${who}`,
        passage: [`You swore to say nothing${s.silence_line ? ` of ${strip(s.silence_line)}` : ''}. Telling it, writing it or laying it before a court breaks your word, and when they learn of it they may make good their threat.`],
        soul: { cid: s.by, name: who, role: 'Holds your word' },
      });
    }
    for (const v of on.votes ?? []) {
      const who = v.by_name || 'Someone';
      out.push({
        key: `bound:${v.title_id}|${v.motion_key}`, bucket: 'held', glyph: 'council',
        line: `Your voice is bound ${v.side === 'against' ? 'against' : 'for'} ${strip(v.motion_line)}`, meta: `To ${who}`,
        st: ['Bound', 'dim'], kicker: 'Your voice, bound', title: `Bound to ${who}`,
        passage: [`You are bound to vote ${v.side === 'against' ? 'against' : 'for'} ${strip(v.motion_line)} when it is put. It is spent when the motion is counted.`],
        soul: { cid: v.by, name: who, role: 'Holds your voice' },
      });
    }
    for (const f of on.favours ?? []) {
      const who = f.creditor_name || 'Someone';
      out.push({
        key: `owe:${f.creditor}`, bucket: 'held', glyph: 'hand',
        line: `You owe ${who} a favour`, meta: 'The price of their silence', st: ['Owed', 'dim'],
        kicker: 'A favour you owe', title: `A favour owed to ${who}`,
        passage: [`You owe ${who} a favour, the price of their silence. They may call it in.`],
        soul: { cid: f.creditor, name: who, role: 'Your creditor' },
      });
    }
    return out;
  }

  private levRow(it: LevItem): string {
    const on = this.pick?.kind === 'lev' && this.pick.key === it.key;
    if (it.deed) {
      // whom it is over, in the row's tail (two souls of one secret read apart); a price asked keeps its chip
      return deedRowHtml(it.deed, {
        selected: on, cls: 'dw-row iw-row', attrs: `data-act="lev-pick" data-key="${esc(it.key)}"`,
        tail: (it.over ? `<span class="dw-st dw-st-dim">${esc(`Over ${it.over}`)}</span>` : '') +
          (it.st ? `<span class="dw-st dw-st-${it.st[1]}">${esc(it.st[0])}</span>` : ''),
      });
    }
    return (
      `<button type="button" class="lw-row dw-row iw-row${on ? ' on' : ''}" data-act="lev-pick" data-key="${esc(it.key)}">` +
      `<span class="dw-glyph">${ico(it.glyph)}</span>` +
      '<span class="dw-rw">' +
      `<span class="dw-line">${esc(sentence(it.line))}</span>` +
      (it.meta ? `<span class="dw-meta">${esc(it.meta)}</span>` : '') +
      '</span>' +
      (it.st ? `<span class="dw-st dw-st-${it.st[1]}">${esc(it.st[0])}</span>` : '') +
      '</button>'
    );
  }

  /** A Leverage row's right page: the chapter, what it is in plain words,
   *  the soul it concerns, and any further section (prices, how to answer). */
  private levHtml(key: string): string {
    const it = this.levItems().find((x) => x.key === key);
    if (!it) {
      // A favour just called in leaves the book: say what was done with it.
      return `<div class="lw-blank dw-blank">${ico('pry')}<div>That is settled, and no longer in this book.</div>${this.noteHtml(key)}</div>`;
    }
    const html = (
      '<header class="mw-chapter dw-chapter">' +
      `<div class="mw-kick">${ico(it.glyph)}<span>${esc(it.kicker)}</span></div>` +
      `<h2 class="mw-ttl dw-ttl">${esc(cap(it.title))}</h2>` +
      `<div class="mw-div"><i></i>${ico('lozenge')}<i></i></div>` +
      '</header>'
    );
    let body = it.passage.map((p) => `<p class="mw-passage dw-passage dw-short">${esc(p)}</p>`).join('');
    if (it.soul?.cid) {
      body += `<section class="mw-sec">${this.head('known', 'Who')}` +
        `<div class="dw-souls">${this.soul({ id: it.soul.cid, cid: it.soul.cid, name: it.soul.name, known: !!it.soul.name }, it.soul.role)}</div></section>`;
    }
    body += it.more ?? '';
    return html + `<div class="mw-leafbody dw-body fw-scroll">${body}</div>`;
  }

  private knownLine(p: PlotRef): string {
    const n = (p.known_members ?? []).filter((m) => m.known && m.name).map((m) => m.name);
    return n.length ? `Known to be in it: ${n.join(', ')}` : 'You know none of those in it';
  }

  private row(bucket: BucketKey, id: string, kind: string, line: string, meta: string, st: [string, string] | null): string {
    const on = this.pick?.kind === 'plot' && this.pick.bucket === bucket && this.pick.id === id;
    return (
      `<button type="button" class="lw-row dw-row iw-row${on ? ' on' : ''}" data-act="pick" data-bucket="${bucket}" data-id="${esc(id)}">` +
      `<span class="dw-glyph">${ico(glyphOf(kind))}</span>` +
      '<span class="dw-rw">' +
      `<span class="dw-line">${esc(sentence(line))}</span>` +
      (meta ? `<span class="dw-meta">${esc(meta)}</span>` : '') +
      '</span>' +
      (st ? `<span class="dw-st dw-st-${st[1]}">${esc(st[0])}</span>` : '') +
      '</button>'
    );
  }

  private spiesList(): string {
    const sp = this.book?.spies;
    const m = sp?.spymaster ?? null;
    const on = this.pick?.kind === 'spymaster';
    let html = `<section class="dw-sec iw-sec"><div class="lw-h dw-h">${ico('sneak')}<span>Your spymaster</span>${this.info('spies')}</div>`;
    html += m
      ? `<button type="button" class="lw-row dw-row iw-row${on ? ' on' : ''}" data-act="spymaster">` +
        `<span class="dw-glyph">${ico('face')}</span><span class="dw-rw"><span class="dw-line">${esc(nameOf(m, 'Your spymaster'))}</span>` +
        `${m.skill_word ? `<span class="dw-meta">${esc(cap(m.skill_word))} in intrigue</span>` : ''}</span></button>`
      : '<div class="lw-quiet">No spymaster sits on your council.</div>';
    html += '</section>';
    if (this.spiesState === 'wait' && !this.staff && !this.kin) return html + '<div class="lw-wait">Reading the staff’s roll…</div>';
    if (this.spiesState === 'fail') return html + '<div class="lw-quiet dw-fail">The staff’s roll cannot be read just now.</div>';
    const st = this.staff;
    const agents = (st?.agents ?? []).filter((a) => a.state !== 'roster');
    html += `<section class="dw-sec iw-sec"><div class="lw-h dw-h">${ico('known')}<span>Agents abroad</span><span class="lw-count">${agents.length}</span></div>`;
    html += agents.length
      ? agents.map((a) => this.spyRow({ kind: 'agent', id: a.id }, 'sneak', `${a.name}, at ${cleanStyle(a.target_name) || 'their court'}`,
        [a.task_label, agentStanding(a, this.today())].filter(Boolean).join(' · '), agentSeal(a))).join('')
      : '<div class="lw-quiet">You have placed no agent at another court.</div>';
    html += '</section>';
    const infs = st?.informers ?? [];
    html += `<section class="dw-sec iw-sec"><div class="lw-h dw-h">${ico('voice-whisper')}<span>Informers</span><span class="lw-count">${infs.length}</span></div>`;
    html += infs.length
      ? infs.map((i) => this.spyRow({ kind: 'informer', id: i.id }, 'voice-whisper', `${i.name}, at ${cleanStyle(i.target_name) || 'their court'}`,
        `${STATION[i.station] ?? 'A soul of that house'}`, INF_SEAL[i.state] ?? null)).join('')
      : '<div class="lw-quiet">No one carries you word in secret.</div>';
    html += '</section>';
    const ab = this.kin?.abroad ?? [];
    const mine = this.kin?.in_my_court ?? [];
    html += `<section class="dw-sec iw-sec"><div class="lw-h dw-h">${ico('hold-hands')}<span>Your kin abroad</span>${this.info('kin')}<span class="lw-count">${ab.length}</span></div>`;
    html += ab.length
      ? ab.map((k) => this.spyRow({ kind: 'kin', cid: k.cid }, 'letter', `${k.name}, your ${k.relation}`,
        `At ${kinCourt(k)} · ${kinMode(k)}`, k.held ? ['Held', 'bad'] : k.awaiting_continue ? ['Asks your word', 'amber'] : null)).join('')
      : '<div class="lw-quiet">None of your kin lives in another house.</div>';
    html += '</section>';
    if (mine.length) {
      html += `<section class="dw-sec iw-sec"><div class="lw-h dw-h">${ico('house')}<span>Their kin at your court</span><span class="lw-count">${mine.length}</span></div>`;
      html += mine.map((k) => this.spyRow({ kind: 'kin', cid: k.cid }, 'house', k.name, cap(k.relation), k.held ? ['Held', 'bad'] : null)).join('');
      html += '</section>';
    }
    return html;
  }

  private spyRow(p: NonNullable<Pick>, glyph: string, line: string, meta: string, st: [string, string] | null): string {
    const key = pickKeyOf(p);
    const on = pickKeyOf(this.pick) === key;
    const d = p.kind === 'kin' ? `data-cid="${esc(p.cid)}"` : `data-id="${esc((p as { id: string }).id)}"`;
    return (
      `<button type="button" class="lw-row dw-row iw-row${on ? ' on' : ''}" data-act="spy-pick" data-kind="${p.kind}" ${d}>` +
      `<span class="dw-glyph">${ico(glyph)}</span>` +
      `<span class="dw-rw"><span class="dw-line">${esc(line)}</span>${meta ? `<span class="dw-meta">${esc(meta)}</span>` : ''}</span>` +
      (st ? `<span class="dw-st dw-st-${st[1]}">${esc(st[0])}</span>` : '') +
      '</button>'
    );
  }

  // ---- the right page --------------------------------------------------------

  private paintRight(): void {
    if (!this.isOpen()) return;
    let html: string;
    try {
      html = this.rightHtml();
    } catch (err) {
      console.warn('[intrigue] the page could not be drawn:', err);
      html = `<div class="lw-blank dw-blank">${ico('scroll')}<div>This leaf is blotted and cannot be read.</div></div>`;
    }
    const host = this.q('.fw-right');
    const key = this.pickKey();
    const same = host?.dataset.pick === key;
    const page = this.paintPage('right', html, same);
    if (page) page.dataset.pick = key;
  }

  private pickKey(): string {
    const p = this.pick;
    if (!p) return '';
    if (p.kind === 'plot') return `${p.bucket}:${p.id}`;
    return pickKeyOf(p);
  }

  private rightHtml(): string {
    const p = this.pick;
    if (!p) {
      return this.failed ? '' : `<div class="lw-blank dw-blank">${ico('sneak')}<div>Choose a scheme to read how it stands.</div></div>`;
    }
    if (p.kind === 'target') return this.targetHtml(p.cid, p.name);
    if (p.kind === 'spymaster') return this.spymasterHtml();
    if (p.kind === 'agent') return this.agentHtml(p.id);
    if (p.kind === 'informer') return this.informerHtml(p.id);
    if (p.kind === 'kin') return this.kinHtml(p.cid);
    if (p.kind === 'lev') {
      return this.book ? this.levHtml(p.key) : '<div class="lw-wait dw-wait">Opening the book…</div>';
    }
    const b = this.book?.buckets;
    if (!b) return '<div class="lw-wait dw-wait">Opening the book…</div>';
    switch (p.bucket) {
      case 'running': {
        const r = this.running(p.id);
        return r ? this.runningHtml(r) : this.goneHtml(p.id);
      }
      case 'invitations': {
        const i = (b.invitations ?? []).find((x) => x.plot_id === p.id);
        return i ? this.invitationHtml(i) : this.goneHtml(p.id);
      }
      case 'backing': {
        const k = (b.backing ?? []).find((x) => x.id === p.id);
        return k ? this.backingHtml(k) : this.goneHtml(p.id);
      }
      case 'against_you':
      case 'known_elsewhere': {
        const k = (b[p.bucket] ?? []).find((x) => x.id === p.id);
        return k ? this.knownHtml(k, p.bucket === 'against_you') : this.goneHtml(p.id);
      }
      case 'ended': {
        const k = (b.ended ?? []).find((x) => x.id === p.id);
        return k ? this.endedHtml(k) : this.goneHtml(p.id);
      }
      default:
        return this.goneHtml(p.id);
    }
  }

  private goneHtml(id = ''): string {
    return `<div class="lw-blank dw-blank">${ico('scroll')}<div>That scheme is no longer in this book.</div>` +
      (id ? this.noteHtml(`plot:${id}`) + this.noteHtml(`inv:${id}`) : '') + '</div>';
  }

  private chapter(kicker: string, kind: string, title: string, sub: string): string {
    return (
      '<header class="mw-chapter dw-chapter">' +
      `<div class="mw-kick">${ico(glyphOf(kind))}<span>${esc(kicker)}</span></div>` +
      `<h2 class="mw-ttl dw-ttl">${esc(cap(title))}</h2>` +
      `<div class="mw-div"><i></i>${ico('lozenge')}<i></i></div>` +
      (sub ? `<div class="mw-dates dw-when">${esc(sub)}</div>` : '') +
      '</header>'
    );
  }

  /** A soul's line: face, name, a role line; a known name opens the dossier. */
  private soul(n: IntrigueName & { cid?: string }, role: string, you = false): string {
    const cid = n.cid || n.id || '';
    const known = you || (n.known && !!n.name);
    const shown = you ? 'You' : nameOf(n);
    const inner =
      faceSlot(known ? cid : '', known ? shown : '', 'sm', false) +
      '<span class="mw-sn">' +
      `<span class="mw-sname">${esc(cap(shown))}</span>` +
      (role ? `<span class="mw-swhy">${esc(cap(role))}</span>` : '') +
      '</span>';
    if (known && !you && cid && this.links.dossier) {
      return `<button type="button" class="mw-stake dw-soul" data-act="dossier" data-cid="${esc(cid)}" title="Open their dossier">${inner}</button>`;
    }
    return `<div class="mw-stake dw-soul dw-plain${you ? ' dw-you' : ''}">${inner}</div>`;
  }

  private memberRole(p: PlotRef, m: PlotMemberRef): string {
    const job = jobLabel(p.kind, p.aim, m.job);
    if (m.role === 'leader') return 'Leads it';
    if (m.role === 'recruit') return job ? `Has a part: ${job.toLowerCase()}` : 'Has a part in it';
    return 'Backs it';
  }

  private runningHtml(p: PlotRunning): string {
    const tgt = nameOf(p.target);
    let html = this.chapter('Your scheme', p.kind, p.aim_label, `${kindWord(p.kind)}, against ${tgt}`);
    let body = '';
    const rip = p.ripeness?.band || 'days yet';
    body +=
      `<section class="mw-sec">${this.head('scroll', 'How it stands', '', 'standing')}` +
      '<div class="rw-figs iw-figs">' +
      `<div class="rw-fig"><span class="rw-fig-k">Ripeness</span><span class="rw-fig-v">${esc(RIPENESS[rip] ?? cap(rip))}</span></div>` +
      `<div class="rw-fig"><span class="rw-fig-k">Odds</span><span class="rw-fig-v">${esc(ODDS[p.odds_band] ?? cap(p.odds_band))}</span></div>` +
      `<div class="rw-fig"><span class="rw-fig-k">Secrecy</span><span class="rw-fig-v">${esc(SECRECY[p.secrecy_band] ?? cap(p.secrecy_band))}</span></div>` +
      '</div></section>';
    // Who is in it: the lord first, then his recruits and backers.
    const mem = [...(p.members ?? [])].sort((a, b) => (a.role === 'leader' ? -1 : b.role === 'leader' ? 1 : 0));
    body +=
      `<section class="mw-sec">${this.head('known', 'Who is in it', mem.length > 1 ? String(mem.length) : '')}` +
      `<div class="dw-souls">${mem.map((m) => this.soul(m, this.memberRole(p, m), m.role === 'leader')).join('')}</div>` +
      (mem.length <= 1 ? '<div class="lw-quiet">No one yet but you.</div>' : '') +
      '</section>';
    // WHAT IT NEEDS (the player's eye): the tasks, filled or not, and the
    // strike's own gate in plain words - before he ever presses Strike.
    const jobs = JOBS[`${p.kind}/${p.aim}`] ?? [];
    const filled = new Map<string, string>();
    for (const m of mem) {
      if (m.role === 'supporter' || !m.job) continue;
      const who = m.role === 'leader' ? 'You' : nameOf(m, 'one unknown to you');
      filled.set(m.job, filled.has(m.job) ? `${filled.get(m.job)}, ${who}` : who);
    }
    const need = AIM_NEEDS[`${p.kind}/${p.aim}`] ?? '';
    body +=
      `<section class="mw-sec">${this.head('hand', 'What it needs', '', 'schemes')}` +
      (need ? `<p class="dw-how">${esc(need)}</p>` : '') +
      '<div class="rw-figs iw-figs">' +
      jobs.map(([k, lbl]) => {
        const who = filled.get(k);
        return `<div class="rw-fig"><span class="rw-fig-k">${esc(lbl)}</span><span class="rw-fig-v${who ? '' : ' rw-fig-none'}">${esc(who ?? 'No one yet')}</span></div>`;
      }).join('') +
      `<div class="rw-fig"><span class="rw-fig-k">Backers</span><span class="rw-fig-v${mem.some((m) => m.role === 'supporter') ? '' : ' rw-fig-none'}">${esc(
        mem.filter((m) => m.role === 'supporter').map((m) => nameOf(m, 'one unknown to you')).join(', ') || 'None yet')}</span></div>` +
      '</div>' +
      '<p class="dw-how">To strike, you must be within their walls, or have a sworn hand who lives inside them.</p>' +
      '</section>';
    const pend = p.pending_invites ?? [];
    if (pend.length) {
      body +=
        `<section class="mw-sec">${this.head('letter', 'Asked, not yet answered', String(pend.length))}` +
        `<div class="dw-souls">${pend.map((i) => this.soul(i, `${i.role === 'recruit' ? 'Asked to take a part' : 'Asked to back it'} · ${INVITE_STATE[i.state] ?? ''}`)).join('')}</div>` +
        '</section>';
    }
    body +=
      `<section class="mw-sec">${this.head('voice', 'Drawing others in')}` +
      '<p class="dw-how">Those under your roof: speak with them, and put it to them from the Asks drawer, best in a whisper. ' +
      'Those far off: open their dossier, choose Scheme, and write to them.</p></section>';
    // THE STRIKE and the abandon: two steps each; the why-not stands in words.
    const off = this.busy ? ' disabled' : '';
    body +=
      `<section class="mw-sec iw-act">${this.head('swords', 'Strike')}` +
      '<div class="tp-chips iw-chips">' +
      (p.can_strike
        ? `<button type="button" class="tp-chip mw-primary mw-armable" data-act="strike" data-id="${esc(p.id)}"${off} title="It cannot be unsaid">Strike</button>`
        : `<button type="button" class="tp-chip" disabled title="${esc(why(p.strike_why_not, 'It cannot be struck yet.'))}">Strike</button>`) +
      (p.can_abandon
        ? `<button type="button" class="tp-chip mw-armable" data-act="abandon" data-id="${esc(p.id)}"${off} title="Give it up. Those who know of it still know.">Abandon it</button>`
        : '') +
      '</div>' +
      (!p.can_strike ? `<div class="cw-why">${esc(why(p.strike_why_not, 'It cannot be struck yet.'))}</div>` : '') +
      this.noteHtml(`plot:${p.id}`) +
      '</section>';
    return html + `<div class="mw-leafbody dw-body fw-scroll">${body}</div>`;
  }

  private choicesFor(i: PlotInvitation): { id: string; label: string; how: string }[] {
    const leader = nameOf(i.leader, 'them');
    const tgt = nameOf(i.target);
    const out: { id: string; label: string; how: string }[] = [];
    if (i.offered_role === 'recruit') out.push({ id: 'join', label: 'Join', how: 'Take the part you are asked to take.' });
    out.push({ id: 'back', label: 'Back it', how: 'Lend your name, quietly; not your hand.' });
    out.push({ id: 'refuse', label: 'Refuse', how: 'Refuse, and keep silent.' });
    out.push({ id: 'report', label: 'Inform on them', how: `Refuse, and send word of it to ${tgt} or those who would act on it. ${cap(leader)} may learn who told.` });
    return out;
  }

  private invitationHtml(i: PlotInvitation): string {
    const leader = nameOf(i.leader);
    const tgt = nameOf(i.target);
    const job = jobLabel(i.kind, i.aim, i.offered_job);
    let html = this.chapter('An invitation', i.kind, `${leader} sounds you out`, `${kindWord(i.kind)}, against ${tgt}`);
    const ask = i.offered_role === 'recruit'
      ? `${leader} would have you join a scheme against ${tgt} (${i.aim_label.toLowerCase()})${job ? `, taking this part: ${job.toLowerCase()}` : ''}.`
      : `${leader} would have you lend your name, quietly, to a scheme against ${tgt} (${i.aim_label.toLowerCase()}).`;
    const how = i.via === 'letter' ? 'It came to you by letter.' : i.via === 'knock' ? 'It was put to you in person.' : '';
    let body = `<p class="mw-passage dw-passage dw-short">${esc(ask)}</p>`;
    body +=
      `<section class="mw-sec">${this.head('known', 'Those in it you know')}` +
      `<div class="dw-souls">${this.soul({ ...i.leader, cid: i.leader.id }, 'Leads it')}${this.soul({ ...i.target, cid: i.target.id }, 'Their quarry')}</div></section>`;
    const off = this.busy ? ' disabled' : '';
    const ch = this.choicesFor(i);
    body +=
      `<section class="mw-sec iw-act">${this.head('quill', 'Your answer', '', 'invitations')}` +
      (how ? `<p class="dw-how">${esc(how)} ${i.via === 'letter' ? 'Your answer rides back by letter.' : ''}</p>` : '') +
      '<div class="tp-chips iw-chips">' +
      ch.map((c) => `<button type="button" class="tp-chip mw-armable${c.id === 'report' ? ' pmw-warn' : ''}" data-act="answer" data-id="${esc(i.plot_id)}" data-choice="${c.id}"${off} title="${esc(c.how)}">${esc(c.label)}</button>`).join('') +
      '</div>' +
      `<ul class="mw-whynot iw-hows">${ch.map((c) => `<li><b>${esc(c.label)}</b> — ${esc(c.how)}</li>`).join('')}</ul>` +
      this.noteHtml(`inv:${i.plot_id}`) +
      '</section>';
    const doors: string[] = [];
    if (i.letter_id && this.links.letter) doors.push(`<button type="button" class="fo-btn dw-awaitbtn" data-act="letter" data-id="${esc(i.letter_id)}">${ico('letter')}<span>Read the letter again</span>${ico('chevron-right')}</button>`);
    if (i.matter_id && this.links.matters) doors.push(`<button type="button" class="fo-btn dw-awaitbtn" data-act="matter" data-id="${esc(i.matter_id)}">${ico('scroll')}<span>It also waits in Before You</span>${ico('chevron-right')}</button>`);
    body += doors.join('');
    return html + `<div class="mw-leafbody dw-body fw-scroll">${body}</div>`;
  }

  private backingHtml(p: PlotBacking): string {
    const tgt = nameOf(p.target);
    const leader = nameOf(p.leader);
    const job = jobLabel(p.kind, p.aim, p.my_job ?? '');
    let html = this.chapter('A scheme you back', p.kind, p.aim_label, `${kindWord(p.kind)}, against ${tgt}`);
    let body = '';
    const riding = p.membership_state === 'reply_riding';
    const part = p.my_role === 'recruit'
      ? `You took a part in it${job ? `: ${job.toLowerCase()}` : ''}.`
      : 'You lent it your name.';
    body += `<p class="mw-passage dw-passage dw-short">${esc(`${leader} leads it. ${part}`)}</p>`;
    if (riding) {
      body += `<div class="dw-cryout">${ico('travel')}<span>Your answer rides to ${esc(leader)}. You are not counted in it until it is read.</span></div>`;
    }
    const known = [{ ...p.leader, cid: p.leader.id, role: 'leader', job: '' } as PlotMemberRef, ...(p.known_members ?? []).filter((m) => m.cid !== p.leader.id)];
    body +=
      `<section class="mw-sec">${this.head('known', 'Those you know to be in it')}` +
      `<div class="dw-souls">${known.map((m) => this.soul(m, this.memberRole(p, m))).join('')}${this.soul({ id: '', name: '', known: true }, part.replace(/\.$/, ''), true)}</div></section>`;
    const off = this.busy ? ' disabled' : '';
    body +=
      `<section class="mw-sec iw-act">${this.head('back', 'Withdraw', '', 'backing')}` +
      '<p class="dw-how">What you pledged stays on record, known to those who hold it.</p>' +
      '<div class="tp-chips iw-chips">' +
      (p.can_withdraw
        ? `<button type="button" class="tp-chip mw-armable" data-act="withdraw" data-id="${esc(p.id)}"${off}>Withdraw from it</button>`
        : '<button type="button" class="tp-chip" disabled>Withdraw from it</button>') +
      '</div>' + this.noteHtml(`plot:${p.id}`) + '</section>';
    return html + `<div class="mw-leafbody dw-body fw-scroll">${body}</div>`;
  }

  private knownHtml(p: PlotRef, againstYou: boolean): string {
    const tgt = nameOf(p.target, againstYou ? 'you' : 'someone unknown to you');
    let html = this.chapter(againstYou ? 'A scheme against you and yours' : 'A scheme you know of', p.kind, p.aim_label,
      `${kindWord(p.kind)}, against ${tgt}`);
    const mem = p.known_members ?? [];
    let body =
      `<section class="mw-sec">${this.head('known', 'Those you know to be in it', mem.length > 1 ? String(mem.length) : '', againstYou ? 'against' : 'elsewhere')}` +
      (mem.length
        ? `<div class="dw-souls">${mem.map((m) => this.soul(m, this.memberRole(p, m))).join('')}</div>`
        : '<div class="lw-quiet">You know of it, but not who is in it.</div>') +
      '</section>';
    const deed = (p.deed_ids ?? [])[0];
    if (deed && this.links.deeds) {
      body += `<button type="button" class="fo-btn dw-awaitbtn" data-act="deed" data-id="${esc(deed)}">${ico('moot')}<span>${esc(
        againstYou ? 'What you may do about it: open the deed' : 'Read what you know of it in Deeds')}</span>${ico('chevron-right')}</button>`;
    }
    return html + `<div class="mw-leafbody dw-body fw-scroll">${body}</div>`;
  }

  private endedHtml(p: PlotEnded): string {
    const tgt = nameOf(p.target);
    const html = this.chapter('Ended', p.kind, p.aim_label, `${kindWord(p.kind)}, against ${tgt}`);
    const body =
      `<section class="mw-sec">${this.head('scroll', 'How it ended')}` +
      `<div class="dw-law"><span class="dw-st dw-st-dim">${esc(ENDED[p.state] ?? cap(p.state))}</span></div>` +
      (ROLE[p.my_role] ? `<p class="dw-how">${esc(`You: ${ROLE[p.my_role].toLowerCase()}.`)}</p>` : '') +
      this.noteHtml(`plot:${p.id}`) +
      '</section>';
    return html + `<div class="mw-leafbody dw-body fw-scroll">${body}</div>`;
  }

  private spymasterHtml(): string {
    const m = this.book?.spies?.spymaster ?? null;
    if (!m) return `<div class="lw-blank dw-blank">${ico('sneak')}<div>No spymaster sits on your council.</div></div>`;
    const html = this.chapter('Your spymaster', 'undermine', nameOf(m, 'Your spymaster'), m.skill_word ? `${cap(m.skill_word)} in intrigue` : '');
    let body = `<section class="mw-sec">${this.head('face', 'Who serves')}<div class="dw-souls">${this.soul({ ...m, cid: m.id }, 'Spymaster')}</div></section>`;
    if (this.links.council) {
      body += `<button type="button" class="fo-btn dw-awaitbtn" data-act="council">${ico('council')}<span>Set the errands in the Council window</span>${ico('chevron-right')}</button>`;
    }
    return html + `<div class="mw-leafbody dw-body fw-scroll">${body}</div>`;
  }

  // ---- C6: an agent, an informer, a kinsman ------------------------------------

  private agentHtml(id: string): string {
    const a = (this.staff?.agents ?? []).find((x) => x.id === id);
    if (!a) return `<div class="lw-blank dw-blank">${ico('sneak')}<div>The agent is no longer on your staff’s roll.</div>${this.noteHtml(`spy:${id}`)}</div>`;
    const court = cleanStyle(a.target_name) || 'their court';
    const html = this.chapter('An agent abroad', 'undermine', a.name, a.task_label ? `${a.task_label}, at ${court}` : `At ${court}`);
    let body = `<section class="mw-sec">${this.head('face', 'Who serves')}<div class="dw-souls">${this.soul({ id: a.cid, name: a.name, known: true, cid: a.cid }, 'Your agent')}</div></section>`;
    body += `<section class="mw-sec">${this.head('travel', 'How the agent stands', '', 'spies')}<p class="dw-how">${esc(sentence(agentStanding(a, this.today())))}</p>`;
    if (a.odds && (a.state === 'running' || (a.state === 'awaiting_orders' && !a.awaiting_ready))) {
      body += `<div class="rw-figs iw-figs"><div class="rw-fig"><span class="rw-fig-k">The odds</span><span class="rw-fig-v">${esc(cap(a.odds.word))}</span></div></div>`;
    }
    if (a.order_pending) body += `<div class="dw-cryout">${ico('travel')}<span>Your new orders ride to the agent. Until they arrive, all goes on as it was.</span></div>`;
    if (a.state === 'caught') {
      body += `<div class="dw-cryout">${ico('warn')}<span>${esc(`${court} holds the agent, and may make the agent talk: what is known of you, they may come to know. An envoy of yours there may treat for the ransom.`)}</span></div>`;
    } else if (a.state === 'defected') {
      body += `<div class="dw-cryout">${ico('warn')}<span>The agent serves them now. What the errand was to learn, the agent carries to them.</span></div>`;
    }
    body += '</section>';
    // What he has sent home: only what has REACHED the lord.
    body += `<section class="mw-sec">${this.head('letter', 'What has been sent home')}`;
    if (a.awaiting_ready && a.last_result) {
      body += `<p class="dw-how">${esc(`The report has come: ${RESULT[a.last_result] ?? 'the task is done'}. The agent waits at their court for your word.`)}</p>`;
    } else if (a.state === 'running' || a.state === 'awaiting_orders' || a.state === 'travelling') {
      body += '<p class="dw-how">Nothing yet. When the task is done the report comes home by carrier, at the speed of the road, and only then do you know how it went.</p>';
    } else {
      body += '<p class="dw-how">Nothing more is coming from the agent.</p>';
    }
    if (a.target_tid && this.links.rulers) {
      body += `<button type="button" class="fo-btn dw-awaitbtn" data-act="rulers" data-id="${esc(a.target_tid)}">${ico('known')}<span>${esc(`What you know of ${court}`)}</span>${ico('chevron-right')}</button>`;
    }
    body += '</section>';
    const working = a.state === 'running' || a.state === 'awaiting_orders' || a.state === 'travelling';
    if (working) {
      const off = this.busy ? ' disabled' : '';
      body +=
        `<section class="mw-sec iw-act">${this.head('quill', 'Your word to the agent')}` +
        '<div class="tp-chips iw-chips">' +
        (this.links.council ? '<button type="button" class="tp-chip" data-act="council">New orders, at the spymaster’s seat</button>' : '') +
        `<button type="button" class="tp-chip mw-armable" data-act="spy-recall" data-id="${esc(a.id)}"${off}>Call the agent home</button>` +
        '</div><p class="dw-how">Word rides the road to the agent. Until it arrives, the agent stays, and can still be caught.</p>' +
        this.noteHtml(`spy:${a.id}`) + '</section>';
    } else {
      body += this.noteHtml(`spy:${a.id}`);
    }
    return html + `<div class="mw-leafbody dw-body fw-scroll">${body}</div>`;
  }

  private informerHtml(id: string): string {
    const i = (this.staff?.informers ?? []).find((x) => x.id === id);
    if (!i) return `<div class="lw-blank dw-blank">${ico('voice-whisper')}<div>The informer no longer carries you word.</div>${this.noteHtml(`inf:${id}`)}</div>`;
    const court = cleanStyle(i.target_name) || 'their court';
    const html = this.chapter('An informer', 'undermine', i.name, `${STATION[i.station] ?? 'A soul of that house'}, at ${court}`);
    let body = `<section class="mw-sec">${this.head('face', 'Who the informer is')}<div class="dw-souls">${this.soul({ id: i.cid, name: i.name, known: true, cid: i.cid }, STATION[i.station] ?? '')}</div></section>`;
    body += `<section class="mw-sec">${this.head('voice-whisper', 'How the informer stands')}<p class="dw-how">${esc(INF_LINE[i.state] ?? sentence(i.state))}</p>`;
    const live = i.state === 'sounding' || i.state === 'active' || i.state === 'paused';
    if (live) body += `<div class="rw-figs iw-figs"><div class="rw-fig"><span class="rw-fig-k">The price</span><span class="rw-fig-v">${esc(`${fmtLSD(i.stipend_d)} a month`)}</span></div></div>`;
    body += '<p class="dw-how">What is sent rides home by carrier; you know it only when it comes.</p>';
    if (i.target_tid && this.links.rulers) {
      body += `<button type="button" class="fo-btn dw-awaitbtn" data-act="rulers" data-id="${esc(i.target_tid)}">${ico('known')}<span>${esc(`What you know of ${court}`)}</span>${ico('chevron-right')}</button>`;
    }
    body += '</section>';
    if (live) {
      body +=
        `<section class="mw-sec iw-act">${this.head('quill', 'Your word')}<div class="tp-chips iw-chips">` +
        `<button type="button" class="tp-chip mw-armable" data-act="inf-dismiss" data-id="${esc(i.id)}"${this.busy ? ' disabled' : ''}>Let the informer go</button>` +
        '</div><p class="dw-how">The informer is paid no more. What is known of you stays known.</p>' + this.noteHtml(`inf:${i.id}`) + '</section>';
    } else {
      body += this.noteHtml(`inf:${i.id}`);
    }
    return html + `<div class="mw-leafbody dw-body fw-scroll">${body}</div>`;
  }

  private kinHtml(cid: string): string {
    const ab = (this.kin?.abroad ?? []).find((x) => x.cid === cid);
    const k = ab ?? (this.kin?.in_my_court ?? []).find((x) => x.cid === cid);
    if (!k) return `<div class="lw-blank dw-blank">${ico('hold-hands')}<div>They are no longer abroad.</div>${this.noteHtml(`kin:${cid}`)}</div>`;
    if (!ab) {
      // another house's kin under the lord's own roof: his to watch, not to ask
      const html = this.chapter('Their kin at your court', 'undermine', k.name, cap(k.relation));
      let body = `<section class="mw-sec">${this.head('face', 'Who they are')}<div class="dw-souls">${this.soul({ id: k.cid, name: k.name, known: true, cid: k.cid }, cap(k.relation))}</div></section>`;
      body += `<section class="mw-sec">${this.head('lantern', 'Under your roof', '', 'kin')}<p class="dw-how">${esc(
        k.held ? 'You hold them while the war lasts.' : 'They write home to their own house, and may be asked to watch you. Your spymaster’s watch on the court is the guard against it.')}</p></section>`;
      return html + `<div class="mw-leafbody dw-body fw-scroll">${body}</div>`;
    }
    const court = kinCourt(k);
    const html = this.chapter('Your kin abroad', 'undermine', k.name, `Your ${k.relation}, at ${court}`);
    let body = `<section class="mw-sec">${this.head('face', 'Who')}<div class="dw-souls">${this.soul({ id: k.cid, name: k.name, known: true, cid: k.cid }, `Your ${k.relation}`)}</div>` +
      '<div class="rw-figs iw-figs">' +
      `<div class="rw-fig"><span class="rw-fig-k">With words</span><span class="rw-fig-v${k.diplomacy_word ? '' : ' rw-fig-none'}">${esc(k.diplomacy_word ? cap(k.diplomacy_word) : 'Untried, to your knowledge')}</span></div>` +
      `<div class="rw-fig"><span class="rw-fig-k">With secrets</span><span class="rw-fig-v${k.intrigue_word ? '' : ' rw-fig-none'}">${esc(k.intrigue_word ? cap(k.intrigue_word) : 'Untried, to your knowledge')}</span></div>` +
      '</div></section>';
    body += `<section class="mw-sec">${this.head('letter', 'How it stands', '', 'kin')}<p class="dw-how">${esc(sentence(kinStanding(k)))}</p></section>`;
    const off = this.busy ? ' disabled' : '';
    if (k.held) {
      body += `<div class="dw-cryout">${ico('warn')}<span>${esc(`${court} holds them while the war lasts. Nothing can be asked of them until there is peace.`)}</span></div>`;
      return html + `<div class="mw-leafbody dw-body fw-scroll">${body}</div>`;
    }
    const a = this.kinAsk?.cid === k.cid ? this.kinAsk : null;
    body += `<section class="mw-sec iw-act">${this.head('quill', k.awaiting_continue ? 'They ask your word' : 'What you may ask')}`;
    if (k.awaiting_continue) {
      body += `<p class="dw-how">${esc(`${cap(k.task_label || 'Their errand')}: ${RESULT[k.last_outcome] ?? 'done'}. They ask whether to go on.`)}</p>` +
        '<div class="tp-chips iw-chips">' +
        `<button type="button" class="tp-chip mw-primary" data-act="kin-continue" data-cid="${esc(k.cid)}"${off}>Go on with it</button>` +
        `<button type="button" class="tp-chip${a?.answer ? ' active' : ''}" data-act="kin-ask" data-cid="${esc(k.cid)}" data-mode="envoy_task" data-answer="1">Something else…</button>` +
        '</div>';
    } else if (k.pending_task) {
      body += `<p class="dw-how">${esc('Your request rides to them; they answer by their own heart when it comes.')}</p>`;
    } else {
      body += '<div class="tp-chips iw-chips">' +
        `<button type="button" class="tp-chip${a?.mode === 'envoy_task' && !a.answer ? ' active' : ''}" data-act="kin-ask" data-cid="${esc(k.cid)}" data-mode="envoy_task">Ask an envoy’s errand…</button>` +
        `<button type="button" class="tp-chip${a?.mode === 'spy_work' ? ' active' : ''}" data-act="kin-ask" data-cid="${esc(k.cid)}" data-mode="spy_work">Ask them to spy…</button>` +
        '</div>';
    }
    if (a) {
      const tasks = a.mode === 'spy_work' ? this.kin?.spy_tasks ?? [] : (this.kin?.tasks ?? []).filter((t) => KIN_ENVOY_TASKS.has(t.key));
      body += '<div class="iw-grade"><span>What you ask</span></div><div class="tp-chips iw-chips">' +
        tasks.map((t) => `<button type="button" class="tp-chip${t.key === a.task ? ' active' : ''}" data-act="kin-task" data-key="${esc(t.key)}">${esc(t.label)}</button>`).join('') +
        '</div>';
      if (a.mode === 'spy_work') {
        body += `<p class="dw-how pmw-warn">${esc(`It rests on their own heart: one content in their new house may refuse you. If ${court} catches them at it, they may be confined, and the house that keeps them will know whose they were.`)}</p>`;
      } else {
        body += '<p class="dw-how">An errand of words, on their own skill. It carries no danger to them.</p>';
      }
      body += '<div class="tp-chips iw-chips">' +
        `<button type="button" class="tp-chip mw-primary${a.mode === 'spy_work' ? ' mw-armable' : ''}" data-act="kin-send" data-cid="${esc(k.cid)}"${a.task && !this.busy ? '' : ' disabled'}>Send the request</button>` +
        '<button type="button" class="tp-chip mw-cancel" data-act="kin-close">Not now</button></div>';
    }
    body += this.noteHtml(`kin:${k.cid}`) + '</section>';
    return html + `<div class="mw-leafbody dw-body fw-scroll">${body}</div>`;
  }

  private today(): number {
    return this.kin?.day ?? 0;
  }

  private async spyAct(key: string, body: StatecraftActBody, okText: string): Promise<void> {
    const api = this.api;
    if (!api) return;
    await this.act(key, async () => {
      const r = await api.statecraftAct(body);
      return r;
    }, (r) => {
      const lines = (r.lines as string[] | undefined) ?? [];
      return lines.join(' ') || (typeof r.line === 'string' ? r.line : '') || okText;
    });
    await this.loadSpies();
  }

  // ---- the target view (from a dossier) ----------------------------------------

  private targetHtml(cid: string, name: string): string {
    const shown = name || 'them';
    let html =
      '<header class="mw-chapter dw-chapter">' +
      `<div class="mw-kick">${ico('sneak')}<span>Scheme</span></div>` +
      `<div class="iw-thead">${faceSlot(cid, name, 'lg', false)}<h2 class="mw-ttl dw-ttl">${esc(cap(shown))}</h2></div>` +
      `<div class="mw-div"><i></i>${ico('lozenge')}<i></i></div>` +
      '</header>';
    if (this.targetState === 'wait' || this.targetState === 'none') {
      return html + '<div class="lw-wait dw-wait">Weighing what may be done…</div>';
    }
    const v = this.target;
    if (this.targetState === 'fail' || !v) {
      return html + `<div class="lw-quiet">${esc('What you might do against them cannot be weighed just now.')}</div>` + this.noteHtml('target');
    }
    let body = '';
    const off = this.busy ? ' disabled' : '';
    // Already leading one: say which, and offer the way to draw them in.
    if (v.busy_plot_id) {
      const r = this.running(v.busy_plot_id);
      const against = r ? `${r.aim_label.toLowerCase()}, against ${nameOf(r.target)}` : 'your scheme';
      body +=
        `<section class="mw-sec">${this.head('sneak', 'You already lead a scheme')}` +
        `<p class="dw-how">${esc(`You may lead only one at a time: ${against}.`)}</p>` +
        `<button type="button" class="fo-btn dw-awaitbtn" data-act="pick" data-bucket="running" data-id="${esc(v.busy_plot_id)}">${ico('sneak')}<span>Open it</span>${ico('chevron-right')}</button>` +
        '</section>';
    }
    const rec = v.recruiting_for;
    if (rec) body += this.recruitHtml(cid, shown, rec);
    else if (v.busy_plot_id) {
      body += '<div class="lw-quiet">They cannot be drawn into it: they are its quarry, are in it already, have been asked or have refused, or are too young.</div>';
    }
    if (!v.busy_plot_id) {
      // THE SCHEMES HE MAY LAY: by grade, each with its reason when it cannot be.
      const groups: [string, string][] = [
        ['kill', 'To kill them'], ['undermine', 'To undermine them'],
        // C8: offered only when they hold a seat he could move against
        ['depose', 'To unseat them'],
      ];
      body += `<section class="mw-sec">${this.head('scroll', `Lay a scheme against ${shown}`, '', 'start')}`;
      for (const [kind, title] of groups) {
        const opts = v.options.filter((o) => o.kind === kind);
        if (!opts.length) continue;
        // C8: three closed ways to unseat a soul with no seat say nothing;
        // all closed against one who holds a seat say it ONCE.
        if (kind === 'depose' && !opts.some((o) => o.ok)) {
          if (!v.holds_seat) continue;
          body += `<div class="iw-grade">${ico(glyphOf(kind))}<span>${esc(title)}</span></div>` +
            `<div class="iw-opts"><div class="iw-opt"><span class="cw-why">${esc(why(opts[0].reason))}</span></div></div>`;
          continue;
        }
        body += `<div class="iw-grade">${ico(glyphOf(kind))}<span>${esc(title)}</span></div><div class="iw-opts">`;
        for (const o of opts) {
          body += o.ok
            ? `<div class="iw-opt"><button type="button" class="tp-chip mw-armable" data-act="start" data-kind="${esc(o.kind)}" data-aim="${esc(o.aim)}"${off} title="Lay this scheme">${esc(o.label)}</button></div>`
            : `<div class="iw-opt"><button type="button" class="tp-chip" disabled title="${esc(why(o.reason))}">${esc(o.label)}</button><span class="cw-why">${esc(why(o.reason))}</span></div>`;
        }
        body += '</div>';
      }
      if (!v.options.some((o) => o.ok)) body += '<div class="lw-quiet">There is no scheme you can lay against them now.</div>';
      body += this.noteHtml('start') + '</section>';
    }
    if (!body) body = '<div class="lw-quiet">There is nothing you can do against them now.</div>';
    return html + `<div class="mw-leafbody dw-body fw-scroll">${body}</div>`;
  }

  /** DRAW THEM IN BY LETTER: the part, the words, the seal. A soul under
   *  his own roof: the chip stands shut, with the server's reason. */
  private recruitHtml(cid: string, shown: string, rec: NonNullable<IntrigueTargetView['recruiting_for']>): string {
    const tgt = rec.target_name || 'your quarry';
    let html =
      `<section class="mw-sec">${this.head('letter', `Draw ${shown} into your scheme`, '', 'letter')}` +
      `<p class="dw-how">${esc(`Your scheme: ${rec.aim_label.toLowerCase()}, against ${tgt}.`)}</p>`;
    if (!rec.can_invite_by_letter) {
      return html +
        '<div class="tp-chips iw-chips"><button type="button" class="tp-chip" disabled>Write to them</button></div>' +
        '<div class="cw-why">They are under your own roof - sound them out face to face: speak with them, and put it to them from the Asks drawer.</div>' +
        '</section>';
    }
    const c = this.compose;
    if (!c) {
      return html +
        `<div class="tp-chips iw-chips"><button type="button" class="tp-chip" data-act="compose" data-cid="${esc(cid)}">Write to them…</button></div>` +
        this.noteHtml('invite') + '</section>';
    }
    const off = this.busy ? ' disabled' : '';
    html += '<div class="iw-grade"><span>What you ask of them</span></div><div class="tp-chips iw-chips">';
    if (rec.can_seek_support) {
      html += `<button type="button" class="tp-chip${c.role === 'supporter' ? ' active' : ''}" data-act="role" data-role="supporter" data-job="">Their backing</button>`;
    }
    if (rec.can_recruit) {
      for (const j of rec.jobs) {
        const on = c.role === 'recruit' && c.job === j.key;
        html += `<button type="button" class="tp-chip${on ? ' active' : ''}" data-act="role" data-role="recruit" data-job="${esc(j.key)}" title="${esc(j.fit ? 'They seem suited to it' : 'They seem ill-suited to it')}">${esc(j.label)}${j.fit ? '' : ' (ill-suited)'}</button>`;
      }
    }
    html += '</div>';
    html +=
      `<textarea class="lw-pen iw-pen" maxlength="600" rows="5" placeholder="${esc('Your words to them. Say as much, or as little, as you dare.')}" aria-label="Your letter">${esc(c.body)}</textarea>` +
      `<div class="iw-penfoot"><span class="dw-meta">${c.body.length} / 600</span></div>` +
      '<div class="tp-chips iw-chips">' +
      `<button type="button" class="tp-chip mw-primary mw-armable" data-act="send-invite" data-cid="${esc(cid)}"${off}${c.body.trim() ? '' : ' disabled title="Say something in the letter"'}>Seal and send it</button>` +
      '<button type="button" class="tp-chip mw-cancel" data-act="compose-close">Not now</button>' +
      '</div>' + this.noteHtml('invite') + '</section>';
    return html;
  }

  // ---- acts --------------------------------------------------------------------

  private async act(key: string, run: () => Promise<{ ok: boolean; reason?: string }>, okText: (r: Record<string, unknown>) => string): Promise<boolean> {
    if (this.busy) return false;
    this.busy = true;
    this.paintRight();
    let ok = false;
    try {
      const r = await run();
      ok = !!r?.ok;
      this.notes.set(key, ok ? { text: okText(r as Record<string, unknown>), ok: true } : { text: why(r?.reason), ok: false });
    } catch (err) {
      const d = (err as { detail?: unknown }).detail;
      this.notes.set(key, { text: why(typeof d === 'string' ? d : ''), ok: false });
    }
    this.busy = false;
    return ok;
  }

  /** Call in a favour owed (POST /api/intrigue/call_favour): the server's
   *  refusal is said in its own words beside the chips; called in, the row
   *  leaves the book and the page says what was done. */
  private async callFavour(debtor: string, use: {
    plot_id?: string; title_id?: string; motion_key?: string; vote_side?: 'for' | 'against';
    favour_kind?: WarFavourKind; war_id?: string; fort_id?: string; ally_tid?: string;
  }): Promise<void> {
    const api = this.api;
    if (!api) return;
    const key = `fav:${debtor}`;
    const ok = await this.act(key, () => api.intrigueCallFavour({ debtor_cid: debtor, ...use }), (r) => {
      if (typeof r.message === 'string' && r.message.trim()) return r.message.trim();
      if (use.favour_kind) return WAR_FAVOUR_OK[use.favour_kind];
      return r.what === 'plot' ? 'You call it in: they stand in your scheme now.'
        : use.vote_side === 'against' ? 'You call it in: their voice is yours, against it.'
          : 'You call it in: their voice is yours, for it.';
    });
    if (ok) {
      const n = this.notes.get(key);
      if (n) this.pushEvent(`(${n.text})`);
      await this.load();
      return;
    }
    this.paintRight();
  }

  private async strike(id: string): Promise<void> {
    const api = this.api;
    if (!api) return;
    let fight = false;
    await this.act(`plot:${id}`, async () => {
      const r = await api.intrigueStrike(id);
      fight = !!r.ok && (r.outcome === 'blade_ambush' || !!r.fight_id);
      return r;
    }, (r) => {
      // Far off: the word goes; how it went comes back as word (never here).
      if (r.mode === 'remote') return 'Your word goes to your hand within their walls. How it went will reach you as word, when it comes.';
      return ({
        poisoned: 'It is done: the poison is in their cup.',
        armed_night: 'It is set: the blow falls tonight, while they sleep.',
        council_bloc: 'Your agents at their board will turn it.',
        withhold_dues: 'The render will be held back.',
        slander_true: 'The tale is abroad.',
        slander_planted: 'The tale is abroad.',
        blade_ambush: 'Steel is drawn.',
      } as Record<string, string>)[String(r.outcome ?? '')] ?? 'It is done.';
    });
    if (fight) {
      this.close();
      this.links.fight?.();
      return;
    }
    await this.load();
  }

  private async answer(plotId: string, choice: string): Promise<void> {
    const api = this.api;
    if (!api) return;
    const key = `inv:${plotId}`;
    const ok = await this.act(key, () => api.intrigueAnswer(plotId, choice), (r) => {
      if (r.state === 'reply_riding') return choice === 'refuse' ? 'Your refusal rides to them.' : 'Your answer rides to them. You are not counted in until it is read.';
      if (r.state === 'reported') return 'You refuse them, and your word of it goes out.';
      return choice === 'refuse' ? 'You refuse them.' : choice === 'report' ? 'You refuse them, and resolve to tell of it.' : 'It is agreed between you.';
    });
    // The answer moved it (into Backing, or out of the book): the note follows.
    if (ok) {
      const n = this.notes.get(key);
      if (n) this.notes.set(`plot:${plotId}`, n);
      this.notes.delete(key);
    }
    await this.load(ok ? plotId : null);
  }

  private async startPlot(kind: string, aim: string): Promise<void> {
    const api = this.api;
    const p = this.pick;
    if (!api || p?.kind !== 'target') return;
    let newId = '';
    const ok = await this.act('start', async () => {
      const r = await api.intrigueStart(p.cid, kind, aim);
      newId = r.plot_id ?? '';
      return r;
    }, () => 'It is begun.');
    if (ok && newId) {
      this.notes.set(`plot:${newId}`, { text: `It is begun. It is known to you alone, for now.`, ok: true });
      await this.load(newId);
      return;
    }
    this.paintRight();
  }

  private async sendInvite(cid: string): Promise<void> {
    const api = this.api;
    const v = this.target;
    const c = this.compose;
    const rec = v?.recruiting_for;
    if (!api || !c || !rec) return;
    const ok = await this.act('invite', () => api.intrigueInviteLetter({
      plot_id: rec.plot_id, target_id: cid, role: c.role, job: c.role === 'recruit' ? c.job : '', body: c.body.trim(),
    }), () => 'Sealed and sent. It rides to them.');
    if (ok) {
      this.compose = null;
      await this.loadTarget(cid);
      void this.load();
      return;
    }
    this.paintRight();
  }

  protected onAct(el: HTMLElement, d: DOMStringMap): void {
    switch (d.act) {
      case 'leaf':
        this.leaf = d.leaf === 'spies' ? 'spies' : 'plots';
        this.paintLeft();
        if (this.leaf === 'spies') void this.loadSpies();
        break;
      // ---- C6: the Spies leaf ----
      case 'spy-pick': {
        const k = d.kind;
        this.pick = k === 'kin' ? { kind: 'kin', cid: d.cid ?? '' } : k === 'informer' ? { kind: 'informer', id: d.id ?? '' } : { kind: 'agent', id: d.id ?? '' };
        this.kinAsk = null;
        this.paintLeft();
        this.paintRight();
        break;
      }
      case 'rulers':
        if (d.id) this.links.rulers?.(d.id);
        break;
      case 'spy-recall':
        if (!d.id) break;
        void openAnswerByLetter({ source: 'spy_stand_down', ref_id: d.id, choice: 'stand_down' },
          () => this.spyAct(`spy:${d.id}`, { action: 'stand_down_spy', agent_id: d.id ?? '' }, 'Word to come home rides to the agent; until it arrives, the agent stays.'),
          () => { void this.loadSpies(); },
          { base: this.api?.base, line: 'Standing down your agent', label: 'Call the agent home',
            onError: (why) => { this.notes.set(`spy:${d.id}`, { text: sentence(why), ok: false }); this.paintRight(); } });
        break;
      case 'inf-dismiss':
        if (!this.armed(el, 'Again to let the informer go')) break;
        void this.spyAct(`inf:${d.id}`, { action: 'dismiss_informer', informer_id: d.id ?? '' }, 'You pay the informer no more.');
        break;
      case 'kin-ask':
        this.kinAsk = { cid: d.cid ?? '', mode: d.mode === 'spy_work' ? 'spy_work' : 'envoy_task', task: '', answer: d.answer === '1' };
        this.notes.delete(`kin:${d.cid}`);
        this.paintRight();
        break;
      case 'kin-task':
        if (this.kinAsk) this.kinAsk.task = d.key ?? '';
        this.paintRight();
        break;
      case 'kin-close':
        this.kinAsk = null;
        this.paintRight();
        break;
      case 'kin-send': {
        const a = this.kinAsk;
        if (!a || a.cid !== d.cid || !a.task) break;
        const body = a.answer
          ? { action: 'continue_kin_task', kin_cid: a.cid, continue_task: false, task: a.task }
          : { action: 'ask_kin_abroad', kin_cid: a.cid, mode: a.mode, task: a.task };
        void openAnswerByLetter({ source: a.answer ? 'kin_continue' : 'kin_ask', ref_id: a.cid, choice: a.task, target_cid: a.cid,
            args: a.answer ? { continue_task: false, task: a.task } : { mode: a.mode, task: a.task } },
          () => this.spyAct(`kin:${a.cid}`, body, 'Your request rides to them.').then(() => { if (this.notes.get(`kin:${a.cid}`)?.ok) this.kinAsk = null; this.paintRight(); }),
          () => { this.kinAsk = null; void this.loadSpies(); },
          { base: this.api?.base, label: a.task.replace(/_/g, ' '),
            onError: (why) => { this.notes.set(`kin:${a.cid}`, { text: sentence(why), ok: false }); this.paintRight(); } });
        break;
      }
      case 'kin-continue':
        if (!d.cid) break;
        void openAnswerByLetter({ source: 'kin_continue', ref_id: d.cid, choice: 'continue', target_cid: d.cid, args: { continue_task: true } },
          () => this.spyAct(`kin:${d.cid}`, { action: 'continue_kin_task', kin_cid: d.cid ?? '', continue_task: true }, 'Your answer rides to them.'),
          () => { void this.loadSpies(); },
          { base: this.api?.base, label: 'Go on with it',
            onError: (why) => { this.notes.set(`kin:${d.cid}`, { text: sentence(why), ok: false }); this.paintRight(); } });
        break;
      case 'fold': {
        const k = d.key ?? '';
        if (this.folded.has(k)) this.folded.delete(k);
        else this.folded.add(k);
        this.paintLeft();
        break;
      }
      case 'pick': {
        const bucket = (d.bucket ?? 'running') as BucketKey;
        if (!d.id) break;
        this.pick = { kind: 'plot', bucket, id: d.id };
        this.compose = null;
        this.paintLeft();
        this.paintRight();
        break;
      }
      case 'spymaster':
        this.pick = { kind: 'spymaster' };
        this.paintLeft();
        this.paintRight();
        break;
      // ---- C7: the Leverage buckets ----
      case 'lev-pick':
        if (!d.key) break;
        this.pick = { kind: 'lev', key: d.key };
        this.compose = null;
        this.paintLeft();
        this.paintRight();
        break;
      case 'write':
        if (d.cid) this.links.write?.(d.cid);
        break;
      case 'dossier':
        if (d.cid) this.links.dossier?.(d.cid);
        break;
      case 'matter':
        if (d.id) this.links.matters?.(d.id);
        break;
      case 'letter':
        if (d.id) this.links.letter?.(d.id);
        break;
      case 'deed':
        if (d.id) this.links.deeds?.(d.id);
        break;
      case 'council':
        this.links.council?.();
        break;
      case 'strike':
        if (!this.armed(el, 'Again: strike')) break;
        void this.strike(d.id ?? '');
        break;
      case 'abandon':
        if (!this.armed(el, 'Again to give it up')) break;
        void this.act(`plot:${d.id}`, () => this.api!.intrigueAbandon(d.id ?? ''), () => 'You give it up.').then(() => this.load());
        break;
      case 'withdraw':
        if (!this.armed(el, 'Again to withdraw')) break;
        void this.act(`plot:${d.id}`, () => this.api!.intrigueWithdraw(d.id ?? ''), (r) =>
          r.channel === 'letter' ? 'Your withdrawal rides to them by letter. It holds when it is read.'
            : r.channel === 'pending' ? 'Your answer had not yet reached them: you are not counted in.'
              : 'You are out of it.').then(() => this.load());
        break;
      case 'answer':
        if (!d.id || !d.choice) break;
        void openAnswerByLetter({ source: 'intrigue', ref_id: d.id, choice: d.choice },
          () => this.answer(d.id!, d.choice!), () => { void this.load(d.id || null); },
          { base: this.api?.base, line: 'The scheme they sound you out on', label: el.textContent?.trim() || d.choice,
            onError: (why) => { this.notes.set(`inv:${d.id}`, { text: sentence(why), ok: false }); this.paintRight(); } });
        break;
      case 'start':
        if (!this.armed(el, 'Again to begin it')) break;
        void this.startPlot(d.kind ?? '', d.aim ?? '');
        break;
      case 'favour': {
        if (!d.cid || !this.armed(el, 'Again to call it in')) break;
        const fk = d.kind === 'refuse_muster' || d.kind === 'sit_out_alliance' || d.kind === 'open_gate' ? d.kind : undefined;
        void this.callFavour(d.cid, {
          plot_id: d.plot, title_id: d.title, motion_key: d.motion,
          vote_side: d.side === 'against' ? 'against' : d.side === 'for' ? 'for' : undefined,
          favour_kind: fk, war_id: d.war, fort_id: d.fort, ally_tid: d.ally,
        });
        break;
      }
      case 'compose': {
        const rec = this.target?.recruiting_for;
        const first = rec?.can_seek_support ? { role: 'supporter' as const, job: '' }
          : { role: 'recruit' as const, job: rec?.jobs.find((j) => j.fit)?.key ?? rec?.jobs[0]?.key ?? 'hand' };
        this.compose = { ...first, body: '' };
        this.notes.delete('invite');
        this.paintRight();
        this.q<HTMLTextAreaElement>('.iw-pen')?.focus({ preventScroll: true });
        break;
      }
      case 'compose-close':
        this.compose = null;
        this.paintRight();
        break;
      case 'role':
        if (!this.compose) break;
        this.compose.role = d.role === 'recruit' ? 'recruit' : 'supporter';
        this.compose.job = this.compose.role === 'recruit' ? d.job ?? 'hand' : '';
        this.paintRight();
        break;
      case 'send-invite':
        if (!this.armed(el, 'Again to seal it')) break;
        void this.sendInvite(d.cid ?? '');
        break;
      default:
        void el;
    }
  }

  protected override onInput(e: Event): void {
    const t = e.target as HTMLTextAreaElement | null;
    if (!t?.classList.contains('iw-pen') || !this.compose) return;
    this.compose.body = (t.value ?? '').slice(0, 600);
    const n = this.q('.iw-penfoot .dw-meta');
    if (n) n.textContent = `${this.compose.body.length} / 600`;
    const send = this.q<HTMLButtonElement>('[data-act="send-invite"]');
    if (send && !this.busy) {
      send.disabled = !this.compose.body.trim();
      send.title = this.compose.body.trim() ? '' : 'Say something in the letter';
    }
  }
}
