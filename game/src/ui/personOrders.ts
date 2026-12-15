import type { BackendAPI, ComposedToken } from '../net/BackendAPI';
import { fetchOffers, offerIcon, offerNarration, openOfferForm, type OfferItem } from './offerForms';
import { isOrderByLetter, orderByLetter, pageLine } from './orderByLetter';

/**
 * THE LORD'S ORDERS ON A PERSON (crime-flow G, PLAN §8 D6; the user 12-01: the parley drawer's
 * "Arrest" and "Give a key" "shouldn't be here"). The orders that need no conversation live on
 * the PERSON - the dossier's Orders section (CharacterCard) and the Action wheel's "Orders…"
 * (InteriorTier) read this one list, so the two never disagree:
 *
 *   Arrest            in a live talk with them it ARMS the talk's arrest chip (the tyranny
 *                     question first, as the drawer asked it); out of one the existing
 *                     POST /api/dungeon/arrest. The three arrest paths stay separate (the
 *                     fight wheel's "Have them seized" is the third; OPEN_ITEMS C6a).
 *   Give a key        instant (POST /api/keys/give), face to face.
 *   Ask a key back    a servant hands it over at once; anyone else answers in the talk, so out
 *                     of one it is not offered (keys_api demand).
 *   Appoint / dismiss the justice: in a talk the turn's own drama chip when it is open (she
 *                     answers in her own words), else POST /api/justice/appoint - an order that
 *                     TRAVELS like the case page's (G2): to their face, by the page in the keep,
 *                     or a sealed letter to them (orderByLetter), said before the click.
 *   Offers            the offer forms (offerForms): channel parley face to face, letter away.
 *
 * DialoguePanel registers `talkOrders.live` (its view of the talk) while it stands.
 */
export interface TalkOrders {
  /** Is `cid` a soul of the live talk now (not at a road's gate)? */
  inTalkWith(cid: string): boolean;
  /** The talk's verdict on seizing them (chip_menu.arrestable), null: not to be seized here. */
  arrestable(cid: string): { lawful: boolean; cause: string; deed_id: string; warning: string } | null;
  armToken(t: ComposedToken): void;
  /** Arm the turn's own "Appoint as justice" / "Dismiss the justice" on them; false when not open. */
  armJustice(cid: string, dismiss: boolean): boolean;
  /** A line in the talk's log. */
  say(line: string): void;
}

export const talkOrders: { live: TalkOrders | null } = { live: null };

export interface PersonOrder {
  key: string;
  label: string;
  /** One plain line of what it does, said before the click. */
  hint: string;
  icon: string;
  warn?: boolean;
  disabled?: boolean;
  /** Asked before it runs (a seizure on no proof: the court will see tyranny). */
  confirm?: string;
  confirmLabel?: string;
  /** A second step: its own choices (the keys on his ring, the offers). */
  sub?: PersonOrder[];
  /** Does it; resolves to the line to show ('' none). `talk` true: it was armed over the pen;
   *  `handoff` true: another window took over (the Letters composer, an order by letter). */
  run?: () => Promise<{ line: string; talk?: boolean; handoff?: boolean }>;
}

const keyWord = (label: string): string => label.replace(/^Key/, 'key');
const why = (err: unknown, fallback: string): string => {
  const d = (err as { detail?: unknown })?.detail;
  return typeof d === 'string' && d ? d : fallback;
};
const sentence = (s: string): string => {
  const t = s.trim();
  if (!t) return '';
  const c = t.charAt(0).toUpperCase() + t.slice(1);
  return /[.!?]$/.test(c) ? c : `${c}.`;
};
const causeWords = (c: string): string => (c ? c.replace(/_/g, ' ') : 'a crime');

/** The orders the lord may give `cid`, as they stand now. `say`: where an offer's narration goes
 *  (the talk's log, or the event log); `before`: called just before a form opens over the screen
 *  (the dossier steps aside). Never throws: an unread part is left out. */
export async function personOrders(api: BackendAPI, cid: string, name: string,
  say: (line: string) => void, before: () => void = () => undefined): Promise<PersonOrder[]> {
  const talk = talkOrders.live;
  const inTalk = !!talk && talk.inTalkWith(cid);
  // a face without a name ("A guard") reads "a guard" mid-sentence ("Hand a guard a key"); a line it heads keeps "A guard"
  const who = /^(A|An) [a-z]/.test(name) ? name.charAt(0).toLowerCase() + name.slice(1) : name;
  const [view, ring, held] = await Promise.all([
    api.personOrders(cid).catch(() => null),
    api.keyRing().then((r) => r.keys ?? []).catch(() => [] as { key_id: string; label: string }[]),
    api.keysHeld(cid).then((r) => r.keys ?? []).catch(() => [] as { key_id: string; label: string }[]),
  ]);
  const here = inTalk || !!view?.here;
  const out: PersonOrder[] = [];
  const keysChanged = (): void => { window.dispatchEvent(new CustomEvent('sovereign:keys-changed')); };

  // FR3 (Neon N8): the talk is asked again AT THE CLICK - one that ended while the list stood
  // open (they walked off, the lord took his leave) arms nothing onto a dead talk.
  const gone = `${name} is no longer in your talk.`;
  const liveTalk = (): TalkOrders | null => {
    const t = talkOrders.live;
    return t && t.inTalkWith(cid) ? t : null;
  };
  // ARREST: the talk's chip while words pass between them, else the cells' own door.
  if (inTalk && talk) {
    // FR3 (Neon N1): before the first word the talk's chip menu may not list them yet - the
    // server's own verdict on seizing them (the dossier's read) stands in for it
    const va = view?.arrest;
    const a = talk.arrestable(cid) ?? (va?.ok
      ? { lawful: !!va.lawful, cause: va.cause ?? '', deed_id: va.deed_id ?? '', warning: va.warning ?? '' } : null);
    if (a) {
      out.push({
        key: 'arrest', label: `Arrest ${who}`, icon: 'overpower', warn: true,
        hint: a.lawful
          ? `Lawful: you know of ${causeWords(a.cause)} against them. It rides your next words in the talk.`
          : `${a.warning || 'You hold no proof of a crime; the court will see tyranny.'} It rides your next words in the talk.`,
        confirm: a.lawful ? undefined : `${a.warning || 'You hold no proof of a crime; the court will see tyranny.'} Have ${who} seized all the same?`,
        confirmLabel: 'Seize them',
        run: async () => {
          const t = liveTalk();
          if (!t) return { line: gone };
          t.armToken(a.lawful
            ? { verb: 'arrest', target_cid: cid, deed_id: a.deed_id || null, label: `Arrest › ${who}`, warn: true }
            : { verb: 'arrest', target_cid: cid, deed_id: null, label: `Arrest on suspicion › ${who}`, warn: true });
          return { line: '', talk: true };
        },
      });
    }
  } else if (view?.arrest) {
    const a = view.arrest;
    if (a.ok && !a.in_talk) {
      const warning = a.warning || 'You hold no proof of a crime; the court will see tyranny.';
      out.push({
        key: 'arrest', label: `Arrest ${who}`, icon: 'overpower', warn: true,
        hint: a.lawful ? `Lawful: you know of ${causeWords(a.cause ?? '')} against them. Your guards take them to the cells.`
          : `${warning} Your guards take them to the cells.`,
        confirm: a.lawful ? undefined : `${warning} Have ${who} seized all the same?`,
        confirmLabel: 'Seize them',
        run: async () => {
          try {
            const r = await api.dungeonArrest(cid, a.lawful ? a.deed_id ?? '' : '');
            return { line: `${name} is taken down to the cells${r.arrest?.lawful === false ? ', on your word alone' : ''}.` };
          } catch (err) {
            return { line: sentence(why(err, 'It could not be done just now')) };
          }
        },
      });
    } else if (a.ok && a.in_talk) {
      out.push({ key: 'arrest', label: `Arrest ${who}`, icon: 'overpower', disabled: true,
        hint: 'They are in talk with you: have the arrest made there.' });
    } else if (a.court_only || a.reason === 'already held' || a.reason === 'a barred door stands between you') {
      out.push({ key: 'arrest', label: `Arrest ${who}`, icon: 'overpower', disabled: true,
        hint: a.court_only ? 'Not here to seize: only one who stands in your own hall can be taken. Lay a deed of theirs before the court instead.'
          : sentence(a.reason ?? '') });
    }
  }

  // KEYS: give one from the ring (instant, face to face); ask one back.
  if (ring.length) {
    out.push({
      key: 'give-key', label: 'Give a key…', icon: 'pry',
      hint: here ? `Hand ${who} a key from your ring: it is theirs at once.` : 'A key is handed over face to face.',
      disabled: !here,
      sub: ring.map((k) => ({
        key: `give:${k.key_id}`, label: `The ${keyWord(k.label)}`, icon: 'pry',
        hint: `Give ${who} the ${keyWord(k.label)}`,
        run: async () => {
          try {
            const r = await api.giveKey(k.key_id, cid);
            keysChanged();
            return { line: r.ok ? `You hand ${who} the ${r.label ?? 'key'}.` : sentence(r.reason ?? 'It cannot be done just now') };
          } catch (err) {
            return { line: sentence(why(err, 'It cannot be done just now')) };
          }
        },
      })),
    });
  }
  for (const k of held) {
    // a servant hands it over; anyone else answers in the talk (not offered out of one)
    const asks = inTalk || (here && !!view?.servant);
    if (!asks) continue;
    out.push({
      key: `key-back:${k.key_id}`, label: `Ask for the ${keyWord(k.label)} back`, icon: 'pry',
      hint: view?.servant ? 'Your servant hands it over at once.' : 'They answer you in the talk, in their own words.',
      run: async () => {
        // (a servant hands it over anywhere; anyone else answers in the talk, so it must still stand)
        if (!view?.servant && !liveTalk()) return { line: gone };
        try {
          const r = await api.demandKey(k.key_id, cid);
          keysChanged();
          if (r.handed) return { line: `${name} hands you the ${r.label ?? 'key'}.` };
          const t = liveTalk();
          if (r.offer && r.token && t) {
            t.armToken({ ...r.token, label: `Ask for the ${keyWord(k.label)} back` } as ComposedToken);
            return { line: '', talk: true };
          }
          return { line: sentence(r.reason ?? 'It cannot be done just now') };
        } catch (err) {
          return { line: sentence(why(err, 'It cannot be done just now')) };
        }
      },
    });
  }

  // THE JUSTICE: the turn's own chip in a talk (she answers it), else an order that travels.
  const j = view?.justice;
  if (j?.can) {
    const dismiss = j.can === 'dismiss';
    // ORDERS TRAVEL, said before the click (caseFileView's reachWords)
    const travel = inTalk || !j.reach || j.reach === 'here' ? ''
      : ` ${name} is not with you: ${j.reach === 'keep' ? 'your page carries the order to them' : 'the order goes by sealed letter'}.`;
    out.push({
      key: 'justice', label: dismiss ? 'Dismiss as justice' : 'Appoint as justice', icon: 'moot',
      hint: j.why || ((dismiss ? 'Take the justice’s chair back: you judge at your own moot again.'
        : `They sit in judgement at your weekly moot in your stead.${j.current ? ` ${j.current} is your justice now, and is replaced.` : ''}`) + travel),
      disabled: !!j.why,
      run: async () => {
        // (the talk ended since: the order goes as any other does, said before the click)
        if (liveTalk()?.armJustice(cid, dismiss)) return { line: '', talk: true };
        try {
          const r: unknown = await api.appointJustice(cid, dismiss);
          const paged = pageLine(r);
          if (paged) return { line: paged };
          // by letter: the composer opens to them with the order attached; nothing is done until it
          // is sealed. The dossier steps aside FIRST (Carbon C2): the books it lowered come back up
          // before the composer opens, so the composer is never drawn under the dossier's veil.
          if (isOrderByLetter(r)) {
            before();
            orderByLetter(r);
            return { line: '', handoff: true };
          }
          return { line: dismiss ? `${name} is your justice no longer.` : `${name} is your justice now.` };
        } catch (err) {
          return { line: sentence(why(err, 'It cannot be done just now')) };
        }
      },
    });
  }

  // OFFERS: the forms, face to face (parley) or by letter (no knighting by letter).
  const channel = here ? 'parley' : 'letter';
  const offers = await fetchOffers(api, cid, channel).catch(() => [] as OfferItem[]);
  const shown = offers.filter((o) => channel === 'parley' || o.kind !== 'knighting');
  if (shown.length) {
    out.push({
      key: 'offers', label: 'Offers…', icon: 'quill',
      hint: here ? 'Set out the terms to their face: nothing is offered until you confirm.'
        : 'By letter: set out the terms, and a rider carries them.',
      sub: shown.map((it) => ({
        key: `offer:${it.kind}`, label: it.label, icon: offerIcon(it.kind), disabled: it.ok === false,
        hint: it.ok === false && it.reason ? it.reason : 'Set out the terms - nothing is offered until you confirm',
        run: async () => {
          before();
          openOfferForm(it, {
            targetId: cid,
            targetName: name,
            channel,
            api,
            parent: document.getElementById('ui') ?? document.body,
            onDone: (res) => { for (const l of offerNarration(res, it, name)) say(l); },
            // End the Marriage / Urge Vows / Amends face-to-face ride his next line (offerForms onArm), in a talk only.
            onArm: (o) => {
              const t = talkOrders.live;
              if (!t || !t.inTalkWith(cid)) return false;
              if (o.kind === 'end_marriage') {
                t.armToken({ verb: 'end_marriage', target_cid: cid, label: `End the marriage with ${who}` });
                return true;
              }
              if (o.kind === 'take_vows') {
                t.armToken({ verb: 'take_vows', target_cid: cid, ...(o.detail?.house_id ? { house_id: o.detail.house_id } : {}), label: `Propose religious vows › ${who}` });
                return true;
              }
              if (o.kind === 'amends' && o.detail?.deed_id) {
                t.armToken({ verb: 'amends', target_cid: cid, deed_id: o.detail.deed_id, ...(o.detail?.coin_d ? { amount: o.detail.coin_d } : {}), label: `Offer amends › ${who}` });
                return true;
              }
              if (o.kind === 'concubine') {
                t.armToken({ verb: 'offer_concubine', target_cid: cid, label: `Offer concubinage › ${who}` });
                return true;
              }
              return false;
            },
          });
          // the form stands over the screen now: the dossier has stepped aside (before), and its
          // narration goes where `say` sends it (the talk, else the chronicle) - Neon N2 / Carbon C2
          return { line: '', handoff: true };
        },
      })),
    });
  }
  return out;
}
