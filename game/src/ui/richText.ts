/**
 * *Beats* inside a spoken line, rendered as beats.
 *
 * A parley reads well because the server hands narration and speech over
 * SEPARATELY — stage directions arrive through addNarration and get the
 * italic narrator style, quoted words arrive through addSpeechLine. Nothing
 * overheard has that luxury: an npc_scene line is one string with the beat
 * embedded in it, so the ear rendered
 *
 *   "The day is new, yet it feels as heavy as the old. *She casts a sharp,
 *   unblinking glance toward Marared Shepherd.* Marared, see that the candles
 *   are trimmed."
 *
 * as a single wall of upright text with literal asterisks in it. Asked for
 * directly: "I would like to see the same formatting as what you would see in
 * a parley, i.e. asterisks in italics rather than all blending into a wall of
 * text."
 *
 * So the asterisk pairs are peeled out here and the two voices are styled
 * apart, in the one place both panels can share.
 */

/** Marks that open and close a beat. Straight and typographic both occur. */
const BEAT = /\*([^*]+)\*|_([^_]+)_/g;

/**
 * Append `text` to `host`, with *asterisked* (or _underscored_) runs wrapped
 * in `<em class="beat">` and everything else left as plain text nodes.
 *
 * `quote` wraps the SPOKEN runs in typographic quotes, leaving the beats
 * outside them — which is the actual grammar of the line: a stage direction
 * is not part of what the person said. Off by default, since narration lines
 * are not quoted at all.
 *
 * Text nodes throughout — never innerHTML. These strings come from a language
 * model, and one stray angle bracket must stay a stray angle bracket.
 */
export function renderBeats(host: HTMLElement, text: string, quote = false): void {
  // An EMPTY pair ("** Mmm... *she hums*") is no beat, but the pair regex
  // below cannot see that: it would take the second asterisk as an opener
  // and shift every pairing by one, so speech came out as narration and a
  // lone quoted "*" stood on its own row (Earth 2026-09-17). The server no
  // longer writes one; lines already on a shelf still may. Anchored to the
  // line's start, or it would eat the gap between two adjacent beats.
  const src = String(text ?? '').replace(/^\s*\*\s*\*/, '');
  let last = 0;
  let anyBeat = false;
  const spoken: string[] = [];
  const parts: { beat: boolean; text: string }[] = [];

  BEAT.lastIndex = 0;
  for (let m = BEAT.exec(src); m !== null; m = BEAT.exec(src)) {
    if (m.index > last) parts.push({ beat: false, text: src.slice(last, m.index) });
    parts.push({ beat: true, text: (m[1] ?? m[2] ?? '').trim() });
    anyBeat = true;
    last = m.index + m[0].length;
  }
  if (last < src.length) parts.push({ beat: false, text: src.slice(last) });
  if (parts.length === 0) parts.push({ beat: false, text: src });
  void spoken;

  // A spoken run already ends in a space; a beat does not, and the words
  // after one were landing hard against it: the box showed a beat ending
  // ...through the Great Hall with the next quote glued to its final word.
  // Worse than ugly — with no whitespace between them,
  // the browser has no place to break the line, so beat+speech wrapped as
  // one enormous word (Earth 2026-09-16).
  //
  // And a beat is a SENTENCE. The model writes them as stage directions
  // with no full stop ("*Nesta remains by the brazier*"), so "by the brazier
  // Nesta lets out a laugh" ran on as one clause, and a narrated beat looked
  // like a fragment of the quote beside it: "The formatting doesn't help,
  // the narration isn't on line breaks, and there are no full stops at the
  // end of sentences" (Earth 2026-09-17). Now a beat that ends in no
  // punctuation is given its full stop, and the beats BEFORE the first
  // spoken word — the opening action, the way a parley turn ships its
  // narration on its own row — are marked .beat-lead so the stylesheet can
  // stand them on a row of their own.
  //
  // Three edges the review caught (Gemini, 2026-09-17): a beat that ends in
  // a bracket token ("[sit on bench]") is left alone; the dense model's
  // "*She nods*. I want for nothing." puts the beat's own full stop just
  // OUTSIDE the asterisks, so that stray mark is handed back to the beat
  // instead of doubling it; and a run that is only an opening quote mark
  // does not count as speech, or the real opening beat would lose its row.
  const ENDED = /[.!?…\]]["'”’)]?$/;
  let prevBeat = false;
  let spokenYet = false;
  for (let i = 0; i < parts.length; i++) {
    const p = parts[i];
    if (p.beat) {
      if (!p.text) continue;
      if (prevBeat) host.appendChild(document.createTextNode(' '));
      let beatText = p.text;
      const next = parts[i + 1];
      const stray = next && !next.beat ? /^\s*([.,;:!?…]+)/.exec(next.text) : null;
      if (stray && !ENDED.test(beatText)) {
        beatText += stray[1];
        next.text = next.text.slice(stray[0].length);
      }
      const em = document.createElement('em');
      em.className = spokenYet ? 'beat' : 'beat beat-lead';
      em.textContent = ENDED.test(beatText) ? beatText : `${beatText}.`;
      host.appendChild(em);
      prevBeat = true;
      continue;
    }
    // Collapse the whitespace an extracted beat leaves behind, so a line does
    // not read "old.  Marared, see that" with a gap where the direction was.
    const words = p.text.replace(/\s+/g, ' ');
    const trimmed = anyBeat ? words.trim() : words;
    if (!trimmed) continue;
    if (prevBeat) host.appendChild(document.createTextNode(' '));
    host.appendChild(
      document.createTextNode(quote ? `“${trimmed}” ` : `${trimmed} `),
    );
    prevBeat = false;
    if (/[\p{L}\p{N}]/u.test(trimmed)) spokenYet = true;
  }
}
