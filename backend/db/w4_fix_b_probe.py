"""
Wave 4 fix B4 (C5) probe: private venue_hold kept at night and across town
helpers, _castle_pass(walk=False) departure redress without pose_book write
storm, and sleep-span wake pair release payment.

Runs on a COPY of the world, through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe w4_fix_b_probe
"""
import contextlib
import io
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main                                # noqa: E402
import tick_engine                         # noqa: E402
from db import bed_favourite as _bf        # noqa: E402
from db import door_locks as dl            # noqa: E402
from db import door_state as ds            # noqa: E402
from db import drama_engine as de          # noqa: E402
from db import dressing                    # noqa: E402
from db import idle_engine as ie           # noqa: E402
from db import order_engine as oe          # noqa: E402
from db import outfit_store                # noqa: E402
from db import outings                     # noqa: E402
from db import pose_book                   # noqa: E402
from db import probe_harness as ph         # noqa: E402
from db import valet_engine as ve          # noqa: E402
from db import verb_law                    # noqa: E402
from db import wardrobe                    # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn
LOC = main.character_locations

pid_rows = rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                      "RETURN c.id ORDER BY c.id LIMIT 1")
assert pid_rows, "no Player in world"
pid = pid_rows[0][0]

# (the lord's own seat, as owner_pass_probe stages it: the first Fortification by id may be an
#  unbuilt estate with no keep rooms)
from db import noble_travel as _nt_fb
fort = ie.fort_of_room(conn, LOC.get(pid)) or _nt_fb._fort_of(pid)
if not fort:
    frows = rows(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                       "RETURN f.id ORDER BY f.id LIMIT 1")
    fort = frows[0][0] if frows else None
assert fort, "no Fortification in world"

keep_rooms = [r[0] for r in rows(
    conn,
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
    "-[:CONTAINS]->(r:LocationNode) "
    "WHERE s.type = 'Structure' AND r.type = 'Room' "
    "RETURN r.id ORDER BY r.id", {"f": fort})]
assert len(keep_rooms) >= 2, f"need >=2 keep rooms, got {len(keep_rooms)}"

roster = de._load_roster(conn, fort)
_live_ov = set(de.live_overrides(conn, fort) or ())
_gone_out, _off_duty = outings.now_sets(conn, fort)
_serves = set(ve.serves_pairs(conn))
_fav = _bf.current(conn, pid)
_WATCH = ("guard", "watch", "sentry", "soldier", "captain", "marshal", "gaoler")

# Pick two non-player, non-watch, non-servant residents with a known bed in keep_rooms.
cands = [
    m for m in roster
    if m["cid"] != pid and not m.get("is_placeholder")
    and m["cid"] not in _live_ov and m["cid"] not in _gone_out
    and m["cid"] not in _off_duty and m["cid"] not in _serves
    and m["cid"] != _fav
    and not any(k in str(m.get("role_key") or "").lower() for k in _WATCH)
    and m.get("bed") in keep_rooms
    and (m.get("age") or 30) >= 18
]
check("0. substrate: fort with >=2 keep rooms and >=2 bedded adult residents",
      len(keep_rooms) >= 2 and len(cands) >= 2,
      f"rooms={len(keep_rooms)} cands={len(cands)}")
if len(cands) < 2:
    sys.exit(1)

A, B = cands[0]["cid"], cands[1]["cid"]
BED_A, BED_B = cands[0]["bed"], cands[1]["bed"]
OTHER_A = next((r for r in keep_rooms if r != BED_A
                and not dl.shut_in(conn, A, r, int(de.now_abs(conn)), LOC)),
               next(r for r in keep_rooms if r != BED_A))
OTHER_B = next((r for r in keep_rooms if r != BED_B
                and not dl.shut_in(conn, B, r, int(de.now_abs(conn)), LOC)),
               next(r for r in keep_rooms if r != BED_B))
oe.clear(conn, A)
oe.clear(conn, B)
ds.clear_into(conn, BED_A)
ds.clear_into(conn, BED_B)

_real_asleep = verb_law._asleep
_real_pb_save = pose_book._save
_orig_clock = de.game_clock(conn)
try:
    # -------------------------------------------------------------------------
    # (1) B4 (C5): night _castle_pass keeps a PRIVATE venue_hold (hour abed)
    #     while a NON-private venue_hold still yields to bedtime.
    # -------------------------------------------------------------------------
    ie._notes.clear()
    ie._held_poses.clear()
    ie._pair_release_due.clear()
    ph.set_clock(conn, 23 * 60 + 15)
    g_date, _tm = de.game_clock(conn)
    day_key = g_date.isoformat()
    night_abs = int(de.now_abs(conn))

    LOC[A] = OTHER_A
    LOC[B] = OTHER_B
    ie._note(A)["venue_hold"] = {"room": OTHER_A, "private": True}
    ie._note(A)["next_after"] = night_abs + 60
    ie._note(B)["venue_hold"] = {"room": OTHER_B}
    ie._note(B)["next_after"] = night_abs + 60

    with contextlib.redirect_stdout(io.StringIO()):
        tick_engine._castle_pass(fort, 23, day_key, LOC, set(), [],
                                 random.Random(1), walk=False)
    check("B4.1a night _castle_pass keeps PRIVATE venue_hold in place",
          LOC.get(A) == OTHER_A, f"A at {LOC.get(A)} expected {OTHER_A}")
    check("B4.1b night _castle_pass still moves NON-private venue_hold to bed",
          LOC.get(B) == BED_B, f"B at {LOC.get(B)} expected {BED_B}")

    # -------------------------------------------------------------------------
    # (2) B4 (C5): _castle_pass(walk=False) redresses a bare, unheld, awake
    #     resident on departure, without a per-soul pose_book._save storm.
    # -------------------------------------------------------------------------
    ie._notes.clear()
    ie._held_poses.clear()
    outfit_store.ensure_dressed(conn, A)
    wardrobe.ensure(conn, A)
    LOC[A] = OTHER_A
    dressing.undress(conn, A, locations=LOC)
    check("B4.2 setup: A is bare in OTHER_A",
          not (outfit_store.load_outfit(conn, A) or {}).get("worn")
          and dressing.is_bare_now(conn, A))

    verb_law._asleep = lambda _c, _cid, _now: False
    _pb_saves = []
    pose_book._save = lambda _c, bk: (_pb_saves.append(1), _real_pb_save(_c, bk))[1]
    with contextlib.redirect_stdout(io.StringIO()):
        tick_engine._castle_pass(fort, 23, day_key, LOC, set(), [],
                                 random.Random(2), walk=False)
    pose_book._save = _real_pb_save
    check("B4.2a _castle_pass(walk=False) moves A to bed AND dresses her on departure",
          LOC.get(A) == BED_A
          and bool((outfit_store.load_outfit(conn, A) or {}).get("worn"))
          and not dressing.is_bare_now(conn, A),
          f"loc={LOC.get(A)} worn={(outfit_store.load_outfit(conn, A) or {}).get('worn')}")
    check("B4.2b _castle_pass(walk=False) avoids per-soul pose_book._save storm (<=1 save)",
          len(_pb_saves) <= 1, f"saves={len(_pb_saves)}")

    # -------------------------------------------------------------------------
    # (3) B4 (C5): tick_engine._feet_held includes active venue_hold souls so
    #     _tavern_extras / _venue_pass / venue_life.sweep / _street_home_sweep
    #     never pull an _abed_hour couple out of their room.
    # -------------------------------------------------------------------------
    ie._notes.clear()
    LOC[A] = OTHER_A
    ie._note(A)["venue_hold"] = {"room": OTHER_A, "private": True, "town": fort}
    ie._note(A)["next_after"] = night_abs + 60
    held_now = tick_engine._feet_held(locations=LOC, now_abs=night_abs)
    check("B4.3a _feet_held includes soul with active venue_hold",
          A in held_now, f"A={A} in_held={A in held_now}")
    held_exp = tick_engine._feet_held(locations=LOC, now_abs=night_abs + 61)
    check("B4.3b _feet_held drops soul once venue_hold next_after has passed",
          A not in held_exp, f"A={A} in_held={A in held_exp}")

    # -------------------------------------------------------------------------
    # (4) B4 (C5): expired _pair_release_due is paid before household stand-up
    #     after a player sleep span.
    # -------------------------------------------------------------------------
    ie._notes.clear()
    ie._held_poses.clear()
    ie._pair_release_due.clear()
    LOC[A] = OTHER_A
    LOC[B] = OTHER_A
    outfit_store.ensure_dressed(conn, A)
    outfit_store.ensure_dressed(conn, B)
    wardrobe.ensure(conn, A)
    wardrobe.ensure(conn, B)
    dressing.undress(conn, A, locations=LOC)
    dressing.undress(conn, B, locations=LOC)
    ie.release_pair_holds_at([A, B], night_abs + 60)
    ie._pay_pair_releases(conn, night_abs + 120)
    check("B4.4a _pay_pair_releases pays expired abed pair and dresses both",
          not ie._pair_release_due
          and bool((outfit_store.load_outfit(conn, A) or {}).get("worn"))
          and bool((outfit_store.load_outfit(conn, B) or {}).get("worn")),
          f"due={ie._pair_release_due}")
    # Verify main.py sleep-wake invokes _pay_pair_releases before _stand_the_household_up.
    _main_src = open(main.__file__, encoding="utf-8").read()
    _i_pay = _main_src.find("_pay_pair_releases")
    _i_stand = _main_src.find("_stand_the_household_up(conn, in_parley=set())")
    check("B4.4b main.py sleep-wake calls _pay_pair_releases immediately before _stand_the_household_up",
          0 < _i_pay < _i_stand and (_i_stand - _i_pay) < 400,
          f"pay={_i_pay} stand={_i_stand}")
finally:
    verb_law._asleep = _real_asleep
    pose_book._save = _real_pb_save
    ie._notes.clear()
    ie._held_poses.clear()
    ie._pair_release_due.clear()
    if _orig_clock[0] is not None:
        ph.set_clock(conn, _orig_clock[1])

print(f"\nw4_fix_b_probe: {len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:", FAILED)
    sys.exit(1)
