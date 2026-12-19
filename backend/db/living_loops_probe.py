"""living_loops_probe.py — Epic 2 Wave 1 Slice 5 (Loop 6 Faith/Relics + Loop 7 Countryside/Occult).

World-agnostic, zero-LLM, zero-SKIP integration probe pinning every Loop 6 and Loop 7 deliverable
and hard invariant (Six Truth Oracles, Kuzu Law #10, Virtue Axis, coin conservation, station invariants,
LLM prompt caps). Run via run_probes.py only.
"""
import datetime, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py."); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import (  # noqa: E402
    church_court, clergy_gen, confession as cf, construction_jobs as cj, deeds, drama_engine as de,
    econ, feasts, finance_engine as fe, finance_works as fw, holy_sites as hs, justice_engine as je,
    keep_table as kt, laundry_engine as le, outlaw_sites as os_mod, outfit_store, pilgrimage_vows as pv,
    post_engine, probe_fixtures as pf, purse, religion, religion_mechanics as rm, room_items as RI,
    sites, skills, station_jobs as sj, vampire as vp, virtues, wardrobe, witch_craft as wc,
    witch_social as ws, word, workplace, world_paths,
)

PASS = FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok: PASS += 1; print(f"  ok    {label}")
    else: FAIL += 1; print(f"  FAIL  {label}  {detail}")


def _rows(conn, q, p=None):
    res, out = conn.execute(q, p or {}), []
    while res.has_next(): out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _loc(conn, lid, name, ltype, blob=None, parent=None, x=120.0, y=120.0):
    conn.execute("MATCH (l:LocationNode {id: $i}) DETACH DELETE l", {"i": lid})
    pf.create_full(conn, "LocationNode", {
        "id": lid, "name": name, "type": ltype, "x": float(x), "y": float(y),
        "blob": json.dumps(blob) if isinstance(blob, dict) else str(blob or ""),
    })
    if parent:
        conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)", {"p": parent, "c": lid})


def _soul(conn, cid, name, day_ord, *, age=28, gender="Male", roles=None, vis=None, hid=None,
          loc=None, sleep=None, home="", gold=500, faith="rel_catholic", physique=None):
    conn.execute("MATCH (c:Character {id: $i}) DETACH DELETE c", {"i": cid})
    today_d = datetime.date.fromordinal(max(1, int(day_ord)))
    dob = datetime.date(max(1, today_d.year - int(age)), today_d.month, min(today_d.day, 28))
    pf.create_full(conn, "Character", {
        "id": cid, "name": name, "gender": gender, "dob": dob, "is_noble": "Noble" in (roles or ()),
        "is_dead": False, "is_placeholder": False, "roles": list(roles or ["Resident"]),
        "home_id": str(home or loc or ""), "health": 100, "stress": 25, "gold": int(gold),
        "visible_traits": list(vis or []), "hidden_traits": list(hid or []), "physical_traits": [],
        "values": [], "sexuality": "Heterosexual", "soul": "", "outfit": "",
        "physique": json.dumps(physique if physique is not None else {"height": 2}),
    })
    if loc: conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})
    if sleep: conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:SLEEPS_AT]->(l)", {"c": cid, "l": sleep})
    if faith:
        conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": cid, "r": faith})
    return cid


def _set_edge(conn, a, b, rel, score):
    q = f"MATCH (x:Character {{id: $a}})-[r:{rel}]->(y:Character {{id: $b}})"
    if _one(conn, q + " RETURN r.score LIMIT 1", {"a": a, "b": b}):
        conn.execute(q + " SET r.score = $s", {"a": a, "b": b, "s": int(score)})
    else:
        conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) CREATE (x)-[:{rel} {{score: $s}}]->(y)", {"a": a, "b": b, "s": int(score)})


def _set_faith(conn, cid, rid):
    conn.execute("MATCH (c:Character {id: $c})-[r:FOLLOWS_RELIGION]->() DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": cid, "r": rid})


def _move_static(conn, cid, lid):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->() DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": lid})


def _words_of_kind(conn, kind):
    out = []
    for eid, raw in _rows(conn, "MATCH (e:EventNode) WHERE coalesce(e.detail, '') CONTAINS $k RETURN e.id, e.detail ORDER BY e.id", {"k": f'"{kind}"'}):
        try: det = json.loads(raw or "{}")
        except Exception: det = {}
        w = det.get("word") if isinstance(det, dict) else None
        if isinstance(w, dict) and w.get("kind") == kind:
            out.append((str(eid), w))
    return out


def main():
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        religion.ensure_religions(conn); rm.ensure_schema(conn); deeds.configure(conn)
        pv.configure(conn); je.configure(conn); post_engine.configure(conn); sj.configure(conn)
        de.ensure_schema(conn); os_mod.configure(conn); workplace.ensure_schema(conn)
        d0 = cf._today_ord(conn); now_min = d0 * 1440 + 600
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 600", {"d": datetime.date.fromordinal(d0)})
        pid = str((_one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1") or [""])[0])
        pname = str((_one(conn, "MATCH (c:Character {id: $p}) RETURN c.name", {"p": pid}) or ["Lord"])[0])
        _set_faith(conn, pid, "rel_catholic")
        conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 8000, c.visible_traits = ['Just']", {"p": pid})

        # Build isolated county/fort/keep/rooms owned by pid for deterministic zero-flake tests
        cty, tid, fort, keep = "llp_county", "llp_title", "llp_fort", "llp_keep"
        chapel, hall, solar, bed, laundry = "llp_chapel", "llp_hall", "llp_solar", "llp_bed", "llp_laundry"
        town, shrine, sh_rm, hideout, hid_den = "llp_town", "llp_shrine", "llp_sh_rm", "llp_hideout", "llp_hid_den"
        _loc(conn, cty, "Alderwick", "County", {"wealth_mult": 1.0, "banditry": 40})
        _loc(conn, fort, "Alderwick Keep", "Fortification", {}, parent=cty)
        _loc(conn, keep, "Keep", "Structure", {}, parent=fort)
        _loc(conn, chapel, "Castle Chapel", "Room", {"room_role": "chapel", "plan_key": "chapel"}, parent=keep)
        _loc(conn, hall, "Great Hall", "Room", {"room_role": "great_hall", "plan_key": "great_hall"}, parent=keep)
        _loc(conn, solar, "Lord's Solar", "Room", {"room_role": "solar", "plan_key": "solar"}, parent=keep)
        _loc(conn, bed, "Lord's Bedchamber", "Room", {"room_role": "bedroom", "plan_key": "lord_bed"}, parent=keep)
        _loc(conn, laundry, "Keep Laundry", "Room", {"room_role": "laundry", "plan_key": "laundry"}, parent=keep)
        _loc(conn, town, "Alderton", "Settlement", {"kind": "Town", "seat": True}, parent=cty)
        _loc(conn, shrine, "St Alban's Shrine", "Structure", {"charter_subcategory": "Church", "religious_plan": "church"}, parent=town)
        _loc(conn, sh_rm, "Shrine Nave", "Room", {"room_role": "chapel"}, parent=shrine)
        _loc(conn, hideout, "Wolfwood Hideout", "Structure", {"kind": "Bandit Hideout", "secret_poi": "Bandit Hideout"}, parent=cty)
        _loc(conn, hid_den, "Outlaw Den", "Room", {"room_role": "den"}, parent=hideout)
        conn.execute("MATCH (t:TitleNode {id: $t}) DETACH DELETE t", {"t": tid})
        pf.create_full(conn, "TitleNode", {"id": tid, "name": "County of Alderwick", "tier": "Count", "gold": 8000, "military_strength": 10})
        conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) CREATE (t)-[:CAPITAL_LOCATION]->(l)", {"t": tid, "l": cty})
        conn.execute("MATCH (t:TitleNode {id: $t}), (r:ReligionNode {id: 'rel_catholic'}) CREATE (t)-[:STATE_RELIGION]->(r)", {"t": tid})
        conn.execute("MATCH (c:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"p": pid, "t": tid})
        conn.execute("MATCH (c:Character {id: $p}) SET c.home_id = $h", {"p": pid, "h": fort})
        conn.execute("MATCH (c:Character {id: $p})-[r:SLEEPS_AT]->() DELETE r", {"p": pid})
        conn.execute("MATCH (c:Character {id: $p}), (l:LocationNode {id: $l}) CREATE (c)-[:SLEEPS_AT]->(l)", {"p": pid, "l": bed})
        _move_static(conn, pid, solar)
        # Seed econ county + castle barn
        est = econ.load(conn)
        ec = econ.county(est, cty); ec.setdefault("church_d", 1000); ec.setdefault("folk_d", 2000); ec["band"] = "enough"
        ec.setdefault("stock", {}).update({"grain_sack": 80.0, "ale_cask": 20.0, "wine_cask": 10.0, "spice_box": 5.0})
        econ.barn(est, fort).update({"grain_sack": 60.0, "ale_cask": 8.0, "wine_cask": 6.0})
        econ.save(conn, est)

        # --- 1. LOOP 6: Live Chapel Confession Narration ---
        print("1. Loop 6: Live chapel confession narration via live character_locations")
        pr_ch = _soul(conn, "llp_pr_ch", "Father Cuthbert", d0, roles=["Priest", "Chaplain"], vis=["Zealous"], loc=solar, home=fort)
        sin_npc = _soul(conn, "llp_sin_npc", "Giles Sinner", d0, roles=["Courtier"], vis=["Honest"], loc=solar, home=fort)
        sin_loud = deeds.record(conn, "theft", sin_npc, victim_id=pid, place_id=hall, minute=now_min - 40, deed_id="deed_llp_loud")
        loud_day = next(d for d in range(d0 + 2, d0 + 80) if cf._h01(f"chapel_whisper|{sin_npc}|{sin_loud}|{d}") < 0.25)
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 600", {"d": datetime.date.fromordinal(loud_day)})
        de._confess_beat_sweep.pop(fort, None)
        evs_here = []
        # Notice priest, sinner, and player are in SOLAR in Kuzu LOCATED_IN, but live locations place them in CHAPEL!
        live_locs = {pr_ch: chapel, sin_npc: chapel, pid: chapel}
        beat_loud = de._tick_chapel_confession(conn, fort, events_out=evs_here, locations=live_locs)
        pid_knows_loud = bool(_one(conn, "MATCH (:Character {id: $p})-[:KNOWS_DEED]->(:Deed {id: $d}) RETURN 1", {"p": pid, "d": sin_loud}))
        check("1a live character_locations stages loud confession, emits narration to events_out & teaches player",
              bool(beat_loud and beat_loud.get("ok") and not beat_loud.get("whispering"))
              and bool(evs_here and "Giles Sinner" in evs_here[0] and "Father Cuthbert" in evs_here[0])
              and pid in (beat_loud.get("overheard_by") or ()) and pid_knows_loud, f"beat={beat_loud} evs={evs_here}")
        sin_wh = deeds.record(conn, "theft", sin_npc, victim_id=pid, place_id=hall, minute=now_min - 20, deed_id="deed_llp_whisper")
        wh_day = next(d for d in range(loud_day + 2, loud_day + 80) if cf._h01(f"chapel_whisper|{sin_npc}|{sin_wh}|{d}") >= 0.25)
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 600", {"d": datetime.date.fromordinal(wh_day)})
        de._confess_beat_sweep.pop(fort, None)
        evs_away = []
        beat_wh = de._tick_chapel_confession(conn, fort, events_out=evs_away, locations={pr_ch: chapel, sin_npc: chapel, pid: solar})
        pid_knows_wh = bool(_one(conn, "MATCH (:Character {id: $p})-[:KNOWS_DEED]->(:Deed {id: $d}) RETURN 1", {"p": pid, "d": sin_wh}))
        seal_wh = _one(conn, "MATCH (:Character {id: $pr})-[r:KNOWS_DEED]->(:Deed {id: $d}) RETURN r.hush_how", {"pr": pr_ch, "d": sin_wh})
        check("1b whispered confession preserves seal (player learns nothing) and omits narration when player away",
              bool(beat_wh and beat_wh.get("whispering")) and not evs_away and not pid_knows_wh and seal_wh == ["seal"],
              f"beat={beat_wh} evs={evs_away} seal={seal_wh}")
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 600", {"d": datetime.date.fromordinal(d0)})

        # --- 2. LOOP 6: penance_fasts Live Loop ---
        print("2. Loop 6: penance_fasts cue, breaking at table/drink/feast, keeping for Temperate/Zealous")
        _set_faith(conn, pid, "rel_orthodox"); _set_faith(conn, pr_ch, "rel_orthodox")
        sin_f1 = deeds.record(conn, "theft", pid, victim_id=sin_npc, place_id=hall, minute=now_min - 10, deed_id="deed_llp_fast1")
        cf.start_confession(conn, pid, pr_ch, sin_f1, room_id=chapel, whispering=True, day=d0, locations={pid: chapel, pr_ch: chapel})
        cf.propose_penance(conn, pid, pr_ch, sin_f1, kind="fast", fast_days=4, day=d0)
        cf.answer_penance(conn, pid, pr_ch, sin_f1, True, day=d0)
        cue = cf.fasting_prompt_cue(conn, pid, day=d0)
        check("2a fasting_prompt_cue returns <=1 compact sentence with zero quotes",
              bool(cue) and len(cue) <= 160 and '"' not in cue and cue.count(".") <= 1, repr(cue))
        meal_r = kt.record_meal(conn, pid, hall, now_min=now_min, witnesses=[sin_npc])
        d_f1_after = deeds.get(conn, sin_f1)
        check("2b keep_table.record_meal voids fast, mints broken_vow & clears cue",
              meal_r.get("fast_broken") and bool(meal_r.get("broken_vow_deed_ids"))
              and d_f1_after.get("punishment") == "penance_broken" and not d_f1_after.get("absolved")
              and cf.fasting_prompt_cue(conn, pid, day=d0) == "", str(meal_r))
        # offer_drink_to breaks ONLY receiver's fast, NOT giver's fast
        sin_f2 = deeds.record(conn, "theft", pid, victim_id=sin_npc, place_id=hall, minute=now_min - 9, deed_id="deed_llp_fast2")
        cf.start_confession(conn, pid, pr_ch, sin_f2, room_id=chapel, whispering=True, day=d0, locations={pid: chapel, pr_ch: chapel})
        cf.propose_penance(conn, pid, pr_ch, sin_f2, kind="fast", fast_days=4, day=d0)
        cf.answer_penance(conn, pid, pr_ch, sin_f2, True, day=d0)
        btl = kt.mint_bottle(conn, "wine_bottle", owner_cid=pid, room_id=solar, now_min=now_min)
        of_r = kt.offer_drink_to(conn, pid, sin_npc, solar, item_id=btl, locations={pid: solar, sin_npc: solar}, now_min=now_min)
        still_fasting = bool(cf.active_fasts(conn, pid, day=d0))
        dr_r = kt.draw_drink(conn, pid, solar, item_id=btl, locations={pid: solar})
        check("2c offer_drink_to spares pourer's fast; draw_drink breaks drinker's fast",
              of_r.get("ok") and still_fasting and dr_r.get("ok") and dr_r.get("fast_broken") and not cf.active_fasts(conn, pid, day=d0),
              f"of={of_r} still={still_fasting} dr={dr_r}")
        RI.destroy_item(conn, btl)
        # Feast breaks host's active fast
        sin_f3 = deeds.record(conn, "theft", pid, victim_id=sin_npc, place_id=hall, minute=now_min - 8, deed_id="deed_llp_fast3")
        cf.start_confession(conn, pid, pr_ch, sin_f3, room_id=chapel, whispering=True, day=d0, locations={pid: chapel, pr_ch: chapel})
        cf.propose_penance(conn, pid, pr_ch, sin_f3, kind="fast", fast_days=4, day=d0)
        cf.answer_penance(conn, pid, pr_ch, sin_f3, True, day=d0)
        est_f, fin_f = econ.load(conn), (fe._load_state(conn) or {})
        f_res = feasts.hold(conn, pid, "modest", "feast", day=d0, econ_st=est_f, fin_state=fin_f, guests=[sin_npc], confirm_dearth=True)
        check("2d feasts.hold breaks fasting host's penance fast",
              f_res.get("ok") and pid in (f_res.get("fasts_broken") or ()) and not cf.active_fasts(conn, pid, day=d0), str(f_res))
        # Keeping fast to end_day absolves + earns Temperate/Zealous bump
        sin_f4 = deeds.record(conn, "theft", pid, victim_id=sin_npc, place_id=hall, minute=now_min - 7, deed_id="deed_llp_fast4")
        cf.start_confession(conn, pid, pr_ch, sin_f4, room_id=chapel, whispering=True, day=d0, locations={pid: chapel, pr_ch: chapel})
        cf.propose_penance(conn, pid, pr_ch, sin_f4, kind="fast", fast_days=3, day=d0)
        cf.answer_penance(conn, pid, pr_ch, sin_f4, True, day=d0)
        cf.daily_tick(conn, d0 + 3)
        vis_after = set((_one(conn, "MATCH (c:Character {id: $p}) RETURN coalesce(c.visible_traits, [])", {"p": pid}) or [[]])[0])
        check("2e keeping fast absolves sin & earns Temperate/Zealous bump",
              deeds.get(conn, sin_f4).get("absolved") and bool(vis_after & {"Temperate", "Zealous"}), str(vis_after))
        _set_faith(conn, pid, "rel_catholic"); _set_faith(conn, pr_ch, "rel_catholic")

        # --- 3. LOOP 6: try_break_seal (4-arg contest), Pilgrim Badge, Stolen Relic (Zero-Oracle!) ---
        print("3. Loop 6: Seal pressure contest, pilgrim badge regard & zero-oracle stolen relic inquiry")
        spymaster = _soul(conn, "llp_spy", "Odo Spymaster", d0, roles=["Spymaster"], vis=["Deceitful", "Genius"], hid=["Schemer"], loc=solar, home=fort)
        weak_inv = _soul(conn, "llp_weak_inv", "Tim Naive", d0, roles=["Courtier"], vis=["Honest", "Imbecile", "Trusting"], loc=solar, home=fort)
        deceit_pr = _soul(conn, "llp_dpr", "Father Malachi", d0, roles=["Priest"], vis=["Deceitful", "Lazy"], loc=chapel, home=fort)
        conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = 18", {"c": spymaster})
        conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = 1", {"c": weak_inv})
        conn.execute("MATCH (c:Character {id: $c}) SET c.learning = 14", {"c": deceit_pr})
        d_s1 = deeds.record(conn, "theft", sin_npc, victim_id=pid, place_id=hall, minute=now_min - 5, deed_id="deed_llp_seal1")
        cf.start_confession(conn, sin_npc, pr_ch, d_s1, room_id=chapel, whispering=True, day=d0, locations={sin_npc: chapel, pr_ch: chapel})
        cf.start_confession(conn, sin_npc, deceit_pr, d_s1, room_id=chapel, whispering=True, day=d0, locations={sin_npc: chapel, deceit_pr: chapel})
        r_hon = cf.try_break_seal(conn, spymaster, pr_ch, d_s1, d0)
        r_weak = cf.try_break_seal(conn, weak_inv, deceit_pr, d_s1, d0)
        r_ok = cf.try_break_seal(conn, spymaster, deceit_pr, d_s1, d0)
        spy_knows = bool(_one(conn, "MATCH (:Character {id: $s})-[:KNOWS_DEED]->(:Deed {id: $d}) RETURN 1", {"s": spymaster, "d": d_s1}))
        check("3a try_break_seal 4-arg refuses honest priest & weak intrigue; succeeds high-intrigue vs Deceitful + broken_vow",
              not r_hon["ok"] and r_hon["reason"] == "seal_inviolable"
              and not r_weak["ok"] and r_weak["reason"] == "seal_held"
              and r_ok["ok"] and spy_knows and bool(deeds.get(conn, r_ok["broken_vow_deed_id"])),
              f"hon={r_hon} weak={r_weak} ok={r_ok}")
        # Blocker #2 regression: Zealous+Deceitful priest NEVER breaks the confession seal
        zd_pr = _soul(conn, "llp_zdpr", "Father Zealot", d0, roles=["Priest"], vis=["Zealous", "Deceitful"], loc=chapel, home=fort)
        conn.execute("MATCH (c:Character {id: $c}) SET c.learning = 1", {"c": zd_pr})
        d_zd = deeds.record(conn, "theft", sin_npc, victim_id=pid, place_id=hall, minute=now_min - 5, deed_id="deed_llp_seal_zd")
        cf.start_confession(conn, sin_npc, zd_pr, d_zd, room_id=chapel, whispering=True, day=d0, locations={sin_npc: chapel, zd_pr: chapel})
        r_zd = cf.try_break_seal(conn, spymaster, zd_pr, d_zd, d0, reason="bribe")
        zd_seal = (_one(conn, "MATCH (:Character {id: $p})-[r:KNOWS_DEED]->(:Deed {id: $d}) RETURN coalesce(r.hush_how, '')", {"p": zd_pr, "d": d_zd}) or [""])[0]
        check("3a2 Zealous+Deceitful priest refuses seal breach (seal_inviolable) & keeps hush_how='seal'",
              not r_zd["ok"] and r_zd["reason"] == "seal_inviolable" and zd_seal == "seal", f"r_zd={r_zd} seal={zd_seal}")
        # Pilgrim badge regard bonus & cue
        lay_npc = _soul(conn, "llp_lay", "Wat Cynic", d0, roles=["Courtier"], vis=["Cynical"], loc=hall, home=fort)
        pv.equip_pilgrim_badge(conn, pid, faith_id="rel_catholic", site_loc_id=shrine)
        b_clergy, b_lay = pv.pilgrim_badge_regard_bonus(conn, pr_ch, pid), pv.pilgrim_badge_regard_bonus(conn, lay_npc, pid)
        cue_b = pv.pilgrim_badge_cue(conn, pr_ch, pid)
        check("3b pilgrim_badge gives subtle pious regard & <=1 sentence cue to clergy/Zealous only",
              b_clergy >= 4 and b_lay == 0 and bool(cue_b) and len(cue_b) <= 160 and '"' not in cue_b and cue_b.count(".") <= 1
              and pv.pilgrim_badge_cue(conn, lay_npc, pid) == "", f"cl={b_clergy} lay={b_lay} cue={cue_b!r}")
        # Stolen shrine relic (UNWITNESSED): church head inquiry + furious bishop letter, ZERO oracle leak!
        bishop = _soul(conn, clergy_gen._cid("churchhead", cty), "Bishop Anselm", d0, roles=["Bishop", clergy_gen.HEAD_ROLE], vis=["Zealous"], loc=shrine, home=town)
        r_st = hs._load_state(conn); r_st.setdefault("holy_sites", {})[shrine] = {
            "faith": "rel_catholic", "rank": hs.GREAT, "county": cty, "name": "St Alban's Shrine",
            "relic": "the Reliquary of Saint Alban", "x": 120.0, "y": 120.0}
        conn.execute("MATCH (g:GameState) SET g.religion_state = $s", {"s": json.dumps(r_st)})
        pv.ensure_shrine_relic(conn, shrine, sh_rm)
        stl = pv.steal_shrine_relic(conn, pid, shrine, sh_rm, day_ord=d0, locations={pid: sh_rm})
        inq_case = je.case_of(conn, stl.get("inquiry_case_id") or "")
        ltr = post_engine.load_letter(conn, stl.get("bishop_letter_id") or "")
        bish_knows = bool(_one(conn, "MATCH (:Character {id: $b})-[:KNOWS_DEED]->(:Deed {id: $d}) RETURN 1", {"b": bishop, "d": stl.get("sacrilege_deed_id") or ""}))
        ltr_txt = json.dumps(ltr or {})
        check("3c unwitnessed steal_shrine_relic opens ZERO-ORACLE sacrilege inquiry & bishop letter (no culprit leak!)",
              stl.get("ok") and not stl.get("seen") and bool(inq_case) and inq_case["state"] == "inquiry"
              and (inq_case.get("accused_id") or "") == "" and not bish_knows
              and bool(ltr) and ltr.get("sender_cid") == bishop and ltr.get("recipient_cid") == pid
              and pname.lower() not in (ltr.get("gist") or "").lower() and "unknown hand" in (ltr.get("gist") or "").lower(),
              f"stl={stl} case={inq_case} ltr={ltr_txt[:220]}")

        # --- 4. LOOP 7: Outlaw Hideouts, Work-Site Injuries & Laundry Stalls ---
        print("4. Loop 7: Outlaw hideout matters, construction injury alerts & laundry stall alerts")
        outlaw = _soul(conn, "llp_outlaw", "Black Wat", d0, roles=["Outlaw"], loc=hid_den, gold=120)
        marshal = _soul(conn, "llp_marshal", "Sir Baldwin", d0, roles=["Marshal", "Household Knight"], loc=hall, home=fort)
        conn.execute("MATCH (c:Character {id: $m}) SET c.council_of = $p", {"m": marshal, "p": pid})
        check("4a undiscovered hideout hidden from pending_site_matters (fog-of-war)",
              all(m["site_id"] != hideout for m in os_mod.pending_site_matters(conn, pid, d0)))
        os_mod.reveal_county_secret(conn, pid, cty, "scout", d0)
        ms_out = [m for m in os_mod.pending_site_matters(conn, pid, d0) if m["site_id"] == hideout]
        ro_away = os_mod.resolve_site_matter(conn, pid, hideout, "ride_out", day_ord=d0, locations={pid: solar})
        p0_g, o0_g = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.CHAR, outlaw))
        pc_res = os_mod.resolve_site_matter(conn, pid, hideout, "parley_cut", day_ord=d0, mode="extort", pence=25, locations={pid: solar})
        p1_g, o1_g = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.CHAR, outlaw))
        hidden_after_ext = all(m["site_id"] != hideout for m in os_mod.pending_site_matters(conn, pid, d0))
        pc_dup = os_mod.resolve_site_matter(conn, pid, hideout, "parley_cut", day_ord=d0, mode="extort", pence=25, locations={pid: solar})
        p2_g, o2_g = purse.balance(conn, (purse.CHAR, pid)), purse.balance(conn, (purse.CHAR, outlaw))
        dm_res = os_mod.resolve_site_matter(conn, pid, hideout, "dispatch_marshal", day_ord=d0, locations={pid: solar})
        check("4b outlaw site matters: ride_out needs travel, parley_cut conserves coin & clears/blocks same-day farm, dispatch_marshal clears site",
              len(ms_out) == 1 and ro_away.get("ok") and ro_away.get("needs_travel")
              and pc_res.get("ok") and p1_g - p0_g == 25 and o0_g - o1_g == 25
              and hidden_after_ext and not pc_dup.get("ok") and p2_g == p1_g and o2_g == o1_g
              and dm_res.get("ok") and bool(dm_res.get("marshal_cid"))
              and all(m["site_id"] != hideout for m in os_mod.pending_site_matters(conn, pid, d0)),
              f"ro={ro_away} pc={pc_res} hid={hidden_after_ext} dup={pc_dup} dm={dm_res}")
        # Work-site injury -> word.send_word + pending_injury_matters + resolve_injury('care')
        worker = _soul(conn, "llp_worker", "Hugh Mason", d0, roles=["Mason", "Resident"], loc=town, home=town, gold=10)
        cblob = fw._county_blob(conn, cty)
        cblob["works"] = {"active": {"key": "mill", "site_id": "llp_wsite", "place_id": town, "lord_cid": pid, "started_day": d0, "weeks": 4, "weeks_done": 1}}
        conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b", {"c": cty, "b": json.dumps(cblob)})
        _loc(conn, "llp_wsite", "Mill Site", "Structure", {}, parent=town)
        cj.open_site(conn, cty, cblob["works"]["active"], d0, now_min=now_min)
        inj_d = next(d for d in range(d0 + 20, d0 + 600) if cj._h01("site_injury", cty, "mill", d) < cj.INJURY_DAILY_P)
        sp_r = cj.daily_site_pass(conn, inj_d, inj_d * 1440 + 600)
        inj_ms = cj.pending_injury_matters(conn, pid, inj_d)
        inj_words = _words_of_kind(conn, "work_injury")
        w0_g = purse.balance(conn, (purse.CHAR, inj_ms[0]["victim_cid"])) if inj_ms else 0
        rc_inj = cj.resolve_injury(conn, pid, inj_ms[0]["site_id"], "care", county_id=cty) if inj_ms else {}
        w1_g = purse.balance(conn, (purse.CHAR, inj_ms[0]["victim_cid"])) if inj_ms else 0
        check("4c daily_site_pass injury fires word.send_word, surfaces pending_injury_matters & resolve_injury('care') conserves 12d",
              sp_r.get("injuries", 0) >= 1 and bool(inj_words) and len(inj_ms) >= 1
              and rc_inj.get("ok") and w1_g - w0_g == cj.INJURY_CARE_D
              and not cj.pending_injury_matters(conn, pid, inj_d), f"sp={sp_r} w={len(inj_words)} ms={inj_ms} rc={rc_inj}")
        # Laundry stall -> on_stall word.send_word + dedupe + pending_stall_matters + station invariants
        _soul(conn, "llp_steward", "Aelfric Steward", d0, roles=["Steward", "Household"], loc=hall, home=fort)
        wardrobe.ensure(conn, pid)
        p_gar = next(i for i, b in wardrobe._owned_blobs(conn, pid).items() if wardrobe.is_washable(b))
        RI._mutate_blob(conn, p_gar, lambda d: d.update(stain={"kind": "blood", "at_min": now_min}))
        sj.prune_station(conn, laundry, lambda _j: False)
        sj.enqueue(conn, laundry, "laundry", item_id=p_gar, owner_cid=pid, return_room=bed, from_room=laundry, work_min=10, now_min=now_min)
        v_st1 = sj.tick_station(conn, laundry, now_min + 30)
        v_st2 = sj.tick_station(conn, laundry, now_min + 45)
        st_words = _words_of_kind(conn, "laundry_stall")
        st_ms = [m for m in le.pending_stall_matters(conn, pid, d0) if m["station_room"] == laundry]
        keep_blob = str((_one(conn, "MATCH (l:LocationNode {id: $k}) RETURN coalesce(l.blob, '')", {"k": keep}) or [""])[0])
        p_gar_blob = wardrobe._blob_of(conn, p_gar) or {}
        check("4d laundry on_stall sends deduped Steward word, surfaces Matter, leaves Structure.blob clean & player stain unwashed",
              v_st1.get("stalled") and v_st2.get("stalled") and len(st_words) == 1 and len(st_ms) == 1
              and "station_queues" not in keep_blob and (p_gar_blob.get("stain") or {}).get("kind") == "blood",
              f"w={len(st_words)} ms={st_ms} stain={p_gar_blob.get('stain')}")

        # --- 5. LOOP 7: Autonomous NPC Witches, Zero-Oracle Poppet & Age-14 Vampire Awakening ---
        print("5. Loop 7: Monthly NPC witches, zero-oracle poppet matters & age-14 vampire awakening")
        w_a = _soul(conn, "llp_wa", "Morwenna Secretwitch", d0, gender="Female", roles=["Herbalist"], vis=["Kind", "Brave"], hid=["Witch"], loc=town, home=town, gold=200)
        w_b = _soul(conn, "llp_wb", "Isolde Hedgewitch", d0, gender="Female", roles=["Wise Woman"], vis=["Compassionate", "Brave"], hid=["Witch"], loc=town, home=town, gold=200)
        w_cl = _soul(conn, "llp_wcl", "Edric Buyer", d0, roles=["Resident"], vis=["Trusting"], loc=town, home=town, gold=400)
        _set_edge(conn, w_cl, w_a, "OPINION_OF", 50); _set_edge(conn, w_cl, w_a, "TRUST_OF", 50)
        _set_edge(conn, w_a, w_b, "OPINION_OF", 30); _set_edge(conn, w_b, w_a, "OPINION_OF", 30)
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:HAS_MET]->(b)", {"a": w_a, "b": w_b})
        # Give w_a an in-stock herbal_remedy so commission_craft delivers immediately
        pf.create_full(conn, "ItemNode", {"id": "llp_w_stock", "name": "Herbal Remedy", "value": 18, "bonus": "herbal_remedy",
                                          "blob": json.dumps({"kind": "witch_item", "craft": "herbal_remedy", "maker": w_a, "potency": 1.0, "kept": "carried", "carrier": w_a})})
        conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: 'llp_w_stock'}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": w_a})
        m_d = next(d for d in range(d0 + 60, d0 + 600, 30)
                   if ws._h01(f"witch_mcomm|{w_a}|{d // 30}") < 0.35 and ws._h01(f"witch_mcov|{w_a}|{w_b}|{d // 30}") < 0.30)
        st_w = wc.load_witch_state(conn); st_w["last_auto_day"] = m_d - 1; st_w["last_monthly_day"] = m_d - 31; wc.save_witch_state(conn, st_w)
        dp_m = ws.daily_witch_pass(conn, m_d, m_d * 1440 + 480)
        check("5a monthly NPC witch step commissions craft via npc_accepts_craft_offer + forms coven",
              dp_m.get("npc_commissioned", 0) >= 1 and dp_m.get("npc_coven_joined", 0) >= 1 and ws.coven_of(conn, w_a) is not None, str(dp_m))
        # Zero-oracle bedside Wax Hex Poppet discovery & Matters
        maid = _soul(conn, "llp_maid", "Berta Maid", d0, gender="Female", roles=["Chambermaid", "Household"], loc=bed, home=fort)
        pop1, pop2 = "llp_pop_1", "llp_pop_2"
        for pid_i in (pop1, pop2):
            pf.create_full(conn, "ItemNode", {"id": pid_i, "name": "Wax Hex Poppet", "value": 35, "bonus": "hex_poppet",
                                              "blob": json.dumps({"kind": "witch_item", "craft": "hex_poppet", "maker": w_a, "potency": 1.5, "bound_to": pid, "sympathetic": True, "kept": bed, "carrier": None})})
            conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": w_a, "i": pid_i})
            RI.place_item(conn, pid_i, bed, spot="bedside", by_cid=w_a, now_min=now_min)
        disc = ws.discover_bedside_poppet(conn, bed, maid, now_min=now_min, fort_id=fort)
        p_ms = ws.pending_poppet_matters(conn, pid, d0)
        pop_words = _words_of_kind(conn, "poppet_found")
        blob_chk = json.dumps({"disc": disc, "matters": p_ms, "words": pop_words}).lower()
        r_inq = ws.resolve_poppet_matter(conn, pid, pop1, "open_inquiry", day_ord=d0, now_min=now_min)
        p_case = je.case_of(conn, r_inq.get("case_id") or "")
        r_burn = ws.resolve_poppet_matter(conn, pid, pop2, "burn", day_ord=d0, now_min=now_min)
        check("5b bedside Wax Hex Poppet discovery & inquiry are STRICTLY ZERO-ORACLE (never name witch) & burn destroys item",
              len(p_ms) == 2 and bool(pop_words) and w_a not in blob_chk and "morwenna" not in blob_chk
              and r_inq.get("ok") and bool(p_case) and p_case["state"] == "inquiry" and (p_case.get("accused_id") or "") == ""
              and w_a not in json.dumps(p_case).lower()
              and r_burn.get("ok") and _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": pop2}) is None
              and not ws.pending_poppet_matters(conn, pid, d0), f"inq={r_inq} case={p_case} burn={r_burn}")
        # Age-14 Vampire Awakening urgent household word + compact sire/childe state_lines
        seat_f = str(word.seat_of(conn, pid) or fort)
        sire = _soul(conn, "llp_vsire", "Lord Draven", d0, age=35, loc=hall, home=seat_f)
        child14 = _soul(conn, "llp_vkid14", "Alaric Youth", d0, age=14, loc=seat_f, home=seat_f)
        conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (p)-[:IS_PARENT_OF]->(c)", {"p": pid, "c": child14})
        vp.make_dormant_vampire(conn, child14)
        awk = vp.awaken_dormant_due(conn, now_min)
        ill_words = [w for _, w in _words_of_kind(conn, "illness") if child14 in (w.get("subjects") or ())]
        ill_txt = json.dumps(ill_words).lower()
        check("5c age-14 vampire awakening fires urgent zero-oracle household word (never says 'vampire')",
              child14 in awk and vp.is_vampire_cid(conn, child14) and bool(ill_words)
              and ill_words[0].get("urgent") is True and ill_words[0].get("scope") == word.HOUSEHOLD
              and "vampire" not in ill_txt, f"awk={awk} w={ill_words}")
        # Sire/childe state_lines (known vs unknown true_sire_cid)
        vp.make_vampire(conn, sire, now_min - 20000, fresh=False)
        childe_k = _soul(conn, "llp_vch_k", "Elen Childe", d0, age=24, loc=hall, home=fort)
        childe_u = _soul(conn, "llp_vch_u", "Bram Asleep", d0, age=24, loc=hall, home=fort)
        vp.make_vampire(conn, childe_k, now_min - 20000, fresh=False, sire_cid=sire, turned_by="Lord Draven")
        vp.make_vampire(conn, childe_u, now_min - 20000, fresh=False, true_sire_cid=sire)
        ph_s = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.physique", {"c": sire})[0]
        ph_ck = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.physique", {"c": childe_k})[0]
        ph_cu = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.physique", {"c": childe_u})[0]
        sl_s = vp.state_lines(ph_s, 35, now_min, conn=conn, cid=sire)
        sl_s_sated = vp.state_lines(ph_s, 35, now_min, thirst=85, conn=conn, cid=sire)
        sl_ck = vp.state_lines(ph_ck, 24, now_min, conn=conn, cid=childe_k)
        sl_cu = vp.state_lines(ph_cu, 24, now_min, conn=conn, cid=childe_u)
        check("5d vampire.state_lines adds <=1 compact sire/childe sentence (0 quotes), caps sated+lineage to <=2 & never leaks unknown true_sire_cid",
              any("Elen Childe" in s and '"' not in s and s.count(".") <= 1 for s in sl_s)
              and len(sl_s_sated) <= 2
              and any("Lord Draven" in s and '"' not in s and s.count(".") <= 1 for s in sl_ck)
              and all("Lord Draven" not in s for s in sl_cu), f"s={sl_s} sated={sl_s_sated} ck={sl_ck} cu={sl_cu}")

        # --- 6. WAVE 2: matters.build & matters.act for all 4 Loop 7 Matters ---
        print("6. Wave 2: matters.build & matters.act for Loop 7 countryside/household dilemmas")
        from db import blackmail, matters, officer_missions as om
        import dialogue_dynamic_ext as ddx
        # Re-open 1 outlaw hideout, 1 injury, 1 bedside poppet (laundry stall is already pending!)
        _soul(conn, "llp_outlaw2", "Red Hobb", d0, roles=["Outlaw"], loc=hid_den, gold=90)
        ost2 = os_mod.load_state(conn); ost2.setdefault("sites", {}).pop(hideout, None); os_mod.save_state(conn, ost2)
        c_data = sj._load_all(conn)
        for _qk, _cst in c_data.items():
            if isinstance(_cst, dict) and _cst.get("kind") == "construction":
                for _j in (_cst.get("items") or ()):
                    if isinstance(_j.get("meta"), dict) and _j["meta"].get("county_id") == cty:
                        _j["meta"]["injury"] = {"cid": worker, "name": "Hugh Mason", "role": "Mason", "day": d0, "resolved": False}
        sj._save_all(conn, c_data)
        pop3 = "llp_pop_3"
        pf.create_full(conn, "ItemNode", {"id": pop3, "name": "Wax Hex Poppet", "value": 35, "bonus": "hex_poppet",
                                          "blob": json.dumps({"kind": "witch_item", "craft": "hex_poppet", "maker": w_a, "potency": 1.5, "bound_to": pid, "kept": bed, "carrier": None})})
        conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": w_a, "i": pop3})
        RI.place_item(conn, pop3, bed, spot="bedside", by_cid=w_a, now_min=now_min)
        ws.discover_bedside_poppet(conn, bed, maid, now_min=now_min, fort_id=fort)
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 600", {"d": datetime.date.fromordinal(d0)})
        m_list, _, _ = matters.build(conn, pid, light=True, skip=("military",))
        m_by_id = {m["id"]: m for m in m_list}
        mid_os, mid_ls, mid_pp = f"outlaw_site:{hideout}", f"laundry_stall:{laundry}", f"hex_poppet:{pop3}"
        mid_wi = next((k for k in m_by_id if k.startswith("work_injury:")), "")
        a_os = matters.act(conn, pid, mid_os, "answer", {"choice": "dispatch_marshal"}, skip=("military",), light=True)
        a_wi = matters.act(conn, pid, mid_wi, "answer", {"choice": "press"}, skip=("military",), light=True) if mid_wi else {}
        a_ls = matters.act(conn, pid, mid_ls, "answer", {"choice": "hire_laundress"}, skip=("military",), light=True)
        a_pp = matters.act(conn, pid, mid_pp, "answer", {"choice": "burn"}, skip=("military",), light=True)
        m_after = {m["id"] for m in matters.build(conn, pid, light=True, skip=("military",))[0]}
        p_stain_after = ((wardrobe._blob_of(conn, p_gar) or {}).get("stain") or {}).get("kind")
        check("6a matters.build surfaces all 4 Loop 7 Matters & matters.act resolves/clears them (zero-oracle & stain intact)",
              all(k in m_by_id and m_by_id[k]["source"] == "countryside" for k in (mid_os, mid_wi, mid_ls, mid_pp) if k)
              and bool(mid_wi) and w_a not in json.dumps(m_by_id.get(mid_pp) or {}).lower()
              and a_os.get("ok") and a_wi.get("ok") and a_ls.get("ok") and bool(a_ls.get("hired_cid")) and a_pp.get("ok")
              and not ({mid_os, mid_wi, mid_ls, mid_pp} & m_after) and p_stain_after == "blood",
              f"found={[k in m_by_id for k in (mid_os, mid_wi, mid_ls, mid_pp)]} acts={(a_os.get('ok'), a_wi.get('ok'), a_ls.get('ok'), a_pp.get('ok'))} stain={p_stain_after}")

        # --- 7. WAVE 2: officer_missions look_into & blackmail _tell_all seal pressure ---
        print("7. Wave 2: look_into & blackmail try_break_seal pressure on Honest vs Deceitful priests")
        d_li = deeds.record(conn, "theft", sin_npc, victim_id=pid, place_id=hall, minute=now_min - 4, deed_id="deed_llp_li_seal")
        cf.start_confession(conn, sin_npc, pr_ch, d_li, room_id=chapel, whispering=True, day=d0, locations={sin_npc: chapel, pr_ch: chapel})
        cf.start_confession(conn, sin_npc, deceit_pr, d_li, room_id=chapel, whispering=True, day=d0, locations={sin_npc: chapel, deceit_pr: chapel})
        m_li = {"id": "m_llp_li", "kind": "look_into", "owner_pid": pid, "officer_cid": spymaster, "deed_id": d_li, "state": "open"}
        om._resolve_look_into(conn, {}, m_li, d0)
        h_hon = (_one(conn, "MATCH (:Character {id: $p})-[r:KNOWS_DEED]->(:Deed {id: $d}) RETURN coalesce(r.hush_how, '')", {"p": pr_ch, "d": d_li}) or [""])[0]
        h_dec = (_one(conn, "MATCH (:Character {id: $p})-[r:KNOWS_DEED]->(:Deed {id: $d}) RETURN coalesce(r.hush_how, '')", {"p": deceit_pr, "d": d_li}) or [""])[0]
        check("7a look_into pressures Deceitful priest (breaks seal & reports witness) while Honest priest holds firm",
              deceit_pr in (m_li.get("witnesses_found") or ()) and pr_ch not in (m_li.get("witnesses_found") or ())
              and h_hon == "seal" and h_dec == "lapsed:seal",
              f"wits={m_li.get('witnesses_found')} hon={h_hon} dec={h_dec}")
        d_bm = deeds.record(conn, "theft", sin_npc, victim_id=pid, place_id=hall, minute=now_min - 3, deed_id="deed_llp_bm_seal")
        cf.start_confession(conn, sin_npc, pr_ch, d_bm, room_id=chapel, whispering=True, day=d0, locations={sin_npc: chapel, pr_ch: chapel})
        cf.start_confession(conn, sin_npc, deceit_pr, d_bm, room_id=chapel, whispering=True, day=d0, locations={sin_npc: chapel, deceit_pr: chapel})
        bm_hon = blackmail._tell_all(conn, {"from_cid": spymaster, "to_cid": pr_ch, "about_kind": "person", "about_id": sin_npc}, now_min)
        bm_dec = blackmail._tell_all(conn, {"from_cid": spymaster, "to_cid": deceit_pr, "about_kind": "person", "about_id": sin_npc}, now_min)
        h_bhon = (_one(conn, "MATCH (:Character {id: $p})-[r:KNOWS_DEED]->(:Deed {id: $d}) RETURN coalesce(r.hush_how, '')", {"p": pr_ch, "d": d_bm}) or [""])[0]
        h_bdec = (_one(conn, "MATCH (:Character {id: $p})-[r:KNOWS_DEED]->(:Deed {id: $d}) RETURN coalesce(r.hush_how, '')", {"p": deceit_pr, "d": d_bm}) or [""])[0]
        check("7b blackmail._tell_all breaks Deceitful priest's seal while Honest priest holds firm",
              d_bm not in (bm_hon.get("told") or ()) and h_bhon == "seal"
              and d_bm in (bm_dec.get("told") or ()) and h_bdec == "lapsed:seal",
              f"hon={bm_hon}/{h_bhon} dec={bm_dec}/{h_bdec}")
        fog_cue = pv.pilgrim_badge_cue(conn, pr_ch, pid, target_name="the one before you")
        reg_ids = {e["id"] for e in ddx.EXT_REGISTRY}
        check("7c ddx registers penance_fast & pilgrim_badge and pilgrim_badge_cue honours fog-of-war target_name",
              {"penance_fast", "pilgrim_badge"} <= reg_ids and "the one before you" in fog_cue and pname not in fog_cue,
              f"cue={fog_cue!r}")
        # Blocker #6 regression: poppet open_inquiry stamps lord_told so Justice docket surfaces it when told_rule_armed
        prev_ta = je._told_armed.get(id(conn))
        je._told_armed[id(conn)] = True
        try:
            pop_lt = "llp_pop_lt"
            pf.create_full(conn, "ItemNode", {"id": pop_lt, "name": "Wax Hex Poppet", "value": 35, "bonus": "hex_poppet",
                                              "blob": json.dumps({"kind": "witch_item", "craft": "hex_poppet", "maker": w_a, "potency": 1.5, "bound_to": pid, "kept": bed, "carrier": None})})
            conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)", {"c": w_a, "i": pop_lt})
            RI.place_item(conn, pop_lt, bed, spot="bedside", by_cid=w_a, now_min=now_min)
            ws.discover_bedside_poppet(conn, bed, maid, now_min=now_min, fort_id=fort)
            a_lt = matters.act(conn, pid, f"hex_poppet:{pop_lt}", "answer", {"choice": "open_inquiry"}, skip=("military",), light=True)
            c_lt = je.case_of(conn, a_lt.get("case_id") or "")
            j_ids = {m["id"] for m in matters.build(conn, pid, light=True, skip=("military",))[0]}
            c_lt_id = f"case:{c_lt['id']}" if c_lt else ""
            check("7d poppet open_inquiry stamps lord_told and surfaces on Justice docket under told_rule_armed",
                  a_lt.get("ok") and bool(c_lt) and je.lord_told(conn, pid, c_lt) and c_lt_id in j_ids,
                  f"a={a_lt} told={je.lord_told(conn, pid, c_lt) if c_lt else None} in_docket={c_lt_id in j_ids}")
        finally:
            if prev_ta is None: je._told_armed.pop(id(conn), None)
            else: je._told_armed[id(conn)] = prev_ta
        # NIT #4 regression: Honest/Zealous officer in look_into refuses to pressure Deceitful priest to break seal
        d_li_hon = deeds.record(conn, "theft", sin_npc, victim_id=pid, place_id=hall, minute=now_min - 2, deed_id="deed_llp_li_honoff")
        cf.start_confession(conn, sin_npc, deceit_pr, d_li_hon, room_id=chapel, whispering=True, day=d0, locations={sin_npc: chapel, deceit_pr: chapel})
        hon_off = _soul(conn, "llp_hon_off", "Sir Honest", d0, roles=["Chaplain"], vis=["Honest", "Zealous"], loc=solar, home=fort)
        conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = 18", {"c": hon_off})
        m_li_hon = {"id": "m_llp_li_h", "kind": "look_into", "owner_pid": pid, "officer_cid": hon_off, "deed_id": d_li_hon, "state": "open"}
        om._resolve_look_into(conn, {}, m_li_hon, d0)
        h_still = (_one(conn, "MATCH (:Character {id: $p})-[r:KNOWS_DEED]->(:Deed {id: $d}) RETURN coalesce(r.hush_how, '')", {"p": deceit_pr, "d": d_li_hon}) or [""])[0]
        check("7e Honest/Zealous officer in look_into never pressures Deceitful priest to break confession seal",
              deceit_pr not in (m_li_hon.get("witnesses_found") or ()) and h_still == "seal",
              f"wits={m_li_hon.get('witnesses_found')} seal={h_still}")

        print(f"\nliving_loops_probe: {PASS} passed, {FAIL} failed")
    finally:
        conn.close(); db.close()
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
