// ---------------------------------------------------------------------------
// THE INTRIGUE BOOK's wire (Epic C phase C5) - backend/intrigue_api.py over
// db/plot_schemes.py, plus the C5 blocks other payloads carry (the parley's
// chip menu, a read letter, the ruler sheet, the dossier). Names are fogged:
// `known: false` with name '' when the lord does not know them. Bands are
// WORDS, never numbers.
// ---------------------------------------------------------------------------

export interface IntrigueName {
  id: string;
  name: string;
  known: boolean;
}

export interface IntrigueResult {
  ok: boolean;
  reason?: string;
}

export interface PlotMemberRef extends IntrigueName {
  cid: string;
  role: 'leader' | 'recruit' | 'supporter' | string;
  job: string;
}

/** Any plot, as the book refers to it (plot_schemes._plot_ref). */
export interface PlotRef {
  id: string;
  kind: 'kill' | 'undermine' | string;
  aim: string;
  aim_label: string;
  /** brewing | ripe | struck | succeeded | failed | exposed | abandoned ... */
  state: string;
  target: IntrigueName;
  court: { id: string; name?: string };
  known_members?: PlotMemberRef[];
  deed_ids?: string[];
}

export interface PlotRunning extends PlotRef {
  /** faint | doubtful | even | promising | strong */
  odds_band: string;
  /** tight | guarded | fraying | leaky */
  secrecy_band: string;
  /** band: days yet | soon | ready */
  ripeness: { ripe: boolean; band: string };
  members: PlotMemberRef[];
  pending_invites: (IntrigueName & { cid: string; role: string; via: string; state: string })[];
  can_strike: boolean;
  strike_why_not: string;
  can_abandon: boolean;
}

export interface PlotBacking extends PlotRef {
  my_role: string;
  my_job?: string;
  /** member | reply_riding (his answer is on the road) */
  membership_state: string;
  leader: IntrigueName;
  can_withdraw: boolean;
}

export interface PlotInvitation {
  plot_id: string;
  matter_id: string;
  kind: string;
  aim: string;
  aim_label: string;
  leader: IntrigueName;
  target: IntrigueName;
  offered_role: 'recruit' | 'supporter' | string;
  offered_job: string;
  /** letter | knock */
  via: string;
  letter_id: string;
}

export interface PlotEnded extends PlotRef {
  my_role: string;
}

export interface IntrigueBook {
  ok: boolean;
  reason?: string;
  buckets: {
    running?: PlotRunning[];
    backing?: PlotBacking[];
    against_you?: PlotRef[];
    known_elsewhere?: PlotRef[];
    invitations?: PlotInvitation[];
    ended?: PlotEnded[];
    /** C7: what he holds over others, and what has reached him. */
    leverage?: LeverageBucket;
  };
  spies: {
    spymaster: (IntrigueName & { skill_word?: string }) | null;
    /** C6 fills these. */
    agents?: unknown[];
    informers?: unknown[];
  } | null;
}

/** One task a scheme needs (plot_schemes.JOBS_FOR_AIM); `fit` says whether
 *  this soul is suited to it. */
export interface PlotJob {
  key: string;
  label: string;
  fit: boolean;
}

/** What the lord's active plot lets him put to one soul. */
export interface PlotAsk {
  plot_id: string;
  kind: string;
  aim: string;
  aim_label: string;
  target_id: string;
  target_name: string;
  can_recruit: boolean;
  can_seek_support: boolean;
  jobs: PlotJob[];
}

export interface IntrigueTargetView {
  ok: boolean;
  reason?: string;
  target_id: string;
  can_start: boolean;
  busy_plot_id: string | null;
  options: { kind: string; aim: string; label: string; ok: boolean; reason: string }[];
  recruiting_for: (PlotAsk & { can_invite_by_letter: boolean }) | null;
  active_plots?: unknown[];
  /** C8: the soul holds a seat (the depose group is worth showing closed). */
  holds_seat?: boolean;
}

export interface IntrigueStrikeResult extends IntrigueResult {
  mode?: 'keep' | 'remote' | string;
  outcome?: string;
  /** a blade ambush: the fight is on */
  fight_id?: string;
  interactive?: boolean;
  ended?: boolean;
  hand_cid?: string;
  word?: boolean;
}

/** A read plot invitation's card (plot_schemes.letter_invite_cards). */
export interface PlotInviteCard {
  plot_id: string;
  leader: IntrigueName;
  target: IntrigueName;
  kind: string;
  aim: string;
  aim_label: string;
  offered_role: string;
  offered_job: string;
  offered_job_label: string;
  /** awaiting | reply_riding */
  state: string;
  choices: { id: string; label: string; enabled: boolean; why_not: string }[];
}

// ---------------------------------------------------------------------------
// C7: BLACKMAIL - db/blackmail.py's views, as the parley, the letters, the
// docket and the Intrigue Book's Leverage bucket carry them. Amounts are
// pence; every line is already worded for the lord (viewer_namer).
// ---------------------------------------------------------------------------

/** What may be demanded for one secret (blackmail.demand_options). */
export interface BlackmailOptions {
  /** tiers: [half, the ask, heavy] in pence */
  coin: { enabled: boolean; recommended: number; tiers: number[]; target_can_pay: boolean };
  silence: { enabled: boolean; deeds: { deed_id: string; sentence: string }[] };
  vote: { enabled: boolean; motions: { title_id: string; motion_key: string; line: string; sides: string[] }[] };
  favour: {
    enabled: boolean;
    options: { subtype: 'join_plot' | 'owed_favour' | string; plot_id: string; aim: string; kind: string; label: string }[];
    owed_by_target: boolean;
  };
}

/** A secret the lord holds that may be pressed (blackmail.blackmailable_deeds). */
export interface BlackmailDeed {
  deed_id: string;
  kind: string;
  crime_key: string;
  target_cid: string;
  target_name: string;
  /** the deed as the lord would name it */
  sentence: string;
  via: string;
  belief: string;
  severity: number;
  /** times he has pressed this soul on it before */
  extort_count: number;
  /** a demand of his on them still unanswered ('' when none) */
  active_demand_id: string;
  /** absent while a demand on it is unanswered */
  options?: BlackmailOptions;
}

/** A demand that has reached its target (blackmail._view). */
export interface BlackmailDemandView {
  id: string;
  matter_id: string;
  from_cid: string;
  from_name: string;
  to_cid: string;
  demand_kind: 'coin' | 'silence' | 'vote' | 'favour' | string;
  amount: number;
  deed_line: string;
  /** the price, addressed to the one pressed ('25 pence', 'your voice for ...') */
  demand_line: string;
  extort_n: number;
  status: string;
  /** in_person | letter */
  via: string;
  due_day: number;
  can_comply: boolean;
  why_cannot: string;
  /** the whole demand in third-person terms, refusal's consequence included */
  terms: string;
}

/** GET /api/parley/leverage */
export interface ParleyLeverage {
  targets: { target_cid: string; target_name: string; deeds: BlackmailDeed[] }[];
  demands_on_you: BlackmailDemandView[];
}

/** A blackmail letter's card (blackmail.letter_view), on a read letter. */
export interface LetterBlackmailView {
  /** demand: one made of him · demand_sent: his own · reply: the answer to his */
  kind: 'demand' | 'demand_sent' | 'reply' | string;
  bm_id: string;
  matter_id?: string;
  status?: string;
  terms: string;
  can_comply?: boolean;
  why_cannot?: string;
  due_day?: number;
  choice?: string;
}

/** A raw ledger demand (the lord's own, or one settled on him). */
export interface BlackmailRecord {
  id: string;
  from_cid: string;
  to_cid: string;
  deed_id: string;
  demand_kind: string;
  amount: number;
  motion_line?: string;
  vote_side?: string;
  plot_id?: string;
  via: string;
  status: string;
  reply_choice?: string;
  due_day: number;
  created_min: number;
  to_name?: string;
  from_name?: string;
  /** worded for the lord (the Leverage bucket) */
  demand_line?: string;
  deed_line?: string;
}

export interface BlackmailVote {
  bm_id: string; by: string; voter: string; title_id: string; motion_key: string;
  motion_line: string; side: string; deed_id: string; day: number;
  voter_name?: string; by_name?: string;
}
export interface BlackmailSilence {
  bm_id: string; by: string; silenced: string; silence_deed_id: string; held_deed_id: string;
  day: number; broken: boolean; silenced_name?: string; by_name?: string;
  /** the matter kept silent on, worded for the lord */
  silence_line?: string;
}
export interface BlackmailFavour {
  bm_id: string; debtor: string; creditor: string; deed_id: string; day: number;
  debtor_name?: string; creditor_name?: string;
  /** C7 UI: what a favour owed to the lord could be called in for now
   *  (blackmail._favour_uses): his live plots the debtor could join, and the
   *  motions before his council with the debtor seated at it. */
  plots?: { plot_id: string; aim_label: string; target_name: string }[];
  motions?: { title_id: string; motion_key: string; line: string; sides?: string[] }[];
}

/** blackmail.player_leverage_view: what the lord HOLDS. */
export interface LeverageYouHold {
  secrets?: BlackmailDeed[];
  demands?: BlackmailRecord[];
  votes?: BlackmailVote[];
  silences?: BlackmailSilence[];
  favours?: BlackmailFavour[];
}

/** blackmail.demands_on_player_view: what has REACHED the lord. */
export interface LeverageHeldOnYou {
  open?: BlackmailDemandView[];
  settled?: BlackmailRecord[];
  silences?: BlackmailSilence[];
  votes?: BlackmailVote[];
  favours?: BlackmailFavour[];
}

export interface LeverageBucket {
  secrets_held?: BlackmailDeed[];
  demands_on_you?: BlackmailDemandView[];
  you_hold?: LeverageYouHold;
  held_on_you?: LeverageHeldOnYou;
}

/** The POST body of a demand by letter (and the parley chip's fields). */
export interface BlackmailSpec {
  deed_id: string;
  demand: 'coin' | 'silence' | 'vote' | 'favour';
  amount?: number;
  silence_deed_id?: string;
  title_id?: string;
  motion_key?: string;
  vote_side?: string;
  plot_id?: string;
}

/** One price the lord may name for a secret, worded for a chip. */
export interface BlackmailPrice {
  key: string;
  group: string;
  label: string;
  /** the price, short, for the armed chip ('2s 1d', 'their silence') */
  short: string;
  spec: BlackmailSpec;
}

const sideWord = (s: string): string => (s === 'against' ? 'against' : 'for');
const unstop = (s: string): string => s.replace(/[.]+$/, '');

/** Every price demand_options allows for one secret, worded plainly and
 *  grouped (coin / silence / council / favour) - the parley picker and the
 *  letter composer read the same list. */
export function blackmailPrices(deed: BlackmailDeed, fmt: (pence: number) => string): BlackmailPrice[] {
  const o = deed.options;
  if (!o) return [];
  const out: BlackmailPrice[] = [];
  const base = { deed_id: deed.deed_id };
  if (o.coin?.enabled) {
    const [half, ask, heavy] = o.coin.tiers ?? [];
    const group = o.coin.target_can_pay ? 'Coin' : 'Coin (their purse looks thin for it)';
    const tiers: [string, number | undefined][] = [['A light sum', half], ['A fair price', ask], ['A heavy sum', heavy]];
    const seen = new Set<number>();
    for (const [w, n] of tiers) {
      if (!n || n <= 0 || seen.has(n)) continue;
      seen.add(n);
      out.push({ key: `coin:${n}`, group, label: `${w}: ${fmt(n)}`, short: fmt(n),
        spec: { ...base, demand: 'coin', amount: n } });
    }
  }
  if (o.silence?.enabled) {
    for (const d of o.silence.deeds ?? []) {
      out.push({ key: `silence:${d.deed_id}`, group: 'Their silence',
        label: `That they say nothing of ${unstop(d.sentence).replace(/^(You|Your) /, (w) => w.toLowerCase())}`, short: 'their silence',
        spec: { ...base, demand: 'silence', silence_deed_id: d.deed_id } });
    }
  }
  if (o.vote?.enabled) {
    for (const m of o.vote.motions ?? []) {
      for (const s of (m.sides?.length ? m.sides : ['for', 'against'])) {
        out.push({ key: `vote:${m.title_id}:${m.motion_key}:${s}`, group: 'Their voice in your council',
          label: `Their voice ${sideWord(s)} ${unstop(m.line)}`, short: `their voice ${sideWord(s)} it`,
          spec: { ...base, demand: 'vote', title_id: m.title_id, motion_key: m.motion_key, vote_side: sideWord(s) } });
      }
    }
  }
  if (o.favour?.enabled) {
    for (const f of o.favour.options ?? []) {
      const plot = f.subtype === 'join_plot' && !!f.plot_id;
      out.push({ key: `favour:${f.plot_id || 'owed'}`, group: 'A favour',
        label: plot ? 'That they back your scheme' : 'A favour, to be named when you need it',
        short: plot ? 'their backing for your scheme' : 'a favour owed',
        spec: { ...base, demand: 'favour', ...(plot ? { plot_id: f.plot_id } : {}) } });
    }
  }
  return out;
}

/** The comply chip's words for a demand on the lord, by its kind. */
export function complyLabel(d: { demand_kind: string; amount: number; demand_line: string }, fmt: (pence: number) => string): string {
  switch (d.demand_kind) {
    case 'coin': return `Pay ${fmt(d.amount)}`;
    case 'silence': return 'Swear your silence';
    case 'vote': return 'Give them your voice';
    case 'favour': return /plot/.test(d.demand_line) ? 'Join their scheme' : 'Owe them the favour';
    default: return 'Yield to it';
  }
}

/** A demand's state, in words. */
export const DEMAND_STATE: Record<string, string> = {
  approaching: 'They have yet to put it to you',
  in_flight: 'The letter is on the road',
  open: 'Awaits an answer',
  reply_in_flight: 'The answer is on the road',
  complied: 'Yielded to',
  refused: 'Refused',
  lapsed: 'Lapsed',
};
