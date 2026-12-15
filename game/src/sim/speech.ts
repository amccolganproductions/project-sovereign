/**
 * The local model occasionally leaks its deliberation into the speech field
 * (Thought:/Action:/Speech: blocks instead of clean JSON). Until the backend
 * parser is hardened, keep only the spoken words. Shared by every tier that
 * hosts a conversation.
 */
export function cleanSpeech(raw: string): string {
  let s = raw;
  // Hidden [bracket] action channel: the NPC embeds commands like
  // "[comfort Fiona]" in its speech. The server executes and strips them, but
  // strip defensively here too so a bracket can never surface in a bubble or
  // the dialogue log (and to cover paths that don't run the server strip).
  s = s.replace(/\[[^\]\n]{1,80}\]/g, '');
  const speechIdx = s.search(/Speech:\s*/i);
  if (speechIdx >= 0) s = s.slice(speechIdx).replace(/^Speech:\s*/i, '');
  s = s.replace(/`+\s*thought`?:[\s\S]*$/i, '');
  s = s.replace(/^Thought:[\s\S]*?(?=Speech:|$)/i, '');
  // A failed backend parse can ship raw JSON as "speech": a whole object,
  // or spoken words with a structured tail (…", "whisper": false, …}).
  // Salvage the words; never show the machinery.
  if (/"(speech|stated_facts|approve_join|move_to|change_clothing)"\s*:/.test(s)) {
    const quoted = /"speech"\s*:\s*"((?:[^"\\]|\\.)*)"/.exec(s);
    if (quoted) {
      try {
        s = JSON.parse(`"${quoted[1]}"`) as string;
      } catch {
        s = quoted[1];
      }
    } else {
      s = s
        .replace(/[,{]\s*"(stated_facts|approve_join|move_to|change_clothing|whisper|transition_to_passive|leave_room|action|thought)"\s*:[\s\S]*$/i, '')
        .replace(/^\s*[{[]\s*/, '');
    }
  }
  s = s.replace(/\\"/g, '"').trim();
  if (s.startsWith('"')) {
    const end = s.lastIndexOf('"');
    if (end > 0) s = s.slice(1, end);
  }
  s = s.replace(/^<+\s*/, '').replace(/\s*>+$/, '').trim();
  // Still machinery? Better a beat of silence than a page of JSON.
  if (/^[{[]/.test(s) || /"\w+"\s*:/.test(s)) return '…';
  return s || raw.trim();
}

export interface UtteranceSegment {
  /** 'speech' is voiced by the character (bubble; later their TTS voice);
   *  'narration' is stage direction (lower third; later the narrator's). */
  kind: 'speech' | 'narration';
  text: string;
}

/**
 * The model interweaves dialogue with *asterisked actions* ("Indeed."
 * *He sighs.* "But at what cost?"). Split that into an ordered script of
 * speech and narration segments — the shape a TTS pipeline needs, and the
 * shape the UI renders (bubbles above heads, narration below).
 */
export function splitUtterance(raw: string): UtteranceSegment[] {
  const segments: UtteranceSegment[] = [];
  const push = (kind: UtteranceSegment['kind'], text: string) => {
    const t = text.replace(/^["\s]+|["\s]+$/g, '').trim();
    if (!t) return;
    const last = segments[segments.length - 1];
    if (last && last.kind === kind) last.text += ' ' + t;
    else segments.push({ kind, text: t });
  };
  // A BRACKET IS A BEAT TOO, once it is too long to be a command. cleanSpeech
  // strips the [bracket] COMMAND channel, but only up to 80 characters — a cap
  // that exists so a stray '[' cannot eat a paragraph. So when the model wrote
  // its stage direction in square brackets instead of asterisks and ran to 101
  // characters ("[she turns her gaze back to him, her brown eyes wide and
  // searching, filled with a sudden, sharp terror]"), it was too long to strip
  // and not a beat to split: it was SPOKEN, brackets and all. Anything still
  // bracketed at this point survived the command strip, which makes it prose —
  // so it becomes narration rather than being deleted or voiced. Deleting it
  // would be worse: a real beat would silently vanish from the scene.
  const re = /\*([^*]+)\*|\[([^\]]+)\]/g;
  let cursor = 0;
  for (let m = re.exec(raw); m; m = re.exec(raw)) {
    push('speech', raw.slice(cursor, m.index));
    push('narration', m[1] ?? m[2]);
    cursor = m.index + m[0].length;
    // THE FULL STOP AFTER THE BEAT. The dense model closes the asterisks
    // before the sentence's own punctuation — «*She gives a short nod*. I
    // want for nothing.» — and the leftover ". I want for nothing." was
    // voiced as a line beginning with a period. That mark belongs to the
    // beat; give it back and let the speech start on a word.
    const stray = /^\s*([.,;:!?…]+)/.exec(raw.slice(cursor));
    if (stray) {
      const last = segments[segments.length - 1];
      if (last && last.kind === 'narration' && !/[.!?…]$/.test(last.text)) {
        last.text += stray[1];
      }
      cursor += stray[0].length;
    }
  }
  // AN UNCLOSED BEAT IS STILL A BEAT. The model reliably opens one and then
  // runs out of line without closing it — «...you should say as much. *She
  // finally raises her eyes to his» — and a regex that demands a PAIR sees no
  // beat at all, so the whole stage direction was spoken aloud inside the
  // character's quotes. A lone '*' in the tail runs to the end as narration.
  const tail = raw.slice(cursor);
  const lone = tail.indexOf('*');
  if (lone >= 0) {
    push('speech', tail.slice(0, lone));
    push('narration', tail.slice(lone + 1));
  } else {
    push('speech', tail);
  }
  return segments;
}
