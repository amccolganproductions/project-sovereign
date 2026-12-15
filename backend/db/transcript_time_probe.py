"""
Transcript time — WHEN a line was said, in every prompt that shows a talk.

Pins db/when.py and its wiring (2026-09-23):

  A. The helper, pure: every gap-beat boundary, the date-header rule, the
     clock stamp, the memory-date prefix, the reply guard on copied shapes,
     and the stamping containers (Transcript / WitnessBook / Said / carry).
  B. The world: the clock doors feed the stamper; main's and NpcParley's
     transcripts stamp at append; and each of the nine prompt sections shows
     its lines/items the decided way — captured from the real builders with a
     fake client, and printed as SAMPLE blocks for review:
       (1) dialogue transcript + short-term memories   (2) council poll +
       voter memories   (3) idle decide memories + rumours   (4) idle opening
       memories   (5) letter replies' earlier letters   (6) NPC scene
       transcript   (7) courtship close   (8) pastime notes
       (9) reckoning transcript + shared history
     plus the bid query, which renders the same transcript the same way.

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe transcript_time_probe -v
"""
import copy
import datetime
import json
import re
import os
import pickle
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import when  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def sample(title, text):
    print(f"\n===== SAMPLE {title} =====\n{text.rstrip()}\n===== END =====\n")


D0 = datetime.date(1066, 2, 12)
T0 = D0.toordinal() * 1440          # 12 February 1066, midnight


def at(day_offset, hh, mm):
    return T0 + day_offset * 1440 + hh * 60 + mm


# =========================================================================
# A. THE HELPER
# =========================================================================

GAPS = [
    (0, None), (14, None),
    (15, "*A quarter of an hour passes.*"), (22, "*A quarter of an hour passes.*"),
    (23, "*Half an hour passes.*"), (37, "*Half an hour passes.*"),
    (38, "*Three quarters of an hour pass.*"), (52, "*Three quarters of an hour pass.*"),
    (53, "*An hour passes.*"), (89, "*An hour passes.*"),
    (90, "*Two hours pass.*"), (149, "*Two hours pass.*"),
    (150, "*Three hours pass.*"), (600, "*Ten hours pass.*"),
    (1409, "*Twenty-three hours pass.*"), (1410, "*Twenty-three hours pass.*"),
    (1439, "*Twenty-three hours pass.*"),
    (1440, "*A day passes.*"), (2879, "*A day passes.*"),
    (2880, "*Two days pass.*"), (20 * 1440, "*Twenty days pass.*"),
    (21 * 1440, "*21 days pass.*"), (-30, None),
]
bad = [(m, when.gap_words(m), w) for m, w in GAPS if when.gap_words(m) != w]
check("A1 every gap-beat boundary reads as decided", not bad, str(bad))

check("A2 a day in words: '12 February 1066'",
      when.day_words(D0) == "12 February 1066"
      and when.day_words(at(0, 10, 32)) == "12 February 1066"
      and when.day_words(datetime.datetime(1066, 2, 12, 9)) == "12 February 1066")
check("A2 the header line", when.date_header(D0) == "— 12 February 1066 —")
check("A2 a memory item is prefixed by its own date",
      when.dated("I saw the smith.", D0) == "(12 February 1066) I saw the smith."
      and when.dated("x", at(-1, 3, 0)) == "(11 February 1066) x")
check("A2 no date, no prefix (None, 0 — the EventNode default)",
      when.dated("x", None) == "x" and when.dated("x", 0) == "x"
      and when.dated("x", "") == "x")
check("A2 the clock is scene_context.clock_str",
      when.clock(at(0, 22, 32)) == "10:32 PM" and when.clock(at(0, 0, 5)) == "12:05 AM")

S = when.Said
check("A3 a stamped spoken line",
      when.render_line("Ann", S("Well met.", at(0, 10, 32)))
      == 'Ann (10:32 AM): "Well met."')
check("A3 an unstamped line is exactly the old shape",
      when.render_line("Ann", "Well met.") == 'Ann: "Well met."'
      and when.render_line("Ann", "Well met.", quoted=False) == "Ann: Well met.")
check("A3 a stage direction stands bare, stamped or not",
      when.render_line("Ann", S("*Ann bows.*", at(0, 10, 32))) == "*Ann bows.*"
      and when.render_line("Ann", "*Ann bows.*", bullet="- ") == "- *Ann bows.*")
check("A3 unquoted and bulleted",
      when.render_line("Ann", S("Well met.", at(0, 9, 5)), quoted=False, bullet="- ")
      == "- Ann (9:05 AM): Well met.")
check("A3 a line filed already quoted is not quoted twice (the page's "
      "greeting rendered as \"\"...\"\", 2026-09-29)",
      when.render_line("Njal", S('"God save you, my lord."', at(0, 14, 0)))
      == 'Njal (2:00 PM): "God save you, my lord."'
      and when.render_line("Njal", '"Aye."') == 'Njal: "Aye."')

same_day = [("Ann", S("One.", at(0, 10, 0))), ("Bo", S("Two.", at(0, 10, 3))),
            ("Ann", S("Three.", at(0, 10, 18))), ("Bo", S("Four.", at(0, 12, 40)))]
got = when.transcript_lines(same_day, now=at(0, 13, 0))
check("A4 a same-day transcript gets no header, beats only at >= 15 min",
      got == ['Ann (10:00 AM): "One."', 'Bo (10:03 AM): "Two."',
              "*A quarter of an hour passes.*", 'Ann (10:18 AM): "Three."',
              "*Two hours pass.*", 'Bo (12:40 PM): "Four."'], str(got))
yday = [("Ann", S("Late.", at(-1, 22, 0))), ("Bo", S("Later.", at(-1, 22, 10)))]
got = when.transcript_lines(yday, now=at(0, 8, 0))
check("A4 a transcript all of another day gets one header, before its first line",
      got == ["— 11 February 1066 —", 'Ann (10:00 PM): "Late."',
              'Bo (10:10 PM): "Later."'], str(got))
span = [("Ann", S("Good night.", at(-1, 23, 50))),
        ("Bo", S("*Bo sleeps.*", at(-1, 23, 55))),
        ("Ann", S("Morning.", at(0, 7, 5)))]
got = when.transcript_lines(span, now=at(0, 7, 5))
check("A4 a transcript across midnight: a header per day, the beat before it",
      got == ["— 11 February 1066 —", 'Ann (11:50 PM): "Good night."',
              "*Bo sleeps.*", "*Seven hours pass.*", "— 12 February 1066 —",
              'Ann (7:05 AM): "Morning."'], str(got))
mixed = [("Ann", S("A.", at(0, 9, 0))), ("Bo", "B."), ("Ann", S("C.", at(0, 14, 0)))]
got = when.transcript_lines(mixed, now=at(0, 14, 0))
check("A4 an unstamped line gets no stamp and no beat either side of it",
      got == ['Ann (9:00 AM): "A."', 'Bo: "B."', 'Ann (2:00 PM): "C."'], str(got))
plain = [("Ann", "A."), ("Bo", "*Bo nods.*"), ("Ann", "C.")]
check("A4 an all-unstamped transcript renders as it always did",
      when.render_transcript(plain) == 'Ann: "A."\n*Bo nods.*\nAnn: "C."\n')
got = when.transcript_lines(span, now=at(0, 7, 5), quoted=False, bullet="- ")
check("A4 bulleted: the beat is bulleted, the header stands alone",
      got == ["— 11 February 1066 —", "- Ann (11:50 PM): Good night.",
              "- *Bo sleeps.*", "- *Seven hours pass.*", "— 12 February 1066 —",
              "- Ann (7:05 AM): Morning."], str(got))

# The stamping containers.
when.forget_clock()
tr = when.Transcript()
tr.append(("Ann", "before any clock"))
check("A6 before any clock read a line is simply unstamped",
      when.stamp_of(tr[0][1]) is None and type(tr[0][1]) is str)
when.note_clock(D0, 10 * 60 + 32)
check("A6 note_clock sets the stamper's clock", when.current_abs() == at(0, 10, 32))
tr.append(("Bo", "now"))
tr.insert(0, ("Cy", "inserted"))
tr[2] = ("Ann", "replaced")
check("A6 append / insert / item assignment stamp a plain line NOW",
      [when.stamp_of(t) for _n, t in tr] == [at(0, 10, 32), None, at(0, 10, 32)]
      and tr[1] == ("Ann", "before any clock"),
      str([when.stamp_of(t) for _n, t in tr]))
old = S("said at nine", at(0, 9, 0))
tr.append(("Ann", old))
check("A6 an already-stamped line keeps its own stamp",
      when.stamp_of(tr[-1][1]) == at(0, 9, 0))
tr2 = when.Transcript()
tr2.extend([("Ann", "copied plain"), ("Bo", old)])
tr2 += [("Cy", "added plain")]
check("A6 extend / += never stamp (a batch is a copy), but keep stamps",
      when.stamp_of(tr2[0][1]) is None and when.stamp_of(tr2[1][1]) == at(0, 9, 0)
      and when.stamp_of(tr2[2][1]) is None)
c_un = when.carry("had no stamp")
tr.append(("Ann", c_un))
check("A6 carry marks an unstamped line explicitly — never stamped NOW",
      when.stamp_of(tr[-1][1]) is None)
c_tx = when.carry(old, "said at nine, re-masked")
check("A6 carry keeps the source's stamp through a transform",
      when.stamp_of(c_tx) == at(0, 9, 0) and c_tx == "said at nine, re-masked")
check("A6 a Said survives slicing, list(), copy, deepcopy and pickle",
      when.stamp_of(list(tr)[-2][1]) == at(0, 9, 0)
      and when.stamp_of(tr[-2:][0][1]) == at(0, 9, 0)
      and when.stamp_of(copy.deepcopy(old)) == at(0, 9, 0)
      and when.stamp_of(pickle.loads(pickle.dumps(old))) == at(0, 9, 0))
_cp = copy.deepcopy(tr2)
check("A6 copying a Transcript never stamps its unstamped lines",
      isinstance(_cp, when.Transcript) and isinstance(copy.copy(tr2), when.Transcript)
      and [when.stamp_of(t) for _n, t in _cp] == [None, at(0, 9, 0), None]
      and [when.stamp_of(t) for _n, t in copy.copy(tr2)] == [None, at(0, 9, 0), None])
check("A6 a Said is still a str to every reader",
      old == "said at nine" and ("Ann", old) == ("Ann", "said at nine")
      and json.dumps(old) == '"said at nine"' and old.strip() == "said at nine"
      and old.startswith("said"))
wb = when.WitnessBook()
wb.setdefault("c1", []).append(("Ann", "heard it"))
wb["c2"] = []
wb["c2"].append(("Bo", "heard too"))
check("A7 WitnessBook: setdefault and item assignment both stamp as heard",
      isinstance(wb["c1"], when.Transcript) and isinstance(wb["c2"], when.Transcript)
      and when.stamp_of(wb["c1"][0][1]) == at(0, 10, 32)
      and when.stamp_of(wb["c2"][0][1]) == at(0, 10, 32))

GUARD = [
    ('Ann (10:32 PM): "Well met, my lord."', "Well met, my lord."),
    ("(10:32 PM) Well met.", "Well met."),
    ("(9:05 AM): Well met.", "Well met."),
    ('— 12 February 1066 —\nAnn (9:05 AM): "Hello."', "Hello."),
    ("— 3 March 1066 — The roads are bad.", "The roads are bad."),
    ("Lady Aldgyth of Ely (10:32 PM): I come.", "I come."),
    ("Aye, my lord.", "Aye, my lord."),
    ("We met by the well at ten, my lord.", "We met by the well at ten, my lord."),
    ("It has been a long day for all of us, my lord, since (10:32 PM).",
     "It has been a long day for all of us, my lord, since (10:32 PM)."),
    ("It was 12 February 1066 when he came.", "It was 12 February 1066 when he came."),
    ('"Quoted, but no stamp."', '"Quoted, but no stamp."'),
    ("Ann: well met", "Ann: well met"),
    ("", ""),
]
gbad = [(i, when.strip_copied_stamp(i), o) for i, o in GUARD
        if when.strip_copied_stamp(i) != o]
check("A8 the reply guard cuts a copied stamp/header and nothing else",
      not gbad, str(gbad))

# =========================================================================
# B. THE WORLD
# =========================================================================

import main  # noqa: E402  — boots the world copy exactly as uvicorn would
import parley_session  # noqa: E402
import world_clock  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402

conn = main.conn


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


check("A5 an unstamped transcript renders byte-identical to main's old loop",
      when.render_transcript(plain)
      == "".join(main._render_history_line(s, t) for s, t in plain))


class _Msg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = ""


class _Resp:
    def __init__(self, content):
        self.choices = [type("Ch", (), {"message": _Msg(content)})()]


class FakeClient:
    """Records every request; answers with `reply` (a str or a callable)."""

    def __init__(self, reply):
        self.calls = []
        self.reply = reply
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                r = outer.reply(kw) if callable(outer.reply) else outer.reply
                return _Resp(r)
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()

    def msg(self, role, i=-1):
        return next(m["content"] for m in self.calls[i]["messages"]
                    if m["role"] == role)


TURN = ('{"thought": "t", "action": "", "speech": %s, "stated_facts": {}, '
        '"change_clothing": null, "whisper": false, "leave_room": false, '
        '"approve_join": null, "order": null}')


def block(text, head, stop_prefixes, stop_blank=False):
    """The lines of `text` from the line starting `head` up to the first line
    starting with any of `stop_prefixes` (or the first blank line)."""
    lines = text.splitlines()
    try:
        i = next(k for k, ln in enumerate(lines) if ln.startswith(head))
    except StopIteration:
        return ""
    out = [lines[i]]
    for ln in lines[i + 1:]:
        if any(ln.startswith(p) for p in stop_prefixes):
            break
        if stop_blank and not ln.strip():
            break
        out.append(ln)
    return "\n".join(out)


def set_clock(date, minute):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": date, "t": int(minute)})
    world_clock.read_clock(conn)      # the door the stamper hears


# --- B1. the clock doors feed the stamper --------------------------------
when.forget_clock()
g_date, g_time = world_clock.read_clock(conn)
check("B1 world_clock.read_clock feeds the stamper",
      when.current_abs() == world_clock.tick_index(conn))
world_clock.write_clock(conn, 7)
check("B1 world_clock.write_clock feeds the stamper",
      when.current_abs() == world_clock.tick_index(conn))
when.forget_clock()
de.now_abs(conn)
check("B1 drama_engine.game_clock (now_abs) feeds the stamper",
      when.current_abs() == world_clock.tick_index(conn))

check("B2 main's transcript and witnessed book stamp",
      isinstance(main.session_history, when.Transcript)
      and isinstance(main.witnessed_history, when.WitnessBook))
_np = parley_session.NpcParley()
check("B2 an NpcParley's transcript and witnessed book stamp",
      isinstance(_np.history, when.Transcript)
      and isinstance(_np.witnessed, when.WitnessBook))

# --- the cast ---------------------------------------------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id "
           "ORDER BY c.id LIMIT 1")[0][0]
from db import noble_travel  # noqa: E402
from db import roster as _roster  # noqa: E402
fort_id = noble_travel._fort_of(pid)
members = [m for m in _roster.fort_roster(conn, fort_id, exclude_player=True)
           if not m.get("is_placeholder")]
members.sort(key=lambda m: m["id"])
check("B cast: the player's fort has two enriched souls", len(members) >= 2)
A_ID, B_ID = members[0]["id"], members[1]["id"]
player, _npcs0 = main.fetch_characters(conn, scene_ids={A_ID, B_ID})
cast = {c["id"]: c for c in _npcs0}
npc_a, npc_b = cast.get(A_ID), cast.get(B_ID)
check("B cast: both sheets load", npc_a is not None and npc_b is not None)
PNAME = player["name"]

today = world_clock.read_clock(conn)[0]
set_clock(today, 10 * 60)                       # 10:00 AM today
NOW0 = world_clock.tick_index(conn)

# --- (1) THE DIALOGUE: transcript ------------------------------------------
main.session_history.clear()
main.session_history.append((PNAME, "Is the hall made ready for the feast?"))
world_clock.write_clock(conn, 2)
main.session_history.append((npc_a["name"], "*inclines her head.* It is, my lord. "
                                            "The trestles are up."))
world_clock.write_clock(conn, 125)              # two hours and five minutes
main.session_history.append((npc_a["name"], f"*{npc_a['name']} halts at the gallery.*"))
main.session_history.append((PNAME, "And the wine from Rouen?"))
world_clock.write_clock(conn, 1)
main.session_history.append((npc_a["name"], "Racked this morning, my lord."))
hist = list(main.session_history)
check("(1) the live transcript stamped every line at append",
      [when.stamp_of(t) for _n, t in hist]
      == [NOW0, NOW0 + 2, NOW0 + 127, NOW0 + 127, NOW0 + 128])

# A short-term memory, written by the real verbatim writer (it keeps stamps).
YDAY = (NOW0 // 1440 - 1) * 1440                  # yesterday, midnight
main.write_scene_stm(A_ID, [(PNAME, when.Said("Where is the steward?", YDAY + 900)),
                            (npc_a["name"], when.Said("In the undercroft, my lord.",
                                                      YDAY + 902)),
                            (npc_a["name"], when.Said("He has the keys.",
                                                      YDAY + 950))])
fake = FakeClient(TURN % json.dumps('Ann (10:32 AM): "Aye, my lord."'))
out = main.run_dialogue_generation(fake, npc_a, hist, conn, [player, npc_a, npc_b])
user1, sys1 = fake.msg("user"), fake.msg("system")
convo = block(user1, "THE CONVERSATION SO FAR", ("THE MOMENT",))
check("(1) the dialogue transcript shows each line's clock",
      f"{PNAME} (10:00 AM):" in convo and f"{npc_a['name']} (10:02 AM):" in convo
      and f"{npc_a['name']} (12:08 PM):" in convo, convo)
check("(1) a two-hour gap is a bare beat between its two lines",
      "*Two hours pass.*" in convo
      and convo.index("(10:02 AM)") < convo.index("*Two hours pass.*")
      < convo.index("halts at the gallery"), convo)
check("(1) the stage direction stands bare, a same-day talk has no header",
      f"\n*{npc_a['name']} halts at the gallery.*" in convo and "— " not in convo)
# THE LAST WORD SPOKEN became THE LAST EXCHANGES (10-02): the tail of the
# talk, the soul's own lines labelled "(you, ...)" beside its thoughts.
_ex = block(user1, "THE LAST EXCHANGES", ("THE VOICE IS YOURS",))
check("(1) the last word spoken carries its stamp too",
      f"- {npc_a['name']} (you, 12:08 PM): \"Racked this morning, my lord.\"" in _ex, _ex)
check("(1) the reply guard cut the copied stamp from the speech",
      out[2] == "Aye, my lord.", repr(out[2]))
stm = block(user1, "* SHORT-TERM MEMORIES", ("* LONG-TERM", "* SUMMONED", "Those present,"),
            stop_blank=True)
check("(1) short-term memories carry their own date",
      f"  - ({when.day_words(NOW0)}) Witnessed Conversation:" in stm, stm[:400])
check("(1) the persisted verbatim record kept each line's hour, its day and gap",
      "(3:00 PM): Where is the steward?" in stm
      and f"— {when.day_words(NOW0 - 1440)} —" in stm
      and "- *Three quarters of an hour pass.*" in stm, stm[:700])
sample("(1) dialogue — THE CONVERSATION SO FAR", convo)
sample("(1) dialogue — SHORT-TERM MEMORIES (cached side)", stm)

# The same talk crossing a day, for the header.
span_hist = [(PNAME, when.Said("Sit with me a while.", YDAY + 23 * 60 + 40)),
             (npc_a["name"], when.Said("Gladly, my lord.", YDAY + 23 * 60 + 44))] + hist
fake_s = FakeClient(TURN % json.dumps("Aye."))
main.run_dialogue_generation(fake_s, npc_a, span_hist, conn, [player, npc_a, npc_b])
convo_s = block(fake_s.msg("user"), "THE CONVERSATION SO FAR", ("THE MOMENT",))
check("(1) a talk across midnight: a header per day, the beat before the new day",
      convo_s.count("— ") == 2 and f"— {when.day_words(NOW0)} —" in convo_s
      and convo_s.index("*Ten hours pass.*") < convo_s.index(f"— {when.day_words(NOW0)} —"),
      convo_s)
sample("(1) dialogue — a talk that crossed midnight", convo_s)

# --- the bid query renders the same lines the same way -----------------------
fake_b = FakeClient('{"bids": []}')
try:
    main.run_unified_bid_query(fake_b, [npc_a, npc_b], hist, player, conn)
except Exception as exc:
    print(f"(bid query raised after the call, as a fake answer may: {exc})")
bid_user = fake_b.msg("user") if fake_b.calls else ""
check("(bid) the bid query shows the same stamped lines and beat",
      f"{PNAME} (10:00 AM):" in bid_user and "*Two hours pass.*" in bid_user,
      bid_user[:400])

# --- (2) THE COUNCIL POLL ------------------------------------------------------
from db import council_division as cdiv  # noqa: E402
head = cdiv.poll_head("That the garrison be brought up to strength before Lady Day.",
                      npc_a["name"], npc_b["name"], hist)
debate = head[head.find("--- THE DEBATE ---"):]
check("(2) the council poll's debate is stamped, with its beat",
      f"{PNAME} (10:00 AM):" in debate and "*Two hours pass.*" in debate, debate)
check("(2) the poll head is one fixed string (absolute stamps)",
      cdiv.poll_head("That the garrison be brought up to strength before Lady Day.",
                     npc_a["name"], npc_b["name"], hist) == head)
dossier = main._voter_dossier(A_ID, pid)
carry_blk = dossier[dossier.find("What you carry with you:"):]
check("(2) the voter's memories are dated",
      carry_blk.startswith("What you carry with you:")
      and all(ln.startswith("  - (") for ln in carry_blk.splitlines()[1:]
              if ln.startswith("  - ")), carry_blk[:400])
sample("(2) council poll — THE DEBATE (shared head)", debate)
sample("(2) council poll — What you carry with you (voter tail)", carry_blk[:1200])

# --- (3) IDLE DECIDE: memories + rumours -----------------------------------------
roster = de._load_roster(conn, fort_id)
subj = next((m for m in roster if m["cid"] == A_ID), None) \
    or next((m for m in roster if not m["is_placeholder"]), None)
now3 = world_clock.tick_index(conn)
locations = dict(main.character_locations)
ctx = ie._snapshot_context(conn, fort_id, subj, roster, locations, pid, now3)
mems3 = ctx.get("you_remember") or []
check("(3) the idle brain's memories are each dated",
      bool(mems3) and all(m.startswith("(") and ") " in m for m in mems3),
      str(mems3[:3]))
# Rumours: the world's own if this soul knows any; otherwise one event, real
# renderer, with the knowledge gates stubbed so the block is forced to show.
news = None
for m in roster:
    try:
        news = de.gossip_block(conn, m["cid"], "any news?", now3,
                               de.date_of_abs(now3).isoformat())
    except Exception:
        news = None
    if news:
        break
if not news:
    _saved = (de._active_events, de.knows, de.spread, de._pin_says_distorted)
    ev = {"id": "ev_probe", "subject_id": "x1", "target_id": "x2",
          "juiciness": 5, "abs_minute": now3 - 3 * 1440 - 200,
          "created_date": None, "state": "rumor", "template_key": "",
          "detail_obj": {"cast": {"a_name": "Wulfstan", "b_name": "Edith"}}}
    de._active_events = lambda _c: [ev]
    de.knows = lambda *_a, **_k: True
    de.spread = lambda *_a, **_k: 0.5
    de._pin_says_distorted = lambda *_a, **_k: False
    _rt = de.render_text
    de.render_text = lambda _e, _v: ("Wulfstan the reeve was seen leaving "
                                     "Edith's door before dawn.")
    try:
        news = de.gossip_block(conn, A_ID, "any news?", now3,
                               de.date_of_abs(now3).isoformat())
    finally:
        (de._active_events, de.knows, de.spread, de._pin_says_distorted) = _saved
        de.render_text = _rt
    news_src = "one stubbed event (no soul in this world knows a live rumour)"
else:
    news_src = "the world's own rumours"
check("(3) a rumour is dated by its event",
      bool(news) and all(ln.startswith("- (") for ln in news.splitlines()[1:]),
      str(news))
_own_news = ctx.get("news")
check("(3) the snapshot's own news is None or a clean list of items (the "
      "dialogue's instruction header is not carried into an idle turn)",
      _own_news is None
      or (isinstance(_own_news, list) and _own_news
          and all(isinstance(x, str) and x.strip()
                  and "hold your tongue" not in x for x in _own_news)))
_clean_news = ie._news_items(news)
check("(3) _news_items: header gone, every item dated and said; an empty "
      "dated item is dropped; a block with no items is None",
      isinstance(_clean_news, list) and _clean_news
      and all(x.startswith("(") and "hold your tongue" not in x
              for x in _clean_news)
      and ie._news_items("HEADER (raise it)\n- (1 January 1066) \n"
                         "- (2 January 1066) Edith wept.")
      == ["(2 January 1066) Edith wept."]
      and ie._news_items("HEADER only") is None
      and ie._news_items(None) is None)
# The snapshot's own shape for ctx["news"] is the CLEAN LIST (the check above);
# the raw block is the dialogue's, with its instruction header.
ctx["news"] = _clean_news
fake3 = FakeClient('{"reasoning": "r", "intent": "idle", "doing": "waits", '
                   '"opening": "(10:32 AM) My lord.", "letter_body": null, '
                   '"again_min": 60}')
dec3 = ie._decide_llm(fake3, ctx)
# Idle v2 (2026-10-06): the user message is headed prose, not a JSON object.
# The protection is the same - a month-old grudge must not read like this
# morning's, and a rumour carries its date - and v2 meets it by splitting the
# memories under two headings: today's and yesterday's under "Today and
# yesterday:" (that heading is their date), every older one with its own date
# in front; the news items, dated, under WHAT YOU KNOW OF OTHERS.
u3 = fake3.msg("user")
_rec3 = ctx.get("memories_recent") or []
_old3 = ctx.get("memories_older") or []
check("(3) the decide prompt carries the dated memories and rumours",
      bool(_rec3 or _old3) and "WHAT YOU REMEMBER" in u3
      and all(m["text"].strip() in u3 for m in _rec3)
      and (not _rec3 or "Today and yesterday:" in u3)
      and all(m["dated"].startswith("(") and m["dated"].strip() in u3
              for m in _old3)
      and "WHAT YOU KNOW OF OTHERS" in u3
      and all(n.strip() in u3 for n in _clean_news[:3]),
      u3[u3.find("WHAT YOU REMEMBER"):][:600])
check("(3) the opening a decision carries is guarded too",
      dec3.get("opening") == "My lord.", repr(dec3.get("opening")))
sample("(3) idle decide — WHAT YOU REMEMBER", u3[u3.find("WHAT YOU REMEMBER"):][:1500])
sample(f"(3) idle decide — WHAT YOU KNOW OF OTHERS ({news_src})",
       u3[u3.find("WHAT YOU KNOW OF OTHERS"):][:800])

# --- (4) IDLE OPENING ----------------------------------------------------------------
# Retired 11-30 (PLAN_opener): no walk-up line is written any more - a seeker's first
# word is a turn of the parley, whose prompt (memories dated, stamps cut) is (1)'s.
check("(4) the opening writer is retired: her first word is a parley turn",
      not hasattr(ie, "_write_opening") and not hasattr(ie, "_queue_opening_writer"))

# --- (5) LETTERS -----------------------------------------------------------------------
from db import post_engine as pe  # noqa: E402
set_clock(today - datetime.timedelta(days=9), 9 * 60)
l1 = pe.create_letter(conn, pid, A_ID, "The roads to the fen are washed out; "
                                        "send word of the flocks.", origin="player")
set_clock(today - datetime.timedelta(days=4), 16 * 60)
l2 = None
if l1:
    l2 = pe.create_reply(conn, pe.load_letter(conn, l1),
                         "The flocks are folded on the high ground, lord. We "
                         "lost three ewes to the water.")
if l2:
    # The reply has been read — only read/replied/ignored letters recap.
    pe.set_state(conn, pe.load_letter(conn, l2), "read")
set_clock(today, 11 * 60)
l3 = pe.create_letter(conn, pid, A_ID, "Good. Hold them there until the "
                                        "floods go down.", origin="player")
letter3 = pe.load_letter(conn, l3) if l3 else None
check("(5) a three-letter thread was minted", bool(l1 and l2 and l3 and letter3))
snap = pe._reply_snapshot(conn, letter3) if letter3 else {"recap": []}
fake5 = FakeClient(json.dumps({"no_reply": False, "reply_body":
                               "— 12 February 1066 — As you bid, lord."}))
body5 = pe._llm_reply(fake5, snap) if letter3 else None
sys5 = fake5.msg("system") if fake5.calls else ""
d_1, d_2 = (when.day_words(world_clock.tick_index(conn) - 9 * 1440),
            when.day_words(world_clock.tick_index(conn) - 4 * 1440))
# Seen from the recipient: the lord's first letter is "<his name> wrote", her own
# answer "you wrote" (the thread block, post_engine._thread_block, bf1103b: '- <day>, <who> wrote:').
_all5 = "\n".join(m["content"] for m in fake5.calls[-1]["messages"]) if fake5.calls else ""
check("(5) earlier letters are dated by the day they were written",
      bool(re.search(rf"- {re.escape(d_1)}, (?!you )[^\n]+? wrote:", _all5))
      and f"- {d_2}, you wrote:" in _all5, _all5[:900])
check("(5) a copied header is cut from the reply body",
      (body5 or {}).get("body") == "As you bid, lord.", repr(body5))
fake5b = FakeClient(json.dumps({"no_reply": False, "reply_body": "(9:05 AM) Aye.",
                                "reasoning": "r", "again_min": 60}))
ctx5 = {"name": npc_a["name"], "role": "steward", "personality": "dry",
        "letter": {"sender_label": PNAME, "recap": snap.get("recap"),
                   "body": (letter3 or {}).get("body", ""), "intent": "news"}}
dec5 = ie._decide_reply_llm(fake5b, ctx5)
u5 = json.JSONDecoder().raw_decode(fake5b.msg("user"))[0]
check("(5) the idle reply lane sees the same dated letters, and is guarded",
      u5.get("earlier_letters_between_you") == snap.get("recap")
      and dec5.get("letter_body") == "Aye.", repr(dec5.get("letter_body")))
_recap = sys5[sys5.find("Earlier letters between you:"):]
sample("(5) letter reply — earlier letters (post_engine._llm_reply system)",
       _recap[:_recap.find(" Reply STRICT JSON")])
sample("(5) letter reply — earlier_letters_between_you (idle _decide_reply_llm)",
       json.dumps(u5.get("earlier_letters_between_you"), indent=1, ensure_ascii=False))

# --- (6) NPC SCENE -------------------------------------------------------------------------
set_clock(today, 14 * 60)
sess = parley_session.NpcParley([A_ID, B_ID])
sess.history.append((npc_a["name"], "Have you seen the new foal?"))
world_clock.write_clock(conn, 1)
sess.history.append((npc_b["name"], "*laughs.* \"Seen it? I was up half the night with it.\""))
world_clock.write_clock(conn, 40)
sess.history.append((npc_a["name"], "Then you will want your bed."))
fake6 = FakeClient(TURN % json.dumps("Not yet."))
main.run_dialogue_generation(fake6, npc_b, sess.history, conn, [npc_a, npc_b],
                             sess=sess, lane="background")
convo6 = block(fake6.msg("user"), "THE CONVERSATION SO FAR", ("THE MOMENT",))
check("(6) an NPC scene's transcript is stamped, with its 40-minute beat",
      f"{npc_a['name']} (2:00 PM):" in convo6
      and f"{npc_b['name']} (2:01 PM):" in convo6
      and "*Three quarters of an hour pass.*" in convo6
      and f"{npc_a['name']} (2:41 PM):" in convo6, convo6)
sample("(6) NPC scene — THE CONVERSATION SO FAR", convo6)

# --- (7) COURTSHIP CLOSE ----------------------------------------------------------------------
# The courtship chronicler (a model reading the stamped meeting) is deleted:
# the close is settled off the pair's own acts and its ending is fixed text,
# so there is no transcript prompt left to stamp.
from db import romance_engine as rom  # noqa: E402
check("(7) the courtship close asks no model: no chronicler prompt remains",
      not hasattr(rom, "_verdict_llm")
      and rom.closing_line("undecided", 0)
      == rom._CLOSING_LINES[("undecided", "flat")])

# --- (8) PASTIME NOTES ------------------------------------------------------------------------
from db import pastime_engine as pt  # noqa: E402
set_clock(today, 22 * 60 + 30)
start = world_clock.tick_index(conn)
blob = pt._new_blob(pid, "sleep", 480, start, {}, "deed_handoff")
pt._save(conn, blob)
world_clock.write_clock(conn, 60)
pt.on_tick(conn, 60, ["The watch changes on the gate."], {})
world_clock.write_clock(conn, 120)
pt.on_tick(conn, 120, ["A dog barks in the yard below."], {})
world_clock.write_clock(conn, 240)
pt.on_tick(conn, 240, ["Rain on the shutters."], {})
blob = pt._load(conn)
check("(8) each pastime note is stamped as it is noted",
      blob.get("notes_at") == [start + 60, start + 180, start + 420],
      str(blob.get("notes_at")))
_no = pt._no_llm
pt._no_llm = lambda: False
fake8 = FakeClient("You sleep.")
try:
    pt._vignette(fake8, blob, "SCENE", False)
finally:
    pt._no_llm = _no
u8 = fake8.msg("user")
notes8 = u8[u8.find("Happenings during the span:"):]
check("(8) the vignette's notes carry their clock, a header per day across midnight",
      "- (11:30 PM) The watch changes on the gate." in notes8
      and notes8.count("— ") == 2 and "- (5:30 AM) Rain on the shutters." in notes8,
      notes8)
old_blob = dict(blob, notes_at=[])
check("(8) an older blob's notes stand as they always did",
      pt._note_lines(old_blob) == [f"- {n}" for n in blob["notes"]])
same_day_blob = dict(blob, started_abs=at(0, 9, 0), elapsed=120,
                     notes_at=[at(0, 9, 30), at(0, 10, 0), at(0, 10, 50)])
check("(8) no header when the span stays within one day",
      not any(ln.startswith("— ") for ln in pt._note_lines(same_day_blob)))
pt.clear(conn)
sample("(8) pastime vignette — Happenings during the span", notes8)

# --- (9) RECKONING -------------------------------------------------------------------------------
from db import reckoning as rk  # noqa: E402
parts = [{"id": A_ID, "name": npc_a["name"], "visible_traits": [], "values": [],
          "soul": "", "secret": "", "hidden_traits": [], "goals": []},
         {"id": B_ID, "name": npc_b["name"], "visible_traits": [], "values": [],
          "soul": "", "secret": "", "hidden_traits": [], "goals": []}]
up9 = rk._user_prompt(parts, list(sess.history), [], conn=conn)
conv9 = up9[up9.find("THE CONVERSATION (in order):"):]
check("(9) the referee reads a stamped conversation",
      f"{npc_a['name']} (2:00 PM): Have you seen the new foal?" in conv9, conv9)
rel9 = up9[up9.find("STANDING RELATIONSHIPS"):up9.find("THE CONVERSATION")] \
    if "STANDING RELATIONSHIPS" in up9 else ""
_about_ok = True
try:
    rows("MATCH (a:Character)-[:HAS_MEMORY]->(m:MemoryNode)-[:ABOUT]->(b:Character) "
         "RETURN count(*)")
except Exception as exc:
    _about_ok = False
    print(f"NOTE (9) the shared-history query's [:ABOUT] table does not exist in "
          f"this world ({str(exc)[:90]}) — that list is always empty; dated "
          f"when it does show.")
if "shared history:" in rel9:
    check("(9) shared-history memories are dated",
          "shared history: (" in rel9, rel9)
sample("(9) reckoning — THE CONVERSATION", conv9)
sample("(9) reckoning — STANDING RELATIONSHIPS & SHARED HISTORY", rel9 or "(none rendered)")

# --- (10) THE ARM'S LEADER IS TOLD (walk-together leftover, 2026-10-11) -----------------------
# pose_of answers the abreast note only on the follower; the leader's own
# prompt must still say she holds someone, and that the hold walks together.
from db import idle_engine as _ie10  # noqa: E402
_ie10._notes.setdefault(B_ID, {})["follow"] = {
    "abreast": True, "t_cid": A_ID, "t_name": npc_a["name"], "is_player": False,
    "reason": "hold", "on_lost": "end"}
fake10 = FakeClient(TURN % json.dumps("Come, then."))
main.run_dialogue_generation(fake10, npc_a, list(main.session_history), conn,
                             [player, npc_a, npc_b])
up10 = fake10.msg("user")
_held10 = next((ln for ln in up10.splitlines()
                if ln.startswith("YOUR OWN BODY, HELD")), "")
check("(10) an NPC whose arm is taken is told she holds them",
      "arm-in-arm with" in _held10, _held10 or up10[-1500:])
check("(10) ... and that the hold walks together or not at all",
      "You walk together or not at all" in _held10, _held10)
_ie10._notes.get(B_ID, {}).pop("follow", None)

main.session_history.clear()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
