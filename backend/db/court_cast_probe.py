"""
court_cast_probe.py - three defects of the court's CAST (Crimes & Punishment
post-merge review, items 7-9; found by crime_arc2_live_scenario).

  7. A GAOLED ACCUSED IS BROUGHT UP TO HIS OWN HEARING. The moot call walks
     the cast to the great hall; a commoner held in a castle cell stayed
     behind the locked door and was dooms unheard ("heard in their absence").
     Now the gaoler lets him out (door_locks.let_out) and he WALKS to the
     hall; at the rise he goes back to the cell only if he is still held
     (a gaol doom) - every other doom already cleared the hold.
  8. THE CHAIR IS WRITTEN BEFORE THE FIRST CALL. A thin stamped sheriff gets
     two attempts through the on-demand door at convene; if both fail the
     court convenes anyway.
  9. A STAMPED OFFICER NEVER SHARES THE COUNTY LORD'S FIRST NAME (nor the
     player's, nor a court officer's already there), and the redraw is
     deterministic.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe court_cast_probe
"""
import inspect
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402

from db import clergy_gen  # noqa: E402
from db import crime_actions as ca  # noqa: E402
from db import door_locks as dl  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import moot_probe as mp  # noqa: E402
from db import moot_session as ms  # noqa: E402
from db import shire_session as ss  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


conn = main.conn
rows = lambda q, p=None: mp._rows(conn, q, p)  # noqa: E731


# ===========================================================================
# 7. the prisoner reaches the hall for his call
# ===========================================================================
def section_7():
    print("\n7. a gaoled accused is brought up to his hearing")
    pid, county, fort = mp._player_seat(conn)
    if not (pid and county and fort):
        print("SKIP 7: the player holds no county seat in this world")
        return
    cells = ca._cell_rooms(conn, fort)
    if not cells:
        print("SKIP 7: this keep has no cell")
        return
    cell = cells[0][0]
    # this probe is about the gaoled being brought up, not the told-before-tried rule (told_gate_probe's): a
    # world the daily word has run in hides every untold case from the lord's docket, and nothing is heard
    mp._disarm_told_rule(conn)
    base = jm.next_moot_day(mp._today_ord(conn) + 30)
    ev = ms.seed_day(conn, fort, base)
    sitting = ms.sitting_of(conn, ev)
    hall = sitting["room_id"]
    if not hall:
        print("SKIP 7: no hall to sit in")
        return
    now = base * 1440 + 9 * 60 - 20          # inside the call window
    mp._clear_docket(conn, county)
    commoners = [r[0] for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false "
        "AND coalesce(c.is_noble, false) = false "
        "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 12")]
    titled = {r[0] for r in rows(
        "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN c.id")}
    commoners = [c for c in commoners if c not in titled]
    if len(commoners) < 4:
        print("SKIP 7: too few commoners")
        return
    FREED, KEPT, ACCUSER = commoners[:3]
    t0 = (base - 3) * 1440
    c_free = mp._case(conn, "cc_free", "theft", FREED, county, fort, t0 + 5,
                      accuser=ACCUSER)
    c_kept = mp._case(conn, "cc_kept", "theft", KEPT, county, fort, t0 + 6,
                      accuser=ACCUSER)
    for q in (FREED, KEPT):
        conn.execute("MATCH (c:Character {id: $id}) "
                     "SET c.gaoled_until_day = $d", {"id": q, "d": base + 5})
    # the cell door is locked on them: the state the seizure leaves them in
    L = {pid: hall, ACCUSER: hall, FREED: cell, KEPT: cell}
    shut = dl.shut_in(conn, FREED, cell, now, L)
    print(f"  stage: fort {fort}, cell {cell}, hall {hall}, "
          f"shut in={shut}")
    check("7.0 stage: the cell door holds the prisoner (locked, no key)",
          shut, "this world's cell is not locked; the fix has nothing to do")

    out = ms.call_the_moot(conn, fort, now, L)
    check("7.1 the moot is called", bool(out), str(out))
    check("7.2 BOTH prisoners are out of the cell for the call",
          L.get(FREED) != cell and L.get(KEPT) != cell,
          f"{L.get(FREED)} {L.get(KEPT)} (cell {cell})")
    det = (ms.sitting_of(conn, ev) or {}).get("detail") or {}
    check("7.3 the brought-up are recorded in the sitting (the way back)",
          {FREED, KEPT} <= set((det.get("prisoners") or {})),
          str(det.get("prisoners")))

    # they WALK to the hall (no teleport): step the walkers
    roster = [{"cid": c, "name": c, "role_key": None, "rank": "low",
               "gender": "", "traits": set(), "is_placeholder": False,
               "age": 30, "roles": []} for c in (FREED, KEPT)]
    ie._is_asleep = lambda m, hour, day_key: False
    teleported = L.get(FREED) == hall or L.get(KEPT) == hall
    for i in range(1, 90):
        if L.get(FREED) == hall and L.get(KEPT) == hall:
            break
        ie._pulse_tick["n"] += 1
        ie._advance_gotos(conn, fort, L, roster, pid, [], now + i)
    check("7.4 they reach the great hall on their own feet, not placed",
          L.get(FREED) == hall and L.get(KEPT) == hall and not teleported,
          f"{L.get(FREED)} {L.get(KEPT)} hall {hall}")

    # the doom: one pardoned (the hold is cleared), one to the gaol
    now2 = now + 100
    k_free = je.case_of(conn, c_free)
    k_kept = je.case_of(conn, c_kept)
    je.apply_doom(conn, k_free, "pardon", by="lord", at_abs=now2)
    je.apply_doom(conn, k_kept, "gaol", by="lord", at_abs=now2)
    check("7.5 the pardon cleared the hold; the gaol doom kept one",
          mp._one(conn, "MATCH (c:Character {id: $id}) "
                        "RETURN coalesce(c.gaoled_until_day, 0)",
                  {"id": FREED})[0] == 0
          and mp._one(conn, "MATCH (c:Character {id: $id}) "
                            "RETURN coalesce(c.gaoled_until_day, 0)",
                      {"id": KEPT})[0] > now2 // 1440)
    ms.rise(conn, ms.sitting_of(conn, ev), now2, locations=L,
            close_register=False)

    def heading_to_cell(c):
        g = (ie._notes.get(c) or {}).get("goto") or {}
        return L.get(c) == cell or g.get("room") == cell \
            or g.get("dest") == cell or cell in str(g)

    check("7.6 at the rise the STILL-HELD one is taken back to the cell",
          heading_to_cell(KEPT), f"{L.get(KEPT)} {ie._notes.get(KEPT)}")
    check("7.7 ...and the freed one is NOT sent back",
          not heading_to_cell(FREED), f"{L.get(FREED)} "
          f"{ie._notes.get(FREED)}")


# ===========================================================================
# 8. the chair is enriched before the first call
# ===========================================================================
def section_8():
    print("\n8. the chair is written before the first call")
    fn = getattr(main, "_court_enrich_chair", None)
    check("8.0 main has the chair-enrichment door", callable(fn))
    check("8.1 the moot's convene calls it",
          "_court_enrich_chair" in inspect.getsource(main.moot_convene))
    check("8.2 the shire's convene calls it",
          "_court_enrich_chair" in inspect.getsource(main.shire_convene))
    if not callable(fn):
        return
    row = rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
               "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    chair = row[0][0]
    real = main.generate_placeholder_character_on_demand
    calls = []

    def thin():
        conn.execute("MATCH (c:Character {id: $id}) "
                     "SET c.is_placeholder = true", {"id": chair})

    def is_thin():
        return bool(rows("MATCH (c:Character {id: $id}) "
                         "RETURN coalesce(c.is_placeholder, false)",
                         {"id": chair})[0][0])

    def flaky(conn_, cid):
        calls.append(cid)
        if len(calls) == 1:
            raise ValueError("malformed model JSON")
        conn.execute("MATCH (c:Character {id: $id}) "
                     "SET c.is_placeholder = false", {"id": cid})

    def dead(conn_, cid):
        calls.append(cid)
        raise ValueError("malformed model JSON")

    _no_llm = os.environ.pop("SOVEREIGN_NO_LLM", None)   # the stub is the model
    try:
        thin()
        main.generate_placeholder_character_on_demand = flaky
        ok = fn(chair)
        check("8.3 a thin chair whose first attempt fails is written on the "
              "second", ok is True and len(calls) == 2 and not is_thin(),
              f"{ok} {calls}")
        calls.clear()
        thin()
        main.generate_placeholder_character_on_demand = dead
        try:
            ok = fn(chair)
            raised = False
        except Exception:
            ok, raised = None, True
        check("8.4 if both fail the court still convenes (no raise, two "
              "attempts, no more)", not raised and ok is False
              and len(calls) == 2, f"{ok} {calls}")
        calls.clear()
        conn.execute("MATCH (c:Character {id: $id}) "
                     "SET c.is_placeholder = false", {"id": chair})
        fn(chair)
        check("8.5 a chair already written costs no model call", not calls)
    finally:
        if _no_llm is not None:
            os.environ["SOVEREIGN_NO_LLM"] = _no_llm
        main.generate_placeholder_character_on_demand = real
        conn.execute("MATCH (c:Character {id: $id}) "
                     "SET c.is_placeholder = false", {"id": chair})


# ===========================================================================
# 9. a stamped officer never shares the lord's first name
# ===========================================================================
def section_9():
    print("\n9. a stamped officer never shares the lord's first name")
    county, fort, lord = mp._npc_seat(conn)
    if not county:
        print("SKIP 9: no NPC-held county")
        return
    first = lambda cid: (rows(  # noqa: E731
        "MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
        or [[""]])[0][0].split()[0].lower()

    def wipe_sheriffs():
        for salt in range(8):
            conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c",
                         {"id": clergy_gen._cid("sheriff", county, salt)})

    wipe_sheriffs()
    s0 = ss.ensure_sheriff(conn, county)
    n0 = first(s0)
    again = first(s0)
    # make the lord share the name the sheriff WOULD have drawn
    old = rows("MATCH (c:Character {id: $id}) RETURN c.name", {"id": lord})[0][0]
    conn.execute("MATCH (c:Character {id: $id}) SET c.name = $n",
                 {"id": lord, "n": f"{n0.title()} of the County"})
    wipe_sheriffs()
    s1 = ss.ensure_sheriff(conn, county)
    n1 = first(s1)
    check("9.1 the sheriff never takes the county lord's first name",
          n1 != n0 and n1 != first(lord), f"{n0} -> {n1}")
    wipe_sheriffs()
    s2 = ss.ensure_sheriff(conn, county)
    check("9.2 the redraw is deterministic (same world, same name)",
          first(s2) == n1 and s1 == s2, f"{n1} vs {first(s2)}")

    # the church head
    town = clergy_gen._county_town(conn, county)
    head0 = clergy_gen.church_head_of(conn, county)
    if town and head0:
        h0 = first(head0)
        conn.execute("MATCH (c:Character {id: $id}) SET c.name = $n",
                     {"id": lord, "n": f"{h0.title()} of the County"})
        for salt in range(8):
            conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c",
                         {"id": clergy_gen._cid("churchhead", county, salt)})
        clergy_gen.ensure_church_clergy(conn)
        head1 = clergy_gen.church_head_of(conn, county)
        check("9.3 the church head never takes the county lord's first name",
              bool(head1) and first(head1) != h0, f"{h0} -> "
              f"{first(head1) if head1 else None}")
    else:
        print("  (no stamped church head in this county; 9.3 skipped)")
    check("9.4 taken_first_names holds the lord, the player and the sheriff",
          {first(lord), first(s2)} <= clergy_gen.taken_first_names(
              conn, county, "x"))
    conn.execute("MATCH (c:Character {id: $id}) SET c.name = $n",
                 {"id": lord, "n": old})


for fn_ in (section_7, section_8, section_9):
    try:
        fn_()
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check(f"{fn_.__name__} ran without an exception", False, repr(exc))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
