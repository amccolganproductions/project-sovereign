"""
post_refill_probe.py - C6 Part 6: servants refill, posts wait (offline, on a COPY of the world):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe post_refill_probe

  A  the exported sets: ONE store (SERVANT_AUTO_REFILL_ROLES is PLAYER_REFILL_SERVANT_ROLES),
     the tutor waits, chamberlain/musician/stablemaster/gaoler/guard/courier/under_cook/
     kitchen_boy/nursemaid refill, council/physician/jester/hounds/falconer wait
  B  the PLAYER's staffed court: hire_replacement mints every servant role, none of the posts
  C  an NPC court (parity): hire_replacement mints servants AND posts
  D  attendants: the player's OWN page waits; another noble's page in his court is minted
  E  herald: ensure_heralds never seats one for the player, still seats NPC rulers'
"""
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def run(conn):
    from db import household_generator as hg, knights, lieges, herald, household_roles as hr

    # ---- A: the sets
    S = hg.SERVANT_AUTO_REFILL_ROLES
    wait = hg.PLAYER_WAIT_POST_ROLES
    check("A1 one store: servant set is the existing set", S is hg.PLAYER_REFILL_SERVANT_ROLES)
    check("A2 tutor waits", "tutor" not in S and "tutor" in wait)
    must_refill = {"chamberlain", "musician", "stablemaster", "gaoler", "guard", "courier",
                   "under_cook", "kitchen_boy", "nursemaid", "cook", "baker", "brewer", "butler",
                   "pantler", "groom", "laundress", "chambermaid", "kennelman", "porter", "hall_servant"}
    check("A3 listed servants and the c6b.1 roles auto-refill", must_refill <= S, str(must_refill - S))
    must_wait = {"steward", "marshal", "chaplain", "chancellor", "spymaster", "seneschal", "physician",
                 "jester", "huntsman", "falconer", "tutor", "household_knight", "guard_sergeant",
                 "advisor", "astrologer", "antiquarian", "lady_in_waiting", "courtier", "squire"}
    mw = {r for r in must_wait if r in hg.ROLE_CATALOG}
    check("A4 posts wait", mw <= wait, str(mw - wait))
    check("A5 page/handmaid are attendant keys, not servants",
          {"page", "handmaid"} == set(hg._ATTENDANT_KEYS) and not ({"page", "handmaid"} & S))
    check("A6 sets are disjoint and cover the catalog", not (S & wait) and (S | wait) == set(hg.ROLE_CATALOG))

    # ---- fixtures: the player's seat, an NPC seat
    pid = lieges.player_id(conn)
    res = conn.execute("MATCH (l:LocationNode) WHERE l.type = 'Fortification' RETURN l.id ORDER BY l.id LIMIT 400")
    forts = []
    while res.has_next():
        forts.append(res.get_next()[0])
    pfort = next((f for f in forts if knights.is_player_fort(conn, f)), None)
    check("B0 found the player's fort", bool(pid and pfort), f"pid={pid} fort={pfort}")
    if not pfort:
        return
    if not hg.is_player_staffed_fort(conn, pfort):
        hg.ensure_castle_household(conn, pfort)
    check("B1 player fort is staffed (cutoff armed)", hg.is_player_staffed_fort(conn, pfort))

    npc_fort = next((f for f in forts if f != pfort and not knights.is_player_fort(conn, f)
                     and not hg.is_player_staffed_fort(conn, f)), None)
    check("C0 found an NPC fort", bool(npc_fort))

    # ---- B: the player's court
    got_p = {}
    for rk in sorted(hg.ROLE_CATALOG):
        if rk in ("page", "handmaid"):
            continue
        got_p[rk] = hg.hire_replacement(conn, pfort, rk, f"post_refill_probe|P|{rk}")
    servants = {r for r in S}
    missing = sorted(r for r in servants if not got_p.get(r))
    check("B2 every servant role mints on the player's court", not missing, str(missing))
    check("B3 c6b.1 roles refill (chamberlain, musician, gaoler, guard, courier, stablemaster, nursemaid)",
          all(got_p.get(r) for r in ("chamberlain", "musician", "gaoler", "guard", "courier",
                                     "stablemaster", "nursemaid")))
    waited = {r for r in wait if r not in ("page", "handmaid")}
    leaked = sorted(r for r in waited if got_p.get(r))
    check("B4 no post mints on the player's court (tutor, council, physician, jester, hounds, falconer)",
          not leaked, str(leaked))

    # ---- C: NPC court parity
    if npc_fort:
        got_n = {}
        for rk in ("tutor", "physician", "jester", "huntsman", "falconer", "chamberlain", "musician",
                   "cook", "guard"):
            got_n[rk] = hg.hire_replacement(conn, npc_fort, rk, f"post_refill_probe|N|{rk}")
        check("C1 an NPC court refills servants",
              all(got_n.get(r) for r in ("chamberlain", "musician", "cook", "guard")), str(got_n))
        check("C2 an NPC court refills posts too (tutor, physician, jester, huntsman, falconer)",
              all(got_n.get(r) for r in ("tutor", "physician", "jester", "huntsman", "falconer")), str(got_n))

    # ---- D: attendants
    # The Turn-0 page is bound; lose him (the lord's page died/left) so the seat is vacant.
    old = hg.page_of(conn, pid)
    if old:
        conn.execute("MATCH (c:Character {id: $c}) SET c.serves_cid = ''", {"c": old})
    check("D0 the player's page was vacated", hg.page_of(conn, pid) is None, str(hg.page_of(conn, pid)))
    own = hg.ensure_page(conn, pfort, pid)
    check("D1 the player's OWN page waits", own is None, str(own))
    other = None
    res = conn.execute("MATCH (c:Character) RETURN c.id ORDER BY c.id LIMIT 3000")
    cands = []
    while res.has_next():
        cands.append(res.get_next()[0])
    for c in cands:
        if c == pid:
            continue
        try:
            if hr.fort_of(conn, c) == pfort:
                other = hg.ensure_page(conn, pfort, c)
                if other:
                    break
        except Exception:
            continue
    check("D2 another noble's page in the player's court is still minted", bool(other))

    # ---- E: herald
    before = herald.herald_of(conn, pid)
    herald.ensure_heralds(conn)
    check("E1 ensure_heralds never seats a herald for the player", herald.herald_of(conn, pid) == before)
    others = [r for r in herald._living_rulers(conn) if r != pid]
    check("E2 NPC rulers' heralds are still topped up",
          any(herald.herald_of(conn, r) for r in others) if others else True)


def main():
    work = tempfile.mkdtemp(prefix="post_refill_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "post_refill_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(exc))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
