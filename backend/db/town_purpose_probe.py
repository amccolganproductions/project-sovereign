"""Town-duty purpose probe (inn-arrival W9b): the lord's town duties fill his PURPOSE like a council motion.

TP1  db/town_purpose.fill_for_lord fills purpose (+15) for the LORD (the player, no regent) and nobody
     else: an NPC presider, a stand-in under regency, a kind outside KINDS fill nothing.
TP2  The latch is once per (game day, settlement, kind), PERSISTED (GameState.justice_state): a second
     call, and a second call after the module memo is lost (a save and a reload), fill nothing; the next
     day, another settlement and another kind each fill again.
TP3  The hooks: sitting in the keep with a riding head on render day (render_day._hear_accounts), a doom
     from the chair of a town court (town_court.witness_judgement), a public judgement the lord staged
     (public_justice.stage), a hallmote the lord sat and ruled (village_life.settle_matter) each fill
     once; the reeve's own ruling at a hallmote (the lord away) and a head in another room fill nothing.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_purpose_probe
"""
import datetime
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="town_purpose_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "town_purpose_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


def run(conn):
    from db import needs
    from db import regency
    from db import render_day
    from db import town_court
    from db import town_purpose as tp
    from db import village_life as vl
    from db import public_justice as pj
    from db.placeholder_generator import insert_placeholder_char

    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
    for cid, nm in (("probe_tp_npc", "Reeve Rolf"), ("probe_tp_a", "Ann Plough"), ("probe_tp_b", "Bob Furrow")):
        insert_placeholder_char(conn, cid, nm, datetime.date(1030, 5, 1), "Male",
                                is_noble=False, roles=["Resident"], dynasty="")
    base = 400000 * 1440 + 600
    clock = {"now": base}

    # 2026-12-07 (Vitals M1 commit 1e9d1357): `purpose` was retired from needs.read()
    # (RETIRED_NEEDS), and needs.fill(..., purpose=15) is now a safe compatibility no-op while
    # town_purpose.fill_for_lord retains its lord-only gate and persisted (day, settlement, kind)
    # latch in GameState.justice_state["town_purpose"]. Track actual needs.fill(purpose=...)
    # deliveries AND persisted latch entries so TP1/TP2/TP3 still verify every contract.
    from db import justice_engine as je
    _real_fill = needs.fill
    _purpose_ledger = {"total": 0}

    def _spy_fill(c, cid, now_min, why="", tag="needs", **deltas):
        res = _real_fill(c, cid, now_min, why=why, tag=tag, **deltas)
        if cid == pid and deltas.get("purpose"):
            _purpose_ledger["total"] += int(deltas["purpose"])
        return res

    needs.fill = _spy_fill
    try:
        def purpose():
            return _purpose_ledger["total"]

        def low():
            _purpose_ledger["total"] = 20

        def latched_keys():
            rec = (je._load_state(conn) or {}).get(tp.STATE_KEY) or {}
            return set(rec.get("done") or ())

        def fill(kind, sid, cid=None, now=None):
            low()
            before = purpose()
            got = tp.fill_for_lord(conn, kind, sid, pid if cid is None else cid,
                                   clock["now"] if now is None else now)
            return got, purpose() - before

        # ---- TP1 who ---------------------------------------------------------------------------------
        low()
        got, d = fill("hallmote", "set_a")
        check("TP1 the lord's duty fills purpose by 15",
              got and d == tp.PURPOSE_FILL == 15 and "set_a|hallmote" in latched_keys(), f"{got} {d}")
        tp.reset_memo()
        got, d = fill("hallmote", "set_npc", cid="probe_tp_npc")
        check("TP1 an NPC presider fills nothing (and does not spend the latch)",
              not got and d == 0 and "set_npc|hallmote" not in latched_keys(), f"{got} {d}")
        got, d = fill("nonsense", "set_b")
        check("TP1 a kind outside the list fills nothing", not got and d == 0)
        real = regency.under_regency
        regency.under_regency = lambda conn_, cid: True
        try:
            got, d = fill("court", "set_reg")
            check("TP1 a stand-in under regency fills nothing",
                  not got and d == 0 and "set_reg|court" not in latched_keys(), f"{got} {d}")
        finally:
            regency.under_regency = real
        got, d = fill("court", "set_reg")
        check("TP1 ... and the lord himself, back, fills (the refusal did not eat the latch)",
              got and d == 15 and "set_reg|court" in latched_keys())

        # ---- TP2 the latch ------------------------------------------------------------------------------
        got, d = fill("hallmote", "set_a")
        check("TP2 the same (day, settlement, kind) fills once", not got and d == 0, f"{got} {d}")
        tp.reset_memo()
        got, d = fill("hallmote", "set_a")
        check("TP2 ... and still once after the memo is lost (the latch is persisted)", not got and d == 0)
        got, d = fill("hallmote", "set_b")
        check("TP2 another settlement fills", got and d == 15)
        got, d = fill("render", "set_a")
        check("TP2 another kind fills", got and d == 15)
        clock["now"] += 1440
        got, d = fill("hallmote", "set_a")
        check("TP2 the next day fills again", got and d == 15, f"{got} {d}")

        # ---- TP3 the hooks ------------------------------------------------------------------------------
        clock["now"] = base + 5 * 1440
        # render day: the lord and a riding head in the same keep room
        from db import idle_engine as ie
        keep_room = next((r[0] for r in rows(
            "MATCH (n:LocationNode) WHERE n.type = 'Room' RETURN n.id ORDER BY n.id LIMIT 400")
            if ie.fort_of_room(conn, r[0])), None)
        other_room = next((r[0] for r in rows(
            "MATCH (n:LocationNode) WHERE n.type = 'Room' RETURN n.id ORDER BY n.id LIMIT 400")
            if r[0] != keep_room and ie.fort_of_room(conn, r[0])), None)
        check("TP3 the world has two keep rooms", keep_room and other_room)
        tp.reset_memo()
        low()
        b0 = purpose()
        render_day._hear_accounts(conn, {"probe_tp_a": "town_x"}, {pid: keep_room, "probe_tp_a": other_room},
                                  clock["now"], clock["now"] // 1440)
        check("TP3 a head in another room is not heard", purpose() == b0, f"{b0}->{purpose()}")
        render_day._hear_accounts(conn, {"probe_tp_a": "town_x"}, {pid: keep_room, "probe_tp_a": keep_room},
                                  clock["now"], clock["now"] // 1440)
        check("TP3 render day: the lord in the keep with the reeve hears his account (+15)",
              purpose() == b0 + 15, f"{b0}->{purpose()}")
        b1 = purpose()
        for _ in range(3):
            render_day._hear_accounts(conn, {"probe_tp_a": "town_x"}, {pid: keep_room, "probe_tp_a": keep_room},
                                      clock["now"] + 30, clock["now"] // 1440)
        check("TP3 render day: the pulses that follow fill nothing (latched)", purpose() == b1)

        # a hallmote the lord sat and ruled / the reeve ruled alone
        def matter(i):
            return {"i": i, "kind": "boundary", "claimant": "probe_tp_a", "respondent": "probe_tp_b",
                    "pence": 6, "state": "open", "ref": "", "crime": ""}
        ev = {"id": "ev_hm_probe_village_x", "village": "probe_village_x", "county": "", "reeve": "",
              "village_name": "Probeton", "start": clock["now"]}
        low()
        b0 = purpose()
        vl.settle_matter(conn, ev, matter(0), "against", "probe_tp_npc", clock["now"], [], None, {})
        check("TP3 a hallmote the reeve ruled alone (lord away) fills nothing", purpose() == b0, f"{b0}->{purpose()}")
        vl.settle_matter(conn, ev, matter(5), "against", "probe_tp_npc", clock["now"], [], pid, {})
        check("TP3 the reeve ruled with the lord merely watching: nothing filled", purpose() == b0, f"{b0}->{purpose()}")
        vl.settle_matter(conn, ev, matter(1), "against", pid, clock["now"], [], pid, {})
        check("TP3 a hallmote ruling the lord gave fills (+15)", purpose() == b0 + 15, f"{b0}->{purpose()}")
        b1 = purpose()
        vl.settle_matter(conn, ev, matter(2), "against", pid, clock["now"], [], pid, {})
        check("TP3 his second ruling the same day at the same hallmote is the same day's work", purpose() == b1)

        # a doom from the chair of a town court
        ev_id = town_court.event_id("probe_town_y", clock["now"] // 1440)
        case = {"id": "case_probe_tp", "accused_id": "probe_tp_b"}
        low()
        b0 = purpose()
        town_court.witness_judgement(conn, ev_id, case, "bot", pid, clock["now"], {}, "probe_hall_room")
        check("TP3 a town court doom the lord gave fills (+15)", purpose() == b0 + 15, f"{b0}->{purpose()}")

        # a public judgement the lord staged
        from db import punishments as pun
        low()
        b0 = purpose()
        county = (rows("MATCH (co:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode {type: 'Settlement'}) "
                       "RETURN co.id ORDER BY co.id LIMIT 1") or [[""]])[0][0]
        case2 = {"id": "case_probe_tp2", "accused_id": "probe_tp_b", "fort_id": "", "county_id": county}
        county_town = pun._town_of(conn, county)
        if county_town:
            r_npc = pj.stage(conn, dict(case2, id="case_probe_tp3"), "stocks", clock["now"], "probe_tp_npc")
            check("TP3 a public judgement an NPC judge staged fills nothing", purpose() == b0, f"{b0}->{purpose()}")
            r_lord = pj.stage(conn, case2, "stocks", clock["now"], pid)
            check("TP3 a public judgement the lord staged fills (+15)",
                  r_lord and purpose() == b0 + 15, f"{r_lord} {b0}->{purpose()}")
        else:
            check("TP3 the probe's accused has a county town to stage in", False, str(county_town))
    finally:
        needs.fill = _real_fill


if __name__ == "__main__":
    sys.exit(main())
