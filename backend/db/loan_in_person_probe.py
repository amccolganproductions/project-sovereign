"""
Loans in person probe (Living Towns, town services II): the lord ASKS a lender in the talk, the
lender answers in his OWN turn, and the loan is the ordinary finance_loans loan (the Debts ledger).
Built on the arm-wrestle offer probe's harness (a fake model, a real talk).

  0. who lends: a Market Warden (burgess) and a rich miser (moneylender) are lenders among the
     souls in the room; an ordinary soul is not.
  1. The token `{verb: 'loan', target_cid, amount}` arms the reach and moves NOTHING; a soul who is
     no lender, a sum under a pound or past the ceiling, a second offer in the turn, a loan of that
     kind still owed are refused with nothing moving.
  2. His accept strikes the loan: the principal leaves HIS purse for the lord's title (coin
     conserved), the OWES_DEBT edge and the frozen terms are the Debts ledger's own; a decline and a
     missing reply lend nothing.
  3. TERMS FOLLOW REGARD: the monthly rate is the kind's own rate scaled by the lender's OPINION_OF
     the lord (better regard, lower rate; worse, higher), frozen into the loan.
  4. The grammar locks his answer to `decline` only when the loan cannot be made; otherwise it is
     his own. His prompt carries the sum, the rate and HIS purse, never the lord's.
  5. An accept after the lender's purse was emptied fails cleanly, nothing moves, an honest line.
  6. An accepted loan drops his same-turn `give` (no double coin).
  7. chip_menu_payload lists the lenders in the talk with their sums and rate; the sums are whole
     pounds, at most three, none past the ceiling.
  8. NEGATIVE=1 (LOAN_IN_PERSON_NEGATIVE) flattens regard_factor to 1.0 and 3 fails.

Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe loan_in_person_probe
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
from db import finance_engine as fe  # noqa: E402
from db import finance_loans as fl  # noqa: E402
from db import loan_in_person as lip  # noqa: E402
from db import idle_engine as ie    # noqa: E402
from db import verb_law             # noqa: E402
from db import bind_gate            # noqa: E402
from db import fight_law            # noqa: E402
from db import deed_menu            # noqa: E402
from db import lieges               # noqa: E402

NEGATIVE = os.environ.get("LOAN_IN_PERSON_NEGATIVE") == "1"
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
if NEGATIVE:
    lip.regard_factor = lambda regard: 1.0           # the fix broken: regard no longer sets the rate

# ---------------------------------------------------------------------------
# The stage: the player's keep room, souls in it.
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

titled = {r[0] for r in rows("MATCH (h:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN DISTINCT h.id")}
from db.schedule_model import CLERGY_ROLES  # noqa: E402
from db import merchant_purse  # noqa: E402
cands = []
for cid, name, roles in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
        "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
        "AND coalesce(c.is_noble, false) = false "
        "RETURN c.id, c.name, c.roles ORDER BY c.id LIMIT 400"):
    rs = {str(r) for r in (roles or [])}
    if cid in titled or rs & CLERGY_ROLES or rs & set(merchant_purse.TRADER_ROLES):
        continue
    cands.append((cid, name, list(roles or [])))
assert len(cands) >= 4, "the world has too few ordinary souls"
A, B, C, D = (c[0] for c in cands[:4])         # A the warden, B the miser, C ordinary, D a second warden
NAMES = {c[0]: c[1] for c in cands}
for cid in (A, B, C, D):
    move_engine._write_both(cid, ROOM)
    pose_book.release(conn, cid)
conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": A, "r": list(dict.fromkeys(
    [x for x in cands[0][2]] + ["Market Warden"]))})
conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": D, "r": list(dict.fromkeys(
    [x for x in cands[3][2]] + ["Market Warden"]))})
conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t",
             {"c": B, "t": ["Greedy", "Callous", "Gluttonous"]})

player, npcs = main.fetch_characters(conn)
by_id = {n["id"]: n for n in npcs}


def _npc(cid):
    return by_id.get(cid) or {"id": cid, "name": NAMES[cid], "roles": [], "role_desc": "someone"}


npcA, npcB, npcC, npcD = (_npc(A), _npc(B), _npc(C), _npc(D))
NPCS = [npcA, npcB, npcC, npcD]
NPC_DICT = {n["id"]: n for n in NPCS}
ALL = [player] + NPCS
NOW = de.now_abs(conn)
verb_law._asleep = lambda *a, **k: False       # the schedule's hour is no test


def gold(cid):
    return purse.balance(conn, ("char", cid))


def set_gold(cid, g):
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": cid, "g": int(g)})


TID = lieges.top_title(conn, pid)
check("0a. the lord holds a seal to borrow upon", bool(TID))


def title_gold():
    return int(rows("MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": TID})[0][0])


def loans():
    return fl._defaults(fe._load_state(conn))["loans"]


def clear_loans():
    st = fl._defaults(fe._load_state(conn))
    for k in list(st["loans"]):
        conn.execute("MATCH (a:Character)-[r:OWES_DEBT]->(b:Character) WHERE r.case_id = $k DELETE r", {"k": k})
        st["loans"].pop(k, None)
        st["loan_sched"].pop(k, None)
        st["gage"].pop(k, None)
    st["no_credit"] = {}
    fe._save_state(conn, st)


def set_regard(lender, score):
    conn.execute("MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) DELETE r",
                 {"a": lender, "b": pid})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:OPINION_OF {score: $s}]->(b)", {"a": lender, "b": pid, "s": int(score)})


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
                r = (outer.replies.pop(0) if len(outer.replies) > 1 else outer.replies[0])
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
        return "\n".join(json.dumps(c.get("response_format") or {}) for c in self.calls)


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


def reset_talk(members=(B,)):
    ie.clear_held_poses()
    fight_law._PAIR_BOUT_AT.clear()
    for _c in (A, B, C, D):
        ie._notes.pop(_c, None)
        main.character_locations[_c] = ROOM
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, *members}
    main.turns_since_last_speech = {c: 0 for c in members}
    main.pending_join_requests = set()
    main.session_history = [(player["name"], "Come here.")]
    main.witnessed_history = {}
    main.bed_rolled_with.clear()
    main.parley_pending_offers.clear()
    main._pending_reach["offer"] = None


def run_tokens(tokens):
    out = {}
    res = main._execute_player_tokens(conn, player, NPCS, tokens, NOW, out=out)
    return res, out


def reach_of(tokens):
    res, out = run_tokens(tokens)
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
    return gold(pid) + gold(A) + gold(B) + gold(C) + gold(D) + title_gold()


# ===========================================================================
print("\n--- 0. who lends ---")
clear_loans()
set_gold(A, 6000)
set_gold(D, 6000)
set_gold(B, 4000)
set_gold(C, 4000)
set_gold(pid, 100)
set_regard(A, 0)
set_regard(B, 0)
lend = lip.lenders_among(conn, pid, [A, B, C, D])
check("0b. a Market Warden is a burgess lender", lend.get(A, {}).get("kind") == "burgess", str(lend))
check("0c. a rich miser is a moneylender", lend.get(B, {}).get("kind") == "moneylender", str(lend))
check("0d. an ordinary soul, however rich, is no lender", C not in lend, str(lend))
optB = lip.options(conn, pid, B)
check("0e. the miser's ceiling is his purse less the pound he keeps back",
      optB["ok"] and optB["ceiling_d"] <= 4000 - fl.MONEYLENDER_KEEP_D and optB["ceiling_d"] % 240 == 0, str(optB))

# 0f-0i (review 2026-11-12): what a Warden can TRULY lend, and where he keeps his office
capA = lip.capacity(conn, pid, A)
check("0f a lender's capacity is finance_loans' own (a Warden's purse AND the merchants' spare coin)",
      capA == fl._lend_capacity(conn, "burgess", {"cid": A, "county_id": lend[A].get("county") or ""})
      and capA >= 6000, str(capA))
set_gold(A, 0)
cap_empty = lip.capacity(conn, pid, A)
pool_spare = sum(max(0, int(m["gold"]) - fl.MERCHANT_KEEP_D) for m in fl._merchant_pool(conn).values())
check("0g a Warden who holds nothing of his own still has the merchants' spare coin to lend",
      cap_empty == pool_spare, f"{cap_empty} vs pool {pool_spare}")
set_gold(A, 6000)
check("0h a soul who is no lender has no capacity", lip.capacity(conn, pid, C) == 0)
_mk = None
for _sid, _nm, _bl in rows("MATCH (s:LocationNode) WHERE s.type = 'Structure' RETURN s.id, s.name, s.blob "
                           "ORDER BY s.id LIMIT 4000"):
    try:
        _b = json.loads(_bl) if _bl else {}
    except Exception:
        _b = {}
    if fl._is_market(_nm, _b if isinstance(_b, dict) else {}):
        _mk = _sid
        break
if _mk:
    move_engine._write_both(D, _mk)
    lend_d = lip.lenders_among(conn, pid, [D]).get(D, {})
    check("0i a Market Warden's office is the Market he stands in, and his county follows it",
          lend_d.get("place_id") == _mk and bool(lend_d.get("county")), str(lend_d))
    rec_fake = {"kind": "burgess", "office": {"place_id": _mk}}
    _holders = [c for c, _n in fl._holders_at(conn, _mk, {"Market Warden"})]
    _suc = fl._successor(conn, rec_fake, A)
    check("0j the loan he struck passes to the next Warden AT that Market when he dies",
          D in _holders and _suc in _holders, f"{_suc} among {_holders}")
    move_engine._write_both(D, ROOM)
lip._MONTH_COIN[("x", 1, 1)] = 5
lip.reset_memo()
check("0k the month's coin memo is forgotten on a world switch (reset_memo)", not lip._MONTH_COIN)

# ===========================================================================
print("\n--- 1. the token ---")
reset_talk()
t0 = total()
reach, ver, out = reach_of([{"verb": "loan", "target_cid": B, "amount": 480}])
check("1a. the token arms a loan offer at him, carrying the sum",
      bool(reach) and reach["verb"] == "loan" and reach["target_cid"] == B and reach["amount"] == 480, str(reach))
check("1b. ...as a PENDING verdict, and nothing has moved",
      any(v["verb"] == "loan" and v["outcome"] == "pending" for v in ver) and total() == t0
      and not loans(), str(ver))
reach, ver, out = reach_of([{"verb": "loan", "target_cid": C, "amount": 480}])
check("1c. a soul who is no lender is refused, nothing armed", reach is None and any(
    v["verb"] == "loan" and v["outcome"] == "impossible" for v in ver), str(ver))
reach, ver, out = reach_of([{"verb": "loan", "target_cid": B, "amount": 100}])
check("1d. under a pound is refused", reach is None and any(v["outcome"] == "impossible" for v in ver), str(ver))
reach, ver, out = reach_of([{"verb": "loan", "target_cid": B, "amount": 99999}])
check("1e. past the ceiling is refused", reach is None and any(v["outcome"] == "impossible" for v in ver), str(ver))
reach, ver, out = reach_of([{"verb": "loan", "target_cid": B, "amount": 480},
                            {"verb": "loan", "target_cid": A, "amount": 480}])
check("1f. a second offer in the turn is refused, not silent", bool(reach) and reach["target_cid"] == B and any(
    v["outcome"] == "impossible" for v in ver), str(ver))

# ===========================================================================
print("\n--- 2. accept / decline ---")
reset_talk()
set_gold(B, 4000)
set_regard(B, 0)
t0 = total()
reach, ver, out = reach_of([{"verb": "loan", "target_cid": B, "amount": 480}])
f = _Fake(structured(reply="accept", speech="Very well."))
t = turn(f, npcB, reach)
rv = t.get("reach_verdict") or {}
ls = loans()
rec = next(iter(ls.values()), {}) if ls else {}
check("2a. the wire verdict is accepted", rv.get("outcome") == "accepted", str(rv))
check("2b. the principal left HIS purse for the lord's title; coin conserved",
      gold(B) == 4000 - 480 and total() == t0 and title_gold() >= 480, f"{gold(B)} {total()} vs {t0}")
edge = rows("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) RETURN r.pence, r.kind, r.case_id",
            {"a": pid, "b": B})
check("2c. the OWES_DEBT edge is the ledger's own: loan:moneylender, the sum owed",
      len(edge) == 1 and int(edge[0][0]) == 480 and edge[0][1] == "loan:moneylender", str(edge))
check("2d. the frozen terms name him and the sum",
      rec.get("creditor_cid") == B and rec.get("principal") == 480 and rec.get("kind") == "moneylender", str(rec))
view = fl.view(conn, fl._defaults(fe._load_state(conn)), fl._held_title(conn, pid, TID))
check("2e. the Debts view lists it", any(d.get("creditor_cid") == B and d.get("is_loan")
                                         for d in view.get("debts", [])), str(view)[:300])
check("2f. the line is a counted-out narration", "counts out" in (rv.get("line") or ""), str(rv.get("line")))
# a second ask of the same kind is refused while it is owed
reset_talk()
reach, ver, out = reach_of([{"verb": "loan", "target_cid": B, "amount": 480}])
check("2g. a loan of that kind still owed: refused at the token", reach is None, str(ver))
clear_loans()

reset_talk()
set_gold(B, 4000)
t0 = total()
reach, ver, out = reach_of([{"verb": "loan", "target_cid": B, "amount": 480}])
f = _Fake(structured(reply="decline", speech="No."))
t = turn(f, npcB, reach)
check("2h. his decline lends nothing", total() == t0 and not loans() and gold(B) == 4000
      and (t.get("reach_verdict") or {}).get("outcome") != "accepted", str(t.get("reach_verdict")))
check("2i. ...and the refusal is the transcript's", any("will not lend" in tx for _n, tx in main.session_history),
      str(main.session_history[-3:]))
reset_talk()
reach, ver, out = reach_of([{"verb": "loan", "target_cid": B, "amount": 480}])
f = _Fake(structured(reply=None, speech="Hm."))
t = turn(f, npcB, reach)
check("2j. no reply is a decline", total() == t0 and not loans())

# ===========================================================================
print("\n--- 3. the terms follow his regard ---")
rates = {}
for score, label in ((60, "best"), (0, "stranger"), (-60, "worst")):
    clear_loans()
    reset_talk()
    set_gold(B, 4000)
    set_regard(B, score)
    reach, ver, out = reach_of([{"verb": "loan", "target_cid": B, "amount": 480}])
    f = _Fake(structured(reply="accept"))
    turn(f, npcB, reach)
    ls = loans()
    rates[label] = float(next(iter(ls.values()))["rate"]) if ls else None
check("3a. at +60 regard the moneylender asks 1.8 a month (3% x 0.6)", rates["best"] == 0.018, str(rates))
check("3b. a stranger pays the kind's own 3%", rates["stranger"] == 0.03, str(rates))
check("3c. at -60 he asks 4.2 (3% x 1.4)", rates["worst"] == 0.042, str(rates))
check("3d. better regard, lower rate", rates["best"] < rates["stranger"] < rates["worst"], str(rates))
clear_loans()
reset_talk(members=(A,))
set_gold(A, 6000)
set_regard(A, 30)
reach, ver, out = reach_of([{"verb": "loan", "target_cid": A, "amount": 480}])
f = _Fake(structured(reply="accept"))
turn(f, npcA, reach)
ls = loans()
rec = next(iter(ls.values()), {}) if ls else {}
check("3e. a Market Warden lends as a burgess at 1.5% x the regard factor, from his own purse",
      rec.get("kind") == "burgess" and rec.get("creditor_cid") == A
      and abs(float(rec["rate"]) - round(0.015 * lip.regard_factor(30), 4)) < 1e-9, str(rec))
check("3f. ...the Warden's own purse paid it", gold(A) == 6000 - 480 and rec.get("principal") == 480, str(gold(A)))
clear_loans()

# ===========================================================================
print("\n--- 4. the grammar and the prompt ---")
reset_talk()
set_gold(B, 4000)
set_regard(B, 0)
reach, ver, out = reach_of([{"verb": "loan", "target_cid": B, "amount": 480}])
f = _Fake(structured(reply="decline"))
turn(f, npcB, reach)
fm_ = f.formats()
rt = fm_.split("reply_to_offer")[1].split("}")[0]
check("4a. a loan he CAN make leaves both answers his own", '"accept"' in rt and '"decline"' in rt, rt)
prompt = f.prompt_text()
check("4b. his prompt carries the sum, the rate and what he can TRULY lend (the purse less the pound he keeps)",
      "SOMEONE ASKS YOU FOR A LOAN" in prompt and fm.fmt_lsd(480) in prompt and "3 in the hundred" in prompt
      and ("you could put up " + fm.fmt_lsd(4000 - fl.MONEYLENDER_KEEP_D)) in prompt, prompt[-600:])
check("4c. ...and never the lord's own coin", fm.fmt_lsd(100) not in prompt.split("SOMEONE ASKS YOU FOR A LOAN")[1][:600])
# the loan becomes impossible between the ask and his turn: the lender spends himself down
reset_talk()
set_gold(B, 4000)
reach, ver, out = reach_of([{"verb": "loan", "target_cid": B, "amount": 480}])
set_gold(B, 300)
f = _Fake(structured(reply="decline"))
turn(f, npcB, reach)
rt = f.formats().split("reply_to_offer")[1].split("}")[0]
check("4d. a loan that cannot be made locks his answer to decline only",
      '"decline"' in rt and '"accept"' not in rt, rt)
check("4e. ...and his prompt says it cannot be made", "cannot be made" in f.prompt_text())
sch = deed_menu.turn_schema({"offer_to_me": {"from": pid, "what": "loan", "amount": 480, "can_lend": True}})
check("4f. can_lend true keeps both answers", sch["properties"]["reply_to_offer"]["enum"] == ["accept", "decline"])
sch = deed_menu.turn_schema({"offer_to_me": {"from": pid, "what": "loan", "amount": 480, "can_lend": False}})
check("4g. can_lend false locks decline", sch["properties"]["reply_to_offer"]["enum"] == ["decline"])

# ===========================================================================
print("\n--- 5. stale accept, same-turn give ---")
clear_loans()
reset_talk()
set_gold(B, 4000)
reach, ver, out = reach_of([{"verb": "loan", "target_cid": B, "amount": 480}])
set_gold(B, 300)                     # emptied before the answer lands
t0 = total()
f = _Fake(structured(reply="accept", speech="Aye."))
t = turn(f, npcB, reach)
check("5a. an accept after his purse was spent fails cleanly: nothing moves, no loan",
      total() == t0 and not loans() and (t.get("reach_verdict") or {}).get("outcome") != "accepted",
      str(t.get("reach_verdict")))
set_gold(B, 4000)
menu = {"offer_to_me": {"from": pid, "what": "loan", "amount": 480, "can_lend": True},
        "people": [{"id": pid, "label": "the lord"}], "members": [pid]}
turn_in = {"reply_to_offer": "accept",
           "acts": [{"verb": "give", "target": pid, "amount": 20}, {"verb": "stand"}]}
res = dax.execute_structured(conn, {"id": B, "name": NAMES[B]}, turn_in, menu)
verbs = [r.get("verb") for r in res]
check("5b. an accepted loan drops his same-turn give (no double coin); stand stays",
      "give" not in verbs and "stand" in verbs and gold(B) == 4000, str(verbs))

# ===========================================================================
print("\n--- 6. the chips ---")
clear_loans()
reset_talk(members=(A, B, C))
set_gold(B, 4000)
set_gold(A, 6000)
set_regard(B, 0)
set_regard(A, 0)
import time  # noqa: E402
_t0 = time.time()
cm = main.chip_menu_payload(pid)
_ms = (time.time() - _t0) * 1000.0
print(f"(info) chip_menu_payload with two lenders in the talk: {_ms:.0f} ms")
lf = cm.get("loan_from") or {}
check("6a. the chip menu lists the Warden and the miser in the talk, not the ordinary soul",
      set(lf) == {A, B} and C not in lf, str(lf)[:300])
sums = lf.get(B, {}).get("sums") or []
check("6b. at most three sums, whole pounds, none past the ceiling",
      0 < len(sums) <= 3 and all(s % 240 == 0 and s <= lf[B]["ceiling_d"] for s in sums) and 240 in sums, str(lf.get(B)))
check("6c. the rate rides the chip (3 a month for a stranger miser)", lf.get(B, {}).get("rate_pct") == 3.0, str(lf.get(B)))
reset_talk(members=(C,))
check("6d. nobody to ask, no lenders listed", not (main.chip_menu_payload(pid).get("loan_from") or {}))
reset_talk(members=(B,))
reach, ver, out = reach_of([{"verb": "loan", "target_cid": B, "amount": 480}])
turn(_Fake(structured(reply="accept")), npcB, reach)
cm = main.chip_menu_payload(pid)
check("6e. while the loan is owed the lender is listed but not ok, with the reason",
      cm["loan_from"].get(B, {}).get("ok") is False and "repaid" in cm["loan_from"][B].get("why", ""),
      str(cm.get("loan_from")))
clear_loans()

print(f"\n{len(PASSED)}/{len(PASSED) + len(FAILED)} checks passed")
if FAILED:
    print("FAILED:", *FAILED, sep="\n  ")
    sys.exit(1)
