"""
SCENE TONES AND BUDGETS (plans/idle_prompt_v2.md, "Scene tones and budgets",
2026-10-06) - the plumbing, pinned.

  A. SEEK_PERSON ALWAYS OPENS A SCENE - an `errand`, the seeker as mover, the
     decide-time opening as the scene's own - whether the quarry is already
     beside the seeker at decision time or the hunt ends in finding them. The
     lord as quarry NEVER opens an npc_scene (the staged arrival is the only
     lane), and a busy keep defers the errand (urge kept, retry in five).
  B. BUDGETS, per side: talk 4, meet 5, errand 7, confront 5, proposition 8;
     a date and a tone-less scene keep MAX_TURNS_EACH.
  C. THE BUDGET IS TOLD - on the VOLATILE tail only (resolve_turn's
     budget_note -> turn_note -> the user message), never system_extra and
     never the system prompt: at the speaker's first prompted line how many
     each side has, on every later turn how many this speaker has left, on the
     last line that it is the last. Read off the scene's real counters: the
     mover's staged opening counts, the walk's arrival top-up is already in
     the number, a date counts too, and a tone-less scene tells nothing.
  D. THE LENGTH RULE FOLLOWS THE TONE - "in passing" (today's text, byte for
     byte) for talk, meet and any scene with no tone; its own rule for errand,
     confront, proposition and date - and the player's parley never carries it.
  E. FLIRT (user, 2026-10-06) - the idle intent `flirt`: two grown souls beside
     each other open a 'flirt' scene (the mover's opening, 5 a side, told its
     budget, the flirt length rule, the exact directives on the cached side);
     love +10 and social +10 are credited to the mover ONLY when the scene
     really opened; someone not in the room, a stranger, no target, a voiceless
     realm, a thin partner and a minor pair brood; a busy keep defers; the lord
     as target becomes a seek_person approach and NEVER an npc_scene.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe scene_tone_probe
"""
import os
import sys
import time
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would

import parley_turn as pt  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
# These checks test the busy-keep QUEUE (idle_engine.DEFER_BUSY_SCENES True =
# queue the scene, 2026-10-17): run them with the switch on.
ie.DEFER_BUSY_SCENES = True
from db import npc_scene  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import romance_engine as rom  # noqa: E402
from db.drama_probe import pick_fort  # noqa: E402
import parley_session as ps  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


ph.assert_single_identity()
conn = main.conn
# bf1107 B-LOOP-3: the romantic lanes honour orientation now; this probe is about scene tone on
# random world souls, so no orientation may decide it (romance_loop_probe has orientation).
conn.execute("MATCH (c:Character) SET c.sexuality = 'Bisexual'")
# ... and the same act at the same person is made once a game DAY now (B-LOOP-2): this probe repeats
# the one flirt / proposition many times in one day, so each _execute starts with a clean ledger.
from db import idle_engine as _ie_fx  # noqa: E402
_ex_fx = _ie_fx._execute


def _ex_fresh(*a, **k):
    try:
        conn.execute("MATCH (x:Decision) WHERE x.kind IN ['flirted', 'sought_intimacy'] DETACH DELETE x")
    except Exception:
        pass
    return _ex_fx(*a, **k)


_ie_fx._execute = _ex_fresh


def rows(q, p=None):
    return ph.rows(conn, q, p)


fort, _n = pick_fort(conn)
if not fort:
    print("SKIP: no staffed fort with plan rooms in this world.")
    sys.exit(0)
prow = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
if not prow:
    print("SKIP: no player in this world.")
    sys.exit(0)
player_id = prow[0][0]
chain = ph.fort_room_chain(conn, fort, want=2)
if not chain or len(chain) < 2:
    print("SKIP: no two connected rooms in this fort.")
    sys.exit(0)

roster = de._load_roster(conn, fort)
NOW = (de.now_abs(conn) // 1440) * 1440 + 11 * 60   # mid-morning, awake
cands = [m for m in roster if not m["is_placeholder"]
         and m["cid"] != player_id and not m.get("is_player")]
souls = []
for m in cands:
    if npc_scene._fit_to_speak(conn, m["cid"]):
        souls.append(m)
    if len(souls) == 2:
        break
if len(souls) < 2:
    print("SKIP: fewer than two enriched souls fit to speak.")
    sys.exit(0)
SA = {"cid": souls[0]["cid"], "name": souls[0]["name"]}
SB = {"cid": souls[1]["cid"], "name": souls[1]["name"]}
A, B = SA["cid"], SB["cid"]
R0, R_FAR = chain[0], chain[-1]
print(f"[probe] fort {fort}\n  rooms: {R0} / {R_FAR}\n"
      f"  souls: {SA['name']} (mover), {SB['name']}")

# --- stand-ins: the model's turns, the reckoning and the memory writers ------
locations = {}
CALLS = []          # one record per generated turn
_RECK = {"n": 0}
_MEMS = []
_STAGED = []        # every _stage_arrival the lord's lane made
_TURN = {"n": 0}

_orig = {
    "resolve": pt.resolve_turn,
    "reck": main.fire_reckoning,
    "mem": main.generate_single_character_memory,
    "parley": getattr(main, "active_parley_members", set()),
    "stage": ie._stage_arrival,
    "date_open": rom.date_open,
    "voice": ie._realm_has_voice,
    "enrich": ie._accost_enrich,
    "fill": ie._needs_fill,
}
from db import door_locks as _dl  # noqa: E402
_orig_shut = _dl.shut_in


def _fake_resolve(*a, **kw):
    winner = a[7]
    sc_ = npc_scene.live()
    CALLS.append({"winner": winner["id"],
                  "scene_note": kw.get("scene_note"),
                  "budget_note": kw.get("budget_note"),
                  "has_budget_kw": "budget_note" in kw,
                  "system_extra": kw.get("system_extra"),
                  "turns_before": dict(sc_["turns"]) if sc_ else {}})
    _TURN["n"] += 1
    # Every line is its own words: the scene's echo guard drops a repeat.
    speech = f"Turn {_TURN['n']}, spoken plainly and in full."
    sess = kw["sess"]
    sess.history.append((winner["name"], speech))
    for mid in list(getattr(sess, "members", []) or []):
        sess.witnessed.setdefault(mid, []).append((winner["name"], speech))
    return {"speech": speech, "action": "", "actions": [],
            "leave_room": False}


def _restore():
    pt.resolve_turn = _orig["resolve"]
    main.fire_reckoning = _orig["reck"]
    main.generate_single_character_memory = _orig["mem"]
    main.active_parley_members = _orig["parley"]
    ie._stage_arrival = _orig["stage"]
    rom.date_open = _orig["date_open"]
    ie._realm_has_voice = _orig["voice"]
    ie._accost_enrich = _orig["enrich"]
    ie._needs_fill = _orig["fill"]
    _dl.shut_in = _orig_shut


def fresh(tone, opening=None, max_turns=None, reason="probe"):
    """A clean stage: both souls in R0, the lord far away, one scene open."""
    ps.release_background()
    npc_scene._scene = None
    for c in (A, B):
        ie._notes.pop(c, None)
        locations[c] = R0
    locations[player_id] = "probe_lord_elsewhere"
    CALLS.clear()
    _TURN["n"] = 0
    ok = npc_scene.open_scene(conn, fort, SA, SB, R0, NOW, opening=opening,
                              reason=reason, tone=tone, locations=locations,
                              max_turns=max_turns)
    sc_ = npc_scene.live()
    if sc_ is not None:
        # A KNOWN PAIR: no masked labels, so nothing about the prompt varies.
        sc_["labels"] = {}
        sc_["sess"].label_maps = {}
    return ok, sc_


def pulse():
    return npc_scene.advance(conn, fort, locations, roster, player_id, [],
                             object(), NOW)


def run_out(limit=80):
    """Pulse until the scene is over."""
    for _ in range(limit):
        pulse()
        if npc_scene.live() is None:
            return True
    return False


def execute(decision, who=SA, ctx_extra=None):
    ctx = {"cid": who["cid"], "name": who["name"], "room": locations.get(who["cid"]),
           "co_present": [], "arc": None, "grudge": None, "flame": None,
           "player_grudge": False}
    ctx.update(ctx_extra or {})
    return ie._execute(conn, fort, ctx, decision, locations, player_id, [])


def reset_stage():
    ps.release_background()
    npc_scene._scene = None
    for c in (A, B):
        ie._notes.pop(c, None)
        locations[c] = R0
    locations[player_id] = "probe_lord_elsewhere"


# A client that records what it was sent and then fails: the prompt is built
# before the call, and the failure path hands it back (scene_walk_probe's way).
class _Boom:
    def __init__(self):
        self.chat = types.SimpleNamespace(
            completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        raise RuntimeError("no model in a probe")


SEP = "\n\n========== USER MESSAGE ==========\n"
# Today's text, spelled out HERE (not read back off the constant): the 'in
# passing' rule talk and meet - and any tone-less scene - must keep byte for byte.
OLD_RULE = ("\nA SCENE, NOT A SPEECH: this is two people talking in passing. "
            "Say your piece in two or three spoken sentences and at most two "
            "beats, then let the other answer — the voluble may run a "
            "sentence longer, never a paragraph.")

try:
    main.character_locations[A] = R0
    main.character_locations[B] = R0
    _p, _all = main.fetch_characters(conn, scene_ids={A, B})
    npc_a = next((c for c in _all if c["id"] == A), None)
    _pair_a = [c for c in _all if c["id"] in (A, B)]
    check("0 the stage: the mover is in the scene cast and both are in it",
          npc_a is not None and len(_pair_a) == 2)

    main.fire_reckoning = lambda **kw: _RECK.__setitem__("n", _RECK["n"] + 1)
    main.generate_single_character_memory = lambda *a, **kw: _MEMS.append(a)
    _dl.shut_in = lambda *a, **kw: False          # the door law is not on trial
    main.active_parley_members = set()

    # =======================================================================
    # B. BUDGETS, per side, per tone
    # =======================================================================
    print("\n--- B. budgets per tone ---")
    want = {"talk": 4, "meet": 5, "errand": 7, "confront": 5, "proposition": 8}
    check("B1 SCENE_TONES carries the budgets: talk 4, meet 5, errand 7, "
          "confront 5, proposition 8",
          {t: npc_scene.SCENE_TONES[t]["turns"] for t in want} == want,
          str({t: npc_scene.SCENE_TONES[t]["turns"] for t in want}))
    check("B2 dates take their own cap, half a full scene: DATE_TURNS_EACH 8 "
          "(MAX_TURNS_EACH stays 15 for a tone-less scene)",
          npc_scene.DATE_TURNS_EACH == 8 and npc_scene.MAX_TURNS_EACH == 15)
    for t, n in want.items():
        ok, sc = fresh(t)
        if t == "proposition" and not ok:
            print("   (a proposition between this pair is refused by the "
                  "minor fence on this world: the table entry is the pin)")
            continue
        check(f"B3 a {t} scene opens with a per-side cap of {n}",
              ok and sc is not None and sc["max_turns"] == n
              and sc["tone"] == t, f"ok={ok} sc={sc and sc.get('max_turns')}")
    ok, sc = fresh(None)
    check("B4 a tone-less scene keeps MAX_TURNS_EACH",
          ok and sc["max_turns"] == npc_scene.MAX_TURNS_EACH)
    rom.date_open = lambda *a, **kw: {"n": 1, "arc_id": "probe_arc",
                                      "directives": {A: "DATE-A", B: "DATE-B"}}
    ok, sc = fresh("errand")
    check("B5 a DATE outranks any tone and takes DATE_TURNS_EACH",
          ok and sc["date"] and sc["max_turns"] == npc_scene.DATE_TURNS_EACH
          and sc["tone"] is None, f"max={sc and sc.get('max_turns')}")
    check("B6 ...and its sess is a 'date' for the length rule",
          sc["sess"].scene_tone == "date")
    rom.date_open = _orig["date_open"]
    reset_stage()
    for t in ("talk", "meet", "errand", "confront"):
        ok, sc = fresh(t)
        check(f"B7 open_scene hands the {t} tone to the sess for the length "
              f"rule", ok and sc["sess"].scene_tone == t)
    ok, sc = fresh(None)
    check("B8 a tone-less scene leaves the sess's tone None",
          ok and sc["sess"].scene_tone is None)
    reset_stage()

    # =======================================================================
    # D. THE LENGTH RULE FOLLOWS THE TONE (real prompt builder)
    # =======================================================================
    print("\n--- D. the length rule ---")
    _hist = [(SB["name"], "Shall we take the air?")]

    def build(tone="__unset__", lane="background", note=None):
        sess = ps.NpcParley([A, B])
        if tone != "__unset__":
            sess.scene_tone = tone
        cli = _Boom()
        kw = {"turn_note": note} if note else {}
        out = main.run_dialogue_generation(
            cli, npc_a, _hist, conn, _pair_a, sess=sess, lane=lane, **kw)
        full = out[9] or ""
        sysm, _sep, usr = full.partition(SEP)
        return sysm, usr, full

    s_none, u_none, f_none = build()
    if not f_none:
        print("SKIP: no prompt came back to inspect.")
        _restore()
        sys.exit(0)
    check("D1 a sess with no tone reads today's text, byte for byte",
          OLD_RULE in u_none and u_none.count("A SCENE, NOT A SPEECH") == 1)
    for t in ("talk", "meet", None):
        s_t, u_t, _f = build(t)
        check(f"D2 tone {t!r} keeps today's text, byte for byte",
              OLD_RULE in u_t and u_t.count("A SCENE, NOT A SPEECH") == 1
              and u_t == u_none)
    rules = {}
    for t in ("errand", "confront", "proposition", "date"):
        s_t, u_t, _f = build(t)
        rule = npc_scene.LENGTH_RULES[t]
        rules[t] = rule
        check(f"D3 tone {t!r} reads its own rule, once, and not the "
              f"'in passing' text",
              u_t.count(rule) == 1 and u_t.count("A SCENE, NOT A SPEECH") == 1
              and "talking in passing" not in u_t and OLD_RULE not in u_t)
        check(f"D4 ...in the USER tail only: the system prompt is unchanged "
              f"and carries no rule", s_t == s_none
              and "A SCENE, NOT A SPEECH" not in s_t)
        # Only the rule differs from the default prompt.
        # bf1107 B-SCENE-2: a proposition scene is offered only PRIVATE places,
        # so its "places your feet can take you" line legitimately differs.
        import re as _re_d5
        # (and the EMPTY ROOMS line, which reads the same filtered places)
        # The place-list lines are named by kind (the prompt editor's
        # DYN_FEET_KIND_* words): the keep's rooms, the schedule's, the
        # adjoining ones all read the same filtered places. (Recast
        # 2026-11-10, after the prompt shortening: the old pin named only
        # "The places your feet can take you".)
        _nop = lambda s: _re_d5.sub(
            r"(The places your feet can take you|EMPTY ROOMS|"
            r"[ \t]*Rooms in this keep|[ \t]*Where your schedule puts you|"
            r"[ \t]*Adjoining)[^\n]*\n", "", s)
        check(f"D5 ...and the rule is the ONLY change to the user message",
              _nop(u_t.replace(rule, OLD_RULE, 1)) == _nop(u_none))
    check("D6 the five rules are all different texts",
          len({OLD_RULE, *rules.values()}) == 5)
    check("D7 every new rule keeps the prompt law: no quoted example line",
          not any("“" in r or '"' in r for r in rules.values()))
    # The player's parley carries neither the rule nor a budget.
    for label, with_sess in (("plain", False), ("handed a tone-bearing sess", True)):
        sess = ps.NpcParley([A, B])
        sess.scene_tone = "errand"
        cli = _Boom()
        out = main.run_dialogue_generation(
            cli, npc_a, _hist, conn, _pair_a, lane="player",
            **({"sess": sess} if with_sess else {}))
        full = out[9] or ""
        check(f"D8 the PLAYER lane ({label}) has no length rule at all",
              bool(full) and "A SCENE, NOT A SPEECH" not in full
              and "talking in passing" not in full)
    s_p, u_p, f_p = build(lane="player")
    check("D9 ...and the player lane's prompt is the same whatever the "
          "scene constants say (no budget, no rule)",
          "THE LENGTH OF THIS TALK" not in f_p
          and "lines left in this talk" not in f_p
          and "LAST line in this talk" not in f_p)

    # =======================================================================
    # C (part 1). THE BUDGET RIDES THE VOLATILE TAIL: the real prompt, the real
    # resolve_turn
    # =======================================================================
    print("\n--- C. the told budget: the prompt and resolve_turn ---")
    NOTE = "BUDGET-MARKER-ONE.\n"
    s_n, u_n, f_n = build("errand", note=NOTE)
    s_e, u_e, f_e = build("errand")
    check("C1 a budget note given as the turn_note is in the USER message once",
          u_n.count(NOTE) == 1)
    check("C2 ...never in the cached system prompt, which is byte-identical",
          NOTE not in s_n and s_n == s_e)
    check("C3 ...and it is the only change to the user message",
          u_n.replace(NOTE, "", 1) == u_e)
    fmt_first = npc_scene.BUDGET_FIRST.format(each=7, left=7)
    s_b, u_b, f_b = build("errand", note=fmt_first)
    check("C4 the real BUDGET_FIRST text lands in the user tail, not the "
          "system side", u_b.count(fmt_first) == 1 and fmt_first not in s_b)

    _gen = []

    def _canned_gen(*a, **kw):
        _gen.append(kw)
        return ("t", "", "Aye.", {}, None, False, False, None, "none",
                "probe prompt", None, {})

    _orig_gen = main.run_dialogue_generation
    _orig_cc = getattr(main, "classify_consummation", None)
    ps.release_background()
    _sess_b = ps.NpcParley([A, B])
    _p2, _all2 = main.fetch_characters(conn, scene_ids={A, B})
    _pair = [c for c in _all2 if c["id"] in (A, B)]
    _nd = {c["id"]: c for c in _pair}
    main.run_dialogue_generation = _canned_gen
    try:
        def real_turn(winner_cid, **kw):
            return pt.resolve_turn(
                main, conn, None, None, _pair, _nd, _pair, _nd[winner_cid],
                {"bid": 10, "interrupt": False, "motive": "Two of them."},
                actor=None, source_text=None, trade_side_effects=False,
                full_brackets=False, sniff_acts=True, sess=_sess_b,
                tag="scene", **kw)

        WALK = "WALK-NOTE.\n"
        BN = "BUDGET-NOTE.\n"
        _gen.clear()
        real_turn(B, budget_note=BN)
        check("C5 resolve_turn(budget_note=) reaches the builder as turn_note",
              _gen and _gen[-1].get("turn_note") == BN,
              str(_gen[-1].get("turn_note") if _gen else None))
        _gen.clear()
        real_turn(B, scene_note=WALK, budget_note=BN)
        check("C6 ...after the walk's own text, which stays what the walk wrote",
              _gen and _gen[-1].get("turn_note") == WALK + BN,
              str(_gen[-1].get("turn_note") if _gen else None))
        _gen.clear()
        real_turn(B, scene_note=WALK)
        check("C7 the walk's note alone is untouched (scene_walk_probe's pin)",
              _gen and _gen[-1].get("turn_note") == WALK)
        _gen.clear()
        real_turn(B)
        check("C8 and with neither, no turn_note is passed at all",
              _gen and "turn_note" not in _gen[-1])
    finally:
        main.run_dialogue_generation = _orig_gen
        if _orig_cc is not None:
            main.classify_consummation = _orig_cc

    # =======================================================================
    # C (part 2). THE COUNTERS: the budget as each speaker is told it
    # =======================================================================
    pt.resolve_turn = _fake_resolve
    print("\n--- C. the told budget: first / middle / last, per tone ---")
    F, L, X = npc_scene.BUDGET_FIRST, npc_scene.BUDGET_LEFT, \
        npc_scene.BUDGET_LAST
    FRAGMENTS = ("lines in it", "lines left in this talk",
                 "LAST line in this talk")

    def never_in_system():
        return all(not any(fr in (c["system_extra"] or "")
                           for fr in FRAGMENTS) for c in CALLS)

    def notes_of(cid):
        return [c["budget_note"] for c in CALLS if c["winner"] == cid]

    # An ERRAND, opened with a staged opening: A's opening is spoken without a
    # prompt and is already one of A's seven lines.
    ok, sc = fresh("errand", opening="A word, if you have the hour.")
    check("C9 errand opens with its opening staged", ok and sc["max_turns"] == 7)
    check("C10 the scene runs its whole budget out", run_out())
    exp_b = [F.format(each=7, left=7)] + [L.format(left=n) for n in (6, 5, 4, 3, 2)] + [X]
    exp_a = [F.format(each=7, left=6)] + [L.format(left=n) for n in (5, 4, 3, 2)] + [X]
    check("C11 errand, the answerer (7 lines): each side has 7 at the first "
          "line, then 6..2 left, then the LAST line",
          notes_of(B) == exp_b, str(notes_of(B)))
    check("C12 errand, the mover (opening already spoken): first prompted line "
          "told with the count that really remains, then 5..2, then LAST",
          notes_of(A) == exp_a, str(notes_of(A)))
    check("C13 the LAST line is told exactly once per side, and not before it",
          sum(1 for c in CALLS if c["budget_note"] == X) == 2
          and notes_of(A)[-1] == X and notes_of(B)[-1] == X
          and X not in notes_of(A)[:-1] and X not in notes_of(B)[:-1])
    check("C14 the FIRST line is told exactly once per side",
          sum(1 for n in notes_of(A) if n.startswith(F.split("{")[0])) == 1
          and sum(1 for n in notes_of(B) if n.startswith(F.split("{")[0])) == 1)
    check("C15 NEVER in the system side: system_extra carries no budget text, "
          "on any turn", never_in_system())
    check("C16 ...it is the tone directive, and the tone directive alone",
          all(c["system_extra"] == npc_scene.SCENE_TONES["errand"][
              "mover" if c["winner"] == A else "other"] for c in CALLS))
    check("C17 the scene note stays pure walk text: no walk, no scene_note",
          all(c["scene_note"] is None for c in CALLS))

    # A TALK, no opening: 4 lines each.
    ok, sc = fresh("talk")
    run_out()
    check("C18 talk (4 lines each): 4 told, then 3, 2, LAST - both sides",
          notes_of(A) == [F.format(each=4, left=4), L.format(left=3),
                          L.format(left=2), X]
          and notes_of(B) == [F.format(each=4, left=4), L.format(left=3),
                              L.format(left=2), X],
          f"A={notes_of(A)} B={notes_of(B)}")
    # A MEET (5) and a CONFRONT (5).
    for t in ("meet", "confront"):
        ok, sc = fresh(t)
        run_out()
        check(f"C19 {t} (5 lines each): 5 told, then 4, 3, 2, LAST",
              notes_of(A) == [F.format(each=5, left=5), L.format(left=4),
                              L.format(left=3), L.format(left=2), X],
              str(notes_of(A)))

    # THE WALK'S ARRIVAL TOP-UP is in the number: a soul told LAST who then
    # walks and arrives is told what really remains (the floor is
    # cap - WALK_TOP_UP_TURNS, never below zero).
    ok, sc = fresh("errand")
    sc["turns"][A] = sc["turns"][B] = 6
    for who in (SA, SB):
        sc.setdefault("budget_told", {})[who["cid"]] = True
    sc["walk"] = {"leader": A, "follower": B, "to": R0, "name": "the hall",
                  "from": R0, "ticks": 0, "started_min": NOW}
    sc["walks"] = 1
    npc_scene._arrive(conn, sc, locations, player_id, NOW)
    floor_ = max(0, 7 - npc_scene.WALK_TOP_UP_TURNS)
    CALLS.clear()
    pulse()
    check("C20 after the first arrival's top-up the number is the REAL one "
          "(7 - 2 = 5 left), told as a middle line, not re-told as a first",
          len(CALLS) == 1
          and CALLS[-1]["budget_note"] == L.format(left=7 - floor_),
          str(CALLS[-1]["budget_note"] if CALLS else None))
    check("C21 ...the top-up kept the 'already told' ledger",
          sc["budget_told"].get(A) and sc["budget_told"].get(B))
    reset_stage()

    # A DATE counts too (a stub date, so nothing of romance_engine is on trial).
    rom.date_open = lambda *a, **kw: {"n": 1, "arc_id": "probe_arc",
                                      "directives": {A: "DATE-A", B: "DATE-B"}}
    ok, sc = fresh(None)
    rom.date_open = _orig["date_open"]
    _D = npc_scene.DATE_TURNS_EACH
    check(f"C22 a date opens at its own cap, {_D} per side", ok and sc["date"]
          and sc["max_turns"] == _D)
    pulse()
    pulse()
    pulse()
    check(f"C23 a date tells its budget: {_D} at the first line (each side), "
          "then the count left",
          [c["budget_note"] for c in CALLS]
          == [F.format(each=_D, left=_D), F.format(each=_D, left=_D),
              L.format(left=_D - 1)],
          str([c["budget_note"] for c in CALLS]))
    check("C24 ...beside the date's own directive on the cached side, never in it",
          all(c["system_extra"] in ("DATE-A", "DATE-B") for c in CALLS)
          and never_in_system())
    sc["turns"][A] = sc["turns"][B] = _D - 1
    CALLS.clear()
    pulse()
    check("C25 a date's last line is told it is the last",
          CALLS and CALLS[-1]["budget_note"] == X, str(CALLS))
    reset_stage()

    # A TONE-LESS scene (a bite's premise, a stand-in) tells nothing.
    ok, sc = fresh(None)
    pulse()
    pulse()
    check("C26 a scene with no tone and no date tells NO budget (and passes "
          "no budget keyword)",
          len(CALLS) == 2 and all(c["budget_note"] is None
                                  and not c["has_budget_kw"] for c in CALLS))
    reset_stage()

    # The budget is read off the counters themselves, at any point.
    probe_sc = {"tone": "talk", "max_turns": 4, "turns": {"x": 0, "y": 0}}
    check("C27 _told_budget reads the real counters directly (first)",
          npc_scene._told_budget(probe_sc, "x") == F.format(each=4, left=4))
    probe_sc["turns"]["x"] = 2
    check("C28 ...middle", npc_scene._told_budget(probe_sc, "x")
          == L.format(left=2))
    probe_sc["turns"]["x"] = 3
    check("C29 ...last", npc_scene._told_budget(probe_sc, "x") == X)
    check("C30 ...and no scene without a tone or a date",
          npc_scene._told_budget({"max_turns": 4, "turns": {"x": 0}}, "x")
          is None)

    # =======================================================================
    # A. SEEK_PERSON ALWAYS OPENS A SCENE
    # =======================================================================
    print("\n--- A. seek_person opens an errand scene ---")
    OPENING = "A word, if you have the hour."
    WHY = "a matter that cannot wait"
    now_x = de.now_abs(conn)

    # A1. the quarry is BESIDE the seeker at decision time.
    reset_stage()
    res = execute({"intent": "seek_person",
                   "target": {"cid": B, "name": SB["name"]},
                   "doing": "x", "opening": OPENING, "why": WHY,
                   "again_min": 30})
    sc = npc_scene.live()
    check("A1 seek_person at someone BESIDE you opens a scene at once",
          res == "seek:found" and sc is not None, f"got {res}")
    check("A2 ...an ERRAND, 7 lines a side, the seeker the mover",
          sc and sc["tone"] == "errand" and sc["max_turns"] == 7
          and sc["a"]["cid"] == A and sc["b"]["cid"] == B)
    check("A3 ...the decide-time opening is the scene's own, and the why its "
          "reason",
          sc and sc["opening"] == OPENING and sc["reason"] == WHY)
    check("A4 ...with the errand's own directives (mover / other) on the "
          "cached side",
          sc and sc["tone_extra"].get(A) == npc_scene.SCENE_TONES["errand"]["mover"]
          and sc["tone_extra"].get(B) == npc_scene.SCENE_TONES["errand"]["other"])
    check("A5 ...and no hunt is left running",
          A not in ie.active_searchers())
    npc_scene.close("probe done")

    # A2. the hunt ENDS in finding them.
    reset_stage()
    locations[B] = R_FAR
    res = execute({"intent": "seek_person",
                   "target": {"cid": B, "name": SB["name"]},
                   "doing": "x", "opening": OPENING, "why": WHY,
                   "again_min": 30})
    s = (ie._notes.get(A) or {}).get("search")
    check("A6 seek_person at someone ELSEWHERE sets out on a hunt, no scene yet",
          res == "seek:begin" and s is not None and npc_scene.live() is None
          and s.get("opening") == OPENING, f"got {res}")
    locations[B] = R0                      # the hunt comes upon them
    ie._pulse_tick["n"] += 1
    ie._advance_searches(conn, fort, locations, roster, player_id, [],
                         now_x + 10)
    sc = npc_scene.live()
    check("A7 the hunt that finds them opens an ERRAND, the seeker the mover, "
          "the decide-time opening carried through the whole hunt",
          sc is not None and sc["tone"] == "errand" and sc["max_turns"] == 7
          and sc["a"]["cid"] == A and sc["b"]["cid"] == B
          and sc["opening"] == OPENING and sc["reason"] == WHY,
          f"scene={sc and (sc.get('tone'), sc.get('opening'))}")
    check("A8 ...and the search note is gone",
          "search" not in (ie._notes.get(A) or {}))
    npc_scene.close("probe done")

    # A3. a hostile hunt keeps its own tone (confront), not the errand.
    reset_stage()
    res = ie._begin_search(conn, fort, A, SA["name"],
                           {"cid": B, "name": SB["name"]},
                           {"opening": "You will answer for it.",
                            "why": "the quarrel"},
                           locations, ie._roster_hint(conn, fort), player_id,
                           [], now_x + 20, hostile=True)
    sc = npc_scene.live()
    check("A9 a hostile hunt keeps CONFRONT (5 a side), never the errand",
          res == "seek:found" and sc and sc["tone"] == "confront"
          and sc["max_turns"] == 5, f"got {res}")
    npc_scene.close("probe done")

    # A4. THE LORD IS NEVER PUT INTO AN npc_scene: both reaches.
    def _stage_stub(conn_, mini_ctx, mini_dec, locs, pid_, events_out, room,
                    cordial=True, now_min=None, **kw):
        _STAGED.append({"ctx": mini_ctx, "dec": mini_dec, "cordial": cordial})
        return "seek_player"

    ie._stage_arrival = _stage_stub
    reset_stage()
    locations[player_id] = R0                 # the lord stands beside them
    _STAGED.clear()
    res = execute({"intent": "seek_person",
                   "target": {"is_player": True, "name": "the lord"},
                   "doing": "x", "opening": "My lord, a word.",
                   "why": WHY, "again_min": 30})
    check("A10 seek_person at the lord BESIDE you stages the arrival and opens "
          "NO npc_scene",
          res == "seek_player" and len(_STAGED) == 1
          and _STAGED[0]["dec"].get("opening") == "My lord, a word."
          and npc_scene.live() is None and ps.background_parley() is None,
          f"got {res}")
    reset_stage()
    locations[player_id] = R_FAR
    _STAGED.clear()
    res = execute({"intent": "seek_person",
                   "target": {"is_player": True, "name": "the lord"},
                   "doing": "x", "opening": "My lord, a word.",
                   "why": WHY, "again_min": 30})
    check("A11 ...and at the lord ELSEWHERE it hunts first",
          res == "seek:begin" and not _STAGED and npc_scene.live() is None,
          f"got {res}")
    locations[player_id] = R0
    ie._pulse_tick["n"] += 1
    ie._advance_searches(conn, fort, locations, roster, player_id, [],
                         now_x + 30)
    check("A12 ...and the hunt that finds him stages the arrival, never a "
          "scene",
          len(_STAGED) == 1 and npc_scene.live() is None
          and ps.background_parley() is None, f"staged={len(_STAGED)}")
    ie._stage_arrival = _orig["stage"]

    # A5. THE BUSY KEEP defers the errand: urge kept, retry in five.
    reset_stage()
    _held = ps.NpcParley([])
    npc_scene._scene = {"stub": True}
    ps.claim_background(_held)
    res = execute({"intent": "seek_person",
                   "target": {"cid": B, "name": SB["name"]},
                   "doing": "x", "opening": OPENING, "why": WHY,
                   "again_min": 240})
    n = ie._notes.get(A) or {}
    _pq = n.get("pending_scene") or {}
    check("A13 a busy keep QUEUES the errand (found-queued): the act is filed "
          "exactly as decided (partner, opening, tone, reason), no urge bump "
          "and no five-minute retry, and no scene opens",
          res == "seek:found-queued" and _pq.get("kind") == "found"
          and _pq.get("t_cid") == B and _pq.get("opening") == OPENING
          and _pq.get("tone") == "errand" and _pq.get("reason") == WHY
          and _pq.get("first_queued_min") is not None
          and n.get("urge", 0) == 0 and "search" not in n
          and n.get("next_after", 0) <= de.now_abs(conn)
          and npc_scene.live() == {"stub": True}, f"got {res} note={n}")
    npc_scene._scene = None
    ps.release_background()

    reset_stage()
    check("A14 no scene is left open by the seek tests",
          npc_scene.live() is None and ps.background_parley() is None)

    # =======================================================================
    # E. FLIRT (user, 2026-10-06)
    # =======================================================================
    print("\n--- E. flirt ---")
    # The orchestrator's texts, spelled out HERE (not read back off the
    # constants): these are the pins.
    FL_MOVER = ("You want them, and this hour you let it show \u2014 in your "
                "eyes, in your words, in how near you stand \u2014 the way "
                "your own nature does it, boldly or sidelong. It goes no "
                "further than talk and a touch this hour; whether they warm "
                "to it is theirs to decide.")
    FL_OTHER = ("They are flirting with you: warmth and wanting in their "
                "words and their bearing. Answer as yourself \u2014 warm to "
                "it, turn it aside, or cool it \u2014 as your own heart "
                "toward them and your vows run.")
    FL_RULE = ("\nA SCENE, NOT A SPEECH: this is play between two people, and "
               "play is quick. Speak in a few spoken sentences and at most two "
               "beats, then let the other answer \u2014 never a paragraph.")
    FL_OPEN = "Stay a moment longer."
    spec = npc_scene.SCENE_TONES.get("flirt") or {}
    check("E1 SCENE_TONES has a flirt entry: 5 lines a side, the exact mover "
          "and other directives",
          spec.get("turns") == 5 and spec.get("mover") == FL_MOVER
          and spec.get("other") == FL_OTHER, str(spec)[:120])
    check("E2 the flirt length rule is the exact text, listed in LENGTH_RULES "
          "and read by length_rule('flirt'); it is its own, not 'in passing'",
          npc_scene.LENGTH_RULES.get("flirt") == FL_RULE
          and npc_scene.length_rule("flirt") == FL_RULE
          and FL_RULE not in (OLD_RULE, *rules.values())
          and len({OLD_RULE, *rules.values(), FL_RULE}) == 6
          and "\u201c" not in FL_RULE and '"' not in FL_RULE)
    check("E3 flirt is a ROMANTIC tone (open_scene's minor fence backstop)",
          "flirt" in npc_scene.ROMANTIC_TONES)

    # Two GROWN souls and a GROWN lord: the fence must pass them on this world.
    _today_e = de.game_clock(conn)[0]

    def _dob_ago(n):
        return _today_e.replace(year=_today_e.year - n,
                                day=min(_today_e.day, 28))

    def _set_dob(cid_, dob_):
        conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d",
                     {"id": cid_, "d": dob_})

    for _c in (A, B):
        _set_dob(_c, _dob_ago(30))
    _pd = rows("MATCH (c:Character {id: $p}) RETURN c.dob",
               {"p": player_id})[0][0]
    if _pd is None or (_today_e - _pd).days < 20 * 365:
        _set_dob(player_id, _dob_ago(30))

    # The stand-ins for E: a voice in the realm, and a recorder over the bars
    # (it calls through, so the real fill still runs).
    _FILLS = []
    _real_fill = ie._needs_fill

    def _rec_fill(conn_, cid_, now_min_, why="", **deltas):
        _FILLS.append(dict(cid=cid_, why=why, **deltas))
        return _real_fill(conn_, cid_, now_min_, why=why, **deltas)

    ie._needs_fill = _rec_fill
    ie._realm_has_voice = lambda: True
    ie._accost_enrich = lambda c_, cid_: True

    def want_fills():
        return [f for f in _FILLS if "love" in f or "social" in f]

    def stage_e(b_room=None):
        reset_stage()
        del _FILLS[:]
        CALLS.clear()
        _TURN["n"] = 0
        if b_room:
            locations[B] = b_room

    def flirt_at(target, opening=FL_OPEN, ctx_extra=None):
        return execute({"intent": "flirt", "target": target, "doing": "x",
                        "reasoning": "a want of the body", "opening": opening,
                        "again_min": 30}, ctx_extra=ctx_extra)

    # E4. flirt BESIDE you: a flirt scene, the mover's opening
    ok, sc = fresh("flirt")
    check("E4 a flirt scene opens with a per-side cap of 5 and its tone on "
          "the sess (for the length rule)",
          ok and sc and sc["max_turns"] == 5 and sc["tone"] == "flirt"
          and sc["sess"].scene_tone == "flirt")
    stage_e()
    res = flirt_at({"cid": B, "name": SB["name"]})
    sc = npc_scene.live()
    check("E5 a flirt at an adult BESIDE you opens a scene at once "
          "(flirt:scene), a FLIRT, the flirter the mover",
          res == "flirt:scene" and sc is not None and sc["tone"] == "flirt"
          and sc["a"]["cid"] == A and sc["b"]["cid"] == B, f"got {res}")
    check("E6 ...5 lines a side, the decide-time opening the scene's own, no "
          "date dressing",
          sc and sc["max_turns"] == 5 and sc["opening"] == FL_OPEN
          and sc["date"] is None)
    check("E7 ...the exact directives (mover / other) ride the cached side",
          sc and sc["tone_extra"].get(A) == FL_MOVER
          and sc["tone_extra"].get(B) == FL_OTHER)
    _lf = want_fills()
    # bf1107c (user 11-07): a flirt feeds company and STIRS desire (the love
    # bar falls, via contact_engine.tender_fill) - it no longer fills it.
    check("E8 social +10 is credited to the flirter ONCE (and no love fill), "
          "for the scene that opened - and the one who answers is credited "
          "nothing by it",
          len(_lf) == 1 and _lf[0]["cid"] == A and not _lf[0].get("love")
          and _lf[0].get("social") == 10
          and not any(f["cid"] == B for f in _FILLS), str(_FILLS))
    # ...and the scene plays out: the budget is told, the rule is the flirt's.
    CALLS.clear()
    _TURN["n"] = 0
    _now_e = de.now_abs(conn)
    for _ in range(80):
        npc_scene.advance(conn, fort, locations, roster, player_id, [],
                          object(), _now_e)
        if npc_scene.live() is None:
            break
    check("E9 the flirt runs its whole budget out and closes",
          npc_scene.live() is None)
    exp_b = [F.format(each=5, left=5)] + [L.format(left=n)
                                           for n in (4, 3, 2)] + [X]
    exp_a = [F.format(each=5, left=4)] + [L.format(left=n)
                                           for n in (3, 2)] + [X]
    check("E10 each side is TOLD its budget of 5: the answerer 5,4,3,2,LAST; "
          "the flirter (opening already spoken) 4,3,2,LAST",
          notes_of(B) == exp_b and notes_of(A) == exp_a,
          f"A={notes_of(A)} B={notes_of(B)}")
    check("E11 ...never in the system side: the directive alone rides it",
          never_in_system() and all(
              c["system_extra"] == (FL_MOVER if c["winner"] == A
                                    else FL_OTHER) for c in CALLS))
    # (the baseline is built NOW, after the scene above: the souls' memories
    # and ages have moved since D's `u_none`, which is not this world's prompt.)
    s_now, u_now, _f0 = build()
    s_fl, u_fl, _f = build("flirt")
    check("E12 the flirt tone reads its own length rule once, in the USER "
          "tail, and the rule is the ONLY change to the prompt",
          u_fl.count(FL_RULE) == 1
          and u_fl.count("A SCENE, NOT A SPEECH") == 1
          and OLD_RULE not in u_fl and "talking in passing" not in u_fl
          and s_fl == s_now and "A SCENE, NOT A SPEECH" not in s_fl
          and u_fl.replace(FL_RULE, OLD_RULE, 1) == u_now)

    # E13. someone NOT in the room: brood, truly recorded
    stage_e(b_room=R_FAR)
    _bn = de.now_abs(conn)
    _bmem = f"mem_will_{A}_{de.date_of_abs(_bn).toordinal()}_{_bn % 1440}"
    conn.execute("MATCH (m:MemoryNode {id: $id}) DETACH DELETE m",
                 {"id": _bmem})
    res = flirt_at({"cid": B, "name": SB["name"]})
    mem = rows("MATCH (m:MemoryNode {id: $id}) RETURN m.subjective_summary",
               {"id": _bmem})
    check("E13 a flirt at someone NOT in the room broods: no scene, no love "
          "or social credit",
          res == "brood" and npc_scene.live() is None and not want_fills(),
          f"got {res} fills={_FILLS}")
    from db import decisions as _dec_e14
    _led14 = _dec_e14.recent(conn, A, limit=20, days=30)
    check("E14 ...and the LEDGER keeps the want, never the act",
          any("flirted" in x and SB["name"] in x and "did not come to pass" in x
              for x in _led14) and not mem, f"{_led14[:2]} {mem}")

    # E15. a STRANGER: a described figure is refused to brood
    stage_e()
    res = flirt_at({"cid": B, "name": SB["name"], "stranger": True,
                    "shown": "a tall woman in a grey cloak"})
    check("E15 a flirt at a STRANGER (the target says so) broods: no scene, "
          "no credit",
          res == "brood" and npc_scene.live() is None and not want_fills(),
          f"got {res}")
    stage_e()
    res = flirt_at({"cid": B, "name": SB["name"]},
                   ctx_extra={"co_present": [
                       {"cid": B, "name": SB["name"], "stranger": True}]})
    check("E16 ...and when only the room's own list knows she is a stranger",
          res == "brood" and npc_scene.live() is None and not want_fills(),
          f"got {res}")

    # E17. no target at all: never 'whoever is beside me'
    stage_e()
    res = flirt_at(None)
    check("E17 a flirt at NO ONE broods (talk falls back to a bystander; a "
          "flirt never does)",
          res == "brood" and npc_scene.live() is None and not want_fills(),
          f"got {res}")

    # E18. a voiceless realm, a partner too thin to speak
    ie._realm_has_voice = lambda: False
    stage_e()
    res = flirt_at({"cid": B, "name": SB["name"]})
    check("E18 a realm with no voice broods (no canned colour for a flirt)",
          res == "brood" and npc_scene.live() is None and not want_fills(),
          f"got {res}")
    ie._realm_has_voice = lambda: True
    # a partner truly THIN in the graph, and no model to write her (NO_LLM):
    # the voice gate says 'no' (bug inbox 20261117-160550: the gate reads the
    # graph and never calls the model in the pump)
    conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = true", {"id": B})
    _nollm_e19 = os.environ.get("SOVEREIGN_NO_LLM")
    os.environ["SOVEREIGN_NO_LLM"] = "1"
    try:
        stage_e()
        res = flirt_at({"cid": B, "name": SB["name"]})
    finally:
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = false", {"id": B})
        if _nollm_e19 is None:
            os.environ.pop("SOVEREIGN_NO_LLM", None)
        else:
            os.environ["SOVEREIGN_NO_LLM"] = _nollm_e19
    check("E19 ...and a partner too thin to speak (enrichment fails) too",
          res == "brood" and npc_scene.live() is None and not want_fills(),
          f"got {res}")

    # E20. a busy keep DEFERS
    stage_e()
    _held_e = ps.NpcParley([])
    npc_scene._scene = {"stub": True}
    ps.claim_background(_held_e)
    res = execute({"intent": "flirt",
                   "target": {"cid": B, "name": SB["name"]},
                   "doing": "x", "opening": FL_OPEN, "again_min": 240})
    n = ie._notes.get(A) or {}
    _pq = n.get("pending_scene") or {}
    check("E20 a busy keep QUEUES the flirt (flirt:queued): the act is filed "
          "as decided (opening, tone, reason), no urge bump, no retry, and "
          "NOTHING is credited until it opens",
          res == "flirt:queued" and _pq.get("kind") == "flirt"
          and _pq.get("opening") == FL_OPEN and _pq.get("tone") == "flirt"
          and _pq.get("reason") == "flirted" and _pq.get("t_cid") == B
          and n.get("urge", 0) == 0
          and n.get("next_after", 0) <= de.now_abs(conn)
          and npc_scene.live() == {"stub": True} and not want_fills(),
          f"got {res} note={n}")
    npc_scene._scene = None
    ps.release_background()

    # E21. a minor pair: the fence at the door (minor_fence_probe has the rest)
    stage_e()
    _set_dob(B, _dob_ago(15))
    res = flirt_at({"cid": B, "name": SB["name"]})
    check("E21 a flirt at a 15-year-old broods, fenced at the door: no scene, "
          "no credit",
          res == "brood" and npc_scene.live() is None and not want_fills(),
          f"got {res}")
    _set_dob(B, _dob_ago(30))

    # E22-E24. THE LORD: an approach, never an npc_scene
    ie._stage_arrival = _stage_stub
    stage_e()
    locations[player_id] = R0
    del _STAGED[:]
    res = flirt_at({"is_player": True, "name": "the lord"},
                   opening="My lord, a word.")
    check("E22 a flirt at the lord BESIDE you becomes an approach "
          "(seek_person): the arrival is staged with her opening and NO "
          "npc_scene is opened",
          res == "seek_player" and len(_STAGED) == 1
          and _STAGED[0]["dec"].get("opening") == "My lord, a word."
          and npc_scene.live() is None and ps.background_parley() is None,
          f"got {res}")
    check("E23 ...and it earns no flirt credit (nothing was flirted yet)",
          not want_fills(), str(_FILLS))
    stage_e()
    locations[player_id] = R_FAR
    del _STAGED[:]
    res = flirt_at({"cid": player_id, "name": "the lord"},
                   opening="My lord, a word.")
    check("E24 ...the lord named by his cid, and elsewhere: it hunts first, "
          "no scene, nothing staged",
          res == "seek:begin" and not _STAGED and npc_scene.live() is None
          and not want_fills(), f"got {res}")
    ie._notes.pop(A, None)
    ie._stage_arrival = _orig["stage"]

    stage_e()
    check("E25 no scene is left open by the flirt tests",
          npc_scene.live() is None and ps.background_parley() is None)
finally:
    try:
        _restore()
    except Exception as _rx:
        print(f"[probe] restore failed: {_rx}")
    npc_scene._scene = None
    ps.release_background()
    time.sleep(0.3)      # the memory writers' daemon threads

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print(f"  FAILED: {f}")
sys.exit(1 if FAILED else 0)
