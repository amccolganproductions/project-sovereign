"""
case_cold_probe.py - cases C8: a man found slain, a plot found, a case gone cold (plan §10r, C8). Offline,
deterministic, synthetic fixtures (any world), the player is the world's own:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe case_cold_probe

  1. FOUND SLAIN: an unwitnessed killing in the player's county (case_trail.found_slain, the door the
     overnight kill and an NPC's murder() call when no eye saw it) opens ONE inquiry on the murder deed,
     lays a trail (place, minute, the roster present), sends the lord a household word naming the case;
     asked again it does nothing; a killing the lord did, or one outside his counties, opens nothing
  2. PLOTS: a plot deed the spymaster finds opens a treason inquiry (open_inquiry on the deed: the same
     call _sweep_one_day makes before it sends the word with case_ids)
  3. COLD: an inquiry untouched for 60 days gets detail.cold_since; the known label says so; a new finding
     warms it; the cover-up daily pass skips it while cold
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import probe_fixtures, world_paths  # noqa: E402
from db import deeds, rumours, case_trail, cover_up  # noqa: E402
from db import justice_engine as je  # noqa: E402

PASS = 0
FAIL = 0
D = 765000
M = D * 1440                 # a far day: nothing of the world's stands then


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def main(only=None):
    print("=== case cold probe (cases C8) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    def char(cid):
        probe_fixtures.create_cypher(conn,
            "CREATE (c:Character {id: $id, name: $id, gold: 50, roles: [], council_of: '', "
            "visible_traits: [], hidden_traits: [], piety: 50, oft_guilty: 0, "
            "is_noble: false, is_dead: false})", {"id": cid})

    try:
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)
        import justice_api
        import cases_api
        justice_api.configure(conn)
        cases_api.configure(conn)
        pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
        pcs = sorted(rumours._player_counties(conn))
        check("the world's lord holds a county (the fixture's ground)", bool(pcs), str(pcs))
        if not pcs:
            return
        county = pcs[0]
        from db import word as _word
        place = _word.seat_of(conn, pid) or (rows("MATCH (l:LocationNode) WHERE l.id = $c RETURN l.id", {"c": county}) or [[county]])[0][0]   # his seat: a word told at home (household), not a far letter
        for c in ("c8_k", "c8_v", "c8_o", "c8_v2", "c8_v3", "c8_v4", "c8_p"):
            char(c)

        def murder(victim, killer="c8_k", cty=None):
            did = deeds.record(conn, "murder", killer, victim_id=victim, place_id=place, fort_id=place,
                               county_id=cty or county, minute=M, deed_id=deeds.death_id(victim),
                               origin="overnight")
            return did

        print("\n1. a man found slain")
        did = murder("c8_v")
        check("the murder deed stands", bool(did) and deeds.get(conn, did) is not None, str(did))
        cid = case_trail.found_slain(conn, "c8_v", "c8_k", place=place, county=county, minute=M,
                                     present=["c8_k", "c8_v", "c8_o", "c8_p", "c8_v4"])
        kase = je.case_of(conn, cid) if cid else None
        check("an unwitnessed killing in his county opens an inquiry on the murder deed",
              bool(kase) and kase["state"] == "inquiry" and kase["deed_id"] == did, str(kase))
        tr = case_trail.trail_of(conn, did)
        check("...lays a trail: the place, the minute and the roster present",
              tr.get("spec") == "found_slain" and tr.get("place") == place and tr.get("minute") == M
              and {"c8_k", "c8_o", "c8_p"} <= set(tr.get("present") or ())
              and "c8_v" not in (tr.get("present") or ()), str(tr))
        words = rows("MATCH (e:EventNode) WHERE e.template_key = 'word_found_slain' RETURN e.detail")
        got = [w for w in words if cid in ((json.loads(w[0] or "{}").get("word") or {}).get("case_ids") or [])]
        check("...and sends the lord a household word that carries the case", len(got) == 1, str(words))
        if got:
            from db import word as _word
            wd = (json.loads(got[0][0] or "{}").get("word") or {})
            _word._learn_reported_deed(conn, pid, wd, M, via="told")
            check("the word of the slain man: the lord holds the deed told_unknown",
                  deeds.via_of(conn, pid, did) == "told_unknown", deeds.via_of(conn, pid, did))
            from db import name_knowledge as _nk
            check("...and he learns no killer's name from it", not _nk.knows_name(conn, pid, "c8_k"))
        again = case_trail.found_slain(conn, "c8_v", "c8_k", place=place, county=county, minute=M + 5,
                                       present=["c8_k"])
        check("once per murder deed: asked again it opens nothing more",
              again == "" and len(rows("MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id", {"d": did})) == 1)
        murder("c8_v2", killer=pid)
        k_pl = case_trail.found_slain(conn, "c8_v2", pid, place=place, county=county, minute=M)
        check("a player-caused unseen killing opens a found_slain inquiry (Crime Depth §2D)",
              bool(k_pl) and (je.case_of(conn, k_pl) or {}).get("state") == "inquiry", str(k_pl))
        check("a killing where the lord is the victim opens nothing",
              case_trail.found_slain(conn, pid, "c8_k", place=place, county=county, minute=M) == "")
        murder("c8_v3", cty="county_far_away")
        check("a killing outside his counties opens nothing",
              case_trail.found_slain(conn, "c8_v3", "c8_k", place="far_place_x", county="county_far_away",
                                     minute=M) == "")

        murder("c8_v4")
        k4 = case_trail.found_slain(conn, "c8_v4", "c8_k", place=place, county=county, minute=M,
                                    present=["c8_k", "c8_v4", "c8_o"])
        check("the roster is no oracle: one bystander besides the killer writes no roster",
              bool(k4) and "present" not in case_trail.trail_of(conn, deeds.death_id("c8_v4")))
        towns = rows("MATCH (c:LocationNode {id: $c})-[:CONTAINS*1..4]->(l:LocationNode) "
                     "WHERE l.type IN ['Settlement', 'Village', 'Town'] RETURN l.id ORDER BY l.id", {"c": county})
        if towns:
            town = towns[0][0]
            deeds.record(conn, "murder", "c8_k", victim_id="c8_p", place_id=town, fort_id="", county_id="",
                         minute=M, deed_id=deeds.death_id("c8_p"), origin="overnight")
            tc = deeds.county_of_place(conn, town)
            check("a killing in a town resolves to the lord's county and opens the inquiry",
                  tc == county and bool(case_trail.found_slain(conn, "c8_p", "c8_k", place=town, county=tc,
                                                               minute=M)), str((town, tc)))

        print("\n2. a plot the spymaster finds")
        pdid = deeds.record(conn, "plot_begun", "c8_p", place_id=place, fort_id=place, county_id=county,
                            minute=M, deed_id="deed_plot_begun_c8_probe", origin="play")
        res = je.open_inquiry(conn, pdid, investigator_cid="", opened_by="", minute=M) if pdid else {}
        pk = je.case_of(conn, res.get("case_id")) if res.get("ok") else None
        check("the found plot opens an inquiry, crime treason",
              bool(pk) and pk["state"] == "inquiry" and pk["crime"] == "treason", str(pk))

        print("\n3. a case gone cold")
        day = D + 30
        je._cold_sweep(conn, day)
        check("sixty days not yet gone: it is not cold",
              "cold_since" not in (je.case_of(conn, cid)["detail_obj"]))
        day = D + 61
        je._cold_sweep(conn, day)
        det = je.case_of(conn, cid)["detail_obj"]
        check("an inquiry untouched for 60 days goes cold", det.get("cold_since") == day, str(det))
        je.mark_lord_told(conn, cid, M)
        row = cases_api._known_row(conn, pid, cid, {county, place}, deeds.viewer_namer(conn, pid))
        check("the known list labels it (gone cold)", bool(row) and "(gone cold)" in row["label"], str(row))
        before = len(rows("MATCH (k:CaseNode) WHERE k.state = 'inquiry' RETURN k.id"))
        cover_up.daily(conn, day)
        check("cover_up.daily skips a cold case (it stamps no cover on it)",
              "cover_done" not in je.case_of(conn, cid)["detail_obj"], str(before))
        je.add_findings(conn, cid, [{"k": "witness", "c": ["c8_o"], "r": "c8_o", "by": pid, "d": day + 1}])
        det = je.case_of(conn, cid)["detail_obj"]
        check("a new finding warms it", "cold_since" not in det and det.get("touched") == day + 1, str(det))
        je._cold_sweep(conn, day + 2)
        check("...and the sweep leaves it warm",
              "cold_since" not in je.case_of(conn, cid)["detail_obj"])
        je._cold_sweep(conn, day + 1 + 61)
        det = je.case_of(conn, cid)["detail_obj"]
        check("...until another sixty days pass", det.get("cold_since") == day + 62, str(det))
        je.note_asked(conn, cid, "c8_o")
        check("a question asked warms it again", "cold_since" not in je.case_of(conn, cid)["detail_obj"])
        je._cold_sweep(conn, day + 300)
        check("(cold again)", "cold_since" in je.case_of(conn, cid)["detail_obj"])
        deeds.learn(conn, "c8_p", did, "saw", M + 9, queue=False)      # not in the inquiry's circle
        check("a private NPC sighting does not warm the lord's cold case",
              "cold_since" in je.case_of(conn, cid)["detail_obj"])
        deeds.learn(conn, pid, did, "evidence", M + 10, queue=False)
        check("the lord's own proof does", "cold_since" not in je.case_of(conn, cid)["detail_obj"])
        big = je.case_of(conn, cid)["detail_obj"]
        big["pad"] = "x" * 2500
        check("a detail over the byte line is not written by the cold/warm door",
              je._write_cold_detail(conn, cid, big) is False
              and "pad" not in je.case_of(conn, cid)["detail_obj"])
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
