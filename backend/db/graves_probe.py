"""Funerals, Keep Crypts (z=-1), Churchyard Graves, Bier, Processions & Sextons probe (OI-1094, OI-2136).
Run via: backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe graves_probe
"""
import datetime, json, math, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING: SOVEREIGN_WORLD_DIR unset — use run_probes.py"); sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import bodies, damage_scan, death_engine, death_narrative, drama_engine as de  # noqa: E402
from db import generate_on_demand as god, graves, life_deeds, poi_generator as pg  # noqa: E402
from db import presence_payload as pp, street_crowd as sc, town_rites as tr  # noqa: E402
from db import world_doctors as wd, world_paths, workplace as wp  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

PASSED, FAILED = [], []
def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""), flush=True)

def rows(conn, q, p=None): return bodies._rows(conn, q, p)
def one(conn, q, p=None): return bodies._one(conn, q, p)

db_path = world_paths.db_file()
db = kuzu.Database(db_path)
conn = kuzu.Connection(db)
bodies.configure(conn)
death_engine.ensure_schema(conn)
wp.ensure_schema(conn)

# --- G1: World doctors rev 26 + additive crypt & sexton idempotency -----------
check("G1a WORLD_REVISION bumped to 26 with crypts-sextons doctor",
      wd.WORLD_REVISION == 26 and any(d.name == "crypts-sextons" and d.revision == 26 for d in wd.REGISTRY),
      f"rev={wd.WORLD_REVISION}")

fort_row = one(conn, "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                     "WHERE f.type = 'Fortification' AND s.type = 'Structure' AND r.type = 'Room' "
                     "RETURN f.id, s.id ORDER BY f.id, s.id LIMIT 1")
assert fort_row, "world must have a materialized Fortification"
fort_id, keep_id = fort_row[0], fort_row[1]

# Snapshot footprint / visual_* before retrofit
before_fp = one(conn, "MATCH (f:LocationNode {id: $id}) RETURN coalesce(f.footprint, ''), coalesce(f.visual_buildings, ''), coalesce(f.visual_roads, '')", {"id": fort_id})
wd._mig_crypts_sextons(conn)
res1 = pg.post_emit_graves(conn, fort_id)
res2 = pg.post_emit_graves(conn, fort_id)
crypt_id = graves.crypt_room_of(conn, fort_id)
after_fp = one(conn, "MATCH (f:LocationNode {id: $id}) RETURN coalesce(f.footprint, ''), coalesce(f.visual_buildings, ''), coalesce(f.visual_roads, '')", {"id": fort_id})

check("G1b additive crypt created at z=-1 & idempotent on rerun",
      bool(crypt_id) and res1["crypt_id"] == crypt_id and res2["crypt_id"] == crypt_id and not res2["created_crypt"],
      f"crypt={crypt_id}, res1={res1}, res2={res2}")
crypt_meta = one(conn, "MATCH (r:LocationNode {id: $id}) RETURN r.z_level, r.blob, r.footprint, r.visual_buildings, r.visual_roads", {"id": crypt_id})
crypt_aps = [r[0] for r in rows(conn, "MATCH (r:LocationNode {id: $id})-[:CONTAINS]->(a:LocationNode) WHERE a.type = 'AssetPoint' RETURN a.name ORDER BY a.id", {"id": crypt_id})]
crypt_links = rows(conn, "MATCH (r:LocationNode {id: $id})-[:CONNECTS_TO]->(o:LocationNode) RETURN o.id ORDER BY o.id", {"id": crypt_id})
check("G1c crypt has z=-1, room_role='crypt', sarcophagi+candles, CONNECTS_TO link & non-NULL strings",
      bool(crypt_meta) and int(crypt_meta[0]) == -1 and json.loads(crypt_meta[1]).get("room_role") == "crypt"
      and crypt_meta[2] == "" and crypt_meta[3] == "" and crypt_meta[4] == ""
      and "Stone Sarcophagus" in crypt_aps and "Candle Stand" in crypt_aps and len(crypt_links) >= 1,
      f"meta={crypt_meta}, aps={crypt_aps}, links={crypt_links}")
check("G1d fort footprint/visual_* untouched by additive crypt", before_fp == after_fp, f"before={before_fp}, after={after_fp}")

sexton_id = graves.sexton_of(conn, fort_id)
sexton_row = one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles, c.voice_profile, c.secret, c.soul, c.dynasty", {"id": sexton_id}) if sexton_id else None
check("G1e deterministic Sexton minted (ch_<crc32>, WORKS_AT, non-NULL STRING cols, idempotent)",
      bool(sexton_id) and sexton_id.startswith("ch_") and not res2["created_sexton"]
      and bool(sexton_row) and "Sexton" in (sexton_row[0] or [])
      and all(isinstance(v, str) for v in sexton_row[1:]),
      f"sexton={sexton_id}, row={sexton_row}")

# --- G2: chapel_room recognizes both neutral 'sanctuary' and 'grounds_chapel' -
sanc_fort, sanc_struct, sanc_room = "loc_probe_sanc_fort", "loc_probe_sanc_chapel", "loc_probe_sanc_room"
god._insert_nodes_edges(conn, [
    {"id": sanc_fort, "name": "Probe Fort", "type": "Fortification", "x": 1.0, "y": 1.0, "elevation": 0.0, "local_x": 0.0, "local_y": 0.0, "width": 10.0, "height": 10.0, "z_level": 0, "polygon": "[]", "blob": {}},
    {"id": sanc_struct, "name": "Grounds Chapel", "type": "Structure", "x": 1.0, "y": 1.0, "elevation": 0.0, "local_x": 0.0, "local_y": 0.0, "width": 8.0, "height": 8.0, "z_level": 0, "polygon": "[]", "blob": {"charter_subcategory": "Chapel"}},
    {"id": sanc_room, "name": "Nave", "type": "Room", "x": 1.0, "y": 1.0, "elevation": 0.0, "local_x": 0.0, "local_y": 0.0, "width": 8.0, "height": 8.0, "z_level": 0, "polygon": "[]", "blob": {"room_role": "sanctuary"}},
], [{"type": "CONTAINS", "from": sanc_fort, "to": sanc_struct}, {"type": "CONTAINS", "from": sanc_struct, "to": sanc_room}])
check("G2 chapel_room recognizes neutral 'sanctuary' role",
      bodies.chapel_room(conn, sanc_fort) == sanc_room, f"got={bodies.chapel_room(conn, sanc_fort)}")

# --- G3: Find materialized Settlement + Church for town funeral, bier, procession, churchyard ---
town_church = one(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                        "WHERE s.type IN ['Settlement', 'Village'] AND b.type = 'Structure' AND r.type = 'Room' "
                        "AND (b.blob CONTAINS 'Church' OR b.blob CONTAINS 'Cathedral' OR b.blob CONTAINS 'Chapel') "
                        "RETURN s.id, b.id, r.id ORDER BY s.id, b.id, r.id LIMIT 1")
assert town_church, "world must have a materialized town church"
sett_id, church_id, church_room_id = town_church[0], town_church[1], town_church[2]
sett_res = graves.ensure_crypt_and_sexton(conn, church_id)
check("G3a town church gets deterministic Sexton via WORKS_AT",
      bool(sett_res["sexton_id"]) and graves.sexton_of(conn, church_id) == sett_res["sexton_id"], f"res={sett_res}")

prow = one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1")
assert prow, "world must have living Player"
pid = prow[0]

# Mint deterministic disposable souls (zero raw CREATE -> null_insert_probe compliant!)
today_ord = graves.pilgrimage_vows._today_ord(conn)
today_d = datetime.date.fromordinal(today_ord)
c_town_dead, c_noble_dead, c_stranger_dead = "ch_probe_g_town", "ch_probe_g_noble", "ch_probe_g_strang"
c_mourner, c_priest, c_no_fun = "ch_probe_g_mourn", "ch_probe_g_priest", "ch_probe_g_nofun"
for cid_i, nm, noble, roles_i in (
    (c_town_dead, "Aldwin Miller", False, ["Resident"]),
    (c_noble_dead, "Lady Isolde Vane", True, ["Lady", "Noble"]),
    (c_stranger_dead, "Secret Stranger", False, ["Resident"]),
    (c_mourner, "Mabel Grieving", False, ["Resident"]),
    (c_priest, "Father Wulfric", False, ["Resident", "Priest"]),
    (c_no_fun, "Plain Peasant", False, ["Resident"]),
):
    if not one(conn, "MATCH (c:Character {id: $id}) RETURN c.id", {"id": cid_i}):
        insert_placeholder_char(conn, cid_i, nm, datetime.date(1025, 4, 10), "Male", is_noble=noble, roles=roles_i)
wp.set_workplace(conn, c_priest, church_id, role="Priest")
# Give player KNOWS_NAME on c_noble_dead & c_town_dead, NOT on c_stranger_dead
for kn_c in (c_town_dead, c_noble_dead):
    conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (p)-[:KNOWS_NAME {via: 'met', learned_minute: 1}]->(c)", {"p": pid, "c": kn_c})
for dc, cause_i in ((c_town_dead, "illness"), (c_noble_dead, "old_age"), (c_stranger_dead, "poison"), (c_no_fun, "illness")):
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true, c.died_on = $d, c.death_cause = $cause",
                 {"c": dc, "d": today_d, "cause": cause_i})

# --- G4: stage_funeral_bier (idempotent) + bier hint in bodies_payload --------
t_death = today_ord * 1440 + 600
bier_rm1 = graves.stage_funeral_bier(conn, c_town_dead, church_id, t_death)
bier_rm2 = graves.stage_funeral_bier(conn, c_town_dead, church_id, t_death + 10)
bp = pp.bodies_payload(conn, bier_rm1, pid)
check("G4 stage_funeral_bier idempotent in church Nave/Sanctuary & bodies_payload adds on_bier hint",
      bool(bier_rm1) and bier_rm1 == bier_rm2
      and any(b["cid"] == c_town_dead and b["state"] == "bier" and b.get("on_bier") is True for b in bp),
      f"bier={bier_rm1}, bp={bp}")

# G4b regression: drama_engine.on_tick stages fallen body onto bier when funeral_beat enters window
c_fb_dead = "ch_probe_g_fbdead"
if not one(conn, "MATCH (c:Character {id: $id}) RETURN c.id", {"id": c_fb_dead}):
    insert_placeholder_char(conn, c_fb_dead, "Eadgar Hallman", datetime.date(1020, 3, 1), "Male", is_noble=False, roles=["Resident"])
conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true, c.died_on = $d, c.death_cause = 'illness'", {"c": c_fb_dead, "d": today_d})
fb_rm = one(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE s.type = 'Structure' AND r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1", {"f": fort_id})[0]
bodies.lay(conn, c_fb_dead, fb_rm, t_death)
fb_at = (today_ord + 1) * 1440 + 540
conn.execute("MATCH (e:EventNode {id: 'ev_probe_fb_bier'}) DETACH DELETE e")
conn.execute("CREATE (e:EventNode {id: 'ev_probe_fb_bier', description: 'Keep funeral', type: 'drama_beat', fort_id: $f, room_id: $r, room_name: 'Chapel', subject_id: $c, target_id: '', thread_id: '', template_key: 'funeral_beat', state: 'scheduled', juiciness: 2, is_public: true, abs_minute: $at, duration_min: 60, created_date: $d, rumor_t0: -1, detail: '{}'})",
             {"f": fort_id, "r": fb_rm, "c": c_fb_dead, "at": fb_at, "d": today_d})
old_clk = one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t", {"d": datetime.date.fromordinal(today_ord + 1), "t": 530})
de.on_tick(conn, fort_id)
fb_st = one(conn, "MATCH (c:Character {id: $c})-[r:LIES_IN]->(:LocationNode) RETURN r.state", {"c": c_fb_dead})
if old_clk:
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t", {"d": old_clk[0], "t": int(old_clk[1] or 480)})
conn.execute("MATCH (e:EventNode {id: 'ev_probe_fb_bier'}) DETACH DELETE e")
check("G4b drama_engine.on_tick stages funeral_beat body onto bier within 30m pre-window",
      bool(fb_st) and fb_st[0] == "bier", f"fb_st={fb_st}")

# --- G5: bury_overdue 4-day grace for planned FUNERAL_DAYS=3 town funeral -----
bodies.lay(conn, c_no_fun, church_room_id, t_death)
st_tr = tr.load(conn)
fun_day = today_ord + tr.FUNERAL_DAYS  # +3 days!
st_tr["rites"][f"rite:funeral:{c_town_dead}"] = {
    "id": f"rite:funeral:{c_town_dead}", "kind": "funeral", "town": sett_id, "town_name": "ProbeTown",
    "church": church_id, "church_name": "ProbeChurch", "faith": "rel_catholic", "day": fun_day, "hour": 10,
    "principals": [c_town_dead], "hosts": [c_mourner], "cast": [c_mourner], "writer": c_mourner,
    "letter_id": "", "letter_tries": 0, "state": "planned", "attended": False, "snubbed": False,
    "deed_id": "", "godfather": "", "godfather_declined": False, "child": "", "deceased": c_town_dead, "cause": "illness",
}
tr.save(conn, st_tr)
bodies.bury_overdue(conn, fun_day)  # day D+3 morning: 2.58d elapsed -> must NOT bury c_town_dead, MUST bury c_no_fun!
st_town_d3 = one(conn, "MATCH (c:Character {id: $c})-[r:LIES_IN]->(:LocationNode) RETURN r.state", {"c": c_town_dead})
st_nofun_d3 = one(conn, "MATCH (c:Character {id: $c})-[r:LIES_IN]->(:LocationNode) RETURN r.state", {"c": c_no_fun})
check("G5a bury_overdue extends grace to 4d for planned FUNERAL_DAYS=3 funeral (2d kept for no-funeral)",
      bool(st_town_d3) and st_town_d3[0] == "bier" and bool(st_nofun_d3) and st_nofun_d3[0] == "buried",
      f"town={st_town_d3}, nofun={st_nofun_d3}")

# --- G6: Funeral procession cast & street_crowd.funeral_procession_spots ------
t_pre, t_post, t_out = fun_day * 1440 + 9 * 60 + 45, fun_day * 1440 + 11 * 60 + 10, fun_day * 1440 + 14 * 60
pc_pre = graves.procession_cast(conn, sett_id, t_pre)
pc_post = graves.procession_cast(conn, sett_id, t_post)
pc_out = graves.procession_cast(conn, sett_id, t_out)
lay = god.load_cached_layout(sett_id) or {"seed": 1, "size": 400, "roads": [{"x1": 100.0, "z1": 100.0, "x2": 200.0, "z2": 100.0, "type": "street"}], "buildings": [{"structure_id": church_id, "x": 110.0, "z": 100.0, "w": 10.0, "l": 12.0, "angle": 0.0}]}
spots_pre = sc.funeral_procession_spots(conn, sett_id, lay, t_pre)
spots_post = sc.funeral_procession_spots(conn, sett_id, lay, t_post)
check("G6a procession_cast active 30m pre & post funeral with mourners+priest+sexton; empty outside",
      pc_pre.get("phase") == "pre" and pc_post.get("phase") == "post" and pc_out == {}
      and c_mourner in pc_pre.get("mourners", []) and pc_pre.get("priest") == c_priest and pc_pre.get("sexton") == sett_res["sexton_id"],
      f"pre={pc_pre}, post={pc_post}, out={pc_out}")
check("G6b street_crowd ACT_FUNERAL_PROCESSION in PROCESSION_ACTS, visible_activity safe & spots finite",
      sc.ACT_FUNERAL_PROCESSION in sc.PROCESSION_ACTS
      and pp.visible_activity(sc.ACT_FUNERAL_PROCESSION, False) == sc.ACT_FUNERAL_PROCESSION
      and len(spots_pre) >= 3 and len(spots_post) >= 3
      and all(math.isfinite(s["x"]) and math.isfinite(s["z"]) for s in spots_pre + spots_post),
      f"spots_pre={spots_pre}")
fun_dt = datetime.date.fromordinal(fun_day)
sf_pre = tr.schedule_for(conn, c_mourner, fun_dt, 9 * 60 + 35)
sf_in = tr.schedule_for(conn, c_mourner, fun_dt, 10 * 60 + 15)
sf_post = tr.schedule_for(conn, c_mourner, fun_dt, 11 * 60 + 20)
check("G6c town_rites.schedule_for emits ACT_FUNERAL_PROCESSION in outer pre/post windows & ACT_FUNERAL inside",
      bool(sf_pre) and sf_pre.get("activity") == sc.ACT_FUNERAL_PROCESSION and sf_pre.get("door_of") == church_id
      and bool(sf_post) and sf_post.get("activity") == sc.ACT_FUNERAL_PROCESSION and sf_post.get("door_of") == church_id
      and (not sf_in or sf_in.get("activity") == tr.ACT_FUNERAL),
      f"pre={sf_pre}, in={sf_in}, post={sf_post}")

# Now verify 4-day hard ceiling buries stuck funeral body on day D+5
bodies.bury_overdue(conn, today_ord + 5)
st_town_d5 = one(conn, "MATCH (c:Character {id: $c})-[r:LIES_IN]->(l:LocationNode) RETURN r.state, r.place, l.id", {"c": c_town_dead})
check("G5b bury_overdue buries commoner into churchyard:x,z on Settlement past 4-day ceiling",
      bool(st_town_d5) and st_town_d5[0] == "buried" and str(st_town_d5[1]).startswith("churchyard:") and st_town_d5[2] == sett_id,
      f"st_town_d5={st_town_d5}")

# --- G7: Noble crypt burial vs commoner churchyard + name-masked epitaphs -----
keep_rm = one(conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' AND r.id <> $cr RETURN r.id ORDER BY r.id LIMIT 1", {"s": keep_id, "cr": crypt_id})[0]
bodies.lay(conn, c_noble_dead, keep_rm, t_death)
bodies.bury(conn, c_noble_dead, t_death + 120)
noble_loc = one(conn, "MATCH (c:Character {id: $c})-[r:LIES_IN]->(l:LocationNode) RETURN r.state, r.place, l.id", {"c": c_noble_dead})
check("G7a noble buried into keep's z=-1 crypt room",
      bool(noble_loc) and noble_loc[0] == "buried" and noble_loc[1] == "crypt" and noble_loc[2] == crypt_id,
      f"noble_loc={noble_loc}")

bodies.lay(conn, c_stranger_dead, church_room_id, t_death)
bodies.bury(conn, c_stranger_dead, t_death + 120)
crypt_graves = pp.graves_payload(conn, crypt_id, pid)
yard_graves = pp.graves_payload(conn, sett_id, pid)
strang_rec = next((g for g in yard_graves if g["cid"] == c_stranger_dead), None)
town_rec = next((g for g in yard_graves if g["cid"] == c_town_dead), None)
noble_rec = next((g for g in crypt_graves if g["cid"] == c_noble_dead), None)
check("G7b graves_payload returns crypt & churchyard x/z, masks unknown names & hides secret murder",
      bool(noble_rec) and noble_rec["name"] == "Lady Isolde Vane" and noble_rec["place"] == "crypt"
      and bool(town_rec) and isinstance(town_rec.get("x"), float) and isinstance(town_rec.get("z"), float)
      and bool(strang_rec) and "Secret Stranger" not in strang_rec["name"] and "Secret Stranger" not in strang_rec["epitaph"]
      and "poison" not in strang_rec["cause"] and "poison" not in strang_rec["epitaph"],
      f"noble={noble_rec}, town={town_rec}, strang={strang_rec}")

# --- G8: pray_at_grave daily cap + guest/captive parity -----------------------
conn.execute("MATCH (c:Character {id: $p}) SET c.piety = 40, c.stress = 20", {"p": pid})
p1 = graves.pray_at_grave(conn, pid, c_noble_dead, now_min=t_death)
p2 = graves.pray_at_grave(conn, pid, c_noble_dead, now_min=t_death + 30)
p_other = graves.pray_at_grave(conn, pid, c_town_dead, now_min=t_death + 45)
p_next = graves.pray_at_grave(conn, pid, c_noble_dead, now_min=t_death + 1440)
check("G8a pray_at_grave +1 piety / -4 stress, capped 1/day/grave, resets next day, guest-safe",
      p1["ok"] and p1["piety_delta"] == 1 and p1["stress_delta"] == -4 and not p1["already"]
      and p2["ok"] and p2["already"] and p2["piety_delta"] == 0 and p2["stress_delta"] == 0
      and p_other["ok"] and not p_other["already"] and p_other["piety_delta"] == 1
      and p_next["ok"] and not p_next["already"] and p_next["piety_delta"] == 1,
      f"p1={p1}, p2={p2}, other={p_other}, next={p_next}")

any_title = one(conn, "MATCH (t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1")[0]
conn.execute("MATCH (p:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (p)-[:PRISONER_OF]->(t)", {"p": pid, "t": any_title})
p_cap = graves.pray_at_grave(conn, pid, c_stranger_dead, now_min=t_death + 2880)
conn.execute("MATCH (p:Character {id: $p})-[r:PRISONER_OF]->(:TitleNode) DELETE r", {"p": pid})
check("G8b pray_at_grave refuses captive player (captive parity)",
      (not p_cap["ok"]) and p_cap["piety_delta"] == 0 and p_cap["stress_delta"] == 0, f"p_cap={p_cap}")

# --- G9: Close DB (checkpoint WAL) and run damage_scan.scan_world -------------
conn.close(); db.close()
verdict = damage_scan.scan_world(db_path)
check("G9 damage_scan.scan_world clean after additive crypt, sextons & burials",
      verdict.get("kind") == "clean" and not verdict.get("columns"), f"verdict={verdict}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
