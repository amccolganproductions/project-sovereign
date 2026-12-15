"""town_enrich_probe - the background writing of souls the lord MEANS to meet (Towns B8).

Pure probe (no world, no model): the REAL idle_engine ranked queue and the real
`_enrich_job`, with only `_accost_enrich` stubbed, driven through db/town_enrich with a
fake connection. Pins the user's rule of 2026-11-12: passing a soul queues nobody;
dwelling (or hovering) queues her; walking away before her sheet starts drops her (a sheet
in flight finishes); a keeper at a door and the parties of a live matter are queued and
never dropped; a written (or dead) soul is never queued.
"""
import contextlib
import io
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from db import idle_engine as ie  # noqa: E402
from db import town_enrich as te  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f" -- {detail}" if detail else ""))


def wait_until(pred, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.005)
    return bool(pred())


class _Res:
    def __init__(self, rows):
        self.rows = list(rows)

    def has_next(self):
        return bool(self.rows)

    def get_next(self):
        return self.rows.pop(0)


class FakeConn:
    """Answers only the placeholder/dead read of town_enrich._thin_and_alive."""

    def __init__(self, souls):
        self.souls = souls          # cid -> (is_placeholder, is_dead)

    def execute(self, q, p=None):
        row = self.souls.get((p or {}).get("id"))
        return _Res([row] if row is not None else [])


def main():
    orig_accost = ie._accost_enrich
    saved = (dict(ie._ENRICH_LIMIT), set(ie._ENRICH_INFLIGHT), dict(ie._ENRICH_ORDER), ie._ENRICH_SEQ)
    orig_nollm = os.environ.get("SOVEREIGN_NO_LLM")
    orig_keeper = te.keeper_of
    lock = threading.Lock()
    started, finished = [], []
    release = {}

    def stub_accost(conn, cid):
        with lock:
            started.append(cid)
        ev = release.get(cid)
        if ev is not None:
            ev.wait(timeout=8.0)
        with lock:
            finished.append(cid)
        return True

    def reset():
        with ie._ENRICH_GATE:
            ie._ENRICH_INFLIGHT.clear()
            ie._ENRICH_ORDER.clear()
            ie._ENRICH_LIMIT.update({"n": 1, "running": 0, "hold": False, "only": None})
            ie._ENRICH_GATE.notify_all()
        with lock:
            started.clear()
            finished.clear()
            release.clear()
        te.reset()

    def waiting():
        return sorted(c for c, _r, s in ie.enrich_queue_snapshot() if s == "waiting")

    def ranks():
        return {c: r for c, r, _s in ie.enrich_queue_snapshot()}

    conn = FakeConn({
        "S1": (True, False), "S2": (True, False), "S3": (True, False), "S4": (True, False),
        "W": (False, False), "D": (True, True), "K1": (True, False),
        "P1": (True, False), "P2": (True, False), "P3": (False, False),
    })
    out = io.StringIO()
    try:
        os.environ.pop("SOVEREIGN_NO_LLM", None)
        ie._accost_enrich = stub_accost
        with contextlib.redirect_stdout(out):
            reset()
            # A holder takes the one sheet slot so everything after it WAITS (not started).
            release["holder"] = threading.Event()
            ie.enqueue_enrichment(conn, "holder", why="probe", rank=ie.ENRICH_RANK_NOW)
            ok_h = wait_until(lambda: started == ["holder"])

            # T1. Passing by queues nobody: an empty held set is a no-op.
            q, d = te.note_street(conn, "T", [])
            # T2. A written soul and a dead one are never queued.
            q2, d2 = te.note_street(conn, "T", ["W", "D"])
            # T3. Dwelling queues her, at ARRIVAL rank.
            q3, _ = te.note_street(conn, "T", ["W", "S1"])
            r3 = ranks().get("S1")
            w3 = waiting()
            # T4. Walking away before her sheet starts drops her.
            q4, d4 = te.note_street(conn, "T", [])
            gone4 = wait_until(lambda: ie.enrich_pending() == 1)
            w4 = waiting()
            # T5. Re-dwelling after a drop queues her afresh.
            q5, _ = te.note_street(conn, "T", ["S1"])
            # T6. A second pass of the same set does not re-queue (idempotent).
            q6, _ = te.note_street(conn, "T", ["S1"])
            te.note_street(conn, "T", [])
            wait_until(lambda: ie.enrich_pending() == 1)

            # T7. A soul the lord then MEETS (rank 0 enqueue) is not dropped on walking away.
            te.note_street(conn, "T", ["S3"])
            ie.enqueue_enrichment(conn, "S3", why="met the lord", rank=ie.ENRICH_RANK_NOW)
            q7, d7 = te.note_street(conn, "T", [])
            time.sleep(0.1)
            w7 = waiting()
            # T8. A keeper at a door is queued at ARRIVAL and walking away never drops her.
            te.keeper_of = lambda c, sid: "K1"
            k8 = te.note_door(conn, "shop1")
            te.note_street(conn, "T", ["S2"])
            te.note_street(conn, "T", [])
            time.sleep(0.1)
            w8 = waiting()
            r8 = ranks().get("K1")
            # T9. A door with no keeper queues nobody.
            te.keeper_of = lambda c, sid: None
            k9 = te.note_door(conn, "shop2")
            # T10. A live matter's parties standing in the town are queued, once.
            from db import petitions
            orig_pet = petitions.open_petitions
            petitions.open_petitions = lambda c: [
                {"id": "petition:P1:1", "cid": "P1", "target_cid": "P3"},
                {"id": "petition:P2:1", "cid": "P2", "target_cid": ""},
            ]
            try:
                where = {"P1": "T", "P2": "ELSEWHERE", "P3": "T"}
                m10 = te.note_town(conn, "T", lambda c: where.get(c, ""))
                m10b = te.note_town(conn, "T", lambda c: where.get(c, ""))
            finally:
                petitions.open_petitions = orig_pet
            te.note_street(conn, "T", [])
            time.sleep(0.1)
            w10 = waiting()
            r10 = ranks().get("P1")

            # T11. A sheet IN FLIGHT finishes when he walks away.
            release["holder"].set()
            release["S4"] = threading.Event()
            ok_run = wait_until(lambda: ie.enrich_running() == 0 and ie.enrich_pending() == len(w10))
        # (the queue drains in rank order; S4 is a fresh street soul behind the drained ones)
        with contextlib.redirect_stdout(out):
            wait_until(lambda: ie.enrich_pending() == 0, timeout=8.0)
            reset()
            release["S4"] = threading.Event()
            te.note_street(conn, "T", ["S4"])
            run11 = wait_until(lambda: "S4" in started)
            q11, d11 = te.note_street(conn, "T", [])
            release["S4"].set()
            fin11 = wait_until(lambda: "S4" in finished)

        with contextlib.redirect_stdout(out):
            # G1.1 a street soul re-held while her dropped entry still waits keeps her tag
            reset()
            holder_ev = release["holder"] = threading.Event()
            ie.enqueue_enrichment(conn, "holder", why="probe", rank=ie.ENRICH_RANK_NOW)
            wait_until(lambda: started == ["holder"])
            te.note_street(conn, "T", ["S1"])
            te.note_street(conn, "T", [])                       # dropped, entry still in flight
            q_g1, _ = te.note_street(conn, "T", ["S1"])         # re-held
            _, d_g1 = te.note_street(conn, "T", [])             # walks away again
            w_g1 = bool(ie._ENRICH_ORDER.get("S1", {}).get("dropped"))
            # G1.1b a keeper/matter enqueue still clears the tag (she is then undroppable)
            te.note_street(conn, "T", ["S2"])
            ie.enqueue_enrichment(conn, "S2", why="keeper", rank=ie.ENRICH_RANK_ARRIVAL)
            _, d_g1b = te.note_street(conn, "T", [])

            # G1.2 /intent: every Kuzu read comes before the first enqueue
            reset()
            log = []

            class LogConn(FakeConn):
                def execute(self, q, p=None):
                    log.append("read")
                    return FakeConn.execute(self, q, p)

            lconn = LogConn(conn.souls)
            orig_enq = ie.enqueue_enrichment

            def logged_enq(*a, **k):
                log.append("enq")
                return orig_enq(*a, **k)

            ie.enqueue_enrichment = logged_enq
            orig_mp = te.matter_parties
            te.matter_parties = lambda c, sid, loc: ["P1"]
            te.keeper_of = lambda c, sid: "K1"
            try:
                te.note_intent(lconn, "T", lambda c: "T", ["S1"], door="shop1", player_id="")
            finally:
                ie.enqueue_enrichment = orig_enq
            enq_at = log.index("enq") if "enq" in log else -1
            reads_after = "read" in log[enq_at:] if enq_at >= 0 else True
            n_enq = log.count("enq")

            # G1.5 leaving the street forgets the last town: matters are read again on return
            reset()
            calls = []
            te.matter_parties = lambda c, sid, loc: calls.append(sid) or []
            te.note_intent(conn, "T", lambda c: "T", [], None, "")        # enters
            te.note_intent(conn, "T", lambda c: "T", ["S1"], None, "")    # dwells: no re-read
            n_mid = len(calls)
            te.note_intent(conn, "T", lambda c: "T", [], None, "")        # leaves (dispose)
            te.note_intent(conn, "T", lambda c: "T", [], None, "")        # returns
            n_end = len(calls)
            te.matter_parties = orig_mp

            # G1.3 a world switch clears the module's memory
            te._LAST_TOWN["id"] = "OLD"
            te._STREET["S9"] = "OLD"
            ie.reset_town_memos()
            g13 = te._LAST_TOWN["id"] == "" and not te._STREET

            # G1.4 a signed building outside the shop and venue tables still has its keeper
            from db import shop_names, venue_menu
            orig_lk, orig_vk = shop_names._living_keeper, venue_menu.keeper_of
            shop_names._living_keeper = lambda c, sid, sub: {"cid": "PRIEST", "name": "x"} if sub == "Church" else None
            venue_menu.keeper_of = lambda c, sid: None

            class StructConn:
                def execute(self, q, p=None):
                    return _Res([["Structure", '{"charter_subcategory": "Church"}']])
            try:
                te.keeper_of = orig_keeper
                k_g14 = te.keeper_of(StructConn(), "church1")
            finally:
                shop_names._living_keeper, venue_menu.keeper_of = orig_lk, orig_vk
            holder_ev.set()
            reset()

        check("G1.1 a re-held dropped street soul is queued again and dropped again on walking away",
              q_g1 == ["S1"] and d_g1 == ["S1"] and w_g1, f"{q_g1} {d_g1} {w_g1}")
        check("G1.1b a keeper enqueue on a street soul still makes her undroppable", d_g1b == [], str(d_g1b))
        check("G1.2 /intent does every Kuzu read before the first enqueue",
              n_enq >= 2 and not reads_after, f"{log}")
        check("G1.5 leaving the street makes a return re-read the town's matters",
              n_mid == 1 and n_end == 2, f"{n_mid} {n_end}")
        check("G1.3 reset_town_memos clears town_enrich", g13)
        check("G1.4 a church's keeper is found beyond the shop and venue tables", k_g14 == "PRIEST", str(k_g14))
        check("holder took the slot", ok_h)
        check("T1 passing by (nobody held) queues nobody", q == [] and d == [] and "S1" not in waiting())
        check("T2 a written and a dead soul are never queued", q2 == [] and d2 == [])
        check("T3 dwelling queues the thin soul only, at ARRIVAL rank",
              q3 == ["S1"] and r3 == ie.ENRICH_RANK_ARRIVAL and w3 == ["S1"], f"{q3} {r3} {w3}")
        check("T4 walking away before her sheet starts drops her", d4 == ["S1"] and gone4 and w4 == [],
              f"{d4} {w4}")
        check("T5 dwelling again after a drop queues her afresh", q5 == ["S1"], str(q5))
        check("T6 the same set again queues nobody new", q6 == [], str(q6))
        check("the dropped soul's sheet never started", "S1" not in started)
        check("T7 a soul he then met (rank 0) is NOT dropped when he walks away",
              d7 == [] and "S3" in w7, f"{d7} {w7}")
        check("T8 a keeper at a door is queued at ARRIVAL and is never dropped",
              k8 == "K1" and "K1" in w8 and r8 == ie.ENRICH_RANK_ARRIVAL, f"{k8} {w8} {r8}")
        check("T8b a street soul dropped beside her", "S2" not in w8, str(w8))
        check("T9 a door with no keeper queues nobody", k9 is None)
        check("T10 a live matter's parties in the town are queued once; elsewhere/written are not",
              m10 == ["P1"] and m10b == [] and "P2" not in w10 and "P3" not in w10, f"{m10} {m10b} {w10}")
        check("T10b matter parties are never dropped and queue at ARRIVAL",
              "P1" in w10 and r10 == ie.ENRICH_RANK_ARRIVAL, f"{w10} {r10}")
        check("T11 a sheet already in flight finishes when he walks away",
              run11 and d11 == [] and fin11, f"{run11} {d11} {fin11}")
    finally:
        ie._accost_enrich = orig_accost
        te.keeper_of = orig_keeper
        with ie._ENRICH_GATE:
            ie._ENRICH_LIMIT.clear()
            ie._ENRICH_LIMIT.update(saved[0])
            ie._ENRICH_INFLIGHT.clear()
            ie._ENRICH_INFLIGHT.update(saved[1])
            ie._ENRICH_ORDER.clear()
            ie._ENRICH_ORDER.update(saved[2])
            ie._ENRICH_SEQ = saved[3]
            ie._ENRICH_GATE.notify_all()
        te.reset()
        if orig_nollm is None:
            os.environ.pop("SOVEREIGN_NO_LLM", None)
        else:
            os.environ["SOVEREIGN_NO_LLM"] = orig_nollm

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
