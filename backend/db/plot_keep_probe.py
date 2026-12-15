"""Offline probe for Epic C Phase C2 Part 1 (Builder K): backend/db/plot_keep.py."""
from __future__ import annotations

import datetime
import os
import re
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASSED.append(name)
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}" + (f" - {detail}" if detail else ""))


def _set_edge_score(conn, a: str, b: str, rel: str, score: int) -> None:
    conn.execute(f"MATCH (:Character {{id: $a}})-[r:{rel}]->(:Character {{id: $b}}) DELETE r", {"a": a, "b": b})
    conn.execute(
        f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) CREATE (a)-[:{rel} {{score: $s}}]->(b)",
        {"a": a, "b": b, "s": int(score)},
    )


def _set_traits(conn, cid: str, traits: list[str]) -> None:
    conn.execute("MATCH (c:Character {id: $id}) SET c.visible_traits = $tr", {"id": cid, "tr": list(traits)})


def run_probe() -> None:
    from db import deeds, household_roles as hr, null_insert_probe as nip
    from db import outfit_store, placeholder_generator as pg, plot_keep as pk, plots, probe_harness as ph

    found_v, unreadable_v, _, _ = nip.static_violations(_BACKEND)
    pk_viol = [v for v in found_v if v[0] == "db/plot_keep.py"] + [u for u in unreadable_v if u[0] == "db/plot_keep.py"]
    check("null_insert_probe static scan clean on db/plot_keep.py", not pk_viol, str(pk_viol))

    band_words = list(pk.ODDS_BANDS) + list(pk.RISK_BANDS) + list(pk.RIPENESS_WORDS) + list(pk.SUPPORTER_COUNT_WORDS)
    check(
        "all band constants are non-empty strings with zero digits",
        bool(band_words) and all(isinstance(w, str) and w and not re.search(r"\d", w) for w in band_words),
        str(band_words),
    )

    work = tempfile.mkdtemp(prefix="plot_keep_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        if not os.path.exists(src):
            check("source world exists", False, f"missing {src}")
            return
        db, conn = ph.open_world(ph.fresh_world(work, src, "plot_keep_probe"))
        plots.ensure_schema(conn)
        deeds.ensure_schema(conn)
        ph.assert_single_identity()

        p_rows = ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id ASC LIMIT 1")
        player_id = str(p_rows[0][0]) if p_rows else ""
        fort_id = struct_id = ""
        if player_id:
            pf = hr.fort_of(conn, player_id) or ""
            if pf:
                sr = ph.rows(conn, "MATCH (:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id ASC LIMIT 1", {"f": pf})
                if sr:
                    fort_id, struct_id = pf, str(sr[0][0])
        if not fort_id or not struct_id:
            fs = ph.rows(conn, "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode) WHERE f.type = 'Fortification' AND s.type = 'Structure' RETURN f.id, s.id ORDER BY f.id ASC, s.id ASC LIMIT 1")
            if fs:
                fort_id, struct_id = str(fs[0][0]), str(fs[0][1])
        check("resolved fort and structure on world copy", bool(fort_id and struct_id), f"{fort_id}/{struct_id}")

        today = hr._game_date(conn)
        adult_dob = datetime.date(today.year - 30, 5, 10)
        child_dob = datetime.date(today.year - 8, 5, 10)

        calm = "ch_pkp_calm"
        grudge_ldr = "ch_pkp_grudge"
        kind_soul = "ch_pkp_kind"
        mark = "ch_pkp_mark"
        child_mark = "ch_pkp_child"
        cook = "ch_pkp_cook"
        supp = "ch_pkp_supp"
        decl = "ch_pkp_decl"
        heir_soul = "ch_pkp_heir"

        pg.insert_placeholder_chars(conn, [
            {"char_id": calm, "name": "probe Anselm", "dob": adult_dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": grudge_ldr, "name": "probe Berengar", "dob": adult_dob, "gender": "Male", "roles": ["Steward"]},
            {"char_id": kind_soul, "name": "probe Cecily", "dob": adult_dob, "gender": "Female", "roles": ["Courtier"]},
            {"char_id": mark, "name": "probe Drogo", "dob": adult_dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": child_mark, "name": "probe Edric", "dob": child_dob, "gender": "Male", "roles": ["Child"]},
            {"char_id": cook, "name": "probe Frida", "dob": adult_dob, "gender": "Female", "roles": ["Cook"]},
            {"char_id": supp, "name": "probe Gilbert", "dob": adult_dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": decl, "name": "probe Hugh", "dob": adult_dob, "gender": "Male", "roles": ["Courtier"]},
            {"char_id": heir_soul, "name": "probe Ivo", "dob": adult_dob, "gender": "Male", "roles": ["Courtier"]},
        ])
        for cid in (calm, grudge_ldr, kind_soul, mark, child_mark, cook, supp, decl, heir_soul):
            conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)", {"c": cid, "s": struct_id})

        _set_traits(conn, grudge_ldr, ["Vengeful", "Deceitful"])
        _set_traits(conn, kind_soul, ["Compassionate", "Ambitious"])
        _set_traits(conn, decl, ["Honest", "Loyal"])
        _set_traits(conn, heir_soul, ["Ambitious"])

        now_min = 10_000
        off_calm = pk.plot_offers_for(conn, fort_id, {"cid": calm}, {}, {}, player_id, now_min)
        check("motive-less soul gets no begin_plot choice", off_calm["plot"] is None and off_calm["choices"] == (), str(off_calm))
        check("motive-less soul begin_plot returns ok False", not pk.begin_plot(conn, fort_id, calm, mark, now_min)["ok"])

        _set_edge_score(conn, grudge_ldr, mark, "OPINION_OF", -55)
        if player_id and hr.fort_of(conn, player_id) == fort_id:
            _set_edge_score(conn, grudge_ldr, player_id, "OPINION_OF", -50)
        off_grudge = pk.plot_offers_for(conn, fort_id, {"cid": grudge_ldr}, {}, {}, player_id, now_min)
        g_tids = {t["cid"]: t for t in off_grudge["targets"].get("begin_plot", ())}
        check(
            "grudge soul gets begin_plot choice targeting hated mark with allow_kill",
            "begin_plot" in off_grudge["choices"] and mark in g_tids and "grudge" in g_tids[mark]["motives"] and g_tids[mark]["allow_kill"],
            str(off_grudge),
        )

        t_rows = ph.rows(conn, "MATCH (t:TitleNode) RETURN t.id ORDER BY t.id DESC LIMIT 5")
        p_tids = {str(r[0]) for r in ph.rows(conn, "MATCH (:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id", {"p": player_id})} if player_id else set()
        pick_t = [str(r[0]) for r in t_rows if str(r[0]) not in p_tids] or ([str(t_rows[0][0])] if t_rows else [])
        if pick_t:
            tid_test = pick_t[0]
            conn.execute("MATCH (:Character)-[r:HOLDS_TITLE]->(:TitleNode {id: $t}) DELETE r", {"t": tid_test})
            conn.execute("MATCH (m:Character {id: $m}), (t:TitleNode {id: $t}) CREATE (m)-[:HOLDS_TITLE]->(t)", {"m": mark, "t": tid_test})
            conn.execute("MATCH (h:Character {id: $h}), (t:TitleNode {id: $t}) CREATE (h)-[:HEIR_TO {line_of_succession: 1}]->(t)", {"h": heir_soul, "t": tid_test})
            h_cands = {c["cid"]: c for c in pk.candidate_targets_for(conn, fort_id, heir_soul, {}, player_id=player_id)}
            check("succession motive derived from live HEIR_TO/HOLDS_TITLE graph without prompt text", mark in h_cands and "succession" in h_cands[mark]["motives"], str(h_cands))

        _set_edge_score(conn, kind_soul, mark, "OPINION_OF", -50)
        k_cands = {c["cid"]: c for c in pk.candidate_targets_for(conn, fort_id, kind_soul, {}, player_id=player_id)}
        check("Compassionate soul with mild hatred never gets allow_kill", mark in k_cands and not k_cands[mark]["allow_kill"], str(k_cands.get(mark)))

        _set_edge_score(conn, grudge_ldr, child_mark, "OPINION_OF", -75)
        c_cands = {c["cid"]: c for c in pk.candidate_targets_for(conn, fort_id, grudge_ldr, {}, player_id=player_id)}
        check("child target never gets allow_kill", child_mark in c_cands and not c_cands[child_mark]["allow_kill"], str(c_cands.get(child_mark)))

        ka_yes = pk.choose_kind_and_aim(conn, fort_id, grudge_ldr, mark, {}, {"reasoning": "slip poison into his cup"}, allow_kill=True)
        ka_no = pk.choose_kind_and_aim(conn, fort_id, kind_soul, mark, {}, {"reasoning": "slip poison into his cup"}, allow_kill=False)
        ka_kid = pk.choose_kind_and_aim(conn, fort_id, grudge_ldr, child_mark, {}, {"reasoning": "poison"}, allow_kill=True)
        check("choose_kind_and_aim honours 'poison' hint only when allow_kill and adult target", ka_yes == ("kill", "poison") and ka_no[0] == "undermine" and ka_kid[0] == "undermine", f"{ka_yes}/{ka_no}/{ka_kid}")
        check("has_food_access distinguishes cook from courtier", pk.has_food_access(conn, cook, mark, fort_id) and not pk.has_food_access(conn, calm, mark, fort_id))

        _set_edge_score(conn, cook, grudge_ldr, "OPINION_OF", 30)
        _set_edge_score(conn, cook, mark, "OPINION_OF", -30)
        _set_edge_score(conn, supp, grudge_ldr, "OPINION_OF", 35)
        _set_edge_score(conn, supp, mark, "OPINION_OF", -45)
        _set_edge_score(conn, decl, grudge_ldr, "OPINION_OF", -20)
        _set_edge_score(conn, decl, mark, "OPINION_OF", 40)

        b1 = pk.begin_plot(conn, fort_id, grudge_ldr, mark, now_min, decision={"reasoning": "poison his draught"})
        pid = b1.get("plot_id") or ""
        p1 = plots.get_plot(conn, pid) if pid else None
        check(
            "begin_plot creates brewing C2 plot with ripe_min >= started_min + 5760",
            bool(b1["ok"] and p1 and pk.is_c2_plot(p1) and p1["state"] == "brewing" and p1["aim"] == "poison" and int(p1["ripe_min"]) >= now_min + 5760),
            str((b1, p1)),
        )
        d_rows = ph.rows(conn, "MATCH (d:Deed {id: $id}) RETURN d.id", {"id": pk.begun_deed_id(pid)})
        check("begun_deed_id matches C1 plot_begun Deed id", len(d_rows) == 1, pk.begun_deed_id(pid))

        b2 = pk.begin_plot(conn, fort_id, grudge_ldr, child_mark, now_min + 5)
        check("second begin_plot by same leader returns ok False (one-led-plot rule)", not b2["ok"], str(b2))

        off_ldr = pk.plot_offers_for(conn, fort_id, {"cid": grudge_ldr}, {}, {}, player_id, now_min + 10)
        ldr_choices = set(off_ldr["choices"])
        check(
            "plot_offers_for leader offers recruit, seek_support, and abandon",
            {"recruit", "seek_support", "abandon_plot"} <= ldr_choices and cook in {c["cid"] for c in off_ldr["targets"].get("recruit", ())} and supp in {c["cid"] for c in off_ldr["targets"].get("seek_support", ())},
            str(off_ldr),
        )
        from db import idle_engine as _ie_names
        check("every offered plot choice is already an idle intent (one name: abandon_plot)",
              all(_ie_names.normalize_intent(c) == c and c in _ie_names.PLOT_INTENTS for c in off_ldr["choices"]), str(off_ldr["choices"]))
        pv = off_ldr["plot"] or {}
        word_fields = [pv.get("odds_word", ""), pv.get("risk_word", ""), pv.get("ripeness_word", ""), pv.get("supporter_count_word", ""), pv.get("missing_need", "")]
        check("no band word in plot_offers_for output contains a number", all(isinstance(w, str) and not re.search(r"\d", w) for w in word_fields), str(word_fields))

        plots.add_member(conn, pid, cook, "recruit", job=pk.job_for_member(conn, cook, p1), since_min=now_min + 15)
        off_rec = pk.plot_offers_for(conn, fort_id, {"cid": cook}, {}, {}, player_id, now_min + 20)
        check("plot_offers_for recruit sees YOUR PLOT view and offers no plot choices", bool(off_rec["plot"] and off_rec["plot"]["my_role"] == "recruit" and off_rec["choices"] == () and off_rec["targets"] == {}), str(off_rec))

        base_str = pk.compute_strength_and_risk(conn, plots.get_plot(conn, pid), plots.members_of(conn, pid))["strength"]
        plots.step_plot(conn, pid, now_min + 20, strength=base_str)
        before_p = plots.get_plot(conn, pid)
        ss = pk.seek_support(conn, fort_id, grudge_ldr, supp, now_min + 25)
        after_p = plots.get_plot(conn, pid)
        after_m = {m["cid"]: m for m in plots.members_of(conn, pid)}
        check(
            "seek_support adds jobless supporter, lowers secrecy, and raises strength",
            bool(ss["ok"] and ss["outcome"] == "pledged" and supp in after_m and after_m[supp]["role"] == "supporter" and after_m[supp]["job"] == "" and int(after_p["secrecy"]) < int(before_p["secrecy"]) and int(after_p["strength"]) > int(before_p["strength"])),
            f"ss={ss}, before=({before_p['strength']},{before_p['secrecy']}), after=({after_p['strength']},{after_p['secrecy']})",
        )
        sd = pk.seek_support(conn, fort_id, grudge_ldr, decl, now_min + 30)
        check("declined seek_support records refused and lowers secrecy", bool(sd["ok"] and sd["outcome"] == "declined" and decl in (plots.get_plot(conn, pid)["detail_obj"].get("refused") or ())), str(sd))

        check("non-leader cannot abandon plot", not pk.abandon_plot(conn, pid, cook, now_min + 40))
        check("leader abandon_plot transitions plot to abandoned", pk.abandon_plot(conn, pid, grudge_ldr, now_min + 40) and plots.get_plot(conn, pid)["state"] == "abandoned")
        # review fixes: payer test must not name a missing table; a live gaol sentence counts as held.
        try:
            pay = pk._is_payer_of(conn, cook, mark, [], "", "", fort_id)
            check("_is_payer_of runs on the real schema (no missing liege table)", pay in (True, False))
        except Exception as exc:
            check("_is_payer_of runs on the real schema (no missing liege table)", False, str(exc))
        if outfit_store.has_column(conn, "Character", "gaoled_until_day"):
            today_o = hr._game_date(conn).toordinal()
            conn.execute("MATCH (c:Character {id: $id}) SET c.gaoled_until_day = $d", {"id": supp, "d": today_o + 5})
            check("gaoled_ids counts a live gaol sentence, not an expired one", pk.gaoled_ids(conn, [supp, cook]) == {supp} and not pk.gaoled_ids(conn, [supp], today_o + 9))
        else:
            check("gaoled_ids sentence check SKIPPED: world has no gaoled_until_day column", True)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("plot_keep_probe ran without crashing", False, str(exc))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    run_probe()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
