"""
Player chips probe - four conversation actions the player lost when typed
lines became chips (user, 2026-10-25): give, give_item, invite, repay.

docs/deed_channel_contract.md (Player tokens) is the law.

  1. `give` (coin): an OFFER. The token arms the reach and moves nothing; the
     soul answers in her own turn (`reply_to_offer`); an accept moves the coin
     purse to purse (dialogue_actions._give_gold) and records the gift deed the
     receiver learns; a decline moves nothing and is a beat the player sees; an
     accept after the purse has been emptied fails cleanly. A purse that cannot
     cover it, an empty one, a second offer on a line, a shut door and a bribe
     at the same soul in the same breath are all refused with nothing moving.
  2. `give_item`: the same offer for a CARRIED thing; an accept moves the
     OWNS_ITEM edge and records the same gift deed (the item's name); a thing
     not carried, a garment and the light kit are refused; an accept after the
     thing is gone fails cleanly.
  3. `invite`: a soul present and awake joins the talk through the one
     admission door; one not here, already in, asleep, or past the cap is
     refused.
  4. `repay`: a fine (judgment debt) and a loan owed to the soul before him:
     the owed falls by the amount, never below nothing, the coin reaches the
     creditor, an unknown key / the wrong creditor / a short purse refuse.
  5. The NPC knows: the offer's facts ride her prompt; the settled line rides
     the transcript every next prompt reads.
  6. chip_menu: `invitable` and `debts_to` ride the payload.

The LLM is a fake (handshake_probe's). Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe player_chips_probe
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
import parley_session  # noqa: E402
import dialogue_actions as dax  # noqa: E402
from db import pose_book           # noqa: E402
from db import deeds, purse        # noqa: E402
from db import drama_actions as da  # noqa: E402
from db import drama_engine as de   # noqa: E402
from db import finance_loans as fl  # noqa: E402
from db import finance_model as fm  # noqa: E402
from db import handshake as hs      # noqa: E402
from db import idle_engine as ie    # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import verb_law             # noqa: E402
from db.ages import is_infant       # noqa: E402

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
# The stage: the player's keep room and four grown souls.
# ---------------------------------------------------------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
from db import noble_travel  # noqa: E402
from db import fresh_fixtures  # noqa: E402
fresh_fixtures.materialize_player_fort(main.conn)  # a fresh world's keep is a shell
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
for _cid in (A, B, C, D):
    move_engine._write_both(_cid, ROOM)
for _cid in (A, B, C, D, pid):
    pose_book.release(conn, _cid)

player, npcs = main.fetch_characters(conn)
by_id = {n["id"]: n for n in npcs}


def _npc(cid, i):
    return by_id.get(cid) or {"id": cid, "name": souls[i][1], "roles": [],
                              "role_desc": "someone"}


npcA, npcB, npcC, npcD = (_npc(A, 0), _npc(B, 1), _npc(C, 2), _npc(D, 3))
NPCS = [npcA, npcB, npcC, npcD]
NPC_DICT = {n["id"]: n for n in NPCS}
ALL = [player] + NPCS
NOW = de.now_abs(conn)


def gold(cid):
    return purse.balance(conn, ("char", cid))


def set_gold(cid, g):
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g",
                 {"c": cid, "g": int(g)})


# ---------------------------------------------------------------------------
# The fake LLM (handshake_probe's): counts calls, answers from a queue.
# ---------------------------------------------------------------------------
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
        """Everything the model was shown, all calls joined."""
        parts = []
        for c in self.calls:
            for m in c.get("messages") or []:
                parts.append(str(m.get("content") or ""))
        return "\n".join(parts)


def structured(speech="Aye.", reply=None):
    t = {"thought": "t"}
    if reply is not None:
        t["reply_to_offer"] = reply
    t.update({"acts": [], "speech": speech, "beat": "",
              "feelings": [], "mood": None, "voice": "normal",
              "leave_room": False, "order": None, "resolve": None,
              "order_response": None, "note_to_self": None,
              "stated_facts": {}, "change_clothing": None})
    return t


def reset_talk(members=(A,)):
    ie.clear_held_poses()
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


def run_tokens(tokens, who=None):
    out = {}
    res = main._execute_player_tokens(conn, player, who or NPCS, tokens, NOW,
                                      out=out)
    return res, out


def reach_of(tokens, who=None):
    """Arm the offer through the token and return (reach with the actor
    stamped as post_chat_turn does, verdicts, out)."""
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


def gift_deeds_for(giver, receiver):
    """[deed id] of kind gift, by `giver`, that `receiver` knows."""
    out = []
    for (did,) in rows("MATCH (c:Character {id: $g})-[:INVOLVED_IN]->"
                       "(d:Deed {kind: 'gift'}) RETURN DISTINCT d.id",
                       {"g": giver}):
        if any(k[0] == receiver for k in deeds.knowers(conn, did)):
            out.append(did)
    return out


def new_item(item_id, name, blob=""):
    conn.execute(
        "CREATE (i:ItemNode {id: $i, name: $n, value: 7, bonus: '', "
        "blob: $b})", {"i": item_id, "n": name, "b": blob})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": pid, "i": item_id})


def owner_of(item_id):
    r = rows("MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
             "RETURN c.id", {"i": item_id})
    return r[0][0] if r else None


# ===========================================================================
# 1. give (coin): an offer, answered; only an accept moves the coin.
# ===========================================================================
print("\n--- 1. give: an offer the soul answers ---")
reset_talk()
set_gold(pid, 500)
set_gold(A, 0)
reach, ver, out = reach_of([{"verb": "give", "target_cid": A, "amount": 200}])
check("1a. the token arms a give offer at her, carrying the sum",
      bool(reach) and reach["verb"] == "give" and reach["target_cid"] == A
      and reach["amount"] == 200, str(reach))
check("1b. ...as a PENDING verdict, and nothing has moved",
      any(v["verb"] == "give" and v["outcome"] == "pending" for v in ver)
      and gold(pid) == 500 and gold(A) == 0, str((ver, gold(pid), gold(A))))

f = _Fake(structured(reply="accept", speech="Thank you."))
t = turn(f, npcA, reach)
check("1c. her accept moves the coin purse to purse",
      gold(pid) == 300 and gold(A) == 200, f"{gold(pid)} / {gold(A)}")
check("1d. ...the wire says accepted, and a done deed names the gift",
      (t.get("reach_verdict") or {}).get("outcome") == "accepted"
      and any(d.get("style") == "done" and "gives" in (d.get("text") or "")
              for d in t.get("deeds") or []), str(t.get("reach_verdict")))
check("1e. ...the gift deed is recorded and she knows it",
      len(gift_deeds_for(pid, A)) == 1, str(gift_deeds_for(pid, A)))
prompt = f.prompt_text()
check("1f. the offer's facts rode her prompt (what and how much), no steering",
      "OFFERS YOU A GIFT" in prompt and fm.fmt_lsd(200) in prompt
      and "holds out" in prompt, "" if "OFFERS YOU A GIFT" in prompt
      else "no gift block in the prompt")
check("1g. the settled line is in the transcript the next turn reads",
      any("gives" in (tx or "") and fm.fmt_lsd(200) in (tx or "")
          for _n, tx in main.session_history), str(main.session_history[-3:]))

# decline: nothing moves, a beat the player sees
reset_talk()
set_gold(pid, 500)
set_gold(A, 0)
reach, ver, out = reach_of([{"verb": "give", "target_cid": A, "amount": 100}])
t = turn(_Fake(structured(reply="decline", speech="Keep it.")), npcA, reach)
check("1h. her decline moves nothing", gold(pid) == 500 and gold(A) == 0)
check("1i. ...a refused verdict and a declined deed the player sees",
      (t.get("reach_verdict") or {}).get("outcome") == "refused"
      and any(d.get("style") == "declined" and "will not take" in
              (d.get("text") or "") for d in t.get("deeds") or []),
      str((t.get("reach_verdict"), t.get("deeds"))))
check("1j. ...and the refusal is in the transcript too",
      any("will not take" in (tx or "") for _n, tx in main.session_history))

# no reply at all is a decline (the standing rule)
reset_talk()
reach, ver, out = reach_of([{"verb": "give", "target_cid": A, "amount": 50}])
t = turn(_Fake(json.dumps({"thought": "t", "speech": "Hm.", "action": ""})),
         npcA, reach)
check("1k. no reply is a decline: nothing moves",
      gold(pid) == 500 and gold(A) == 0
      and (t.get("reach_verdict") or {}).get("outcome") == "refused")

# the purse emptied between the offer and her yes
reset_talk()
set_gold(pid, 500)
reach, ver, out = reach_of([{"verb": "give", "target_cid": A, "amount": 400}])
set_gold(pid, 30)                 # spent it elsewhere before she answered
t = turn(_Fake(structured(reply="accept")), npcA, reach)
check("1l. an accept after the purse was emptied fails cleanly, nothing moves",
      gold(pid) == 30 and gold(A) == 0
      and (t.get("reach_verdict") or {}).get("outcome") == "impossible"
      and any("purse holds less" in (d.get("text") or "")
              for d in t.get("deeds") or []),
      str((gold(pid), gold(A), t.get("reach_verdict"))))
check("1m. ...and no gift deed was made of it", len(gift_deeds_for(pid, A)) == 1)

# refused at the arming, nothing moving
reset_talk()
set_gold(pid, 50)
reach, ver, out = reach_of([{"verb": "give", "target_cid": A, "amount": 400}])
check("1n. a purse that cannot cover it refuses the offer outright",
      reach is None and any(v["outcome"] == "impossible"
                            and "holds only" in v["line"] for v in ver),
      str(ver))
set_gold(pid, 0)
reach, ver, out = reach_of([{"verb": "give", "target_cid": A, "amount": 10}])
check("1o. an empty purse refuses ('empty')",
      reach is None and any("empty" in v["line"] for v in ver), str(ver))
set_gold(pid, 500)
reach, ver, out = reach_of([{"verb": "give", "target_cid": A, "amount": 0}])
check("1p. no sum refuses", reach is None and any(
    v["outcome"] == "impossible" for v in ver))
reach, ver, out = reach_of([{"verb": "give", "target_cid": "nobody_here",
                             "amount": 5}])
check("1q. a target not within reach refuses", reach is None and any(
    v["outcome"] == "impossible" for v in ver))
res, _o = run_tokens([{"verb": "give", "target_cid": A, "amount": 10},
                      {"verb": "give", "target_cid": B, "amount": 10}])
check("1r. giving twice in one turn: the second is refused, not silent",
      res[3] and res[3]["target_cid"] == A
      and sum(1 for v in (res[5] or []) if v["outcome"] == "impossible") == 1,
      str(res[5]))
res, _o = run_tokens([{"verb": "offer", "what": "hug", "target_cid": A},
                      {"verb": "give", "target_cid": A, "amount": 10}])
check("1s. a hug armed first: the gift is refused (one reach a turn)",
      res[3] and res[3]["verb"] == "hug" and any(
          v["verb"] == "give" and v["outcome"] == "impossible"
          for v in (res[5] or [])), str(res[5]))

# the shut door stops it; the bribe at the same soul wins the cap
main.door_parley.clear()
main.door_parley.update({"cid": A, "door_open": False})
kept, refused = main._door_filter_tokens(
    [{"verb": "give", "target_cid": A, "amount": 5},
     {"verb": "give_item", "target_cid": A, "item_id": "x"}], pid)
main.door_parley.clear()
check("1t. through a shut door both gifts are stopped (narration verdicts)",
      kept == [] and len(refused) == 2, str((kept, refused)))
kept, cap_v = main._cap_turn_tokens(
    [{"verb": "attempt", "ctype": "bribery", "stake": "favour",
      "target_cid": A, "amount": 40},
     {"verb": "give", "target_cid": A, "amount": 40}], player)
check("1u. a gift at a soul the same line bribes is refused; the bribe stands",
      len(kept) == 1 and kept[0]["verb"] == "attempt" and len(cap_v) == 1
      and cap_v[0]["verb"] == "give", str((kept, cap_v)))
kept, cap_v = main._cap_turn_tokens(
    [{"verb": "attempt", "ctype": "bribery", "stake": "favour",
      "target_cid": A, "amount": 40},
     {"verb": "give", "target_cid": B, "amount": 40}], player)
check("1v. ...but a gift to someone ELSE is not touched",
      len(kept) == 2 and not cap_v, str((kept, cap_v)))

# ===========================================================================
# 2. give_item: a carried thing, same offer.
# ===========================================================================
print("\n--- 2. give_item ---")
# A deed's id is (kind, actor, minute, place): a second gift by the same hand in
# the SAME minute is the same deed (replay-safe, deeds.record). The section-1
# coin gifts already used this minute, so the clock moves on for the item.
_orig_now = deeds._now
deeds._now = lambda _c: NOW + 600
reset_talk((B,))
new_item("probe_chip_ring", "Silver Ring")
reach, ver, out = reach_of(
    [{"verb": "give_item", "target_cid": B, "item_id": "probe_chip_ring"}])
check("2a. the token arms a give_item offer naming the thing",
      bool(reach) and reach["verb"] == "give_item"
      and reach["item_name"] == "Silver Ring"
      and any(v["outcome"] == "pending" for v in ver), str((reach, ver)))
check("2b. ...and nothing has changed hands",
      owner_of("probe_chip_ring") == pid)
f = _Fake(structured(reply="accept", speech="How kind."))
t = turn(f, npcB, reach)
check("2c. her accept hands it over (the OWNS_ITEM edge moves)",
      owner_of("probe_chip_ring") == B, str(owner_of("probe_chip_ring")))
check("2d. ...a done deed, accepted verdict, the thing named in the prompt",
      (t.get("reach_verdict") or {}).get("outcome") == "accepted"
      and "silver ring" in f.prompt_text().lower()
      and "OFFERS YOU A GIFT" in f.prompt_text())
check("2e. the SAME gift deed kind records it, she knows it",
      len(gift_deeds_for(pid, B)) == 1, str(gift_deeds_for(pid, B)))
fact_rows = rows("MATCH (d:Deed {kind: 'gift'}) RETURN d.facts")
check("2f. ...with the item for its fact",
      any("item:Silver Ring" in str(r[0]) for r in fact_rows),
      str(fact_rows[-2:]))

reset_talk()
new_item("probe_chip_cup", "Horn Cup")
reach, ver, out = reach_of(
    [{"verb": "give_item", "target_cid": A, "item_id": "probe_chip_cup"}])
t = turn(_Fake(structured(reply="decline")), npcA, reach)
check("2g. a refusal leaves it in his satchel",
      owner_of("probe_chip_cup") == pid
      and (t.get("reach_verdict") or {}).get("outcome") == "refused")

reset_talk()
reach, ver, out = reach_of(
    [{"verb": "give_item", "target_cid": A, "item_id": "probe_chip_cup"}])
conn.execute("MATCH (c:Character {id: $c})-[r:OWNS_ITEM]->(i:ItemNode "
             "{id: $i}) DELETE r", {"c": pid, "i": "probe_chip_cup"})
t = turn(_Fake(structured(reply="accept")), npcA, reach)
check("2h. an accept after the thing is gone fails cleanly",
      owner_of("probe_chip_cup") is None
      and (t.get("reach_verdict") or {}).get("outcome") == "impossible"
      and any("no longer to hand" in (d.get("text") or "")
              for d in t.get("deeds") or []),
      str(t.get("reach_verdict")))

reset_talk()
reach, ver, out = reach_of(
    [{"verb": "give_item", "target_cid": A, "item_id": "never_carried"}])
check("2i. a thing he does not carry is refused outright",
      reach is None and any(v["outcome"] == "impossible" for v in ver))
from db import outfit_store  # noqa: E402
new_item("probe_chip_coat", "Wool Coat",
         blob=json.dumps({"kind": outfit_store.GARMENT_KIND}))
reach, ver, out = reach_of(
    [{"verb": "give_item", "target_cid": A, "item_id": "probe_chip_coat"}])
check("2j. a garment is refused (clothes live in the wardrobe)",
      reach is None and any("garment" in v["line"] for v in ver), str(ver))
new_item("probe_chip_lamp", "Lantern", blob=json.dumps({"unsellable": True}))
reach, ver, out = reach_of(
    [{"verb": "give_item", "target_cid": A, "item_id": "probe_chip_lamp"}])
check("2k. the household's light kit is refused (it is restocked free)",
      reach is None and any("not yours to give" in v["line"] for v in ver),
      str(ver))

# ===========================================================================
# 3. invite: the one admission door.
# ===========================================================================
deeds._now = _orig_now      # section 2's clock put back
print("\n--- 3. invite ---")
reset_talk((A,))
_orig_asleep = verb_law._asleep
verb_law._asleep = lambda *a, **k: False
res, out = run_tokens([{"verb": "invite", "target_cid": B}])
check("3a. a bystander in the room becomes a member",
      B in main.active_parley_members, str(main.active_parley_members))
check("3b. ...a done verdict and a deed the player reads",
      any(v["verb"] == "invite" and v["outcome"] == "done"
          for v in (res[5] or []))
      and any(d["style"] == "done" for d in out["deeds"]), str(res[5]))
check("3c. ...and post_chat_turn is told who was called over",
      out.get("invited") == B, str(out.get("invited")))

res, out = run_tokens([{"verb": "invite", "target_cid": B}])
check("3d. one already in the talk is refused",
      any(v["outcome"] == "impossible" and "already" in v["line"]
          for v in (res[5] or [])) and not out.get("invited"), str(res[5]))

reset_talk((A,))
main.character_locations[C] = "loc_not_this_room_probe"
res, out = run_tokens([{"verb": "invite", "target_cid": C}])
check("3e. a soul not in the room is refused, not admitted",
      C not in main.active_parley_members
      and any(v["outcome"] == "impossible" and "not here" in v["line"]
              for v in (res[5] or [])), str(res[5]))
main.character_locations[C] = ROOM

res, out = run_tokens([{"verb": "invite", "target_cid": "no_such_soul"}])
check("3f. an unknown id is refused",
      "no_such_soul" not in main.active_parley_members
      and any(v["outcome"] == "impossible" for v in (res[5] or [])))

verb_law._asleep = lambda *a, **k: True
res, out = run_tokens([{"verb": "invite", "target_cid": D}])
check("3g. a sleeper is not called into the talk",
      D not in main.active_parley_members
      and any("asleep" in v["line"] for v in (res[5] or [])), str(res[5]))
verb_law._asleep = lambda *a, **k: False

reset_talk((A,))
main.active_parley_members = {pid, A} | {
    f"probe_fill_{i}" for i in range(parley_session.PARLEY_CAP)}
res, out = run_tokens([{"verb": "invite", "target_cid": B}])
check("3h. a full circle refuses out loud",
      B not in main.active_parley_members
      and any("no room" in v["line"] for v in (res[5] or [])), str(res[5]))
verb_law._asleep = _orig_asleep

# ===========================================================================
# 4. repay: a fine and a loan, face to face.
# ===========================================================================
print("\n--- 4. repay ---")
reset_talk((A,))
d_ord = max(1, NOW // 1440)
set_gold(pid, 1000)
set_gold(A, 0)
je._owe(conn, pid, A, 300, "probe_chips_bot", "bot", d_ord)
owed = da.owed_by_player(conn, pid, [A]).get(A) or []
check("4a. the fine owed to her is listed (kind fine, label, owed_d)",
      len(owed) == 1 and owed[0]["kind"] == "fine"
      and owed[0]["debt_key"] == "probe_chips_bot"
      and owed[0]["owed_d"] == 300 and owed[0]["label"], str(owed))
check("4b. ...and not under someone else's name",
      not da.owed_by_player(conn, pid, [B]).get(B))
res, out = run_tokens([{"verb": "repay", "target_cid": A,
                        "debt_key": "probe_chips_bot", "amount": 120}])
edge = rows("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) "
            "WHERE r.case_id = 'probe_chips_bot' RETURN r.pence",
            {"a": pid, "b": A})
check("4c. a part pays: the owed falls by the amount, the coin reaches her",
      edge and edge[0][0] == 180 and gold(pid) == 880 and gold(A) == 120,
      str((edge, gold(pid), gold(A))))
check("4d. ...a done verdict and a deed naming the payment and what remains",
      any(v["verb"] == "repay" and v["outcome"] == "done"
          for v in (res[5] or []))
      and any("remains" in d["text"] for d in out["deeds"]), str(out["deeds"]))
check("4e. ...and the beat is in the record her next turn reads",
      any("pays" in b for b in res[0]), str(res[0]))
res, out = run_tokens([{"verb": "repay", "target_cid": A,
                        "debt_key": "probe_chips_bot", "amount": 999999}])
edge = rows("MATCH (a:Character {id: $a})-[r:OWES_DEBT]->(b:Character {id: $b}) "
            "WHERE r.case_id = 'probe_chips_bot' RETURN r.pence",
            {"a": pid, "b": A})
check("4f. more than owed is cut to the debt: cleared, never below nothing",
      not edge and gold(pid) == 700 and gold(A) == 300
      and any("cleared" in d["text"] for d in out["deeds"]),
      str((edge, gold(pid), gold(A))))
res, out = run_tokens([{"verb": "repay", "target_cid": A,
                        "debt_key": "probe_chips_bot", "amount": 10}])
check("4g. a debt already cleared is refused, nothing moves",
      any(v["outcome"] == "impossible" for v in (res[5] or []))
      and gold(pid) == 700)

je._owe(conn, pid, A, 500, "probe_chips_bot2", "wite", d_ord)
set_gold(pid, 50)
res, out = run_tokens([{"verb": "repay", "target_cid": A,
                        "debt_key": "probe_chips_bot2", "amount": 200}])
check("4h. a purse that cannot cover the sum moves nothing",
      gold(pid) == 50 and any(v["outcome"] == "impossible"
                              for v in (res[5] or [])), str(res[5]))
res, out = run_tokens([{"verb": "repay", "target_cid": B,
                        "debt_key": "probe_chips_bot2", "amount": 20}])
check("4i. the wrong creditor is refused: you owe him no such thing",
      gold(pid) == 50 and any(v["outcome"] == "impossible"
                              for v in (res[5] or [])))
res, out = run_tokens([{"verb": "repay", "target_cid": A,
                        "debt_key": "probe_chips_bot2", "amount": 0}])
check("4j. no sum is refused", any(v["outcome"] == "impossible"
                                   for v in (res[5] or [])))

# the lord's LOAN, paid from the treasury of the seal it was struck on
tid_row = rows("MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
               "RETURN t.id ORDER BY t.id", {"p": pid})
loan_done = False
if tid_row:
    tid = tid_row[0][0]
    try:
        fe = fl._fe()
        fe.ensure_schema(conn)
        state = fe._load_state(conn)
        title = fl._held_title(conn, pid, tid)
        cs = {c["kind"]: c for c in fl.creditors_for(conn, state, title)}
        # A lender whose coin is his OWN purse (set_gold fills it): a fresh
        # world's abbey lends from the county's church purse, which the
        # weekly pass fills and a never-played world has not.
        lender = (cs.get("neighbour") or cs.get("burgess")
                  or cs.get("moneylender") or cs.get("abbey") or {})
        if lender:
            set_gold(lender["cid"], 10_000_000)
            kind = lender["kind"]
            r = fl.take(conn, pid, tid, kind, 200)
            if r.get("ok"):
                loan_done = True
                key = r["loan"]["key"]
                cred = lender["cid"]
                owed = (da.owed_by_player(conn, pid, [cred]).get(cred) or [])
                check("4k. the loan is listed owed to the lender (kind loan)",
                      any(d["debt_key"] == key and d["kind"] == "loan"
                          and d["owed_d"] == 200 for d in owed), str(owed))
                tg0 = purse.balance(conn, (purse.TITLE, tid))
                cg0 = gold(cred)
                lender_body = {"id": cred, "name": "The Lender", "roles": []}
                res, out = run_tokens(
                    [{"verb": "repay", "target_cid": cred, "debt_key": key,
                      "amount": 80}], [lender_body])
                left = fl._edge_amount(conn, pid, cred, key)
                check("4l. a part of the loan: owed falls, the treasury pays "
                      "the creditor",
                      left == 120 and gold(cred) == cg0 + 80
                      and purse.balance(conn, (purse.TITLE, tid)) == tg0 - 80,
                      str((left, gold(cred) - cg0)))
                res, out = run_tokens(
                    [{"verb": "repay", "target_cid": cred, "debt_key": key,
                      "amount": 10 ** 9}], [lender_body])
                check("4m. more than owed clears it, never below nothing",
                      fl._edge_amount(conn, pid, cred, key) is None
                      and gold(cred) == cg0 + 200
                      and any("cleared" in d["text"] for d in out["deeds"]),
                      str((gold(cred) - cg0, out["deeds"])))
            else:
                print("      (loan not struck in this world: "
                      f"{r.get('reason')})")
    except Exception as exc:
        print(f"      (loan fixture failed: {exc})")
if not loan_done:
    check("4k. loan fixture available in this world "
          "(see the note above)", False)

# ===========================================================================
# 5. chip_menu: invitable and debts_to ride the payload.
# ===========================================================================
print("\n--- 5. chip_menu ---")
reset_talk((A,))
verb_law._asleep = lambda *a, **k: False
je._owe(conn, pid, A, 90, "probe_chips_menu", "bot", d_ord)
menu = main.chip_menu_payload(pid)
inv = {m["cid"] for m in menu["invitable"]}
check("5a. invitable lists the room's souls not in the talk",
      {B, C, D} <= inv and A not in inv and pid not in inv, str(inv))
check("5b. ...each as {cid, name}",
      all(set(m) == {"cid", "name"} and m["name"] for m in menu["invitable"]))
check("5c. debts_to lists what he owes the soul in the talk",
      any(d["debt_key"] == "probe_chips_menu" and d["owed_d"] == 90
          for d in menu["debts_to"].get(A, [])), str(menu["debts_to"]))
verb_law._asleep = lambda *a, **k: True
check("5d. a sleeper is not offered as invitable",
      not main.chip_menu_payload(pid)["invitable"])
verb_law._asleep = _orig_asleep
reset_talk((A, B))
check("5e. a member leaves the invitable list",
      B not in {m["cid"] for m in main.chip_menu_payload(pid)["invitable"]})
check("5f. ...and one owed nothing has no debts_to entry",
      B not in main.chip_menu_payload(pid)["debts_to"])

# ===========================================================================
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:", FAILED)
    sys.exit(1)
sys.exit(0)
