"""
Addressee label probe - whom a line was said TO rides the line, never its words.

THE BUG (10-05 playtest): the lord's line was stored as '(to Rhiannon of
Merecombe) <what he typed>', the transcript showed that INSIDE the quotes, and
Rhiannon answered with speech '(to Rhiannon of Merecombe via whisper) Oh,
Bohemond...' - a hybrid of the stamp and the whisper label no guard caught.
The voice had the same bug on 10-01 and was cured by becoming an attribute on
the stored line (when.Said.voice) rendered only in the LABEL. The addressee now
follows it (when.Said.to).

Pins:
  1. Said carries `.to`; addressee_of() reads it; it survives said(), carry(),
     Transcript append, _fresh, pickle and deepcopy.
  2. render_line puts it in the label, in this order, each part only when it
     applies:  Name (to X, whispering, 2:05 PM): "..."  - and a line with NO
     addressee renders BYTE-IDENTICAL to what it always did (cached prefix).
     (to all) renders `to all`.
  3. The reader's view: a line addressed to the reader reads `to you`; in THE
     LAST EXCHANGES (main.format_recent_exchanges) the soul's own lines keep
     `Name (you, ...)` and split correctly when the label now carries `to X`.
  4. strip_copied_stamp cuts the new label shapes AND the bare leading
     `(to X)` / `(to X via whisper)` - and leaves ordinary speech alone.
     THE DECISION (documented here because it is a judgement): a "(to X ...)"
     that carries a clock, a whispering part or "via whisper" is label-shaped
     by itself and is cut at the start; a PLAIN "(to X)" is cut only
     (a) with its colon after a capitalised speaker name ("Name (to X):"), or
     (b) bare at the very start when X opens with a capital or is all/you -
     the stamp's own forms. "(to be fair) ..." and "(to the left) ..." are
     speech and stay; "I said (to Hugh) that..." stays.
  5. OLD SAVES: a line filed '(to X) words' is converted at load (prefix off
     the text, attribute set) - only the lord's own lines, only when the saved
     entry has no "to" key; the attribute round-trips through the JSON
     snapshot and restore_into; the client's restored transcript text is the
     words as typed.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe addressee_label_probe
"""
import copy
import json
import os
import pickle
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import when
from db.when import (Said, Transcript, addressee_of, addressee_id_of, carry,
                     said, stamp_of, voice_of, _fresh, strip_copied_stamp,
                     split_legacy_addressee)
import main
import parley_turn as pt
from db import idle_engine
from db import scene_company as sc

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    msg = name + (f" ({detail})" if detail and not cond else "")
    (PASSED if cond else FAILED).append(msg)
    print(("PASS " if cond else "FAIL ") + msg)


_AT = 14 * 60 + 5
_CLK = when.clock(_AT)
RHI = "Rhiannon of Merecombe"

# ===========================================================================
# 1. Said.to and addressee_of
# ===========================================================================
check("addressee_of(plain str) is None", addressee_of("Well met.") is None)
check("addressee_of(None) is None", addressee_of(None) is None)
check("addressee_of(42) is None", addressee_of(42) is None)
check("a Said has no addressee by default", Said("Well met.", _AT).to is None)
s_to = Said("Well met.", _AT, to=RHI)
check("Said(to=...) keeps the label", s_to.to == RHI and addressee_of(s_to) == RHI)
check("the words are untouched by the addressee", str(s_to) == "Well met.")
check("an empty / blank addressee is no addressee",
      Said("x", _AT, to="").to is None and Said("x", _AT, to="  ").to is None)
check("the label is stripped", Said("x", _AT, to=" all ").to == "all")

s_all = said("Hear me.", _AT, to="all")
check("said(to=...) sets it", addressee_of(s_all) == "all")
check("said(existing, new_at) keeps it", addressee_of(said(s_to, _AT + 5)) == RHI)
check("said(existing, to=other) overrides it",
      addressee_of(said(s_to, _AT, to="Hugh")) == "Hugh")
check("said(existing, to=None) clears it",
      addressee_of(said(s_to, _AT, to=None)) is None)

check("carry(s) keeps it", addressee_of(carry(s_to)) == RHI)
_c = carry(said("w", _AT, voice="whisper", to=RHI), "other words")
check("carry(s, new_text) keeps it, the stamp and the voice",
      addressee_of(_c) == RHI and stamp_of(_c) == _AT
      and voice_of(_c) == "whisper" and str(_c) == "other words")
check("carry(plain) has none", addressee_of(carry("plain")) is None)

check("pickle round-trip keeps it", addressee_of(pickle.loads(pickle.dumps(s_to))) == RHI)
check("deepcopy keeps it", addressee_of(copy.deepcopy(s_to)) == RHI)

t = Transcript()
t.append(("Bohemond", s_to))
check("a Said appended to a Transcript keeps it",
      addressee_of(t[0][1]) == RHI and stamp_of(t[0][1]) == _AT)
t2 = Transcript(t)
check("a copied Transcript keeps it", addressee_of(t2[0][1]) == RHI)
f_item = _fresh(("Bohemond", s_to), 999)
check("_fresh does not touch a Said",
      addressee_of(f_item[1]) == RHI and stamp_of(f_item[1]) == _AT)


# ===========================================================================
# 2. render_line - the label, every combination
# ===========================================================================
def rl(text, **kw):
    return when.render_line("Count Bohemond", text, **kw)


check("render: to + whispering + clock",
      rl(said("Speak.", _AT, voice="whisper", to=RHI))
      == f'Count Bohemond (to {RHI}, whispering, {_CLK}): "Speak."')
check("render: to + clock",
      rl(said("Speak.", _AT, to=RHI))
      == f'Count Bohemond (to {RHI}, {_CLK}): "Speak."')
check("render: to only (unstamped)",
      rl(said("Speak.", None, to=RHI)) == f'Count Bohemond (to {RHI}): "Speak."')
check("render: to + whispering (unstamped)",
      rl(said("Speak.", None, voice="whisper", to=RHI))
      == f'Count Bohemond (to {RHI}, whispering): "Speak."')
check("render: to all reads `to all`",
      rl(said("Hear me.", _AT, to="all")) == f'Count Bohemond (to all, {_CLK}): "Hear me."')
check("render: bullet and unquoted still apply",
      rl(said("Speak.", _AT, to=RHI), quoted=False, bullet="- ")
      == f"- Count Bohemond (to {RHI}, {_CLK}): Speak.")
check("render: a prequoted line is not quoted twice, label still carries to",
      rl(said('"Speak."', _AT, to=RHI)) == f'Count Bohemond (to {RHI}, {_CLK}): "Speak."')
check("render: a stage direction with an addressee stands bare, as today",
      rl(said("*He nods.*", _AT, to=RHI)) == rl(said("*He nods.*", _AT)) == "*He nods.*")

# BYTE-IDENTITY of every line with no addressee (the cached prompt prefix).
check("render: whispered + stamped, no addressee (unchanged)",
      rl(said("Let it be.", _AT, voice="whisper"))
      == f'Count Bohemond (whispering, {_CLK}): "Let it be."')
check("render: whispered, unstamped (unchanged)",
      rl(said("Let it be.", None, voice="whisper")) == 'Count Bohemond (whispering): "Let it be."')
check("render: stamped (unchanged)",
      rl(said("Let it be.", _AT)) == f'Count Bohemond ({_CLK}): "Let it be."')
check("render: unstamped Said (unchanged)",
      rl(said("Let it be.", None)) == 'Count Bohemond: "Let it be."')
check("render: plain str (unchanged)", rl("Let it be.") == 'Count Bohemond: "Let it be."')
check("render: a None addressee renders as no addressee",
      rl(said("Let it be.", _AT, to=None)) == rl(said("Let it be.", _AT)))


def _old_render(speaker, text, quoted=True, bullet=""):
    """render_line exactly as it stood before the addressee (the 10-01 voice)."""
    if when.is_stage_direction(text):
        return f"{bullet}{(text or '').strip()}"
    _t = (text or "").strip()
    _pre = len(_t) >= 2 and _t.startswith('"') and _t.endswith('"')
    body = f"\"{text}\"" if quoted and not _pre else f"{text}"
    at = stamp_of(text)
    if voice_of(text) == "whisper":
        if at is None:
            return f"{bullet}{speaker} (whispering): {body}"
        return f"{bullet}{speaker} (whispering, {when.clock(at)}): {body}"
    if at is None:
        return f"{bullet}{speaker}: {body}"
    return f"{bullet}{speaker} ({when.clock(at)}): {body}"


_zoo = [
    said("Aye.", _AT), said("Aye.", None), said("Aye.", _AT, voice="whisper"),
    said("Aye.", None, voice="whisper"), said('"Aye."', _AT), said("*Nods.*", _AT),
    said("*Nods.* Aye.", _AT, voice="whisper"), "Aye.", '"Aye."', "*Nods.*", "",
]
_bad = [(repr(z), when.render_line("Ann", z, quoted=q, bullet=b), _old_render("Ann", z, q, b))
        for z in _zoo for q in (True, False) for b in ("", "- ")
        if when.render_line("Ann", z, quoted=q, bullet=b) != _old_render("Ann", z, q, b)]
check("render: EVERY no-addressee line is byte-identical to the pre-change renderer",
      not _bad, str(_bad[:2]))

_mixed = Transcript([
    ("Ann", said("Good morrow.", 9 * 60 + 0)),
    ("Bohemond", said("And to you.", 9 * 60 + 2, voice="whisper")),
    ("Narrator", said("*The fire crackles.*", 9 * 60 + 3)),
    ("Ann", said("Why have you come?", 11 * 60 + 40)),
])
_lines = when.transcript_lines(_mixed, now=11 * 60 + 41)
check("render: a whole no-addressee transcript keeps its line bodies, beats and header rules",
      [_old_render(sp, tx) for sp, tx in _mixed] == [
          ln for ln in _lines
          if ln.startswith(("Ann", "Bohemond", "*The fire"))]
      and any("hours pass" in ln for ln in _lines))

# ===========================================================================
# 3. The reader's view
# ===========================================================================
check("reader: a line to the reader reads `to you`",
      rl(said("Speak.", _AT, to=RHI), reader=RHI)
      == f'Count Bohemond (to you, {_CLK}): "Speak."')
check("reader: with whispering, `to you` keeps the order",
      rl(said("Speak.", _AT, voice="whisper", to=RHI), reader=RHI)
      == f'Count Bohemond (to you, whispering, {_CLK}): "Speak."')
check("reader: a line to someone else keeps its name",
      rl(said("Speak.", _AT, to="Hugh"), reader=RHI)
      == f'Count Bohemond (to Hugh, {_CLK}): "Speak."')
check("reader: `to all` stays `to all`",
      rl(said("Hear me.", _AT, to="all"), reader=RHI)
      == f'Count Bohemond (to all, {_CLK}): "Hear me."')
check("reader: None reader changes nothing",
      rl(said("Speak.", _AT, to=RHI), reader=None) == rl(said("Speak.", _AT, to=RHI)))
check("reader: a line with no addressee ignores the reader",
      rl(said("Speak.", _AT), reader=RHI) == rl(said("Speak.", _AT)))
_tl = when.transcript_lines(
    [("Count Bohemond", said("Speak.", _AT, to=RHI))], now=_AT, reader=RHI)
check("reader: transcript_lines / render_transcript pass it through",
      _tl == [f'Count Bohemond (to you, {_CLK}): "Speak."']
      and when.render_transcript([("Count Bohemond", said("Speak.", _AT, to=RHI))],
                                 now=_AT, reader=RHI) == _tl[0] + "\n")
check("reader: transcript_lines without a reader names the addressee",
      when.transcript_lines([("Count Bohemond", said("Speak.", _AT, to=RHI))], now=_AT)
      == [f'Count Bohemond (to {RHI}, {_CLK}): "Speak."'])

# --- THE LAST EXCHANGES (main.format_recent_exchanges) ----------------------
_npc = {"id": "npc_rhi", "name": RHI}
_hist = [
    ("Count Bohemond", said("Come, speak plainly.", _AT, voice="whisper", to=RHI)),
    (RHI, said("I will, my lord.", _AT + 1, thought="He is afraid.", speaker_id="npc_rhi")),
    ("Count Bohemond", said("And you, Hugh?", _AT + 2, to="Hugh")),
    (RHI, said("Hush now.", _AT + 3, speaker_id="npc_rhi", voice="whisper", to="Hugh")),
    ("Count Bohemond", said("Hear me, all of you.", _AT + 4, to="all")),
    ("Count Bohemond", said("*He stands.*", _AT + 5)),
]
_ex = main.format_recent_exchanges(_hist, _npc, own_turns=9, min_lines=9, max_lines=12)
_exl = _ex.splitlines()
check("exchanges: the lord's line to her reads `to you`, voice and clock after it",
      f'- Count Bohemond (to you, whispering, {when.clock(_AT)}): "Come, speak plainly."' in _exl,
      _ex)
check("exchanges: her own line keeps `(you, ...)` and her thought",
      f"- {RHI} (you, {when.clock(_AT + 1)}):" in _exl
      and "    [Your private thought]: He is afraid." in _exl
      and '    [What you said & did]: "I will, my lord."' in _exl, _ex)
check("exchanges: a line to another keeps the name",
      f'- Count Bohemond (to Hugh, {when.clock(_AT + 2)}): "And you, Hugh?"' in _exl, _ex)
check("exchanges: her own line carrying an addressee splits at the label's own colon",
      f'- {RHI} (you, to Hugh, whispering, {when.clock(_AT + 3)}): "Hush now."' in _exl, _ex)
check("exchanges: `to all` and a stage direction read as ever",
      f'- Count Bohemond (to all, {when.clock(_AT + 4)}): "Hear me, all of you."' in _exl
      and "- *He stands.*" in _exl, _ex)
check("exchanges: nothing of the old text-prefix shape inside the quotes",
      '"(to ' not in _ex and ': (to ' not in _ex, _ex)

# the bid round's card salience still sees whom the lord spoke to
_blob_line = f"Count Bohemond {addressee_of(_hist[0][1]) or ''} {_hist[0][1]}".lower()
check("bid salience: the addressee is still 'recently named' (read from the attribute)",
      "rhiannon" in _blob_line)

# ===========================================================================
# 4. strip_copied_stamp - the new shapes, and what must NOT be cut
# ===========================================================================
CUT = [
    # the 10-05 hybrid, verbatim
    (f"(to {RHI} via whisper) Oh, Bohemond, you came.", "Oh, Bohemond, you came."),
    # the label render_line now writes, in full
    (f'Count Bohemond (to {RHI}, whispering, 2:05 PM): "Oh."', "Oh."),
    (f'Count Bohemond (to {RHI}, 2:05 PM): "Oh."', "Oh."),
    (f'Count Bohemond (to {RHI}, whispering): "Oh."', "Oh."),
    (f'Count Bohemond (to {RHI}): "Oh."', "Oh."),
    ('Count Bohemond (to all): "Oh."', "Oh."),
    ('Count Bohemond (to you): "Oh."', "Oh."),
    ("Count Bohemond (to you, 2:05 PM) Oh.", "Oh."),
    # no speaker name
    (f'(to {RHI}, whispering, 2:05 PM): "Oh."', "Oh."),
    (f"(to {RHI}, 2:05 PM) Oh.", "Oh."),
    (f"(to {RHI}, whispering) Oh.", "Oh."),
    (f"(to {RHI}): Oh.", "Oh."),
    (f"(to {RHI} via whisper): Oh.", "Oh."),
    # a bare plain (to X) at the very start, X a name / figure / all / you
    (f"(to {RHI}) Oh, Bohemond.", "Oh, Bohemond."),
    ("(to all) Hear me.", "Hear me."),
    ("(to you) Hear me.", "Hear me."),
    ("(To Hugh) Hear me.", "Hear me."),
    ("(to A figure in the dark) Who goes?", "Who goes?"),
    # beside a day header
    ('— 12 February 1066 —\nCount Bohemond (to Hugh, whispering, 9:05 AM): "Hello."',
     "Hello."),
]
KEEP = [
    "(to be fair) I think so.",
    "(to the left) there is a door.",
    "(to a woman in grey) Oh.",           # lower-case bare, no colon: speech
    "I went to London.",
    "He rode to Hugh, whispering the news.",
    "He said (to Hugh) that it was so.",
    "I will go (to the king) at dawn.",
    "To Hugh, my friend, well met.",
]
KEEP = [(k, k) for k in KEEP]
# A capitalised word group before a "(to X):" IS read as a speaker's name (the
# same trade the existing "Name (whispering):" makes). Pinned so nobody widens
# or narrows it silently.
LABEL_WITH_COLON = [
    ("Well, (to Hugh): that is so.", "that is so."),
    ("She turned (to Hugh): that is all.", "that is all."),
]

_bad = [(i, strip_copied_stamp(i), o) for i, o in CUT + KEEP + LABEL_WITH_COLON
        if strip_copied_stamp(i) != o]
check("when.strip_copied_stamp: new label shapes cut, ordinary speech kept",
      not _bad, str(_bad[:3]))
_bad = [(i, main.strip_copied_stamp(i), o) for i, o in CUT + KEEP
        if main.strip_copied_stamp(i) != o]
check("main.strip_copied_stamp (the handler's helper) agrees", not _bad, str(_bad[:3]))

# every label render_line can write is cut when the model copies the whole line;
# a line with no label parts at all ("Name: ...") is left, as ever
_labelled = [
    said("Oh.", _AT, voice="whisper", to=RHI), said("Oh.", _AT, to=RHI),
    said("Oh.", None, to=RHI), said("Oh.", None, voice="whisper", to=RHI),
    said("Oh.", _AT, to="all"), said("Oh.", _AT, voice="whisper"), said("Oh.", _AT),
    said("Oh.", None, voice="whisper"),
]
_bad = [(rl(z), strip_copied_stamp(rl(z))) for z in _labelled
        if strip_copied_stamp(rl(z)) != "Oh."]
check("every label render_line can write is cut if copied whole", not _bad, str(_bad[:2]))
check("a bare 'Name: \"...\"' (no label parts) is left alone, as ever",
      strip_copied_stamp(rl(said("Oh.", None))) == rl(said("Oh.", None)))

# ===========================================================================
# 5. OLD SAVES and the save/restore round trip
# ===========================================================================
check("legacy split: '(to Name) words'",
      split_legacy_addressee(f"(to {RHI}) What say you?") == (RHI, "What say you?"))
check("legacy split: '(to all) words'",
      split_legacy_addressee("(to all) Hear me.") == ("all", "Hear me."))
check("legacy split: a masked figure",
      split_legacy_addressee("(to A figure in the dark) Who?") == ("A figure in the dark", "Who?"))
check("legacy split: no prefix is untouched",
      split_legacy_addressee("What say you?") == (None, "What say you?"))
check("legacy split: a lower-case '(to be fair)' is the lord's own words",
      split_legacy_addressee("(to be fair) I agree.") == (None, "(to be fair) I agree."))
check("legacy split: only a LEADING prefix",
      split_legacy_addressee(f"I said (to {RHI}) no.") == (None, f"I said (to {RHI}) no."))
check("legacy split: a non-str is returned as it came",
      split_legacy_addressee(None) == (None, None))

_pe = sc._legacy_addressee_entry
_old_player = {"speaker_name": "Lord Test", "speaker_id": "player",
               "text": f"(to {RHI}) What say you?", "at": 840}
_conv = _pe(_old_player, "pid_x", "Lord Test")
check("legacy entry: the lord's old line is converted (prefix off, attribute set)",
      _conv["text"] == "What say you?" and _conv["to"] == RHI and _conv["at"] == 840)
check("legacy entry: the input dict is not mutated", _old_player["text"].startswith("(to "))
check("legacy entry: found by speaker name when the id is blank",
      _pe({"speaker_name": "Lord Test", "speaker_id": "", "text": "(to all) Hear me."},
          "pid_x", "Lord Test")["to"] == "all")
check("legacy entry: found by player id",
      _pe({"speaker_name": "x", "speaker_id": "pid_x", "text": "(to all) Hear me."},
          "pid_x", "Lord Test")["to"] == "all")
check("legacy entry: an NPC's line is never converted",
      _pe({"speaker_name": RHI, "speaker_id": "npc_rhi", "text": "(to Hugh) Aye."},
          "pid_x", "Lord Test")["text"] == "(to Hugh) Aye.")
_new_entry = {"speaker_name": "Lord Test", "speaker_id": "player",
              "text": "(to Hugh) a typed parenthesis", "to": None}
check("legacy entry: a NEW save (has a 'to' key) is never converted",
      _pe(_new_entry, "pid_x", "Lord Test") is _new_entry)


# --- full round trip through the world copy (as company_reload_probe) -------
def query_one(q, p=None):
    res = main.conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


pid_row = query_one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
alive = main.conn.execute(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
    "AND NOT 'Player' IN c.roles RETURN c.id, c.name ORDER BY c.id LIMIT 3")
npcs = []
while alive.has_next():
    npcs.append(alive.get_next())
p_room = None
if pid_row:
    pid = pid_row[0]
    p_room = main.character_locations.get(pid)
    if not p_room:
        pr = query_one("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
                       "WHERE l.type = 'Room' RETURN l.id", {"p": pid})
        p_room = pr[0] if pr else None

if not (pid_row and len(npcs) >= 2 and p_room):
    print("SKIP (round trip only): the world copy has no player, two souls and a room")
else:
    main.character_locations[pid] = p_room
    A_ID, A_NAME = npcs[0]
    B_ID, B_NAME = npcs[1]
    P_NAME = query_one("MATCH (c:Character {id: $p}) RETURN c.name", {"p": pid})[0] or "Lord Test"

    def reset():
        for cid in (A_ID, B_ID):
            main.character_locations.pop(cid, None)
            main.active_parley_members.discard(cid)
            main.turns_since_last_speech.pop(cid, None)
            idle_engine._notes.pop(cid, None)
        main.active_parley_members.discard(pid)
        main.session_history.clear()
        main.character_moods.clear()
        main.is_whispering = False
        main.player_whispering = False
        main.parley_stances.clear()
        main.parley_poses.clear()
        main.parley_entry_reason.clear()
        sc._restored_company = None

    def snap():
        return sc.snapshot_scene_company(
            player_room=p_room, parley_members=main.active_parley_members,
            follow_notes=idle_engine._notes, player_id=pid, now_min=850,
            character_locations=main.character_locations,
            session_history=main.session_history, character_moods=main.character_moods,
            is_whispering=False, player_whispering=False,
            parley_stances=main.parley_stances,
            turns_since_last_speech=main.turns_since_last_speech,
            parley_poses=main.parley_poses, parley_entry_reason=main.parley_entry_reason,
            conn=main.conn)

    def restore(blob):
        reset()
        main.conn.execute("MATCH (g:GameState) SET g.scene_company = $v", {"v": blob or ""})
        sc.restore_into(
            main.conn, player_id=pid, player_room=p_room,
            character_locations=main.character_locations,
            active_parley_members=main.active_parley_members,
            turns_since_last_speech=main.turns_since_last_speech,
            idle_engine=idle_engine, session_history=main.session_history,
            character_moods=main.character_moods, parley_stances=main.parley_stances,
            parley_poses=main.parley_poses, parley_entry_reason=main.parley_entry_reason,
            main_module=main)

    # (a) a NEW save: the attribute is in the JSON and comes back on the Said
    reset()
    main.character_locations[A_ID] = p_room
    main.character_locations[B_ID] = p_room
    main.active_parley_members.update([pid, A_ID, B_ID])
    main.turns_since_last_speech[A_ID] = 0
    main.turns_since_last_speech[B_ID] = 0
    main.session_history.append((P_NAME, said("What say you to that?", 840, to=A_NAME)))
    main.session_history.append((A_NAME, said("I say nothing.", 841)))
    main.session_history.append((P_NAME, said("Hear me, all.", 842, voice="whisper", to="all")))
    main.session_history.append((P_NAME, said("(to be fair) I typed this.", 843)))
    blob = snap()
    parsed = json.loads(blob) if blob else {}
    hist = parsed.get("history", [])
    check("round trip: the snapshot JSON carries 'to' on each entry",
          len(hist) == 4 and hist[0].get("to") == A_NAME and hist[1].get("to") is None
          and hist[2].get("to") == "all" and hist[3].get("to") is None, str(hist)[:300])
    check("round trip: the saved text is the words as typed (no prefix)",
          len(hist) == 4 and hist[0]["text"] == "What say you to that?")
    restore(blob)
    sh = list(main.session_history)
    check("round trip: four lines restored", len(sh) == 4)
    if len(sh) == 4:
        check("round trip: the addressee comes back on the Said",
              addressee_of(sh[0][1]) == A_NAME and addressee_of(sh[1][1]) is None
              and addressee_of(sh[2][1]) == "all")
        check("round trip: words, stamp and voice are kept too",
              str(sh[0][1]) == "What say you to that?" and stamp_of(sh[0][1]) == 840
              and voice_of(sh[2][1]) == "whisper")
        check("round trip: a typed '(to be fair)' stays the lord's own words",
              str(sh[3][1]) == "(to be fair) I typed this." and addressee_of(sh[3][1]) is None)
        check("round trip: it renders in the label",
              when.render_line(sh[0][0], sh[0][1])
              == f'{P_NAME} (to {A_NAME}, {when.clock(840)}): "What say you to that?"')
    rc = sc.peek_restored_company() or {}
    tr = rc.get("transcript", [])
    check("round trip: the client's restored transcript text is the words as typed",
          len(tr) == 4 and tr[0]["text"] == "What say you to that?")

    # (b) an OLD save: no 'to' key, the addressee written into the lord's text
    old_blob = json.dumps({
        "room": p_room, "parley": sorted([A_ID, B_ID]), "follow": {}, "present": [],
        "saved_min": 850,
        "history": [
            {"speaker_name": P_NAME, "speaker_id": "player",
             "text": f"(to {A_NAME}) What say you to that?", "at": 840,
             "whisper": False, "voice": None, "kind": "speech"},
            {"speaker_name": A_NAME, "speaker_id": A_ID, "text": "I say nothing.",
             "at": 841, "whisper": False, "voice": None, "kind": "speech"},
            {"speaker_name": P_NAME, "speaker_id": "player",
             "text": "(to all) Hear me, all.", "at": 842,
             "whisper": True, "voice": "whisper", "kind": "speech"},
            {"speaker_name": P_NAME, "speaker_id": "player",
             "text": "(to be fair) I typed this.", "at": 843,
             "whisper": False, "voice": None, "kind": "speech"},
        ],
        "character_moods": {}, "is_whispering": False, "player_whispering": False,
        "parley_stances": {}, "turns_since_last_speech": {A_ID: 0, B_ID: 0},
        "parley_poses": {}, "parley_entry_reason": {},
    }, separators=(",", ":"))
    restore(old_blob)
    sh = list(main.session_history)
    check("old save: four lines restored", len(sh) == 4)
    if len(sh) == 4:
        check("old save: the prefix is stripped off the lord's text and set as the attribute",
              str(sh[0][1]) == "What say you to that?" and addressee_of(sh[0][1]) == A_NAME
              and stamp_of(sh[0][1]) == 840, repr(sh[0][1]))
        check("old save: '(to all)' converts, the whisper stays",
              str(sh[2][1]) == "Hear me, all." and addressee_of(sh[2][1]) == "all"
              and voice_of(sh[2][1]) == "whisper")
        check("old save: an NPC's line and a lower-case '(to be fair)' are untouched",
              str(sh[1][1]) == "I say nothing." and addressee_of(sh[1][1]) is None
              and str(sh[3][1]) == "(to be fair) I typed this." and addressee_of(sh[3][1]) is None)
        check("old save: it then renders in the label, not in the words",
              when.render_line(sh[0][0], sh[0][1])
              == f'{P_NAME} (to {A_NAME}, {when.clock(840)}): "What say you to that?"')
    rc = sc.peek_restored_company() or {}
    tr = rc.get("transcript", [])
    check("old save: the client's restored transcript shows the words as typed",
          len(tr) == 4 and tr[0]["text"] == "What say you to that?"
          and tr[2]["text"] == "Hear me, all." and tr[2]["whisper"] is True)
    reset()
    main.conn.execute("MATCH (g:GameState) SET g.scene_company = $v", {"v": ""})

# ===========================================================================
# 6. The chat door's filing helper
# ===========================================================================
check("addressee_label: a label is itself, nobody is 'all'",
      pt.addressee_label(RHI) == RHI and pt.addressee_label(None) == "all"
      and pt.addressee_label("") == "all")
check("parley_turn no longer builds a '(to X)' text stamp", not hasattr(pt, "addressee_stamp"))

# ===========================================================================
# 7. Addressee by ID (town-talk fix 1): masked label renders `to you` for the
#    addressee's own prompt and keeps the mask for anyone else; old Said with
#    no `to_id` still renders by name.
# ===========================================================================
_SAE_ID, _GWE_ID = "ch_probe_sae", "ch_probe_gwe"
_s_mask = said("Say, what's your name?", _AT, to="A stranger", to_id=_SAE_ID)
check("to_id: said() keeps to_id alongside masked label",
      addressee_of(_s_mask) == "A stranger" and addressee_id_of(_s_mask) == _SAE_ID)
check("to_id: said(existing, new_at) preserves to_id",
      addressee_id_of(said(_s_mask, _AT + 3)) == _SAE_ID)
check("to_id: overriding to with another label clears stale to_id",
      addressee_of(said(_s_mask, _AT, to="Hugh")) == "Hugh"
      and addressee_id_of(said(_s_mask, _AT, to="Hugh")) is None)
check("to_id: carry(), pickle and deepcopy preserve to_id",
      addressee_id_of(carry(_s_mask)) == _SAE_ID
      and addressee_id_of(carry(_s_mask, "other")) == _SAE_ID
      and addressee_id_of(pickle.loads(pickle.dumps(_s_mask))) == _SAE_ID
      and addressee_id_of(copy.deepcopy(_s_mask)) == _SAE_ID)
check("to_id: masked line renders `to you` in the addressee's own prompt",
      rl(_s_mask, reader="Sæthryth Dyer", reader_id=_SAE_ID)
      == f'Count Bohemond (to you, {_CLK}): "Say, what\'s your name?"')
check("to_id: masked line stays `to A stranger` in anyone else's prompt",
      rl(_s_mask, reader="Gwerful Atwood", reader_id=_GWE_ID)
      == f'Count Bohemond (to A stranger, {_CLK}): "Say, what\'s your name?"')
check("to_id: transcript_lines / render_transcript pass reader_id through",
      when.transcript_lines([("Count Bohemond", _s_mask)], now=_AT,
                            reader="Sæthryth Dyer", reader_id=_SAE_ID)
      == [f'Count Bohemond (to you, {_CLK}): "Say, what\'s your name?"']
      and when.render_transcript([("Count Bohemond", _s_mask)], now=_AT,
                                 reader="Gwerful Atwood", reader_id=_GWE_ID)
      == f'Count Bohemond (to A stranger, {_CLK}): "Say, what\'s your name?"\n')
_ex_sae = main.format_recent_exchanges(
    [("Count Bohemond", _s_mask)],
    {"id": _SAE_ID, "name": "Sæthryth Dyer"}, own_turns=3, min_lines=3, max_lines=6)
_ex_gwe = main.format_recent_exchanges(
    [("Count Bohemond", _s_mask)],
    {"id": _GWE_ID, "name": "Gwerful Atwood"}, own_turns=3, min_lines=3, max_lines=6)
check("to_id: format_recent_exchanges reads `to you` for the addressee and mask for another",
      f'- Count Bohemond (to you, {_CLK}): "Say, what\'s your name?"' in _ex_sae
      and f'- Count Bohemond (to A stranger, {_CLK}): "Say, what\'s your name?"' in _ex_gwe,
      f"sae={_ex_sae!r} gwe={_ex_gwe!r}")
# Old pickled Said without a `to_id` attribute falls back to name matching.
_s_old = Said("Speak.", _AT, to=RHI)
delattr(_s_old, "to_id")
check("to_id: old Said lacking to_id attribute still renders `to you` by name",
      addressee_id_of(_s_old) is None
      and rl(_s_old, reader=RHI, reader_id="cid_any")
      == f'Count Bohemond (to you, {_CLK}): "Speak."'
      and rl(_s_old, reader="Hugh", reader_id="cid_other")
      == f'Count Bohemond (to {RHI}, {_CLK}): "Speak."')

# ===========================================================================
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
