"""
Heraldry 3D & Livery probe — Epic 2.5 Wave 2a Slice A2.

  H1  castle_style.banner["arms"] (read-only, deterministic, fallback realm_colour intact,
      omitted cleanly when no arms exist, zero minting on GET/read paths — D3 law)
  H2  world_api 3D arms payloads: world_settlement (`town_arms`, `keep_arms`),
      world_building (`keep_arms`, `town_arms`), _siege_camp_overlay (`attacker_arms`
      with `banner_color` fallback intact)
  H3  TINCTURE_DYES & outfit_values pure livery dyeing: all 8 tinctures map to valid
      OC.DYES across every station sumptuary cap; all 4 heraldic/livery garments
      (`livery_tabard`, `jupon`, `surcoat_sideless`, `tabard`) take house/employer
      dye/dye2/trim/pattern on their own RNG stream; zero shift on unrelated souls,
      non-heraldic garments, or plain riding sets; clean describe_outfit text
  H4  outfit_store deterministic house/employer arms lookup (no correlated EXISTS) for
      nobles, council_of officers, serves_cid servants, and fort-resident retainers;
      unattached commoners unaffected; apply_livery flows strictly through wear() so
      Character.outfit, Character.clothing, portraits, and body.palette stay in sync
  H5  player_api OI-2599 house phrasing (`- House: Fenwick.`, never `- House: of Fenwick.`)
      and compact <= 120-char plain-words Arms:/Livery: clause on noble/retainer soul
      sheets (zero quoted examples, omitted for unattached commoners)

Runs on a COPY of the world (the runner supplies SOVEREIGN_WORLD_DIR):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe heraldry_3d_probe
"""
import datetime
import inspect
import json
import os
import random
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - the live world must "
          "never be opened by a probe.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main          # noqa: E402
import player_api    # noqa: E402
import world_api     # noqa: E402
from db import castle_style as cs         # noqa: E402
from db import heraldry as H              # noqa: E402
from db import heraldry_store as HS       # noqa: E402
from db import outfit_catalogue as OC     # noqa: E402
from db import outfit_store as OS         # noqa: E402
from db import outfit_values as OV        # noqa: E402
from db import war_engine as WE           # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

conn = main.conn
world_api._conn = conn
PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def armed_counts():
    h = rows("MATCH (h:House) WHERE coalesce(h.arms, '') <> '' RETURN count(*)")[0][0]
    t = rows("MATCH (t:TitleNode) WHERE coalesce(t.arms, '') <> '' RETURN count(*)")[0][0]
    return int(h), int(t)


HS.ensure_world_arms(conn)
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
DOB = datetime.date(today.year - 28, today.month, min(today.day, 28))

# ======================================================================== H1
forts = [r[0] for r in rows(
    "MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id")]
fort = next((f for f in forts if cs.site_facts(conn, f).get("county")), forts[0])
c0 = armed_counts()
st1 = cs.castle_style(conn, fort, None)
st2 = cs.castle_style(conn, fort, None)
bn = st1.get("banner") or {}
check("H1a castle_style.banner carries valid ArmsSpec alongside realm_colour fallback",
      isinstance(bn.get("arms"), dict) and H.is_valid(bn["arms"])[0]
      and bn.get("source") == "realm_map_colour"
      and isinstance(bn.get("field"), list) and len(bn["field"]) == 3
      and isinstance(bn.get("charge"), list) and len(bn["charge"]) == 3,
      str(bn)[:160])
check("H1b castle_style with arms is deterministic across calls",
      json.dumps(st1, sort_keys=True) == json.dumps(st2, sort_keys=True))
pure_st = cs.resolve_style("loc_pure_fort", {
    "county": "c_pure", "duchy": "d_pure", "kingdom": "k_pure",
    "elevation": 0.4, "sea_px": None, "mountain": False, "river": False, "border": False,
}, 2, False)
check("H1c resolve_style without arms keeps realm_colour banner and omits arms cleanly",
      isinstance(pure_st.get("banner"), dict) and "arms" not in pure_st["banner"]
      and pure_st["banner"]["source"] == "realm_map_colour")
check("H1d castle_style read-only: minted zero House/Title arms", armed_counts() == c0)

# ======================================================================== H2
# Prefer a town & fort that already hold materialized Structures so H2b/H2d always run.
_town_s = rows(
    "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode)"
    "-[:CONTAINS]->(b:LocationNode {type: 'Structure'}) "
    "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, c.id, b.id ORDER BY b.id LIMIT 1")
if _town_s:
    town_id, town_county, town_bid = _town_s[0]
else:
    town_row = rows(
        "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, c.id ORDER BY s.id LIMIT 1")
    town_id, town_county = (town_row[0][0], town_row[0][1]) if town_row else (None, None)
    town_bid = None
check("H2 world has a settlement with a county", bool(town_id))
if town_id:
    ws_town = world_api.world_settlement(town_id)
    ta = ws_town.get("town_arms")
    expected_ta = cs.arms_for_county(conn, town_county, prefer_holder=False)
    check("H2a world_settlement(town) carries valid town_arms matching county arms",
          isinstance(ta, dict) and H.is_valid(ta)[0] and ta == expected_ta, str(ta)[:120])
    if not town_bid and ws_town.get("structures"):
        town_bid = ws_town["structures"][0]["id"]
    if not town_bid:
        ws_town_full = world_api.world_settlement(town_id, full=True)
        if ws_town_full.get("structures"):
            town_bid = ws_town_full["structures"][0]["id"]
    check("H2b-pre town has a structure to inspect", bool(town_bid))
    if town_bid:
        wb_town = world_api.world_building(town_bid)
        check("H2b world_building(town structure) carries valid town_arms",
              isinstance(wb_town.get("town_arms"), dict) and H.is_valid(wb_town["town_arms"])[0]
              and wb_town["town_arms"] == expected_ta, str(wb_town.get("town_arms"))[:120])

_keep_s = rows(
    "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(f:LocationNode {type: 'Fortification'})"
    "-[:CONTAINS]->(b:LocationNode {type: 'Structure'}) "
    "RETURN f.id, b.id, b.name ORDER BY f.id, b.id")
_keep_pick = next((r for r in _keep_s if "Keep" in (r[2] or "")), _keep_s[0] if _keep_s else None)
if _keep_pick:
    fort = _keep_pick[0]
    keep_sid = _keep_pick[1]
    bn = (cs.castle_style(conn, fort, None).get("banner") or {})
else:
    keep_sid = None

ws_fort = world_api.world_settlement(fort)
ka_ws = ws_fort.get("keep_arms")
check("H2c world_settlement(fort) carries valid keep_arms matching castle_style",
      isinstance(ka_ws, dict) and H.is_valid(ka_ws)[0] and ka_ws == bn["arms"],
      str(ka_ws)[:120])
check("H2d-pre fort has a keep structure to inspect", bool(keep_sid))
if keep_sid:
    wb_keep = world_api.world_building(keep_sid)
    check("H2d world_building(keep) carries valid keep_arms matching castle_style",
          isinstance(wb_keep.get("keep_arms"), dict) and H.is_valid(wb_keep["keep_arms"])[0]
          and wb_keep["keep_arms"] == bn["arms"], str(wb_keep.get("keep_arms"))[:120])

# Siege camp overlay attacker_arms (synthesize a raging siege WarNode on the copy)
WE.ensure_schema(conn)
atk_trow = rows(
    "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
    "WHERE coalesce(c.is_dead, false) = false AND coalesce(t.arms, '') <> '' "
    "RETURN t.id, c.id ORDER BY t.id, c.id LIMIT 1")
def_trow = rows(
    "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(c:LocationNode)-[:CONTAINS]->(f:LocationNode {id: $fid}) "
    "RETURN t.id ORDER BY t.id LIMIT 1", {"fid": fort})
war_id = "war_probe_h3d"
if atk_trow and def_trow:
    atk_tid = atk_trow[0][0]
    def_tid = def_trow[0][0]
    det = json.dumps({
        "atk_name": "Count Probe",
        "siege": {"invest_day": today.toordinal() - 5, "target_loc": fort,
                  "fort_loc": fort, "garrison": 40, "stage": "castle"},
    })
    conn.execute(
        "CREATE (w:WarNode {id: $id, cb: 'conquest', attacker_title: $at, defender_title: $dt, "
        "goal_title: $dt, claimant_cid: '', started_day: $d, ended_day: 0, status: 'raging', "
        "outcome: '', score: 0, tier: 'A', holy: false, detail: $det, private: false})",
        {"id": war_id, "at": atk_tid, "dt": def_tid, "d": today.toordinal() - 10, "det": det},
    )
    try:
        sc = world_api._siege_camp_overlay(conn, fort, ws_fort)
        exp_atk = cs.arms_for_title(conn, atk_tid, prefer_holder=True)
        check("H2e _siege_camp_overlay attaches valid attacker_arms and keeps banner_color",
              isinstance(sc, dict) and isinstance(sc.get("attacker_arms"), dict)
              and H.is_valid(sc["attacker_arms"])[0]
              and sc["attacker_arms"] == exp_atk
              and isinstance(sc.get("banner_color"), str) and sc["banner_color"].startswith("#"),
              str(sc and {k: sc.get(k) for k in ("banner_color", "attacker_arms")})[:160])
    finally:
        conn.execute("MATCH (w:WarNode {id: $id}) DETACH DELETE w", {"id": war_id})

check("H2f world_api endpoints are strictly D3 read-only (zero arms minted)", armed_counts() == c0)

# ======================================================================== H3
all_t_mapped = set(H.TINCTURES) <= set(OV.TINCTURE_DYES)
all_dyes_valid = all(d in OC.DYES for ds in OV.TINCTURE_DYES.values() for d in ds)
all_caps_covered = all(
    OV.tincture_dye(t, cap) is not None
    for t in H.TINCTURES for cap in (1, 2, 3, 4)
)
check("H3a TINCTURE_DYES covers all 8 tinctures with valid OC.DYES at every sumptuary cap 1..4",
      all_t_mapped and all_dyes_valid and all_caps_covered)

sample_arms = {"v": 1, "field": {"div": "plain", "t": ["gules"]},
               "ordinary": None, "charge": {"kind": "lion_rampant", "t": "or", "n": 1, "arr": "centre"},
               "diff": None}
purp_arms = {"v": 1, "field": {"div": "per_pale", "t": ["purpure", "argent"]},
             "ordinary": None, "charge": None, "diff": None}

cases = [
    ("livery_tabard", "wool", {"servant"}, "mi-parti", "madder red", "weld yellow"),
    ("livery_tabard", "fine wool", {"officer"}, "heraldic", "brazilwood red", "weld yellow"),
    ("jupon", "fine wool", {"martial"}, "heraldic", "kermes scarlet", "saffron"),
    ("jupon", "silk", {"noble"}, "heraldic", "kermes scarlet", "saffron"),
    ("surcoat_sideless", "velvet", {"noble"}, "heraldic", "kermes scarlet", "saffron"),
    ("tabard", "fine wool", {"noble"}, "heraldic", "kermes scarlet", "saffron"),
    ("tabard", "wool", {"commoner"}, "plain", "madder red", None),
]
bad_cases = []
for gid, fab, sts, exp_pat, exp_d1, exp_d2 in cases:
    inst = {"g": gid, "slot": "over", "fabric": fab, "pattern": "plain", "dye": "sheep grey"}
    dyed = OV.dye_heraldic_garment(inst, sample_arms, sts, rng=random.Random(1))
    caps = OV.garment_caps(gid, sts)
    tiers = OV.instance_tiers(dyed)
    law_breach = any(tiers[ax] > caps[ax] for ax in ("fabric", "dye", "trim", "pattern"))
    if (dyed.get("pattern") != exp_pat or dyed.get("dye") != exp_d1
            or dyed.get("dye2") != exp_d2 or law_breach):
        bad_cases.append((gid, sts, dyed, caps, tiers))
check("H3b all 4 heraldic garments dye in house tinctures and obey sumptuary caps",
      not bad_cases, str(bad_cases[:2]))

# Royal purple vs servant purple fallback
srv_p = OV.dye_heraldic_garment(
    {"g": "livery_tabard", "slot": "over", "fabric": "wool", "pattern": "mi-parti", "dye": "sheep grey"},
    purp_arms, {"servant"}, rng=random.Random(2))
roy_p = OV.dye_heraldic_garment(
    {"g": "surcoat_sideless", "slot": "over", "fabric": "velvet", "pattern": "plain", "dye": "azure"},
    purp_arms, {"royal"}, rng=random.Random(2))
check("H3c purpure scales sumptuary-safely (servant <= tier 1, royal gets royal purple)",
      OV.instance_tiers(srv_p)["dye"] <= 1 and srv_p.get("dye2") == "chalk white"
      and roy_p.get("dye") == "royal purple" and roy_p.get("pattern") == "heraldic",
      f"srv={srv_p} roy={roy_p}")

# Non-heraldic garments & unrelated commoners: ZERO shift
cote = {"g": "cote", "slot": "body", "fabric": "wool", "pattern": "plain", "dye": "woad blue"}
check("H3d non-heraldic garment passes through dye_heraldic_garment untouched",
      OV.dye_heraldic_garment(cote, sample_arms, {"noble"}, rng=random.Random(1)) == cote)

shift_err = []
for i in range(60):
    common = {"id": f"probe_comm_{i}", "gender": "Male" if i % 2 == 0 else "Female",
              "age": 25 + (i % 30), "roles": ["Resident", "Farmer"], "is_noble": False,
              "religion_id": "rel_catholic"}
    w_no = OV.roll_worn(common)
    # Same soul without arms is 100% deterministic
    if w_no != OV.roll_worn(dict(common)):
        shift_err.append((i, "non-det"))
    # Adding arms to a noble soul must NEVER move any non-heraldic slot
    nob = {"id": f"probe_nob_{i}", "gender": "Male" if i % 2 == 0 else "Female",
           "age": 30, "roles": ["Resident", "Courtier"], "is_noble": True,
           "religion_id": "rel_catholic"}
    wn0 = OV.roll_worn(nob)
    wn1 = OV.roll_worn(dict(nob, arms=sample_arms))
    for sl in set(wn0) | set(wn1):
        if sl not in wn0 or sl not in wn1:
            shift_err.append((i, "slot-diff", sl))
        elif wn0[sl].get("g") not in OV.HERALDIC_GARMENTS and wn0[sl] != wn1[sl]:
            shift_err.append((i, "non-heraldic-shift", sl))
check("H3e own RNG stream: zero shift on unrelated commoners and non-heraldic slots",
      not shift_err, str(shift_err[:3]))

plain_set = OV.roll_plain_set({"id": "probe_plain_lord", "gender": "Male", "age": 35,
                               "is_noble": True, "arms": sample_arms})
check("H3f roll_plain_set never puts house livery on a plain riding set",
      all(inst.get("pattern") != "heraldic" for inst in plain_set.values()))

jup_desc = OV.describe_outfit({"over": OV.dye_heraldic_garment(
    {"g": "jupon", "slot": "over", "fabric": "fine wool", "pattern": "plain", "dye": "azure"},
    sample_arms, {"noble"}, rng=random.Random(3))})
check("H3g heraldic garment description names both colours cleanly with no doubled 'heraldic'",
      "kermes scarlet" in jup_desc.lower() and "saffron" in jup_desc.lower()
      and jup_desc.lower().count("heraldic") == 1 and len(jup_desc) <= OV.DESCRIBE_MAX,
      jup_desc)

# ======================================================================== H4
p_ctx = OS.livery_context_of(conn, pid)
check("H4a player noble resolves own house arms (kind='house')",
      isinstance(p_ctx, dict) and p_ctx.get("kind") == "house"
      and H.is_valid(p_ctx.get("arms"))[0], str(p_ctx))

# Mint test souls on copy: council officer, serves_cid page, fort guard, unattached farmer
off_id = "ch_h3d_officer"
srv_id = "ch_h3d_servant"
grd_id = "ch_h3d_guard"
frm_id = "ch_h3d_farmer"
insert_placeholder_char(conn, off_id, "Wat Steward", DOB, "Male",
                        is_noble=False, roles=["Resident", "Steward"], religion_id="rel_catholic")
conn.execute("MATCH (c:Character {id: $id}) SET c.council_of = $p", {"id": off_id, "p": pid})

insert_placeholder_char(conn, srv_id, "Giles Page", DOB, "Male",
                        is_noble=False, roles=["Resident", "Page"], religion_id="rel_catholic")
conn.execute("MATCH (c:Character {id: $id}) SET c.serves_cid = $p", {"id": srv_id, "p": pid})

insert_placeholder_char(conn, grd_id, "Hugh Watch", DOB, "Male",
                        is_noble=False, roles=["Household", "Guard"], religion_id="rel_catholic")
conn.execute("MATCH (c:Character {id: $id}) SET c.home_id = $f", {"id": grd_id, "f": fort})

insert_placeholder_char(conn, frm_id, "Tom Plough", DOB, "Male",
                        is_noble=False, roles=["Resident", "Farmer"], religion_id="rel_catholic")

ctxs = OS.livery_contexts_of(conn, [pid, off_id, srv_id, grd_id, frm_id])
check("H4b council_of officer gets employer livery arms",
      ctxs.get(off_id, {}).get("kind") == "livery" and ctxs[off_id]["arms"] == p_ctx["arms"],
      str(ctxs.get(off_id)))
check("H4c serves_cid servant gets employer livery arms",
      ctxs.get(srv_id, {}).get("kind") == "livery" and ctxs[srv_id]["arms"] == p_ctx["arms"],
      str(ctxs.get(srv_id)))
check("H4d fort-resident guard gets fort lord's livery arms",
      ctxs.get(grd_id, {}).get("kind") == "livery" and ctxs[grd_id]["arms"] == bn["arms"],
      str(ctxs.get(grd_id)))
check("H4e unattached commoner farmer gets NO arms and NO outfit shift",
      frm_id not in ctxs and "arms" not in (OS.soul_of(conn, frm_id) or {}))

# End-to-end wear() sync: text == canvas == body.palette
base_rec = OS.load_outfit(conn, off_id) or {}
worn_off = dict(base_rec.get("worn") or {})
worn_off["over"] = {"g": "livery_tabard", "slot": "over", "fabric": "fine wool",
                    "pattern": "mi-parti", "dye": "sheep grey", "item_id": f"gar_{off_id}_adult_over_0"}
OS.wear(conn, off_id, worn_off, station="officer", tag="adult", band="adult")
after_rec = OS.apply_livery(conn, off_id)
cl_row = rows("MATCH (c:Character {id: $id}) RETURN coalesce(c.clothing, '')", {"id": off_id})[0][0]
over_inst = (after_rec or {}).get("worn", {}).get("over") or {}
t1, t2 = OV.arms_tinctures(p_ctx["arms"])
exp_d1 = OV.tincture_dye(t1, OC.SUMPTUARY["officer"]["dye"])
exp_d2 = OV.tincture_dye(t2, OC.SUMPTUARY["officer"]["dye"], exclude=(exp_d1,)) if t2 else None
check("H4f apply_livery flows through wear(): outfit, derived clothing & portrait text agree",
      over_inst.get("pattern") == "heraldic"
      and over_inst.get("dye") == exp_d1
      and over_inst.get("dye2") == exp_d2
      and cl_row == OV.describe_outfit(after_rec["worn"])
      and OS.outfit_sentence({"id": off_id, "outfit": after_rec}) == cl_row,
      f"over={over_inst} cl={cl_row[:100]}")

# Check body_bake._palette_of sees the livery dyes
from db import body_bake  # noqa: E402
_key, _pal = body_bake.key_and_palette({
    "cid": off_id, "name": "Wat Steward", "gender": "Male", "age": 28,
    "roles": ["Resident", "Steward"], "is_noble": False, "station": "officer",
    "religion_id": "rel_catholic", "outfit": after_rec, "physique": {},
})
over_pal = next((v for v in (_pal or {}).values()
                 if v.get("hex") == OC.DYES[exp_d1]["hex"]
                 and (not exp_d2 or v.get("dye2_hex") == OC.DYES[exp_d2]["hex"])), None)
check("H4g body_bake palette reflects dyed livery hex and dye2_hex", over_pal is not None, str(_pal))

# Kuzu Law #1 static audit on our new helpers
for mod_name, fn in (("castle_style", cs.arms_for_title), ("castle_style", cs._resolve_county_arms),
                     ("outfit_store", OS.livery_contexts_of), ("outfit_store", OS._fort_of_anchors)):
    src = inspect.getsource(fn)
    check(f"H4h Kuzu Law #1: {mod_name}.{fn.__name__} uses no EXISTS{{}}",
          "EXISTS{" not in src.upper() and "EXISTS {" not in src.upper())

# ======================================================================== H5
label_cases = [
    ("of Fenwick", "Fenwick"),
    ("Of Wessex", "Wessex"),
    ("House of York", "York"),
    ("the house of Lancaster", "Lancaster"),
    ("House Ravenscar", "Ravenscar"),
    ("de Valerius", "de Valerius"),
    ("Ravenscar", "Ravenscar"),
    ("Thatcher of Fenwick", "Thatcher of Fenwick"),
    ("", ""),
]
bad_lbl = [(raw, exp, player_api._house_label(raw)) for raw, exp in label_cases
           if player_api._house_label(raw) != exp]
check("H5a OI-2599 _house_label strips leading 'of '/'House ' cleanly", not bad_lbl, str(bad_lbl))

fake_f = {
    "world_name": "Testland", "year": 1066,
    "player": {"id": pid, "name": "Count Baldwin of Fenwick", "station": "Count",
               "age": 30, "gender": "Male", "dynasty": "of Fenwick", "traits": [],
               "looks": [], "likes": [], "dislikes": [], "faith": None, "goals": []},
    "realm": {"county": "Fenwick", "duchy": None, "kingdom": None, "liege": None, "neighbours": []},
    "land": {}, "house": [], "council": [], "court": [], "sitting": None,
}
blk = player_api._intro_fact_block(fake_f)
blk_arms_lines = [ln for ln in blk.splitlines() if ln.startswith(("- Arms:", "- Livery:"))]
check("H5b _intro_fact_block fixes '- House: Fenwick.' (never '- House: of Fenwick.')",
      "- House: Fenwick." in blk and "- House: of Fenwick." not in blk, blk[:220])
check("H5c _intro_fact_block emits 1 compact plain-words Arms line <= 120 chars, zero quotes",
      len(blk_arms_lines) == 1 and len(blk_arms_lines[0]) <= 120
      and '"' not in blk_arms_lines[0] and blk_arms_lines[0].startswith("- Arms: "),
      str(blk_arms_lines))

# Self spotlight with "of Fenwick" dynasty
old_dyn = rows("MATCH (c:Character {id: $id}) RETURN coalesce(c.dynasty, '')", {"id": pid})[0][0]
try:
    conn.execute("MATCH (c:Character {id: $id}) SET c.dynasty = 'of Fenwick'", {"id": pid})
    # Ensure 'of Fenwick' has arms only if needed — wait: player_api._arms_prompt_line reads House.arms
    # for current dynasty; test phrasing on 'of Fenwick' AND arms line on real dynasty below!
    self_fen = player_api._spotlight_self_facts(pid) or ""
    check("H5d _spotlight_self_facts fixes 'Your house: Fenwick.' (never 'Your house: of Fenwick.')",
          "Your house: Fenwick." in self_fen and "Your house: of Fenwick." not in self_fen,
          self_fen[:200])
finally:
    conn.execute("MATCH (c:Character {id: $id}) SET c.dynasty = $d", {"id": pid, "d": old_dyn})

self_real = player_api._spotlight_self_facts(pid) or ""
self_arms = [ln for ln in self_real.splitlines() if ln.startswith(("Arms:", "Livery:"))]
check("H5e _spotlight_self_facts emits 1 compact Arms line <= 120 chars for armed player",
      len(self_arms) == 1 and len(self_arms[0]) <= 120 and '"' not in self_arms[0], str(self_arms))

off_facts = player_api._spotlight_llm_facts(off_id, pid, "council") or ""
off_arms = [ln for ln in off_facts.splitlines() if ln.startswith(("Arms:", "Livery:"))]
check("H5f _spotlight_llm_facts emits 1 compact Livery line <= 120 chars for retainer",
      len(off_arms) == 1 and off_arms[0].startswith("Livery: ")
      and len(off_arms[0]) <= 120 and '"' not in off_arms[0], str(off_arms))

frm_facts = player_api._spotlight_llm_facts(frm_id, pid, "bond") or ""
frm_arms = [ln for ln in frm_facts.splitlines() if ln.startswith(("Arms:", "Livery:"))]
check("H5g _spotlight_llm_facts emits NO Arms/Livery line for unattached commoner",
      not frm_arms, str(frm_arms))

# Worst-case length bound across 200 rolled coats + long house name
orig_lctx = OS.livery_context_of
too_long = []
try:
    for i in range(200):
        sp = H.roll_arms(f"len-stress-{i}")
        for kind, house in (("house", "of Longmeadow-under-Wychwood"),
                            ("livery", "of Longmeadow-under-Wychwood")):
            OS.livery_context_of = lambda _c, _id, _sp=sp, _k=kind, _h=house: {
                "arms": _sp, "kind": _k, "house": _h}
            ln = player_api._arms_prompt_line("dummy", conn=conn)
            if not ln or len(f"- {ln}") > 120 or '"' in ln or not ln.endswith("."):
                too_long.append((i, kind, len(ln), ln))
finally:
    OS.livery_context_of = orig_lctx
check("H5h 400 worst-case Arms:/Livery: lines all <= 120 chars (with '- '), clean, zero quotes",
      not too_long, str(too_long[:2]))

check("H5i final D3 check: entire probe minted ZERO arms on read paths", armed_counts() == c0)

# ======================================================================== H6
# Existing-save House Livery boot doctor (world_doctors.doctor_house_livery)
from db import world_doctors as wd  # noqa: E402

rt_names = [d.name for d in wd.REGISTRY if d.phase == wd.RUNTIME]
hl_src = inspect.getsource(wd.doctor_house_livery)
hl_body = hl_src.split('"""', 2)[-1]
check("H6a house-livery doctor registered in RUNTIME after arms, Law #1/#13 clean, latched on boot",
      "house-livery" in rt_names and rt_names.index("arms") < rt_names.index("house-livery")
      and "EXISTS{" not in hl_body.upper() and "EXISTS {" not in hl_body.upper()
      and "Structure" not in hl_body and wd._house_livery_done(conn),
      str((rt_names, wd._house_livery_done(conn))))

# Prepare test souls with pre-livery plain heraldic garments + non-heraldic clothes
nob_l_id = "ch_h3d_nob_livery"
dead_n_id = "ch_h3d_dead_nob"
insert_placeholder_char(conn, nob_l_id, "Sir Leofric Old", DOB, "Male",
                        is_noble=True, roles=["Resident", "Noble", "Household Knight"], religion_id="rel_catholic")
conn.execute("MATCH (c:Character {id: $id}) SET c.home_id = $f", {"id": nob_l_id, "f": fort})
insert_placeholder_char(conn, dead_n_id, "Sir Dead Old", DOB, "Male",
                        is_noble=True, roles=["Resident", "Noble"], religion_id="rel_catholic")
conn.execute("MATCH (c:Character {id: $id}) SET c.home_id = $f, c.is_dead = true", {"id": dead_n_id, "f": fort})

plain_body = {"g": "cote", "slot": "body", "fabric": "wool", "pattern": "plain", "dye": "woad blue"}
OS.wear(conn, nob_l_id, {"body": dict(plain_body), "over": {"g": "jupon", "slot": "over", "fabric": "fine wool", "pattern": "plain", "dye": "sheep grey"}}, station="noble", tag="adult", band="adult")
OS.wear(conn, off_id, {"body": dict(plain_body), "over": {"g": "livery_tabard", "slot": "over", "fabric": "fine wool", "pattern": "mi-parti", "dye": "sheep grey"}}, station="officer", tag="adult", band="adult")
OS.wear(conn, grd_id, {"body": dict(plain_body), "over": {"g": "tabard", "slot": "over", "fabric": "fine wool", "pattern": "plain", "dye": "sheep grey"}}, station="martial", tag="adult", band="adult")
OS.wear(conn, frm_id, {"body": dict(plain_body), "over": {"g": "tabard", "slot": "over", "fabric": "wool", "pattern": "plain", "dye": "sheep grey"}}, station="commoner", tag="adult", band="adult")
OS.wear(conn, dead_n_id, {"body": dict(plain_body), "over": {"g": "jupon", "slot": "over", "fabric": "fine wool", "pattern": "plain", "dye": "sheep grey"}}, station="noble", tag="adult", band="adult")

frm_before = OS.load_outfit(conn, frm_id)["worn"]
dead_before = OS.load_outfit(conn, dead_n_id)["worn"]
struct_blobs_before = rows("MATCH (s:LocationNode {type: 'Structure'}) RETURN s.id, coalesce(s.blob, '') ORDER BY s.id")

# While latched, doctor_house_livery is an immediate no-op (never re-runs on every boot)
n_latched = wd.doctor_house_livery(conn)
check("H6b latched doctor_house_livery skips cleanly on warm boots (0 updated)",
      n_latched == 0 and OS.load_outfit(conn, nob_l_id)["worn"]["over"]["pattern"] == "plain",
      str((n_latched, OS.load_outfit(conn, nob_l_id)["worn"]["over"])))

# Clear latch to simulate first boot of an existing save, then run doctor once
_om = OS._load(conn)
_om.pop(wd._HOUSE_LIVERY_KEY, None)
OS._save(conn, _om)
n_run1 = wd.doctor_house_livery(conn)
nob_after = OS.load_outfit(conn, nob_l_id)
off_after = OS.load_outfit(conn, off_id)
grd_after = OS.load_outfit(conn, grd_id)
frm_after = OS.load_outfit(conn, frm_id)["worn"]
dead_after = OS.load_outfit(conn, dead_n_id)["worn"]
nob_cl = rows("MATCH (c:Character {id: $id}) RETURN coalesce(c.clothing, '')", {"id": nob_l_id})[0][0]
struct_blobs_after = rows("MATCH (s:LocationNode {type: 'Structure'}) RETURN s.id, coalesce(s.blob, '') ORDER BY s.id")
check("H6c unlatched doctor_house_livery dyes living noble/officer/guard heraldic garments via wear(), leaves non-heraldic/commoners/dead/Structure.blob untouched & latches",
      n_run1 >= 3 and wd._house_livery_done(conn)
      and nob_after["worn"]["over"].get("pattern") == "heraldic" and nob_after["worn"]["body"] == plain_body
      and nob_cl == OV.describe_outfit(nob_after["worn"])
      and off_after["worn"]["over"].get("pattern") == "heraldic" and off_after["worn"]["body"] == plain_body
      and grd_after["worn"]["over"].get("pattern") == "heraldic" and grd_after["worn"]["body"] == plain_body
      and frm_after == frm_before and dead_after == dead_before
      and struct_blobs_after == struct_blobs_before,
      str((n_run1, nob_after["worn"]["over"], off_after["worn"]["over"], grd_after["worn"]["over"])))

n_run2 = wd.doctor_house_livery(conn)
n_force = wd.doctor_house_livery(conn, force=True)
check("H6d doctor_house_livery is idempotent (0 on repeat and 0 on forced re-run) and mints zero arms",
      n_run2 == 0 and n_force == 0 and armed_counts() == c0, str((n_run2, n_force)))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
