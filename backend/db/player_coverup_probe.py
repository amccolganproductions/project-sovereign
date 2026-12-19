"""player_coverup_probe.py — Crime Depth & Replayability §2D (Player Crimes & Cover-Up Thriller).

Offline, deterministic, world-agnostic probe run on a copied world via run_probes.py:
  1. Unseen pickpocket mints secret `theft` deed (`origin='play'`, player holds 'did');
     substantial lift lets victim discover loss (`pieced_unknown`) with zero truth-oracle leak.
  2. Unseen player murder opens a real `found_slain` inquiry (`case_trail.found_slain`) with
     authentic bloodstain (`wardrobe`), chamber proximity (`present`), and quarrel/`unlawful_search` clues.
  3. Investigator choice: self-lead & loyal/pliable officer (suppresses lord clues, records complicity)
     vs Honest/Just Constable (follows trail onto lord, learns by evidence, esteem falls via virtues.judge).
  4. Frame/plant evidence on scapegoat (`plant_evidence` + `cases_api.charge_case`) & exposure blowback
     via `virtues.judge()` when witnesses crack.
  5. Bloody garment disposal/laundry respecting `QUEUE_CAP` (zero mutation when full), cancelling
     `in_station` jobs on wear/move/burn, self-wash clearing live blood clues, never auto-washing player stains.
  6. Burying inquiry (`close_inquiry` / `no_fault`) -> `virtues.judge()` esteem loss (registered `concealment`);
     noble/councillor burial over unresolved evidence -> Sheriff/Liege Shire summons & escalation.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import (  # noqa: E402
    case_trail, cover_up, crime_actions as ca, deeds, drama_engine as de,
    finance_engine as fe, justice_engine as je, laundry_engine as le, matters,
    name_knowledge as nk, outfit_store, post_engine as pe, probe_fixtures,
    room_items as RI, search, shire_session as ss, station_jobs as sj,
    strongbox, virtues, wardrobe, word, world_paths,
)

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def main():
    print("=== player cover-up thriller probe (Crime Depth §2D) ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    real_ca_h01 = ca.h01
    real_cu_h01 = cover_up._h01

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    def char(cid, name, *, gold=300, vis=(), hid=(), values=(), roles=(), council_of="", noble=False, home=""):
        probe_fixtures.create_cypher(
            conn,
            "CREATE (c:Character {id: $id, name: $n, gold: $g, roles: $r, council_of: $co, "
            "visible_traits: $v, hidden_traits: $h, values: $val, piety: 50, oft_guilty: 0, "
            "is_noble: $nb, is_dead: false, home_id: $hm})",
            {"id": cid, "n": name, "g": int(gold), "r": list(roles), "co": council_of,
             "v": list(vis), "h": list(hid), "val": list(values), "nb": bool(noble), "hm": home})

    def loc(nid, name, typ, parent, blob="{}"):
        probe_fixtures.create_full(conn, "LocationNode", {"id": nid, "name": name, "type": typ, "blob": blob})
        conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:CONTAINS]->(b)",
                     {"a": parent, "b": nid})

    def op_of(a, b):
        r = rows("MATCH (x:Character {id: $a})-[o:OPINION_OF]->(y:Character {id: $b}) RETURN o.score", {"a": a, "b": b})
        return int(r[0][0]) if r else 0

    def set_op(a, b, s):
        conn.execute("MATCH (x:Character {id: $a})-[o:OPINION_OF]->(y:Character {id: $b}) DELETE o", {"a": a, "b": b})
        conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) CREATE (x)-[:OPINION_OF {score: $s}]->(y)",
                     {"a": a, "b": b, "s": int(s)})

    try:
        deeds.configure(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)
        sj.configure(conn)
        import cases_api, justice_api
        justice_api.configure(conn)
        cases_api.configure(conn)
        virtues.reset_tallies()

        pid = word._player(conn)
        fort = sorted(strongbox._player_forts(conn))[0]
        county = je.county_of(conn, fort)
        now_min = int(de.now_abs(conn))
        day_ord = max(1, now_min // 1440)
        outfit_store.ensure_dressed(conn, pid)
        wardrobe.ensure(conn, pid)

        # Build test wing inside the player's own keep (connected rooms + hearth + laundry)
        loc("pc_wing", "North Wing", "Structure", fort)
        loc("pc_room", "East Chamber", "Room", "pc_wing", '{"room_role": "chamber"}')
        loc("pc_adj1", "Gallery", "Room", "pc_wing", '{"room_role": "corridor"}')
        loc("pc_adj2", "Solar", "Room", "pc_wing", '{"room_role": "solar"}')
        loc("pc_hearth", "Kitchen", "Room", "pc_wing", '{"room_role": "kitchen"}')
        loc("pc_wash", "Washhouse", "Room", "pc_wing", '{"room_role": "laundry"}')
        loc("pc_scap_bed", "Scapegoat Chamber", "Room", "pc_wing", '{"room_role": "chamber"}')
        for a, b in (("pc_room", "pc_adj1"), ("pc_room", "pc_adj2")):
            conn.execute("MATCH (x:LocationNode {id: $a}), (y:LocationNode {id: $b}) CREATE (x)-[:CONNECTS_TO]->(y)", {"a": a, "b": b})

        char("pc_mark_sm", "Small Mark", gold=20, home=fort)
        char("pc_mark_big", "Rich Mark", gold=500, vis=("Shrewd",), home=fort)
        char("pc_vic1", "Slain Commoner", home=fort)
        char("pc_vic2", "Slain Councillor", roles=("Steward",), council_of=pid, noble=True, home=fort)
        char("pc_vic3", "Slain Baron", noble=True, home=fort)
        char("pc_adj_a", "Nearby Guard", home=fort)
        char("pc_adj_b", "Nearby Clerk", home=fort)
        char("pc_constable", "Honest Constable", vis=("Honest", "Just"), values=("Honest", "Just"),
             roles=("Constable", "Marshal"), council_of=pid, home=fort)
        char("pc_pliable", "Pliable Lackey", vis=("Loyal", "Deceitful"), values=("Loyal",),
             roles=("Spymaster",), council_of=pid, home=fort)
        char("pc_councillor", "Just Councillor", vis=("Just", "Honest"), values=("Honest", "Just"),
             roles=("Chancellor",), council_of=pid, home=fort)
        char("pc_kin", "Victim Kin", vis=("Honest",), values=("Honest", "Just"), home=fort)
        char("pc_scapegoat", "Poor Scapegoat", vis=("Honest",), values=("Honest", "Just"), home=fort)
        set_op("pc_pliable", pid, 75)
        set_op("pc_constable", pid, 35)
        conn.execute("MATCH (a:Character {id: 'pc_kin'}), (b:Character {id: 'pc_vic1'}) CREATE (a)-[:IS_PARENT_OF]->(b)")
        conn.execute("MATCH (c:Character {id: 'pc_scapegoat'}), (r:LocationNode {id: 'pc_scap_bed'}) CREATE (c)-[:SLEEPS_AT]->(r)")
        for cid_k in ("pc_scapegoat", "pc_vic1", "pc_vic2", "pc_vic3", "pc_constable", "pc_pliable"):
            nk.ensure_knows_name(conn, pid, cid_k, "probe", now_min)

        # 1. Unseen pickpocket deed + non-telepathic victim discovery
        print("\n1. Unseen pickpocket & non-telepathic loss discovery")
        ca.h01 = lambda k: 0.99 if k.startswith("felt|") else (0.10 if k.startswith("miss|") else 0.5)
        r_sm = ca.pickpocket(conn, pid, "pc_mark_sm", "pc_room", {pid: "pc_room", "pc_mark_sm": "pc_room"}, now_min, [])
        d_sm = deeds.get(conn, r_sm["deed_id"]) if r_sm.get("deed_id") else None
        check("small unseen pickpocket mints secret theft deed (origin='play', player holds 'did')",
              r_sm.get("ok") and not r_sm.get("seen") and bool(d_sm) and d_sm["kind"] == "theft"
              and d_sm["origin"] == "play" and deeds.via_of(conn, pid, r_sm["deed_id"]) == "did", str((r_sm, d_sm)))
        check("small lift leaves victim unaware", not deeds.via_of(conn, "pc_mark_sm", r_sm["deed_id"]),
              str(deeds.via_of(conn, "pc_mark_sm", r_sm["deed_id"])))

        op_big0 = op_of("pc_mark_big", pid)
        est_big0 = virtues.esteem_row(conn, "pc_mark_big", pid)["score"]
        r_big = ca.pickpocket(conn, pid, "pc_mark_big", "pc_room",
                              {pid: "pc_room", "pc_mark_big": "pc_room"}, now_min + 30, [])
        check("substantial unseen pickpocket leaves victim discovering loss via pieced_unknown",
              r_big.get("ok") and not r_big.get("seen") and r_big.get("victim_noticed_loss")
              and deeds.via_of(conn, "pc_mark_big", r_big["deed_id"]) == "pieced_unknown", str(r_big))
        check("pieced_unknown has zero truth-oracle leak (no opinion/esteem drop against thief)",
              op_of("pc_mark_big", pid) == op_big0 and virtues.esteem_row(conn, "pc_mark_big", pid)["score"] == est_big0)
        ca.h01 = real_ca_h01

        # 2. Unseen player murder -> found_slain inquiry with blood/proximity/quarrel clues
        print("\n2. Unseen player murder -> found_slain inquiry + authentic clues")
        deeds.record(conn, "unlawful_search", pid, victim_id="pc_vic1", place_id="pc_room",
                     fort_id=fort, county_id=county, minute=now_min - 120, origin="play")
        locs_m = {pid: "pc_room", "pc_vic1": "pc_room", "pc_adj_a": "pc_adj1", "pc_adj_b": "pc_adj2"}
        ev_m = []
        rm1 = ca.murder(conn, pid, "pc_vic1", "pc_room", locs_m, now_min + 60, ev_m)
        cid1 = rm1.get("case_id") or ""
        k1 = je.case_of(conn, cid1) if cid1 else None
        did1 = deeds.death_id("pc_vic1")
        tr1 = case_trail.trail_of(conn, did1)
        clues1 = case_trail.slain_clues(conn, cid1, fort_id=fort, now_min=now_min + 60)
        check("unseen player murder opens real found_slain inquiry (no is_player bypass)",
              bool(rm1.get("ok")) and not rm1.get("seen") and bool(k1) and k1["state"] == "inquiry"
              and tr1.get("spec") == "found_slain" and len(ev_m) >= 1, str((rm1, k1, tr1)))
        check("authentic clues include player bloodstain (wardrobe), chamber proximity, and unlawful_search quarrel",
              pid in clues1["blood_cids"] and {"pc_adj_a", "pc_adj_b", pid} <= set(clues1["present"])
              and pid in clues1["quarrels"], str(clues1))
        check("household word_found_slain was emitted for the inquiry",
              any(cid1 in ((json.loads(r[0] or "{}").get("word") or {}).get("case_ids") or [])
                  for r in rows("MATCH (e:EventNode) WHERE e.template_key = 'word_found_slain' RETURN e.detail")))

        # 3. Investigator choice: self-lead & pliable vs Honest/Just Constable
        print("\n3. Investigator choice & loyalty divergence")
        je.mark_lord_told(conn, cid1, now_min + 61)
        cards = matters._inquiry_cards(conn, pid, {"today": day_ord, "title_id": matters.council_title_id(conn, pid)},
                                       deeds.viewer_namer(conn, pid), set(), only_case=cid1)
        check("matters inquiry card offers personal lead on violent inquiry and officer stances",
              bool(cards) and any(c["id"] == "lead_inquiry" for c in cards[0].get("_decree_choices") or ()), str(cards))
        r_self = cover_up.assign_investigator(conn, pid, cid1, pid, now_min=now_min + 65)
        check("leading personally keeps stance='self' with no lord exposure",
              r_self.get("ok") and r_self.get("stance") == "self" and not r_self.get("uncovered_lord"), str(r_self))

        r_pl = cover_up.assign_investigator(conn, pid, cid1, "pc_pliable", now_min=now_min + 70)
        comp_rows = rows("MATCH (d:Deed {kind: 'complicity'}) WHERE d.ref_id = $d RETURN d.id", {"d": did1})
        check("loyal/pliable investigator suppresses lord clues & records complicity deed",
              r_pl.get("ok") and r_pl.get("stance") == "pliable" and r_pl.get("suppressed")
              and not r_pl.get("uncovered_lord")
              and deeds.via_of(conn, "pc_pliable", did1) not in ("evidence", "saw")
              and all(pid not in (f.get("c") or ()) for f in (r_pl.get("findings") or ()) if f.get("k") in ("laundry", "quarrel"))
              and bool(comp_rows), str((r_pl, deeds.via_of(conn, "pc_pliable", did1), comp_rows)))

        est_c0 = virtues.esteem_row(conn, "pc_constable", pid)["score"]
        r_hn = cover_up.assign_investigator(conn, pid, cid1, "pc_constable", now_min=now_min + 75)
        est_c1 = virtues.esteem_row(conn, "pc_constable", pid)["score"]
        check("Honest/Just Constable follows trail onto lord, learns by evidence, esteem drops via virtues.judge",
              r_hn.get("ok") and r_hn.get("stance") == "honest" and r_hn.get("uncovered_lord")
              and deeds.via_of(conn, "pc_constable", did1) == "evidence" and est_c1 < est_c0
              and bool((je.case_of(conn, cid1) or {}).get("detail_obj", {}).get("trail_uncovered")),
              f"{r_hn} est {est_c0}->{est_c1}")

        # 4. Laundry & garment stain cleanup respecting QUEUE_CAP + cancel invariants + no auto-wash
        print("\n4. Bloody garment disposal, QUEUE_CAP & station cancel invariants")
        stains0 = wardrobe.all_stains(conn, pid)
        check("player wears a bloodstained garment after murder", bool(stains0), str(stains0))
        blood_iid = stains0[0]["item_id"]
        # Fill laundry queue to QUEUE_CAP
        for idx in range(sj.QUEUE_CAP):
            sj.enqueue(conn, "pc_wash", "laundry", item_id=f"pc_fill_{idx}", owner_cid="pc_adj_a", now_min=now_min + 80)
        blob_before = rows("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": blood_iid})[0][0]
        worn_before = wardrobe.worn_item_ids(conn, pid)
        r_full = cover_up.dispose_bloody_garment(conn, pid, blood_iid, "laundry", room_id="pc_wash", now_min=now_min + 81)
        check("QUEUE_CAP full refuses laundry drop WITHOUT mutating ItemNode.blob or stripping worn",
              not r_full.get("ok") and rows("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": blood_iid})[0][0] == blob_before
              and wardrobe.worn_item_ids(conn, pid) == worn_before, str(r_full))
        # Free one slot and queue it
        sj.cancel_job(conn, "pc_wash", item_id="pc_fill_0")
        r_q = cover_up.dispose_bloody_garment(conn, pid, blood_iid, "laundry", room_id="pc_wash", now_min=now_min + 82)
        check("free laundry slot queues garment cleanly",
              r_q.get("ok") and sj.find_job(conn, item_id=blood_iid)[0] is not None, str(r_q))
        # Wearing queued garment cancels its in_station job (wardrobe.sync_worn invariant)
        rec_p = outfit_store.load_outfit(conn, pid) or {}
        b_item = wardrobe._parse_blob(rows("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": blood_iid})[0][0])
        slot_b = (b_item.get("values") or {}).get("slot") or "outer"
        w_re = dict(rec_p.get("worn") or {})
        w_re[slot_b] = dict(b_item.get("values") or {}, item_id=blood_iid, stain=b_item.get("stain"))
        outfit_store.wear(conn, pid, w_re, station=rec_p.get("station"), tag=rec_p.get("tag"), band=rec_p.get("band"))
        check("wearing a queued garment cancels its station job",
              sj.find_job(conn, item_id=blood_iid)[0] is None)
        # Re-queue and verify cover_up.daily never auto-washes player stains
        r_q2 = cover_up.dispose_bloody_garment(conn, pid, blood_iid, "laundry", room_id="pc_wash", now_min=now_min + 85)
        cover_up.daily(conn, day_ord + 1)
        b_after_daily = wardrobe._parse_blob(rows("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": blood_iid})[0][0])
        check("cover_up.daily never auto-washes player bloodstains",
              r_q2.get("ok") and isinstance((b_after_daily or {}).get("stain"), dict)
              and b_after_daily["stain"].get("kind") == "blood", str(b_after_daily))
        # Burn from laundry station cancels job and deletes garment (making sure another garment exists)
        r_burn = cover_up.dispose_bloody_garment(conn, pid, blood_iid, "burn", room_id="pc_hearth", now_min=now_min + 90)
        check("burning bloody garment from laundry cancels station job and destroys ItemNode",
              r_burn.get("ok") and sj.find_job(conn, item_id=blood_iid)[0] is None
              and not rows("MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": blood_iid}), str(r_burn))
        # Stain another garment, queue in laundry, then plant/move -> cancels station job!
        blood_mv = wardrobe.stain_worn_garment(conn, pid, "blood", now_min + 91)
        r_q_mv = cover_up.dispose_bloody_garment(conn, pid, blood_mv, "laundry", room_id="pc_wash", now_min=now_min + 91)
        r_pl_g = cover_up.plant_evidence(conn, pid, "pc_scapegoat", cid1, blood_mv, room_id="pc_scap_bed", now_min=now_min + 91)
        check("moving/planting a laundry-queued bloody garment cancels its station job",
              bool(blood_mv) and r_q_mv.get("ok") and r_pl_g.get("ok")
              and sj.find_job(conn, item_id=blood_mv)[0] is None, str((r_q_mv, r_pl_g)))
        # Stain another garment and self-wash -> clears live blood clues
        blood2 = wardrobe.stain_worn_garment(conn, pid, "blood", now_min + 92)
        r_wash = cover_up.dispose_bloody_garment(conn, pid, blood2, "wash", room_id="pc_wash", now_min=now_min + 95)
        check("self-washing clears bloodstain so live_blood_clues no longer flags player",
              bool(blood2) and r_wash.get("ok")
              and pid not in case_trail.slain_clues(conn, cid1, fort_id=fort, now_min=now_min + 95)["blood_cids"], str(r_wash))

        # 5. Planting/framing evidence on scapegoat + exposure blowback when witnesses crack
        print("\n5. Framing scapegoat & witness-crack exposure risk")
        probe_fixtures.create_full(conn, "ItemNode", {"id": "pc_dagger", "name": "Bloodied dagger", "value": 15, "bonus": "", "blob": "{}"})
        conn.execute("MATCH (c:Character {id: $p}), (i:ItemNode {id: 'pc_dagger'}) CREATE (c)-[:OWNS_ITEM]->(i)", {"p": pid})
        r_fr = cover_up.frame_scapegoat(conn, pid, "pc_scapegoat", cid1, item_id="pc_dagger",
                                        room_id="pc_scap_bed", charge=True, now_min=now_min + 100)
        sr_scap = search.search_room(conn, pid, "pc_scap_bed", case_id=cid1)
        check("framing plants tied evidence in scapegoat chamber and charges them via charge_case",
              r_fr.get("ok") and r_fr.get("charged")
              and (je.case_of(conn, cid1) or {}).get("accused_id") == "pc_scapegoat"
              and any(x["id"] == "pc_dagger" and x["tied"] for x in sr_scap["items"]), str((r_fr, sr_scap)))
        virtues.reset_tallies()
        est_sc0 = virtues.esteem_row(conn, "pc_scapegoat", pid)["score"]
        est_cn0 = virtues.esteem_row(conn, "pc_councillor", pid)["score"]
        k_fr = je.case_of(conn, cid1)
        d_fr = k_fr["detail_obj"]
        d_fr["cracked"] = ["pc_adj_a"]
        je._set_case(conn, cid1, detail=json.dumps(d_fr))
        r_exp = cover_up.check_frame_exposure(conn, cid1, now_min=now_min + 110)
        check("cracked witness exposes framing with real virtues.judge() esteem blowback",
              r_exp.get("exposed") and "pc_scapegoat" in r_exp.get("judged", [])
              and virtues.esteem_row(conn, "pc_scapegoat", pid)["score"] < est_sc0
              and virtues.esteem_row(conn, "pc_councillor", pid)["score"] < est_cn0, str(r_exp))

        # 6. Burying inquiry -> virtues.judge() esteem cost & Noble/Councillor Sheriff/Liege escalation
        print("\n6. Burying inquiry esteem cost & noble/councillor Sheriff/Liege escalation")
        # 6a: Commoner murder buried -> virtues.judge() esteem drop, no Sheriff escalation
        deeds.record(conn, "murder", pid, victim_id="pc_vic1", place_id="pc_room", fort_id=fort, county_id=county,
                     minute=now_min + 200, deed_id="deed_pc_comm_bury", origin="play")
        c_comm = je.open_inquiry(conn, "deed_pc_comm_bury", "", opened_by=pid, minute=now_min + 200)["case_id"]
        virtues.reset_tallies()
        est_k0 = virtues.esteem_row(conn, "pc_kin", pid)["score"]
        est_cc0 = virtues.esteem_row(conn, "pc_councillor", pid)["score"]
        r_bc = cover_up.bury_inquiry(conn, pid, c_comm, reason="no leads", now_min=now_min + 210)
        check("burying commoner inquiry mints concealment deed & drops esteem via virtues.judge (no Shire escalation)",
              r_bc.get("ok") and not r_bc.get("escalated")
              and (deeds.get(conn, r_bc.get("deed_id") or "") or {}).get("kind") == "concealment"
              and virtues.esteem_row(conn, "pc_kin", pid)["score"] < est_k0
              and virtues.esteem_row(conn, "pc_councillor", pid)["score"] < est_cc0, str(r_bc))

        # 6b: Seated councillor murdered unseen + buried hastily over fresh blood -> Sheriff writ & Shire inquiry (zero oracle!)
        rm2 = ca.murder(conn, pid, "pc_vic2", "pc_room",
                        {pid: "pc_room", "pc_vic2": "pc_room", "pc_adj_a": "pc_adj1", "pc_adj_b": "pc_adj2"},
                        now_min + 300, [])
        cid2 = rm2["case_id"]
        virtues.reset_tallies()
        r_b2 = cover_up.bury_inquiry(conn, pid, cid2, reason="accident", now_min=now_min + 320)
        k2 = je.case_of(conn, cid2)
        esc2 = r_b2.get("escalation") or {}
        ltr2 = pe.load_letter(conn, esc2["letter_id"]) if esc2.get("letter_id") else None
        check("hasty burial of seated councillor over unresolved blood/trail escalates to Sheriff inquiry + sealed shire_summons",
              r_b2.get("escalated") and k2 and k2["court"] == "shire" and k2["state"] == "inquiry"
              and not esc2.get("bound_over") and bool(ltr2) and ltr2.get("seal_kind") == "shire_summons",
              str((r_b2, k2 and (k2["state"], k2["court"]), ltr2 and ltr2.get("seal_kind"))))

        # 6c: Noble murdered + Honest Constable uncovers lord -> hasty burial binds lord over to Shire docket!
        rm3 = ca.murder(conn, pid, "pc_vic3", "pc_room",
                        {pid: "pc_room", "pc_vic3": "pc_room", "pc_adj_a": "pc_adj1", "pc_adj_b": "pc_adj2"},
                        now_min + 400, [])
        cid3 = rm3["case_id"]
        cover_up.assign_investigator(conn, pid, cid3, "pc_constable", now_min=now_min + 410)
        r_b3 = cover_up.bury_inquiry(conn, pid, cid3, reason="closed", now_min=now_min + 420)
        k3 = je.case_of(conn, cid3)
        esc3 = r_b3.get("escalation") or {}
        docket_ids = [c["id"] for c in ss.docket(conn, county)]
        check("burying noble inquiry after Honest Constable uncovered trail binds lord to Shire docket + shire_summons",
              r_b3.get("escalated") and esc3.get("bound_over") and k3 and k3["state"] == "bound_over"
              and k3["court"] == "shire" and k3["accused_id"] == pid and cid3 in docket_ids
              and bool(esc3.get("letter_id")), str((r_b3, k3 and (k3["state"], k3["accused_id"]), docket_ids)))

        # 6d: Verify matters.act() end-to-end hooks lead_inquiry & close_inquiry burial cleanly
        deeds.record(conn, "murder", pid, victim_id="pc_vic1", place_id="pc_room", fort_id=fort, county_id=county,
                     minute=now_min + 500, deed_id="deed_pc_mat_bury", origin="play")
        c_mat = je.open_inquiry(conn, "deed_pc_mat_bury", "", opened_by=pid, minute=now_min + 500)["case_id"]
        je.mark_lord_told(conn, c_mat, now_min + 501)
        r_mld = matters.act(conn, pid, f"case:{c_mat}", "decree", {"choice": "lead_inquiry"}, light=True)
        virtues.reset_tallies()
        r_mcl = matters.act(conn, pid, f"case:{c_mat}", "decree", {"choice": "close_inquiry"}, light=True)
        check("matters.act() supports lead_inquiry & triggers cover_up.on_inquiry_buried on close_inquiry",
              r_mld.get("ok") and r_mcl.get("ok")
              and ((je.case_of(conn, c_mat) or {}).get("detail_obj", {}).get("cover_lead") or {}).get("stance") == "self"
              and bool((je.case_of(conn, c_mat) or {}).get("detail_obj", {}).get("burial_judged")),
              str((r_mld, r_mcl, (je.case_of(conn, c_mat) or {}).get("detail_obj"))))

        # 7. Wave 2 Blocker Regressions (#2, #3, #4, #5)
        print("\n7. Wave 2 blocker regressions (innocent-lord NPC murder, deferred timing, INQUIRY_KEEP, disposal invariants)")
        # 7a (Blocker #2): NPC-committed noble murder where innocent lord has hunting/duel blood + NPC eyewitness
        char("pc_npc_killer", "NPC Cutthroat", home=fort)
        char("pc_npc_vic", "Slain NPC Noble", noble=True, home=fort)
        char("pc_npc_eye", "NPC Witness", home=fort)
        d_npc = deeds.record(conn, "murder", "pc_npc_killer", victim_id="pc_npc_vic", place_id="pc_room",
                             fort_id=fort, county_id=county, minute=now_min + 600,
                             deed_id="deed_pc_npc_murder", origin="play")
        deeds.learn(conn, "pc_npc_eye", d_npc, "saw", now_min + 601, feel=False, queue=False)
        c_npc = je.open_inquiry(conn, d_npc, "", opened_by=pid, minute=now_min + 602)["case_id"]
        case_trail.lay(conn, d_npc, "found_slain", place=fort, room="pc_room", minute=now_min + 600,
                       present=["pc_adj_a", "pc_adj_b", "pc_npc_killer"], keep=["pc_npc_killer"], blood_scene=True)
        b_hunt = wardrobe.stain_worn_garment(conn, pid, "blood", now_min + 605)
        r_inn = cover_up.assign_investigator(conn, pid, c_npc, "pc_constable", now_min=now_min + 610)
        r_bury_inn = cover_up.bury_inquiry(conn, pid, c_npc, reason="closed", now_min=now_min + 620)
        k_npc = je.case_of(conn, c_npc)
        check("Blocker #2: innocent lord on NPC murder never oracle-teaches via='evidence' and burial never binds lord as murderer",
              bool(b_hunt) and not r_inn.get("uncovered_lord")
              and deeds.via_of(conn, "pc_constable", d_npc) != "evidence"
              and r_bury_inn.get("escalated") and not (r_bury_inn.get("escalation") or {}).get("bound_over")
              and k_npc and k_npc["state"] == "inquiry" and k_npc["court"] == "shire" and k_npc["accused_id"] == "",
              str((r_inn, deeds.via_of(conn, "pc_constable", d_npc), r_bury_inn, k_npc and (k_npc["state"], k_npc["accused_id"]))))
        if b_hunt:
            cover_up.dispose_bloody_garment(conn, pid, b_hunt, "wash", room_id="pc_wash", now_min=now_min + 625)

        # 7b (Blocker #3): Deferred Day-0 assignment does not snapshot blood; mid-inquiry wash clears before resolution; pliable suppresses
        from db import officer_missions as om
        char("pc_vic4", "Slain Guest", home=fort)
        rm4 = ca.murder(conn, pid, "pc_vic4", "pc_room",
                        {pid: "pc_room", "pc_vic4": "pc_room", "pc_adj_a": "pc_adj1", "pc_adj_b": "pc_adj2"},
                        now_min + 700, [])
        cid4 = rm4["case_id"]
        b_def = wardrobe.stain_worn_garment(conn, pid, "blood", now_min + 701)
        r_def = cover_up.assign_investigator(conn, pid, cid4, "pc_constable", now_min=now_min + 702, deferred=True)
        k4_d0 = je.case_of(conn, cid4)
        check("Blocker #3a: deferred Day-0 assign records cover_lead without snapshotting blood or teaching evidence",
              r_def.get("ok") and r_def.get("deferred") and not r_def.get("findings")
              and not (k4_d0["detail_obj"].get("found") or [])
              and not k4_d0["detail_obj"].get("trail_uncovered")
              and deeds.via_of(conn, "pc_constable", k4_d0["deed_id"]) != "evidence",
              str((r_def, k4_d0["detail_obj"])))
        # Mid-inquiry self-wash BEFORE mission resolves -> live resolution finds zero player blood!
        for st_g in wardrobe.all_stains(conn, pid):
            if st_g.get("kind") == "blood" and st_g.get("item_id"):
                cover_up.dispose_bloody_garment(conn, pid, st_g["item_id"], "wash", room_id="pc_wash", now_min=now_min + 710)
        st_m4 = om._fe()._load_state(conn)
        m4 = {"id": "m_pc_def4", "kind": "inquire", "case_id": cid4, "owner_pid": pid,
              "officer_cid": "pc_constable", "started_day": day_ord, "due_day": day_ord + 2, "state": "active"}
        om._resolve_inquire(conn, st_m4, m4, day_ord + 2)
        k4_res = je.case_of(conn, cid4)
        check("Blocker #3b: mid-inquiry wash clears bloodstain before _resolve_inquire runs",
              not any(f.get("k") == "laundry" and pid in (f.get("c") or ()) for f in (k4_res["detail_obj"].get("found") or ()))
              and not k4_res["detail_obj"].get("trail_uncovered"),
              str(k4_res["detail_obj"]))
        # Pliable officer in _resolve_inquire suppresses lord bloodstain & records complicity
        char("pc_vic5", "Slain Herald", home=fort)
        rm5 = ca.murder(conn, pid, "pc_vic5", "pc_room",
                        {pid: "pc_room", "pc_vic5": "pc_room", "pc_adj_a": "pc_adj1", "pc_adj_b": "pc_adj2"},
                        now_min + 800, [])
        cid5 = rm5["case_id"]
        b_pl5 = wardrobe.stain_worn_garment(conn, pid, "blood", now_min + 801)
        cover_up.assign_investigator(conn, pid, cid5, "pc_pliable", now_min=now_min + 802, deferred=True)
        m5 = {"id": "m_pc_def5", "kind": "inquire", "case_id": cid5, "owner_pid": pid,
              "officer_cid": "pc_pliable", "started_day": day_ord, "due_day": day_ord + 2, "state": "active"}
        om._resolve_inquire(conn, st_m4, m5, day_ord + 2)
        k5_res = je.case_of(conn, cid5)
        check("Blocker #3c: pliable officer suppresses lord blood in _resolve_inquire and marks cover_lead.suppressed",
              bool(b_pl5)
              and not any(f.get("k") == "laundry" and pid in (f.get("c") or ()) for f in (k5_res["detail_obj"].get("found") or ()))
              and (k5_res["detail_obj"].get("cover_lead") or {}).get("suppressed") is True,
              str(k5_res["detail_obj"]))
        if b_pl5:
            cover_up.dispose_bloody_garment(conn, pid, b_pl5, "wash", room_id="pc_wash", now_min=now_min + 810)

        # 7c (Blocker #4): INQUIRY_KEEP preserves planted/cover_lead/trail_uncovered/burial_judged/poison_clues across reopen; _fit_detail trims poison_clues first
        d_re = deeds.record(conn, "murder", pid, victim_id="pc_vic1", place_id="pc_room", fort_id=fort, county_id=county,
                            minute=now_min + 900, deed_id="deed_pc_reopen", origin="play")
        c_re = je.open_inquiry(conn, d_re, "", opened_by=pid, minute=now_min + 901)["case_id"]
        det_re = dict((je.case_of(conn, c_re) or {}).get("detail_obj") or {})
        det_re.update(planted=[{"item": "pc_dagger", "target": "pc_scapegoat", "by": pid, "deed": "d_pl", "day": day_ord}],
                      cover_lead={"by": "pc_constable", "stance": "honest", "day": day_ord},
                      trail_uncovered=True, burial_judged=day_ord,
                      poison_clues={"means": "poison", "cupbearers": ["pc_adj_a"], "apothecaries": [], "grudges": []})
        je.save_case_detail(conn, c_re, det_re)
        je.charge_from_inquiry(conn, c_re, "pc_scapegoat", "murder", accuser_cid=pid)
        je.withdraw_press(conn, c_re, pid)
        det_after = (je.case_of(conn, c_re) or {}).get("detail_obj") or {}
        big_det = {"planted": [{"item": "x"}], "cracked": ["c1"], "poison_clues": {"cupbearers": [f"c_{i}" for i in range(250)]}}
        je._fit_detail(big_det)
        check("Blocker #4: INQUIRY_KEEP preserves planted/cover_lead/trail_uncovered/burial_judged/poison_clues; _fit_detail drops poison_clues before planted/cracked",
              bool(det_after.get("planted")) and bool(det_after.get("cover_lead"))
              and det_after.get("trail_uncovered") is True and det_after.get("burial_judged") == day_ord
              and bool(det_after.get("poison_clues"))
              and "poison_clues" not in big_det and bool(big_det.get("planted")) and bool(big_det.get("cracked")),
              str((sorted(det_after.keys()), sorted(big_det.keys()))))

        # 7d (Blocker #5): dispose_bloody_garment preserves station job on sole_garment burn refusal, deletes ITEM_AT on wash, cancels old station job on move
        loc("pc_wash2", "Outer Laundry", "Room", "pc_wing", '{"room_role": "laundry"}')
        char("pc_solo", "Sole Tunic Man", home=fort)
        solo_iid = "pc_solo_tunic"
        probe_fixtures.create_full(conn, "ItemNode", {
            "id": solo_iid, "name": "Wool tunic", "value": 10, "bonus": "",
            "blob": json.dumps({"kind": "garment", "values": {"g": "peasant_tunic", "slot": "body"},
                                "kept": "pc_wash", "carrier": None, "stain": {"kind": "blood", "at_min": now_min + 950}}),
        })
        conn.execute("MATCH (c:Character {id: 'pc_solo'}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"i": solo_iid})
        conn.execute("MATCH (i:ItemNode {id: $i}), (l:LocationNode {id: 'pc_wash'}) CREATE (i)-[:ITEM_AT]->(l)", {"i": solo_iid})
        r_s1 = cover_up.dispose_bloody_garment(conn, "pc_solo", solo_iid, "laundry", room_id="pc_wash", now_min=now_min + 951)
        r_s_burn = cover_up.dispose_bloody_garment(conn, "pc_solo", solo_iid, "burn", room_id="pc_hearth", now_min=now_min + 952)
        job_after_refusal = sj.find_job(conn, item_id=solo_iid)[0]
        r_s_move = cover_up.dispose_bloody_garment(conn, "pc_solo", solo_iid, "laundry", room_id="pc_wash2", now_min=now_min + 953)
        q_old = [x for x in ((sj._load_all(conn).get("pc_wash") or {}).get("items") or ()) if x.get("item_id") == solo_iid]
        q_new = [x for x in ((sj._load_all(conn).get("pc_wash2") or {}).get("items") or ()) if x.get("item_id") == solo_iid]
        conn.execute("MATCH (i:ItemNode {id: $i}), (l:LocationNode {id: 'pc_wash2'}) CREATE (i)-[:ITEM_AT]->(l)", {"i": solo_iid})
        r_s_wash = cover_up.dispose_bloody_garment(conn, "pc_solo", solo_iid, "wash", room_id="pc_wash2", now_min=now_min + 954)
        item_at_after_wash = rows("MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->(l:LocationNode) RETURN l.id", {"i": solo_iid})
        check("Blocker #5: sole_garment burn refusal keeps station job intact; cross-station laundry cancels prior job; wash deletes ITEM_AT",
              r_s1.get("ok") and not r_s_burn.get("ok") and r_s_burn.get("reason") == "sole_garment"
              and job_after_refusal is not None
              and r_s_move.get("ok") and not q_old and len(q_new) == 1
              and r_s_wash.get("ok") and not item_at_after_wash,
              str((r_s_burn, bool(job_after_refusal), len(q_old), len(q_new), r_s_wash, item_at_after_wash)))
    finally:
        ca.h01 = real_ca_h01
        cover_up._h01 = real_cu_h01
        del conn
        db.close()

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
