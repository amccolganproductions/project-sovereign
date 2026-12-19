import type { CaseFileItem, TurnTestimony } from '../net/BackendAPI';

/**
 * THE RECORD LINES OF A CASE (cases C5c / C5e-1): what a soul CLAIMED on a
 * matter, and what an officer FOUND on it, worded by the box from the
 * structured claim - a line of the record, never a voice, and never whether
 * it is true. Fixed wording says they/them: no pronoun is guessed. '' for a
 * claim the box does not know. Shared by the parley's transcript (one dim §
 * line per testimony) and the case file in the Matters window.
 */

type Refs = TurnTestimony['refs_named'];

const end = (s: string): string => (/[.!?…"'”’]$/.test(s) ? s : `${s}.`);
const refOf = (r: Refs | undefined) => (k: keyof Refs): string => ((r ?? {})[k] ?? '').trim();

/** What the soul claimed (the turn's `testimony`, or a testified deed). */
export function testimonyLine(t: Pick<TurnTestimony, 'by_name' | 'kind' | 'refs_named'>): string {
  const by = (t.by_name ?? '').trim() || 'The witness';
  const ref = refOf(t.refs_named);
  const kind = t.kind ?? '';
  if (kind.startsWith('cover')) {
    const story = ref('story');
    return story ? `${by} tells it so: ${end(story)}` : `${by} gives their own account of it.`;
  }
  switch (kind) {
    case 'at': {
      const place = ref('place');
      return place ? `${by} says they were at ${place} at that hour.` : `${by} says where they were at that hour.`;
    }
    case 'elsewhere': return `${by} says they were not there.`;
    case 'with': {
      const who = ref('who');
      return who ? `${by} names ${who} as with them.` : `${by} says someone was with them.`;
    }
    case 'saw': {
      const doer = ref('doer');
      return doer ? `${by} says they saw ${doer} at it.` : `${by} says they saw someone at it.`;
    }
    case 'saw_unknown': {
      const desc = ref('descriptor');
      return desc ? `${by} says they saw someone at it: ${end(desc)}` : `${by} says they saw someone at it.`;
    }
    case 'told': {
      const src = ref('source');
      return src ? `${by} says they had it from ${src}.` : `${by} says they had it from another.`;
    }
    case 'keys': {
      const who = ref('who');
      return who ? `${by} names the keyholders: ${end(who)}` : `${by} speaks of who holds the keys.`;
    }
    case 'record': {
      const rec = ref('record');
      return rec ? `${by} cites the roll: ${end(rec)}` : `${by} cites the roll.`;
    }
    case 'dont_know': return `${by} says they do not know.`;
    case 'deny': return `${by} denies any part in it.`;
    case 'refuse': return `${by} will not answer.`;
    case 'confess': return `${by} owns that they did it.`;
    default: return '';
  }
}

/** What an officer's inquiry found (the case's `detail.found`, cases_api
 *  `_finding_named`: present/keys name `who`; witness/unmask/suspect name
 *  the `doer`; witness, witness_unknown, silent and unmask name the witness
 *  as `source`; a record's `record` is the roll's mode). "<officer> found"
 *  is the source; what he found is his report, not the truth. */
export function findingLine(byName: string, kind: string, refs: Refs | undefined): string {
  const off = (byName ?? '').trim() || 'Your officer';
  const ref = refOf(refs);
  const wit = ref('source');
  const doer = ref('doer');
  switch (kind) {
    case 'present': {
      const who = ref('who');
      return who ? `${off} found who was about the place at that hour: ${end(who)}` : `${off} found no one about the place at that hour.`;
    }
    case 'keys': {
      const who = ref('who');
      return who ? `${off} found who holds the keys: ${end(who)}` : `${off} could not learn who holds the keys.`;
    }
    case 'record': {
      const rec = ref('record');
      if (rec === 'short_render') return `${off} found that the roll does not agree with what was paid in.`;
      if (rec === 'booked_as') return `${off} found a doubtful entry in the roll.`;
      return rec ? `${off} found in the roll: ${end(rec)}` : `${off} found something amiss in the roll.`;
    }
    case 'witness':
      return `${off} found a witness${wit ? `, ${wit},` : ''} who says they saw ${doer || 'someone'} at it.`;
    case 'witness_unknown': {
      const desc = ref('descriptor');
      return `${off} found a witness${wit ? `, ${wit},` : ''} who saw someone at it` + (desc ? `: ${end(desc)}` : '.');
    }
    case 'silent': return `${off} found that ${wit || 'one who may know'} will not speak of it.`;
    case 'unmask':
      return doer
        ? `${off} found out who it was${wit ? `, from ${wit}` : ''}: ${end(doer)}`
        : `${off} found out who it was.`;
    case 'suspect': return doer ? `${off} found cause to suspect ${end(doer)}` : `${off} found no one to suspect.`;
    // a TALE looked into (cases C5g-2b): nothing bears it out; the tellers followed back
    case 'no_trail': return `${off} found nothing to bear it out: no one saw it done, and nothing shows it.`;
    case 'origin': {
      const who = ref('who');
      return who ? `${off} followed the tale back, teller by teller, to ${end(who)}` : `${off} followed the tale back to where it began.`;
    }
    case 'origin_lost': {
      const who = ref('who');
      return who ? `${off} followed the tale back as far as ${who}, and there lost the trail of tellers.`
        : `${off} followed the tale back part of the way, and there lost the trail of tellers.`;
    }
    // a search of a chamber (cases C6b; refs who / item / coin / gist); `off` is "You" when the
    // lord found it himself
    case 'item': case 'box': case 'letter': {
      const who = ref('who') || 'someone';
      if (kind === 'item') {
        // a thing hidden where no one keeps his things (cases C7a) is found, not owned
        return ref('who') ? `${off} found ${ref('item') || 'a thing'} among ${who}'s things.`
          : `${off} found ${ref('item') || 'a thing'} put away where no one keeps his things.`;
      }
      if (kind === 'box') return `${off} opened ${who}'s strongbox: ${ref('coin') || 'nothing'}.`;
      const gist = ref('gist');
      return `${off} found a letter among ${who}'s things${gist ? `: ${gist}` : '.'}`;
    }
    // the spymaster's watch and read letters (cases C6b): refs watched / places / with / n
    case 'watch': {
      const places = ref('places');
      const who = ref('with');
      const watched = ref('watched') || 'them';
      return `${off} watched ${watched}: about ${places || 'the keep'}`
        + (who ? `, and in company with ${who}.` : `, and met no one worth the telling.`);
    }
    case 'letters': {
      const w = ref('watched');
      return `${off} read ${ref('n') || 'some'} of ${w ? `${w}'s` : 'their'} letters before they went on.`;
    }
    case 'witchcraft': {
      const who = ref('who');
      const item = ref('item') || 'witching goods';
      return who ? `${off} found ${item} in the keeping of ${end(who)}` : `${off} found ${end(item)}`;
    }
    case 'hidden_tally': {
      const who = ref('who');
      const item = ref('item') || 'a private tally';
      return who ? `${off} found ${item} in the keeping of ${end(who)}` : `${off} found ${end(item)}`;
    }
    case 'laundry': {
      const who = ref('who');
      return who ? `${off} found blood-stained linen traced to ${end(who)}` : `${off} found blood-stained linen.`;
    }
    case 'quarrel': {
      const who = ref('who');
      return who ? `${off} found a recent quarrel or grudge touching ${end(who)}` : `${off} found word of a recent quarrel.`;
    }
    case 'poison_lead': {
      const who = ref('who');
      const role = ref('record');
      if (role === 'cupbearer') {
        return who ? `${off} found who served the victim's cup and table: ${end(who)}` : `${off} looked into the table service.`;
      }
      return who ? `${off} found who kept herbs or apothecary wares nearby: ${end(who)}` : `${off} looked into local herbs and apothecaries.`;
    }
    default: return '';
  }
}

/** A case file card's record line (cases C5d): a testimony's or a finding's. */
export function caseItemLine(it: CaseFileItem): string {
  const claim = it.claim ?? { kind: '', refs_named: {} };
  return it.kind === 'finding'
    ? findingLine(it.by_name, claim.kind, claim.refs_named)
    : testimonyLine({ by_name: it.by_name, kind: claim.kind, refs_named: claim.refs_named ?? {} });
}

/** A record line cut to `max` characters at a word, for a link or a chip
 *  ("Press › Nigel says they were at the mill…"); its full stop dropped. */
export function clipLine(line: string, max = 48): string {
  const s = line.trim().replace(/[.]$/, '');
  if (s.length <= max) return s;
  const cut = s.slice(0, max - 1);
  const sp = cut.lastIndexOf(' ');
  return `${(sp > max * 0.6 ? cut.slice(0, sp) : cut).replace(/[\s,:;]+$/, '')}…`;
}
