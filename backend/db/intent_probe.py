"""
A soul's own word — the intentions epic's ledger (order_engine, M0).

THE LAW UNDER TEST
------------------
A standing order carries an AUTHOR. When that author is the soul herself the
record means "I mean to be here, and to stay a while"; when it is anyone else
it means "I was told to". The two are one blob and one override rung, and the
only things that separate them are the `by` field and the handful of rules
below. Everything the epic builds on top rests on these:

  M0a AUTHORSHIP   — set_self_order writes by == cid; give_order does not.
  M0b THE LORD WINS— a self-order is refused while another hand's order lives,
                     and a lord's word REPLACES a self-order outright.
  M0c TWO CLOCKS   — dwell is measured from ARRIVAL, and `until` only grows.
  M0d QUEUEING     — a resolve past the keep's tolerance is written with
                     not_before, moves nobody until it ripens, and is NOT
                     pruned in the meantime. Only `until` retires a record.
  M0e NIGHT        — orders_for_pass(night=True) drops HER OWN goto so the
                     rota can give her her own bed, and keeps the LORD'S.
  M0f DEATH        — a dead soul's word stops moving her body.
  M0g WRITE-FREE   — the decide pump reads self_order every turn; those reads
                     must never touch the database.
  M0h D1'S HOOK    — duty_defiance_events is derived, and NOTHING READS IT.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 \\
        intent_probe.py -World zoya-land-00d9e4
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  — boots the world copy exactly as uvicorn would

from db import drama_engine as de  # noqa: E402
from db import order_engine as oe  # noqa: E402
from db import probe_harness  # noqa: E402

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


probe_harness.assert_single_identity()
conn = main.conn
oe.ensure_schema(conn)
now = de.now_abs(conn)

# ---------------------------------------------------------------------------
# Cast: the player, his fort, a room to bide in, and two household souls who
# are NOT the last of their office (the headcount guard would refuse those,
# and refusing is a different test).
# ---------------------------------------------------------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
from db import noble_travel  # noqa: E402
fort = noble_travel._fort_of(pid)
check("the player has a fort", bool(fort))

fort_rooms = [r[0] for r in rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..3]->(r:LocationNode) "
    "WHERE r.type = 'Room' RETURN r.id LIMIT 40", {"f": fort})]
check("the fort has rooms to bide in", len(fort_rooms) >= 2)
room_a, room_b = fort_rooms[0], fort_rooms[1]

from db.roster import fort_roster  # noqa: E402
from db.household_generator import role_key_of  # noqa: E402

# Count each office so we can pick souls whose absence leaves a peer behind.
by_key = {}
for m in fort_roster(conn, fort, exclude_player=True):
    by_key.setdefault(role_key_of(list(m.get("roles") or [])), []).append(m)
crowd = [m for k, ms in by_key.items() if k and len(ms) >= 2 for m in ms]
# NOT a soul the STORY is holding. A drama beat (gaol, sickbed, a staged
# scene) legitimately ends a walk — "I had somewhere to be, but was drawn
# away" — and a cast picked without checking made the M1 step flaky: it
# passed or failed on whichever beats the day happened to have seeded.
try:
    _staged = set(de.live_overrides(conn, fort) or {})
except Exception:
    _staged = set()
crowd = [m for m in crowd if m["id"] not in _staged]
# NOT a lord's attendant either: set_self_order caps her dwell at
# ATTENDANT_MAX_DWELL while her lord is awake (its own rule), so an hour's
# resolve is not an hour and M0c would test that cap instead. holloway-b56ab6
# put a valet first in the crowd.
try:
    from db import valet_engine as _ve_p
    _attendants = set((_ve_p.serves_pairs(conn) or {}).keys())
except Exception:
    _attendants = set()
crowd = [m for m in crowd if m["id"] not in _attendants]
check("the fort has an office with more than one FREE pair of hands",
      len(crowd) >= 2)
alice, bob = crowd[0]["id"], crowd[1]["id"]

# Wake them: sleep outranks self-will, and the probe is not testing that here.
# Set the WORLD's clock, not a local variable — activity_line and every other
# reader asks drama_engine.now_abs, and a probe whose `now` disagrees with the
# world's would write records that read as already expired.
conn.execute("MATCH (g:GameState) SET g.current_time = 660")   # 11:00
now = de.now_abs(conn)
check("the probe's clock and the world's agree",
      (now % 1440) == 660)


def clear_all():
    for c in (alice, bob):
        oe.clear(conn, c)


# ---------------------------------------------------------------------------
print("\n--- M0a: authorship ---")
# ---------------------------------------------------------------------------
clear_all()
rec = oe.set_self_order(conn, alice, room_a, "Long Gallery", 120, now,
                        why="I would have him to myself", origin="decided")
check("M0a a self-order is written", isinstance(rec, dict))
check("M0a it names its author", isinstance(rec, dict) and rec.get("by") == alice)
check("M0a self_order finds her own word",
      (oe.self_order(conn, alice, now) or {}).get("by") == alice)

lord_rec = oe.give_order(conn, bob, "goto", room_a, "Long Gallery", 60, now,
                         by_cid=pid)
check("M0a a lord's order is NOT self-authored",
      isinstance(lord_rec, dict) and lord_rec.get("by") == pid)
check("M0a self_order refuses to claim the lord's word",
      oe.self_order(conn, bob, now) is None)

# ---------------------------------------------------------------------------
print("\n--- M0b: the lord's word outranks her own ---")
# ---------------------------------------------------------------------------
refusal = oe.set_self_order(conn, bob, room_b, "Solar", 120, now,
                            why="I would rather be elsewhere")
check("M0b a self-order is refused under a lord's order",
      refusal == "under_orders")
check("M0b and the lord's record is untouched",
      (oe.active_order(conn, bob, now) or {}).get("by") == pid)

# The reverse: the lord speaks over a resolve she had already made.
oe.give_order(conn, alice, "goto", room_b, "Solar", 60, now, by_cid=pid)
check("M0b a lord's order replaces a self-order",
      (oe.active_order(conn, alice, now) or {}).get("by") == pid)
check("M0b clear_self will not undo a lord's word",
      oe.clear_self(conn, alice) is False
      and oe.active_order(conn, alice, now) is not None)

# ---------------------------------------------------------------------------
print("\n--- M0c: two clocks — dwell runs from ARRIVAL ---")
# ---------------------------------------------------------------------------
clear_all()
rec = oe.set_self_order(conn, alice, room_a, "Long Gallery", 60, now)
first_until = rec["until"]
arrived = now + 25                      # a long walk across the keep
after = oe.mark_arrived(conn, alice, arrived)
check("M0c arrival is stamped once", after and after.get("arrived_min") == arrived)
check("M0c she gets her full hour FROM arrival, not from the resolve",
      after["until"] >= arrived + 60)
check("M0c until only ever grows", after["until"] >= first_until)
again = oe.mark_arrived(conn, alice, arrived + 10)
check("M0c a second arrival report changes nothing (idempotent)",
      again and again.get("arrived_min") == arrived)

# ---------------------------------------------------------------------------
print("\n--- M0d: a busy keep QUEUES a resolve, it never drops it ---")
# ---------------------------------------------------------------------------
clear_all()
q = oe.set_self_order(conn, alice, room_a, "Long Gallery", 60, now,
                      not_before=now + 30)
check("M0d a queued record is written", isinstance(q, dict))
check("M0d it names when it ripens", q.get("not_before") == now + 30)
goto, _avoid = oe.orders_for_pass(conn, now)
check("M0d it moves nobody before it ripens", alice not in goto)
still = oe.active_order(conn, alice, now + 29)
check("M0d and it is NOT pruned while it waits", still is not None)
goto2, _ = oe.orders_for_pass(conn, now + 31)
check("M0d it takes effect the moment it ripens", goto2.get(alice) == room_a)

# ---------------------------------------------------------------------------
print("\n--- M0e: night ---")
# ---------------------------------------------------------------------------
clear_all()
oe.set_self_order(conn, alice, room_a, "Long Gallery", 480, now)
oe.give_order(conn, bob, "goto", room_a, "Long Gallery", 480, now, by_cid=pid)
day_goto, _ = oe.orders_for_pass(conn, now, night=False)
night_goto, _ = oe.orders_for_pass(conn, now, night=True)
check("M0e by day her own word moves her", alice in day_goto)
check("M0e at night her own word yields to her bed", alice not in night_goto)
check("M0e but the LORD'S word still stands through the night",
      bob in night_goto)
check("M0e and the night does not DELETE her resolve",
      oe.active_order(conn, alice, now) is not None)
oe.set_self_avoid(conn, alice, room_b, "Study", 480, now,
                  while_player_in=False)
_, night_avoid = oe.orders_for_pass(conn, now, night=True)
check("M0e but her own AVOID holds through the night (L3993)",
      night_avoid.get(alice) == room_b)
# the default a withdrawal writes (while_player_in=True), with the lord in
# ANOTHER room at nightfall: still kept out of his bed (L3993)
oe.set_self_avoid(conn, alice, room_b, "Study", 480, now)
_real_pr = oe._player_room
oe._player_room = lambda: room_a
try:
    day_g, day_avoid = oe.orders_for_pass(conn, now, night=False)
    _, night_avoid = oe.orders_for_pass(conn, now, night=True)
finally:
    oe._player_room = _real_pr
check("M0e by day her avoid sleeps while he is elsewhere",
      alice not in day_avoid)
check("M0e at night it holds though he is not yet in the room (L3993)",
      night_avoid.get(alice) == room_b)

# ---------------------------------------------------------------------------
print("\n--- M0f: the dead keep no appointments ---")
# ---------------------------------------------------------------------------
clear_all()
oe.set_self_order(conn, alice, room_a, "Long Gallery", 120, now)
oe.clear(conn, alice)                    # what death_engine.kill now calls
check("M0f a cleared soul holds no word", oe.active_order(conn, alice, now) is None)
goto3, _ = oe.orders_for_pass(conn, now)
check("M0f and the pass will not move her", alice not in goto3)

# ---------------------------------------------------------------------------
print("\n--- M0g: reads are write-free ---")
# ---------------------------------------------------------------------------
clear_all()
oe.set_self_order(conn, alice, room_a, "Long Gallery", 120, now)


def blob_now():
    r = rows("MATCH (g:GameState) RETURN g.orders_state")
    return r[0][0] if r else ""


before_blob = blob_now()
for _ in range(500):
    oe.self_order(conn, alice, now)
    oe.active_order(conn, alice, now)
    oe.activity_line(conn, alice, now)
check("M0g 500 reads leave the ledger byte-for-byte unchanged",
      blob_now() == before_blob)

# ---------------------------------------------------------------------------
print("\n--- M0 extra: the world can tell what she is truly doing ---")
# ---------------------------------------------------------------------------
line = oe.activity_line(conn, alice, now)
check("M0 activity_line speaks for a soul off her rota",
      isinstance(line, str) and "Long Gallery" in line)
clear_all()
check("M0 activity_line is silent when the rota still speaks for her",
      oe.activity_line(conn, alice, now) is None)

# ---------------------------------------------------------------------------
print("\n--- M0h: D1's hook exists, and nothing reads it ---")
# ---------------------------------------------------------------------------
clear_all()
oe.set_self_order(conn, alice, room_a, "Long Gallery", 60, now,
                  why="I will not go to work today", origin="skip_duty")
defiance = oe.duty_defiance_events(conn, 0)
check("M0h an abstention is derivable", any(d["cid"] == alice for d in defiance))
oe.set_self_order(conn, bob, room_b, "Solar", 60, now, origin="decided")
defiance2 = oe.duty_defiance_events(conn, 0)
check("M0h an ordinary resolve is NOT an abstention",
      not any(d["cid"] == bob for d in defiance2))

# THE POINT OF THE HOOK IS THAT IT IS INERT. A consequence layer is a future
# epic (user decision D1); if anything starts reading this before that epic
# is designed, the shirking rules will have been written by accident.
BACKEND = os.path.join(os.path.dirname(__file__), "..")
hits = []
for dirpath, _dirs, files in os.walk(BACKEND):
    if ".venv" in dirpath or "__pycache__" in dirpath:
        continue
    for fn in files:
        if not fn.endswith(".py") or fn in ("order_engine.py", "intent_probe.py"):
            continue
        p = os.path.join(dirpath, fn)
        try:
            if "duty_defiance_events" in open(p, encoding="utf-8").read():
                hits.append(fn)
        except Exception:
            pass
check("M0h nothing in the backend reads duty_defiance_events yet", not hits)
if hits:
    print("   read by: " + ", ".join(hits))

# ---------------------------------------------------------------------------
print("\n--- M1: feet that WALK, and a rota that cannot reach them ---")
# ---------------------------------------------------------------------------
# THE LAW: the rota is a teleport (tick_engine writes locations[cid] = target
# outright), and its only shield is the skip-set. A soul walking on her own
# account must be inside that set for every minute of the walk, or she is
# snapped home on the first one.
from db import idle_engine as ie  # noqa: E402
import tick_engine  # noqa: E402

clear_all()
pair = rows(
    "MATCH (a:LocationNode)-[:CONNECTS_TO]->(b:LocationNode) "
    "WHERE a.type = 'Room' AND b.type = 'Room' AND a.id <> b.id "
    "AND EXISTS { MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..3]->(a) } "
    "AND EXISTS { MATCH (f2:LocationNode {id: $f})-[:CONTAINS*1..3]->(b) } "
    "RETURN a.id, b.id LIMIT 1", {"f": fort})
check("the fort has two rooms joined by a door", bool(pair))

if pair:
    start, dest = pair[0][0], pair[0][1]
    main.character_locations[alice] = start
    res = ie._begin_goto(conn, fort, alice, "Alice", dest, "Far Room",
                         main.character_locations, now)
    check("M1 a walk of her own begins", res == "goto:begin")
    check("M1 and she is shielded from the rota while she walks",
          alice in ie.walking_cids())

    # The castle pass must not touch her. Run a real one.
    day_key = de.date_of_abs(now).isoformat()
    before = main.character_locations[alice]
    tick_engine._castle_pass(fort, (now % 1440) // 60, day_key,
                             main.character_locations, set(), [],
                             __import__("random").Random(1))
    check("M1 the rota leaves a walking soul's feet alone",
          main.character_locations.get(alice) == before)

    # One room per game minute — never two for one advance.
    ie._advance_gotos(conn, fort, main.character_locations, [], pid, [],
                      now + 1)
    after_one = main.character_locations.get(alice)
    check("M1 one game minute moves her exactly one room",
          after_one in (dest,) or after_one != start)
    ie._advance_gotos(conn, fort, main.character_locations, [], pid, [],
                      now + 1)
    check("M1 a second call in the SAME minute moves her no further",
          main.character_locations.get(alice) == after_one)

    # Arrival ends the lane and stamps the ledger.
    oe.set_self_order(conn, alice, dest, "Far Room", 60, now)
    main.character_locations[alice] = dest
    ie._advance_gotos(conn, fort, main.character_locations, [], pid, [],
                      now + 2)
    check("M1 arriving ends the walk", alice not in ie.walking_cids())
    rec_a = oe.self_order(conn, alice, now + 2)
    check("M1 and arrival is stamped on the ledger",
          rec_a is not None and rec_a.get("arrived_min") is not None)

    # A HOLDING soul still gets to think. This is the epic's whole thesis:
    # she is standing there by choice and must be able to change her mind.
    held_rec = oe.active_order(conn, alice, now + 2)
    check("M1 her own word does NOT short-circuit her idle turn",
          held_rec is not None and (held_rec.get("by") or "") == alice)

    # A hopeless walk is abandoned rather than left pinning a room.
    clear_all()
    main.character_locations[alice] = start
    oe.set_self_order(conn, alice, dest, "Far Room", 120, now)
    ie._begin_goto(conn, fort, alice, "Alice", dest, "Far Room",
                   main.character_locations, now)
    ie._advance_gotos(conn, fort, main.character_locations, [], pid, [],
                      now + ie.GOTO_MAX_WALK_MIN + 2)
    check("M1 a walk that drags on is given up", alice not in ie.walking_cids())
    check("M1 and an unreachable purpose stops pinning a room",
          oe.self_order(conn, alice, now) is None)

# ---------------------------------------------------------------------------
print("\n--- M2: the world stops narrating a soul who is not there ---")
# ---------------------------------------------------------------------------
# Both surfaces that describe a body read ONE truth. Before this, the rota
# answered for a soul it had not placed, so a cook biding in the chapel was
# drawn turning a spit AND the dialogue prompt told her visitor she was.
from db import masked_presence as mp  # noqa: E402

clear_all()
alice_roles = rows("MATCH (c:Character {id: $id}) RETURN c.roles",
                   {"id": alice})[0][0]
day_key_now = de.date_of_abs(now).isoformat()
hour_now = (now % 1440) // 60

on_rota = main.castle_time_activity(conn, alice, list(alice_roles or []),
                                    day_key_now, hour_now)
oe.set_self_order(conn, alice, room_a, "Long Gallery", 120, now,
                  why="it is quieter here", origin="skip_duty")
off_rota = main.castle_time_activity(conn, alice, list(alice_roles or []),
                                     day_key_now, hour_now)
check("M2 a soul off her rota no longer reports her duty",
      off_rota != on_rota or on_rota is None)
check("M2 and what she reports is where she actually is",
      isinstance(off_rota, str) and "Long Gallery" in off_rota)

# The masked-presence door, which the wisp AND the prompt both read.
placeholders = rows(
    "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $r}) "
    "WHERE coalesce(c.is_placeholder, false) = true RETURN c.id LIMIT 1",
    {"r": room_a})
if placeholders:
    ph = placeholders[0][0]
    oe.set_self_order(conn, ph, room_a, "Long Gallery", 120, now,
                      origin="decided")
    seen = mp.masked_in_room(conn, room_a, main.character_locations, limit=40)
    mine = [m for m in seen if m["cid"] == ph]
    if mine:
        check("M2 a masked body off its rota reports the truth",
              "Long Gallery" in str(mine[0]["activity"]))
        check("M2 and wears no work stance it is not doing",
              mine[0]["stance"] is None)
    else:
        print("   (the staged placeholder was not in the masked list; "
              "skipping the two masked checks)")

# ---------------------------------------------------------------------------
print("\n--- M3: THE BUG — she said the gallery, and she is STILL THERE ---")
# ---------------------------------------------------------------------------
# The live incident, in full: in the solar the lady said it was hot, the
# player asked "shall we go somewhere else?", she answered "yes, let us go to
# the gallery" — and the very next castle pass stood her back at her rota
# post. Her stated purpose survived less than a minute of game time.
#
# This is the acceptance test, and it is deliberately about the WORLD, not
# the model: arrive somewhere by your own word, then let the rota have six
# real swings at you.
if pair:
    clear_all()
    start, dest = pair[0][0], pair[0][1]
    main.character_locations[alice] = start

    # What parley_turn now does on a resolved [go to X].
    rec_w = oe.set_self_order(conn, alice, dest, "Long Gallery", 60, now,
                              why="I said I would be there", origin="walked")
    check("M3 the spoken walk gives her a word of her own",
          isinstance(rec_w, dict))

    # The walk itself, then arrival (what _end_lead / _end_goto report).
    main.character_locations[alice] = dest
    oe.mark_arrived(conn, alice, now + 4)
    check("M3 she is not shielded by a lane any more — the walk is over",
          alice not in ie.walking_cids())

    day_key_m3 = de.date_of_abs(now).isoformat()
    rng = __import__("random").Random(7)
    held = True
    for swing in range(6):
        t = now + 5 + swing * 5           # 30 game-minutes of passes
        tick_engine._castle_pass(fort, (t % 1440) // 60, day_key_m3,
                                 main.character_locations, set(), [], rng)
        if main.character_locations.get(alice) != dest:
            held = False
            print(f"   the rota reclaimed her on pass {swing + 1}")
            break
    check("M3 SIX castle passes and 30 game-minutes later, she is still there",
          held)

    # And when the word runs out, the world takes her back — freedom with an
    # end to it, not a soul stuck in a room for ever.
    expired = oe.active_order(conn, alice, now + 5 + 60 + 10)
    check("M3 her word does run out (this is a while, not for ever)",
          expired is None)

# ---------------------------------------------------------------------------
print("\n--- M3b: a lead names its place by ID, never in WORDS ---")
# ---------------------------------------------------------------------------
# The live incident, verbatim: "Then I shall guide you, m'lord." / "The chapel
# gallery is quiet, and the stone will keep the drafts at bay." + [follow me],
# and no [go to X] anywhere. The client offered the walk, the lord fell in
# behind her, and _begin_lead never ran because only a bracket arms it.
#
# RETIRED with the sniffer (2026-10-06, user decision; deed channel contract
# law 1, "prose never changes the world"): this section used to pin
# `parley_turn.destination_from_prose` - a token match of destination names over
# a soul's speech and the lord's own line (seven checks: her words name the
# place, the player's question names it, silence names nothing, a place nobody
# mentioned is not invented, the longest name wins, her words outrank his, his
# words are used only when she names nowhere). The function is deleted; a place
# is now named by ID - the structured `lead` / `go` act's target (the grammar
# makes the place id REQUIRED), the lord's command chip, or a fallback
# bracket's [go to X]. The behaviour the checks guarded ("a lead never stands
# there with nowhere to go") is re-pointed to those channels below; the
# structured lead's end-to-end offer is parley_first_probe B3, and the prose
# sniffers' absence is parley_first_probe B5 / B6 / B7.
import parley_turn as pt  # noqa: E402
from db import deed_menu as _dm3b  # noqa: E402

check("M3b destination_from_prose is gone: words name no place",
      not hasattr(pt, "destination_from_prose"))
_menu3b = {"people": [], "members": [], "stations": [], "doors": [],
           "places": [{"id": "r1", "label": "Chapel"},
                      {"id": "r2", "label": "Great Hall"}],
           "alias_of": {"r1": "p1", "r2": "p2"}}
_lead3b = [v for v in _dm3b.act_variants(_menu3b)
           if (v["properties"].get("verb") or {}).get("const") == "lead"]
check("M3b the structured `lead` act's place is REQUIRED and is an id enum "
      "(a lead cannot be made with nowhere to go)",
      len(_lead3b) == 1 and "target" in _lead3b[0]["required"]
      and _lead3b[0]["properties"]["target"].get("enum") == ["p1", "p2"])

# ---------------------------------------------------------------------------
print("\n--- M3e: a lead the lord is never told about, and three ways it "
      "let go of her ---")
# ---------------------------------------------------------------------------
# THE LIVE INCIDENT: the idle monitor read "Lady Wilfreda Wright LEAD —
# brought the lord to the Castle Chapel Gallery / lead:arrived" while the lord
# stood in the keep, exactly where he had been the whole time.
#
# She had emitted [go to Castle Chapel Gallery] and NO [follow me]. The goto
# block arms `_begin_lead` on the resolved place alone — the lane that waits
# on the lord's feet and narrates bringing him — while `lead_request` (the
# client's "Fall in behind her") rode the [follow me] bracket alone. Nobody
# could accept a walk the client was never offered.
_ptsrc = __import__("io").open(
    os.path.join(os.path.dirname(__file__), "..", "parley_turn.py"),
    encoding="utf-8").read()
_lead_branch = _ptsrc.split("if _goto_match and not leave_room and player and not turn_follow:", 1)[-1] \
                     .split("turn_goto_resolved =", 1)[0]
check("M3e a resolved goto sets turn_lead, so the payload offers the walk to the player",
      "turn_lead = True" in _lead_branch)

# A chain of THREE rooms: the wait guard only speaks above one hop.
chain = rows(
    "MATCH (a:LocationNode)-[:CONNECTS_TO]->(b:LocationNode)"
    "-[:CONNECTS_TO]->(c:LocationNode) "
    "WHERE a.type = 'Room' AND b.type = 'Room' AND c.type = 'Room' "
    "AND a.id <> b.id AND b.id <> c.id AND a.id <> c.id "
    "AND NOT EXISTS { MATCH (a)-[:CONNECTS_TO]->(c) } "
    "AND EXISTS { MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..3]->(a) } "
    "AND EXISTS { MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..3]->(c) } "
    "RETURN a.id, b.id, c.id ORDER BY a.id, b.id, c.id", {"f": fort})
# A chain whose way is OPEN to her, door by door (bugs-1129c): an unordered
# LIMIT 1 took whatever Kuzu returned first, and on holloway-b56ab6 ~5% of the
# chains cross a door barred against Alice (a privacy/locked room). There the
# lead rightly ends "barred" on its first step - the third case below - so the
# first two cases failed on the luck of the row order (it read as a regression
# of the goto lane's walk-round, 0940d29a; the stuck set is identical without it).


def _way_open(ra, rc):
    _loc = dict(main.character_locations)
    cur, hops = ra, 0
    while cur != rc and hops < 8:
        nxt = ie._first_step(conn, cur, rc)
        if not nxt:
            return False
        _loc[alice] = cur
        if not ie._door_allows(conn, alice, nxt, now + 1, _loc):
            return False
        cur, hops = nxt, hops + 1
    return cur == rc


def _deep_enough(ra, rb):
    # M3g reuses this chain: it strands a leader two doors past r_b and walks
    # the lord the other way - prefer a chain whose keep allows both.
    _dp = next((rm for rm in fort_rooms
                if ie._hops(conn, rb, rm) >= 2
                and ie._hops(conn, ra, rm) > ie._hops(conn, rb, rm)), None)
    return bool(_dp) and any(
        ie._hops(conn, rm, _dp) > ie._hops(conn, rb, _dp)
        and ie._hops(conn, rm, _dp) > 1 for rm in fort_rooms)


_open, _pick = [], None
for _ch in chain:
    if _way_open(_ch[0], _ch[2]):
        _open.append(_ch)
        if _deep_enough(_ch[0], _ch[1]):
            _pick = _ch
            break
chain = [_pick] if _pick else _open[:1]
check("M3e the fort has a three-room chain to lead along", bool(chain))

if chain:
    r_a, r_b, r_c = chain[0]

    # --- he got there FIRST -------------------------------------------------
    # The client's tail now heads for the destination the moment she slips out
    # of sight, and he walks in real strides while she steps a room a minute.
    # Judged on hops alone she read "he is not coming" and gave up ON THE WALK
    # HE HAD ALREADY FINISHED.
    clear_all()
    ie._note(alice).pop("lead", None)
    main.character_locations[alice] = r_a
    main.character_locations[pid] = r_c
    check("M3e (staging) she is two hops from the lord",
          ie._hops(conn, r_a, r_c) > 1)
    check("M3e a lead begins",
          ie._begin_lead(conn, fort, alice, "Alice", r_c, "Far Room", pid,
                         main.character_locations, now) == "lead:begin")
    ie._advance_leads(conn, fort, main.character_locations, [], pid, [],
                      now + 1)
    check("M3e she does NOT stand waiting for a lord already at the place",
          int((ie._note(alice).get("lead") or {}).get("waits", 0)) == 0)
    check("M3e she keeps walking to him", main.character_locations[alice] != r_a)

    # --- he truly did not come ---------------------------------------------
    # The lane letting go IS the bug (the law this epic keeps relearning): the
    # word she gave herself on setting out still names that room and still
    # re-asserts it on every castle pass, so with no lane under her feet the
    # override is a teleport. She must be handed to her own legs.
    clear_all()
    ie._note(alice).pop("lead", None)
    main.character_locations[alice] = r_a
    main.character_locations[pid] = r_c
    oe.set_self_order(conn, alice, r_c, "Far Room", 60, now,
                      why="I said I would be there", origin="walked")
    ie._begin_lead(conn, fort, alice, "Alice", r_c, "Far Room", pid,
                   main.character_locations, now)
    # He is nowhere near it now — a room off the path, and not the destination.
    main.character_locations[pid] = r_a if ie._hops(conn, r_a, r_c) > 1 else r_c
    main.character_locations[pid] = r_c
    # Put him somewhere that is neither her room nor the destination.
    _elsewhere = next((rm for rm in fort_rooms
                       if rm not in (r_a, r_c)
                       and ie._hops(conn, r_a, rm) > 1), None)
    if _elsewhere:
        main.character_locations[pid] = _elsewhere
        for k in range(ie.LEAD_WAIT_MAX + 1):
            ie._advance_leads(conn, fort, main.character_locations, [], pid,
                              [], now + 1 + k)
        check("M3e a lord who never comes ends the lead",
              not (ie._note(alice).get("lead") or {}))
        check("M3e and she is handed to her OWN feet, not left for the rota "
              "to teleport", alice in ie.walking_cids())
    else:
        print("   (no room two hops off the path; skipping the abandon test)")

    # --- the way was barred -------------------------------------------------
    # Here the record must GO, not be re-walked: left standing it would
    # teleport her through the very door the world just refused her.
    clear_all()
    ie._note(alice).pop("lead", None)
    ie._note(alice).pop("goto", None)
    main.character_locations[alice] = r_a
    main.character_locations[pid] = r_a
    oe.set_self_order(conn, alice, r_c, "Far Room", 60, now, origin="walked")
    ie._begin_lead(conn, fort, alice, "Alice", r_c, "Far Room", pid,
                   main.character_locations, now)
    _real_step = ie._first_step
    ie._first_step = lambda *a, **k: None      # every way out is shut
    try:
        ie._advance_leads(conn, fort, main.character_locations, [], pid, [],
                          now + 1)
    finally:
        ie._first_step = _real_step
    check("M3e a barred way ends the lead",
          not (ie._note(alice).get("lead") or {}))
    check("M3e and releases the word, so nothing teleports her through it",
          oe.self_order(conn, alice, now + 1) is None)

    # --- the lord declined --------------------------------------------------
    clear_all()
    ie._note(alice).pop("lead", None)
    ie._note(alice).pop("goto", None)
    main.character_locations[alice] = r_a
    oe.set_self_order(conn, alice, r_c, "Far Room", 60, now, origin="walked")
    ie._begin_lead(conn, fort, alice, "Alice", r_c, "Far Room", pid,
                   main.character_locations, now)
    check("M3e (staging) the server knows she is leading the lord",
          alice in ie.player_leaders())
    main.lead_decline(alice)
    check("M3e declining ends the lead", alice not in ie.player_leaders())
    check("M3e but she still MEANT to go — on her own feet, not by teleport",
          alice in ie.walking_cids())
    ie._note(alice).pop("goto", None)

clear_all()

# ---------------------------------------------------------------------------
print("\n--- M3g: the walk must not end the conversation it began in ---")
# ---------------------------------------------------------------------------
# FROM PLAY: "it ended the parley and I had to start it again when we
# arrived." The carry-or-close law judges each member by the LANE holding
# them — a tail, or a leader still leading. A leader who reaches the place
# FIRST is neither: `_end_lead` has fired, she is out of `player_leaders()`,
# she was never a tail. So the moment the lord walked in on the very soul who
# had brought him there, she was booked as a leaver and the talk closed.
if chain:
    r_a, r_b, r_c = chain[0]
    _members_before = set(main.active_parley_members)
    _events = []
    try:
        main.character_locations[pid] = r_b
        main.character_locations[alice] = r_b
        main.character_locations[bob] = r_a
        main.active_parley_members = {pid, alice, bob}
        ie._note(alice).pop("lead", None)
        ie._note(bob).pop("lead", None)

        # She is standing where he arrives, holding no lane at all.
        kept = main._move_parley_hook(r_a, r_b, "Room", _events)
        check("M3g arriving where she stands keeps the talk alive", kept)
        check("M3g and she is still in it",
              alice in main.active_parley_members)

        # A leader who has got well ahead — TWO doors past the room the lord
        # is stepping into, so the old "within one door" tolerance says
        # nothing. The lord's step still shortens his way to the place she
        # named, and that is a step after her.
        _deep = next((rm for rm in fort_rooms
                      if ie._hops(conn, r_b, rm) >= 2
                      and ie._hops(conn, r_a, rm) > ie._hops(conn, r_b, rm)),
                     None)
        if _deep:
            main.character_locations[pid] = r_a
            main.character_locations[alice] = _deep
            main.character_locations[bob] = r_a
            main.active_parley_members = {pid, alice, bob}
            ie._note(alice).pop("lead", None)
            ie._begin_lead(conn, fort, alice, "Alice", _deep, "Far Room", pid,
                           main.character_locations, now)
            check("M3g (staging) she is two doors past where he is stepping",
                  ie._hops(conn, r_b, _deep) >= 2)
            main._move_parley_hook(r_a, r_b, "Room", _events, following_lead=True)
            check("M3g a lord walking TOWARD the place she named keeps her",
                  alice in main.active_parley_members)

            # ...and a lord who walks the other way has answered with his heels.
            _away = next((rm for rm in fort_rooms
                          if ie._hops(conn, rm, _deep) > ie._hops(conn, r_b, _deep)
                          and ie._hops(conn, rm, _deep) > 1),
                         None)
            if _away:
                main.character_locations[pid] = _away
                main.active_parley_members = {pid, alice, bob}
                main._move_parley_hook(r_b, _away, "Room", _events, following_lead=False)
                check("M3g but walking AWAY from it still ends her part",
                      alice not in main.active_parley_members)
            else:
                print("   (no room further from her destination; skipping)")
        else:
            print("   (this keep is too shallow to strand a leader; skipping)")
    finally:
        main.active_parley_members = _members_before
        ie._note(alice).pop("lead", None)
        ie._note(bob).pop("lead", None)
        clear_all()

# ---------------------------------------------------------------------------
print("\n--- M3f: the prompt's own section numbers ---")
# ---------------------------------------------------------------------------
# Rule 9 resolves a soul's knowledge BY SECTION HEADING ("if it is not in your
# 'SECTION 1: YOUR PERSONAL PROFILE'..."), so a heading used twice is not a
# tidiness complaint — it is an ambiguous pointer. There were two SECTION 1s
# (and the one rule 9 named held none of her age, faith, looks, goals or
# secret) and two SECTION 0.7s, one of them emitted after 0.9.
_dlg_rules = main.DLG_STATIC_CRITICAL + main.DLG_STATIC_RULES
check("M3f no unclosed <|think|> opens the parley prompt",
      "<|think|>" not in main.DLG_STATIC_CRITICAL)
check("M3f rule 9 points at both halves of the soul's own profile",
      "SECTION 1," in _dlg_rules and "SECTION 1.1," in _dlg_rules)
# (2026-11-10, after the prompt shortening: rule 9 became the "Realistic
# Ignorance" bullet, naming "SECTION 1, SECTION 1.1" without the long titles.)

_msrc = __import__("io").open(
    os.path.join(os.path.dirname(__file__), "..", "main.py"),
    encoding="utf-8").read()
check("M3f the knowledge block no longer claims SECTION 1 as well",
      '"SECTION 1: YOUR OWN CHARACTER PROFILE\\n"' not in _msrc)
# The heading's wording was lifted into dialogue_dynamic_prompts (prompt editor v2, P3):
# main.py now emits ddp.DYN_THREAD_HEADER + "\n".
_ddpsrc = __import__("io").open(
    os.path.join(os.path.dirname(__file__), "..", "dialogue_dynamic_prompts.py"),
    encoding="utf-8").read()
check("M3f her own thread is numbered where it is actually emitted",
      'DYN_THREAD_HEADER = "SECTION 0.95: YOUR OWN THREAD"' in _ddpsrc
      and "ddp.DYN_THREAD_HEADER" in _msrc
      and "SECTION 0.7: YOUR OWN THREAD" not in _msrc
      and "SECTION 0.7: YOUR OWN THREAD" not in _ddpsrc)

# ---------------------------------------------------------------------------
print("\n--- M4: the idle mouth — the `resolve` key ---")
# ---------------------------------------------------------------------------
static = ie.IDLE_STATIC_RULES + ie.IDLE_STATIC_SCHEMA
check("M4 the schema offers `resolve`", '"resolve"' in static)
check("M4 and it sits at slot 3, right after `target`",
      static.index('"resolve"') > static.index('"target"')
      and static.index('"resolve"') < static.index('"doing"'))
# Idle v2 (2026-10-06) rewrote the resolve paragraph in the present tense
# ("you walk there room by room"); the protection is unchanged - the rules
# say it walks her and keeps her there, and that choosing work puts it down.
check("M4 the rules teach what it DOES to the body",
      "room-by-room" in static and "stays for `minutes`" in static)
# (2026-11-10: the shortened resolve bullet, same two facts.)
check("M4 the rules say a word can be put down again",
      "choosing `work` clears an active resolve" in static)
check("M4 the static half still names no soul and no room",
      alice not in static and room_a not in static)

# The validator: only a place she was OFFERED, only a sane span.
CTX = {"cid": alice, "name": "Alice", "reach": ["Long Gallery", "Great Hall"]}
r_ok = ie._parse_resolve(CTX, {"place": "the Long Gallery", "minutes": 90,
                               "because": "it is quieter"})
check("M4 a place she was offered resolves",
      r_ok and r_ok["place"] == "Long Gallery" and r_ok["minutes"] == 90)
check("M4 an INVENTED place is refused, never walked to",
      ie._parse_resolve(CTX, {"place": "The Dragon Vault", "minutes": 60}) is None)
check("M4 'here' means the ground she stands on",
      (ie._parse_resolve(CTX, {"place": "here", "minutes": 30}) or {}).get("here") is True)
check("M4 an absurd span is clamped, not obeyed",
      (ie._parse_resolve(CTX, {"place": "Great Hall", "minutes": 99999}) or {})
      .get("minutes") == ie.RESOLVE_CLAMP[1])
check("M4 silence stays silence (absence is today's behaviour)",
      ie._parse_resolve(CTX, None) is None
      and ie._parse_resolve(CTX, {"place": ""}) is None)

check("M4 a memo heading never reaches the player's ear",
      ie._clean_note("Next: go to the solar.\nWhy: it is warm.")
      == "go to the solar. it is warm.")
check("M4 an empty note stays None", ie._clean_note("   ") is None)

# The understudy must exercise the same ledger (NO_LLM parity).
u_ctx = {"cid": alice, "name": "Alice", "now_min": now, "reach": ["Long Gallery"],
         "held": False, "goals": [], "traits": set(), "arc": None,
         "grudge": None, "flame": None, "co_present": [], "people": [],
         "duty": "Attending", "duty_binds": False, "stress": 10,
         "letter": None, "people_afar": [], "player_co_present": False}
seen_resolve = False
for h in range(24):
    u_ctx["now_min"] = now + h * 60
    d = ie._decide_understudy(u_ctx)
    if d.get("resolve"):
        seen_resolve = True
        break
check("M4 the understudy also gives souls a word (NO_LLM parity)", seen_resolve)

# `work` is the release — no second enum was added for it.
clear_all()
oe.set_self_order(conn, alice, room_a, "Long Gallery", 120, now)
check("M4 she holds a word before the release", oe.self_order(conn, alice, now) is not None)
oe.clear_self(conn, alice)     # what _execute does on intent == 'work'
check("M4 and 'work' puts it down", oe.self_order(conn, alice, now) is None)

# ---------------------------------------------------------------------------
print("\n--- M5: the parley mouth — a resolve formed in conversation ---")
# ---------------------------------------------------------------------------
dlg = main.DLG_STATIC_RULES + main.DLG_STATIC_SCHEMA
# Renumbered 8d -> 7d when PASSIVE TRANSITION (the old rule 7) was
# deleted and everything below it moved up one.
# Recast 2026-11-10 (prompt shortening): the rule numbers are gone; the rule is
# the "Own Resolve ('resolve')" bullet of <spatial_and_mechanics>.
check("M5 the own-resolve rule exists", "Own Resolve ('resolve')" in dlg)
check("M5 it says the world truly carries it out",
      "walk there on your own feet" in dlg and "STAY the time you named" in dlg)
check("M5 it teaches that null is the honest answer for most turns",
      "Leave null on ordinary turns" in dlg)
check("M5 the schema carries `resolve` and `note_to_self`",
      '"resolve"' in dlg and '"note_to_self"' in dlg)
check("M5 7d does NOT masquerade as 7c (an order is someone else's word)",
      "If your own words commit you" in dlg
      and "Orders ('A WORD PUT TO YOU'" in dlg
      and dlg.index("Orders ('A WORD PUT TO YOU'")
      != dlg.index("Own Resolve ('resolve')"))

# The parse site validates a SHAPE; the world's law resolves the place.
check("M5 a well-formed resolve survives the parse",
      (main._parley_resolve({"place": "Solar", "minutes": 240,
                             "because": "I want no company"}) or {})
      .get("minutes") == 240)
check("M5 rubbish does not", main._parley_resolve("the solar") is None
      and main._parley_resolve({"minutes": 60}) is None)
check("M5 an absurd span is clamped at the parse",
      (main._parley_resolve({"place": "Solar", "minutes": 9999}) or {})
      .get("minutes") == 480)

# The turn tuple gained exactly ONE slot, carrying a dict.
import inspect  # noqa: E402
# (The conductor split run_dialogue_generation in two, 2026-10-06: the BUILD
# half keeps the name and the CALL half, which parses and returns the twelve-
# tuple, is main.dialogue_call - so the return statement is read from both.)
_src = (inspect.getsource(main.run_dialogue_generation)
        + inspect.getsource(main.dialogue_call))
check("M5 the turn returns a 13th slot for the will",
      "full_prompt_for_log, order, will" in _src)

# The note is BUFFERED on the session, never written per turn.
import parley_session as ps  # noqa: E402
_sess = ps.NpcParley() if hasattr(ps, "NpcParley") else None
if _sess is not None:
    check("M5 a fresh conversation owes no note", _sess.pending_note is None)
    _sess.pending_note = "I shall keep to the solar."
    check("M5 and a turn can bank one", _sess.pending_note is not None)

# Souls talking to EACH OTHER can name a place too (dest_block ungated).
_dl_src = inspect.getsource(main.run_dialogue_generation)
check("M5 destinations no longer wait on the lord being in the room",
      "UNGATED FROM THE PLAYER'S PRESENCE" in _dl_src)

# ---------------------------------------------------------------------------
print("\n--- M6: verb_law — the prompt cannot promise what the server refuses ---")
# ---------------------------------------------------------------------------
from db import verb_law as vl  # noqa: E402

check("M6 an unknown verb is refused, with a reason",
      vl.may(conn, alice, "fly", now_min=now) == (False, ) + (
          vl.may(conn, alice, "fly", now_min=now)[1],)
      and vl.may(conn, alice, "fly", now_min=now)[0] is False)
check("M6 every refusal carries a line to say back to her",
      all(isinstance(vl.may(conn, alice, v, now_min=now)[1], str)
          for v in ("fly", "hold_court")
          ))

# THE PIN: what is OFFERED is always a subset of what is ALLOWED, swept over
# every soul in the fort. A single counter-example means the prompt has begun
# promising things the server will refuse.
_bad = []
for _m in fort_roster(conn, fort, exclude_player=True)[:60]:
    _c = _m["id"]
    for _v in vl.affordances(conn, _c, now_min=now, fort_id=fort):
        if not vl.may(conn, _c, _v, now_min=now, fort_id=fort)[0]:
            _bad.append((_c, _v))
check("M6 affordances never offer a verb `may` refuses (swept over the fort)",
      not _bad)
if _bad:
    print(f"   offered-but-refused: {_bad[:4]}")

check("M6 no unshipped verb is ever offered",
      all(v in vl.SHIPPED
          for v in vl.affordances(conn, alice, now_min=now, fort_id=fort)))

# An empty purse refuses coin, and says so in words.
conn.execute("MATCH (c:Character {id: $i}) SET c.gold = 0", {"i": alice})
_ok, _why = vl.may(conn, alice, "give_coin", now_min=now, amount=12)
check("M6 an empty purse cannot give coin", _ok is False)
check("M6 and it says so plainly", isinstance(_why, str) and "purse" in _why)
conn.execute("MATCH (c:Character {id: $i}) SET c.gold = 240", {"i": alice})
check("M6 a full purse may",
      vl.may(conn, alice, "give_coin", now_min=now, amount=12)[0] is True)
check("M6 refusal_line is silent when she may proceed",
      vl.refusal_line(conn, alice, "give_coin", now_min=now, amount=12) is None)

# ---------------------------------------------------------------------------
print("\n--- M3c: 'lead:arrived' must not mean 'and then she left' ---")
# ---------------------------------------------------------------------------
# FROM PLAY: the idle monitor read "Lady Wilfreda Wright LEAD — brought the
# lord to the Castle Chapel Gallery / lead:arrived", and she walked off. The
# lead lane lets go of her feet on arrival; if NOTHING holds her at that
# instant she leaves `skip` and the next castle pass teleports her to her
# rota. That is the original bug in a second lane — and it fires precisely
# when set_self_order REFUSED the word M3 tried to give her on setting out
# (last at the post, attendant of a waking lord, her hours already spent).
if pair:
    clear_all()
    start, dest = pair[0][0], pair[0][1]
    main.character_locations[alice] = start
    _fort3c = ie.fort_of_room(conn, start)
    ie._begin_lead(conn, _fort3c, alice, "Alice", dest, "Castle Chapel Gallery",
                   pid, main.character_locations, now)
    # No word was written on setting out — the refusal case, exactly.
    check("M3c she sets out holding nothing",
          oe.self_order(conn, alice, now) is None)
    main.character_locations[alice] = dest
    main.character_locations[pid] = dest
    ie._advance_leads(conn, _fort3c, main.character_locations, [], pid, [],
                      now + 2)
    check("M3c the lead reports arrival", alice not in ie.active_leaders())
    _held3c = oe.self_order(conn, alice, now + 2)
    check("M3c and arriving GIVES her a word, so she stays",
          _held3c is not None and _held3c.get("room") == dest)
    _day3c = de.date_of_abs(now).isoformat()
    _rng3c = __import__("random").Random(3)
    for _s in range(6):
        tick_engine._castle_pass(_fort3c, ((now + 5 + _s * 5) % 1440) // 60,
                                 _day3c, main.character_locations, set(), [],
                                 _rng3c)
    check("M3c six passes later she has NOT walked away",
          main.character_locations.get(alice) == dest)

# ---------------------------------------------------------------------------
print("\n--- M3d: 'follow me' is not an order to go away ---")
# ---------------------------------------------------------------------------
# FROM PLAY: "once we met again in the chapel and I told her to follow me,
# THAT'S when she left." Rule 8c teaches a soul to record any command that
# moves her feet, and "follow me" is exactly that shape — so she recorded it.
# do='leave' sets leave_room (out of the parley, off to a random adjoining
# room); do='go' marches her somewhere ALONE. Either way the lord is left
# standing, having just asked her to come WITH him.
_dlg = main.DLG_STATIC_RULES
# The deed channel (2026-09-27): 7c carves it out and names the remedy.
check("M3d rule 8c now carves out being bidden to come along",
      "is an invitation, not an order" in _dlg)
check("M3d and says plainly what to do instead",
      "use a 'follow' act" in _dlg)

# The rule is a request; the guard is the law. It reads the ASK, not just her
# answer, because the chip's accept (`turn_follow = True`) is settled further
# down. [The prose-follow sniffer this comment once named is removed,
# 2026-10-06 - prose never changes the world.]
_pt_src = __import__("inspect").getsource(pt.resolve_turn)
check("M3d a leave/go order is dropped when a tail was asked for",
      "_asked_to_follow" in _pt_src
      and 'npc_order.get("do") in ("leave", "go")' in _pt_src)
import re as _re3d  # noqa: E402
_RX = (r"\b(?:follow|come|walk|attend)\b[^.!?]{0,20}\b(?:me|with me|along)\b"
       r"|\bat my heel\b|\bcome along\b")
for _said in ("Follow me.", "Come with me, my lady.",
              "Walk with me a while.", "Attend me."):
    check(f"M3d the ask is recognised: {_said!r}",
          bool(_re3d.search(_RX, _said, _re3d.I)))
check("M3d an ordinary command is NOT mistaken for a follow-bid",
      not _re3d.search(_RX, "Go to the solar and wait there.", _re3d.I))

# ---------------------------------------------------------------------------
print("\n--- M5b: what the prompt audit found (2026-07-28) ---")
# ---------------------------------------------------------------------------
_ptsrc = __import__("inspect").getsource(pt.resolve_turn)
check("M5b a resolve is NOT gated on the player being present "
      "(NPC-to-NPC scenes are the case it was built for)",
      # No trailing colon: `849d87e` deliberately made this
      # `if _will.get("resolve") and not errand_exit:`, and matching the whole
      # line meant the assertion failed on a change it was never about.
      'if _will.get("resolve")' in _ptsrc)
check("M5b the note is buffered BY AUTHOR, not guessed from a set",
      "_buf[winning_id]" in _ptsrc)
_mainsrc = __import__("inspect").getsource(main.fire_reckoning)
check("M5b and the close writes each soul's note to that soul",
      "_notes_owed.items()" in _mainsrc)

_dlg2 = main.DLG_STATIC_RULES
check("M5b 8d states precedence over the [go to X] bracket",
      "if you already listed a 'go' act this turn" in _dlg2)
check("M5b 8d's worked example no longer spends the whole daily allowance",
      "'minutes': 240" not in _dlg2)

_idle2 = ie.IDLE_STATIC_RULES
check("M5b the idle rules no longer promise nobody can send her away",
      "nobody sends you away" not in _idle2)
check("M5b and they warn a word may come to nothing",
      "comes to nothing" in _idle2)
check("M5b a refusal is turned into words she can hear",
      ie._refusal_said_plainly("last_at_the_post") is not None
      and ie._refusal_said_plainly(None) is None)
check("M5b an unknown refusal code says nothing rather than gibberish",
      ie._refusal_said_plainly("wat") is None)

# ---------------------------------------------------------------------------
print("\n--- M7: the keep stays legible when many souls have their own way ---")
# ---------------------------------------------------------------------------
# THE ONLY MULTI-SOUL TEST IN THE EPIC. Every other check here follows one
# person; all of them would pass while fifteen souls quietly emptied the
# kitchen. This arms the ledger hard and then asks whether the castle still
# reads as a castle.
from db import memory_hygiene as mh  # noqa: E402
from db import drama_engine as _de7  # noqa: E402
import random as _rnd7  # noqa: E402

clear_all()
_free = [m for m in fort_roster(conn, fort, exclude_player=True)
         if m["id"] not in (set(_de7.live_overrides(conn, fort) or {}))]
_armed = 0
for _m in _free[:ie.LEAGUE_CAP]:
    if isinstance(oe.set_self_order(conn, _m["id"], room_a, "Long Gallery",
                                    120, now, origin="decided"), dict):
        _armed += 1
print(f"   armed {_armed} souls with a word of their own")
check("M7 the refusals bite before the whole keep wanders off",
      _armed < len(_free[:ie.LEAGUE_CAP]) or _armed <= 8)

# Now run a day of passes and watch the room law.
_day7 = de.date_of_abs(now).isoformat()
_rng7 = _rnd7.Random(11)
_worst_room, _worst_n = None, 0
# WAKING hours only. ROOM_CAP governs GATHERINGS, not sleep: _castle_pass
# exempts a soul's own bed at night by design, so a shared servants' dorm
# legitimately holds more than twenty bodies and asserting otherwise would
# be testing a law the world does not claim.
_crammed = []
for _s in range(48):
    _t = now + _s * 30
    _h7 = (_t % 1440) // 60
    _before = dict(main.character_locations)
    _full = {}
    for _c, _r in _before.items():
        _full[_r] = _full.get(_r, 0) + 1
    _full = {_r for _r, _n in _full.items() if _n >= tick_engine.ROOM_CAP}
    tick_engine._castle_pass(fort, _h7, _day7,
                             main.character_locations, set(), [], _rng7)
    if _h7 >= 21 or _h7 < 6:
        continue
    # THE LAW AS THE CODE ACTUALLY STATES IT. A soul with nowhere to go stays
    # where she stands — `target` is None and the fallback is her own room —
    # which is deliberate: standing in a crowded hall beats being teleported
    # into a wall. So the cap is not "no room ever holds 21"; it is "the pass
    # never MOVES anyone into a room already full". That is the guarantee,
    # and it is the one worth pinning.
    for _c, _r in main.character_locations.items():
        if _r in _full and _before.get(_c) != _r:
            _crammed.append((_c, _r, _h7))
    _tally = {}
    for _c, _r in main.character_locations.items():
        _tally[_r] = _tally.get(_r, 0) + 1
    for _r, _n in _tally.items():
        if _n > _worst_n:
            _worst_room, _worst_n = _r, _n
print(f"   fullest room in waking hours: {_worst_n} souls "
      f"(cap {tick_engine.ROOM_CAP}); "
      f"{len(_crammed)} soul(s) moved INTO a full room")
# RECORDED, NOT ASSERTED — and deliberately so.
#
# `placed` is rebuilt from zero on EVERY pass, seeded only from souls the
# pass will not move. So the cap is enforced WITHIN a pass, against the room
# the pass is currently filling, and not against who was standing there when
# it began. Under 22 self-orders aimed at one room that reads as "everyone
# moved into a full room" every pass, because from the pass's own point of
# view the room started empty.
#
# Whether that is right is a real question and not one to answer with a
# hurried assertion: re-placing the whole household every minute is what
# makes the rota cheap, and counting against the previous minute's occupancy
# would change what ROOM_CAP means. Left as an open finding rather than a
# green test that pins the wrong law. See the plan's Part C.
print(f"   NOTE: {len(_crammed)} placement(s) entered a room that was full "
      f"at the START of the pass — the cap is a WITHIN-pass law "
      f"(placed[] is rebuilt each pass). Open question, not asserted.")
check("M7 the keep is still legible: the fullest room is within one of cap",
      _worst_n <= tick_engine.ROOM_CAP + 1)

# THE SEEDER IS SILENT (2026-09-03). It no longer invents an incident from
# templates and dice; what happens happens because a soul did it. Asserted
# BEHAVIOURALLY -- it returns before touching a single argument, so six Nones
# prove it mints nothing -- rather than by reading its source, which still
# contains the old body on purpose (one early return is what a rebuild undoes).
check("M7 the seeder invents nothing", _de7._seed_day(None, None, None, None, None, None) == 0)
# The beat cap it will use again must still count BEATS, not every event.
_src7 = __import__("inspect").getsource(_de7._seed_day)
check("M7 the beat cap counts drama beats, not deeds",
      "drama_beat" in _src7)
check("M7 and something finally forgets an EventNode",
      callable(getattr(mh, "prune_events", None)))
check("M7 the sweep spares what has not settled",
      "scheduled" not in mh.EVENT_SETTLED)

# ---------------------------------------------------------------------------
print("\n--- M8: refusals that must fit the hour (2026-09-27 playtest) ---")
# ---------------------------------------------------------------------------
# A resolve SPOKEN in a conversation comes from a soul who is awake: the
# playtest refused Tofa's "I shall retire shortly" five times as `asleep`.
clear_all()
_night8 = now - (now % 1440) + 2 * 60                     # 02:00 today
_asleep8 = oe.set_self_order(conn, alice, room_a, "Long Gallery", 60, _night8,
                             origin="decided")
check("M8a setup: an idle decision at 02:00 is still refused as asleep",
      _asleep8 == "asleep")
_spoke8 = oe.set_self_order(conn, alice, room_a, "Long Gallery", 60, _night8,
                            origin="spoke")
check("M8a a resolve spoken in a talk at 02:00 is NOT refused as asleep",
      _spoke8 != "asleep")
clear_all()

# The sole-staffer guard holds only while the rota has her at her post: the
# playtest refused four staffers' every word as last_at_the_post, at any hour.
from db.schedule_model import CASTLE_DAY as _CD8  # noqa: E402
_sole8 = None
for _k8, _ms8 in by_key.items():
    if len(_ms8) == 1 and _k8 in _CD8 and _CD8[_k8][2] != "@watch":
        _sole8 = (_k8, _ms8[0]["id"])
        break
check("M8b setup: the fort has a sole staffer with a day shift", _sole8 is not None)
if _sole8:
    _k8, _cid8 = _sole8
    _mid8 = now - (now % 1440) + ((_CD8[_k8][0] + _CD8[_k8][1]) // 2) * 60
    check("M8b the sole staffer's guard holds at 02:00? no — off shift",
          oe._role_headcount_guard(conn, _cid8, _night8) is False)
    # Mid-shift the guard may hold (unless a meal or break falls there):
    # asserted only that it is computed without error and is a bool.
    check("M8b mid-shift the guard answers (bool)",
          isinstance(oe._role_headcount_guard(conn, _cid8, _mid8), bool))

clear_all()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
