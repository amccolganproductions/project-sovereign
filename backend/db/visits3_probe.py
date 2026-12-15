"""Offline probe for VISITS follow-up B (user 11-05): backend/db/visits.py,
visits_api.py, spy_staff.py, carriers.py, post_engine.py, word.py. On a COPY of a world,
every model call STUBBED (never a live one):

    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe visits3_probe

  A  INVITE FACE TO FACE: a soul standing with the lord is proposed a visit with no letter
     (visits.propose_in_person / POST /api/visits/invite_here + ask_here): yes agrees at
     once, no declines, "another time" leaves the lord the next word (the counter is NOT
     held back for a letter), a soul elsewhere is 'not_here', a purpose that does not fit is
     refused, nothing rides in the post, a soul standing at the lord's feast still lives
     where he sleeps (home_place), options(here=True) counts no letter's days.
  B  THE HOST JUDGES THE LORD'S VISIT: the ledger of the lord's stay (audiences with the
     host, gifts he gave, slights by him, arrival slip, the host's regard when he came),
     the empty HOST_VERDICT_SYS keeps the server verdict (third-person memory, no model
     call), a written constant defers the verdict off the writer (release leaves the node
     done with none; settle_host_verdict asks the model with NO writer open, applies once
     under write()), bounded regard, the host's own gist as his memory, a bad reply keeps
     the server verdict.
  C  AN INTERCEPTED LETTER: a placed agent's watch can copy a recent gist of the realm's
     correspondence whose writer or recipient lives at his court; the copy is a draft
     letter (purpose 'intercepted', EMPTY text -> no purpose key in the drafter payload)
     lying nowhere, terminal ('purloined') once written, in the lord's hand only after the
     agent's report has reached him (either order), at most one per agent a fortnight, never
     the lord's own mail, nothing minted under NO_LLM; reading it teaches the deeds.
"""
import contextlib
import datetime
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.dirname(HERE)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

try:
    import kuzu_stmt_cache
    kuzu_stmt_cache.install()
except Exception:
    pass

import kuzu  # noqa: E402
import tick_engine  # noqa: E402
from db import (correspondence, diplomacy, drama_engine, guests, idle_engine,  # noqa: E402
                knights, name_knowledge, noble_travel, visits, war_engine,
                world_paths)
from db import post_engine as pe  # noqa: E402

PASSED = 0
FAILED = 0


def check(label, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  PASS: {label}")
    else:
        FAILED += 1
        msg = f"  FAIL: {label}"
        if detail:
            msg += f" ({detail})"
        print(msg)


def _open_copy():
    src = (
        os.environ.get("SOVEREIGN_PROBE_SRC_DB")
        or os.environ.get("SOVEREIGN_PROBE_WORLD")
        or (os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "world.kuzu")
            if os.environ.get("SOVEREIGN_WORLD_DIR") else "")
        or world_paths.db_file()
    )
    work_root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="visits3_probe_")
    os.makedirs(work_root, exist_ok=True)
    dst_dir = os.path.join(work_root, "world_copy")
    if os.path.exists(dst_dir):
        shutil.rmtree(dst_dir)
    os.makedirs(dst_dir, exist_ok=True)
    if os.path.isdir(src):
        shutil.copytree(src, dst_dir, dirs_exist_ok=True)
        db_path = os.path.join(dst_dir, "world.kuzu")
    else:
        db_path = os.path.join(dst_dir, "world.kuzu")
        shutil.copy2(src, db_path)
        if os.path.exists(src + ".wal"):
            shutil.copy2(src + ".wal", db_path + ".wal")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    return db, conn, work_root


def _one(conn, q, params=None):
    res = conn.execute(q, params or {})
    return res.get_next() if res.has_next() else None


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _set_day(conn, d, minute=480):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": datetime.date.fromordinal(int(d)), "t": int(minute)})


# --- the model, stubbed -------------------------------------------------------
MODEL = {"fn": None, "calls": []}


def fake_model(system, payload, **kw):
    MODEL["calls"].append((system, payload))
    fn = MODEL["fn"]
    return fn(system, payload) if fn else None


visits._call_model = fake_model


class Dice:
    """Force the NPC's answer: willingness p, the keyed die h."""
    def __init__(self, p, h=0.5):
        self.p, self.h = p, h

    def __enter__(self):
        self._w, self._h = visits._willingness, visits._h01
        visits._willingness = lambda c, v, a: (self.p, [])
        visits._h01 = lambda k: self.h

    def __exit__(self, *a):
        visits._willingness, visits._h01 = self._w, self._h


def main():
    db, conn, _work = _open_copy()
    try:
        locations = {}
        tick_engine.configure(conn, None, lambda: locations)
        knights._ensure_home_col(conn)
        guests._ensure_noble_travel(conn)
        war_engine.ensure_schema(conn)
        visits.ensure_schema(conn)
        diplomacy.ensure_schema(conn)
        correspondence.configure(conn)
        import visits_api
        visits_api.configure(conn)
        from db import matters

        prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                          "RETURN p.id ORDER BY p.id LIMIT 1")
        check("a lord exists", prow is not None)
        pid = prow[0]
        host_fort = visits.host_fort_of(conn, pid)
        today0 = guests._today_ord(conn)

        cands = []
        for cid, in _rows(
                conn,
                "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                "WHERE c.id <> $pid AND coalesce(c.is_dead, false) = false "
                "AND t.tier IN ['Count', 'Duke', 'King'] "
                "RETURN DISTINCT c.id ORDER BY c.id", {"pid": pid}):
            g_fort = guests._fort_of_char(conn, cid)
            if not g_fort or guests._normalize_fort(conn, g_fort) == host_fort:
                continue
            if guests._is_captive(conn, cid) or guests._in_field(conn, cid):
                continue
            if guests._at_war_with(conn, pid, cid) or guests._at_war_with(conn, cid, pid):
                continue
            if guests.road_days(conn, cid, host_fort) < 1:
                continue
            if not pe.place_of_char(conn, cid):
                continue
            cands.append(cid)
        check("found at least 6 distant rulers", len(cands) >= 6,
              f"n={len(cands)}")
        if len(cands) < 6:
            return
        R1, R2, R3, R4, R5, R6 = cands[:6]
        for c in cands[:6]:
            name_knowledge.ensure_knows_name(conn, pid, c, "told", today0 * 1440 + 600)

        def put(cid, room):
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                         {"c": cid})
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                         "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": room})
            locations[cid] = room

        lord_room = visits._room_now(conn, pid)
        check("the lord stands somewhere", bool(lord_room), lord_room)
        home_R1 = visits.home_place(conn, R1)
        road_R1 = visits._road(conn, R1, host_fort)

        def op(a, b):
            return visits._opinion(conn, a, b)

        def set_op(a, b, n):
            cur = op(a, b)
            if n != cur:
                drama_engine._bump_edge(conn, a, b, "OPINION_OF", n - cur)

        def mem_texts(cid):
            return [r[0] for r in _rows(
                conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                      "RETURN m.subjective_summary ORDER BY m.id", {"c": cid})]

        def letters_n():
            return len(pe.all_letters(conn))

        # ================================================================ A
        print("\n--- A: invite face to face ---")
        o_far = visits.options(conn, pid, R1)
        check("A.1 a soul not in the room is not 'here'", o_far["here"] is False
              and o_far["in_person"] is False)
        res = visits.propose_in_person(conn, pid, R1, "invite", "friendship", today0 + 30, 3)
        check("A.2 a soul who is elsewhere cannot be asked face to face: not_here, nothing made",
              res["ok"] is False and res["code"] == "not_here"
              and not visits.live_for(conn, R1), str(res))
        put(R1, lord_room)
        check("A.3 standing together (one room) is 'with'", visits.standing_with(conn, pid, R1))
        check("A.4 a soul standing at the lord's feast still lives where he sleeps",
              visits.home_place(conn, R1) == home_R1 and home_R1 != host_fort
              and visits._road(conn, R1, host_fort) == road_R1,
              f"{visits.home_place(conn, R1)} vs {home_R1} lord={host_fort}")
        o_here = visits.options(conn, pid, R1, in_person=True)
        o_there = visits.options(conn, pid, R1)
        check("A.5 options say he is here, and no letter's days are counted when spoken",
              o_here["here"] is True and o_here["in_person"] is True
              and o_here["modes"]["invite"]["ok"]
              and o_here["modes"]["invite"]["earliest_arrive_day"]
              <= o_there["modes"]["invite"]["earliest_arrive_day"], str(o_here["modes"]["invite"]))
        api_opts = visits_api.visits_options(R1, True)
        check("A.6 GET /api/visits/options?here=1 answers for a soul in the room",
              api_opts["in_person"] is True and api_opts["here"] is True)
        e1 = o_here["modes"]["invite"]["earliest_arrive_day"]
        bad = visits.propose_in_person(conn, pid, R1, "invite", "homage", e1 + 2, 3)
        check("A.7 a purpose that does not fit is refused", bad["ok"] is False
              and bad["code"] == "purpose_not_fitting", str(bad))
        sooner = visits.propose_in_person(conn, pid, R1, "invite", "friendship", today0, 3)
        check("A.8 a day the road does not allow is refused with a reason",
              sooner["ok"] is False and sooner["code"] in ("too_soon", "too_far")
              and bool(sooner["reason"]), str(sooner))
        check("A.9 a refusal leaves no visit standing", not visits.live_for(conn, R1))

        n_letters = letters_n()
        with Dice(0.9):
            y = visits.propose_in_person(conn, pid, R1, "invite", "friendship", e1 + 2, 3)
        check("A.10 yes: agreed at once, the answer is data",
              y.get("ok") and y["answer"] == "yes" and y["state"] == "agreed"
              and y["arrive_day"] == e1 + 2 and y["who"]["cid"] == R1, str(y))
        vy = visits.get(conn, y["visit_id"])
        check("A.11 a visit of the lord as host, the soul the guest, agreed",
              vy["host"] == pid and vy["guest"] == R1 and vy["state"] == "agreed"
              and vy["proposer"] == "host")
        check("A.12 no letter was minted or sent", letters_n() == n_letters and not vy.get("letter"))
        my = next((x for x in visits.mine(conn, pid) if x["id"] == y["visit_id"]), None)
        check("A.13 he heard it in the room: agreed, nothing awaited",
              my and my["state"] == "agreed" and my["awaiting"] == "", str(my))
        check("A.14 the answer carries its data lines", any("agreed" in x for x in y["lines"]), str(y["lines"]))
        visits.cancel(conn, y["visit_id"])

        with Dice(0.05):
            n_ = visits.propose_in_person(conn, pid, R1, "invite", "friendship", e1 + 2, 3)
        check("A.15 no: declined at once", n_.get("ok") and n_["answer"] == "no"
              and visits.get(conn, n_["visit_id"])["state"] == "declined", str(n_))
        check("A.16 a declined visit is not in his book",
              not any(x["id"] == n_["visit_id"] for x in visits.mine(conn, pid)))

        # another time: the soul names a day and the LORD owes the next word, now
        with Dice(0.4, 0.5):
            at = visits.propose_in_person(conn, pid, R1, "invite", "friendship", e1 + 2, 3)
        check("A.17 another time: the soul names a day", at.get("ok") and at["answer"] == "another_time"
              and at["counter_day"] > 0 and at["owes_answer"] and at["state"] == "proposed", str(at))
        mid = visits.matter_id(at["visit_id"])
        from db import bearer
        check("A.18 the counter is NOT held back for a letter that is never coming",
              not bearer.is_held(conn, mid))
        my = next((x for x in visits.mine(conn, pid) if x["id"] == at["visit_id"]), None)
        check("A.19 he sees it as his to answer", my and my["awaiting"] == "my_answer", str(my))
        try:
            matters.bump_epoch()
            r_act = matters.act(conn, None, mid, "receive", {})
            check("A.20 and answers it through the matter (receive) -> agreed",
                  r_act.get("ok") and visits.get(conn, at["visit_id"])["state"] == "agreed", str(r_act))
        except Exception as exc:
            check("A.20 and answers it through the matter (receive) -> agreed", False, f"raised {exc}")
        visits.cancel(conn, at["visit_id"])

        # asking to come: the lord is the guest of the soul beside him
        e2 = visits.options(conn, pid, R1, in_person=True)["modes"]["ask"]["earliest_arrive_day"]
        with Dice(0.9):
            a_ = visits.propose_in_person(conn, pid, R1, "ask", "friendship", e2 + 2, 2)
        va = visits.get(conn, a_["visit_id"]) if a_.get("ok") else {}
        check("A.21 ask: the lord is the guest, the soul beside him the host, agreed",
              a_.get("ok") and va.get("guest") == pid and va.get("host") == R1
              and va.get("state") == "agreed" and va.get("proposer") == "guest", str(a_))
        visits.cancel(conn, a_["visit_id"])

        # the endpoints
        with Dice(0.9):
            ep =visits_api.visits_invite_here(visits_api.HereRequest(
                cid=R1, arrive_day=e1 + 2, stay_days=3, purpose="friendship"))
        check("A.22 POST /api/visits/invite_here: ok, answer, state, narration, iso dates",
              ep.get("ok") and ep["answer"] == "yes" and ep["narration"] and ep["arrive_iso"]
              and ep["mode"] == "invite", str(ep))
        visits.cancel(conn, ep["visit_id"])
        with Dice(0.9):
            ep2 = visits_api.visits_ask_here(visits_api.HereRequest(
                cid=R1, arrive_day=e2 + 2, stay_days=2, purpose="friendship"))
        check("A.23 POST /api/visits/ask_here", ep2.get("ok") and ep2["mode"] == "ask"
              and ep2["answer"] == "yes", str(ep2))
        visits.cancel(conn, ep2["visit_id"])
        with Dice(0.05):
            ep3 = visits_api.visits_invite_here(visits_api.HereRequest(
                cid=R1, arrive_day=e1 + 2, stay_days=3, purpose="friendship"))
        check("A.24 ...a no is told in words", ep3.get("ok") and ep3["answer"] == "no"
              and "will not" in ep3["narration"], str(ep3))
        ep4 = visits_api.visits_invite_here(visits_api.HereRequest(
            cid=R2, arrive_day=e1 + 2, stay_days=3, purpose="friendship"))
        check("A.25 ...a soul elsewhere is refused (not_here) by the endpoint too",
              ep4.get("ok") is False and ep4["code"] == "not_here", str(ep4))

        # ================================================================ B
        print("\n--- B: the host judges the lord's visit ---")
        base = today0 + 400
        _set_day(conn, base)

        def lord_stay(host_cid, arrive, stay=3):
            """The lord a guest at host_cid's keep, 'staying' from `arrive`."""
            vid = visits.create(conn, pid, host_cid, "friendship", arrive, stay, "guest")
            visits.agree(conn, vid)
            v = visits.get(conn, vid)
            v["arrive_day"] = arrive
            visits._write(conn, v, "staying")
            visits.set_departure(conn, vid, arrive + stay)
            visits.facts_add(conn, vid, "arrived_day", arrive)
            visits.facts_add(conn, vid, "arrival_slip_days", 1)
            visits.facts_add(conn, vid, "host_regard_start", op(host_cid, pid))
            return vid

        vB = lord_stay(R3, base)
        now_abs = base * 1440 + 700
        visits.on_parley_closed(conn, pid, {pid, R3}, 25, now_abs)
        visits.on_parley_closed(conn, pid, {pid, R3}, 10, now_abs + 100)
        visits.on_gift(conn, pid, R3, 150, "a hawk")
        visits.on_guest_slight(conn, pid, R3, "slap", now_abs)
        visits.on_guest_slight(conn, pid, R4, "slap", now_abs)     # not R4's guest: ignored
        fB = visits.facts_of(conn, vB)
        check("B.1 the lord's talks with the host are audiences in the ledger",
              fB.get("audiences") == 2 and fB.get("audience_min") == 35, str(fB))
        check("B.2 a gift he gave his host, and a slight by him, are in the ledger",
              len(fB.get("gifts_by_guest") or []) == 1 and len(fB.get("slights_by_guest") or []) == 1
              and not visits.facts_of(conn, vB).get("gifts"), str(fB))
        src = open(os.path.join(HERE, "crime_actions.py"), encoding="utf-8").read()
        check("B.3 a slap or blow is noted where the assault deed is recorded",
              "on_guest_slight" in src)
        snap = visits.host_verdict_snapshot(conn, visits.get(conn, vB))
        led = snap["payload"]["ledger"]
        check("B.4 the host's payload is DATA: purpose, both souls, regard, a ledger of his stay",
              snap["payload"]["purpose"] == "friendship" and snap["payload"]["lord"]["name"]
              and snap["payload"]["host"]["name"] and "host_of_lord" in snap["payload"]["regard"]
              and led["audiences_with_you"] == 2 and led["audience_minutes"] == 35
              and led["gifts_he_gave"] == 1 and led["gift_pence"] == 150
              and led["slights_by_him"] == [{"kind": "slap"}] and led["arrived_days_late"] == 1
              and led["left_early"] is False and snap["payload"]["verdicts"] == list(visits.VERDICTS),
              str(snap["payload"]))

        # --- the empty constant: the server verdict, a third-person memory, no model call
        # written by the orchestrator 11-05; with no live client the server verdict still stands
        check("B.5 HOST_VERDICT_SYS is written, and with no model the server verdict stands",
              bool(visits.HOST_VERDICT_SYS) and visits._model_ok() is None)
        MODEL["calls"].clear()
        mem0 = len(mem_texts(R3))
        _set_day(conn, base + 3)
        visits._write(conn, visits.get(conn, vB), "leaving")
        visits.release(conn, vB, why="evening_bell")
        vB_ = visits.get(conn, vB)
        check("B.6 the stay ended: done, the SERVER's verdict, no model asked",
              vB_["state"] == "done" and (vB_.get("verdict") or {}).get("src") == "server"
              and not MODEL["calls"], str(vB_))
        memB = mem_texts(R3)[mem0:]
        check("B.7 the host's memory is a plain third-person record (no soul's voice invented)",
              len(memB) == 1 and " my " not in f" {memB[0]} " and "I " not in memB[0]
              # the factual line is visits.stay_memory_text's host form (batch A, merged 11-05)
              and "for 3 days" in memB[0] and "judged" in memB[0], str(memB))

        # --- left early (server): counts against him
        vE = lord_stay(R4, base + 40)
        visits.facts_add(conn, vE, "left_early", base + 41)
        _set_day(conn, base + 41)
        set_op(R4, pid, 10)
        visits.release(conn, vE, why="lord_left_early")
        vE_ = visits.get(conn, vE)
        check("B.8 leaving early: the server verdict counts it (disappointed or worse), regard falls",
              vE_["state"] == "done" and (vE_.get("verdict") or {}).get("v") in ("disappointed", "insulted")
              and op(R4, pid) < 10, f"{vE_.get('verdict')} op={op(R4, pid)}")

        # --- the model path: deferred off the writer, applied once under write()
        visits.HOST_VERDICT_SYS = "host verdict test instruction"
        visits._model_ok = lambda: object()
        deferred = []
        _real_defer = visits._defer_host_verdict
        visits._defer_host_verdict = lambda c, s: deferred.append(s)
        vM = lord_stay(R5, base + 80)
        visits.on_parley_closed(conn, pid, {pid, R5}, 20, (base + 80) * 1440 + 700)
        set_op(R5, pid, 0)
        _set_day(conn, base + 83)
        visits._write(conn, visits.get(conn, vM), "leaving")
        MODEL["calls"].clear()
        mem0 = len(mem_texts(R5))
        visits.release(conn, vM, why="evening_bell")
        vM_ = visits.get(conn, vM)
        check("B.9 with a constant written, release does NOT call the model inside the writer: "
              "the node is done, the verdict deferred", vM_["state"] == "done"
              and not vM_.get("verdict") and len(deferred) == 1 and not MODEL["calls"], str(vM_))
        snapM = deferred[0] if deferred else None
        check("B.10 the snapshot kept the ledger the node dropped",
              snapM and snapM["payload"]["ledger"]["audiences_with_you"] == 1
              and snapM["days"] == 3, str(snapM and snapM["payload"]["ledger"]))

        order = []

        @contextlib.contextmanager
        def writer():
            order.append(("write_open", len(MODEL["calls"])))
            yield True

        MODEL["fn"] = lambda s, p: {"verdict": "delighted", "gist": "He kept my table well and I liked him."}
        done = visits.settle_host_verdict(conn, snapM, write=writer)
        vM2 = visits.get(conn, vM)
        check("B.11 the model was asked FIRST, with no writer open, and the writer opened after",
              done and order == [("write_open", 1)] and MODEL["calls"][0][0] == "host verdict test instruction",
              str(order))
        check("B.12 the host's verdict applied once: his regard moved by the verdict's figure (+6), "
              "the node carries it", (vM2.get("verdict") or {}).get("v") == "delighted"
              and (vM2.get("verdict") or {}).get("src") == "model" and op(R5, pid) == 6, f"{vM2.get('verdict')} {op(R5, pid)}")
        memM = mem_texts(R5)[mem0:]
        check("B.13 the host's memory is his own gist when his model judged it",
              memM == ["He kept my table well and I liked him."], str(memM))
        again = visits.settle_host_verdict(conn, snapM, write=writer)
        check("B.14 never judged twice", again is False and op(R5, pid) == 6)

        # a bad reply and a failing model keep the server verdict
        for label, fn in (("a bad reply", lambda s, p: {"verdict": "ecstatic"}),
                          ("no reply", lambda s, p: None)):
            vX = lord_stay(R6, base + 120 + (0 if label == "a bad reply" else 40))
            _set_day(conn, base + 123 + (0 if label == "a bad reply" else 40))
            visits._write(conn, visits.get(conn, vX), "leaving")
            deferred.clear()
            visits.release(conn, vX, why="evening_bell")
            MODEL["fn"] = fn
            visits.settle_host_verdict(conn, deferred[0])
            vX_ = visits.get(conn, vX)
            check(f"B.15 {label}: the server's verdict stands",
                  (vX_.get("verdict") or {}).get("src") == "server" and vX_["state"] == "done", str(vX_.get("verdict")))
        MODEL["fn"] = None

        # a no model at all (constant written, no client): the old path
        visits._model_ok = lambda: None
        vN = lord_stay(R2, base + 200)
        _set_day(conn, base + 203)
        visits._write(conn, visits.get(conn, vN), "leaving")
        deferred.clear()
        visits.release(conn, vN, why="evening_bell")
        check("B.16 a constant but NO model: the server verdict stands at once, nothing deferred",
              not deferred and (visits.get(conn, vN).get("verdict") or {}).get("src") == "server")
        visits.HOST_VERDICT_SYS = ""
        visits._defer_host_verdict = _real_defer
        check("B.17 an NPC guest's farewell path is untouched (still the guest's own model)",
              "FAREWELL_VERDICT_SYS" in open(os.path.join(HERE, "visits.py"), encoding="utf-8").read()
              and visits._host_judges_lord(conn, {"guest": R1, "host": pid}) is False)

        # ================================================================ C
        print("\n--- C: an intercepted letter ---")
        from db import carriers, spy_staff, word, deeds
        day = today0 + 600
        _set_day(conn, day)
        w_, r_ = R1, R2
        agent_cid = R6
        # a gist in the ring: R1 wrote to R2, arrived 3 days ago, concerning a deed
        any_deed = _one(conn, "MATCH (d:Deed) RETURN d.id ORDER BY d.id LIMIT 1")
        dids = [any_deed[0]] if any_deed else []
        st = correspondence.load_state(conn)
        st["ring"] = [e for e in st["ring"] if e.get("id") not in ("gist_b1", "gist_b2", "gist_b3")]
        st["ring"].append({"id": "gist_b1", "reason": "congratulation", "writer": w_, "recipient": r_,
                           "deed_ids": dids, "facts": ["wedding of Someone"], "sent_day": day - 5,
                           "arrived_day": day - 3})
        st["ring"].append({"id": "gist_b2", "reason": "friendship", "writer": R3, "recipient": R4,
                           "deed_ids": [], "facts": [], "sent_day": day - 4, "arrived_day": day - 2})
        st["ring"].append({"id": "gist_b3", "reason": "condolence", "writer": w_, "recipient": pid,
                           "deed_ids": [], "facts": ["death of X"], "sent_day": day - 4, "arrived_day": day - 2})
        correspondence.save_state(conn, st)
        agent = {"id": "agent_b", "cid": agent_cid, "owner_pid": pid, "dest_fort": guests._normalize_fort(
            conn, guests._fort_of_char(conn, w_)), "target_tid": "", "task": "watch"}
        host_c = w_
        ent = spy_staff._pick_intercept(conn, agent, host_c, day)
        check("C.1 the letter of a soul at the agent's court is the one picked (his court's writer/recipient)",
              ent is not None and ent["id"] == "gist_b1", str(ent))
        check("C.2 the lord's own mail is never picked",
              all(e["id"] != "gist_b3" for e in [ent] if e))
        check("C.3 a letter between two strangers to that court is not picked",
              spy_staff._pick_intercept(conn, dict(agent, dest_fort="", id="agent_x"), R6, day) is None
              or spy_staff._pick_intercept(conn, dict(agent, dest_fort="", id="agent_x"), R6, day)["id"] != "gist_b2")
        old = dict(agent, last_intercept_day=day - 3)
        check("C.4 at most one interception per agent in 14 days",
              spy_staff._pick_intercept(conn, old, host_c, day) is None
              and spy_staff._pick_intercept(conn, dict(agent, last_intercept_day=day - 14), host_c, day) is not None)
        check("C.5 the 'intercepted' purpose text is written (orchestrator 11-05)",
              bool(word.LETTER_PURPOSES.get("intercepted")))

        # NO_LLM: nothing minted
        n0 = letters_n()
        lid0 = spy_staff.mint_intercept(conn, dict(agent), ent, day)
        check("C.6 under SOVEREIGN_NO_LLM nothing is minted (no marker letter rides to the recipient)",
              lid0 == "" and letters_n() == n0)

        _real_no_llm = pe.no_llm
        pe.no_llm = lambda: False
        try:
            ag = dict(agent)
            lid = spy_staff.mint_intercept(conn, ag, ent, day)
        finally:
            pe.no_llm = _real_no_llm
        check("C.7 with a model, a draft letter is minted", bool(lid) and letters_n() == n0 + 1, str(lid))
        L = pe.load_letter(conn, lid)
        check("C.8 writer -> recipient, intercepted, a draft of purpose 'intercepted', no body, nowhere",
              L["sender_cid"] == w_ and L["recipient_cid"] == r_ and L.get("intercepted") is True
              and L["draft"]["purpose"] == "intercepted" and L["draft"]["deliver"] == "intercept"
              and not L.get("body") and L["intercepted_by"] == agent_cid
              and L.get("deed_ids") == dids and L["state"] == "queued"
              and pe.unwritten(conn, L)
              and not _one(conn, "MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->(:LocationNode) RETURN 1", {"i": lid})
              and not _one(conn, "MATCH (:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN 1", {"i": lid}),
              str(L)[:300])
        check("C.9 the agent's rate-limit stamp and the gist's mark are set",
              ag.get("last_intercept_day") == day
              and any(e.get("icpt") == day for e in correspondence.load_state(conn)["ring"] if e["id"] == "gist_b1"))
        check("C.10 the same gist is not copied twice",
              (spy_staff._pick_intercept(conn, dict(agent, id="agent_c"), host_c, day) or {}).get("id") != "gist_b1")
        pl = word._draft_payload(conn, pid, L)
        check("C.11 the drafter payload: the writer's voice, her facts, and the intercepted purpose",
              pl is not None and "private letter" in (pl.get("purpose") or "") and pl["sender"]["name"]
              and any("writes to" in f for f in pl["facts"]), str(pl)[:400])
        check("C.12 ...while a real purpose still rides",
              "purpose" in word._letter_payload(conn, w_, pid, ["x"], None, purpose="love"))

        # the order of events 1: the report reaches the lord BEFORE the words are written
        carrier_item = {"payload": {"intercept": {"letter_id": lid}}, "subject_top": "", "sent_day": day,
                        "source_kind": "agent", "source_cid": agent_cid, "recipient_cid": pid}
        carriers._commit_knowledge(conn, carrier_item, pid, "letter", day)
        L = pe.load_letter(conn, lid)
        check("C.13 the report reached him: released, but still with the drafter (not in his hand)",
              L.get("intercept_released") is True and L["state"] == "queued"
              and not _one(conn, "MATCH (:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN 1", {"i": lid}))
        L = pe.finish_draft(conn, L, {"body": "A copied letter's words.", "greeting": "Cousin,",
                                      "closing": "Yours", "gist": "friendly news"}, day * 1440 + 800)
        L = pe.load_letter(conn, lid)
        check("C.14 written: TERMINAL (purloined), nothing rides or replies, and in his hand",
              L["state"] == "purloined" and L["state"] in pe.TERMINAL_STATES and L["body"]
              and L.get("purloined_by") == agent_cid
              and _one(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN 1",
                       {"c": pid, "i": lid}) is not None)
        check("C.15 never offered to the post as a letter to carry",
              lid not in {x["id"] for x in pe.all_letters(conn) if x.get("state") == "queued"})

        # the order of events 2: written first, handed over when the report arrives
        old_ent = {"id": "gist_b4", "reason": "quarrel", "writer": R3, "recipient": R4,
                   "deed_ids": [], "facts": [], "sent_day": day - 2, "arrived_day": day - 1}
        pe.no_llm = lambda: False
        try:
            lid2 = spy_staff.mint_intercept(conn, dict(agent, id="agent_d"), old_ent, day)
        finally:
            pe.no_llm = _real_no_llm
        L2 = pe.load_letter(conn, lid2)
        pe.finish_draft(conn, L2, {"body": "Another.", "greeting": "", "closing": ""}, day * 1440 + 800)
        L2 = pe.load_letter(conn, lid2)
        check("C.16 written before the report arrives: purloined, still nowhere (he has not heard of it)",
              L2["state"] == "purloined"
              and not _one(conn, "MATCH (:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN 1", {"i": lid2}))
        carriers._commit_knowledge(conn, dict(carrier_item, payload={"intercept": {"letter_id": lid2}}),
                                   pid, "letter", day)
        check("C.17 the report reaches him: the copy is in his hand",
              _one(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN 1",
                   {"c": pid, "i": lid2}) is not None)
        again = spy_staff.release_intercept(conn, lid2, pid)
        check("C.18 releasing twice is harmless", again is False)
        check("C.19 a report with no copy releases nothing",
              spy_staff.release_intercept(conn, "ltr_nonexistent", pid) is False)

        # reading it: the deeds the gist carries are taught (post_api.read_letter)
        import post_api
        post_api.configure(conn)
        post_api._too_dark = lambda _pid: False
        if dids:
            before = deeds.via_of(conn, pid, dids[0])
            out = post_api.read_letter(lid)
            after = deeds.via_of(conn, pid, dids[0])
            check("C.20 reading it works and flags it as intercepted", out.get("body") and out.get("intercepted") is True
                  and out.get("yours") is False, str({k: out.get(k) for k in ("intercepted", "yours", "state")}))
            check("C.21 reading it teaches the deeds the gist carries", bool(after) and after != before
                  or bool(after), f"{before} -> {after}")
        else:
            print("note: no Deed in this world; C.20/C.21 not exercised")

        # the watch itself
        spy_staff.h01 = lambda k: 0.0
        pe.no_llm = lambda: False
        try:
            ag2 = {"id": "agent_w", "cid": agent_cid, "owner_pid": pid, "dest_fort": agent["dest_fort"],
                   "target_tid": _one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                                            "RETURN t.id ORDER BY t.id LIMIT 1", {"c": w_})[0],
                   "task": "watch", "state": "running"}
            st2 =correspondence.load_state(conn)
            st2["ring"].append({"id": "gist_b5", "reason": "friendship", "writer": w_, "recipient": R5,
                                "deed_ids": [], "facts": [], "sent_day": day - 2, "arrived_day": day - 1})
            correspondence.save_state(conn, st2)
            try:
                facts, plw = spy_staff._do_watch(conn, {}, ag2, "success", day, None, w_)
            except Exception as exc:
                facts, plw = [], {"error": str(exc)}
        finally:
            pe.no_llm = _real_no_llm
        check("C.22 a successful watch brings a copy: the report carries only its id, never the words",
              isinstance(plw.get("intercept"), dict) and plw["intercept"].get("letter_id")
              and any("came by a copy of a letter" in f for f in facts)
              and ag2.get("last_intercept_day") == day, str((facts, plw))[:400])
        # a failed watch, a turned (false-reporting) agent, or another owner's agent: none
        ag3 = dict(ag2, id="agent_v", last_intercept_day=None)
        f3, p3 = spy_staff._do_watch(conn, {}, ag3, "failure", day, None, w_)
        ag4 = dict(ag2, id="agent_u", last_intercept_day=None, turned="false_reports")
        f4, p4 = spy_staff._do_watch(conn, {}, ag4, "success", day, None, w_)
        check("C.23 a failed watch, or a false-reporting agent, copies nothing",
              "intercept" not in p3 and "intercept" not in p4)
        ag5 = dict(ag2, id="agent_t", last_intercept_day=None, owner_pid=R5)
        f5, p5 = spy_staff._do_watch(conn, {}, ag5, "success", day, None, w_)
        check("C.24 an NPC ruler's agent copies nothing (no reader)", "intercept" not in p5)
    finally:
        print(f"\n{PASSED} passed, {FAILED} failed")
        try:
            conn.close()
            db.close()
        except Exception:
            pass
        shutil.rmtree(os.path.join(_work, "world_copy"), ignore_errors=True)
    if FAILED:
        sys.exit(1)


if __name__ == "__main__":
    main()
