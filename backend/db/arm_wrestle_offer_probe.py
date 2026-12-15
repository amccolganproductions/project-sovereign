"""
Arm-wrestle offer probe (user, 2026-11-02): an arm-wrestle is a parley OFFER the
soul accepts or declines in her own reply, built on the gift's path
(player_chips_probe is the template).

  1. The token `{verb: 'arm_wrestle', target_cid, amount}` arms the reach (amount
     >= 0, 0 = for pride) and moves NOTHING; a stake above the lord's purse, a
     target asleep / lying / a second offer / a bribe at the same soul / a shut
     door are refused with nothing moving.
  2. Her accept holds the bout through fight_law.arm_wrestle: exactly the stake
     passes loser -> winner and the room's coin is conserved; a decline, a
     for-pride bout and a missing reply move no coin (the first holds no bout).
  3. A stake above HER purse is locked by GRAMMAR to `decline` only
     (deed_menu.turn_schema), and the prompt tells her the facts.
  4. The bout line lands as its own stage entry AFTER her accept speech, never
     inside her turn; a same-room bystander's witnessed history has it, a soul
     in another room does not; the wire verdict carries `bout`.
  5. An accepted bout drops her same-turn give / withdraw (execute_structured).
  6. fight_law.arm_wrestle refuses a lying / asleep target itself (the backstop).

The LLM is a fake (player_chips_probe's). Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe arm_wrestle_offer_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
import parley_turn     # noqa: E402
import dialogue_actions as dax  # noqa: E402
from db import pose_book           # noqa: E402
from db import purse               # noqa: E402
from db import drama_engine as de   # noqa: E402
from db import finance_model as fm  # noqa: E402
from db import idle_engine as ie    # noqa: E402
from db import verb_law             # noqa: E402
from db import bind_gate            # noqa: E402
from db import fight_law            # noqa: E402
from db import deed_menu            # noqa: E402
from db.ages import is_infant       # noqa: E402
from db import when as _when_p     # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn

# ---------------------------------------------------------------------------
# The stage: the player's keep room, three grown souls in it, one in another.
# ---------------------------------------------------------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
from db import noble_travel  # noqa: E402
from db import fresh_fixtures  # noqa: E402
fresh_fixtures.materialize_player_fort(main.conn)
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
ROOM = main.character_locations.get(pid)
check("0. the player stands in a keep room", bool(ROOM))
OTHER = next((k[0] for k in keep_rows if k[0] != ROOM), None)
check("0b. there is another room for the far soul", bool(OTHER))

_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]


def _grown(dob):
    try:
        return not is_infant((_today - dob).days // 365) \
            and (_today - dob).days >= 16 * 365
    except Exception:
        return False


_grown_all = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name, c.dob ORDER BY c.id") if _grown(r[2])]
souls = _grown_all[:4]
A, B, C, D = (s[0] for s in souls)
for _cid in (A, B, C):
    move_engine._write_both(_cid, ROOM)
move_engine._write_both(D, OTHER or ROOM)
for _cid in (A, B, C, D, pid):
    pose_book.release(conn, _cid)

player, npcs = main.fetch_characters(conn)
by_id = {n["id"]: n for n in npcs}


def _npc(cid, i):
    return by_id.get(cid) or {"id": cid, "name": souls[i][1], "roles": [],
                              "role_desc": "someone"}


npcA, npcB, npcC, npcD = (_npc(A, 0), _npc(B, 1), _npc(C, 2), _npc(D, 3))
NPCS = [npcA, npcB, npcC]          # the room's cast (D stands elsewhere)
NPC_DICT = {n["id"]: n for n in NPCS}
ALL = [player] + NPCS
NOW = de.now_abs(conn)

_orig_asleep = verb_law._asleep
_orig_lying = bind_gate._is_lying
verb_law._asleep = lambda *a, **k: False       # the schedule's hour is no test


def gold(cid):
    return purse.balance(conn, ("char", cid))


def set_gold(cid, g):
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g",
                 {"c": cid, "g": int(g)})


class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]
        self.usage = None


class _Fake:
    def __init__(self, *replies):
        self.calls = []
        self.replies = list(replies)
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                r = (outer.replies.pop(0) if len(outer.replies) > 1
                     else outer.replies[0])
                return _Resp(r if isinstance(r, str) else json.dumps(r))
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()

    def prompt_text(self):
        parts = []
        for c in self.calls:
            for m in c.get("messages") or []:
                parts.append(str(m.get("content") or ""))
        return "\n".join(parts)

    def formats(self):
        return "\n".join(json.dumps(c.get("response_format") or {})
                         for c in self.calls)


def structured(speech="Aye.", reply=None, acts=None):
    t = {"thought": "t"}
    if reply is not None:
        t["reply_to_offer"] = reply
    t.update({"acts": acts or [], "speech": speech, "beat": "",
              "feelings": [], "mood": None, "voice": "normal",
              "leave_room": False, "order": None, "resolve": None,
              "order_response": None, "note_to_self": None,
              "stated_facts": {}, "change_clothing": None})
    return t


def reset_talk(members=(A,)):
    ie.clear_held_poses()
    fight_law._PAIR_BOUT_AT.clear()   # the 60-minute pair memory (a new talk, a new hour)
    for _c in (A, B, C):
        ie._notes.pop(_c, None)
        main.character_locations[_c] = ROOM
    main.character_locations[D] = OTHER or ROOM
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, *members}
    main.turns_since_last_speech = {c: 0 for c in members}
    main.pending_join_requests = set()
    main.session_history = [(player["name"], "Come here.")]
    main.witnessed_history = {}
    main.bed_rolled_with.clear()
    main.parley_pending_offers.clear()
    main._pending_reach["offer"] = None


def run_tokens(tokens, who=None):
    out = {}
    res = main._execute_player_tokens(conn, player, who or NPCS, tokens, NOW,
                                      out=out)
    return res, out


def reach_of(tokens, who=None):
    res, out = run_tokens(tokens, who)
    reach = res[3]
    if reach:
        reach["actor_cid"] = pid
        reach["actor_name"] = player["name"]
    return reach, (res[5] or []), out


def turn(fake, winner, reach):
    return parley_turn.resolve_turn(
        main, conn, fake, player, NPCS, NPC_DICT, ALL, winner,
        {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text="Here.", trade_side_effects=False,
        full_brackets=True, sniff_acts=True, tag="probe", reach=reach)


def total():
    return gold(pid) + gold(A) + gold(B) + gold(C) + gold(D)


# ===========================================================================
# 1. The token: arms an offer, moves nothing, refuses what cannot be held.
# ===========================================================================
print("\n--- 1. the token ---")
reset_talk()
set_gold(pid, 500)
set_gold(A, 300)
reach, ver, out = reach_of([{"verb": "arm_wrestle", "target_cid": A,
                             "amount": 120}])
check("1a. the token arms an arm_wrestle offer at her, carrying the stake",
      bool(reach) and reach["verb"] == "arm_wrestle"
      and reach["target_cid"] == A and reach["amount"] == 120, str(reach))
check("1b. ...as a PENDING verdict, and nothing has moved",
      any(v["verb"] == "arm_wrestle" and v["outcome"] == "pending"
          for v in ver) and gold(pid) == 500 and gold(A) == 300,
      str((ver, gold(pid), gold(A))))

reach, ver, out = reach_of([{"verb": "arm_wrestle", "target_cid": A,
                             "amount": 0}])
check("1c. an amount of 0 is a bout for pride and arms", bool(reach)
      and reach["amount"] == 0, str(reach))
reach, ver, out = reach_of([{"verb": "arm_wrestle", "target_cid": A,
                             "amount": 9999}])
check("1d. a stake above the lord's purse is refused, nothing armed",
      reach is None and any(v["outcome"] == "impossible"
                            and "holds only" in v["line"] for v in ver),
      str(ver))
reach, ver, out = reach_of([{"verb": "arm_wrestle", "target_cid": "nobody",
                             "amount": 5}])
check("1e. a target not within reach is refused", reach is None and any(
    v["outcome"] == "impossible" for v in ver))
res, _o = run_tokens([{"verb": "arm_wrestle", "target_cid": A, "amount": 5},
                      {"verb": "arm_wrestle", "target_cid": B, "amount": 5}])
check("1f. offering twice in one turn: the second is refused, not silent",
      res[3] and res[3]["target_cid"] == A
      and sum(1 for v in (res[5] or []) if v["outcome"] == "impossible") == 1,
      str(res[5]))

verb_law._asleep = lambda *a, **k: True
reach, ver, out = reach_of([{"verb": "arm_wrestle", "target_cid": A,
                             "amount": 5}])
verb_law._asleep = lambda *a, **k: False
check("1g. a sleeper cannot be challenged", reach is None and any(
    v["outcome"] == "impossible" and "asleep" in v["line"] for v in ver),
      str(ver))
bind_gate._is_lying = lambda rec: True
reach, ver, out = reach_of([{"verb": "arm_wrestle", "target_cid": A,
                             "amount": 5}])
bind_gate._is_lying = _orig_lying
check("1h. a soul lying down cannot be challenged", reach is None and any(
    v["outcome"] == "impossible" and "lying down" in v["line"] for v in ver),
      str(ver))
ie._held_poses[A] = {"verb": "embrace", "partners": [A, C]}
reach, ver, out = reach_of([{"verb": "arm_wrestle", "target_cid": A,
                             "amount": 5}])
ie.clear_held_poses()
check("1i. a soul held in a pose with a third cannot be challenged",
      reach is None and any(v["outcome"] == "impossible"
                            and "held in a pose" in v["line"] for v in ver),
      str(ver))

main.door_parley.clear()
main.door_parley.update({"cid": A, "door_open": False})
kept, refused = main._door_filter_tokens(
    [{"verb": "arm_wrestle", "target_cid": A, "amount": 5}], pid)
main.door_parley.update({"cid": A, "door_open": True})
kept2, refused2 = main._door_filter_tokens(
    [{"verb": "arm_wrestle", "target_cid": A, "amount": 5}], pid)
main.door_parley.clear()
check("1j. across a shut door AND across an open one it is refused",
      kept == [] and len(refused) == 1 and kept2 == [] and len(refused2) == 1,
      str((kept, refused, kept2, refused2)))
kept, cap_v = main._cap_turn_tokens(
    [{"verb": "attempt", "ctype": "bribery", "stake": "favour",
      "target_cid": A, "amount": 40},
     {"verb": "arm_wrestle", "target_cid": A, "amount": 5}], player)
check("1k. a bout at a soul the same line bribes is refused",
      len(kept) == 1 and kept[0]["verb"] == "attempt" and len(cap_v) == 1
      and cap_v[0]["verb"] == "arm_wrestle", str((kept, cap_v)))
kept, cap_v = main._cap_turn_tokens(
    [{"verb": "arm_wrestle", "target_cid": A, "amount": 5}], player)
check("1l. the offer is not a body move and rides the cap", len(kept) == 1
      and not cap_v)

# ===========================================================================
# 2. Her accept holds the bout: the stake passes, coin is conserved.
# ===========================================================================
print("\n--- 2. accept / decline / pride ---")
reset_talk()
set_gold(pid, 500)
set_gold(A, 300)
set_gold(B, 70)
set_gold(C, 10)
set_gold(D, 20)
t0 = total()
reach, ver, out = reach_of([{"verb": "arm_wrestle", "target_cid": A,
                             "amount": 120}])
f = _Fake(structured(reply="accept", speech="Come then."))
t = turn(f, npcA, reach)
rv = t.get("reach_verdict") or {}
bout = rv.get("bout") or {}
check("2a. the wire verdict is accepted and carries the bout",
      rv.get("outcome") == "accepted"
      and {"winner", "loser", "wager", "margin"} <= set(bout), str(rv))
w, l = bout.get("winner"), bout.get("loser")
check("2b. the bout is between the two of them, for the stake",
      {w, l} == {pid, A} and bout.get("wager") == 120, str(bout))
exp_p = 500 + (120 if w == pid else -120)
exp_a = 300 + (120 if w == A else -120)
check("2c. exactly the stake passed loser -> winner",
      gold(pid) == exp_p and gold(A) == exp_a,
      f"{gold(pid)}/{gold(A)} want {exp_p}/{exp_a}")
check("2d. the room's coin is conserved", total() == t0, f"{total()} vs {t0}")
prompt = f.prompt_text()
check("2e. her prompt carries the challenge, the stake and HER purse",
      "SOMEONE CHALLENGES YOU TO ARM-WRESTLE" in prompt
      and fm.fmt_lsd(120) in prompt and "to accept is to risk" in prompt
      and "You hold " + fm.fmt_lsd(300) in prompt,
      "no arm-wrestle block" if "CHALLENGES YOU" not in prompt else "")
check("2f. ...and never the lord's own coin",
      ("You hold " + fm.fmt_lsd(500)) not in prompt)

# the record: a stage entry AFTER her words, bystander told, the far soul not
hist = list(main.session_history)
her_i = max((i for i, (n, tx) in enumerate(hist)
             if n == npcA["name"] and "beats" not in tx),
            default=-1)
bout_i = next((i for i, (n, tx) in enumerate(hist)
               if "arm-wrestle" not in tx and "wrestle" in tx
               and "beats" in tx), -1)
check("2g. the bout line is its own entry AFTER her accept turn",
      her_i >= 0 and bout_i > her_i
      and hist[bout_i][0] == npcA["name"]
      and _when_p.speaker_id_of(hist[bout_i][1]) == pid
      and "beats" not in hist[her_i][1], str(hist))
line = hist[bout_i][1] if bout_i >= 0 else ""
check("2h. ...naming winner, loser and the stake",
      fm.fmt_lsd(120) in line and player["name"] in line
      and npcA["name"] in line, line)
wB = [tx for _n, tx in main.witnessed_history.get(B, [])]
wD = [tx for _n, tx in main.witnessed_history.get(D, [])]
check("2i. a same-room bystander's witnessed history has the bout",
      any(line and line in tx for tx in wB), str(wB))
check("2j. a soul in another room has none of it",
      not any("beats" in tx or "wrestle" in tx for tx in wD), str(wD))
ex = main.format_recent_exchanges(main.session_history, npcA)
bout_lines = [ln for ln in ex.splitlines() if "beats" in ln]
check("2k. her next prompt reads the bout as a new event, not as her own",
      len(bout_lines) == 1 and "(you" not in bout_lines[0], ex)

# decline
reset_talk()
set_gold(pid, 500)
set_gold(A, 300)
reach, ver, out = reach_of([{"verb": "arm_wrestle", "target_cid": A,
                             "amount": 120}])
t = turn(_Fake(structured(reply="decline", speech="Not today.")), npcA, reach)
rv = t.get("reach_verdict") or {}
check("2l. her decline moves nothing and holds no bout",
      gold(pid) == 500 and gold(A) == 300
      and rv.get("outcome") == "refused" and not rv.get("bout"), str(rv))
check("2m. ...and the refusal is in the transcript",
      any("will not arm-wrestle" in (tx or "") for _n, tx in
          main.session_history))

# no reply = decline
reset_talk()
reach, ver, out = reach_of([{"verb": "arm_wrestle", "target_cid": A,
                             "amount": 50}])
t = turn(_Fake(json.dumps({"thought": "t", "speech": "Hm.", "action": ""})),
         npcA, reach)
check("2n. no reply is a decline: nothing moves",
      gold(pid) == 500 and gold(A) == 300
      and (t.get("reach_verdict") or {}).get("outcome") == "refused")

# pride
reset_talk()
set_gold(pid, 500)
set_gold(A, 300)
t0 = total()
reach, ver, out = reach_of([{"verb": "arm_wrestle", "target_cid": A,
                             "amount": 0}])
f = _Fake(structured(reply="accept", speech="For pride, then."))
t = turn(f, npcA, reach)
rv = t.get("reach_verdict") or {}
check("2o. a bout for pride is held and moves no coin",
      rv.get("outcome") == "accepted" and (rv.get("bout") or {}).get(
          "wager") == 0 and gold(pid) == 500 and gold(A) == 300
      and total() == t0, str(rv))
check("2p. ...her prompt says pride alone, with no stake or purse in it",
      "for pride alone" in f.prompt_text()
      and "to accept is to risk" not in f.prompt_text())
check("2q. ...and the bout line says no coin changes hands",
      any("no coin changes hands" in tx for _n, tx in main.session_history))

# the lord's purse emptied between the offer and her yes
reset_talk()
set_gold(pid, 500)
set_gold(A, 300)
reach, ver, out = reach_of([{"verb": "arm_wrestle", "target_cid": A,
                             "amount": 400}])
set_gold(pid, 30)
t = turn(_Fake(structured(reply="accept")), npcA, reach)
rv = t.get("reach_verdict") or {}
check("2r. an accept after his purse was emptied fails cleanly, plainly",
      gold(pid) == 30 and gold(A) == 300 and rv.get("outcome") == "impossible"
      and not rv.get("bout") and "purse" in (rv.get("line") or ""),
      str((gold(pid), gold(A), rv)))
check("2s. ...and no bout line was filed", not any(
    "beats" in tx for _n, tx in main.session_history))

# ===========================================================================
# 3. A stake above HER purse: decline by grammar.
# ===========================================================================
print("\n--- 3. her purse locks the grammar ---")
reset_talk()
set_gold(pid, 900)
set_gold(A, 50)
reach, ver, out = reach_of([{"verb": "arm_wrestle", "target_cid": A,
                             "amount": 400}])
f = _Fake(structured(reply="decline", speech="I cannot."))
t = turn(f, npcA, reach)
fmts = f.formats()
check("3a. reply_to_offer is ['decline'] only when the stake exceeds her purse",
      '"enum": ["decline"]' in fmts and '"accept"' not in
      fmts.split("reply_to_offer")[1].split("}")[0], fmts[:400])
check("3b. ...her prompt says she cannot cover it",
      "cannot cover the stake" in f.prompt_text()
      and "You hold only " + fm.fmt_lsd(50) in f.prompt_text())
check("3c. ...and nothing moved", gold(pid) == 900 and gold(A) == 50)
reset_talk()
set_gold(A, 500)
reach, ver, out = reach_of([{"verb": "arm_wrestle", "target_cid": A,
                             "amount": 400}])
f = _Fake(structured(reply="decline"))
turn(f, npcA, reach)
check("3d. a stake she CAN cover keeps both answers",
      '"accept"' in f.formats().split("reply_to_offer")[1].split("}")[0])
sch = deed_menu.turn_schema({"offer_to_me": {"from": pid, "what": "arm_wrestle",
                                             "amount": 10, "purse": 10}})
check("3e. a stake equal to her purse is still open to accept",
      sch["properties"]["reply_to_offer"]["enum"] == ["accept", "decline"])

# ===========================================================================
# 4. An accepted bout drops her same-turn give / withdraw.
# ===========================================================================
print("\n--- 4. same-turn acts dropped ---")
set_gold(A, 300)
menu = {"offer_to_me": {"from": pid, "what": "arm_wrestle", "amount": 5,
                        "purse": 300},
        "people": [{"id": pid, "label": "the lord"}], "members": [pid]}
turn_in = {"reply_to_offer": "accept",
           "acts": [{"verb": "give", "target": pid, "amount": 20},
                    {"verb": "withdraw"}, {"verb": "stand"}]}
res = dax.execute_structured(conn, {"id": A, "name": npcA["name"]}, turn_in,
                             menu)
verbs = [r.get("verb") for r in res]
check("4a. give and withdraw are dropped on an accepted bout, stand stays",
      "give" not in verbs and "withdraw" not in verbs and "stand" in verbs
      and gold(A) == 300, str(verbs))
turn_in["reply_to_offer"] = "decline"
res = dax.execute_structured(conn, {"id": A, "name": npcA["name"]}, turn_in,
                             menu)
check("4b. a decline leaves her acts alone",
      "give" in [r.get("verb") for r in res])
set_gold(A, 300)
set_gold(pid, 500)

# ===========================================================================
# 5. The backstop in fight_law.
# ===========================================================================
print("\n--- 5. fight_law backstop ---")
verb_law._asleep = lambda *a, **k: True
r_sleep = fight_law.arm_wrestle(conn, pid, A, 10, NOW)
verb_law._asleep = lambda *a, **k: False
bind_gate._is_lying = lambda rec: True
r_lie = fight_law.arm_wrestle(conn, pid, A, 10, NOW)
bind_gate._is_lying = _orig_lying
check("5a. arm_wrestle refuses a sleeping or a lying target, no coin moved",
      not r_sleep.get("ok") and r_sleep.get("reason") == "asleep"
      and not r_lie.get("ok") and r_lie.get("reason") == "lying"
      and gold(pid) == 500 and gold(A) == 300, str((r_sleep, r_lie)))
fight_law._PAIR_BOUT_AT.clear()   # sections 2-4 left a bout in this pair: a fresh hour
t0 = total()
r_ok = fight_law.arm_wrestle(conn, pid, A, 10, NOW)
check("5b. an awake, standing target is wrestled, coin conserved",
      r_ok.get("ok") and total() == t0, str(r_ok))
kids = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND c.dob IS NOT NULL "
    "RETURN c.id, c.dob ORDER BY c.id")
    if 0 <= (_today - r[1]).days < 14 * 365]
if kids:
    check("5c. a child is barred from the bout",
          fight_law.arm_wrestle_barred(conn, pid, kids[0], NOW) == "child"
          and not fight_law.arm_wrestle(conn, pid, kids[0], 0, NOW).get("ok"))
else:
    print("      (no child in this world: 5c not exercised)")

verb_law._asleep = _orig_asleep
bind_gate._is_lying = _orig_lying

# ===========================================================================
# 6. v3 - NPCs challenge too: the menu's gate, the grammar, the offer, the take.
# ===========================================================================
print("\n--- 6. an NPC challenges ---")
import types as _types           # noqa: E402
import scene_context             # noqa: E402
from db import familiarity as _fam   # noqa: E402

# The stage so far is the lord's SOLAR (a barred room: nobody challenges there,
# 6k0). The NPC challenges are made in the keep's great hall.
SOLAR = ROOM
HALL = next((r[0] for r in rows(
    "MATCH (l:LocationNode) WHERE l.type = 'Room' AND l.blob CONTAINS "
    "'great_hall' RETURN l.id ORDER BY l.id")), None)
check("6k0. the solar is a barred room, the great hall is not",
      deed_menu._arm_room_barred(conn, SOLAR) and bool(HALL)
      and not deed_menu._arm_room_barred(conn, HALL))
ROOM = HALL
for _x in (pid, A, B, C):
    move_engine._write_both(_x, ROOM)
    pose_book.release(conn, _x)
main.character_locations[pid] = ROOM
verb_law._asleep = lambda *a, **k: False
for _x in (A, B):
    main.ensure_has_met(conn, pid, _x)
main.ensure_has_met(conn, A, B)
CTX = {"formal": False, "intrusion": False, "mood": "calm", "busy": False,
       "player_offer": None}


def amenu(members=(B,), ctx=None, offer=None, pend=None, speaker=None,
          everyone=None):
    sp = dict(speaker or npcA)
    sp["gold"] = gold(sp["id"])
    sess = _types.SimpleNamespace(members=set(members),
                                  pending_offers=dict(pend or {}))
    return deed_menu.build_deed_menu(
        conn, sp, everyone or ALL, sess, locations=main.character_locations,
        now_min=NOW, room_id=ROOM, offer=offer,
        arm_ctx=(CTX if ctx is None else ctx))


_turn_plain = turn


def turn(fake, winner, reach):          # noqa: F811
    """The section's turns: the speaker's dict carries her PURSE as the live
    game's roster does (the menu bounds her stake by speaker['gold'])."""
    for _n in NPCS:
        _n["gold"] = gold(_n["id"])
    return _turn_plain(fake, winner, reach)


def act_of(menu):
    sch = deed_menu.turn_schema(menu)
    return next((a for a in sch["properties"]["acts"]["items"]["anyOf"]
                 if a["properties"]["verb"].get("const") == "arm_wrestle"),
                None)


reset_talk()
set_gold(pid, 500)
set_gold(A, 300)
set_gold(B, 70)
m6 = amenu()
check("6a. the menu offers the player and a MEMBER as targets, not a bystander",
      set(m6["arm_wrestle_targets"]) == {pid, B}, str(m6["arm_wrestle_targets"]))
act = act_of(m6)
check("6b. the act's stake is bounded by HER purse in the grammar",
      act and act["properties"]["stake"] == {
          "type": "integer", "minimum": 0, "maximum": 300}, str(act))
check("6c. ...and its target enum holds the targets only",
      act and len(act["properties"]["target"]["enum"]) == 2, str(act))
lines = deed_menu.menu_prompt_lines(m6)["people"]
check("6d. the challenge line rides the people line with her purse",
      "CHALLENGE SOMEONE TO ARM-WRESTLE" in lines
      and fm.fmt_lsd(300) in lines, lines[-300:])
check("6e. no bystander (not in the talk) is ever a target",
      C not in m6["arm_wrestle_targets"])

# an unmet soul and a minor, put in the talk, are not targets
unmet = next((r[0] for r in _grown_all[4:]
              if r[0] not in (A, B, C, D) and not _fam.has_met(conn, A, r[0])),
             None)
if unmet:
    move_engine._write_both(unmet, ROOM)
    m6u = amenu(members=(B, unmet), everyone=ALL + [
        {"id": unmet, "name": "Unmet", "roles": []}])
    check("6f. a soul she has not met is not a target",
          unmet not in m6u["arm_wrestle_targets"]
          and B in m6u["arm_wrestle_targets"])
else:
    print("      (no unmet soul in this world: 6f not exercised)")
if kids:
    move_engine._write_both(kids[0], ROOM)
    main.ensure_has_met(conn, A, kids[0])
    m6k = amenu(members=(B, kids[0]), everyone=ALL + [
        {"id": kids[0], "name": "Kid", "roles": []}])
    check("6g. a minor is not a target (and no minor speaker challenges)",
          kids[0] not in m6k["arm_wrestle_targets"]
          and B in m6k["arm_wrestle_targets"])
    move_engine._write_both(kids[0], OTHER or ROOM)
else:
    print("      (no child in this world: 6g not exercised)")

none_cases = {
    "a formal sitting": dict(ctx=dict(CTX, formal=True)),
    "an intrusion turn": dict(ctx=dict(CTX, intrusion=True)),
    "a frightened mood": dict(ctx=dict(CTX, mood="afraid")),
    "a grieving mood": dict(ctx=dict(CTX, mood="sad")),
    "an order put to her": dict(ctx=dict(CTX, busy=True)),
    "an offer pending to her": dict(offer={"from": pid, "what": "hug"}),
    "an offer pending from her": dict(
        pend={B: {"verb": "hug", "actor_cid": A, "target_cid": B}}),
    "an offer pending from the player at the player": dict(
        ctx=dict(CTX, player_offer={"from_cid": A})),
    "no context known": dict(ctx={}),
}
for label, kw in none_cases.items():
    mm = amenu(**kw)
    if label == "no context known":
        mm = amenu(ctx={})
    check(f"6h. no targets: {label}", not mm["arm_wrestle_targets"]
          and act_of(mm) is None, str(mm["arm_wrestle_targets"]))
mp = amenu(ctx=dict(CTX, player_offer={"from_cid": B}))
check("6i. another's offer pending at the player: the player is not a target, "
      "a member is", pid not in mp["arm_wrestle_targets"]
      and B in mp["arm_wrestle_targets"], str(mp["arm_wrestle_targets"]))
mq = amenu(pend={B: {"verb": "hug", "actor_cid": C, "target_cid": B}})
check("6j. anything already pending AT a target removes that target",
      B not in mq["arm_wrestle_targets"] and pid in mq["arm_wrestle_targets"])

# rooms: the keep's own room stands; a real chapel does not
_chap = rows("MATCH (l:LocationNode) WHERE l.type = 'Room' "
             "AND lower(l.name) CONTAINS 'chapel' RETURN l.id LIMIT 1")
check("6k. an ordinary hall is no barred room", not deed_menu._arm_room_barred(
    conn, ROOM))
if _chap:
    check("6l. a chapel is a barred room",
          deed_menu._arm_room_barred(conn, _chap[0][0]))
else:
    print("      (no chapel room in this world: 6l not exercised)")

# the pair memory, both souls' bodies, seated apart
fight_law._PAIR_BOUT_AT.clear()
check("6m. no memory, no bar", fight_law.arm_wrestle_barred(
    conn, A, pid, NOW, check_cooldown=True) == "")
fight_law.record_arm_wrestle_attempt(A, pid, NOW)
check("6n. a bout, refusal or lapse bars the pair for 60 game minutes",
      fight_law.arm_wrestle_barred(conn, A, pid, NOW + 59,
                                   check_cooldown=True) == "cooldown"
      and fight_law.arm_wrestle_barred(conn, pid, A, NOW,
                                       check_cooldown=True) == "cooldown"
      and fight_law.arm_wrestle_barred(conn, A, pid, NOW + 60,
                                       check_cooldown=True) == "")
check("6o. ...and the menu drops that target meanwhile",
      pid not in amenu()["arm_wrestle_targets"]
      and B in amenu()["arm_wrestle_targets"])
fight_law._PAIR_BOUT_AT.clear()
verb_law._asleep = lambda conn_, cid, *a, **k: cid == A
check("6p. the CHALLENGER asleep bars it too (both sides are read)",
      fight_law.arm_wrestle_barred(conn, A, pid, NOW) == "asleep")
verb_law._asleep = lambda *a, **k: False
bind_gate._is_lying = lambda rec: bool(rec and rec.get("L"))
_orig_book = bind_gate._book_rec
bind_gate._book_rec = lambda c_, cid, now: {"L": True} if cid == A else None
check("6q. the challenger lying down bars it",
      fight_law.arm_wrestle_barred(conn, A, pid, NOW) == "lying")
bind_gate._is_lying = _orig_lying
ie._held_poses[A] = {"verb": "embrace", "partners": [A, pid]}
bind_gate._book_rec = _orig_book
check("6r. a hold between the two themselves bars it (let go first)",
      fight_law.arm_wrestle_barred(conn, A, pid, NOW) == "held")
ie.clear_held_poses()
ie._held_poses[pid] = {"verb": "embrace", "partners": [pid, C]}
check("6s. the other side held with a third bars it, either way round",
      fight_law.arm_wrestle_barred(conn, A, pid, NOW) == "held"
      and fight_law.arm_wrestle_barred(conn, pid, A, NOW) == "held")
ie.clear_held_poses()
bind_gate._book_rec = lambda c_, cid, now: {
    "verb": "sit", "station": ("tbl_1:a" if cid == A else "bench_2:b")}
check("6t. both seated on different furnishings: seated_apart",
      fight_law.arm_wrestle_barred(conn, A, pid, NOW) == "seated_apart")
bind_gate._book_rec = lambda c_, cid, now: {
    "verb": "sit", "station": ("tbl_1:a" if cid == A else "tbl_1:b")}
check("6u. ...at the same table it is held",
      fight_law.arm_wrestle_barred(conn, A, pid, NOW) == "")
bind_gate._book_rec = lambda c_, cid, now: (
    {"verb": "sit", "station": "tbl_1:a"} if cid == A else None)
check("6v. one seated and one standing is held (she rises or he comes)",
      fight_law.arm_wrestle_barred(conn, A, pid, NOW) == "")
bind_gate._book_rec = _orig_book

# the player's own offer: the new refusals have their narration
fight_law.record_arm_wrestle_attempt(pid, A, NOW)
reach, ver, out = reach_of([{"verb": "arm_wrestle", "target_cid": A,
                             "amount": 5}])
check("6w. the lord's own offer inside the hour is NOT cooled down (a rematch)",
      reach is not None and not any("moment has passed" in v["line"]
                                    for v in ver), str(ver))
check("6w2. ...while an NPC's re-challenge of him inside the hour is barred",
      fight_law.arm_wrestle_barred(conn, A, pid, NOW,
                                   check_cooldown=True) == "cooldown"
      and fight_law.arm_wrestle_barred(conn, pid, A, NOW) == "")
fight_law._PAIR_BOUT_AT.clear()

# --- NPC -> PLAYER: the challenge becomes his banner ----------------------
reset_talk()
set_gold(pid, 500)
set_gold(A, 300)
set_gold(B, 70)
set_gold(C, 10)
set_gold(D, 20)
main.character_moods[A] = "calm"
challenge = structured(speech="Care to try your arm?", acts=[
    {"verb": "arm_wrestle", "target": pid, "stake": 40},
    {"verb": "give", "target": pid, "amount": 5}])
challenge["leave_room"] = True
f = _Fake(challenge)
t = turn(f, npcA, None)
co = t.get("contact_offer") or {}
check("6x. the challenge sets contact_offer with the stake and can_cover",
      co.get("verb") == "arm_wrestle" and co.get("what") == "arm_wrestle"
      and co.get("amount") == 40 and co.get("from_cid") == A
      and co.get("can_cover") is True, str(co))
check("6y. ...and her same-turn give and leave_room are dropped",
      not t.get("leave_room") and gold(pid) == 500 and gold(A) == 300
      and not any(a.get("verb") == "give" for a in t.get("actions") or []),
      str((t.get("leave_room"), gold(pid), gold(A))))
check("6z. nothing moved and no bout yet", not t.get("bout")
      and gold(pid) == 500 and gold(A) == 300)

# G#21 ONE PENDING SLOT: a second soul's offer while his answer to the first
# still waits (two NPC turns back to back) is dropped, never evicting it
reset_talk()
set_gold(pid, 500)
set_gold(A, 300)
_held_off = {"verb": "kiss", "from_cid": B, "from_name": "B"}
main._pending_reach["offer"] = dict(_held_off)
t_p = turn(_Fake(structured(speech="Care to try your arm?", acts=[
    {"verb": "arm_wrestle", "target": pid, "stake": 40}])), npcA, None)
check("6x2. an offer at the lord while another waits is dropped, the first kept",
      not t_p.get("contact_offer")
      and main._pending_reach["offer"] == _held_off,
      str((t_p.get("contact_offer"), main._pending_reach["offer"])))
reset_talk()
set_gold(pid, 500)
set_gold(A, 300)

# the take: the exact stake, one bout, no romantic sight, no fade, she answers
main._pending_reach["offer"] = dict(co)
t0 = total()
_seen_rom = []
_orig_rsph = main._room_sees_player_hand
main._room_sees_player_hand = lambda *a, **k: (
    _seen_rom.append(k.get("romantic")), _orig_rsph(*a, **k))[1]
res, out = run_tokens([{"verb": "take", "target_cid": A}])
main._room_sees_player_hand = _orig_rsph
vv = next((v for v in (res[5] or []) if v["verb"] == "arm_wrestle"), {})
bt = vv.get("bout") or {}
check("6aa. the take holds the bout: accepted, bout carries from_take",
      vv.get("outcome") == "accepted" and bt.get("from_take") is True
      and {bt.get("winner"), bt.get("loser")} == {pid, A}, str(vv))
check("6ab. ...for the EXACT stake, coin conserved",
      bt.get("wager") == 40 and total() == t0
      and abs(gold(pid) - 500) == 40, f"{gold(pid)} {bt}")
check("6ac. ...no romantic sight and no fade_due",
      not any(_seen_rom) and "fade_due" not in out, str((_seen_rom, out)))
check("6ad. ...the challenger is named to answer this turn",
      out.get("take_cid") == A, str(out))
check("6ae. ...and the pair now has its 60-minute memory",
      fight_law.arm_wrestle_barred(conn, A, pid, NOW,
                                   check_cooldown=True) == "cooldown")

# the decline: nothing moves, the memory starts
reset_talk()
set_gold(pid, 500)
set_gold(A, 300)
main._pending_reach["offer"] = dict(co)
t0 = total()
res, out = run_tokens([{"verb": "decline", "target_cid": A}])
vv = next((v for v in (res[5] or []) if v["verb"] == "arm_wrestle"), {})
check("6af. a decline moves nothing and holds no bout",
      vv.get("outcome") == "refused" and not vv.get("bout")
      and gold(pid) == 500 and gold(A) == 300)
check("6ag. ...and starts the pair's 60-minute memory",
      fight_law.arm_wrestle_barred(conn, A, pid, NOW,
                                   check_cooldown=True) == "cooldown")

# accepting with an empty purse
reset_talk()
set_gold(pid, 10)
set_gold(A, 300)
co_poor = dict(co, can_cover=False)
main._pending_reach["offer"] = dict(co_poor)
res, out = run_tokens([{"verb": "take", "target_cid": A}])
vv = next((v for v in (res[5] or []) if v["verb"] == "arm_wrestle"), {})
check("6ah. an accept the lord's purse cannot cover fails plainly, nothing moves",
      vv.get("outcome") == "impossible" and not vv.get("bout")
      and "purse" in (vv.get("line") or "") and gold(pid) == 10
      and gold(A) == 300, str(vv))

# a challenge the lord's purse cannot cover reaches him with can_cover False
reset_talk()
set_gold(pid, 10)
set_gold(A, 300)
f = _Fake(structured(speech="Come.", acts=[
    {"verb": "arm_wrestle", "target": pid, "stake": 40}]))
t = turn(f, npcA, None)
check("6ai. can_cover is False when the lord cannot cover the stake",
      (t.get("contact_offer") or {}).get("can_cover") is False,
      str(t.get("contact_offer")))

# the grammar caps her stake at her purse; an over-stake act is dropped
reset_talk()
set_gold(pid, 500)
set_gold(A, 25)
f = _Fake(structured(speech="Come.", acts=[
    {"verb": "arm_wrestle", "target": pid, "stake": 90}]))
t = turn(f, npcA, None)
check("6aj. a stake above her purse never becomes an offer",
      not t.get("contact_offer"), str(t.get("contact_offer")))
check("6ak. ...the schema's stake maximum was her purse (25)",
      '"maximum": 25' in f.formats())

# a bystander challenged: dropped, nothing pending
reset_talk()
set_gold(A, 300)
f = _Fake(structured(speech="You there.", acts=[
    {"verb": "arm_wrestle", "target": C, "stake": 5}]))
t = turn(f, npcA, None)
sess6 = parley_turn._session_for(main, player)
check("6al. a challenge at a bystander outside the talk is dropped",
      not t.get("contact_offer") and C not in
      (getattr(sess6, "pending_offers", None) or {}))

# --- NPC -> MEMBER: held for her turn, settled with the STAKE -------------
reset_talk(members=(A, B))
set_gold(pid, 500)
set_gold(A, 300)
set_gold(B, 70)
sess6 = parley_turn._session_for(main, player)
try:
    sess6.members.update({A, B})
except Exception:
    pass
f = _Fake(structured(speech="Brother, a wager?", acts=[
    {"verb": "arm_wrestle", "target": B, "stake": 30}]))
t = turn(f, npcA, None)
held = (getattr(sess6, "pending_offers", None) or {}).get(B) or {}
_aw_deeds = [d for d in (t.get("deeds") or [])
             if "challenges" in str(d.get("text"))]
check("6am2. ...and leaves a fixed deed line naming both and the stake",
      len(_aw_deeds) == 1 and npcA["name"] in _aw_deeds[0]["text"]
      and npcB["name"] in _aw_deeds[0]["text"]
      and fm.fmt_lsd(30) in _aw_deeds[0]["text"], str(t.get("deeds")))
check("6am3. ...and the challenged member is the owed addressee (answers next)",
      (parley_turn.owed_addressee_of(sess6) or {}).get("cid") == B,
      str(parley_turn.owed_addressee_of(sess6)))
check("6am. a challenge at a member is held for her turn WITH its stake",
      held.get("verb") == "arm_wrestle" and held.get("amount") == 30
      and held.get("actor_cid") == A, str(held))
t0 = total()
f2 = _Fake(structured(speech="Done.", reply="accept"))
t2 = turn(f2, npcB, None)
b2 = t2.get("bout") or {}
check("6an. her accept holds the bout for the STAKE (not 0), coin conserved",
      {b2.get("winner"), b2.get("loser")} == {A, B} and b2.get("wager") == 30
      and total() == t0 and abs(gold(A) - 300) == 30, str((b2, gold(A))))
check("6ao. the turn payload carries the bout (a bout that is not the lord's)",
      bool(t2.get("bout")) and not t2.get("reach_verdict"))
check("6ap. her prompt had the stake and HER purse",
      fm.fmt_lsd(30) in f2.prompt_text()
      and "You hold " + fm.fmt_lsd(70) in f2.prompt_text())
hist = list(main.session_history)
bl = next(((n, tx) for n, tx in hist if "beats" in tx and "wrestle" in tx),
          None)
check("6aq. the bout line keeps the floor winner's name but is stamped with "
      "the CHALLENGER's id (not merged into her own lines)",
      bl is not None and bl[0] == npcB["name"]
      and _when_p.speaker_id_of(bl[1]) == A, str(hist[-3:]))
exB = main.format_recent_exchanges(main.session_history, npcB)
check("6aq2. ...and her next prompt reads it as a new event, not as hers",
      sum(1 for ln in exB.splitlines() if "beats" in ln) == 1
      and not any("beats" in ln and "(you" in ln for ln in exB.splitlines()),
      exB)
reset_talk(members=(A, B))
set_gold(B, 10)
f = _Fake(structured(speech="Brother, a wager?", acts=[
    {"verb": "arm_wrestle", "target": B, "stake": 30}]))
turn(f, npcA, None)
f2 = _Fake(structured(speech="Cannot.", reply="decline"))
t2 = turn(f2, npcB, None)
check("6ar. a member who declines: nothing moves, no bout",
      not t2.get("bout") and gold(B) == 10)
check("6as. a stake above the MEMBER's purse locks her reply to decline",
      '"enum": ["decline"]' in f2.formats(), f2.formats()[:200])

# --- the challenger called away mid-offer: no bout, no coin, offer gone ----
reset_talk(members=(A, B))
set_gold(A, 300)
set_gold(B, 70)
sess7 = parley_turn._session_for(main, player)
try:
    sess7.members.update({A, B})
except Exception:
    pass
turn(_Fake(structured(speech="Brother, a wager?", acts=[
    {"verb": "arm_wrestle", "target": B, "stake": 30}])), npcA, None)
check("7a. the member's challenge is held", (getattr(
    sess7, "pending_offers", None) or {}).get(B, {}).get("actor_cid") == A)
main._withdraw_from_parley(A, why="called away")
check("7b. the challenger leaving drops the offer she MADE",
      B not in (getattr(sess7, "pending_offers", None) or {})
      and B not in main.parley_pending_offers)
# a reach at the lord goes with her too
main._pending_reach["offer"] = {"verb": "arm_wrestle", "from_cid": A,
                                "from_name": npcA["name"], "amount": 10}
main._withdraw_from_parley(A, why="called away")
check("7c. ...and so does her reach at the lord",
      main._pending_reach["offer"] is None)
main._pending_reach["offer"] = {"verb": "arm_wrestle", "from_cid": B}
main._withdraw_from_parley(A, why="called away")
check("7d. ...but another soul's reach stands",
      (main._pending_reach["offer"] or {}).get("from_cid") == B)
main._clear_parley_state()
check("7e. a parley close clears the pending reach",
      main._pending_reach["offer"] is None)
# the settle backstop: she has left the room, nothing moves
fight_law._PAIR_BOUT_AT.clear()
set_gold(pid, 500)
set_gold(A, 300)
move_engine._write_both(A, OTHER or ROOM)
main.character_locations[A] = OTHER or ROOM
t0 = total()
res_far = fight_law.arm_wrestle(conn, A, pid, 40, NOW)
if OTHER:
    check("7f. fight_law refuses a bout across rooms, nothing moves",
          not res_far.get("ok") and total() == t0
          and gold(pid) == 500 and gold(A) == 300, str(res_far))
    from db import handshake as _hs7
    st7 = _hs7.settle(conn, "arm_wrestle", _npc(A, 0), player, True, NOW,
                      locations=main.character_locations,
                      player_id=pid, sess=sess7, by="npc", tag="probe",
                      stake={"amount": 40})
    check("7g. handshake settle refuses with the plain barred line, no bout",
          not st7.get("bout") and "cannot arm-wrestle" in str(st7.get("line"))
          and total() == t0, str(st7))
move_engine._write_both(A, ROOM)
main.character_locations[A] = ROOM

main.ensure_has_met  # (kept referenced)
verb_law._asleep = _orig_asleep
bind_gate._is_lying = _orig_lying
bind_gate._book_rec = _orig_book
fight_law._PAIR_BOUT_AT.clear()

# ===========================================================================
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:", FAILED)
    sys.exit(1)
sys.exit(0)
