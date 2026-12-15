import type { BackendAPI, SelfPair } from '../net/BackendAPI';
import {
  DARK_FIGURE_LABEL, isSilhouette, isUnidentified, TOO_DARK_TO_MAKE_OUT,
} from '../core/darkSight';
import { iconSvg } from './icons';
import { shieldSvg } from './heraldry/index';
import { armsOf, armsTitle } from './heraldry/armsResolver';

/** What a talk card's initial disc was drawn for: the shown name and whether
 *  the soul was masked. A change in either redraws it. */
const discKey = (name: string, unknown: boolean): string => `${unknown ? 'u' : 'k'}|${name}`;

/** What a rail card knows beyond the roster name — folded in from the
 *  tiers' presence dispatches (sovereign:presence), which ride every
 *  roster/life refresh. All optional: the rail degrades to portrait+name
 *  where a tier has nothing more to say (the road). */
interface PresenceNote {
  met?: boolean;
  mood?: string | null;
  following_you?: boolean;
  /** A shape in the dark (the room lighting epic): no face, no mood. SIGHT. */
  silhouette?: boolean;
  /** ...and one he cannot put a name to (doors WP4): no name. IDENTITY —
   *  a shape whose voice he knows, or whose name he heard, is named. */
  unidentified?: boolean;
  /** The roster's name for them — what the card reads once they step out
   *  of the dark between turns (a light struck, no line spoken yet). */
  name?: string;
  /** The states a watcher can see on them (Drunk, Tipsy, Wounded…) — the
   *  room payload's `bearing`, already gated by sight server-side. */
  bearing?: string[];
  /** Their stance kind (seat | rest | stand | kneel | warm | gaze | work). */
  posture?: string | null;
  /** The body truth's own phrase for it ("seated on the stool"). */
  posture_line?: string | null;
  /** Their one most important role ("Wife", "Steward", "Page") — the room
   *  payload's `top_role`, null server-side for anyone he cannot name. */
  top_role?: string | null;
  /** A held joint pose: {verb, partners, nature}. bf1107 A-STATE-1: the
   *  nature ('tender' | 'intimate' | 'coupling') is the intimacy layer on the
   *  hold (db/bind_rules) — read it, or the card says "in your kiss" while
   *  the footer says Intimate ("Kiss and being intimate don't agree"). */
  pose_with?: { verb: string; partners: string[]; nature?: string | null } | null;
}

/** The lord's own body, from the same dispatch (the folio's state strip). */
export interface PresenceSelf {
  posture: string | null;
  line: string | null;
  /** The lord's own hold (db/bind_rules: its shape, nature, the shift
   *  positions it allows and whether his let-go is a choice). */
  pair: SelfPair | null;
  /** The lord's own cid — whose side of a shape he is on. */
  me?: string | null;
}

/** Styles that read as part of someone's address, not their house — kept
 *  in front of the given name on a rail card ("Count Hakon", "Sister
 *  Aldith"). Mirrors the server's style words (death_engine/castle_plan)
 *  plus the clerical and court honorifics the generators hand out. */
const TITLES = new Set([
  'Emperor', 'Empress', 'King', 'Queen', 'Duke', 'Duchess',
  'Count', 'Countess', 'Earl', 'Prince', 'Princess',
  'Lord', 'Lady', 'Sir', 'Dame', 'Baron', 'Baroness',
  'Bishop', 'Abbot', 'Abbess', 'Prior', 'Prioress',
  'Father', 'Mother', 'Sister', 'Brother',
  'Sheriff', 'Thegn', 'Master', 'Mistress',
]);

/** "Count Hakon of Oxenford" → "Count Hakon"; "Fiona of Stonehollow" →
 *  "Fiona". Masked strangers are descriptions, not names ("a hooded
 *  figure", "the grey pilgrim") — those stay whole. */
export function railName(full: string): string {
  const s = (full || '').trim();
  if (/^(a|an|the)\s/i.test(s)) return s;
  const parts = s.split(/\s+/);
  if (parts.length <= 1) return s;
  if (TITLES.has(parts[0])) return `${parts[0]} ${parts[1]}`;
  return parts[0];
}

/** The bare given name of a rail name: "Lady Alice" -> "Alice", "Sir Morcar"
 *  -> "Morcar"; an untitled or masked name comes back whole. Chip audit
 *  2026-10-12: "Alice, take my arm" named nobody, because only the titled
 *  rail name was looked for in the line. */
export function givenName(full: string): string {
  const s = railName(full);
  const parts = s.split(/\s+/);
  if (parts.length === 2 && TITLES.has(parts[0]) && !/^(a|an|the)$/i.test(parts[0])) return parts[1];
  return s;
}

/** The pair verbs a card speaks of in the lord's own terms ("in your
 *  embrace"). */
const PAIR_WORDS: Record<string, string> = {
  embrace: 'in your embrace', hug: 'in your arms', kiss: 'in your kiss',
  dance: 'dancing with you', arm: 'on your arm', hold_hands: 'hand in hand with you',
  lie_beside: 'lying beside you', lie_with: 'abed with you', be_intimate: 'abed with you',
  lie_together: 'abed with you',
};

/** bf1107 A-STATE-1: the hold's intimacy layer outranks its verb, in the
 *  same words as the folio's state strip (DialoguePanel: "Intimate", "As
 *  lovers") — the two read one hold and must not disagree. */
const NATURE_WORDS: Record<string, string> = {
  intimate: 'intimate with you', coupling: 'as lovers with you',
};

const POSTURE_ICON: Record<string, string> = {
  seat: 'chair', rest: 'lie-down', kneel: 'kneel', warm: 'warm',
  gaze: 'gaze', work: 'work', stand: 'post',
};

export interface RailCallbacks {
  onInspect(cid: string): void;
  onMenu(
    cid: string,
    name: string,
    x: number,
    y: number,
    state: { followingYou: boolean },
  ): void;
  onUnfollow(cid: string, name: string): void;
  /** Membership count changed — the owner decides whether the rail shows. */
  onCount(n: number): void;
  /** The cards were redrawn (a roster, a presence refresh, a mood): an owner
   *  that shows a member's name elsewhere re-reads it through `nameFor`. */
  onRendered?(): void;
  /** A card clicked at a table of two or more: address them (the To chip). */
  onAddress?(cid: string): void;
  /** The lord's own body, as the latest presence dispatch reported it. */
  onSelf?(s: PresenceSelf | null): void;
}

/**
 * THE CAST CARDS (the folio, parley-ui) — one card per soul in the
 * conversation, floating beside the parley panel over the room: a wax-seal
 * portrait ring (a painted face if the walls hold one, an initial disc if
 * not), the masked name in small caps, their mood and the temporary states
 * a watcher can see (Drunk, Tipsy, Wounded…), a posture line with its small
 * icon, and a quill on the one you are addressing. Beneath the cards, a
 * dashed "Within earshot" box names those present but not in the talk.
 *
 * At a table of two or more, a click on a card ADDRESSES them (the To
 * chip); in a one-on-one — where there is no one else to address — it
 * opens their dossier as ever. The scroll button on every card opens the
 * dossier, and so does the PORTRAIT (crime-flow G2: in a talk the dossier,
 * where the lord's orders live, is one click on the face); right-click keeps
 * the same options the 3D wisp offers.
 */
export class ParleyRail {
  readonly root: HTMLElement;
  private api: BackendAPI | null = null;
  private readonly cb: RailCallbacks;
  private members: { cid: string; name: string }[] = [];
  /** C6: who in the talk holds word for him (the "has tidings" seal), the
   *  seal's hover line by cid. Set from the chip menu with the news chip. */
  private tidings = new Map<string, string>();
  private readonly presence = new Map<string, PresenceNote>();
  private readonly cards = new Map<string, HTMLElement>();
  private readonly portraitless = new Set<string>();
  private readonly earshot: HTMLElement;
  /** Who the latest presence dispatch says is in the room, in its order. */
  private present: { id: string; name: string }[] = [];
  private playerId: string | null = null;
  private addressed: string | null = null;
  private visible = false;
  /** Is this soul following the lord, as the last presence dispatch says?
   *  (Chip audit 2026-10-12: the Follow me confirm is redundant for them.) */
  isFollowing(cid: string): boolean {
    return !!this.presence.get(cid)?.following_you;
  }
  /** Cache-buster stamped when the painters finish — the avatar URL is
   *  stable, so without it a freshly painted face hides behind the
   *  browser's cached 404 (and behind a pre-reroll face). */
  private bust = 0;

  constructor(parent: HTMLElement, cb: RailCallbacks) {
    this.cb = cb;
    this.root = document.createElement('div');
    this.root.className = 'parley-rail';
    this.root.style.display = 'none';
    this.earshot = document.createElement('div');
    this.earshot.className = 'pr-earshot';
    this.root.appendChild(this.earshot);
    parent.appendChild(this.root);

    window.addEventListener('sovereign:presence', ((e: CustomEvent<{
      npcs?: { id: string; name?: string; met?: boolean; mood?: string | null;
               following_you?: boolean; silhouette?: boolean;
               unidentified?: boolean;
               bearing?: string[]; posture?: string | null;
               posture_line?: string | null;
               top_role?: string | null;
               pose_with?: { verb: string; partners: string[]; nature?: string | null } | null }[];
      player?: ({ id?: string } & Partial<PresenceSelf>) | null;
    }>) => {
      const npcs = e.detail?.npcs ?? [];
      for (const n of npcs) {
        this.presence.set(n.id, {
          met: n.met,
          mood: n.mood,
          following_you: n.following_you,
          silhouette: n.silhouette === true,
          unidentified: n.unidentified === true,
          name: n.name,
          bearing: n.bearing,
          posture: n.posture,
          posture_line: n.posture_line,
          top_role: n.top_role,
          pose_with: n.pose_with,
        });
      }
      this.present = npcs.map((n) => ({ id: n.id, name: n.name ?? 'someone' }));
      // The lord's own body rides the same dispatch — but only a tier that
      // knows it says so (the street and the road send none: undefined
      // leaves the strip as it stands).
      if (e.detail && 'player' in e.detail) {
        const p = e.detail.player;
        if (p?.id) this.playerId = p.id;
        this.cb.onSelf?.(p ? {
          posture: p.posture ?? null,
          line: p.line ?? null,
          pair: p.pair ?? null,
          me: p.id ?? null,
        } : null);
      }
      if (this.members.length) this.render();
    }) as EventListener);

    // A parley turn's [mood:x] recolours the speaker's wisp at once — the
    // rail card carries the same mood word, so it keeps pace here instead
    // of waiting for the next roster tick to re-fire sovereign:presence.
    window.addEventListener('sovereign:mood', ((e: CustomEvent<{
      cid?: string; mood?: string | null;
    }>) => {
      const cid = e.detail?.cid;
      if (!cid) return;
      const note = this.presence.get(cid) ?? {};
      this.presence.set(cid, { ...note, mood: e.detail?.mood });
      if (this.members.some((m) => m.cid === cid)) this.render();
    }) as EventListener);

    // The painters finished a batch (paint-now, a reroll, the sleep drain):
    // every letter-disc gets another chance at a real face, and every shown
    // face re-fetches (a reroll REPLACED the file behind the same URL).
    window.addEventListener('sovereign:portraits-changed', () => {
      this.portraitless.clear();
      this.bust = Date.now();
      for (const card of this.cards.values()) {
        (card.querySelector('.pr-face') as HTMLElement).replaceChildren();
      }
      if (this.members.length) this.render();
    });
  }

  connect(api: BackendAPI): void {
    this.api = api;
  }

  setSide(left: boolean): void {
    this.root.classList.toggle('dock-left', left);
  }

  setMembers(members: { cid: string; name: string }[]): void {
    this.members = members;
    this.render();
    this.cb.onCount(members.length);
  }

  /** C6: the "has tidings" seal - only on a soul whose "Hear his news"
   *  chip stands, so the seal and the chip never disagree. */
  setTidings(map: Map<string, string>): void {
    const same = map.size === this.tidings.size && [...map].every(([k, v]) => this.tidings.get(k) === v);
    if (same) return;
    this.tidings = map;
    if (this.members.length) this.render();
  }

  setVisible(on: boolean): void {
    this.visible = on && this.members.length > 0;
    this.root.style.display = this.visible ? '' : 'none';
  }

  /** The quill: whom the lord's next line is for (null: nobody marked). */
  setAddressed(cid: string | null): void {
    if (cid === this.addressed) return;
    this.addressed = cid;
    for (const [id, card] of this.cards) {
      const on = cid === 'all' || id === cid;
      card.classList.toggle('addressed', on);
      card.setAttribute('aria-pressed', on ? 'true' : 'false');
    }
  }

  /** The intimate bind's blush on the cast (the folio's rose). */
  setRose(on: boolean): void {
    this.root.classList.toggle('rose', on);
  }

  /** Those present but not in the talk — the earshot box's people, and a
   *  command's other possible targets. Never a shape in the dark he cannot
   *  put a name to (IDENTITY, doors WP4): a name pill would say who. */
  presentOthers(): { cid: string; name: string }[] {
    const inTalk = new Set(this.members.map((m) => m.cid));
    return this.present
      .filter((p) => !inTalk.has(p.id) && p.id !== this.playerId
                     && !(this.presence.get(p.id)?.unidentified === true || isUnidentified(p.id)))
      .map((p) => ({ cid: p.id, name: p.name }));
  }

  private render(): void {
    const want = new Set(this.members.map((m) => m.cid));
    for (const [cid, card] of this.cards) {
      if (!want.has(cid)) {
        card.remove();
        this.cards.delete(cid);
      }
    }
    for (const m of this.members) {
      let card = this.cards.get(m.cid);
      if (!card) {
        card = this.buildCard(m.cid);
        this.cards.set(m.cid, card);
      }
      this.updateCard(card, m);
      this.root.insertBefore(card, this.earshot); // re-insert keeps roster order
    }
    this.renderEarshot();
    if (this.visible && !this.members.length) this.setVisible(false);
    this.cb.onRendered?.();
  }

  /** "Within earshot": everyone present who is not in the talk. */
  private renderEarshot(): void {
    const inTalk = new Set(this.members.map((m) => m.cid));
    const others = this.present.filter((p) => !inTalk.has(p.id) && p.id !== this.playerId);
    this.earshot.replaceChildren();
    const h = document.createElement('div');
    h.className = 'pr-earshot-title';
    h.textContent = 'Within earshot';
    this.earshot.appendChild(h);
    const list = document.createElement('div');
    list.className = 'pr-earshot-list';
    if (!others.length) {
      const none = document.createElement('span');
      none.className = 'pr-earshot-none';
      none.textContent = 'no one';
      list.appendChild(none);
    }
    const shown = others.slice(0, 8);
    for (const p of shown) {
      // The pill is a NAME (IDENTITY, doors WP4): a voice he knows is named.
      const shape = this.presence.get(p.id)?.unidentified === true || isUnidentified(p.id);
      const pill = document.createElement('span');
      pill.className = 'pr-pill' + (shape ? ' shape' : '');
      const disc = document.createElement('span');
      disc.className = 'pr-pill-disc';
      const name = shape ? DARK_FIGURE_LABEL : railName(p.name);
      disc.textContent = shape || /^(a|an|the)\s/i.test(name)
        ? '?' : (name.trim().charAt(0).toUpperCase() || '?');
      pill.append(disc, document.createTextNode(name));
      list.appendChild(pill);
    }
    if (others.length > shown.length) {
      const more = document.createElement('span');
      more.className = 'pr-earshot-none';
      more.textContent = `and ${others.length - shown.length} more`;
      list.appendChild(more);
    }
    this.earshot.appendChild(list);
    // A road column has no room: nobody present was ever reported.
    this.earshot.style.display = this.present.length ? '' : 'none';
  }

  /**
   * THE NAME A MEMBER GOES BY RIGHT NOW (the room lighting epic): a card
   * whose room went dark since the last turn reads the mask at once, and one
   * whose room was lit again reads the roster's name at once — neither waits
   * for somebody to speak. The card and the parley window's title both read
   * it, so they cannot disagree. IDENTITY since doors WP4: a shape whose
   * voice he knows, or whose name he heard, goes by her name in the dark.
   */
  nameFor(member: { cid: string; name: string }): string {
    const note = this.presence.get(member.cid) ?? {};
    if (note.unidentified === true || isUnidentified(member.cid)) return DARK_FIGURE_LABEL;
    return member.name === DARK_FIGURE_LABEL && note.name && note.unidentified === false
      ? note.name
      : member.name;
  }

  private buildCard(cid: string): HTMLElement {
    const card = document.createElement('div');
    card.className = 'pr-card';
    card.setAttribute('role', 'button');
    card.tabIndex = 0;
    card.innerHTML =
      `<div class="pr-head">` +
      `<div class="pr-ring"><div class="pr-face"></div>` +
      `<span class="pr-quill" aria-hidden="true">${iconSvg('quill')}</span></div>` +
      `<div class="pr-names"><div class="pr-name"></div><div class="pr-sub"></div>` +
      `<div class="pr-role"></div></div>` +
      `<button class="pr-dossier" type="button" title="Their dossier" ` +
      `aria-label="Open their dossier">${iconSvg('scroll')}</button>` +
      `</div>` +
      `<div class="pr-chips"><span class="pr-mood" style="display:none"></span></div>` +
      `<div class="pr-posture" style="display:none"><span class="fo-ico"></span>` +
      `<span class="pr-posture-text"></span></div>` +
      `<div class="pr-follow" style="display:none"><span>👣 with you</span>` +
      `<button class="pr-unfollow" title="Bid them stay — the talk goes on">✕</button></div>`;
    const activate = (): void => {
      // A table of two or more: the card addresses them. A one-on-one has no
      // one else to address — the card opens the dossier, as it always did.
      if (this.members.length >= 2 && this.cb.onAddress) this.cb.onAddress(cid);
      else this.cb.onInspect(cid);
    };
    card.addEventListener('click', activate);
    card.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        e.stopPropagation();
        activate();
      }
    });
    card.addEventListener('dblclick', (e) => {
      e.preventDefault();
      this.cb.onInspect(cid);
    });
    (card.querySelector('.pr-dossier') as HTMLButtonElement).addEventListener('click', (e) => {
      e.stopPropagation(); // the scroll opens the dossier, never the address
      this.cb.onInspect(cid);
    });
    // crime-flow G2: the portrait is the dossier's door too (the scroll's own handler), at any
    // table: at a table of two or more the rest of the card still addresses them
    (card.querySelector('.pr-ring') as HTMLElement).addEventListener('click', (e) => {
      e.stopPropagation();
      this.cb.onInspect(cid);
    });
    card.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      e.stopPropagation();
      const name = card?.dataset.fullName || 'them';
      this.cb.onMenu(cid, name, e.clientX, e.clientY, {
        followingYou: !!this.presence.get(cid)?.following_you,
      });
    });
    (card.querySelector('.pr-unfollow') as HTMLButtonElement).addEventListener(
      'click',
      (e) => {
        e.stopPropagation(); // the ✕ must not open the dossier
        const name = card?.dataset.fullName || 'them';
        // Optimistic: the chip clears NOW (mid-parley the next presence
        // refresh can lag many seconds, and a lingering "with you" read
        // as the ✕ doing nothing). The next roster confirms or restores.
        const note = this.presence.get(cid) ?? {};
        this.presence.set(cid, { ...note, following_you: false });
        this.render();
        this.cb.onUnfollow(cid, name);
      },
    );
    return card;
  }

  private updateCard(card: HTMLElement, member: { cid: string; name: string }): void {
    const note = this.presence.get(member.cid) ?? {};
    // A SHAPE IN THE DARK (the room lighting epic): the name is nameFor's —
    // the mask the moment the room goes dark, the roster's name the moment
    // it is lit again. The face is a shadow disc: never a portrait fetch,
    // and never the per-soul colour of the initial disc, which would say who.
    // Two masks since doors WP4: `shape` is SIGHT (the face, the mood, the
    // bearing, the posture), `unknown` is IDENTITY (the name, the dossier).
    const shape = note.silhouette === true || isSilhouette(member.cid);
    const unknown = note.unidentified === true || isUnidentified(member.cid);
    const name = this.nameFor(member);
    const m = { cid: member.cid, name };
    // The card shows the short address in small caps; the rest of the
    // styled name ("of Wraithmoor") sits beneath it, and the whole of it
    // rides the dataset for menus/narration.
    const short = railName(m.name);
    (card.querySelector('.pr-name') as HTMLElement).textContent = short;
    const rest = m.name.startsWith(short) ? m.name.slice(short.length).trim() : '';
    (card.querySelector('.pr-sub') as HTMLElement).textContent = rest;
    // THEIR TOP ROLE ("Wife", "Steward", "Page"): the server sends it only
    // for someone he can name — and a card the dark has masked shows none,
    // like the name, whatever the last roster said.
    (card.querySelector('.pr-role') as HTMLElement).textContent =
      shape || unknown ? '' : (note.top_role ?? '');
    card.dataset.fullName = m.name;
    const addressing = this.members.length >= 2;
    card.title = unknown
      ? `${m.name} — ${TOO_DARK_TO_MAKE_OUT.toLowerCase()}`
      : addressing
        ? `${m.name} — click to speak to them; the portrait or the scroll opens their dossier`
        : `${m.name} — click for their dossier`;
    card.setAttribute('aria-label', card.title);
    const on = this.addressed === 'all' || this.addressed === member.cid;
    card.classList.toggle('addressed', on);

    const face = card.querySelector('.pr-face') as HTMLElement;
    if (shape) {
      if (!face.querySelector('.pr-shadow')) this.paintShadow(face);
    } else {
      // Out of the dark: the shadow disc goes, and the face (or the initial
      // disc) is fetched and drawn afresh just below.
      if (face.querySelector('.pr-shadow')) face.replaceChildren();
      if (this.api && !this.portraitless.has(m.cid) && !face.querySelector('img')) {
        const img = document.createElement('img');
        img.alt = '';
        img.addEventListener('error', () => {
          // No painted face on the walls yet — the initial disc stands in.
          this.portraitless.add(m.cid);
          // Gone already (the room went dark and a shadow took its place):
          // never paint a named disc over the shadow.
          if (!img.isConnected) return;
          img.remove();
          this.paintDisc(face, m.name, m.cid, unknown);
        });
        img.src =
          this.api.portraitUrl(m.cid, 'avatar') + (this.bust ? `?v=${this.bust}` : '');
        face.replaceChildren(img);
      } else if (!face.querySelector('img')) {
        // No painted face to show: an initial disc — redrawn if the letter went
        // stale (a placeholder's "A handmaid" chip must become Jorunn's "J"
        // the moment her true name is learned).
        // Keyed on the WHOLE shown name and the mask, not the initial: "Aldous"
        // and "a dark figure" share an A, and a disc must not keep his shield
        // once he is a shape behind a door (nor miss it when he is named).
        const disc = face.querySelector<HTMLElement>('.pr-disc');
        if (!disc || disc.dataset.key !== discKey(m.name, unknown)) {
          this.paintDisc(face, m.name, m.cid, unknown);
        }
      }
    }

    // THE CHIPS: the mood, then the states a watcher can see. A mood is read
    // off a face, and a shape in the dark has none to read — nor any bearing.
    const chips = card.querySelector('.pr-chips') as HTMLElement;
    const mood = chips.querySelector('.pr-mood') as HTMLElement;
    const moodWord = shape ? null : note.mood;
    mood.textContent = moodWord ?? '';
    mood.dataset.mood = moodWord ?? '';
    mood.style.display = moodWord ? '' : 'none';
    for (const old of chips.querySelectorAll('.pr-bearing')) old.remove();
    for (const b of shape ? [] : (note.bearing ?? [])) {
      const chip = document.createElement('span');
      chip.className = 'pr-bearing'
        + (/wound|injur|bleed|hurt|sick|ill|fever/i.test(b) ? ' pr-bearing-hurt' : '');
      chip.textContent = b;
      chips.appendChild(chip);
    }
    // C6: THE TIDINGS SEAL - word he carries for the lord, not yet asked for.
    for (const old of chips.querySelectorAll('.pr-tidings')) old.remove();
    const tide = this.tidings.get(member.cid);
    if (tide && !unknown) {
      const seal = document.createElement('span');
      seal.className = 'pr-tidings';
      seal.title = tide;
      seal.innerHTML = `${iconSvg('letter')}<span>Has tidings</span>`;
      chips.prepend(seal);
    }
    chips.style.display = moodWord || chips.querySelector('.pr-bearing, .pr-tidings') ? '' : 'none';

    // THE POSTURE LINE, with its small icon. In your arms says so.
    const post = card.querySelector('.pr-posture') as HTMLElement;
    const pair = note.pose_with;
    const withYou = !!pair && !!this.playerId && pair.partners.includes(this.playerId);
    const phrase = shape ? '' : (note.posture_line ?? '').split(', ')[0].trim();
    const pairWords = withYou
      ? (NATURE_WORDS[pair!.nature ?? 'tender'] ?? PAIR_WORDS[pair!.verb] ?? 'with you') : '';
    const words = [phrase, pairWords]
      .filter(Boolean).join(', ');
    if (words) {
      (post.querySelector('.pr-posture-text') as HTMLElement).textContent = words;
      (post.querySelector('.fo-ico') as HTMLElement).innerHTML = iconSvg(
        withYou ? 'embrace' : (POSTURE_ICON[note.posture ?? 'stand'] ?? 'post'));
      post.style.display = '';
    } else {
      post.style.display = 'none';
    }
    (card.querySelector('.pr-follow') as HTMLElement).style.display =
      note.following_you ? '' : 'none';
  }

  /** The shadow disc: a "?" on near-black, the same for every shape. */
  private paintShadow(face: HTMLElement): void {
    const disc = document.createElement('div');
    disc.className = 'pr-disc pr-shadow';
    disc.textContent = '?';
    disc.style.background = 'radial-gradient(circle at 50% 40%, #1a1d26, #07080c)';
    disc.style.color = 'rgba(170, 186, 214, 0.75)';
    disc.style.borderColor = 'rgba(120, 140, 175, 0.35)';
    face.replaceChildren(disc);
  }

  private paintDisc(face: HTMLElement, name: string, cid = '', unknown = true): void {
    const disc = document.createElement('div');
    disc.className = 'pr-disc';
    const letter = (name || '?').trim().charAt(0).toUpperCase() || '?';
    disc.textContent = letter;
    disc.dataset.key = discKey(name, unknown);
    face.replaceChildren(disc);
    // A noble he can name shows his house's shield on the disc (heraldry P3);
    // the server holds back anyone he cannot name, and a masked soul never
    // asks (the caller passes `unknown`).
    if (unknown || !cid || letter === '?' || !this.api) return;
    void armsOf(this.api.base, cid).then((e) => {
      if (!e || !disc.isConnected) return;
      disc.classList.add('pr-disc-arms');
      disc.title = armsTitle(e);
      disc.innerHTML = shieldSvg(e.arms, 52);
    });
  }
}
