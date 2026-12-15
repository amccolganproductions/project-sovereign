"""
Send-out probe — a noble's own people leave a private hour; the ones who stay
may see it (plan: idle_prompt_v2.md, "Sending out", bug 9).

THE LAWS THIS PINS
------------------------------------------------------------------------------
  S1  a pair on a DATE (send_out.send_out_pair, and romance_engine.date_open
      wiring it) sends out each commander's own ATTENDANT (the noble attendant
      law: c.serves_cid) and the household's SERVANTS; the sent soul has
      walked out ONE ROOM through the goto machinery (_begin_goto), is held
      there by a standing order for the hour, and remembers — first person —
      whom her master was left alone with. The room the scene then reads is
      empty of them.
  S2  a COMMONER pair cannot send out a noble's attendant (she is bound to
      someone else) nor a household servant (the commander is no noble of the
      house): they stay.
  S3  a soul under the LORD's standing order stays; the same soul, the order
      gone, is sent. Nobles, the awake who are nobody's servant, and the
      asleep stay.
  S4  the PLAYER is never moved, never sent, never made a commander.
  S5  a PROPOSITION scene (_propose_intimacy, and the hunt that ends in one)
      clears the pair's people BEFORE npc_scene.open_scene is called.
  S6  PRIVATE_RELEASE: sends out the soul's own people, then everyone still
      awake rolls to SEE it by the room's light (SIGHT_BY_LEVEL): a stranger
      awake in a bright room sees, in a dark one does not; a sleeper never
      sees; a seer remembers it (first-hand), the soul remembers being seen;
      the chronicle line names the REAL room, not a bedchamber.
  S7  PRIVATE_RELEASE with a `resolve` place WALKS FIRST (nothing is taken on
      the road) and acts on ARRIVAL, in the room she reached, with the same
      send-out and sight roll there.
  S8  the vampire prey picker treats an UNKNOWN date of birth as a minor.

The dice are the probe's: the room's light level and the sight roll's
deterministic number are patched for the dice sections; the send-out itself
runs against the real schema, real doors, real standing orders.

Run on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe send_out_probe
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

DB_PATH = os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "world.kuzu")
db = kuzu.Database(DB_PATH)
conn = kuzu.Connection(db)

from db import schema  # noqa: E402
schema.ensure_migrations(conn)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


from db import contact_engine as ce        # noqa: E402
from db import drama_engine as de          # noqa: E402
from db import idle_engine as ie           # noqa: E402
from db import npc_scene                   # noqa: E402
from db import order_engine                # noqa: E402
from db import romance_engine as re_       # noqa: E402
from db import send_out as so              # noqa: E402
from db import sneak_state                 # noqa: E402
from db import valet_engine                # noqa: E402
from db.household_generator import ROLE_CATALOG, role_key_of  # noqa: E402
from db.roster import fort_roster          # noqa: E402

# --- the stage: the lord's keep ------------------------------------------------
PID = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
           "RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
KEEP = FORT = None
for (anchor,) in rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->"
                      "(l:LocationNode) RETURN l.id ORDER BY l.id", {"p": PID}):
    for sid, stype in rows("MATCH (s:LocationNode)-[:CONTAINS]->"
                           "(l:LocationNode {id: $l}) RETURN s.id, s.type "
                           "ORDER BY s.id", {"l": anchor}):
        if stype == "Structure":
            up = rows("MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode "
                      "{id: $s}) WHERE f.type = 'Fortification' RETURN f.id "
                      "ORDER BY f.id", {"s": sid})
            if up:
                KEEP, FORT = sid, up[0][0]
assert KEEP, "no keep around the lord in this world"

ROOMS = {rid: nm for rid, nm in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' RETURN r.id, r.name ORDER BY r.id", {"s": KEEP})}


def role_of(rid):
    return sneak_state._room_facts(conn, rid)[1]


# ROOM: a chamber that opens onto a public passage; ROOM_B: another chamber
# off the same passage; LANDING: a public room off the passage too.
PASS = ROOM = ROOM_B = LANDING = None
for rid in sorted(ROOMS):
    if role_of(rid) not in ("family_chamber", "lodging", "guest_chamber"):
        continue
    adj = sneak_state._adjacent_rooms(conn, rid)
    pas = [a for a in adj if role_of(a) == "mural_passage"]
    if not pas:
        continue
    sibs = [a for a in sneak_state._adjacent_rooms(conn, pas[0])
            if a != rid and role_of(a) in ("family_chamber", "lodging",
                                           "guest_chamber")]
    # HARNESS: the public room off the passage is another passage where the
    # plan lays one, else the stair it lands on, else any shared room the
    # passage opens onto (a keep with one passage per floor has no second
    # passage and may have no stair off it; a hall or servery is as public
    # a room as any). WORLD-DEPENDENT PREMISE fixed 11-04.
    _PUB_RANK = {"mural_passage": 0, "stairs": 1, "great_hall": 2,
                 "servery": 3, "oratory": 4, "courtyard": 5}
    _pubs = [a for a in sneak_state._adjacent_rooms(conn, pas[0])
             if a != rid and role_of(a) in _PUB_RANK]
    pubs = sorted(_pubs, key=lambda a: (_PUB_RANK[role_of(a)], a))
    if sibs and pubs:
        ROOM, PASS, ROOM_B, LANDING = rid, pas[0], sibs[0], pubs[0]
        break
assert ROOM, "no chamber / passage / sibling / landing in this keep"
print(f"  [stage] room {ROOMS[ROOM]!r}, passage {ROOMS[PASS]!r}, "
      f"room_b {ROOMS[ROOM_B]!r}, landing {ROOMS[LANDING]!r}")

# --- the cast ------------------------------------------------------------------
ROS = fort_roster(conn, FORT, exclude_player=True, with_casting=True)
RIDS = [r["id"] for r in ROS]
NOBLE = {c for (c,) in rows(
    "MATCH (c:Character) WHERE c.id IN $ids "
    "AND coalesce(c.is_noble, false) = true RETURN c.id", {"ids": RIDS})}
AGES = ce.ages_of(conn, RIDS)
ROLEKEY = {r["id"]: role_of_key for r in ROS
           for role_of_key in [role_key_of(r["roles"])]}
RANK = {c: ((ROLE_CATALOG.get(k) or {}).get("rank") if k else None)
        for c, k in ROLEKEY.items()}
NAME = {r["id"]: r["name"] for r in ROS}


def grown(c):
    return AGES.get(c) is not None and AGES[c] >= 16


valet_engine._SERVES_CACHE["t"] = 0.0
PAIRS = dict(valet_engine.serves_pairs(conn))
nobles = [c for c in sorted(NOBLE) if grown(c)]
assert len(nobles) >= 2, "two grown nobles under this roof"
L, M = nobles[0], nobles[1]
servants = [c for c in RIDS if RANK.get(c) in ("low", "skilled")
            and grown(c) and c not in NOBLE and c not in PAIRS]
officers = [c for c in RIDS if RANK.get(c) in ("officer", "courtier")
            and grown(c) and c not in NOBLE and c not in PAIRS
            and ROLEKEY.get(c) not in ("physician",)]
assert len(servants) >= 4 and len(officers) >= 3, "servants and officers"
S1, SO, SZ, S4 = servants[:4]
C1, C2, X = officers[:3]


def attendant_of(noble):
    got = next((a for a, m in PAIRS.items() if m == noble), None)
    if got is None:
        # An old world copy with no handmaid for this noble: bind one (the
        # probe's copy only — serves_cid is the attendant law's one column).
        got = servants.pop()
        # (bug inbox 10-21: valet_engine.serves_pairs counts only a bonded
        # Page / Handmaid, so the bound servant is given the Page's role too.)
        conn.execute("MATCH (c:Character {id: $c}) SET c.serves_cid = $s, "
                     "c.roles = $r",
                     {"c": got, "s": noble,
                      "r": list(rows("MATCH (c:Character {id: $c}) "
                                     "RETURN c.roles", {"c": got})[0][0]
                                or []) + ["Page"]})
        valet_engine._SERVES_CACHE["t"] = 0.0
    return got


H_L, P_M = attendant_of(L), attendant_of(M)
for c in (H_L, P_M):
    NAME.setdefault(c, rows("MATCH (c:Character {id: $c}) RETURN c.name",
                            {"c": c})[0][0])
valet_engine._SERVES_CACHE["t"] = 0.0
PAIRS = dict(valet_engine.serves_pairs(conn))
check("stage: each noble's attendant is bound to her (serves_cid)",
      PAIRS.get(H_L) == L and PAIRS.get(P_M) == M)
PLAYER_PAGE = next((a for a, m in PAIRS.items() if m == PID), None)
print(f"  [cast] L={NAME[L]}, M={NAME[M]}, her {NAME[H_L]}, his {NAME[P_M]}; "
      f"servants {NAME[S1]}, {NAME[SO]}, {NAME[SZ]}; officers "
      f"{NAME[C1]}, {NAME[C2]}, {NAME[X]}")

# --- the clock and the patches ------------------------------------------------
_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
BASE = _today.toordinal() * 1440 + 12 * 60       # noon, the world's day


def set_clock(now_min):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                 "g.current_time = $t",
                 {"d": de.date_of_abs(now_min), "t": now_min % 1440})


set_clock(BASE)
ASLEEP, HELD = set(), set()
ie._is_asleep = lambda m, hour, day_key: m["cid"] in ASLEEP
ie._parley_members = lambda: set(HELD)
ie._journey_riders = lambda: set()
de.live_overrides = lambda conn_, fort_: {}
ROSTER = de._load_roster(conn, FORT)
ie._roster_hint = lambda conn_, fort_: ROSTER

LEVEL = ["bright"]
sneak_state.room_level_for = (
    lambda conn_, room_id, now_min, observer_state=None, observer_cid=None,
    carried=0.0: LEVEL[0])
FORCE = [0.5]
_real_h01 = de.h01
de.h01 = lambda key: (FORCE[0] if key.startswith("privsee|")
                      else _real_h01(key))
GOTOS = []
_real_begin_goto = ie._begin_goto


def _spy_begin_goto(conn_, fort_, cid, name, dest, dest_name, locs, now_min):
    out = _real_begin_goto(conn_, fort_, cid, name, dest, dest_name, locs,
                           now_min)
    GOTOS.append((cid, dest, out))
    return out


ie._begin_goto = _spy_begin_goto


def mems(cid, prefix):
    return [r[0] for r in rows(
        "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
        "WHERE m.id STARTS WITH $p RETURN m.subjective_summary ORDER BY m.id",
        {"c": cid, "p": prefix})]


def mem_at(cid, prefix, now_min):
    """The memory of this kind written at exactly this game minute."""
    mid = f"{prefix}{cid}_{de.date_of_abs(now_min).toordinal()}_{now_min % 1440}"
    return [r[0] for r in rows(
        "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode {id: $m}) "
        "RETURN m.subjective_summary", {"c": cid, "m": mid})]


def reset():
    """Everyone back to a clean slate: no notes, no orders, no sleepers."""
    ie._notes.clear()
    GOTOS.clear()
    ASLEEP.clear()
    HELD.clear()
    for c in (H_L, P_M, S1, SO, SZ, S4, C1, C2, X, L, M, PLAYER_PAGE):
        if c:
            order_engine.clear(conn, c)
    LEVEL[0] = "bright"
    FORCE[0] = 0.5


def stage(extra=None, here=()):
    locs = {PID: ROOM}
    for c in here:
        locs[c] = ROOM
    locs.update(extra or {})
    return locs


ADJ = set(sneak_state._adjacent_rooms(conn, ROOM))

check("S0 the article: 'the Great Hall', 'the Council Hall' (never 'the "
      "The'), and a possessive name takes none",
      so.the("Great Hall") == "the Great Hall"
      and so.the("The Council Hall") == "the Council Hall"
      and so.the("Angharad's Chamber") == "Angharad's Chamber"
      and so.the(None) == "the room")

# ============================================================================
# S1: a date's pair sends out its own people
# ============================================================================
reset()
ASLEEP.add(SZ)
order_engine.give_order(conn, SO, "goto", ROOM, ROOMS[ROOM], 60, BASE,
                        by_cid=PID)
locs = stage(here=(L, M, H_L, P_M, S1, SO, SZ, C1, X))
ev = []
sent = so.send_out_pair(conn, FORT, ROOM, L, NAME[L], M, NAME[M], locs, BASE,
                        PID, ev)
got = {s["cid"] for s in sent}
check("S1a the pair's attendants and a household servant are sent out",
      got == {H_L, P_M, S1}, f"sent {got}")
check("S1b each walked ONE room out (an adjoining room), not still in the room",
      all(locs[c] in ADJ and locs[c] != ROOM for c in (H_L, P_M, S1)),
      f"{[(NAME[c], locs[c]) for c in (H_L, P_M, S1)]}")
check("S1c ...through _begin_goto, once each",
      sorted(g[0] for g in GOTOS if g[2] == "goto:begin")
      == sorted([H_L, P_M, S1]), f"{GOTOS}")
check("S1d ...the walk is over (no dangling goto), and the note is held",
      all(not ie._note(c).get("goto")
          and ie._note(c).get("next_after", 0) >= BASE + so.SEND_OUT_MIN
          for c in (H_L, P_M, S1)))
_o = order_engine.active_order(conn, H_L, BASE) or {}
check("S1e ...held outside by a standing order from her mistress (the castle "
      "pass and the pump keep it)",
      _o.get("kind") == "goto" and _o.get("room") == locs[H_L]
      and _o.get("by") == L and _o.get("origin") == "sent_out"
      and int(_o.get("until") or 0) >= BASE + so.SEND_OUT_MIN, f"{_o}")
_obey = order_engine.obedience_decision({"name": NAME[H_L]}, _o)
check("S1f ...and the idle log does not say she keeps THE LORD's word",
      "lord" not in _obey["doing"] and _obey.get("obedience"),
      _obey["doing"])
m_h = mems(H_L, "mem_sentout_")
check("S1g the lady's handmaid remembers (third-person facts), whose she is left "
      "alone with — and where, and that she was sent",
      len(m_h) == 1 and NAME[L] in m_h[0] and NAME[M] in m_h[0]
      and "sent " in m_h[0] and " out of " in m_h[0] and so.the(ROOMS[ROOM]) in m_h[0],
      f"{m_h}")
m_p = mems(P_M, "mem_sentout_")
check("S1h ...and his page remembers the lady, for HIS master",
      len(m_p) == 1 and NAME[M] in m_p[0] and NAME[L] in m_p[0], f"{m_p}")
m_s = mems(S1, "mem_sentout_")
check("S1i ...a household servant too (told by the noble who sent her)",
      len(m_s) == 1 and (NAME[L] in m_s[0] or NAME[M] in m_s[0]), f"{m_s}")
check("S1j she does NOT remember what happened (no witness memory)",
      not mems(H_L, "mem_sawprivate_") and not mems(H_L, "mem_wasseen_"))
check("S2a (control) the nobles stay, and so do officers who are nobody's "
      "servant",
      all(locs[c] == ROOM for c in (L, M, C1, X)))
check("S3a a soul under the LORD's standing order stays where she is",
      locs[SO] == ROOM and SO not in got)
check("S3b an awake-by-oracle only: the asleep one stays",
      locs[SZ] == ROOM and SZ not in got)
check("S4a the player is not moved", locs[PID] == ROOM)
check("S4b ...and the lord, watching, is told who withdrew (a feed line, "
      "not a change to him)",
      len(ev) == 3 and all(any(NAME[c] in line for line in ev)
                           for c in (H_L, P_M, S1)), f"{ev}")

# S3c: the same soul, the order gone, is sent.
order_engine.clear(conn, SO)
locs2 = stage(here=(L, M, SO))
sent2 = so.send_out_pair(conn, FORT, ROOM, L, NAME[L], M, NAME[M], locs2,
                         BASE + 90, PID, [])
check("S3c the order gone, the same servant is sent out",
      [s["cid"] for s in sent2] == [SO] and locs2[SO] in ADJ,
      f"{sent2} {locs2.get(SO)}")

# ============================================================================
# S2: a commoner pair cannot send out a noble's people
# ============================================================================
reset()
locs = stage(here=(C1, C2, H_L, S1, P_M))
sent = so.send_out_pair(conn, FORT, ROOM, C1, NAME[C1], C2, NAME[C2], locs,
                        BASE + 200, PID, [])
check("S2b a COMMONER pair: the lady's handmaid stays (she is bound to her "
      "lady, who is not here)", locs[H_L] == ROOM and H_L not in
      {s["cid"] for s in sent})
check("S2c ...a household servant stays too (the commanders are no nobles of "
      "the house)", locs[S1] == ROOM and not sent, f"{sent}")
check("S2d ...and the lady's handmaid is not held by any order",
      order_engine.active_order(conn, H_L, BASE + 200) is None)
# a noble commander's servant lane needs the NOBLE: M alone sends his own
# page and the servants, never L's handmaid.
reset()
locs = stage(here=(M, H_L, P_M, S1))
sent = so.send_out(conn, FORT, ROOM, [M], locs, BASE + 300, PID)
check("S2e one noble sends HIS people (page, servant) and not another "
      "noble's handmaid",
      {s["cid"] for s in sent} == {P_M, S1} and locs[H_L] == ROOM,
      f"{sent}")

# S3d: a soul in a parley, or in the live scene, is never sent.
reset()
HELD.add(S1)
_real_live = npc_scene.live
npc_scene.live = lambda: {"a": {"cid": S4}, "b": {"cid": C1}}
try:
    locs = stage(here=(M, P_M, S1, S4))
    sent = so.send_out(conn, FORT, ROOM, [M], locs, BASE + 310, PID)
    check("S3d a soul in a parley (S1) or the live scene (S4) stays; his "
          "page, who is free, goes",
          {s["cid"] for s in sent} == {P_M} and locs[S1] == ROOM
          and locs[S4] == ROOM, f"{sent}")
finally:
    npc_scene.live = _real_live

# S2f: the orchestrator's gate — household servants only from PRIVATE rooms.
# The attendants are the commander's own and leave wherever they stand.
reset()
so.SERVANTS_ONLY_IN_PRIVATE_ROOMS = True
try:
    locs = {PID: LANDING, M: LANDING, H_L: LANDING, P_M: LANDING, S1: LANDING,
            L: LANDING}
    sent = so.send_out(conn, FORT, LANDING, [M], locs, BASE + 320, PID)
    check("S2f gate on, a PUBLIC room: his page goes, the servant stays",
          {s["cid"] for s in sent} == {P_M} and locs[S1] == LANDING,
          f"{sent}")
    reset()
    locs = stage(here=(M, P_M, S1))
    sent = so.send_out(conn, FORT, ROOM, [M], locs, BASE + 330, PID)
    check("S2g gate on, a PRIVATE room: both go",
          {s["cid"] for s in sent} == {P_M, S1}, f"{sent}")
finally:
    so.SERVANTS_ONLY_IN_PRIVATE_ROOMS = False

# ============================================================================
# S4: the player is never moved, sent, or made a commander
# ============================================================================
reset()
locs = stage(here=(S1,))
if PLAYER_PAGE:
    locs[PLAYER_PAGE] = ROOM
sent = so.send_out(conn, FORT, ROOM, [PID], locs, BASE + 400, PID)
check("S4c the player as a 'commander': nobody is sent, nobody moves",
      sent == [] and locs[PID] == ROOM and locs[S1] == ROOM
      and (not PLAYER_PAGE or locs[PLAYER_PAGE] == ROOM), f"{sent}")
locs = stage(here=(L, H_L))
sent = so.send_out(conn, FORT, ROOM, [PID, L], locs, BASE + 410, PID)
check("S4d ...a noble who is a commander beside him still sends hers; he "
      "stays", [s["cid"] for s in sent] == [H_L] and locs[PID] == ROOM)

# ============================================================================
# S6: private_release — send out, then the sight roll
# ============================================================================
member_L = next(m for m in ROSTER if m["cid"] == L)


def private_release(now_min, here, decision_extra=None, actor=L, member=None,
                    start=ROOM):
    member = member or member_L
    locs_ = {PID: start}
    for c in here:
        locs_[c] = start
    locs_[actor] = start
    set_clock(now_min)
    ctx = ie._snapshot_context(conn, FORT, member, ROSTER, locs_, PID, now_min)
    dec = {"intent": "private_release", "target": None, "doing": "",
           "again_min": 30}
    dec.update(decision_extra or {})
    ev_ = []
    applied = ie._execute(conn, FORT, ctx, dec, locs_, PID, ev_)
    return applied, dec, locs_, ev_


_odds = []
for _k in ("bright", "dim", "dark", "pitch"):
    LEVEL[0] = _k
    _odds.append(so.sight_chance(conn, ROOM, BASE))
check("S6a the sight odds are the light's own table: bright > dim > dark > "
      "pitch",
      _odds == [sneak_state.SIGHT_BY_LEVEL[k]
                for k in ("bright", "dim", "dark", "pitch")]
      and _odds == sorted(_odds, reverse=True) and len(set(_odds)) == 4,
      f"{_odds}")
check("S6b a sleeper's odds are nil", so.sight_chance(
    conn, ROOM, BASE, {"asleep": True}, X) == 0.0)

reset()
ASLEEP.add(SZ)
LEVEL[0], FORCE[0] = "bright", 0.5
t1 = BASE + 500
applied, dec, locs, ev = private_release(t1, (H_L, S1, X, SZ))
check("S6c the private hour is taken (the fill, as ever)",
      applied == "private_release:30m", applied)
check("S6d her own handmaid and a household servant were sent out first",
      locs[H_L] in ADJ and locs[S1] in ADJ and locs[X] == ROOM
      and locs[SZ] == ROOM and locs[PID] == ROOM,
      f"{[(NAME[c], locs[c]) for c in (H_L, S1, X, SZ)]}")
check("S6e a stranger awake in a BRIGHT room sees it, and remembers it "
      "first-hand",
      len(mems(X, "mem_sawprivate_")) == 1
      and NAME[L] in mems(X, "mem_sawprivate_")[0], f"{mems(X, 'mem_sawprivate_')}")
check("S6f ...the soul knows she was seen, and by whom",
      len(mems(L, "mem_wasseen_")) == 1
      and NAME[X] in mems(L, "mem_wasseen_")[0], f"{mems(L, 'mem_wasseen_')}")
_hm = mem_at(H_L, "mem_sentout_", t1)
check("S6l her handmaid remembers being sent out, and that her lady was "
      "left ALONE (nobody named: nobody was with her)",
      len(_hm) == 1 and NAME[L] in _hm[0] and "alone" in _hm[0]
      and " with " not in _hm[0], f"{_hm}")
check("S6g a sleeper never sees; nor does the sent-out handmaid",
      not mems(SZ, "mem_sawprivate_") and not mems(H_L, "mem_sawprivate_"))
check("S6h the chronicle line names the REAL room, not a bedchamber",
      so.the(ROOMS[ROOM]) in dec["doing"]
      and "bedchamber" not in dec["doing"], dec["doing"])
check("S6i the fill stands: last_intimacy_min stamped",
      rows("MATCH (c:Character {id: $c}) RETURN c.last_intimacy_min",
           {"c": L})[0][0] == t1)

reset()
LEVEL[0], FORCE[0] = "dark", 0.5
t2 = BASE + 700
applied, dec, locs, ev = private_release(t2, (H_L, X))
check("S6j the SAME stranger in a DARK room, same roll: not seen — no memory "
      "of it, none of being seen",
      applied == "private_release:30m"
      and len(mems(X, "mem_sawprivate_")) == 1      # only the bright one
      and len(mems(L, "mem_wasseen_")) == 1, f"{applied}")
LEVEL[0], FORCE[0] = "dim", 0.5
t3 = BASE + 900
reset()
LEVEL[0], FORCE[0] = "dim", 0.5
applied, dec, locs, ev = private_release(t3, (X,))
check("S6k a dim room (0.75): the same roll of 0.5 sees",
      len(mems(X, "mem_sawprivate_")) == 2, f"{mems(X, 'mem_sawprivate_')}")

# ============================================================================
# S7: private_release with a `resolve` — walk first, act on arrival
# ============================================================================
reset()
member_M = next(m for m in ROSTER if m["cid"] == M)
LEVEL[0], FORCE[0] = "bright", 0.5
t4 = BASE + 1100
before = rows("MATCH (c:Character {id: $c}) RETURN c.last_intimacy_min",
              {"c": M})[0][0]
locs = {PID: ROOM, M: ROOM_B, P_M: LANDING, C2: LANDING}
set_clock(t4)
ctx = ie._snapshot_context(conn, FORT, member_M, ROSTER, locs, PID, t4)
dec = {"intent": "private_release", "target": None, "doing": "",
       "again_min": 30,
       "resolve": {"place": ROOMS[LANDING], "here": False,
                   "room_id": LANDING, "minutes": 30, "because": "privacy"}}
ev = []
applied = ie._execute(conn, FORT, ctx, dec, locs, PID, ev)
g = ie._note(M).get("goto") or {}
check("S7a she is sent walking, not released where she stands",
      applied == "private_release:walk" and g.get("purpose")
      == "private_release" and g.get("dest") == LANDING, f"{applied} {g}")
check("S7b nothing is taken on the road: no stamp, no sight roll, nobody "
      "sent out yet",
      rows("MATCH (c:Character {id: $c}) RETURN c.last_intimacy_min",
           {"c": M})[0][0] == before
      and locs[P_M] == LANDING and not mems(C2, "mem_sawprivate_")
      and not mems(M, "mem_wasseen_"))
check("S7c the chronicle line names the place she is walking to",
      so.the(ROOMS[LANDING]) in dec["doing"], dec["doing"])
arrived_at = None
for k in range(1, 8):
    ie._pulse_tick["n"] += 1
    ie._advance_gotos(conn, FORT, locs, ROSTER, PID, ev, t4 + k)
    if locs[M] == LANDING and not (ie._note(M).get("goto")):
        arrived_at = t4 + k
        break
check("S7d she arrives (the walk is real: two steps through the door graph)",
      arrived_at is not None and arrived_at >= t4 + 2, f"{arrived_at}")
check("S7e on ARRIVAL the hour is taken: last_intimacy_min stamped there",
      arrived_at is not None and rows(
          "MATCH (c:Character {id: $c}) RETURN c.last_intimacy_min",
          {"c": M})[0][0] == arrived_at)
check("S7f ...her page there was sent out first, the stranger who stayed in "
      "the bright room saw",
      locs[P_M] != LANDING and locs[C2] == LANDING
      and len(mems(C2, "mem_sawprivate_")) == 1
      and len(mems(M, "mem_wasseen_")) == 1)
check("S7g ...and she remembers having gone there for it",
      any("took a private hour" in t for t in mems(M, "mem_will_")),
      f"{mems(M, 'mem_will_')}")

# ============================================================================
# S1 (date_open wiring) and S5 (proposition wiring)
# ============================================================================
reset()
ARC = {"id": "arc_probe_sendout", "state": "active", "courter": L,
       "courtee": M,
       "detail": {"next_date_min": 0, "dates": 0,
                  "courter_name": NAME[L], "courtee_name": NAME[M]}}
_real = (re_.arc_for_pair, re_._save_detail, re_._pair_barred)
re_.arc_for_pair = lambda conn_, a_, b_: ARC
re_._save_detail = lambda conn_, arc_: None
re_._pair_barred = lambda conn_, a_, b_: False
try:
    locs = stage(here=(L, M, H_L, P_M))
    dressing = re_.date_open(conn, {"cid": L, "name": NAME[L]},
                             {"cid": M, "name": NAME[M]}, BASE + 1300,
                             locations=locs, fort_id=FORT, room=ROOM)
    check("S1k date_open: the date is dressed AND the pair's people are "
          "already out before the scene would read the room",
          bool(dressing) and locs[H_L] in ADJ and locs[P_M] in ADJ
          and len(mem_at(H_L, "mem_sentout_", BASE + 1300)) == 1
          and NAME[M] in mem_at(H_L, "mem_sentout_", BASE + 1300)[0],
          f"{dressing is not None}")
    reset()
    ARC["detail"]["next_date_min"] = 0
    locs = stage(here=(L, M, H_L, P_M))
    dressing = re_.date_open(conn, {"cid": L, "name": NAME[L]},
                             {"cid": M, "name": NAME[M]}, BASE + 1400)
    check("S1l date_open with no room handed (a probe's call): the dressing "
          "alone, nobody moves", bool(dressing) and locs[H_L] == ROOM)
    reset()
    ARC["detail"]["next_date_min"] = BASE + 99999      # not the moment
    locs = stage(here=(L, M, H_L))
    dressing = re_.date_open(conn, {"cid": L, "name": NAME[L]},
                             {"cid": M, "name": NAME[M]}, BASE + 1500,
                             locations=locs, fort_id=FORT, room=ROOM)
    check("S1m not the date's hour: an ordinary talk, and nobody is sent out",
          dressing is None and locs[H_L] == ROOM)
finally:
    re_.arc_for_pair, re_._save_detail, re_._pair_barred = _real

reset()
SNAP = []


def _fake_open(conn_, fort_, a_, b_, room_, now_, **kw):
    SNAP.append(dict(kw.get("locations") or {}))
    return True


_real_open = npc_scene.open_scene
npc_scene.open_scene = _fake_open
_rv, _ae = ie._realm_has_voice, ie._accost_enrich
ie._realm_has_voice = lambda: True
ie._accost_enrich = lambda conn_, cid: True
try:
    locs = stage(here=(L, M, H_L, P_M, S1))
    dec = {"opening": None, "doing": ""}
    res = ie._propose_intimacy(conn, FORT, L, NAME[L],
                               {"cid": M, "name": NAME[M]}, dec, locs,
                               BASE + 1600, player_id=PID, events=[])
    check("S5a a proposition scene: the pair's people are out BEFORE "
          "open_scene is called",
          res == "seek_intimacy:asked" and len(SNAP) == 1
          and SNAP[0].get(H_L) in ADJ and SNAP[0].get(P_M) in ADJ
          and SNAP[0].get(S1) in ADJ and SNAP[0].get(L) == ROOM,
          f"{res} {SNAP}")
    check("S5b ...and each remembers whom her master was left with",
          any(NAME[M] in t for t in mems(H_L, "mem_sentout_")), "")
    # the hunt that ends in the same proposition scene
    reset()
    del SNAP[:]
    locs = stage(here=(L, M, H_L, P_M))
    s_ = {"t_cid": M, "t_name": NAME[M], "is_player": False,
          "hostile": False, "tone": "proposition", "opening": None,
          "why": "wanted them"}
    res = ie._finish_found(conn, FORT, L, NAME[L], s_, locs, ROSTER, PID, [],
                           BASE + 1700)
    check("S5c the hunt's end in a proposition: the pair's people are out "
          "before open_scene (the same door)",
          res == "seek:found" and len(SNAP) == 1
          and SNAP[0].get(H_L) in ADJ and SNAP[0].get(P_M) in ADJ,
          f"{res} {SNAP}")
    # ...and when the keep already converses, nobody is sent for a scene that
    # will not open.
    reset()
    del SNAP[:]
    _real_live = npc_scene.live
    npc_scene.live = lambda: {"a": {"cid": X}, "b": {"cid": C1}}
    try:
        locs = stage(here=(L, M, H_L, P_M))
        ie._finish_found(conn, FORT, L, NAME[L], dict(s_), locs, ROSTER, PID,
                         [], BASE + 1800)
        check("S5d the keep already converses: nobody is sent out for a "
              "scene that is deferred", locs[H_L] == ROOM and locs[P_M] == ROOM)
    finally:
        npc_scene.live = _real_live
finally:
    npc_scene.open_scene = _real_open
    ie._realm_has_voice, ie._accost_enrich = _rv, _ae

# ============================================================================
# S8: the vampire prey picker — an unknown birth date is a minor
# ============================================================================
reset()
# Three souls the G3 guard (db/vampire_balance: weak or wounded prey is passed
# over) does not already refuse — or the check would pass for the wrong reason.
from db import vampire_balance  # noqa: E402
_t_night = BASE - 12 * 60 + 2 * 60
_unfit = vampire_balance.unfit_prey(conn, officers + servants, _t_night)
_fit = [c for c in officers + servants if c not in _unfit]
assert len(_fit) >= 3, f"three fit souls ({len(_fit)}; unfit {_unfit})"
V, A_unknown, B_known = _fit[0], _fit[1], _fit[2]


def _mem(cid, dob, age):
    return {"cid": cid, "name": NAME[cid], "role_key": None, "rank": "low",
            "gender": "", "traits": set(), "is_placeholder": False,
            "age": age, "roles": [], "dob": dob}


R2 = [_mem(V, datetime.date(1030, 1, 1), 36),
      _mem(A_unknown, None, 30),              # roster's default age: thirty
      _mem(B_known, datetime.date(1030, 1, 1), 36)]
ASLEEP.update({A_unknown, B_known})
nightmin = _t_night
locs = {V: ROOM, A_unknown: ROOM, B_known: ROOM, PID: ROOM_B}
got = ie._pick_prey(conn, V, locs, R2, PID, nightmin, reckless=True,
                    stalk=False)
print(f"  [S8] unfit={_unfit}, picked={got}")
check("S8a with no date of birth a sleeper is NOT prey (the roster's "
      "thirty is a default, not an age); the one with a birthday is",
      bool(got) and got["cid"] == B_known, f"{got}")
R3 = [_mem(V, datetime.date(1030, 1, 1), 36), _mem(A_unknown, None, 30)]
got = ie._pick_prey(conn, V, {V: ROOM, A_unknown: ROOM, PID: ROOM_B}, R3,
                    PID, nightmin, reckless=True, stalk=False)
check("S8b ...and alone she is nobody's prey at all", got is None, f"{got}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("FAILED:", f)
sys.exit(1 if FAILED else 0)
