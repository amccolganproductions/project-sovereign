"""
Incremental extraction of the clean SPOKEN text from a growing constrained-JSON
dialogue response, for SSE streaming (Phase 3). The dialogue model emits ONE JSON
object per turn, speech last-ish:

    {"thought":"...","action":"*...*","speech":"words *a beat* more [bracket]", ...}

`SpeechStreamer.feed(chunk)` accumulates raw JSON chunks and returns any newly
available clean spoken characters, so we can push them into the speech bubble as
they arrive. It:
  - streams ONLY the top-level "speech" value (ignores thought/action/other keys),
  - DROPS `[bracket]` hidden commands (buffered from '[' to ']', discarded),
  - DROPS `*asterisk narration*` from the spoken stream (narration renders on the
    'done' event; the bubble shows spoken words only),
  - decodes JSON escapes (\\" \\\\ \\/ \\n \\t \\r \\b \\f \\uXXXX),
  - is split-safe: a chunk boundary may fall inside an escape, a \\uXXXX, a
    [bracket], or a *beat* and the next feed() picks up correctly.

Note: locating the value uses a regex for `"speech":"`. A `thought`/`action`
value containing that literal substring could mis-trigger, but our first-person
planning prompts never do; and the SSE 'done' event carries the canonical masked
speech, so the client self-corrects even in that pathological case.
"""
import re

_SPEECH_START = re.compile(r'"speech"\s*:\s*"')
_ESC = {'n': '\n', 't': '\t', 'r': '\r', 'b': '\b', 'f': '\f'}


class SpeechStreamer:
    def __init__(self):
        self.buf = ""          # all raw JSON seen so far
        self.i = 0             # scan cursor into buf (only meaningful once found)
        self.found = False     # located the opening quote of the speech value
        self.finished = False  # consumed the closing quote of the speech value
        self.esc = False       # previous char was an unescaped backslash
        self.uni_left = 0      # remaining hex digits to collect for \uXXXX
        self.uni = ""          # accumulated hex digits
        self.bracket = False   # inside a [ ... ] hidden command (drop)
        self.star = False      # inside a * ... * narration beat (drop)
        self.last_out = ""     # last char actually emitted (for space-collapsing)

    def _emit(self, ch, out):
        # Filter the hidden channels out of the spoken stream.
        if self.bracket:
            if ch == ']':
                self.bracket = False
            return
        if ch == '[':
            self.bracket = True
            return
        if self.star:
            if ch == '*':
                self.star = False
            return
        if ch == '*':
            self.star = True
            return
        # Collapse space runs (tracked across feed boundaries) so the gaps left by
        # dropped [brackets]/*narration* don't show as double/triple spaces.
        if ch == ' ' and self.last_out == ' ':
            return
        out.append(ch)
        self.last_out = ch

    def feed(self, chunk: str) -> str:
        if self.finished:
            return ""
        self.buf += chunk
        if not self.found:
            m = _SPEECH_START.search(self.buf)
            if not m:
                return ""            # speech value not started yet
            self.i = m.end()
            self.found = True
        out = []
        while self.i < len(self.buf):
            c = self.buf[self.i]
            if self.uni_left > 0:
                self.uni += c
                self.uni_left -= 1
                self.i += 1
                if self.uni_left == 0:
                    try:
                        self._emit(chr(int(self.uni, 16)), out)
                    except Exception:
                        pass
                    self.uni = ""
                continue
            if self.esc:
                self.esc = False
                self.i += 1
                if c == 'u':
                    self.uni_left = 4
                    self.uni = ""
                else:
                    self._emit(_ESC.get(c, c), out)
                continue
            if c == '\\':
                self.esc = True
                self.i += 1
                continue
            if c == '"':
                self.finished = True
                self.i += 1
                break                # closing quote of the speech value
            self._emit(c, out)
            self.i += 1
        return "".join(out)
