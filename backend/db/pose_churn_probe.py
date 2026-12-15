"""
Pose churn probe — THE POST-TURN BODY STATE (bed-council BA1, db/pose_churn).

What this pins:

  1. A turn's held-pose churn is recorded in the order the server did it: an
     NPC's structured [shift, let_go] engages the new shape THEN breaks the
     hold - and the let-go, now run where it stands in the list (it used to
     be deferred past every shift), ENDS the hold: both sides released, no
     dead engage shipped on the scalar slot.
  2. `seal` puts body_state on the turn: every touched body (both partners)
     with the books' pose and hold - pose_with None for both after the
     release - and the churn steps carry their stamps.
  3. [let_go, shift]: the let-go first, the shift then has no hold - one
     break, no engage.
  4. The R3 guard still holds in the new order: a `let_go` beside an
     ACCEPTED be_intimate keeps the hold (live smoke 09-28).
  5. The ledger is the request thread's own: a block noted on another
     thread is not recorded; a block noted twice is recorded once.

The LLM is a fake returning canned structured turns. Runs on a COPY of the
world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe pose_churn_probe
"""
import json
import os
import sys
import threading

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
import parley_turn     # noqa: E402
from db import pose_book, pose_churn, bind_gate  # noqa: E402
from db import idle_engine as ie     # noqa: E402
from db import drama_engine as de    # noqa: E402
from db.ages import is_infant        # noqa: E402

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

# --- the stage: the lord's keep room and one grown soul (by shape, any world)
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
_pg = rows("MATCH (c:Character {id: $p}) RETURN c.gender", {"p": pid})
PG = (_pg[0][0] if _pg else "") or ""


def _grown(dob):
    try:
        return not is_infant((_today - dob).days // 365) \
            and (_today - dob).days >= 16 * 365
    except Exception:
        return False


_cands = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name, c.dob, c.gender ORDER BY c.id") if _grown(r[2])]
# The other sex first (be_intimate's pairing rules), else anyone grown.
_cands.sort(key=lambda r: 0 if (r[3] or "") in ("Male", "Female")
            and (r[3] or "") != PG else 1)
A = _cands[0][0]
move_engine._write_both(A, ROOM)
for _c in (A, pid):
    pose_book.release(conn, _c)
player, npcs = main.fetch_characters(conn)
npcA = next((n for n in npcs if n["id"] == A), None) or {
    "id": A, "name": _cands[0][1], "roles": [], "role_desc": "someone"}
NPCS = [npcA]
ALL = [player] + NPCS


class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]
        self.usage = None


class _Fake:
    def __init__(self, reply):
        self.reply = reply

        class _Comp:
            def create(_s, **kw):
                return _Resp(json.dumps(self.reply))
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


def structured(acts=(), reply=None):
    t = {"thought": "t"}
    if reply is not None:
        t["reply_to_offer"] = reply
    t.update({"acts": list(acts), "speech": "Aye.", "beat": "",
              "feelings": [], "mood": None, "voice": "normal",
              "leave_room": False, "order": None, "resolve": None,
              "order_response": None, "note_to_self": None,
              "stated_facts": {}, "change_clothing": None})
    return t


def reset_talk():
    ie.clear_held_poses()
    ie._notes.pop(A, None)
    main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
    main.active_parley_members = {pid, A}
    main.turns_since_last_speech = {A: 0}
    main.pending_join_requests = set()
    main.session_history = [(player["name"], "Come here.")]
    main.witnessed_history = {}
    main.bed_rolled_with.clear()
    main.parley_pending_offers.clear()
    main._pending_reach["offer"] = None


def turn(reply, reach=None):
    """One NPC turn inside a request ledger, sealed as a door seals it."""
    with pose_churn.ledger() as led:
        t = parley_turn.resolve_turn(
            main, conn, _Fake(reply), player, NPCS, {A: npcA}, ALL, npcA,
            {"bid": 10, "interrupt": False, "motive": "x"},
            actor=player, source_text="Come here.", trade_side_effects=False,
            full_brackets=True, sniff_acts=True, tag="probe", reach=reach)
        payload = pose_churn.seal(conn, {"turn": t}, list(led or []))
    return t, (payload.get("turn") or {}).get("body_state")


def kinds(bs):
    return [next(iter(s)) for s in (bs or {}).get("churn") or []]


# ===========================================================================
# 1-2. [shift, let_go]: engaged, then broken; released; every body sealed.
# ===========================================================================
reset_talk()
ie.begin_pose(conn, "embrace", [pid, A], de.now_abs(conn), main.character_locations)
_dos = bind_gate.shift_options(conn, A)
print(f"   shift options for the embrace: {_dos}")
check("1a. the embrace offers a shift to make", bool(_dos))
t1, bs1 = turn(structured(acts=[{"verb": "shift", "do": (_dos or ["front"])[0]},
                                {"verb": "let_go"}]))
check("1b. the churn is engaged THEN broken, in the order written",
      kinds(bs1)[-2:] == ["engaged", "broken"])
check("1c. the let-go ended the hold: both sides released",
      ie.pose_of(A) is None and ie.pose_of(pid) is None)
check("1d. no dead engage on the scalar slot, the break on it",
      t1.get("pose_engaged") is None
      and (t1.get("pose_broken") or {}).get("why") == "released")
_bodies1 = (bs1 or {}).get("bodies") or {}
check("2a. body_state carries every touched body (both partners)",
      A in _bodies1 and pid in _bodies1)
check("2b. ...with no hold left on either",
      all((_bodies1.get(c) or {}).get("pose_with") is None for c in (A, pid)))
check("2c. ...and each a pose read from the books",
      all(isinstance((_bodies1.get(c) or {}).get("pose"), dict) for c in (A, pid)))
check("2d. every churn step is stamped, and in rising order",
      [s[k]["churn"] for s in (bs1 or {}).get("churn") or [] for k in s]
      == sorted(s[k]["churn"] for s in (bs1 or {}).get("churn") or [] for k in s))

# ===========================================================================
# 3. [let_go, shift]: released first, the shift finds no hold.
# ===========================================================================
reset_talk()
ie.begin_pose(conn, "embrace", [pid, A], de.now_abs(conn), main.character_locations)
t3, bs3 = turn(structured(acts=[{"verb": "let_go"},
                                {"verb": "shift", "do": (_dos or ["front"])[0]}]))
check("3a. let_go then shift: one break, no engage after it",
      kinds(bs3) == ["broken"])
check("3b. ...and the pair stays released",
      ie.pose_of(A) is None and ie.pose_of(pid) is None)

# ===========================================================================
# 4. The accepted layer keeps its hold (R3, live smoke 09-28).
# ===========================================================================
reset_talk()
ie.begin_pose(conn, "embrace", [pid, A], de.now_abs(conn), main.character_locations)
_reach4 = {"verb": "be_intimate", "target_cid": A, "target_name": npcA["name"],
           "actor_cid": pid, "actor_name": player["name"]}
t4, bs4 = turn(structured(acts=[{"verb": "let_go"}], reply="accept"), reach=_reach4)
_p4 = ie.pose_of(A) or {}
print(f"   after accept + let_go: {_p4.get('verb')} {_p4.get('nature')}")
check("4a. a let_go beside an accepted be_intimate keeps the hold",
      bool(_p4) and "broken" not in kinds(bs4))

# ===========================================================================
# 5. The ledger: the request thread's own; a block once.
# ===========================================================================
with pose_churn.ledger() as led5:
    blk = {"verb": "embrace", "partners": [pid, A]}
    pose_churn.note("engaged", blk)
    pose_churn.note("engaged", blk)
    other = {"verb": "kiss", "partners": [pid, A]}
    th = threading.Thread(target=lambda: pose_churn.note("engaged", other))
    th.start()
    th.join()
    with pose_churn.ledger() as inner:
        check("5a. a nested door shares the outer ledger", inner is None)
check("5b. a block noted twice is recorded once", len(led5) == 1)
check("5c. another thread's block is not recorded", "churn" not in other)
check("5d. no ledger open: nothing recorded, the block untouched",
      "churn" not in pose_churn.note("broken", {"verb": "x"}))
check("5e. cids_of reads partners, moved and bodies",
      set(pose_churn.cids_of([{"engaged": {"partners": ["a"], "moved": [{"cid": "b"}]}},
                              {"broken": {"partners": [], "bodies": {"c": None}}}]))
      == {"a", "b", "c"})

ie.clear_held_poses()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
