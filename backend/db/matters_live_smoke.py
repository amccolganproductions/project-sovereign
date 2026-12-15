"""LIVE smoke for the Matters epic - REAL LLM, real uvicorn, a world COPY.

What no offline probe can say (plans/matters.md B6, B7 point 4): when the lord
answers a matter with a CHIP (the `matter` token a parley carries), does the
soul it concerns - the steward whose loan falls due, the petitioner at his
elbow - answer in the MODEL'S own words, in character, and as one who heard
what the lord did? The hard checks are mechanical (payload shape, the docket,
the chest, the log); every model-written line is PRINTED IN FULL, labelled, for
a human to judge feel. A model line that is empty or the FALLBACK_SPEECH
("I cannot find my words.") is a FAIL.

  SCENE 1  the steward's ask answered by a chip: two loans fall due within the
           week, the steward is seated and in the room, a parley opens with him,
           GET /api/parley/matters lists the loans with HIM as their cid, a
           `defer` chip (empty line) sets one aside and a `decree` chip (a short
           line) repays the other. Each: the done line, the docket, the steward's
           reply.
  SCENE 2  a petitioner walks up: an `advancement` petition is minted for a soul under
           the lord's roof, the lord stands in his keep, the world clock is spent
           (POST /api/tick runs petitions.pass_) with pulses between until the
           arrival beat plays on /api/room, the petitioner's model-written
           opening comes over /api/approach/opening/{cid} (it must not quote the
           petition's `why`), then a `grant` chip: the done line, the docket,
           the petitioner's reply.

Usage (llama-server already up on :8080 - this never starts or stops it):
    backend\\.venv\\Scripts\\python.exe backend\\db\\matters_live_smoke.py [backend_dir] [world_copy_dir] [port]

The source world is read-only: SOVEREIGN_WORLD_DIR if set, else the newest booted
world in MAIN/backend/db/.probe_cache. It is COPIED first; the live world
(backend/worlds in the main checkout) is never opened.
"""
import datetime
import glob
import json
import os
import re
import shutil
import sys
import tempfile
import time
from typing import List, Optional

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph  # noqa: E402
from db import scenario_harness as sh  # noqa: E402

PASSED: List[str] = []
FAILED: List[str] = []
LINES: List[str] = []          # every model-written line, labelled, for the summary
FALLBACK = "I cannot find my words."


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def note(msg: str) -> None:
    print("  [note] " + msg, flush=True)


def model_line(label: str, text: str) -> None:
    LINES.append(f"{label}: {text}")
    print(f"\n  >>> {label}:\n      {text}\n", flush=True)


def real_line(text: str) -> bool:
    t = (text or "").strip()
    return bool(t) and t != FALLBACK and t != "…" and "cannot find my words" not in t.lower()


def find_src(backend_dir: str) -> str:
    if os.environ.get("SOVEREIGN_WORLD_DIR") or os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
        return ph.resolve_src_db(backend_dir)
    main_root = sh.find_main_checkout(backend_dir)
    cands = glob.glob(os.path.join(main_root, "backend", "db", ".probe_cache", "*", "world.kuzu"))
    assert cands, "no booted world in .probe_cache and SOVEREIGN_WORLD_DIR unset"
    cands.sort(key=os.path.getmtime, reverse=True)
    return cands[0]


def main() -> None:
    backend_dir = (os.path.abspath(sys.argv[1]) if len(sys.argv) > 1
                   and os.path.isdir(sys.argv[1]) else _BACKEND)
    src_db = find_src(backend_dir)
    print(f"[smoke] source world db: {src_db}", flush=True)
    own_tmp = False
    if len(sys.argv) > 2 and sys.argv[2]:
        work_dir = os.path.abspath(sys.argv[2])
    else:
        work_dir = tempfile.mkdtemp(prefix="matters_live_")
        own_tmp = True
    port: Optional[int] = None
    if len(sys.argv) > 3:
        try:
            port = int(sys.argv[3])
        except ValueError:
            port = None
    sh.copy_world(src_db, work_dir)

    # ---------------------------------------------------------------- staging
    db, conn = ph.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        ph.wire(conn)
        from db import finance_engine as fe
        from db import idle_engine as ie
        from db import matters
        from db import petitions
        pid, place = ph.world_ids(conn)
        fort = ie.fort_of_room(conn, place) or place
        title = matters.lord_title(conn, pid)
        if not (pid and fort and title):
            print("SKIP: the lord holds no title / no fort")
            return
        TID = title["id"]
        today = matters._today(conn)
        d_ord = int(today)
        homes, under = petitions._roof(conn, fort)
        cands = []
        for cid in under:
            if cid == pid:
                continue
            r = ph.rows(conn, "MATCH (c:Character {id: $c}) WHERE coalesce(c.is_dead,false)=false "
                              "AND coalesce(c.is_placeholder,false)=false AND c.dob IS NOT NULL "
                              "RETURN c.name, c.roles, coalesce(c.personality_description,''), c.dob",
                        {"c": cid})
            if not r:
                continue
            nm, roles, pers, dob = r[0]
            if dob > datetime.date.fromordinal(d_ord - 18 * 366):
                continue                       # an adult
            if not petitions.eligible(conn, pid, cid, d_ord):
                continue
            cands.append((0 if pers else 1, cid, nm, list(roles or [])))
        cands.sort()
        if len(cands) < 2:
            print("SKIP: fewer than two eligible adults under the lord's roof")
            return
        _, STEW, STEW_NAME, stew_roles = cands[0]
        _, PET, PET_NAME, _pr = cands[1]
        # the steward: seated at the lord's table AND named in the finance snapshot
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p, c.roles = $r",
                     {"c": STEW, "p": pid,
                      "r": sorted(set(stew_roles) | {"steward"})})
        st = fe._load_state(conn)
        for k in ("audit_last", "loan_sched", "loan_missed", "loans", "geld", "arrears",
                  "unrest", "matters", "officer_goals", "proposal", "agenda",
                  "decisions", "overruled", "facts", "tax_next", "steward", "marshal",
                  "elbow_done", "elbow_staged"):
            st.pop(k, None)
        fe._save_state(conn, st)
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 500000", {"t": TID})
        from db import finance_loans
        LOANS = {}                     # label -> real loan key (struck through finance_loans.take)
        for kind in ("abbey", "burgess", "neighbour"):
            for amt in (1200, 600, 240):          # the ceiling is the creditor's, not ours
                res = finance_loans.take(conn, pid, TID, kind, amt)
                print(f"[smoke] loan ({kind}, {amt}): ok={res.get('ok')} "
                      f"{res.get('reason') or res.get('loan', {}).get('key')}", flush=True)
                if res.get("ok"):
                    LOANS["ABC"[len(LOANS)]] = res["loan"]["key"]
                    break
        if "A" not in LOANS or "B" not in LOANS:
            print("SKIP: could not strike two real loans")
            return
        st = fe._load_state(conn)
        for i, (label, key) in enumerate(sorted(LOANS.items())):
            st["loans"][key]["day_due"] = d_ord + 3 + i      # all inside the week
        st["steward"] = {TID: {"cid": STEW}}
        fe._save_state(conn, st)
        matters.save_matters_state(conn, {})
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 500000", {"t": TID})
        conn.execute("MATCH (g:GameState) SET g.current_time = 600")      # ten in the morning
        # the petition (kept apart from the steward's loans: the elbow carries only
        # arrears / geld / audit / trains, so it will not race the petitioner)
        pet = petitions.open_petition(conn, "advancement", PET, d_ord, pid=pid)
        if not pet:
            print("SKIP: the petition did not mint")
            return
        why = petitions.fill(petitions.PETITION_KINDS["advancement"]["why"], pet)
        PET_ID = pet["id"]
        # two rooms of the keep: the lord stands in one (scene 2)
        rooms = [r[0] for r in ph.rows(
            conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)"
                  "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id",
            {"f": fort})]
        pet_room = next((r[0] for r in ph.rows(
            conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(r:LocationNode) RETURN r.id",
            {"c": PET})), None)
        lord_room = next((r for r in rooms if r != pet_room), None)
        print(f"[smoke] lord {pid}; steward {STEW_NAME} ({STEW}); petitioner {PET_NAME} ({PET}) "
              f"in {pet_room}; petition {PET_ID}; keep {fort}; rooms {len(rooms)}", flush=True)
        print(f"[smoke] the petition's why (a FACT for the opener writer, never a line): {why!r}",
              flush=True)
    finally:
        ph.close_world(db, conn)

    # ------------------------------------------------------------------- run
    with sh.ScenarioServer(backend_dir, work_dir, port=port, probe=True, no_llm=False,
                           extra_env={"SOVEREIGN_INTRO_DONE": "1",
                                      "SOVEREIGN_ACCOST_P": "0"}) as server:
        server.wait_healthy(timeout_s=300.0)
        server.wait_llama(timeout_s=120.0)
        check("the realm answers on a world copy (LLM on)", True)
        server.get("/api/room", timeout=180)

        def say(label, msg, to, tokens=None, timeout=300):
            body = {"message": msg, "to_npc": to}
            if tokens:
                body["tokens"] = tokens
            t0 = time.time()
            r = server.post("/api/chat", body, timeout=timeout)
            t = (r.get("turn") or {}) if isinstance(r, dict) else {}
            sp = (t.get("speech") or "").strip()
            deeds = r.get("deeds") or t.get("deeds") or []
            verdicts = r.get("verdicts") or t.get("verdicts") or []
            beat = (t.get("beat") or t.get("action") or "").strip()
            say.verdicts = verdicts
            print(f"\n  YOU{(' +' + json.dumps(tokens)) if tokens else ''}: {msg!r}"
                  f"   ({round(time.time() - t0, 1)}s)", flush=True)
            for d in deeds:
                print(f"  {'DONE' if d.get('style') == 'done' else d.get('style')}: {d.get('text')}",
                      flush=True)
            for v in verdicts:
                print(f"  VERDICT {v.get('outcome')}: {v.get('line')}", flush=True)
            if beat:
                print(f"  (beat, not speech) {beat}", flush=True)
            model_line(f"{label} [{t.get('winner_name', '?')}]", sp if sp else "<EMPTY>")
            return r, t, sp, deeds

        def docket():
            return server.get("/api/matters", timeout=120)

        def chest():
            eco = server.get("/api/finance/economy", timeout=120)
            tt = next((x for x in eco.get("titles") or [] if x["id"] == TID), {})
            if not chest.shown:
                chest.shown = True
                print("  [chest] title keys:", sorted(tt), flush=True)
            for k in ("treasury_d", "gold"):          # pence
                if isinstance(tt.get(k), (int, float)):
                    return int(tt[k]), eco
            return int(((eco.get("ledger") or {}).get("treasury")) or 0), eco
        chest.shown = False

        # =================================================================== 1
        print("\n=== SCENE 1: the steward's ask, answered by a chip ===", flush=True)
        server.get(f"/api/dev/bring/{STEW}", timeout=180)
        r0, t0_, sp0, _d0 = say("S1 steward greeting", "Good morrow, steward. A word.", STEW)
        check("S1 the talk opens and the steward answers in the model's words", real_line(sp0))
        pm = server.get("/api/parley/matters")
        mlist = pm.get("matters") or []
        print("  /api/parley/matters ->", json.dumps(
            [{"id": x["id"], "line": x["line"], "cid": x["cid"], "name": x["name"],
              "verbs": [(v["id"], v["enabled"]) for v in x["verbs"]]} for x in mlist])[:900],
              flush=True)
        MA = f"fiscal:{TID}:loan_due:{LOANS['A']}"
        MB = f"fiscal:{TID}:loan_due:{LOANS['B']}"
        MC = f"fiscal:{TID}:loan_due:{LOANS['C']}" if "C" in LOANS else ""
        ma = next((x for x in mlist if x["id"] == MA), None)
        mb = next((x for x in mlist if x["id"] == MB), None)
        check("S1 /api/parley/matters lists loan A with the STEWARD as its cid",
              ma is not None and ma["cid"] == STEW, str([x["id"] for x in mlist]))
        check("S1 ...and loan B", mb is not None and mb["cid"] == STEW)
        va = {v["id"]: v for v in (ma or {}).get("verbs") or []}
        vb = {v["id"]: v for v in (mb or {}).get("verbs") or []}
        check("S1 loan A offers defer; loan B offers decree (enabled)",
              va.get("defer", {}).get("enabled") and vb.get("decree", {}).get("enabled"),
              f"A={list(va)} B={[(k, v['enabled'], v['why_not']) for k, v in vb.items()]}")
        today_now = int(docket().get("today") or 0)

        # ---- defer, with an EMPTY line
        try:
            r1, t1, sp1, d1 = say("S1 steward after DEFER (empty line)", "", STEW, tokens=[
                {"verb": "matter", "matter_id": MA, "matter_verb": "defer", "target_cid": STEW}])
            empty_ok = True
        except Exception as exc:
            note(f"an empty line with a chip was refused ({exc}); sending a short line instead")
            r1, t1, sp1, d1 = say("S1 steward after DEFER (short line)", "Leave it be.", STEW,
                                  tokens=[{"verb": "matter", "matter_id": MA,
                                           "matter_verb": "defer", "target_cid": STEW}])
            empty_ok = False
        check("S1 defer: the done line is among the verdicts",
              any(v.get("outcome") == "done" and "set it aside" in (v.get("line") or "")
                  for v in say.verdicts), str(say.verdicts))
        dk = docket()
        ma2 = next((x for x in dk.get("matters") or [] if x["id"] == MA), None)
        check("S1 defer: the docket shows loan A deferred (set aside, deferred_until in the future)",
              ma2 is not None and ma2.get("band") == "set_aside"
              and int(ma2.get("deferred_until") or 0) > today_now, str(ma2 and
              {k: ma2.get(k) for k in ("band", "deferred_until")}))
        check("S1 defer: the steward's reply is real ON THAT TURN (not empty, not the fallback)",
              real_line(sp1))
        if re.search(r"\b(paid|repaid|settled|decreed|discharged)\b", sp1, re.I):
            note("DEFER reply uses a word of payment/settlement - read it for contradiction")
        if not real_line(sp1):
            r1b, t1b, sp1b, _x = say("S1 steward, the NEXT turn after defer", "Well?", STEW)
            check("S1 defer: ...or on the next turn", real_line(sp1b))

        # ---- defer again, this time WITH a short line (loan C), to compare
        if MC:
            r1c, t1c, sp1c, d1c = say("S1 steward after DEFER (short line)", "Not this week.", STEW,
                                      tokens=[{"verb": "matter", "matter_id": MC,
                                               "matter_verb": "defer", "target_cid": STEW}])
            check("S1 defer+line: the done line is among the verdicts",
                  any(v.get("outcome") == "done" and "set it aside" in (v.get("line") or "")
                      for v in say.verdicts), str(say.verdicts))
            check("S1 defer+line: the steward's reply is real", real_line(sp1c))
            if re.search(r"\b(paid|repaid|settled|decreed|discharged)\b", sp1c, re.I):
                note("DEFER+line reply uses a word of payment/settlement - read it")

        # ---- decree, with a short line
        gold0, eco0 = chest()
        r2, t2, sp2, d2 = say("S1 steward after DECREE (short line)", "See it done.", STEW,
                              tokens=[{"verb": "matter", "matter_id": MB,
                                       "matter_verb": "decree", "target_cid": STEW}])
        check("S1 decree: the done line is among the verdicts",
              any(v.get("outcome") == "done" and "decree" in (v.get("line") or "").lower()
                  for v in say.verdicts), str(say.verdicts))
        gold1, eco1 = chest()
        decs = eco1.get("decisions") or []
        check("S1 decree: a repay_loan decision by decree is in the finance log",
              any(d.get("kind") == "repay_loan" and d.get("by") == "decree" and d.get("ok")
                  for d in decs), str(decs[-4:]))
        check("S1 decree: the chest paid (gold fell)", gold1 < gold0, f"{gold0} -> {gold1}")
        dk = docket()
        check("S1 decree: loan B left the docket",
              not any(x["id"] == MB for x in dk.get("matters") or []))
        check("S1 decree: the steward's reply is real", real_line(sp2))
        if not real_line(sp2):
            r2b, t2b, sp2b, _x = say("S1 steward, the NEXT turn after decree", "Well?", STEW)
            check("S1 decree: ...or on the next turn", real_line(sp2b))
        if re.search(r"\b(not now|set aside|put off|defer|wait)\b", sp2, re.I):
            note("DECREE reply uses a word of putting-off - read it for contradiction")

        # =================================================================== 2
        print("\n=== SCENE 2: a petitioner walks up ===", flush=True)
        for path in ("/api/parley/leave", "/api/end-scene"):
            try:
                server.post(path, {}, timeout=120)
            except Exception as exc:
                note(f"{path}: {exc}")
        if lord_room:
            server.get(f"/api/dev/teleport/{lord_room}", timeout=120)
        arrived = None
        n_ticks = 0
        for i in range(80):
            n_ticks += 1
            server.tick(10)
            if i % 3 == 0:
                try:
                    server.pulse(1)
                except Exception as exc:
                    note(f"pulse: {exc}")
            room = server.get("/api/room", timeout=180)
            ee = room.get("entry_event") or {}
            if ee:
                print(f"  [room] entry_event kind={ee.get('kind')} npc={ee.get('npc_name')} "
                      f"({ee.get('npc_id')}) narration={ee.get('narration')!r}", flush=True)
            if ee.get("kind") == "approach" and ee.get("npc_id") == PET:
                arrived = ee
                break
            if ee.get("kind") == "approach":
                note(f"another soul walked up first: {ee.get('npc_name')} - sent away, "
                     "the wait goes on")
                for path in ("/api/parley/leave", "/api/end-scene"):
                    try:
                        server.post(path, {}, timeout=120)
                    except Exception as exc:
                        note(f"{path}: {exc}")
        check("S2 the petitioner's arrival beat plays on /api/room (after "
              f"{n_ticks} ticks of ten minutes)", arrived is not None,
              "no approach beat for the petitioner; log tail: "
              + " | ".join(l for l in server.log_text().splitlines()
                           if "petition" in l.lower())[-600:])
        if arrived:
            print(f"  [arrival] {arrived.get('narration')!r}  (inline speech: "
                  f"{arrived.get('speech')!r})", flush=True)
            opening = (arrived.get("speech") or "").strip()
            if not opening and arrived.get("opener"):
                # PLAN_opener (11-30): her first word is her own parley turn
                for _ in range(3):
                    ap = server.post("/api/parley/interject", {"opener": PET}, timeout=180)
                    if ap.get("spoke"):
                        opening = ((ap.get("turn") or {}).get("speech") or "").strip()
                        break
                    time.sleep(2)
            model_line(f"S2 petitioner's OPENING [{PET_NAME}]", opening or "<EMPTY>")
            check("S2 the opening is real (non-empty, not the fallback)", real_line(opening))
            wl = re.findall(r"[a-z']+", why.lower())
            ol = " ".join(re.findall(r"[a-z']+", opening.lower()))
            run = next((" ".join(wl[i:i + 6]) for i in range(max(0, len(wl) - 5))
                        if " ".join(wl[i:i + 6]) in ol), None)
            check("S2 the opening does not quote the petition's `why` (no six-word run)",
                  run is None, f"quotes: {run!r}")
            if "place" in opening.lower() or "household" in opening.lower():
                note("the opening names the ask in the why's own words - read it")
            pm2 = server.get("/api/parley/matters")
            pl = pm2.get("matters") or []
            pmat = next((x for x in pl if x["id"] == PET_ID), None)
            print("  /api/parley/matters ->", json.dumps(
                [{"id": x["id"], "line": x["line"], "cid": x["cid"],
                  "verbs": [(v["id"], v["enabled"]) for v in x["verbs"]]} for x in pl])[:700],
                  flush=True)
            check("S2 the petition is a chip of the talk (cid = the petitioner; grant + refuse)",
                  pmat is not None and pmat["cid"] == PET
                  and {"grant", "refuse"} <= {v["id"] for v in pmat["verbs"]}, str(pl)[:300])
            r3, t3, sp3, d3 = say("S2 petitioner after GRANT", "", PET, tokens=[
                {"verb": "matter", "matter_id": PET_ID, "matter_verb": "grant",
                 "target_cid": PET}])
            check("S2 grant: the done line is among the verdicts",
                  any(v.get("outcome") == "done" and "grant the petition" in (v.get("line") or "")
                      for v in say.verdicts), str(say.verdicts))
            dk = docket()
            check("S2 grant: the petition left the docket",
                  not any(x["id"] == PET_ID for x in dk.get("matters") or []))
            check("S2 grant: the petitioner's reply is real", real_line(sp3))
            if not real_line(sp3):
                r3b, t3b, sp3b, _x = say("S2 petitioner, the NEXT turn after grant", "Well?", PET)
                check("S2 grant: ...or on the next turn", real_line(sp3b))
            if re.search(r"\b(refus|den(y|ied)|cannot spare|no coin)\w*", sp3, re.I):
                note("GRANT reply uses a word of refusal - read it for contradiction")
        log = server.log_text()
        bad = [ln for ln in log.splitlines()
               if ("[matters]" in ln or "[petitions]" in ln or "[chat] matter" in ln)
               and ("skipped" in ln or "failed" in ln)
               and "respite" not in ln]
        check("no matters / petitions / chip guard fired (grep 'skipped' / 'failed')",
              not bad, "\n".join(bad[:8]))
        check("no Traceback in the server log", "Traceback" not in log)
        server.shutdown()

    print("\n=== EVERY MODEL-WRITTEN LINE ===", flush=True)
    for ln in LINES:
        print("  - " + ln, flush=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
    for f in FAILED:
        print("  FAIL:", f)
    if own_tmp:
        shutil.rmtree(work_dir, ignore_errors=True)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
