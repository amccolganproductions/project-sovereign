"""
spy_intent_probe.py - Epic C6 (C6a Part 2 + C6b Part 1): what the lord KNOWS of a
realm's war preparation, in realm_knowledge's ONE store.

  A. inspect_court_ambition: a 'sure' reading carries target, cause, stage, signs; a
     'signs' reading strips target and cause; a 'rumour' reading strips everything.
  B. record_intent -> intent_of: the level decides what is kept (a signs or rumour
     record NEVER holds a target or a cause, whatever the caller passes); a weaker
     report does not displace a fresh stronger one (it refreshes the signs and the
     clock); an older sight of equal strength never replaces a newer; a much later
     weaker sight does replace.
  C. The clock: the entry holds for INTENT_DAYS from the day word REACHED the viewer
     and not a day more; an open war (a declared preparation) clears it.
  D. clear_intent only by a sight no older than the entry's own.
  E. intents_against: a sure intent aimed at a realm is listed for it; an intent
     aimed elsewhere is not.
  F. Provenance on record_known / record_report is kept apart (prov_of) and the
     old callers (no prov) are unchanged.
  G. rulers_api.build_sheet carries war_intent (even on a realm the lord knows
     nothing else of) at the level known, never more - and None with no word; and
     your_spies is present (empty shape without a spy staff).

Fixtures are built here on a pristine world copy. Run through the runner:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe spy_intent_probe
"""
import json
import os
import sys
import tempfile

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"  [{detail}]" if detail and not cond else ""), flush=True)


def run():
    from db import realm_knowledge as rk, war_engine as we, drama_engine as de
    import rulers_api

    src = ph.resolve_src_db(_BACKEND)
    base = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="spy_intent_probe_")
    db = conn = None
    try:
        dst = ph.fresh_world(os.path.join(base, "spy_intent_tmp"), src, "spyintent")
        db, conn = ph.open_world(dst)
        rulers_api.configure(conn)
        ph.wire(conn)
        de.ensure_schema(conn)
        rk.ensure_schema(conn)
        we.configure(conn)
        pid, seat = ph.world_ids(conn)
        check("world: player and seat present", bool(pid and seat))
        if not pid:
            return
        conn.execute("MATCH (w:WarNode) DETACH DELETE w")
        conn.execute("MATCH (g:GameState) SET g.knowledge_state = ''")
        rk.invalidate()
        today = rk.today_ord(conn)

        sv = rk.Survey(conn, pid)
        mine = sorted(sv.held.get(pid) or [])
        my_top = sv.realm_top(mine[0]) if mine else ""
        serves = set()
        for t in mine:
            serves.update(sv.chain_up(t))
        tops = []
        for tid in sorted(sv.tier_name):
            if sv.realm_top(tid) == tid and tid not in mine and tid not in serves and sv.holder.get(tid):
                tops.append(tid)
        far = [t for t in tops if sv.tier(t) == rk.UNKNOWN]
        check("world: a rival realm the lord knows nothing of, and a second", len(far) >= 2 and bool(my_top), str((far, my_top)))
        if len(far) < 2 or not my_top:
            return
        rival, other = far[0], far[1]

        # ---------------------------------------------------------- A. what a watcher may see
        state = we._load_state(conn)
        state.setdefault("ambitions", {})[rival] = {
            "target_top": my_top, "cause": "claim", "stage": "ready", "since": today - 40,
            "stage_since": today - 5, "signs": {"chest": 1, "banners": 1, "council": 0},
            "ruler": sv.holder.get(rival), "why": []}
        we._save_state(conn, state)
        sure = rk.inspect_court_ambition(conn, rival, "sure")
        sgn = rk.inspect_court_ambition(conn, rival, "signs")
        rum = rk.inspect_court_ambition(conn, rival, "rumour")
        check("A.1 a sure reading carries target, cause, stage and the lit signs",
              sure and sure["target_top"] == my_top and sure["cause"] == "claim"
              and sure["stage"] == "ready" and sure["signs"] == ["banners", "chest"], str(sure))
        check("A.2 a signs reading strips target and cause, keeps stage and signs",
              sgn and sgn["target_top"] == "" and sgn["cause"] == "" and sgn["stage"] == "ready"
              and sgn["signs"] == ["banners", "chest"], str(sgn))
        check("A.3 a rumour reading strips everything",
              rum and rum["target_top"] == "" and rum["cause"] == "" and rum["stage"] == ""
              and rum["signs"] == [], str(rum))
        check("A.4 a realm with no ambition reads None", rk.inspect_court_ambition(conn, other, "sure") is None)

        # ---------------------------------------------------------- B. record / read / replace
        check("B.0 nothing known before word", rk.intent_of(conn, pid, rival, today) is None)
        e = rk.record_intent(conn, pid, rival, "signs", reached_day=today, seen_day=today - 6,
                             target_top=my_top, cause="claim", stage="ready", signs=["chest", "banners"],
                             source="informer", carrier_cid="ch_x")
        got = rk.intent_of(conn, pid, rival, today)
        check("B.1 a signs record NEVER holds a target or a cause, whatever was passed",
              got and got["level"] == "signs" and got["target_top"] == "" and got["cause"] == ""
              and got["signs"] == ["banners", "chest"] and got["stage"] == "ready", str(got))
        check("B.2 the entry is dated: seen, reached, age, fresh, source and carrier",
              got["seen_day"] == today - 6 and got["reached_day"] == today and got["age"] == 6
              and got["fresh"] and got["source"] == "informer" and got["carrier_cid"] == "ch_x", str(got))
        rk.record_intent(conn, pid, rival, "sure", reached_day=today, seen_day=today - 2,
                         target_top=my_top, cause="claim", stage="ready", signs=["chest"], source="agent")
        got = rk.intent_of(conn, pid, rival, today)
        check("B.3 a sure record keeps the aim and the cause",
              got["level"] == "sure" and got["target_top"] == my_top and got["cause"] == "claim", str(got))
        rk.record_intent(conn, pid, rival, "rumour", reached_day=today + 1, seen_day=today - 1,
                         source="road")
        got = rk.intent_of(conn, pid, rival, today + 1)
        check("B.4 a weaker report within 30 days of a stronger does NOT displace it (aim kept, clock refreshed)",
              got["level"] == "sure" and got["target_top"] == my_top and got["until_day"] == today + 1 + rk.INTENT_DAYS, str(got))
        rk.record_intent(conn, pid, rival, "sure", reached_day=today + 2, seen_day=today - 20,
                         target_top=other, cause="holy", stage="gathering", source="agent")
        got = rk.intent_of(conn, pid, rival, today + 2)
        check("B.5 an older sight of equal strength never replaces a newer one",
              got["target_top"] == my_top and got["seen_day"] == today - 2, str(got))
        rk.record_intent(conn, pid, rival, "rumour", reached_day=today + 60, seen_day=today + 50, source="road")
        got = rk.intent_of(conn, pid, rival, today + 60)
        check("B.6 a weaker sight made long after the stronger one replaces it (the world moved on)",
              got["level"] == "rumour" and got["target_top"] == "", str(got))
        check("B.7 a bad level or a missing viewer writes nothing",
              rk.record_intent(conn, pid, rival, "certain", reached_day=today) is None
              and rk.record_intent(conn, "", rival, "sure", reached_day=today) is None)

        # ---------------------------------------------------------- C. the clock, and open war
        rk.record_intent(conn, pid, other, "sure", reached_day=today, seen_day=today - 3, target_top=my_top,
                         cause="claim", stage="gathering", signs=["chest"])
        check("C.1 held on the last day of its span",
              rk.intent_of(conn, pid, other, today + rk.INTENT_DAYS) is not None)
        check("C.2 gone a day later", rk.intent_of(conn, pid, other, today + rk.INTENT_DAYS + 1) is None)
        wars = [{"attacker_title": other, "defender_title": my_top}]
        check("C.3 an open war on that very target clears it (the preparation became a war)",
              rk.intent_of(conn, pid, other, today, wars=wars) is None)
        check("C.4 a war on someone ELSE does not",
              rk.intent_of(conn, pid, other, today, wars=[{"attacker_title": other, "defender_title": rival}]) is not None)

        # ---------------------------------------------------------- D. clear_intent
        check("D.1 an older sight does not clear a newer entry",
              rk.clear_intent(conn, pid, other, seen_day=today - 10) is False
              and rk.intent_of(conn, pid, other, today) is not None)
        check("D.2 a sight no older clears it", rk.clear_intent(conn, pid, other, seen_day=today - 3) is True
              and rk.intent_of(conn, pid, other, today) is None)

        # ---------------------------------------------------------- E. intents_against
        rk.record_intent(conn, pid, other, "sure", reached_day=today, seen_day=today - 1, target_top=my_top,
                         cause="claim", stage="ready")
        rk.record_intent(conn, pid, rival, "sure", reached_day=today, seen_day=today - 1, target_top=other,
                         cause="holy", stage="ready")
        ag = rk.intents_against(conn, pid, my_top, today)
        check("E.1 a sure intent aimed at the realm is listed for it, one aimed elsewhere is not",
              [a["attacker_top"] for a in ag] == [other] and ag[0]["level"] == "sure", str(ag))
        ag2 = rk.intents_against(conn, pid, other, today)
        check("E.2 ... and the other way about", [a["attacker_top"] for a in ag2] == [rival], str(ag2))

        # ---------------------------------------------------------- F. provenance
        prov = {"source_kind": "envoy", "source_cid": "ch_e", "carrier": "letter", "who_reached": "ch_c",
                "seen_day": today - 9, "reached_day": today}
        rk.record_known(conn, pid, other, today + 45, prov=prov)
        rk.record_report(conn, pid, other, today - 9, {"mil": 5, "gold": 7}, prov=prov)
        pk, pr = rk.prov_of(conn, pid, other, "k"), rk.prov_of(conn, pid, other, "r")
        check("F.1 provenance is kept for a known grant and a report",
              pk.get("source_cid") == "ch_e" and pr.get("carrier") == "letter" and pr.get("seen_day") == today - 9
              and pr.get("reached_day") == today, str((pk, pr)))
        rk.record_report(conn, pid, my_top, today - 3, {"mil": 1})
        check("F.2 an old-style call (no prov) is unchanged and records none",
              rk.report_of(conn, pid, my_top, today)["figures"].get("mil") == 1 and rk.prov_of(conn, pid, my_top, "r") == {})
        raw = json.loads(ph.rows(conn, "MATCH (g:GameState) RETURN g.knowledge_state")[0][0])
        check("F.3 the 'k' and 'r' entries keep their old shapes (int / [day, figures])",
              isinstance(raw["p"][pid]["k"][other], int) and isinstance(raw["p"][pid]["r"][other], list))

        # ---------------------------------------------------------- G. the rulers sheet
        rk.clear_intent(conn, pid, rival)
        rk.record_intent(conn, pid, rival, "signs", reached_day=today, seen_day=today - 4,
                         target_top=other, stage="gathering", signs=["banners"], source="envoy", carrier_cid="")
        rk.invalidate()
        sh = rulers_api.build_sheet(conn, rival)
        wi = sh.get("war_intent")
        check("G.1 the sheet of a realm the lord knows nothing else of carries the intent",
              sh["knowledge"]["tier"] == "unknown" and wi and wi["level"] == "signs", str(wi))
        check("G.2 ... at the level known: no target, no cause, with its dates",
              wi["target_top"] is None and wi["cause"] is None and wi["signs"] == ["banners"]
              and wi["stage"] == "gathering" and wi["seen_day"] == today - 4 and wi["reached_day"] == today
              and bool(wi["seen_date"]) and wi["source"] == "envoy", str(wi))
        rk.record_intent(conn, pid, other, "sure", reached_day=today, seen_day=today - 1, target_top=my_top,
                         cause="claim", stage="ready", signs=["chest"], source="agent", carrier_cid="")
        sh2 = rulers_api.build_sheet(conn, other)
        wi2 = sh2.get("war_intent")
        check("G.3 a sure intent names its target and cause",
              wi2 and wi2["level"] == "sure" and wi2["target_top"] == my_top and bool(wi2["target_name"])
              and wi2["cause"] == "claim", str(wi2))
        rk.clear_intent(conn, pid, other)
        rk.clear_intent(conn, pid, rival)
        sh3 = rulers_api.build_sheet(conn, other)
        check("G.4 with no word the sheet carries none", sh3.get("war_intent") is None)
        ys = sh3.get("your_spies")
        check("G.5 your_spies is present, an empty shape without a staff",
              isinstance(ys, dict) and ys.get("agents") == [] and ys.get("informers") == []
              and ys.get("known_plots") == [], str(ys))
    finally:
        try:
            if conn is not None:
                conn.close()
        except Exception:
            pass
        try:
            if db is not None:
                db.close()
        except Exception:
            pass


if __name__ == "__main__":
    run()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:", FAILED)
        sys.exit(1)
    sys.exit(0)
