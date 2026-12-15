/**
 * Bespoke icons for the radial gesture wheel.
 *
 * THE HOUSE STYLE — obey it, or a new icon will read as a stranger:
 *
 *  - 24x24 viewBox, always built through `svg()` below so every glyph carries
 *    the same attributes: `fill="none" stroke="currentColor" stroke-width="1.5"
 *    stroke-linecap="round" stroke-linejoin="round"`.
 *  - Strokes only. No fills, no gradients, no <text>, no <image>, no url(#...)
 *    references, no <defs>. Paths, lines, circles and arcs are the whole
 *    vocabulary. A closed path is fine (it stays unfilled); a filled one is not.
 *  - It must survive at 22px. One strong motif beats three faint ones: a chair
 *    is a chair, a cup is a cup. Medieval-plain, never fantasy — no runes, no
 *    filigree, no sparkles.
 *  - Colour is inherited. The wedge sets `color: var(--gold)`, so `currentColor`
 *    picks it up and a disabled wedge dims the icon for free. Never hard-code a
 *    stroke colour.
 *  - Human figures use the same idiom throughout: a circle head (r 2 - 2.6) with
 *    stroke limbs hung off a single torso line. Limbs must MEET the body they
 *    belong to — a floating arm reads as a scratch. Two-person icons use two
 *    such figures, kept apart by a clear gap so the pair never blurs into one
 *    blob; those figures are drawn bust-length (no legs) unless the legs carry
 *    the meaning, as in `dance-pair`.
 *  - Keys are kebab-case. Aliases live at the bottom of the file, never as a
 *    duplicated path.
 */

/** Wraps a glyph body in the one and only permitted <svg> shell. */
const svg = (body: string): string =>
  `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" ` +
  `stroke-linecap="round" stroke-linejoin="round">${body}</svg>`;

export const ICONS: Record<string, string> = {
  // ---------------------------------------------------------------- PERSON --
  /** Two figures leaning together, arms banded round each other's backs. */
  embrace: svg(
    '<circle cx="8.4" cy="6.6" r="2.4"/>' +
      '<circle cx="15.6" cy="6.6" r="2.4"/>' +
      '<path d="M8.2 9 L7 17.8"/>' +
      '<path d="M15.8 9 L17 17.8"/>' +
      '<path d="M4.4 14C4.4 10.8 7.2 9.6 12 9.6s7.6 1.2 7.6 4.4"/>',
  ),

  /** Two heads all but touching, shoulders falling away to either side. */
  kiss: svg(
    '<circle cx="8.8" cy="8" r="2.6"/>' +
      '<circle cx="15.2" cy="8" r="2.6"/>' +
      '<path d="M7 9.9 L4.8 17.8"/>' +
      '<path d="M17 9.9 L19.2 17.8"/>',
  ),

  /** An arm bent at the elbow, offered; the other's hand come to rest on it. */
  'offer-arm': svg(
    '<circle cx="7" cy="6.2" r="2.4"/>' +
      '<path d="M7 8.6 L7 17.6"/>' +
      '<path d="M7 11.4 L9.8 13.8 L15.2 13.8"/>' +
      '<circle cx="17.6" cy="7.2" r="2.2"/>' +
      '<path d="M17.6 9.4 L17.6 17.6"/>' +
      '<path d="M17.6 11.8 L14.2 13.8"/>',
  ),

  /** Straight arms out; the other body arched back off its heels. */
  'push-away': svg(
    '<circle cx="6" cy="7.4" r="2.4"/>' +
      '<path d="M6 9.8 L6 18.4"/>' +
      '<path d="M6 11.8 L14.6 12.7"/>' +
      '<path d="M6 13.8 L14.6 13.1"/>' +
      '<path d="M15.2 19.6C14 16 14.8 12.8 17.6 11"/>' +
      '<circle cx="19.6" cy="9.7" r="2.1"/>' +
      '<path d="M15.2 19.6 L13 21.4"/>',
  ),

  /** Folded deep at the waist, head below the hips, one arm hanging free. */
  bow: svg(
    '<circle cx="5.6" cy="15" r="2.6"/>' +
      '<path d="M8.2 14 L15.2 10.6"/>' +
      '<path d="M15.2 10.6 L14.6 21.2"/>' +
      '<path d="M15.2 10.6 L17.6 20.8"/>' +
      '<path d="M10.2 12.7 L9 18.6"/>',
  ),

  /** Skirt gathered in both hands, hem dipping to one side. */
  curtsy: svg(
    '<circle cx="12.4" cy="4.9" r="2.4"/>' +
      '<path d="M12.4 7.3 L12.4 11.8"/>' +
      '<path d="M12.4 9.4 L9.7 13.5"/>' +
      '<path d="M12.4 9.4 L15.1 13.5"/>' +
      '<path d="M12.4 11.8C10.2 13 8 14.9 6.8 19.6"/>' +
      '<path d="M12.4 11.8c2.4 1 4.6 2.8 5 6"/>' +
      '<path d="M6.8 19.6c3.6 1.5 7.4 1 10.6-1.8"/>',
  ),

  /** Two figures mid-step, hands joined overhead. */
  'dance-pair': svg(
    '<circle cx="6.6" cy="5.4" r="2.2"/>' +
      '<path d="M6.6 7.6 L7.6 13.4"/>' +
      '<path d="M7.6 13.4 L4.6 19.8"/>' +
      '<path d="M7.6 13.4 L9.8 19.8"/>' +
      '<circle cx="17.4" cy="5.4" r="2.2"/>' +
      '<path d="M17.4 7.6 L16.4 13.4"/>' +
      '<path d="M16.4 13.4 L19.4 19.8"/>' +
      '<path d="M16.4 13.4 L14.2 19.8"/>' +
      '<path d="M6.9 9.4C8.8 6.6 15.2 6.6 17.1 9.4"/>',
  ),

  // ---------------------------------------------------------------- OBJECT --
  /** Seated on a stool, hand resting toward the knee. */
  sit: svg(
    '<circle cx="9.2" cy="4.8" r="2.4"/>' +
      '<path d="M9.2 7.2 L9.2 13.2"/>' +
      '<path d="M9.2 13.2 L13.8 13.2"/>' +
      '<path d="M13.8 13.2 L14.6 20.6"/>' +
      '<path d="M9.2 10 L12.2 12.4"/>' +
      '<path d="M4.8 14.8 L11.6 14.8"/>' +
      '<path d="M5.8 14.8 L5.2 20.6"/>' +
      '<path d="M10.6 14.8 L11.2 20.6"/>',
  ),

  /** Laid out flat on the bed line. */
  'lie-down': svg(
    '<circle cx="6.4" cy="14" r="2.3"/>' +
      '<path d="M8.7 15.2 L18.6 15.2"/>' +
      '<path d="M3 17.8 L21 17.8"/>' +
      '<path d="M3.8 17.8 L3.8 20.6"/>' +
      '<path d="M20.2 17.8 L20.2 20.6"/>',
  ),

  /** Two laid out flat, sharing the one bed. */
  'lie-beside': svg(
    '<circle cx="6.4" cy="8" r="2"/>' +
      '<path d="M8.4 9 L17.6 9"/>' +
      '<circle cx="6.4" cy="13.2" r="2"/>' +
      '<path d="M8.4 14.2 L17.6 14.2"/>' +
      '<path d="M3 17.4 L21 17.4"/>' +
      '<path d="M3.8 17.4 L3.8 20.4"/>' +
      '<path d="M20.2 17.4 L20.2 20.4"/>',
  ),

  /** Down on one knee, the other foot planted, on the ground line. */
  kneel: svg(
    '<circle cx="9.4" cy="5.2" r="2.4"/>' +
      '<path d="M9.4 7.6 L10 13.8"/>' +
      '<path d="M10 13.8 L13.8 14.8 L14 20.8"/>' +
      '<path d="M10 13.8 L8 20.8 L4.8 20.8"/>' +
      '<path d="M9.8 10.2 L13.2 13.8"/>' +
      '<path d="M3.4 21.6 L20.6 21.6"/>',
  ),

  /** Two hands curled in from either side, held over a flame. */
  warm: svg(
    '<path d="M12 11.6c-1.5 2.6-3.6 3.7-3.6 6.2 0 2.1 1.6 3.8 3.6 3.8s3.6-1.7 3.6-3.8c0-2.5-2.1-3.6-3.6-6.2z"/>' +
      '<path d="M2.2 12.2 L4.6 9.8C6 8.4 7.8 8.8 7.8 10.4 L7.4 12.6"/>' +
      '<path d="M21.8 12.2 L19.4 9.8C18 8.4 16.2 8.8 16.2 10.4 L16.6 12.6"/>',
  ),

  /** Standing to a board, both hands down on the work. */
  work: svg(
    '<circle cx="5.8" cy="5.6" r="2.4"/>' +
      '<path d="M6 8 L6.4 13.8"/>' +
      '<path d="M6.2 10.4 L10.8 13.4"/>' +
      '<path d="M6.4 13.8 L4.8 21.2"/>' +
      '<path d="M6.4 13.8 L8.2 21.2"/>' +
      '<path d="M9 14.6 L21.4 14.6"/>' +
      '<path d="M11.6 14.6 L11.6 21"/>' +
      '<path d="M19.8 14.6 L19.8 21"/>',
  ),

  /** A plain open eye. */
  gaze: svg(
    '<path d="M2.4 12C4.6 7.9 8.1 5.9 12 5.9s7.4 2 9.6 6.1c-2.2 4.1-5.7 6.1-9.6 6.1S4.6 16.1 2.4 12z"/>' +
      '<circle cx="12" cy="12" r="2.7"/>',
  ),

  /** Candle burning in its dish. */
  'light-candle': svg(
    '<path d="M12 5c1.6 1.9 2.4 3.1 2.4 4.3 0 1.3-1.1 2.4-2.4 2.4S9.6 10.6 9.6 9.3c0-1.2.8-2.4 2.4-4.3z"/>' +
      '<path d="M12 11.7 L12 13.2"/>' +
      '<path d="M9.2 19 L9.2 13.2 L14.8 13.2 L14.8 19"/>' +
      '<path d="M6.8 20.6c1.6-1.2 3.2-1.6 5.2-1.6s3.6.4 5.2 1.6"/>',
  ),

  /** The same candle put out — a wisp where the flame was. */
  snuff: svg(
    '<path d="M12 11.6c2.2-1.8-2.2-3.6 0-5.4 1.6-1.3.4-2.4-.6-3"/>' +
      '<path d="M12 11.6 L12 13.2"/>' +
      '<path d="M9.2 19 L9.2 13.2 L14.8 13.2 L14.8 19"/>' +
      '<path d="M6.8 20.6c1.6-1.2 3.2-1.6 5.2-1.6s3.6.4 5.2 1.6"/>',
  ),

  /** Bowl with the spoon standing out of it. */
  eat: svg(
    '<path d="M3.4 12.8 L16.6 12.8"/>' +
      '<path d="M3.4 12.8a7 7 0 0 0 13.2 0"/>' +
      '<path d="M17 11.4 L19.6 6.5"/>' +
      '<circle cx="20.2" cy="4.8" r="1.9"/>',
  ),

  /** A goblet tipped to the lip. */
  drink: svg(
    '<path d="M7.6 7.7 L15.4 9.8"/>' +
      '<path d="M7.6 7.7C7.4 11.4 8.2 14 9.8 15.2c2.6-.2 5-2 5.6-5.4"/>' +
      '<path d="M9.8 15.2 L8.6 19.6"/>' +
      '<path d="M5.5 18.8 L11.7 20.4"/>',
  ),

  // ------------------------------------------------------------------ SELF --
  /** Upright, arms at the sides. */
  stand: svg(
    '<circle cx="12" cy="4.8" r="2.6"/>' +
      '<path d="M12 7.4 L12 14.6"/>' +
      '<path d="M12 9.6 L9 13.4"/>' +
      '<path d="M12 9.6 L15 13.4"/>' +
      '<path d="M12 14.6 L9.4 21.2"/>' +
      '<path d="M12 14.6 L14.6 21.2"/>',
  ),

  /** Arms thrown high and wide. */
  stretch: svg(
    '<circle cx="12" cy="7.2" r="2.4"/>' +
      '<path d="M12 9.6 L12 16.2"/>' +
      '<path d="M12 11.2C10 10 8 8.2 6.6 5.2"/>' +
      '<path d="M12 11.2c2-1.2 4-3 5.4-6"/>' +
      '<path d="M12 16.2 L9.2 21.6"/>' +
      '<path d="M12 16.2 L14.8 21.6"/>',
  ),

  /** One figure mid-step, arms flung open. */
  'dance-solo': svg(
    '<circle cx="12.8" cy="4.8" r="2.4"/>' +
      '<path d="M12.4 7.2 L11.2 13.8"/>' +
      '<path d="M11.9 10 L16.8 7.2"/>' +
      '<path d="M11.7 11.2 L7.2 13.4"/>' +
      '<path d="M11.2 13.8 L8.4 20.8"/>' +
      '<path d="M11.2 13.8 L14.8 15.8 L14 21"/>',
  ),

  /** Knelt, head bowed, hands raised and joined before the face. */
  pray: svg(
    '<circle cx="9.4" cy="6.4" r="2.4"/>' +
      '<path d="M10 8.8 L10.8 14.4"/>' +
      '<path d="M10.35 11.2 L13.2 8.4 L10.55 12.4"/>' +
      '<path d="M10.8 14.4 L13.8 20.9 L7.4 20.9"/>',
  ),

  // ---------------------------------------------------------------- CHROME --
  /** Back one ring of the wheel. */
  back: svg('<path d="M14.6 4.8 L7.4 12 L14.6 19.2"/>'),

  /** More beyond this ring. */
  more: svg(
    '<circle cx="5.6" cy="12" r="1.15"/>' +
      '<circle cx="12" cy="12" r="1.15"/>' +
      '<circle cx="18.4" cy="12" r="1.15"/>',
  ),

  /** This will not end well. */
  warn: svg(
    '<path d="M12 4.2 L21.4 20.4 L2.6 20.4 Z"/>' +
      '<path d="M12 10 L12 14.6"/>' +
      '<path d="M12 17.4 l0 .01"/>',
  ),

  // ----------------------------------------------------------------- FOLIO --
  // The parley folio (parley-ui): the drawer's tabs, the state strip, the
  // chips and the frame's own ornaments. Same shell, same stroke rules.

  /** A quill, nib down-left: whom you are addressing. */
  quill: svg(
    '<path d="M4 20 L14 10"/>' +
      '<path d="M14 10C16 4 20 3 21 3c0 1-1 5-7 7z"/>' +
      '<path d="M4 20 L6 16"/>',
  ),

  /** An open hand, fingers up — the Do tab. */
  hand: svg(
    '<path d="M8 12V5a1.5 1.5 0 0 1 3 0v6"/>' +
      '<path d="M11 10V3.5a1.5 1.5 0 0 1 3 0V11"/>' +
      '<path d="M14 10V5a1.5 1.5 0 0 1 3 0v8c0 5-3 8-6 8s-5-2-6-5l-1.5-3.5A1.5 1.5 0 0 1 6 11l2 2"/>',
  ),

  /** A plain face, smiling — the Emote tab. */
  face: svg(
    '<circle cx="12" cy="12" r="9"/>' +
      '<path d="M8 14c1.5 2.5 6.5 2.5 8 0"/>' +
      '<path d="M9 9.5 L9.1 9.5"/>' +
      '<path d="M15 9.5 L15.1 9.5"/>',
  ),

  /** A heart — the Offer tab, and the intimate bind's divider. */
  heart: svg(
    '<path d="M12 20C5 15 3 11.5 3 8.5a4.5 4.5 0 0 1 9-2 4.5 4.5 0 0 1 9 2c0 3-2 6.5-9 11.5z"/>',
  ),

  /** A die showing three — the Attempt tab. */
  die: svg(
    '<path d="M7 4 H17 A3 3 0 0 1 20 7 V17 A3 3 0 0 1 17 20 H7 A3 3 0 0 1 4 17 V7 A3 3 0 0 1 7 4 Z"/>' +
      '<circle cx="9" cy="9" r="0.9"/>' +
      '<circle cx="12" cy="12" r="0.9"/>' +
      '<circle cx="15" cy="15" r="0.9"/>',
  ),

  /** A sceptre, orb-headed — the Command tab. */
  sceptre: svg(
    '<path d="M12 21 L12 9"/>' +
      '<path d="M9 6 L12 3 L15 6 L12 9 Z"/>' +
      '<path d="M8 13 L16 13"/>',
  ),

  /** A speech scroll with three stops — the Voice tab, speaking plainly. */
  voice: svg(
    '<path d="M4 5 H20 V16 H11 L7 20 V16 H4 Z"/>' +
      '<path d="M8 10.5 L8.1 10.5"/>' +
      '<path d="M12 10.5 L12.1 10.5"/>' +
      '<path d="M16 10.5 L16.1 10.5"/>',
  ),

  /** The same scroll, the words drawn down to one low line — a whisper. */
  'voice-whisper': svg(
    '<path d="M4 5 H20 V16 H11 L7 20 V16 H4 Z"/>' +
      '<path d="M9 10.5 L15 10.5"/>',
  ),

  /** A paper dart — the wax seal's Send. */
  send: svg('<path d="M4 12 L20 4 L14 20 L11 13 Z"/>'),

  /** An arrow up — rise from where you are. */
  rise: svg(
    '<path d="M12 20 L12 5"/>' +
      '<path d="M6 11 L12 5 L18 11"/>',
  ),

  /** A chair in profile — the state strip's seated body. */
  chair: svg(
    '<path d="M6 21 V13 H18 V21"/>' +
      '<path d="M6 13 V5"/>' +
      '<path d="M18 13 V9"/>' +
      '<path d="M6 9 H18"/>',
  ),

  /** A post on its foot — a body standing. */
  post: svg(
    '<path d="M12 3 L12 21"/>' +
      '<path d="M8 21 L16 21"/>' +
      '<path d="M9 7 L15 7"/>',
  ),

  /** A door ajar — at the threshold; also the Leave-us command. */
  door: svg(
    '<path d="M5 21 V4 H15 V21"/>' +
      '<path d="M15 12 L19 12"/>' +
      '<path d="M11 12 L12 12"/>',
  ),

  /** A door with a way out drawn through it — Leave us. */
  'leave-us': svg(
    '<path d="M4 21 V4 H13 V21"/>' +
      '<path d="M9 12 L21 12"/>' +
      '<path d="M17.5 8.5 L21 12 L17.5 15.5"/>',
  ),

  /** A cupped hand drawing something in — Fetch. */
  fetch: svg(
    '<path d="M3 12 L14 12"/>' +
      '<path d="M10.5 8.5 L14 12 L10.5 15.5"/>' +
      '<path d="M17 6 C20 8 20 16 17 18"/>',
  ),

  /** A road to a marked place — Go to. */
  'go-to': svg(
    '<path d="M4 20C8 18 8 13 12 12s4-5 8-6"/>' +
      '<path d="M18 3.6 L20 6 L17.6 8"/>' +
      '<circle cx="4.5" cy="19.6" r="1.1"/>',
  ),

  /** Two steps, one behind the other — Follow me. */
  'follow-me': svg(
    '<circle cx="8" cy="6" r="2.2"/>' +
      '<path d="M8 8.2 L8 15 L6 20.6"/>' +
      '<path d="M8 15 L10.4 20.6"/>' +
      '<path d="M8 10.8 L11.8 9"/>' +
      '<path d="M14 12 L20 12"/>' +
      '<path d="M17.4 9.4 L20 12 L17.4 14.6"/>',
  ),

  /** An open palm laid flat — As you were. */
  'as-you-were': svg(
    '<path d="M3 15 H15 C18 15 20 13.5 20 11.5 V11"/>' +
      '<path d="M7 15 V11.5 H18"/>' +
      '<path d="M3 19 L21 19"/>',
  ),

  /** A figure hand-in-hand with another. */
  'hold-hands': svg(
    '<circle cx="6.4" cy="5.6" r="2.2"/>' +
      '<path d="M6.4 7.8 L6.4 15.4"/>' +
      '<path d="M6.4 15.4 L4.8 20.8"/>' +
      '<path d="M6.4 15.4 L8 20.8"/>' +
      '<circle cx="17.6" cy="5.6" r="2.2"/>' +
      '<path d="M17.6 7.8 L17.6 15.4"/>' +
      '<path d="M17.6 15.4 L16 20.8"/>' +
      '<path d="M17.6 15.4 L19.2 20.8"/>' +
      '<path d="M6.4 10.2 L10.6 13.2 L13.4 13.2 L17.6 10.2"/>',
  ),

  /** A light touch of lips — the peck. */
  peck: svg(
    '<path d="M4 12C6 9.6 8.6 9 12 11c3.4-2 6-1.4 8 1-2 2.6-4.8 3.6-8 3.6S6 14.6 4 12z"/>' +
      '<path d="M4 12 L20 12"/>',
  ),

  /** A door drawn shut on two — lie with. */
  'lie-with': svg(
    '<circle cx="6.4" cy="9.6" r="2"/>' +
      '<circle cx="10.6" cy="9.6" r="2"/>' +
      '<path d="M8.4 12.8 C12 11.4 16 11.4 21 12.8"/>' +
      '<path d="M3 16.8 L21 16.8"/>' +
      '<path d="M3.8 16.8 L3.8 20.2"/>' +
      '<path d="M20.2 16.8 L20.2 20.2"/>',
  ),

  /** Two arcs drawing apart — let go of a held pose. */
  'let-go': svg(
    '<path d="M9 5C5 7.6 5 16.4 9 19"/>' +
      '<path d="M15 5c4 2.6 4 11.4 0 14"/>' +
      '<path d="M3 12 L6.4 12"/>' +
      '<path d="M17.6 12 L21 12"/>',
  ),

  /** Two beds' worth, side by side — an offer to share a place. */
  'bed-pair': svg(
    '<path d="M3 18 L21 18"/>' +
      '<path d="M4 18 V12 H11 V18"/>' +
      '<path d="M13 18 V12 H20 V18"/>' +
      '<path d="M4 12 L4 8"/>',
  ),

  // Attempt tiles: the challenge types (db/challenge.py CHALLENGE_RULES).
  /** Two scrolls of speech — persuade. */
  persuade: svg(
    '<path d="M4 6 H16 V14 H9 L5 18 V14 H4 Z"/>' +
      '<path d="M16 9 H20 V17 H19 V20 L16 17"/>',
  ),
  /** A rose on its stem — seduce. */
  seduce: svg(
    '<path d="M12 7C10 3 5 4 6 8c1 3 6 3 6 3s5 0 6-3c1-4-4-5-6-1z"/>' +
      '<path d="M12 11 L12 21"/>' +
      '<path d="M12 16c-2-2-4-1.6-5 0"/>',
  ),
  /** A mask on its ribbons — deceive. */
  deceive: svg(
    '<path d="M4 9c0-3 3-4 8-4s8 1 8 4c0 4-3 6-8 6s-8-2-8-6z"/>' +
      '<path d="M8 9 L9 9"/>' +
      '<path d="M15 9 L16 9"/>' +
      '<path d="M9 15 L8 19"/>' +
      '<path d="M15 15 L16 19"/>',
  ),
  /** A key — pry a secret loose. */
  pry: svg(
    '<circle cx="9" cy="9" r="4"/>' +
      '<path d="M12 12 L20 20"/>' +
      '<path d="M17 17 L19 15"/>' +
      '<path d="M15 15 L16.5 13.5"/>',
  ),
  /** A clenched fist raised — intimidate. */
  intimidate: svg(
    '<path d="M7 11 V7.5a1.5 1.5 0 0 1 3 0V10"/>' +
      '<path d="M10 9.5V7a1.5 1.5 0 0 1 3 0v3"/>' +
      '<path d="M13 9.5V7.5a1.5 1.5 0 0 1 3 0V12c0 3.5-2 6-5 6s-4-2-4-4v-3a1.5 1.5 0 0 1 3 0"/>' +
      '<path d="M9 21 L13 21"/>',
  ),
  /** A purse drawn tight at the neck — bribe. */
  bribe: svg(
    '<path d="M9 6 L15 6"/>' +
      '<path d="M9 6C5 9 4 13 5 16c1 3 4 4 7 4s6-1 7-4c1-3 0-7-4-10"/>' +
      '<path d="M10 3.6 L12 6 L14 3.6"/>' +
      '<path d="M12 11 L12 16"/>',
  ),
  /** A balance with its two pans — haggle. */
  haggle: svg(
    '<path d="M12 4 L12 20"/>' +
      '<path d="M8 20 L16 20"/>' +
      '<path d="M5 7 L19 7"/>' +
      '<path d="M5 7 L3 13 H7 Z"/>' +
      '<path d="M19 7 L17 13 H21 Z"/>',
  ),
  /** A dagger, point down — lay violent hands on. */
  violence: svg(
    '<path d="M12 3.4 L12 7"/>' +
      '<path d="M10.8 3.4 L13.2 3.4"/>' +
      '<path d="M8 7 L16 7"/>' +
      '<path d="M10.4 7 L10.4 16 L12 20 L13.6 16 L13.6 7"/>',
  ),
  /** A bent arm, braced — overpower. */
  overpower: svg(
    '<path d="M4 18 H11 C15 18 18 15.5 18 11.5 V9"/>' +
      '<path d="M15.5 9 A2.5 2.5 0 1 1 20.5 9"/>' +
      '<path d="M4 14 H10 C12.5 14 14 12.6 14 10.6"/>',
  ),
  /** A swerving path — outmanoeuvre. */
  outmanoeuvre: svg(
    '<path d="M4 20C4 14 12 16 12 10S20 6 20 4"/>' +
      '<path d="M16.6 3.6 L20 4 L19.6 7.4"/>',
  ),
  /** A hood drawn low — act unseen. */
  sneak: svg(
    '<path d="M5 20C5 10 8 4 12 4s7 6 7 16"/>' +
      '<path d="M9 13c1 1.4 5 1.4 6 0"/>',
  ),

  // Emote tiles: faces and small bodies.
  /** A laughing face, eyes creased. */
  laugh: svg(
    '<circle cx="12" cy="12" r="9"/>' +
      '<path d="M7.6 13.6c1 3.6 7.8 3.6 8.8 0z"/>' +
      '<path d="M8 9.6 L10 9"/>' +
      '<path d="M16 9.6 L14 9"/>',
  ),
  /** A face, a wide mouth showing its teeth — a grin. */
  grin: svg(
    '<circle cx="12" cy="12" r="9"/>' +
      '<path d="M7 13h10c-.6 3-2.6 4.4-5 4.4S7.6 16 7 13z"/>' +
      '<path d="M7.6 15h8.8"/>' +
      '<path d="M9 9.5 L9.1 9.5"/>' +
      '<path d="M15 9.5 L15.1 9.5"/>',
  ),
  /** A face with a long breath leaving it. */
  sigh: svg(
    '<circle cx="11" cy="12" r="8"/>' +
      '<path d="M8 10 L9.6 10"/>' +
      '<path d="M12.4 10 L14 10"/>' +
      '<path d="M10 15 L12 15"/>' +
      '<path d="M16 16c2 0 3 1 5 1"/>',
  ),
  /** A face, a tear under one eye. */
  weep: svg(
    '<circle cx="12" cy="12" r="9"/>' +
      '<path d="M8.6 16.4c1.6-1.8 5.2-1.8 6.8 0"/>' +
      '<path d="M8.4 9.6 L10 9.6"/>' +
      '<path d="M14 9.6 L15.6 9.6"/>' +
      '<path d="M9.2 11.6c-.6 1-.6 1.8 0 2.2.6-.4.6-1.2 0-2.2z"/>',
  ),
  /** A face, the mouth turned down. */
  /** A face, one eye shut and the smile lopsided — a wink. */
  wink: svg(
    '<circle cx="12" cy="12" r="9"/>' +
      '<path d="M8.5 14.5c1.8 2 5.2 2 7.5-.5"/>' +
      '<path d="M9 9.5 L9.1 9.5"/>' +
      '<path d="M13.6 9.8c.8-.6 2-.6 2.8 0"/>',
  ),
  frown: svg(
    '<circle cx="12" cy="12" r="9"/>' +
      '<path d="M8.4 16c1.6-2 5.6-2 7.2 0"/>' +
      '<path d="M9 9.5 L9.1 9.5"/>' +
      '<path d="M15 9.5 L15.1 9.5"/>',
  ),
  /** A face, brows drawn hard — a glare. */
  glare: svg(
    '<circle cx="12" cy="12" r="9"/>' +
      '<path d="M7.6 8.4 L10.4 9.8"/>' +
      '<path d="M16.4 8.4 L13.6 9.8"/>' +
      '<path d="M9 15.6 L15 15.6"/>',
  ),
  /** A head tipped forward, the chin dropping — a nod. */
  nod: svg(
    '<circle cx="12" cy="9" r="5"/>' +
      '<path d="M12 14 L12 21"/>' +
      '<path d="M4 6 C4 9 5 11 7 12"/>' +
      '<path d="M5.4 12.2 L7 12 L6.8 10.4"/>',
  ),
  /** Shoulders up, palms turned out. */
  shrug: svg(
    '<circle cx="12" cy="7" r="2.6"/>' +
      '<path d="M12 9.6 L12 20"/>' +
      '<path d="M12 12 L8 10.6 L5 13"/>' +
      '<path d="M12 12 L16 10.6 L19 13"/>',
  ),
  /** A face, cheeks marked — a blush. */
  blush: svg(
    '<circle cx="12" cy="12" r="9"/>' +
      '<path d="M9.6 15c1.2.8 3.6.8 4.8 0"/>' +
      '<path d="M6.6 12.6 L8.4 12"/>' +
      '<path d="M15.6 12 L17.4 12.6"/>' +
      '<path d="M9 9.5 L9.1 9.5"/>' +
      '<path d="M15 9.5 L15.1 9.5"/>',
  ),

  // Ornaments of the frame.
  /** A lozenge with a pip — the title's divider. */
  lozenge: svg(
    '<path d="M12 2 L22 12 L12 22 L2 12 Z"/>' +
      '<circle cx="12" cy="12" r="2.4"/>',
  ),
  /** The frame's corner: two ruled arcs and a pip. */
  flourish: svg(
    '<path d="M1.4 22.6 V7.1 Q1.4 1.4 7.1 1.4 H22.6"/>' +
      '<path d="M5.6 22.6 V9.9 Q5.6 5.6 9.9 5.6 H22.6"/>' +
      '<circle cx="9.9" cy="9.9" r="1.2"/>',
  ),
  /** A scroll half-unrolled — open their dossier. */
  scroll: svg(
    '<path d="M7 4 H18 V17"/>' +
      '<path d="M7 4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h11a2 2 0 0 0 0-4H7"/>' +
      '<path d="M9 8 L15 8"/>' +
      '<path d="M9 11 L15 11"/>',
  ),
  // ------------------------------------------------------------- WARDROBE --
  /** A tunic, laid flat — put clothes on (the Dress tile). */
  dress: svg('<path d="M9 3 L12 5 L15 3 L20 6 L18 10 L16 9 V21 H8 V9 L6 10 L4 6 Z"/>'),
  /** The tunic lifted off over the head — Undress. */
  undress: svg(
    '<path d="M9 8 L12 10 L15 8 L20 11 L18 15 L16 14 V22 H8 V14 L6 15 L4 11 Z"/>' +
      '<path d="M12 6 V1.5"/>' +
      '<path d="M10 3.5 L12 1.5 L14 3.5"/>',
  ),
  /** The tunic with a turning-back arc — Dress again. */
  redress: svg(
    '<path d="M9 8 L12 10 L15 8 L20 11 L18 15 L16 14 V22 H8 V14 L6 15 L4 11 Z"/>' +
      '<path d="M5 5 A4.5 4.5 0 0 1 13 3"/>' +
      '<path d="M5 2 V5 H8"/>',
  ),

  // ------------------------------------------------- THE MARGINS (the HUD) --
  /** A gabled house, its door shut — My House. */
  house: svg(
    '<path d="M3 11.5 L12 4 L21 11.5"/>' +
      '<path d="M5.5 10 V20 H18.5 V10"/>' +
      '<path d="M10 20 V14.5 H14 V20"/>',
  ),
  /** Three heads at a board — the Council. */
  council: svg(
    '<path d="M3 14.5 H21"/>' +
      '<path d="M5.5 14.5 V20"/>' +
      '<path d="M18.5 14.5 V20"/>' +
      '<circle cx="7" cy="9.5" r="2.2"/>' +
      '<circle cx="12" cy="8.2" r="2.2"/>' +
      '<circle cx="17" cy="9.5" r="2.2"/>',
  ),
  /** The high seat on its dais — the Court. */
  court: svg(
    '<path d="M7.5 19 V9.5 a4.5 4.5 0 0 1 9 0 V19"/>' +
      '<path d="M4.5 19 H19.5"/>' +
      '<path d="M4.5 21.5 H19.5"/>' +
      '<path d="M9.5 13.5 H14.5"/>',
  ),
  /** Two souls side by side — those you know. */
  known: svg(
    '<circle cx="7.8" cy="7" r="2.4"/>' +
      '<circle cx="16.2" cy="7" r="2.4"/>' +
      '<path d="M3 19.5 C3 14 5.6 12.2 7.8 12.2 S12.6 14 12.6 19.5"/>' +
      '<path d="M11.4 19.5 C11.4 14 14 12.2 16.2 12.2 S21 14 21 19.5"/>',
  ),
  /** A crown of five points — the Realms. */
  realms: svg(
    '<path d="M4.5 18.5 L3.2 7.5 L8.2 11.8 L12 5.5 L15.8 11.8 L20.8 7.5 L19.5 18.5 Z"/>' +
      '<path d="M4.5 15.5 H19.5"/>',
  ),
  /** Two blades crossed at the guard — the Wars. */
  war: svg(
    '<path d="M4.5 4.5 L19.5 19.5"/>' +
      '<path d="M19.5 4.5 L4.5 19.5"/>' +
      '<path d="M3.2 16.6 L7.4 20.8"/>' +
      '<path d="M20.8 16.6 L16.6 20.8"/>',
  ),
  /** An open book — the Journal. */
  journal: svg(
    '<path d="M12 6.4 C10 4.8 7.2 4.6 3.5 5.6 V19 C7.2 18 10 18.2 12 19.6 C14 18.2 16.8 18 20.5 19 V5.6 C16.8 4.6 14 4.8 12 6.4 Z"/>' +
      '<path d="M12 6.4 V19.6"/>',
  ),
  /** A bag on its strap — the Satchel. */
  satchel: svg(
    '<path d="M4 9.5 H20 V19 a2 2 0 0 1-2 2 H6 a2 2 0 0 1-2-2 Z"/>' +
      '<path d="M9 9.5 V7.5 a3 3 0 0 1 6 0 V9.5"/>' +
      '<path d="M4 13.5 H20"/>',
  ),
  /** A strongbox with a hasp — the Coffers. */
  coffers: svg(
    '<path d="M3 10.5 a4 4 0 0 1 4-4 H17 a4 4 0 0 1 4 4 V19.5 H3 Z"/>' +
      '<path d="M3 12.5 H21"/>' +
      '<path d="M10.8 12.5 V15.5 H13.2 V12.5"/>',
  ),
  /** A mallet, raised — the Moot. */
  moot: svg(
    '<path d="M4 20 L11.5 12.5"/>' +
      '<path d="M9.4 7.4 L13.2 3.6 L20.4 10.8 L16.6 14.6 Z"/>' +
      '<path d="M8 11 L13 16"/>',
  ),
  /** A reticle — find me. */
  'find-me': svg(
    '<circle cx="12" cy="12" r="5.5"/>' +
      '<path d="M12 3 V6.5"/>' +
      '<path d="M12 17.5 V21"/>' +
      '<path d="M3 12 H6.5"/>' +
      '<path d="M17.5 12 H21"/>' +
      '<circle cx="12" cy="12" r="1"/>',
  ),
  /** A crenellated tower — your keep. */
  keep: svg(
    '<path d="M7 21 V5 H9.4 V7.4 H11 V5 H13 V7.4 H14.6 V5 H17 V21"/>' +
      '<path d="M10.6 21 V15.5 H13.4 V21"/>' +
      '<path d="M4 21 H20"/>',
  ),
  /** A lantern with its flame — the light in hand. */
  lantern: svg(
    '<path d="M8 7.5 H16 L15 18.5 H9 Z"/>' +
      '<path d="M10 7.5 V5 H14 V7.5"/>' +
      '<path d="M12 5 V2.5"/>' +
      '<path d="M12 10.5 c1.3 1.4 1.3 3.2 0 4.4 c-1.3-1.2-1.3-3 0-4.4 Z"/>',
  ),
  /** A drawstring purse — the coin. */
  purse: svg(
    '<path d="M8 8.5 C5 10.5 4 13.5 4 16.5 a4 4 0 0 0 4 4 H16 a4 4 0 0 0 4-4 C20 13.5 19 10.5 16 8.5 Z"/>' +
      '<path d="M8 8.5 H16"/>' +
      '<path d="M9.5 8.5 L8.5 4.5 H15.5 L14.5 8.5"/>',
  ),
  /** A map, folded in thirds — the atlas. */
  map: svg(
    '<path d="M3 6 L9 4 L15 6 L21 4 V18 L15 20 L9 18 L3 20 Z"/>' +
      '<path d="M9 4 V18"/>' +
      '<path d="M15 6 V20"/>',
  ),
  /** A key — the map's key. */
  'map-key': svg(
    '<circle cx="7.5" cy="12" r="3.5"/>' +
      '<path d="M11 12 H21"/>' +
      '<path d="M18.5 12 V15.5"/>' +
      '<path d="M15.5 12 V14.5"/>',
  ),
  /** A keycap — the controls. */
  controls: svg(
    '<path d="M5 7 H19 a2 2 0 0 1 2 2 V17 a2 2 0 0 1-2 2 H5 a2 2 0 0 1-2-2 V9 a2 2 0 0 1 2-2 Z"/>' +
      '<path d="M7 11 H7.2"/>' +
      '<path d="M11 11 H11.2"/>' +
      '<path d="M15 11 H15.2"/>' +
      '<path d="M8 15 H16"/>',
  ),
  /** A chevron over a floor line — the storey above. */
  'floor-up': svg('<path d="M6.5 13.5 L12 8 L17.5 13.5"/><path d="M6.5 18.5 H17.5"/>'),
  /** A chevron under a floor line — the storey below. */
  'floor-down': svg('<path d="M6.5 10.5 L12 16 L17.5 10.5"/><path d="M6.5 5.5 H17.5"/>'),
  /** A room seen from above a corner, every wall standing — Walls Up. */
  'walls-up': svg(
    '<path d="M4 8 L12 4 L20 8 L12 12 Z"/>' +
      '<path d="M4 8 V16 L12 20 L20 16 V8"/>' +
      '<path d="M12 12 V20"/>',
  ),
  /** The same room, its two near walls cut to a stub — the Cutaway. */
  'walls-cut': svg(
    '<path d="M4 16 V8 L12 4 L20 8 V16"/>' +
      '<path d="M12 4 V12 M4 16 L12 12 L20 16"/>' +
      '<path d="M4 14 L12 18 L20 14 M4 16 L12 20 L20 16 M12 18 V20"/>',
  ),
  /** The room with every wall at its sill — Walls Down. */
  'walls-down': svg(
    '<path d="M4 14 L12 10 L20 14 L12 18 Z"/>' +
      '<path d="M4 14 V16 L12 20 L20 16 V14"/>' +
      '<path d="M12 18 V20"/>',
  ),
  /** A watch with its crown — a minute. */
  minute: svg(
    '<circle cx="12" cy="13" r="7"/>' +
      '<path d="M12 13 V9.5"/>' +
      '<path d="M12 13 L14.8 14.8"/>' +
      '<path d="M10 3 H14"/>' +
      '<path d="M12 3 V6"/>',
  ),
  /** An hourglass — Wait. */
  wait: svg(
    '<path d="M6 3 H18"/>' +
      '<path d="M6 21 H18"/>' +
      '<path d="M7.5 3 C7.5 9 12 10 12 12 C12 14 7.5 15 7.5 21"/>' +
      '<path d="M16.5 3 C16.5 9 12 10 12 12 C12 14 16.5 15 16.5 21"/>',
  ),
  /** A crescent moon — Sneak, and Retire for the night. */
  moon: svg('<path d="M14.5 3.5 A8.5 8.5 0 1 0 20.5 14.5 A7 7 0 0 1 14.5 3.5 Z"/>'),
  /** An eye — the cinematic view, at eye level. */
  cinema: svg(
    '<path d="M2.5 12 C6 6.2 18 6.2 21.5 12 C18 17.8 6 17.8 2.5 12 Z"/>' +
      '<circle cx="12" cy="12" r="3"/>',
  ),
  /** The sun — a clear sky. */
  sun: svg(
    '<circle cx="12" cy="12" r="4"/>' +
      '<path d="M12 2.5 V5"/>' +
      '<path d="M12 19 V21.5"/>' +
      '<path d="M2.5 12 H5"/>' +
      '<path d="M19 12 H21.5"/>' +
      '<path d="M5.3 5.3 L7 7"/>' +
      '<path d="M17 17 L18.7 18.7"/>' +
      '<path d="M18.7 5.3 L17 7"/>' +
      '<path d="M7 17 L5.3 18.7"/>',
  ),
  /** A cloud — overcast. */
  cloud: svg(
    '<path d="M7 18 H17 a4 4 0 0 0 0.4-8 a5.5 5.5 0 0 0-10.6 1.4 A3.3 3.3 0 0 0 7 18 Z"/>',
  ),
  /** A cloud, raining. */
  rain: svg(
    '<path d="M7 15 H17 a3.5 3.5 0 0 0 0.3-7 a5 5 0 0 0-9.6 1.2 A2.9 2.9 0 0 0 7 15 Z"/>' +
      '<path d="M8.5 18 L7.5 21"/>' +
      '<path d="M12.5 18 L11.5 21"/>' +
      '<path d="M16.5 18 L15.5 21"/>',
  ),
  /** A cloud, snowing. */
  snow: svg(
    '<path d="M7 15 H17 a3.5 3.5 0 0 0 0.3-7 a5 5 0 0 0-9.6 1.2 A2.9 2.9 0 0 0 7 15 Z"/>' +
      '<path d="M8 19.5 H8.2"/>' +
      '<path d="M12 19.5 H12.2"/>' +
      '<path d="M16 19.5 H16.2"/>',
  ),
  /** An arrow on the road — travel. */
  travel: svg('<path d="M4 12 H19"/><path d="M14 7 L19 12 L14 17"/>'),
  /** Two arrows — hasten. */
  hasten: svg('<path d="M3.5 7 L9 12 L3.5 17"/><path d="M11 7 L16.5 12 L11 17"/><path d="M18 7 V17"/>'),
  /** Two footprints — following. */
  follow: svg(
    '<path d="M7.5 4.5 c2.2 0 3 2.4 2.6 5 c-0.3 1.8-1.2 3-2.6 3 s-2.3-1.2-2.6-3 C4.5 6.9 5.3 4.5 7.5 4.5 Z"/>' +
      '<path d="M6 14.5 h3 v1.5 a1.5 1.5 0 0 1-3 0 Z"/>' +
      '<path d="M16.5 10.5 c2.2 0 3 2.4 2.6 5 c-0.3 1.8-1.2 3-2.6 3 s-2.3-1.2-2.6-3 c-0.4-2.6 0.4-5 2.6-5 Z"/>' +
      '<path d="M15 20 h3 v1 a1.5 1.5 0 0 1-3 0 Z"/>',
  ),
  /** A candle — your page. */
  page: svg(
    '<path d="M9 10 H15 V21 H9 Z"/>' +
      '<path d="M12 10 V7"/>' +
      '<path d="M12 2.5 c1.1 1.3 1.1 2.7 0 3.8 c-1.1-1.1-1.1-2.5 0-3.8 Z"/>',
  ),
  /** A pennon on its staff — the muster. */
  banner: svg('<path d="M6 21 V3"/><path d="M6 4 H18 L15 8 L18 12 H6"/>'),
  /** A square — halt. */
  halt: svg('<path d="M6 6 H18 V18 H6 Z"/>'),
  /** A tent — a night under the stars. */
  camp: svg(
    '<path d="M3.5 18.5 L12 5.5 L20.5 18.5"/>' +
      '<path d="M9.2 18.5 L12 14 L14.8 18.5"/>' +
      '<path d="M1.5 18.5 H22.5"/>',
  ),
  /** A bed — a night at an inn. */
  inn: svg(
    '<path d="M3 18 V9"/>' +
      '<path d="M3 15 H21 V18"/>' +
      '<path d="M3 12 H9 V15"/>' +
      '<path d="M9 12 H18 a3 3 0 0 1 3 3"/>' +
      '<path d="M3 18 H21"/>',
  ),
  /** A pennant — arrival. */
  arrive: svg('<path d="M6 21 V3"/><path d="M6 4 H19 L16 8 L19 12 H6"/>'),
  /** Two roofs — a settlement on the road. */
  hamlet: svg(
    '<path d="M3 20 V11 L8 6.5 L13 11 V20"/>' +
      '<path d="M13 14 L17 10.5 L21 14 V20"/>' +
      '<path d="M3 20 H21"/>',
  ),
  /** A small town: a church tower and spire between two gabled houses — the Towns book. */
  town: svg(
    '<path d="M9.5 20.5 V9 L12 3.5 L14.5 9 V20.5"/>' +
      '<path d="M9.5 9 H14.5"/>' +
      '<path d="M12 11.5 V13"/>' +
      '<path d="M11 20.5 V17.6 a1 1 0 0 1 2 0 V20.5"/>' +
      '<path d="M3.5 20.5 V14.5 L6.5 11.5 L9.5 14.5"/>' +
      '<path d="M14.5 15 L17.5 12 L20.5 15 V20.5"/>' +
      '<path d="M2.5 20.5 H21.5"/>',
  ),
  /** Two blades crossed — an encounter on the road. */
  swords: svg(
    '<path d="M5 4 L16.5 15.5"/>' +
      '<path d="M19 4 L7.5 15.5"/>' +
      '<path d="M14.5 13.5 L18 17"/>' +
      '<path d="M9.5 13.5 L6 17"/>' +
      '<path d="M16.5 19 L19.5 16"/>' +
      '<path d="M7.5 19 L4.5 16"/>',
  ),
  /** A folded letter, sealed — read a letter. */
  letter: svg(
    '<path d="M3.5 6.5 H20.5 V18 H3.5 Z"/>' +
      '<path d="M3.5 7 L12 13.2 L20.5 7"/>',
  ),
  /** A chevron pointing left — fold. */
  'chevron-left': svg('<path d="M14.5 6 L8.5 12 L14.5 18"/>'),
  /** A chevron pointing right — unfold. */
  'chevron-right': svg('<path d="M9.5 6 L15.5 12 L9.5 18"/>'),
  /** A chevron pointing up — fold away upward / close a drawer. */
  'chevron-up': svg('<path d="M6 14.5 L12 8.5 L18 14.5"/>'),
  /** A chevron pointing down — open. */
  'chevron-down': svg('<path d="M6 9.5 L12 15.5 L18 9.5"/>'),
};

// -- GOODS (scarcity, 10-25): one glyph per econ_catalog good, named 'good-<key>'. The sacks share
//    one body and differ by the mark on it, so they read as a family at 16px. --
const SACK =
  '<path d="M10 7 C7 8.5 5.5 12 5.8 16.5 C6 19.5 8 20.5 12 20.5 C16 20.5 18 19.5 18.2 16.5 C18.5 12 17 8.5 14 7"/>' +
  '<path d="M9.5 7 H14.5"/>' +
  '<path d="M10.5 7 L9.6 3.9 M12 7 V3.6 M13.5 7 L14.4 3.9"/>';
const CASK =
  '<path d="M7 4 H17 C18.6 7.5 18.6 16.5 17 20 H7 C5.4 16.5 5.4 7.5 7 4 Z"/>' +
  '<path d="M6.1 8.5 H17.9 M6.1 15.5 H17.9"/>';
const GOOD_ICONS: Record<string, string> = {
  /** A sack with an ear of wheat on it. */
  grain_sack: svg(SACK + '<path d="M12 18.6 V11.4"/><path d="M12 13 L10.3 11.6 M12 13 L13.7 11.6 M12 15.4 L10.3 14 M12 15.4 L13.7 14"/>'),
  /** A sack dusted with flour. */
  flour_sack: svg(SACK + '<circle cx="10" cy="14" r="0.6"/><circle cx="13.6" cy="12.8" r="0.6"/><circle cx="12.2" cy="16.6" r="0.6"/><circle cx="14.6" cy="16" r="0.6"/>'),
  /** A sack marked with a salt crystal. */
  salt_sack: svg(SACK + '<path d="M12 11.6 L14.2 14.6 L12 17.6 L9.8 14.6 Z"/>'),
  /** A fleece. */
  wool_sack: svg(
    '<path d="M6.5 17.5 a2.6 2.6 0 0 1 -0.7-5.1 a3.2 3.2 0 0 1 5-3.2 a3.2 3.2 0 0 1 5.3 0.4 a2.7 2.7 0 0 1 2.6 4.6 a2.5 2.5 0 0 1 -2.2 3.3 Z"/>' +
      '<path d="M9.2 13.6 q1 -1.1 2 0 M12.8 12.6 q1 -1.1 2 0 M11 15.6 q1 -1.1 2 0"/>',
  ),
  /** A fish fresh from the water. */
  fresh_fish_load: svg(
    '<path d="M3.5 12 C6.5 8 12 7.5 16 10.5 L20.5 7.5 V16.5 L16 13.5 C12 16.5 6.5 16 3.5 12 Z"/>' +
      '<circle cx="7.6" cy="11.2" r="0.7"/><path d="M10.5 9.6 Q11.6 12 10.5 14.4"/>',
  ),
  /** A barrel with a fish on it: salted fish. */
  fish_barrel: svg(CASK + '<path d="M8.8 12 C10 10.6 12.3 10.4 13.9 11.5 L15.5 10.5 V13.5 L13.9 12.5 C12.3 13.6 10 13.4 8.8 12 Z"/>'),
  /** A tankard, foaming. */
  ale_cask: svg(
    '<path d="M5 8 H15 V19 a1.5 1.5 0 0 1 -1.5 1.5 H6.5 A1.5 1.5 0 0 1 5 19 Z"/>' +
      '<path d="M15 10.5 H17.5 a2 2 0 0 1 2 2 V15 a2 2 0 0 1 -2 2 H15"/>' +
      '<path d="M4.6 8 C4.4 5.6 6.4 4.4 8 5.2 C9 3.8 11.5 3.8 12.3 5.2 C14 4.6 15.8 5.8 15.4 8"/>' +
      '<path d="M8.3 11 V17.5 M11.7 11 V17.5"/>',
  ),
  /** A bunch of grapes on the vine. */
  wine_cask: svg(
    '<circle cx="9.5" cy="11.2" r="1.5"/><circle cx="12.6" cy="11.2" r="1.5"/><circle cx="15.7" cy="11.2" r="1.5"/>' +
      '<circle cx="11" cy="14.1" r="1.5"/><circle cx="14.2" cy="14.1" r="1.5"/><circle cx="12.6" cy="17" r="1.5"/>' +
      '<path d="M12.6 9.7 V6.6 Q14.4 4.6 17.2 5.2"/><path d="M12.6 7.2 C10.6 4.6 7.6 5 7 7.6 C9 8.6 11 8.6 12.6 7.2 Z"/>',
  ),
  /** Logs stacked, seen end on. */
  timber_load: svg(
    '<circle cx="8" cy="16.5" r="3.2"/><circle cx="16" cy="16.5" r="3.2"/><circle cx="12" cy="10.2" r="3.2"/>' +
      '<circle cx="8" cy="16.5" r="1"/><circle cx="16" cy="16.5" r="1"/><circle cx="12" cy="10.2" r="1"/>',
  ),
  /** Dressed stone, three blocks. */
  stone_load: svg('<path d="M4.5 14 H11.5 V20 H4.5 Z M12.5 14 H19.5 V20 H12.5 Z M8 8 H16 V14 H8 Z"/>'),
  /** Ore in lumps, glinting. */
  ore_load: svg(
    '<path d="M3.5 19.5 H20.5"/><path d="M4.5 19.5 L6.5 13 L10.5 11.5 L13 14.5 L11.8 19.5"/>' +
      '<path d="M11.8 19.5 L14 13.5 L18 12.8 L20 17.5 L19 19.5"/><path d="M7.6 15.4 L8.6 14.4 M15.6 16 L16.6 15"/>',
  ),
  /** A heap of charcoal, smoking. */
  charcoal_load: svg(
    '<path d="M4 19.5 H20"/><path d="M5 19.5 C5 16.5 7 15 9 15.5 C10 13.5 13 13 14.5 14.8 C16.5 14 19 15.5 19 19.5"/>' +
      '<path d="M12 11.5 C10.5 10 13.5 8.5 12 7 C11 6 12.5 5 13 4.5"/>',
  ),
  /** Two bars of iron, stacked. */
  iron_bar: svg('<path d="M3.5 19 L5.5 14.5 H13.5 L15.5 19 Z"/><path d="M9.5 14.5 L11.5 10 H18.5 L20.5 14.5 H13.5"/>'),
  /** A bolt of cloth, its end unrolling. */
  cloth_bolt: svg(
    '<ellipse cx="7" cy="12" rx="2.5" ry="6"/><path d="M7 6 H17 a2.5 6 0 0 1 0 12 H7"/>' +
      '<circle cx="7" cy="12" r="1"/><path d="M17 18 L19.5 20.5 H12.5"/>',
  ),
  /** A loaf, slashed across the top. */
  bread_batch: svg(
    '<path d="M3.5 15 C3.5 9.5 8 7.5 12 7.5 C16 7.5 20.5 9.5 20.5 15 C20.5 17 19 17.5 18 17.5 H6 C5 17.5 3.5 17 3.5 15 Z"/>' +
      '<path d="M8 11 L9.5 13.5 M11.3 10.3 L12.8 12.8 M14.6 10.6 L16.1 13.1"/>',
  ),
  /** A hammer and an axe, crossed. */
  tools_crate: svg(
    '<path d="M5 19.5 L14 10.5"/><path d="M12.2 8.2 L16.2 12.2 L18.6 9.8 L14.6 5.8 Z"/>' +
      '<path d="M19 19.5 L9.5 10"/><path d="M9.5 10 C7.2 9.6 5.6 7.6 6 5.2 L8.6 4.6 C8.4 6.4 9.4 7.8 11 8.4 Z"/>',
  ),
  /** A sword beside a shield. */
  arms_crate: svg(
    '<path d="M6.8 4.6 L8 3 L9.2 4.6 V15 H6.8 Z"/><path d="M5 15 H11 M8 15 V19"/><circle cx="8" cy="20" r="0.9"/>' +
      '<path d="M13.5 7 H20 V12.5 C20 16.5 17.5 18.8 16.75 19.5 C16 18.8 13.5 16.5 13.5 12.5 Z"/><path d="M16.75 7 V19.5"/>',
  ),
  /** A pelt, stretched. */
  furs_bale: svg(
    '<path d="M8 4.5 C9.5 6 14.5 6 16 4.5 L17.5 7 C16.5 9 17.5 11 19.5 12 L18 14.5 C16.5 14 16 15.5 16.5 17.5 L13.5 20 H10.5 L7.5 17.5 C8 15.5 7.5 14 6 14.5 L4.5 12 C6.5 11 7.5 9 6.5 7 Z"/>' +
      '<path d="M12 8.5 V16.5"/>',
  ),
  /** A small casket, a star of spice on it. */
  spice_box: svg(
    '<path d="M4.5 11 H19.5 V19.5 H4.5 Z"/><path d="M4 11 L5.5 7.5 H18.5 L20 11"/>' +
      '<path d="M12 14.2 L12.6 15.5 L14 15.6 L12.9 16.5 L13.3 17.9 L12 17.1 L10.7 17.9 L11.1 16.5 L10 15.6 L11.4 15.5 Z"/>',
  ),
};
for (const [k, v] of Object.entries(GOOD_ICONS)) ICONS[`good-${k}`] = v;

// -- Aliases. Same glyph, second name; never a second copy of the geometry. --
ICONS['lie-down-self'] = ICONS['lie-down'];
ICONS['kneel-self'] = ICONS['kneel'];
ICONS['hug'] = ICONS['embrace'];
ICONS['sleep'] = ICONS['lie-down'];
ICONS['look'] = ICONS['gaze'];
ICONS['warning'] = ICONS['warn'];
// The folio's aliases.
ICONS['smile'] = ICONS['face'];
ICONS['address'] = ICONS['quill'];
ICONS['be-intimate'] = ICONS['heart'];
ICONS['strike'] = ICONS['push-away'];

/** The markup for `name`, or an empty string when nothing is drawn for it. */
export function iconSvg(name: string): string {
  return ICONS[name] ?? '';
}
