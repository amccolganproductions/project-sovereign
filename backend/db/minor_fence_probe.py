"""
Minor-fence probe — romantic contact never reaches a child (the user's
design, 2026-10-04).

Before this fence the only age tests on contact were the seduction ones
(deed_menu.attempt_ctypes_for, parley_turn's SECOND FENCE): a kiss, an embrace
or a bed passed every door whoever the two were. The design:

  ROMANTIC  embrace, kiss, lie_beside, be_intimate, lie_together (and its
            legacy alias lie_with), and hold_hands — EXCEPT that hold_hands
            with a minor party is FRIENDLY (a parent holding a child's hand).
  FRIENDLY  hug, arm, dance, peck, and hold_hands with a minor party.

What this pins, on a world copy with three planted souls — a CHILD (ten), a
soul of UNKNOWN age (no birthday: the character dicts default that to
thirty, which is exactly the number the fence must not trust) — and two
grown souls:

  1. The one classifier (contact_engine.is_romantic) and the one age test
     (romance_barred: a minor OR an unknown age, either side).
  2. The player's offer token at a child (and at an unknown age) is refused
     as a plain `impossible` verdict carrying contact_engine.BARRED_LINE,
     for every romantic verb, the legacy bare shape and `lie_with` included;
     filed into no transcript, no pose, no reach. A friendly verb —
     hug, arm, dance, hold_hands — goes through. Grown souls are untouched,
     romantic hold_hands among them. The lord's own childhood bars everyone.
  3. An NPC's offer, adult at child, child at adult, at the player, at a
     member, at a bystander, at an unknown age: dropped by parley_turn's
     second fence before it is shown, held or asked; the friendly ones pass.
  4. The settle every direction shares is the backstop: a romantic reach
     forced past the token fence still lands nothing (`barred`), and a
     friendly hold_hands with a child is accepted and binds.
  5. The NPC grammar: the deed menu names who romance is barred for, the
     `offer` act splits into a full variant (grown targets) and a friendly
     one (barred targets, hold_hands kept), a child speaker is friendly-only
     everywhere.
  6. consent_mechanical never weighs attraction when a minor (or an unknown
     age) is party, for any verb — regard only, fear as it ever was — and
     never consents to a romantic deed then (the idle engine's voiceless
     proposition asks it direct); hold_hands joins the attraction-weighted
     set for grown pairs.
  7. The parley roster carries `minor: true` for exactly the souls romance is
     barred with (the client's Offer drawer reads it).
  11k-v. The fence extended (2026-10-06): the idle engine's _execute demotes
     the ACTOR'S OWN private_release to brood under ADULT_AGE (16) and
     seek_drink under CHILD_AGE (13), on the true age from the graph, an
     unknown birth date counting as a minor; a grown soul, a 13-year-old's cup
     and a 16-year-old's release pass.
  11w-zc. The idle `flirt` (2026-10-06) is a romantic lane at the SAME door:
     barred (brood, no scene opened, none of her words kept) when EITHER soul
     is under ADULT_AGE or of unknown age - a 15-year-old's flirt at a grown
     soul, a grown soul's flirt at a 15-year-old, at a child, at an unknown age
     and at the lord (his age counts too); two adults', a 16-year-old's and an
     adult's at the lord are not fenced; npc_scene.open_scene refuses the
     `flirt` tone for a minor pair as the backstop; the understudy never names
     it.

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe minor_fence_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
import parley_turn     # noqa: E402
from db import deed_menu, pose_book  # noqa: E402
from db import contact_engine as ce  # noqa: E402
from db import handshake as hs       # noqa: E402
from db import idle_engine as ie     # noqa: E402
from db import drama_engine as de    # noqa: E402
from db import ages                  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn

# ---------------------------------------------------------------------------
# The stage: the player's keep room; two grown souls, a child, an unknown age.
# ---------------------------------------------------------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
from db import noble_travel  # noqa: E402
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


def _years_ago(n):
    return _today.replace(year=_today.year - n, day=min(_today.day, 28))


def _set_dob(cid, dob):
    conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d",
                 {"id": cid, "d": dob})


def _clear_dob(cid):
    conn.execute("MATCH (c:Character {id: $id}) SET c.dob = NULL",
                 {"id": cid})


_pdob = rows("MATCH (c:Character {id: $p}) RETURN c.dob", {"p": pid})[0][0]
PLAYER_DOB = _pdob
if _pdob is None or (_today - _pdob).days < 20 * 365:
    PLAYER_DOB = _years_ago(30)
    _set_dob(pid, PLAYER_DOB)


def _grown(dob):
    try:
        return (_today - dob).days >= 20 * 365
    except Exception:
        return False


_pool = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name, c.dob ORDER BY c.id") if _grown(r[2])]
A, B, M, U = (r[0] for r in _pool[:4])
_set_dob(M, _years_ago(10))      # a child
_clear_dob(U)                    # no birthday at all: unknown
for _cid in (A, B, M, U):
    move_engine._write_both(_cid, ROOM)
for _cid in (A, B, M, U, pid):
    pose_book.release(conn, _cid)

player, npcs = main.fetch_characters(conn)
by_id = {n["id"]: n for n in npcs}


def _npc(cid):
    return by_id.get(cid) or {"id": cid, "name": "Soul " + cid[:4],
                              "roles": [], "role_desc": "someone"}


npcA, npcB, npcM, npcU = _npc(A), _npc(B), _npc(M), _npc(U)
NPCS = [npcA, npcB, npcM, npcU]
# bf1107 B-LOOP-3: the romantic lanes now also honour the actor's orientation (idle_engine
# ._romance_refusal). These are AGE-fence controls on random world souls, so no orientation may
# decide them: every soul of this world copy is bisexual here (orientation has romance_loop_probe).
conn.execute("MATCH (c:Character) SET c.sexuality = 'Bisexual'")
NPC_DICT = {n["id"]: n for n in NPCS}
ALL = [player] + NPCS
NOW = de.now_abs(conn)

# ===========================================================================
# 1. The classifier and the one age test.
# ===========================================================================
ROMANTIC = ("embrace", "kiss", "lie_beside", "be_intimate", "lie_together",
            "lie_with")
FRIENDLY = ("hug", "arm", "dance", "peck")
check("1a. every romantic verb is romantic, with or without a minor party",
      all(ce.is_romantic(v) and ce.is_romantic(v, True) for v in ROMANTIC))
check("1b. every friendly verb is friendly either way",
      not any(ce.is_romantic(v) or ce.is_romantic(v, True) for v in FRIENDLY))
check("1c. hold_hands: romantic between grown souls, friendly with a minor",
      ce.is_romantic("hold_hands") and ce.is_romantic("hold_hands", False)
      and not ce.is_romantic("hold_hands", True))
check("1d. the legacy alias lie_with is the child deed",
      ce.canonical_what("lie_with") == "lie_together"
      and "lie_with" in ce.ROMANTIC_WHATS)
check("1d2. bf1107b P2: the model-facing name intercourse is the child deed", ce.canonical_what("Intercourse") == "lie_together")
_ag = ce.ages_of(conn, [pid, A, M, U, "ch_nobody"])
check("1e. ages_of: the true ages from the graph; unknown is None",
      ages.ADULT_AGE <= _ag[pid] and _ag[A] >= 16 and _ag[M] == 10
      and _ag[U] is None and _ag["ch_nobody"] is None)
check("1f. romance_barred: grown pair open; child, unknown age, either side",
      not ce.romance_barred(conn, A, B) and not ce.romance_barred(conn, pid, A)
      and ce.romance_barred(conn, A, M) and ce.romance_barred(conn, M, A)
      and ce.romance_barred(conn, A, U) and ce.romance_barred(conn, U, A)
      and ce.romance_barred(conn, A, "ch_nobody"))
check("1g. romance_refused: romantic + barred only; hold_hands never",
      ce.romance_refused(conn, "kiss", A, M)
      and ce.romance_refused(conn, "lie_with", A, M)
      and not ce.romance_refused(conn, "kiss", A, B)
      and not ce.romance_refused(conn, "hold_hands", A, M)
      and not ce.romance_refused(conn, "hold_hands", A, B)
      and not ce.romance_refused(conn, "hug", A, M))
check("1h. romance_barred_with: the lord a child bars everyone",
      ce.romance_barred_with(conn, pid, [A, B, M, U]) == {M, U}
      and ce.romance_barred_with(conn, M, [A, B]) == {A, B})

# ===========================================================================
# 2. The player's offer token.
# ===========================================================================
def reset_talk(members=(A,)):
    ie.clear_held_poses()
    for _c in (A, B, M, U):
        ie._notes.pop(_c, None)
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, *members}
    main.turns_since_last_speech = {c: 0 for c in members}
    main.pending_join_requests = set()
    main.session_history = [(player["name"], "Come here.")]
    main.witnessed_history = {}
    main.bed_rolled_with.clear()
    main.parley_pending_offers.clear()
    main._pending_reach["offer"] = None


def tokens(toks):
    out = {}
    res = main._execute_player_tokens(
        conn, player, NPCS, toks, NOW, out=out)
    return res, out


def barred_verdict(res, out, verb=None):
    beats, _em, _act, reach, _pc, verdicts, _l = res
    return (reach is None
            and any(v.get("outcome") == "impossible"
                    and v.get("line") == ce.BARRED_LINE
                    and (verb is None or v.get("verb") == verb)
                    for v in verdicts)
            and not any(ce.BARRED_LINE in (b or "") for b in beats)
            and not out.get("deeds"))


for victim, label in ((M, "a child"), (U, "an unknown age")):
    for v in ROMANTIC:
        reset_talk(members=(A, M, U))
        res, out = tokens([{"verb": "offer", "what": v,
                            "target_cid": victim}])
        check(f"2. offer {v} at {label}: refused, plain verdict, no reach, "
              f"no beat, no deed",
              barred_verdict(res, out)
              and ie.pose_of(victim) is None and ie.pose_of(pid) is None)
    reset_talk(members=(A, M, U))
    res, out = tokens([{"verb": "kiss", "target_cid": victim}])
    check(f"2. the legacy bare `kiss` at {label}: refused too",
          barred_verdict(res, out, "kiss"))

for v in FRIENDLY[:3] + ("hold_hands",):
    reset_talk(members=(A, M))
    res, out = tokens([{"verb": "offer", "what": v, "target_cid": M}])
    _reach, _verdicts = res[3], res[5]
    check(f"2. offer {v} at a child goes through (a pending reach)",
          _reach is not None and _reach.get("verb") == v
          and any(x.get("outcome") == "pending" for x in _verdicts)
          and not any(x.get("line") == ce.BARRED_LINE for x in _verdicts))

for v in ("kiss", "embrace", "be_intimate", "hold_hands", "hug"):
    reset_talk(members=(A, B))
    res, out = tokens([{"verb": "offer", "what": v, "target_cid": B}])
    check(f"2. offer {v} at a grown soul is untouched (a pending reach)",
          res[3] is not None and res[3].get("verb") == v)

# The lord himself a child: everyone is barred to him.
_set_dob(pid, _years_ago(12))
reset_talk(members=(A,))
res, out = tokens([{"verb": "offer", "what": "kiss", "target_cid": A}])
check("2. the lord himself a child: his kiss at a grown soul is refused",
      barred_verdict(res, out))
reset_talk(members=(A,))
res, out = tokens([{"verb": "offer", "what": "hold_hands", "target_cid": A}])
check("2. ...and his hand held (friendly) goes through",
      res[3] is not None and res[3].get("verb") == "hold_hands")
_set_dob(pid, PLAYER_DOB)

# ===========================================================================
# 3. The NPC's offer (parley_turn's second fence) and 4. the settle backstop.
# ===========================================================================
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


def structured(acts=(), speech="Aye.", beat="", reply=None):
    t = {"thought": "t"}
    if reply is not None:
        t["reply_to_offer"] = reply
    t.update({"acts": list(acts), "speech": speech, "beat": beat,
              "feelings": [], "mood": None, "voice": "normal",
              "leave_room": False, "order": None, "resolve": None,
              "order_response": None, "note_to_self": None,
              "stated_facts": {}, "change_clothing": None})
    return t


_cm_calls = []
_orig_cm = ce.consent_mechanical


def _spy_cm(*a, **kw):
    _cm_calls.append(a)
    return _orig_cm(*a, **kw)


ce.consent_mechanical = _spy_cm


def turn(fake, winner, reach=None):
    return parley_turn.resolve_turn(
        main, conn, fake, player, NPCS, NPC_DICT, ALL, winner,
        {"bid": 10, "interrupt": False, "motive": "x"},
        actor=player, source_text="Come here.", trade_side_effects=False,
        full_brackets=True, sniff_acts=True, tag="probe", reach=reach)


def reach_of(verb, target):
    return {"verb": verb, "target_cid": target["id"],
            "target_name": target["name"], "actor_cid": pid,
            "actor_name": player["name"]}


def declined_barred(t, who):
    return any(d.get("who") == who and d.get("style") == "declined"
               and ce.BARRED_LINE.strip("*") in (d.get("text") or "")
               for d in (t or {}).get("deeds") or [])


def offer(verb, target_cid):
    return structured(acts=[{"verb": "offer", "target": target_cid,
                             "what": verb}])


# 3a. Grown NPC at a child member: dropped, nothing held.
reset_talk(members=(A, M))
t = turn(_Fake(offer("kiss", M)), npcA)
check("3a. an adult's kiss at a child member is dropped, not held",
      not main.parley_pending_offers.get(M) and ie.pose_of(M) is None
      and declined_barred(t, A))
# 3b. A child's kiss at the player: never becomes his chip.
reset_talk(members=(M,))
t = turn(_Fake(offer("kiss", pid)), npcM)
check("3b. a child's kiss at the player never becomes his chip",
      t.get("contact_offer") is None and declined_barred(t, M))
# 3c. A child's hold_hands at the player: friendly, offered.
reset_talk(members=(M,))
t = turn(_Fake(offer("hold_hands", pid)), npcM)
check("3c. a child's hold_hands at the player is offered (friendly)",
      (t.get("contact_offer") or {}).get("verb") == "hold_hands"
      and (t.get("contact_offer") or {}).get("from_cid") == M)
# 3d. Adult at an unknown-age member: dropped.
reset_talk(members=(A, U))
t = turn(_Fake(offer("embrace", U)), npcA)
check("3d. an adult's embrace at an unknown age is dropped",
      not main.parley_pending_offers.get(U) and declined_barred(t, A))
# 3e. Adult at an adult member: held for her own turn, as ever.
reset_talk(members=(A, B))
t = turn(_Fake(offer("kiss", B)), npcA)
check("3e. control: an adult's kiss at a grown member is held",
      (main.parley_pending_offers.get(B) or {}).get("verb") == "kiss"
      and not declined_barred(t, A))
# 3f. At a bystander child outside the talk: no mechanical ask, no deed.
reset_talk(members=(A,))
_cm_calls.clear()
t = turn(_Fake(offer("kiss", M)), npcA)
check("3f. a kiss at a bystander child: nobody asked, nothing lands",
      not _cm_calls and ie.pose_of(M) is None and ie.pose_of(A) is None
      and declined_barred(t, A))
# 3g. hold_hands at a bystander child: friendly, so it passes the fence; since
# 2026-11-08 the child is drawn into the talk and the offer held for her own
# turn (consent is the soul's answer, never the mechanical mind's).
reset_talk(members=(A,))
_cm_calls.clear()
turn(_Fake(offer("hold_hands", M)), npcA)
check("3g. a hold_hands at a bystander child is held for her answer (friendly)",
      not _cm_calls
      and (main.parley_pending_offers.get(M) or {}).get("verb") == "hold_hands")
ie.clear_held_poses()

# 4. The settle backstop: a romantic reach forced past the token fence.
for v in ("kiss", "embrace", "lie_beside", "be_intimate"):
    reset_talk(members=(M,))
    t = turn(_Fake(structured(reply="accept")), npcM,
             reach=reach_of(v, npcM))
    check(f"4. a forced {v} reach at a child lands nothing "
          f"(verdict impossible, the plain line)",
          ie.pose_of(M) is None and ie.pose_of(pid) is None
          and (t.get("reach_verdict") or {}).get("outcome") == "impossible"
          and (t.get("reach_verdict") or {}).get("line") == ce.BARRED_LINE)
st = hs.settle(conn, "kiss", npcA, npcM, True, NOW,
               locations=main.character_locations, player_id=pid)
check("4. hs.settle: a romantic deed adult->child is barred",
      st.get("barred") is True and st.get("done") is False
      and st.get("line") == ce.BARRED_LINE and ie.pose_of(M) is None)
st = hs.settle(conn, "lie_with", npcM, npcA, True, NOW,
               locations=main.character_locations, player_id=pid)
check("4. hs.settle: child->adult, and the legacy alias",
      st.get("barred") is True and st.get("verb") == "lie_together")
st = hs.settle(conn, "embrace", npcA, npcU, True, NOW,
               locations=main.character_locations, player_id=pid)
check("4. hs.settle: an unknown age is barred",
      st.get("barred") is True and st.get("done") is False)
reset_talk(members=(M,))
t = turn(_Fake(structured(reply="accept")), npcM,
         reach=reach_of("hold_hands", npcM))
check("4. a hold_hands with a child, accepted: friendly, it binds",
      (ie.pose_of(M) or {}).get("verb") == "hold_hands"
      and (t.get("reach_verdict") or {}).get("outcome") == "accepted")
ie.clear_held_poses()
st = hs.settle(conn, "hug", npcA, npcM, True, NOW,
               locations=main.character_locations, player_id=pid)
check("4. a hug with a child is friendly: done, not barred",
      st.get("done") is True and not st.get("barred"))
ie.clear_held_poses()
st = hs.settle(conn, "kiss", npcA, npcB, True, NOW,
               locations=main.character_locations, player_id=pid)
check("4. control: a kiss between grown souls binds",
      st.get("done") is True and not st.get("barred")
      and (ie.pose_of(A) or {}).get("verb") == "kiss")
ie.clear_held_poses()

# ===========================================================================
# 5. The NPC grammar.
# ===========================================================================
def offer_table(menu):
    """{target real id: [what, ...]} over every `offer` variant."""
    out = {}
    for var in deed_menu.act_variants(menu):
        props = var.get("properties") or {}
        if (props.get("verb") or {}).get("const") != "offer":
            continue
        whats = list((props.get("what") or {}).get("enum") or [])
        for al in (props.get("target") or {}).get("enum") or []:
            out[(menu.get("alias") or {}).get(al, al)] = whats
    return out


reset_talk(members=(A, B, M, U))
menu_a = deed_menu.build_deed_menu(conn, npcA, ALL, None,
                                   locations=main.character_locations)
check("5a. the menu names who romance is barred for: the child and the "
      "unknown age, not the grown",
      set(menu_a.get("romance_barred") or ()) == {M, U})
tab = offer_table(menu_a)
check("5b. a grown target keeps the full set (kiss, embrace, lie_beside, "
      "be_intimate)",
      all(w in tab.get(B, ()) for w in ("kiss", "embrace", "lie_beside",
                                        "be_intimate", "hold_hands", "hug")))
for victim, label in ((M, "a child"), (U, "an unknown age")):
    ws = tab.get(victim, [])
    check(f"5c. {label}: no romantic verb in the enum",
          ws and not any(ce.is_romantic(w, True) for w in ws)
          and not set(ws) & {"kiss", "embrace", "lie_beside", "be_intimate",
                             "lie_together"})
    check(f"5d. {label}: hug, arm, dance and hold_hands stay",
          {"hug", "arm", "dance", "hold_hands"} <= set(ws))
check("5e. peck is no offer verb (the touch lane) and stays friendly",
      "peck" not in deed_menu.OFFER_WHATS
      and not ce.is_romantic("peck", True) and not ce.is_romantic("peck"))
try:
    json.dumps(deed_menu.turn_schema(menu_a))
    check("5f. the turn schema still builds", True)
except Exception as exc:
    print("   turn_schema raised:", exc)
    check("5f. the turn schema still builds", False)
check("5g. offer_whats(barred=True) drops the romantic verbs only",
      set(deed_menu.offer_whats({"lie_together_open": True}, barred=True))
      == {"hug", "dance", "arm", "hold_hands"})
check("5h. ...and the unbarred set is as it was (the child deed gated)",
      "kiss" in deed_menu.offer_whats({"lie_together_open": False})
      and "intercourse" not in deed_menu.offer_whats(
          {"lie_together_open": False})
      and "intercourse" in deed_menu.offer_whats(
          {"lie_together_open": True}))
menu_m = deed_menu.build_deed_menu(conn, npcM, ALL, None,
                                   locations=main.character_locations)
tab_m = offer_table(menu_m)
check("5i. a child speaker is friendly-only toward everyone, the lord too",
      tab_m and all(not any(ce.is_romantic(w, True) for w in ws)
                    for ws in tab_m.values())
      and pid in tab_m and "hold_hands" in tab_m[pid]
      and {pid, A, B} <= set(menu_m.get("romance_barred") or ()))



def touch_table(menu):
    """{target real id: [do, ...]} over every `touch` variant, and whether
    every variant REQUIRES its `do`."""
    out, required = {}, True
    for var in deed_menu.act_variants(menu):
        props = var.get("properties") or {}
        if (props.get("verb") or {}).get("const") != "touch":
            continue
        required = required and "do" in (var.get("required") or ())
        dos = list((props.get("do") or {}).get("enum") or [])
        for al in (props.get("target") or {}).get("enum") or []:
            out[(menu.get("alias") or {}).get(al, al)] = dos
    return out, required


ttab, treq = touch_table(menu_a)
check("5j. the tender hand's `how`: a grown target (and the lord) keeps all "
      "three hands, in the enum's own order (stroke is folded into caress "
      "and no longer offered)",
      ttab.get(B) == ["touch", "peck", "caress"]
      and ttab.get(pid) == ["touch", "peck", "caress"])
for victim, label in ((M, "a child"), (U, "an unknown age")):
    check(f"5k. {label}: the touch variant carries touch and peck only - "
          f"no caress",
          ttab.get(victim) == ["touch", "peck"])
check("5l. `do` is REQUIRED in every touch variant (like strike's)", treq
      and ttab)
ttab_m, _treq_m = touch_table(menu_m)
check("5m. a child speaker: touch and peck toward everyone, the lord too",
      ttab_m and all(ds == ["touch", "peck"] for ds in ttab_m.values())
      and pid in ttab_m)
check("5n. the touch act is still one verb the schema knows",
      any((v.get("properties") or {}).get("verb", {}).get("const") == "touch"
          for v in deed_menu.act_variants(menu_a)))

# ===========================================================================
# 6. consent_mechanical: attraction never weighed with a minor party.
# ===========================================================================
_felt = []
_seen = []
_orig_fb = de.feel_between
_orig_rs = ie._rel_score
_orig_sa = ie.summons_answer
de.feel_between = lambda c, x, y: _felt.append((x, y)) or {"attraction": 80}
ie._rel_score = lambda c, t, a, table: {"OPINION_OF": 10, "TRUST_OF": 5,
                                         "FEAR_OF": 30}[table]
ie.summons_answer = lambda rel, tid, salt: _seen.append(dict(rel)) or True
try:
    def weigh(verb, target, actor):
        _felt.clear()
        _seen.clear()
        ce.consent_mechanical(conn, target, actor, verb, NOW)
        return bool(_felt), (_seen[0] if _seen else {})

    felt, rel = weigh("kiss", B, A)
    check("6a. grown pair, kiss: attraction weighed (opinion +40), fear "
          "capped",
          felt and rel["opinion"] == 50 and rel["fear"] == 0)
    felt, rel = weigh("hold_hands", B, A)
    check("6b. grown pair, hold_hands joins the weighed set",
          felt and rel["opinion"] == 50 and rel["fear"] == 0)
    felt, rel = weigh("hug", B, A)
    check("6c. grown pair, hug: never weighed (friendly)",
          not felt and rel["opinion"] == 10 and rel["fear"] == 30)
    for verb in ("kiss", "embrace", "lie_beside", "lie_together",
                 "be_intimate"):
        _seen.clear()
        _ans = ce.consent_mechanical(conn, M, A, verb, NOW)
        check(f"6d. child target, romantic {verb}: attraction NOT weighed "
              f"and the understudy never consents (summons never asked)",
              _ans is False and not _felt and not _seen)
    felt, rel = weigh("dance", M, A)
    check("6d. child target, dance (friendly): attraction NOT weighed "
          "(regard only, fear as today)",
          not felt and rel["opinion"] == 10 and rel["fear"] == 0)
    check("6e. child actor, kiss: never consents, attraction NOT weighed",
          ce.consent_mechanical(conn, A, M, "kiss", NOW) is False
          and not _felt)
    check("6f. unknown age, kiss: never consents, attraction NOT weighed",
          ce.consent_mechanical(conn, U, A, "kiss", NOW) is False
          and not _felt)
    check("6f. ...and the idle engine's lie_beside ask is refused the same",
          ce.consent_mechanical(conn, M, A, "lie_beside", NOW) is False)
    felt, rel = weigh("hold_hands", M, A)
    check("6g. child, hold_hands: friendly — regard only, fear weighs as "
          "for a hug",
          not felt and rel["opinion"] == 10 and rel["fear"] == 30)
    felt, rel = weigh("hug", M, A)
    check("6h. child, hug: regard only, fear as ever",
          not felt and rel["opinion"] == 10 and rel["fear"] == 30)
finally:
    de.feel_between = _orig_fb
    ie._rel_score = _orig_rs
    ie.summons_answer = _orig_sa
ce.consent_mechanical = _orig_cm

# ===========================================================================
# 7. The roster's `minor` flag.
# ===========================================================================
reset_talk(members=(A, B, M, U))
_roster = {r["cid"]: r for r in main.parley_roster_payload(pid)}
check("7a. the roster flags the child and the unknown age `minor`",
      _roster[M].get("minor") is True and _roster[U].get("minor") is True)
check("7b. ...and no grown soul (the key rides only when true)",
      "minor" not in _roster[A] and "minor" not in _roster[B])
_set_dob(pid, _years_ago(12))
_roster2 = {r["cid"]: r for r in main.parley_roster_payload(pid)}
check("7c. the lord himself a child: every member is flagged",
      all(r.get("minor") is True for r in _roster2.values()))
_set_dob(pid, PLAYER_DOB)

# ===========================================================================
# 8. The unilateral touches (2026-10-04): stroke and caress are ROMANTIC,
#    touch and peck are FRIENDLY — the player's token, the NPC's bracket.
# ===========================================================================
ROMANTIC_TOUCH = ("stroke", "caress")
FRIENDLY_TOUCH = ("touch", "peck")
# STROKE IS FOLDED INTO CARESS (2026-10-07): a `stroke` chip, bracket or `do`
# is still ACCEPTED, and lands (or is refused) as the caress it is read as.
FOLD = {"stroke": "caress"}
check("8a. stroke and caress are romantic, with or without a minor party; "
      "touch and peck are friendly either way",
      all(ce.is_romantic(v) and ce.is_romantic(v, True)
          for v in ROMANTIC_TOUCH)
      and not any(ce.is_romantic(v) or ce.is_romantic(v, True)
                  for v in FRIENDLY_TOUCH))
check("8b. every tender touch verb is classified exactly one way",
      ce.ROMANTIC_TOUCHES | ce.FRIENDLY_TOUCHES == ce.TENDER_TOUCH_VERBS
      and not (ce.ROMANTIC_TOUCHES & ce.FRIENDLY_TOUCHES)
      and set(ROMANTIC_TOUCH) == set(ce.ROMANTIC_TOUCHES))
check("8c. romance_refused: stroke/caress barred with a child or an unknown "
      "age, touch/peck never, grown pairs open",
      all(ce.romance_refused(conn, v, A, M)
          and ce.romance_refused(conn, v, M, A)
          and ce.romance_refused(conn, v, A, U)
          and not ce.romance_refused(conn, v, A, B) for v in ROMANTIC_TOUCH)
      and not any(ce.romance_refused(conn, v, A, M)
                  or ce.romance_refused(conn, v, M, A)
                  or ce.romance_refused(conn, v, A, U)
                  for v in FRIENDLY_TOUCH))


def done_verdict(res, verb):
    return any(v.get("verb") == verb and v.get("outcome") == "done"
               for v in res[5])


for victim, label in ((M, "a child"), (U, "an unknown age")):
    for v in ROMANTIC_TOUCH:
        reset_talk(members=(A, M, U))
        res, out = tokens([{"verb": v, "target_cid": victim}])
        check(f"8d. the lord's {v} at {label}: refused (a stroke as the "
              f"caress it folds into), plain verdict, no beat, no deed",
              barred_verdict(res, out, FOLD.get(v, v))
              and not done_verdict(res, FOLD.get(v, v)))
for v in FRIENDLY_TOUCH:
    reset_talk(members=(A, M))
    res, out = tokens([{"verb": v, "target_cid": M}])
    check(f"8e. the lord's {v} at a child goes through (done, narrated)",
          done_verdict(res, v)
          and not any(x.get("line") == ce.BARRED_LINE for x in res[5])
          and any(("lightly on the cheek" if v == "peck" else "touches")
                  in (b or "") for b in res[0]))
for v in ROMANTIC_TOUCH:
    reset_talk(members=(A, B))
    res, out = tokens([{"verb": v, "target_cid": B}])
    check(f"8f. control: the lord's {v} at a grown soul is untouched (a "
          f"stroke lands as the caress it folds into)",
          done_verdict(res, FOLD.get(v, v))
          and any("caresses" in (b or "") for b in res[0])
          and not any("strokes" in (b or "") for b in res[0]))
_set_dob(pid, _years_ago(12))
reset_talk(members=(A,))
res, out = tokens([{"verb": "caress", "target_cid": A}])
check("8g. the lord himself a child: his caress at a grown soul is refused",
      barred_verdict(res, out, "caress"))
reset_talk(members=(A,))
res, out = tokens([{"verb": "touch", "target_cid": A}])
check("8g. ...and his touch (friendly) goes through",
      done_verdict(res, "touch"))
_set_dob(pid, PLAYER_DOB)


def bracket(text):
    """A json_object-fallback turn: no `acts`, the deed a bracket in the
    speech — the lane an NPC's stroke or caress can only come through."""
    return {"thought": "t", "action": "", "speech": text,
            "stated_facts": {}, "feelings": []}


def contact_of(t):
    return (t or {}).get("contact")


for v in ROMANTIC_TOUCH:
    _word = "caresses"   # a stroke is folded into the caress (2026-10-07)
    reset_talk(members=(A, M, U))
    t = turn(_Fake(bracket(f"Aye. [{v} {npcM['name']}]")), npcA)
    check(f"9a. an adult's bracketed {v} at a child member lands nothing: "
          f"no contact, no narration, a declined deed",
          contact_of(t) is None and declined_barred(t, A)
          and not any(_word in (d.get("text") or "")
                      for d in t.get("deeds") or []))
    reset_talk(members=(A, M, U))
    t = turn(_Fake(bracket(f"Aye. [{v} {npcU['name']}]")), npcA)
    check(f"9b. ...and at an unknown age",
          contact_of(t) is None and declined_barred(t, A))
    reset_talk(members=(M,))
    t = turn(_Fake(bracket(f"Aye. [{v} {player['name']}]")), npcM)
    check(f"9c. a child's bracketed {v} at the lord lands nothing",
          contact_of(t) is None and declined_barred(t, M))
    reset_talk(members=(A, B))
    t = turn(_Fake(bracket(f"Aye. [{v} {npcB['name']}]")), npcA)
    check(f"9d. control: an adult's bracketed {v} at a grown member lands",
          (contact_of(t) or {}).get("verb") == FOLD.get(v, v)
          and (contact_of(t) or {}).get("target_cid") == B
          and not declined_barred(t, A))
reset_talk(members=(A, M))
t = turn(_Fake(bracket(f"Aye. [touch {npcM['name']}]")), npcA)
check("9e. a bracketed touch at a child lands (friendly)",
      (contact_of(t) or {}).get("verb") == "touch"
      and (contact_of(t) or {}).get("target_cid") == M
      and not declined_barred(t, A))

# ===========================================================================
# 10. dialogue_actions.execute_structured: the `offer` branch refuses on its
#     own (a second line of defence under the grammar).
# ===========================================================================
import dialogue_actions as dax  # noqa: E402

reset_talk(members=(A, B, M, U))
_menu_a = deed_menu.build_deed_menu(conn, npcA, ALL, None,
                                    locations=main.character_locations)
_menu_m = deed_menu.build_deed_menu(conn, npcM, ALL, None,
                                    locations=main.character_locations)


def run_offer(menu, speaker, what, target):
    res = dax.execute_structured(
        conn, speaker, {"acts": [{"verb": "offer", "target": target,
                                  "what": what}]}, menu)
    return [r for r in res if r.get("kind") == "handshake"]


for victim, label in ((M, "a child"), (U, "an unknown age")):
    for v in ("kiss", "embrace", "lie_beside", "be_intimate", "lie_with"):
        got = run_offer(_menu_a, npcA, v, victim)
        check(f"10a. offer {v} at {label}: refused with the plain line, "
              f"not ok",
              len(got) == 1 and got[0].get("ok") is False
              and got[0].get("note") == "barred"
              and got[0].get("line") == ce.BARRED_LINE)
got = run_offer(_menu_m, npcM, "kiss", A)
check("10b. a child's kiss at an adult: refused too",
      len(got) == 1 and got[0].get("ok") is False
      and got[0].get("note") == "barred")
for v in ("hug", "hold_hands", "dance", "arm"):
    got = run_offer(_menu_a, npcA, v, M)
    check(f"10c. offer {v} at a child passes (friendly, ok)",
          len(got) == 1 and got[0].get("ok") is True)
for v in ("kiss", "embrace", "hold_hands"):
    got = run_offer(_menu_a, npcA, v, B)
    check(f"10d. control: offer {v} at a grown soul passes (ok)",
          len(got) == 1 and got[0].get("ok") is True)
# ...and parley_turn shows the refusal as a declined deed, asks no one.
reset_talk(members=(A, M))
_cm_calls.clear()
t = turn(_Fake(offer("lie_together", M)), npcA)
check("10e. parley_turn: a barred offer reaches the player as a declined "
      "deed, holds nothing, asks no one",
      declined_barred(t, A) and not main.parley_pending_offers.get(M)
      and ie.pose_of(M) is None)



# ...and the `touch` branch's own second line (the tender hand's `do`).
def run_touch(menu, speaker, target, do=...):
    act = {"verb": "touch", "target": target}
    if do is not ...:
        act["do"] = do
    res = dax.execute_structured(conn, speaker, {"acts": [act]}, menu)
    return [r for r in res if r.get("kind") == "contact"]


for v in ("touch", "peck", "stroke", "caress"):
    got = run_touch(_menu_a, npcA, B, v)
    check(f"10f. control: a grown target's `do` = {v} is the contact verb "
          f"(stroke is read as caress)",
          len(got) == 1 and got[0].get("verb") == FOLD.get(v, v)
          and got[0].get("ok") is True and not got[0].get("violent"))
for bad in (None, "", "pat", "punch"):
    got = run_touch(_menu_a, npcA, B, bad)
    check(f"10g. a missing or unknown `do` ({bad!r}) reads as a plain touch",
          len(got) == 1 and got[0].get("verb") == "touch")
got = run_touch(_menu_a, npcA, B)
check("10g. ...and so does no `do` key at all (the json_object fallback)",
      len(got) == 1 and got[0].get("verb") == "touch")
for victim, label in ((M, "a child"), (U, "an unknown age")):
    for v in ("stroke", "caress"):
        got = run_touch(_menu_a, npcA, victim, v)
        check(f"10h. {v} at {label}: falls back to a plain touch (ok, not "
              f"dropped, never romantic)",
              len(got) == 1 and got[0].get("verb") == "touch"
              and got[0].get("ok") is True)
    for v in ("touch", "peck"):
        got = run_touch(_menu_a, npcA, victim, v)
        check(f"10i. {v} at {label} stays {v} (friendly)",
              len(got) == 1 and got[0].get("verb") == v)
for v in ("stroke", "caress"):
    got = run_touch(_menu_m, npcM, A, v)
    check(f"10j. a child's {v} at an adult falls back to a touch too",
          len(got) == 1 and got[0].get("verb") == "touch")

# ===========================================================================
# 11. The idle engine: a child (or an unknown age) is never the quarry of a
#     romantic lane, and a child is never the one who hunts. IDLE_ADULT_
#     LICENCE gates only what the actor's PROMPT may say; the pool was never
#     age-filtered. Fenced at _execute (the one door every lane enters) and at
#     the ctx's `flames`; backstopped in npc_scene.open_scene.
# ===========================================================================
from db import npc_scene          # noqa: E402
from db import romance_engine as re_  # noqa: E402

main.active_parley_members = set()
main.ai_client = None            # no voice: the voiceless understudy path
ie.clear_held_poses()
LOCS = dict(main.character_locations)
for _c in (A, B, M, U):
    LOCS[_c] = ROOM
LOCS[pid] = ROOM + "_elsewhere"
_today_d = de.date_of_abs(NOW)


def _mk(npc):
    return {"cid": npc["id"], "name": npc["name"]}


def _count(kind):
    return rows("MATCH (e:EventNode) WHERE e.type = $t RETURN count(*)",
                {"t": kind})[0][0]


def _intimacy_mark(cid):
    return rows("MATCH (c:Character {id: $id}) RETURN c.last_intimacy_min",
                {"id": cid})[0][0]


def _lovers(x, y):
    return rows("MATCH (a:Character {id: $a})-[r:IS_LOVER]-(b:Character "
                "{id: $b}) RETURN count(*)", {"a": x, "b": y})[0][0]


def _brood_memories(cid):
    """The memories the idle engine's own brood wrote (`mem_will_<cid>_...`)."""
    return [r[0] or "" for r in rows(
        "MATCH (:Character {id: $id})-[:HAS_MEMORY]->(m:MemoryNode) "
        "WHERE m.id STARTS WITH $pre RETURN m.subjective_summary",
        {"id": cid, "pre": f"mem_will_{cid}_"})]


def idle_ctx(npc, flame=None):
    return {"cid": npc["id"], "name": npc["name"], "room": ROOM,
            "co_present": [], "arc": None, "grudge": None, "flame": flame,
            "player_grudge": False}


def idle_decision(intent, quarry, locs_for=None):
    return {"intent": intent,
            "target": ({"cid": quarry["id"], "name": quarry["name"]}
                       if quarry else None),
            "doing": f"{npcA['name']} goes after {quarry['name'] if quarry else 'nobody'}.",
            "reasoning": "a want of the body", "opening": "Come here.",
            "note_to_self": "Ask for the bed.", "again_min": 60}


def fenced_run(actor, intent, quarry, flame=None, locs=None):
    ie._notes.pop(actor["id"], None)
    ie._notes.pop(quarry["id"] if quarry else "none", None)
    dec = idle_decision(intent, quarry)
    res = ie._execute(conn, fort_id, idle_ctx(actor, flame), dec,
                      locs or LOCS, pid, [])
    return res, dec


_mark0 = {c: _intimacy_mark(c) for c in (A, B, M, U)}
_rom0, _thr0 = _count("romance_arc"), _count("drama_thread")
for victim, vnpc, label in ((M, npcM, "a child"), (U, npcU, "an unknown age")):
    res, dec = fenced_run(npcA, "seek_intimacy", vnpc)
    check(f"11a. an adult's seek_intimacy at {label} in the room: brood, "
          f"no scene, no hunt, nothing consummated",
          res == "brood" and npc_scene.live() is None
          and not (ie._notes.get(A) or {}).get("search")
          and _lovers(A, victim) == 0
          and _intimacy_mark(A) == _mark0[A]
          and _intimacy_mark(victim) == _mark0[victim])
    check(f"11b. ...and the brood keeps NO word about the quarry (no target, "
          f"no stated doing, reasoning, plan note or opening)",
          dec.get("target") is None and vnpc["name"] not in (dec.get("doing") or "")
          and not dec.get("reasoning") and not dec.get("note_to_self")
          and not dec.get("opening")
          and not any(vnpc["name"] in m or "beside me" in m
                      for m in _brood_memories(A)))
    _away = dict(LOCS)
    _away[victim] = ROOM + "_afar"
    res, dec = fenced_run(npcA, "seek_intimacy", vnpc, locs=_away)
    check(f"11c. ...a quarry ELSEWHERE is never hunted either",
          res == "brood" and not (ie._notes.get(A) or {}).get("search")
          and npc_scene.live() is None)
res, dec = fenced_run(npcM, "seek_intimacy", npcB)
check("11d. a CHILD's seek_intimacy at a grown soul: brood too",
      res == "brood" and npc_scene.live() is None
      and not (ie._notes.get(M) or {}).get("search")
      and _lovers(M, B) == 0)
for victim, vnpc, label in ((M, npcM, "a child"), (U, npcU, "an unknown age")):
    res, dec = fenced_run(npcA, "begin_courtship", vnpc)
    check(f"11e. an adult's begin_courtship at {label}: brood, no arc, no "
          f"thread",
          res == "brood" and dec.get("target") is None
          and "sits with their own thoughts" in (dec.get("doing") or "")
          and _count("romance_arc") == _rom0
          and _count("drama_thread") == _thr0)
    res, dec = fenced_run(npcA, "begin_courtship", None,
                          flame={"cid": victim, "name": vnpc["name"]})
    check(f"11f. ...the courtship the ctx's `flame` points at is the same",
          res == "brood" and "sits with their own thoughts" in (dec.get("doing") or "")
          and _count("romance_arc") == _rom0
          and _count("drama_thread") == _thr0)
res, dec = fenced_run(npcA, "seek_intimacy", npcB)
check("11g. control: an adult's seek_intimacy at a grown soul in the room is "
      "NOT fenced (the voiceless consent door answers, yes or no)",
      res in ("seek_intimacy:1h", "seek_intimacy:refused")
      and "sits with their own thoughts" not in (dec.get("doing") or ""))
if npc_scene.live():
    npc_scene.close("probe done")
ie._notes.pop(A, None)
ie._notes.pop(B, None)

# ---------------------------------------------------------------------------
# 11k-t. THE FENCE, EXTENDED (2026-10-06, plan bug 8): the same door, keyed on
# the ACTOR'S OWN true age from the graph. private_release under ADULT_AGE
# (16) broods; seek_drink under CHILD_AGE (13) broods; an unknown birth date
# counts as a minor for both. M is re-dated through the ages that matter and
# put back to ten at the end (the later sections use him as the child).
# ---------------------------------------------------------------------------
from db import temp_traits_engine as _tte_mf  # noqa: E402
_tte_mf.ensure_temp_traits_schema(conn)


def _is_drunk(cid):
    try:
        raw = rows("MATCH (c:Character {id: $id}) RETURN c.temp_traits",
                   {"id": cid})[0][0]
    except Exception:
        return False
    return "Drunk" in (raw or "")


def _clear_drunk(cid):
    try:
        _tte_mf.remove_temp_trait(conn, cid, "Drunk")
    except Exception:
        pass


def _brooded(res, dec):
    """Fenced to brood, and the brood keeps none of the soul's own words."""
    return (res == "brood"
            and "sits with their own thoughts" in (dec.get("doing") or "")
            and not dec.get("reasoning") and not dec.get("note_to_self")
            and not dec.get("opening") and dec.get("target") is None)


def _own_run(actor, intent):
    """The actor's own want (no quarry): the intent, the result, the decision
    and whether a walk or a cup was set going."""
    res, dec = fenced_run(actor, intent, None)
    return res, dec, bool((ie._notes.get(actor["id"]) or {}).get("goto"))


for _yrs, _label in ((14, "a 14-year-old"), (15, "a 15-year-old (the last "
                                                  "year under the line)")):
    _set_dob(M, _years_ago(_yrs))
    _m0 = _intimacy_mark(M)
    res, dec, _walk = _own_run(npcM, "private_release")
    check(f"11k. {_label}'s private_release: brood, no release stamped, "
          f"none of her words kept",
          _brooded(res, dec) and _intimacy_mark(M) == _m0)
_set_dob(M, _years_ago(12))
_m0 = _intimacy_mark(M)
res, dec, _walk = _own_run(npcM, "private_release")
check("11l. a 12-year-old's private_release: brood too",
      _brooded(res, dec) and _intimacy_mark(M) == _m0)
_clear_drunk(M)
res, dec, _walk = _own_run(npcM, "seek_drink")
check("11m. a 12-year-old's seek_drink: brood, no walk to the bench, no "
      "cup, none of her words kept",
      _brooded(res, dec) and not _walk and not _is_drunk(M))
_clear_drunk(M)

_set_dob(M, _years_ago(13))
res, dec, _walk = _own_run(npcM, "seek_drink")
check("11n. a 13-year-old's seek_drink is NOT fenced (CHILD_AGE is where a "
      "Drunkard can first be rolled): the cup is poured or the walk begun",
      str(res).startswith("seek_drink")
      and "sits with their own thoughts" not in (dec.get("doing") or ""))
_clear_drunk(M)
_set_dob(M, _years_ago(14))
res, dec, _walk = _own_run(npcM, "seek_drink")
check("11o. ...nor a 14-year-old's",
      str(res).startswith("seek_drink")
      and "sits with their own thoughts" not in (dec.get("doing") or ""))
_clear_drunk(M)
res, dec, _walk = _own_run(npcM, "private_release")
check("11p. ...but the 14-year-old's private_release IS (control: the two "
      "lines differ — 13 for the cup, 18 for the bed)",
      _brooded(res, dec))

_set_dob(M, _years_ago(17))
res, dec, _walk = _own_run(npcM, "private_release")
check("11q0. a 17-year-old (one under the romance floor, ages.ROMANCE_MIN) IS "
      "fenced from private_release", _brooded(res, dec))

_set_dob(M, _years_ago(18))
res, dec, _walk = _own_run(npcM, "private_release")
check("11q. an 18-year-old (the romance floor) is not fenced from private_release",
      str(res).startswith("private_release")
      and "sits with their own thoughts" not in (dec.get("doing") or ""))

res, dec, _walk = _own_run(npcA, "private_release")
check("11r. control: a grown soul's private_release is NOT fenced",
      str(res).startswith("private_release")
      and "sits with their own thoughts" not in (dec.get("doing") or ""))
res, dec, _walk = _own_run(npcA, "seek_drink")
check("11s. control: a grown soul's seek_drink is NOT fenced",
      str(res).startswith("seek_drink")
      and "sits with their own thoughts" not in (dec.get("doing") or ""))
_clear_drunk(A)

_u0 = _intimacy_mark(U)
res, dec, _walk = _own_run(npcU, "private_release")
check("11t. an UNKNOWN birth date counts as a minor: private_release broods",
      _brooded(res, dec) and _intimacy_mark(U) == _u0)
res, dec, _walk = _own_run(npcU, "seek_drink")
check("11u. ...and so does seek_drink (unknown fences, never opens)",
      _brooded(res, dec) and not _walk and not _is_drunk(U))

import inspect  # noqa: E402
_us_src = inspect.getsource(ie._decide_understudy)
check("11v. the voiceless understudy never names either intent (and every "
      "lane that does — the model's pick, the nudge, a forced turn — "
      "enters _execute, where the fence stands)",
      "private_release" not in _us_src and "seek_drink" not in _us_src)

# ---------------------------------------------------------------------------
# 11w-zc. FLIRT (2026-10-06): a romantic lane at the SAME door as seek_intimacy
# and begin_courtship - barred when EITHER soul is under ADULT_AGE or of unknown
# age. The voice and the scene are stood in for (open_scene records and says
# yes), so a flirt that was NOT fenced shows as "flirt:scene" and a fenced one
# as a brood with no scene ever asked for.
# ---------------------------------------------------------------------------
_FLIRT_OPEN = []


def _fake_flirt_open(conn_, fort_, a_, b_, room_, now_, **kw):
    _FLIRT_OPEN.append({"a": a_["cid"], "b": b_["cid"], "tone": kw.get("tone"),
                        "opening": kw.get("opening")})
    return True


_fl_saved = (ie._realm_has_voice, ie._accost_enrich, npc_scene.open_scene)
ie._realm_has_voice = lambda: True
ie._accost_enrich = lambda _c, _cid: True
npc_scene.open_scene = _fake_flirt_open
_LORD_T = {"is_player": True, "name": "the lord"}


def _flirt(actor, quarry=None, target=None):
    """The actor's flirt at `quarry` (beside her) or at `target` as given:
    (result, decision, the open_scene calls it made)."""
    del _FLIRT_OPEN[:]
    ie._notes.pop(actor["id"], None)
    dec = idle_decision("flirt", quarry)
    if target is not None:
        dec["target"] = dict(target)
    res = ie._execute(conn, fort_id, idle_ctx(actor), dec, LOCS, pid, [])
    opened = list(_FLIRT_OPEN)
    ie._notes.pop(actor["id"], None)
    return res, dec, opened


try:
    _set_dob(M, _years_ago(15))
    res, dec, opened = _flirt(npcM, npcB)
    check("11w. a 15-year-old's flirt at a grown soul beside her: brood, no "
          "scene asked for, none of her words kept",
          _brooded(res, dec) and not opened and npc_scene.live() is None)
    res, dec, opened = _flirt(npcA, npcM)
    check("11x. a grown soul's flirt at a 15-year-old beside them: brood, no "
          "scene, the quarry not named in what is kept",
          _brooded(res, dec) and not opened and npcM["name"] not in
          (dec.get("doing") or ""))
    _set_dob(M, _years_ago(10))
    res, dec, opened = _flirt(npcA, npcM)
    check("11x2. ...and at a child of ten",
          _brooded(res, dec) and not opened)
    res, dec, opened = _flirt(npcA, npcU)
    check("11y. a flirt at an UNKNOWN age broods (unknown fences, never opens)",
          _brooded(res, dec) and not opened)
    res, dec, opened = _flirt(npcU, npcB)
    check("11y2. ...and an unknown age's own flirt broods too",
          _brooded(res, dec) and not opened)
    _set_dob(M, _years_ago(15))
    res, dec, opened = _flirt(npcM, target=_LORD_T)
    check("11y3. a 15-year-old's flirt at the LORD broods: no approach, no "
          "hunt, no scene (the lord is no way round the fence)",
          _brooded(res, dec) and not opened
          and not (ie._notes.get(M) or {}).get("search"))
    res, dec, opened = _flirt(npcM, target={"cid": pid, "name": player["name"]})
    check("11y4. ...nor when the lord is named by his cid",
          _brooded(res, dec) and not opened)

    def _intimacy_at_lord(actor):
        ie._notes.pop(actor["id"], None)
        d = idle_decision("seek_intimacy", None)
        d["target"] = dict(_LORD_T)
        r = ie._execute(conn, fort_id, idle_ctx(actor), d, LOCS, pid, [])
        hunt = bool((ie._notes.get(actor["id"]) or {}).get("search"))
        ie._notes.pop(actor["id"], None)
        return r, d, hunt
    res, dec, hunt = _intimacy_at_lord(npcM)
    check("11y5. a 15-year-old's seek_intimacy at the LORD broods too - no "
          "approach, no hunt (it used to convert past the fence)",
          _brooded(res, dec) and not hunt)
    res, dec, hunt = _intimacy_at_lord(npcA)
    check("11y6. control: a grown soul's seek_intimacy at the lord still "
          "becomes an approach",
          not _brooded(res, dec) and (dec.get("target") or {}).get("is_player"))

    # controls: nothing here is fenced
    res, dec, opened = _flirt(npcA, npcB)
    check("11z. control: two grown souls' flirt is NOT fenced - the scene is "
          "asked for ONCE, tone flirt, A the mover, B the quarry, the opening "
          "carried, her words kept",
          res == "flirt:scene" and len(opened) == 1
          and opened[0] == {"a": A, "b": B, "tone": "flirt",
                            "opening": "Come here."}
          and "sits with their own thoughts" not in (dec.get("doing") or "")
          and dec.get("reasoning") and dec.get("opening")
          and dec.get("target") is not None)
    _set_dob(M, _years_ago(17))
    res, dec, opened = _flirt(npcM, npcB)
    res2, dec2, opened2 = _flirt(npcB, npcM)
    check("11za0. a 17-year-old (under the romance floor) IS fenced, either way "
          "round", not opened and not opened2)
    _set_dob(M, _years_ago(18))
    res, dec, opened = _flirt(npcM, npcB)
    res2, dec2, opened2 = _flirt(npcB, npcM)
    check("11za. control: an 18-year-old (the romance floor) is not fenced, "
          "either way round",
          res == "flirt:scene" and res2 == "flirt:scene"
          and len(opened) == 1 and len(opened2) == 1)
    res, dec, opened = _flirt(npcA, target=_LORD_T)
    check("11zb. control: a grown soul's flirt at the lord is NOT fenced - it "
          "becomes an approach (seek_person), and no npc_scene is asked for",
          not opened and not _brooded(res, dec)
          and (dec.get("target") or {}).get("is_player")
          and res != "flirt:scene" and npc_scene.live() is None)
    ie._notes.pop(A, None)
finally:
    ie._realm_has_voice, ie._accost_enrich, npc_scene.open_scene = _fl_saved
if npc_scene.live():
    npc_scene.close("probe done")
check("11zc. the voiceless understudy never names flirt (every lane that "
      "does - the model's pick, the nudge, a forced turn - enters _execute, "
      "where the fence stands)",
      "flirt" not in _us_src)

_set_dob(M, _years_ago(10))      # back to the child the later sections use
for _c in (A, B, M, U):
    ie._notes.pop(_c, None)

# ...and the quarry pools the prompt shows: `flames` and `flame`.
def _roster_of(cid):
    """The record drama_engine._load_roster would deal this soul (the four
    stand in a ROOM, off the fort's Structure-level roster): the age
    DEFAULTS to thirty when the birthday is missing — the trap."""
    from db.household_generator import ROLE_CATALOG, role_key_of
    nm, roles, gender, dob, vt, ht = rows(
        "MATCH (c:Character {id: $id}) RETURN c.name, c.roles, c.gender, "
        "c.dob, c.visible_traits, c.hidden_traits", {"id": cid})[0]
    age = 30
    if dob:
        age = _today.year - dob.year - (
            (_today.month, _today.day) < (dob.month, dob.day))
    key = role_key_of(roles or [])
    return {"cid": cid, "name": nm, "roles": roles or [], "role_key": key,
            "rank": (ROLE_CATALOG.get(key, {}).get("rank") if key else None)
            or "family", "gender": gender,
            "traits": set((vt or []) + (ht or [])), "age": age, "dob": dob,
            "is_placeholder": False, "bed": None, "secret_faith": None}


_roster = [_roster_of(c) for c in (A, B, M, U)]
_by_roster = {m["cid"]: m for m in _roster}
_present = {A: ROOM, B: ROOM, M: ROOM, U: ROOM, pid: ROOM + "_elsewhere"}
_orig_pr, _orig_rap = de._pair_relations, ie._rapport


def _hot_pair(conn_, a, b):
    rel = _orig_pr(conn_, a, b)
    rel["a_to_b"]["attraction"] = 90
    rel["b_to_a"]["attraction"] = 90
    return rel


def flame_ctx(who):
    de._pair_relations, ie._rapport = _hot_pair, (lambda c, a, b: True)
    try:
        return ie._snapshot_context(conn, fort_id, _by_roster[who], _roster,
                                    _present, pid, NOW)
    finally:
        de._pair_relations, ie._rapport = _orig_pr, _orig_rap


if all(c in _by_roster for c in (A, B, M, U)):
    _fc = flame_ctx(A)
    _fids = {f["cid"] for f in _fc["flames"]}
    check("11h. the ctx's flames: a grown soul who draws the eye stays, a "
          "child and an unknown age never do",
          B in _fids and M not in _fids and U not in _fids
          and (_fc["flame"] or {}).get("cid") == B)
    _fcm = flame_ctx(M)
    check("11i. a CHILD actor is drawn to nobody: no flames, no flame",
          not _fcm["flames"] and _fcm["flame"] is None)
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (x)-[:IS_LOVER]->(y)", {"a": A, "b": M})
    _fl = flame_ctx(A)
    conn.execute("MATCH (x:Character {id: $a})-[r:IS_LOVER]->"
                 "(y:Character {id: $b}) DELETE r", {"a": A, "b": M})
    check("11j. a lover who is a child is never the flame",
          (_fl["flame"] or {}).get("cid") != M)

    # The ctx's own `age` is the TRUE age or None (bug 1): the roster says
    # thirty for the soul with no birthday, and the adult licence must not
    # ride on that thirty.
    _fcu = flame_ctx(U)
    _fcm2 = flame_ctx(M)
    check("11w. ctx['age'] is the true age from the birthday, None when "
          "there is none (the roster's thirty is NOT carried)",
          _by_roster[U]["age"] == 30 and _fcu["age"] is None
          and _fcm2["age"] == 10 and isinstance(_fc["age"], int)
          and _fc["age"] >= ages.ADULT_AGE)

    class _LicClient:
        """Captures the user message of one idle decide call."""

        def __init__(self):
            self.user = None
            outer = self
            _msg = type("M", (), {"content": '{"reasoning": "r", '
                                  '"intent": "brood"}',
                                  "reasoning_content": ""})()

            class _Comp:
                def create(self, **kw):
                    outer.user = next(m["content"] for m in kw["messages"]
                                      if m["role"] == "user")
                    return type("R", (), {"choices": [
                        type("Ch", (), {"message": _msg})()]})()
            self.chat = type("X", (), {})()
            self.chat.completions = _Comp()

    def _licence_rides(ctx_):
        _lc = _LicClient()
        ie._decide_llm(_lc, ctx_)
        return ie.IDLE_ADULT_LICENCE in (_lc.user or "")

    check("11x. the adult licence rides a grown soul's prompt and NEVER a "
          "child's or an unknown age's",
          _licence_rides(_fc) and not _licence_rides(_fcm2)
          and not _licence_rides(_fcu))
else:
    print("   the planted souls are not all on the fort roster:",
          {c: c in _by_roster for c in (A, B, M, U)})
    check("11h. the planted souls are on the roster (flames testable)", False)

# ===========================================================================
# 12. npc_scene.open_scene: the proposition backstop.
# ===========================================================================
_orig_fit = npc_scene._fit_to_speak
npc_scene._fit_to_speak = lambda c, cid: True
try:
    for victim, vnpc, label in ((M, npcM, "a child"), (U, npcU, "an unknown age")):
        ok = npc_scene.open_scene(conn, fort_id, _mk(npcA), _mk(vnpc), ROOM,
                                  NOW, reason="came asking to lie with them",
                                  tone="proposition", locations=LOCS)
        check(f"12a. a proposition scene adult->{label} never opens",
              ok is False and npc_scene.live() is None)
    ok = npc_scene.open_scene(conn, fort_id, _mk(npcM), _mk(npcA), ROOM, NOW,
                              reason="came asking to lie with them",
                              tone="proposition", locations=LOCS)
    check("12b. ...nor child->adult", ok is False and npc_scene.live() is None)
    ok = npc_scene.open_scene(conn, fort_id, _mk(npcA), _mk(npcM), ROOM, NOW,
                              reason="came to speak", tone="talk",
                              locations=LOCS)
    check("12c. an ordinary talk adult->child still opens (the fence is "
          "romantic only)",
          ok and npc_scene.live() is not None
          and (npc_scene.live() or {}).get("tone") == "talk")
    if npc_scene.live():
        npc_scene.close("probe done")
    ok = npc_scene.open_scene(conn, fort_id, _mk(npcA), _mk(npcB), ROOM, NOW,
                              reason="came asking to lie with them",
                              tone="proposition", locations=LOCS)
    check("12d. control: a proposition between grown souls opens",
          ok and (npc_scene.live() or {}).get("tone") == "proposition")
    if npc_scene.live():
        npc_scene.close("probe done")
    # FLIRT (2026-10-06) is a romantic tone: the same backstop under the same
    # door.
    check("12e. `flirt` is in npc_scene.ROMANTIC_TONES",
          "flirt" in npc_scene.ROMANTIC_TONES)
    for victim, vnpc, label in ((M, npcM, "a child"), (U, npcU, "an unknown age")):
        ok = npc_scene.open_scene(conn, fort_id, _mk(npcA), _mk(vnpc), ROOM,
                                  NOW, reason="flirted", tone="flirt",
                                  locations=LOCS)
        check(f"12f. a flirt scene adult->{label} never opens",
              ok is False and npc_scene.live() is None)
    ok = npc_scene.open_scene(conn, fort_id, _mk(npcM), _mk(npcA), ROOM, NOW,
                              reason="flirted", tone="flirt", locations=LOCS)
    check("12g. ...nor child->adult", ok is False and npc_scene.live() is None)
    ok = npc_scene.open_scene(conn, fort_id, _mk(npcA), _mk(npcB), ROOM, NOW,
                              reason="flirted", tone="flirt", locations=LOCS)
    check("12h. control: a flirt between grown souls opens, 5 lines a side",
          ok and (npc_scene.live() or {}).get("tone") == "flirt"
          and (npc_scene.live() or {}).get("max_turns") == 5)
    if npc_scene.live():
        npc_scene.close("probe done")
finally:
    npc_scene._fit_to_speak = _orig_fit
ie.clear_held_poses()

# ===========================================================================
# 13. Where a romantic ARC can be begun: romance_engine.begin_arc (the idle
#     courtship, the drama director's routed genesis, the debug endpoint),
#     drama_engine's seeded and willed courtship/affair threads and its
#     romantic beats, the date lane.
# ===========================================================================
def _make_rapport(x, y):
    """Met, and well regarded: begin_arc's rapport gate is open."""
    for q in ("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
              "WHERE NOT (x)-[:HAS_MET]->(y) CREATE (x)-[:HAS_MET]->(y)",
              "MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
              "WHERE NOT (x)-[:OPINION_OF]->(y) "
              "CREATE (x)-[:OPINION_OF {score: 40}]->(y)"):
        conn.execute(q, {"a": x, "b": y})


for _x in (M, U):
    _make_rapport(A, _x)
    _make_rapport(_x, A)
_make_rapport(A, B)
_make_rapport(B, A)
_rom0 = _count("romance_arc")
check("13a. begin_arc: a child, an unknown age, either side, begins nothing "
      "(rapport open)",
      re_.begin_arc(conn, fort_id, _mk(npcA), _mk(npcM), NOW) is None
      and re_.begin_arc(conn, fort_id, _mk(npcM), _mk(npcA), NOW) is None
      and re_.begin_arc(conn, fort_id, _mk(npcA), _mk(npcU), NOW) is None
      and re_.begin_arc(conn, fort_id, _mk(npcU), _mk(npcA), NOW) is None
      and _count("romance_arc") == _rom0)
check("13b. the ONE age test is reused: _pair_barred is romance_barred",
      re_._pair_barred(conn, A, M) and re_._pair_barred(conn, A, U)
      and not re_._pair_barred(conn, A, B))

_thr0 = _count("drama_thread")
for tkey in ("courtship", "affair"):
    check(f"13c. a willed {tkey} at a child or an unknown age is refused",
          de.create_willed_thread(conn, fort_id, tkey, _mk(npcA), _mk(npcM),
                                  _today_d) is None
          and de.create_willed_thread(conn, fort_id, tkey, _mk(npcA),
                                      _mk(npcU), _today_d) is None
          and de.create_willed_thread(conn, fort_id, tkey, _mk(npcM),
                                      _mk(npcA), _today_d) is None
          and _count("drama_thread") == _thr0)
    check(f"13d. a seeded {tkey} at a child or an unknown age is refused",
          de._create_thread(conn, fort_id, _today_d, tkey, _mk(npcA),
                            _mk(npcM)) is None
          and de._create_thread(conn, fort_id, _today_d, tkey, _mk(npcU),
                                _mk(npcA)) is None
          and _count("drama_thread") == _thr0)


def _roster_rec(npc, traits=()):
    return {"cid": npc["id"], "name": npc["name"], "roles": [],
            "role_key": None, "rank": "family", "gender": "Male",
            "traits": set(traits), "age": 30, "dob": None,
            "is_placeholder": False, "bed": None, "secret_faith": None}


def _hot_court(conn_, a, b):
    """Mutual spark, nobody wed elsewhere: a courtship's pair."""
    rel = _orig_pr(conn_, a, b)
    rel["a_to_b"]["attraction"] = 95
    rel["b_to_a"]["attraction"] = 95
    rel["a_married_elsewhere"] = rel["b_married_elsewhere"] = False
    rel["licit"] = False
    return rel


def _hot_tryst(conn_, a, b):
    """Mutual spark, one wed elsewhere, nothing licit: a tryst's pair."""
    rel = _hot_court(conn_, a, b)
    rel["a_married_elsewhere"] = True
    rel["rank_gap"] = 2
    return rel


de._pair_relations = _hot_court
try:
    _rA, _rB, _rU = (_roster_rec(npcA, {"Lustful"}), _roster_rec(npcB, {"Lustful"}),
                     _roster_rec(npcU, {"Lustful"}))
    # The roster's `age` is 30 for the unknown-age soul (its birthday is
    # missing): only the graph can tell the fence he is not grown.
    _pick_ok = de._pick_thread_genesis(conn, fort_id, _today_d, [_rA, _rB], [])
    check("13f. control: two grown souls (hot, one wed elsewhere) are cast "
          "into a courtship or an affair by the daily director",
          _pick_ok is not None and _pick_ok[0] in ("courtship", "affair"))
    _pick_bad = de._pick_thread_genesis(conn, fort_id, _today_d, [_rA, _rU], [])
    check("13g. the director never casts an unknown-age soul (the roster says "
          "thirty) into a courtship or an affair",
          _pick_bad is None)
    de._pair_relations = _hot_tryst
    _cast_ok = de._cast_beat(conn, fort_id, _today_d, 0, "tryst",
                             [_rA, _rB], [])
    check("13h. control: the romantic `tryst` beat is cast between grown souls",
          _cast_ok is not None)
    _cast_bad = de._cast_beat(conn, fort_id, _today_d, 0, "tryst",
                              [_rA, _rU], [])
    check("13i. ...and never with an unknown-age soul (roster age thirty)",
          _cast_bad is None)
    _cast_bad = de._cast_beat(conn, fort_id, _today_d, 0, "tender_moment",
                              [_rA, _rU], [])
    check("13j. ...nor the tender moment", _cast_bad is None)
finally:
    de._pair_relations = _orig_pr


def _legacy_arc(courter, courtee, tag):
    """An arc begun before the fence (or whose birthday was lost)."""
    aid = f"rom_probe_{tag}"
    conn.execute(
        """CREATE (e:EventNode {id: $id, description: $d, type: 'romance_arc',
            fort_id: $f, room_id: '', room_name: '', subject_id: $s,
            target_id: $t, thread_id: '', template_key: 'romance',
            state: 'active', juiciness: 4, is_public: false, abs_minute: $abs,
            duration_min: 0, created_date: $day, rumor_t0: 0, detail: $det})""",
        {"id": aid, "d": "arc:romance (legacy)", "f": fort_id, "s": courter["id"],
         "t": courtee["id"], "abs": NOW, "day": _today_d,
         "det": json.dumps({"courter_name": courter["name"],
                            "courtee_name": courtee["name"], "affair": False,
                            "dates": 0, "next_date_min": NOW, "history": [],
                            "outcome": None})})
    return aid


_leg = _legacy_arc(npcA, npcM, "child")
_dr = re_.date_open(conn, _mk(npcA), _mk(npcM), NOW)
check("13k. date_open: a legacy arc between a barred pair is dressed as no "
      "date", _dr is None)
_due = re_.date_due(conn, fort_id, NOW)
_st = rows("MATCH (e:EventNode {id: $id}) RETURN e.state, e.detail",
           {"id": _leg})[0]
check("13l. date_due retires it (state culminated, outcome barred) rather "
      "than asking the courter to hunt a child forever",
      (_due is None or _due["id"] != _leg)
      and _st[0] == "culminated" and json.loads(_st[1]).get("outcome") == "barred")
_leg2 = _legacy_arc(npcA, npcB, "grown")
# (date_due is asked BEFORE date_open: dressing a date now HOLDS its arc for
# the scene's length - 10-06, courtship bookkeeping - so a due arc is handed
# out once, and not again while its date plays.)
_due_grown = re_.date_due(conn, fort_id, NOW) or {}
check("13m. control: the same legacy arc between grown souls is dressed as "
      "a date, and date_due leaves it active",
      _due_grown.get("id") is not None
      and re_.date_open(conn, _mk(npcA), _mk(npcB), NOW) is not None
      and rows("MATCH (e:EventNode {id: $id}) RETURN e.state",
               {"id": _leg2})[0][0] == "active")
conn.execute("MATCH (e:EventNode) WHERE e.id STARTS WITH 'rom_probe_' DELETE e")

ie.clear_held_poses()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
