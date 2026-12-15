"""
How a letter was taken (user 11-04) - headless probe.

  1. RECORD   - post_engine.apply_letter_feelings writes `felt` on the letter that was READ.
  2. STALE    - the caller's in-memory copy carries it too, so create_reply's save (set_state)
                does not wipe it; a later reload still has it.
  3. LINE     - felt_payload names the reader (as the lord knows them), only on the lord's OWN
                letter, only from a recorded + applied move; never on the reply.
  4. CAPPED   - a move the day cap swallowed records as moved 0 and the line says it left no mark.
  5. NONE     - an understudy reply (no feelings) leaves no `felt` and no line.

Runs on a COPY of the world (probe_letters' scaffolding). Passes on any world.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import probe_letters as PL  # noqa: E402
from probe_letters import (check as _check, fresh_world, open_world, close_world, wire,  # noqa: E402
                           world_ids, set_clock, member)


def check(name, cond, detail=""):
    _check(name if cond or not detail else f"{name} [{detail}]", cond)


def scenario():
    db, conn = open_world(fresh_world("felt"))
    wire(conn)
    from db import post_engine as pe, drama_engine as de
    from db.household_generator import ensure_castle_household
    pid, fort = world_ids(conn)
    ensure_castle_household(conn, fort)
    set_clock(conn)
    npc = member(de._load_roster(conn, fort), "steward")
    if not npc:
        check("felt: the world has a soul to write to", False)
        close_world(db, conn)
        return
    nid = npc["cid"]

    def sent():
        lid = pe.create_letter(conn, pid, nid, "I thank you for your long service.", origin="player")
        lt = pe.load_letter(conn, lid)
        pe._give_item(conn, lid, nid)
        pe.set_state(conn, lt, "delivered_hand")
        return lid

    # ---- 1/2. record + stale save
    lid = sent()
    held = pe.load_letter(conn, lid)               # the caller's copy, loaded BEFORE the feelings
    moves = pe.apply_letter_feelings(conn, nid, pid, [("opinion", 2), ("trust", -1)], lid, letter=held)
    check("record: moves returned, one per stat", [m["stat"] for m in moves] == ["opinion", "trust"], str(moves))
    fresh = pe.load_letter(conn, lid)
    f = fresh.get("felt") or {}
    check("record: felt is on the read letter", f.get("reader") == nid and len(f.get("moves") or []) == 2, str(f))
    check("record: asked and moved both kept",
          all("asked" in m and "moved" in m for m in f.get("moves", [])))
    check("stale: the caller's copy carries felt", (held.get("felt") or {}).get("reader") == nid)
    rid = pe.create_reply(conn, held, "It was kindly meant, my lord.", gist="a reply")
    after = pe.load_letter(conn, lid)
    check("stale: create_reply's save did not wipe felt", (after.get("felt") or {}).get("moves") == f.get("moves"))
    check("stale: the letter is replied", after.get("state") == "replied")

    # ---- 3. the line
    p = pe.felt_payload(conn, after, pid)
    line = p.get("felt_line") or ""
    from db import diplomacy
    who = diplomacy.label_of(conn, pid, nid)
    check("line: names the reader as the lord knows them", bool(who) and who in line, line)
    check("line: a sentence with a tone", line.endswith(".") and p.get("felt_tone") in ("good", "bad", "none"), str(p))
    check("line: debug numbers ride along", (p.get("felt") or {}).get("moves") == f.get("moves"))
    check("line: not shown to anyone but the writer", pe.felt_payload(conn, after, nid) == {})
    reply = pe.load_letter(conn, rid)
    check("line: the reply (a letter from the reader) carries none", pe.felt_payload(conn, reply, pid) == {})
    check("line: a letter never read carries none",
          pe.felt_payload(conn, pe.load_letter(conn, sent()), pid) == {})

    # ---- 4. capped: spend the day's allowance, then a move of 0 still records
    last = None
    for _ in range(12):
        l2 = sent()
        mv = pe.apply_letter_feelings(conn, nid, pid, [("opinion", 3)], l2)
        last = (l2, mv)
        if mv and mv[0]["moved"] == 0:
            break
    check("capped: the day cap is reached and records moved 0", bool(last[1]) and last[1][0]["moved"] == 0, str(last[1]))
    capped = pe.load_letter(conn, last[0])
    cp = pe.felt_payload(conn, capped, pid)
    check("capped: the line says it left no mark", "no mark" in (cp.get("felt_line") or ""), str(cp))
    check("capped: tone none", cp.get("felt_tone") == "none")

    # ---- 5. understudy: no feelings, no record
    l3 = sent()
    h3 = pe.load_letter(conn, l3)
    check("none: empty feelings apply nothing", pe.apply_letter_feelings(conn, nid, pid, [], l3, letter=h3) == [])
    pe._understudy_reply(conn, h3, pe._now_abs(conn))
    check("none: no felt, no line", "felt" not in pe.load_letter(conn, l3)
          and pe.felt_payload(conn, pe.load_letter(conn, l3), pid) == {})
    close_world(db, conn)


if __name__ == "__main__":
    try:
        scenario()
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check(f"scenario crashed: {exc}", False)
    P, F = PL.PASSED, PL.FAILED
    print(f"letter felt probe: {len(P)}/{len(P) + len(F)} checks passed"
          + ("" if not F else "  FAILURES: " + "; ".join(F)))
    try:
        import shutil
        shutil.rmtree(PL.WORK_DIR, ignore_errors=True)
    except Exception:
        pass
    sys.exit(1 if F else 0)
