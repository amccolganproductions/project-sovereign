"""
arms_probe.py — Offline probe for Phase B3 (Arms: weapons and armour as worn
garments, smith goods as wardrobe garments, knights armed at dubbing, and
corpse looting).

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe arms_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main                                 # noqa: E402
import inventory_api                        # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import arms                         # noqa: E402
from db import dressing                     # noqa: E402
from db import knights_make as km           # noqa: E402
from db import outfit_catalogue as OC       # noqa: E402
from db import outfit_store                 # noqa: E402
from db import trade_catalog as tc          # noqa: E402
from db import trade_engine as te           # noqa: E402
from db import wardrobe                     # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(q, p=None):
    r = rows(q, p)
    return r[0] if r else None


conn = main.conn
probe_fixtures.step_to_ordinary_day(conn, "arms")   # shops shut on a holy day (New Year)
inventory_api.configure(conn)

# ---------------------------------------------------------------------------
# 1. Catalogue mappings: blades, protection, GOOD_TO_GARMENT, SHOP_STOCK
# ---------------------------------------------------------------------------
blade_keys = sorted(k for k, v in OC.CATALOGUE.items() if v.get("slot") == "blade")
check("A1 every slot=='blade' catalogue key is in CATALOGUE_TO_WEAPON and maps to WEAPONS",
      bool(blade_keys)
      and all(k in arms.CATALOGUE_TO_WEAPON for k in blade_keys)
      and all(arms.CATALOGUE_TO_WEAPON[k] in arms.WEAPONS for k in blade_keys),
      f"blades={blade_keys} mapped={arms.CATALOGUE_TO_WEAPON}")

armour_keys = sorted(
    k for k, v in OC.CATALOGUE.items()
    if v.get("slot") in ("armour", "limb_armour")
)
check("A2 every armour / limb_armour key is in PROTECTION and every PROTECTION key exists in CATALOGUE",
      all(k in arms.PROTECTION for k in armour_keys)
      and all(k in OC.CATALOGUE for k in arms.PROTECTION),
      f"missing={[k for k in armour_keys if k not in arms.PROTECTION]}")

check("A3 every GOOD_TO_GARMENT key is in trade_catalog.GOODS and maps to an existing CATALOGUE key",
      all(gk in tc.GOODS and gid in OC.CATALOGUE
          for gk, gid in arms.GOOD_TO_GARMENT.items()),
      str(arms.GOOD_TO_GARMENT))

blk_keys = {k for k, _q in tc.SHOP_STOCK.get("Blacksmith", ())}
smi_keys = {k for k, _q in tc.SHOP_STOCK.get("Smithy", ())}
check("A4 SHOP_STOCK Blacksmith and Smithy stock shield, mail_shirt, helm",
      {"shield", "mail_shirt", "helm"} <= blk_keys
      and {"shield", "mail_shirt", "helm"} <= smi_keys,
      f"Blacksmith={sorted(blk_keys)} Smithy={sorted(smi_keys)}")

# ---------------------------------------------------------------------------
# 2. weapon_of, protection_of, shield_of
# ---------------------------------------------------------------------------
pid = one("MATCH (c:Character) WHERE 'Player' IN c.roles "
          "RETURN c.id ORDER BY c.id LIMIT 1")[0]
souls = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.name IS NOT NULL RETURN c.id ORDER BY c.id LIMIT 10"
)]
assert len(souls) >= 3, "world needs at least 3 living NPCs"
S1, S2, S3 = souls[0], souls[1], souls[2]

outfit_store.ensure_dressed(conn, S1)
rec1 = outfit_store.load_outfit(conn, S1) or {}
worn_bare = {
    s: dict(i) for s, i in (rec1.get("worn") or {}).items()
    if isinstance(i, dict) and s not in ("blade", "armour", "limb_armour", "head", "legs", "feet", "body")
}
# Remove any carried satchel weapons on S1
conn.execute("MATCH (c:Character {id: $c})-[r:OWNS_ITEM]->(i:ItemNode) "
             "WHERE " + outfit_store.not_garment("i") + " DELETE r", {"c": S1})
outfit_store.wear(conn, S1, worn_bare)
check("B1 weapon_of a soul wearing nothing in blade (and no satchel weapon) == 'fists'",
      arms.weapon_of(conn, S1) == "fists", arms.weapon_of(conn, S1))
check("B1b protection_of a soul wearing no armour pieces == 0",
      arms.protection_of(conn, S1) == 0, str(arms.protection_of(conn, S1)))

worn_sword = dict(worn_bare)
worn_sword["blade"] = arms.make_garment_instance("arming_sword", f"gar_{S1}_probe_sword", seed=S1)
outfit_store.wear(conn, S1, worn_sword)
check("B2 weapon_of a soul wearing an arming_sword == 'sword'",
      arms.weapon_of(conn, S1) == "sword", arms.weapon_of(conn, S1))

worn_hauberk_helm = dict(worn_sword)
worn_hauberk_helm["armour"] = arms.make_garment_instance("hauberk", f"gar_{S1}_probe_hauberk", seed=S1)
worn_hauberk_helm["head"] = arms.make_garment_instance("kettle_hat", f"gar_{S1}_probe_helm", seed=S1)
outfit_store.wear(conn, S1, worn_hauberk_helm)
check("B3 protection_of a hauberk (3) + helm (1) == 4",
      arms.protection_of(conn, S1) == 4, str(arms.protection_of(conn, S1)))

worn_full = dict(worn_hauberk_helm)
worn_full["limb_armour"] = arms.make_garment_instance("full_limb_harness", f"gar_{S1}_probe_limb", seed=S1)
worn_full["legs"] = arms.make_garment_instance("mail_chausses", f"gar_{S1}_probe_legs", seed=S1)
worn_full["feet"] = arms.make_garment_instance("sabatons", f"gar_{S1}_probe_feet", seed=S1)
worn_full["body"] = arms.make_garment_instance("arming_gambeson", f"gar_{S1}_probe_gamb", seed=S1)
outfit_store.wear(conn, S1, worn_full)
check("B4 protection_of is capped at 5 with more armour pieces",
      arms.protection_of(conn, S1) == 5, str(arms.protection_of(conn, S1)))

check("B5a shield_of is False without a shield", not arms.shield_of(conn, S1))
conn.execute("CREATE (i:ItemNode {id: 'probe_shield_1', name: 'Shield', value: 18, "
             "bonus: '', blob: $b})",
             {"b": json.dumps({"good_key": "shield"})})
conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: 'probe_shield_1'}) "
             "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": S1})
check("B5b shield_of is True when carrying a shield", arms.shield_of(conn, S1))

# ---------------------------------------------------------------------------
# 3. Buying a sword at a smith: ONE ItemNode, a garment, not in satchel,
#    wearable via dressing.dress, and coin conserved
# ---------------------------------------------------------------------------
srow = one("MATCH (s:LocationNode) WHERE s.type = 'Settlement' OR s.type = 'Village' "
           "RETURN s.id ORDER BY s.id LIMIT 1")
settlement_id = srow[0] if srow else ""
shop_blob = json.dumps({
    "charter_subcategory": "Blacksmith",
    "parent_settlement_id": settlement_id,
})
probe_fixtures.create_cypher(conn, "CREATE (n:LocationNode {id: 'probe_arms_smithy', name: 'Probe Arms Forge', "
             "type: 'Structure', blob: $b})", {"b": shop_blob})
probe_fixtures.create_cypher(conn, "CREATE (c:Character {id: 'probe_arms_smith', name: 'Master Wulfric', "
             "gold: 50, roles: ['Blacksmith']})")
conn.execute("MATCH (c:Character {id: 'probe_arms_smith'}), "
             "(n:LocationNode {id: 'probe_arms_smithy'}) "
             "CREATE (c)-[:LOCATED_IN]->(n)")

ctxt0 = te.shop_of(conn, "probe_arms_smithy")
# Ensure at least 1 sword on the shelf even if county arms_crate store is thin
ctxt0["shop"]["stock"]["sword"] = max(1, int(ctxt0["shop"]["stock"].get("sword", 0)))
ctxt0["blob"]["shop"] = ctxt0["shop"]
te._save_blob(conn, "probe_arms_smithy", ctxt0["blob"])

wardrobe.ensure(conn, pid)
# Take off any existing blade on pid so dressing the bought sword is a real change
rec_p = outfit_store.load_outfit(conn, pid) or {}
worn_p = {s: dict(i) for s, i in (rec_p.get("worn") or {}).items()
          if isinstance(i, dict) and s != "blade"}
outfit_store.wear(conn, pid, worn_p)

conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 2400", {"p": pid})
purse_before = int(one("MATCH (c:Character {id: $p}) RETURN coalesce(c.gold, 0)", {"p": pid})[0])
till_before = int((te.shop_of(conn, "probe_arms_smithy") or {}).get("shop", {}).get("till", 0))
item_count_before = int(one("MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode) "
                            "RETURN count(i)", {"p": pid})[0])

buy_res = te.buy(conn, pid, "probe_arms_smithy", "sword")
purse_after = int(one("MATCH (c:Character {id: $p}) RETURN coalesce(c.gold, 0)", {"p": pid})[0])
till_after = int((te.shop_of(conn, "probe_arms_smithy") or {}).get("shop", {}).get("till", 0))
item_count_after = int(one("MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode) "
                           "RETURN count(i)", {"p": pid})[0])

sword_iid = buy_res.get("item_id")
check("C1 buying a sword at a smith succeeds and mints exactly ONE ItemNode",
      bool(buy_res.get("ok")) and bool(sword_iid)
      and (item_count_after - item_count_before) == 1,
      f"res={buy_res} delta_items={item_count_after - item_count_before}")

check("C2 coin is conserved across the buy (buyer loss == seller till gain)",
      (purse_before - purse_after) == int(buy_res.get("paid_d", -1))
      and (till_after - till_before) == int(buy_res.get("paid_d", -1))
      and (purse_before + till_before) == (purse_after + till_after),
      f"purse {purse_before}->{purse_after}, till {till_before}->{till_after}, paid={buy_res.get('paid_d')}")

raw_sword_blob = one("MATCH (i:ItemNode {id: $i}) RETURN coalesce(i.blob, '')",
                     {"i": sword_iid})[0]
check("C3 the bought sword ItemNode is a wardrobe garment (is_garment & not_garment filter)",
      outfit_store.is_garment(raw_sword_blob)
      and raw_sword_blob.startswith(outfit_store.GARMENT_PREFIX),
      raw_sword_blob)

satchel_ids = {it["id"] for it in inventory_api._items_of(pid)}
check("C4 the bought sword is NOT in the satchel list (inventory_api._items_of)",
      sword_iid not in satchel_ids,
      f"sword_iid={sword_iid} satchel={satchel_ids}")

dress_res = dressing.dress(conn, pid, {"blade": sword_iid})
check("C5 the bought sword is wearable via dressing.dress and weapon_of(pid) == 'sword'",
      bool(dress_res.get("ok")) and arms.weapon_of(conn, pid) == "sword",
      f"dress={dress_res} weapon={arms.weapon_of(conn, pid)}")

# ---------------------------------------------------------------------------
# 4. arm_knight & dubbing leaves the knight wearing blade + armour + helm
# ---------------------------------------------------------------------------
outfit_store.ensure_dressed(conn, S2)
rec2 = outfit_store.load_outfit(conn, S2) or {}
worn2_plain = {
    s: dict(i) for s, i in (rec2.get("worn") or {}).items()
    if isinstance(i, dict) and s not in ("blade", "armour", "head")
}
outfit_store.wear(conn, S2, worn2_plain)
ak_res = arms.arm_knight(conn, S2, now_min=1440)
rec2_after = outfit_store.load_outfit(conn, S2) or {}
worn2_after = rec2_after.get("worn") or {}
check("D1 arm_knight leaves the knight wearing blade + armour + head (helm)",
      bool(ak_res.get("ok"))
      and (worn2_after.get("blade") or {}).get("g") == "arming_sword"
      and (worn2_after.get("armour") or {}).get("g") in ("hauberk", "brigandine")
      and (worn2_after.get("head") or {}).get("g") in ("bascinet", "kettle_hat")
      and arms.weapon_of(conn, S2) == "sword"
      and arms.protection_of(conn, S2) >= 3,
      f"ak={ak_res} worn_slots={sorted(worn2_after.keys())}")

# Also test knights_make.dub on a squire (was_squire=True, so the harness fee
# block is skipped, proving arm_knight runs UNCONDITIONALLY in dub)
conn.execute(
    "MATCH (c:Character {id: $c}) "
    "SET c.gender = 'Male', c.roles = ['Resident', 'Household', 'Squire'], "
    "c.is_dead = false",
    {"c": S3},
)
rec3 = outfit_store.load_outfit(conn, S3) or {}
worn3_plain = {
    s: dict(i) for s, i in (rec3.get("worn") or {}).items()
    if isinstance(i, dict) and s not in ("blade", "armour", "head")
}
outfit_store.wear(conn, S3, worn3_plain)
_gd = one("MATCH (g:GameState) RETURN g.current_date")
_dub_day = _gd[0].toordinal() if _gd and hasattr(_gd[0], "toordinal") else 1066 * 365
dub_res = km.dub(conn, pid, S3, day=_dub_day, how="field")
rec3_after = outfit_store.load_outfit(conn, S3) or {}
worn3_after = rec3_after.get("worn") or {}
check("D2 knights_make.dub unconditionally arms a dubbed squire (blade + armour + helm)",
      bool(dub_res.get("ok"))
      and "blade" in worn3_after
      and "armour" in worn3_after
      and "head" in worn3_after
      and arms.weapon_of(conn, S3) == "sword"
      and arms.protection_of(conn, S3) >= 3,
      f"dub={dub_res} worn={sorted(worn3_after.keys())}")

# ---------------------------------------------------------------------------
# 5. Looting: loot_list & loot_take
# ---------------------------------------------------------------------------
room_id = one("MATCH (r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1")[0]
body_cid = "probe_corpse_arms"
probe_fixtures.create_cypher(conn,
    "CREATE (c:Character {id: $id, name: 'Fallen Man-at-Arms', gender: 'Male', "
    "gold: 0, is_dead: true, roles: ['Soldier']})",
    {"id": body_cid},
)
# Give the corpse an essential garment (linen_shirt), a non-essential garment
# (arming_sword), and a satchel item (spear)
ess_inst = arms.make_garment_instance("shirt", "probe_loot_shirt", seed=body_cid)
swd_inst = arms.make_garment_instance("arming_sword", "probe_loot_sword", seed=body_cid)
wardrobe._create(conn, body_cid, ess_inst, outfit_store.WORN, body_cid)
wardrobe._create(conn, body_cid, swd_inst, outfit_store.WORN, body_cid)
conn.execute("CREATE (i:ItemNode {id: 'probe_loot_spear', name: 'Spear', value: 16, "
             "bonus: '', blob: $b})",
             {"b": json.dumps({"good_key": "spear"})})
conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: 'probe_loot_spear'}) "
             "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": body_cid})

# Without LIES_IN edge, loot_list is empty and loot_take refuses
check("E1 loot_list returns [] and loot_take refuses a body without LIES_IN",
      arms.loot_list(conn, body_cid) == []
      and not arms.loot_take(conn, pid, body_cid, ["probe_loot_sword"])["ok"])

# Ensure LIES_IN exists on this probe copy (bodies.lay owns the real schema:
# state, since_min, place) and lay the body unburied.
from db import bodies                       # noqa: E402
bodies.configure(conn)
bodies.lay(conn, body_cid, room_id, 1000)

ll = arms.loot_list(conn, body_cid)
ll_ids = {it["item_id"] for it in ll}
check("E2 loot_list includes worn arms and satchel items but excludes essential garments",
      "probe_loot_sword" in ll_ids
      and "probe_loot_spear" in ll_ids
      and "probe_loot_shirt" not in ll_ids,
      f"loot_list={ll_ids}")

ref_ess = arms.loot_take(conn, pid, body_cid, ["probe_loot_shirt"], now_min=1005)
check("E3 loot_take refuses an essential garment",
      not ref_ess.get("ok") and ref_ess.get("reason") == "essential",
      str(ref_ess))

take_res = arms.loot_take(
    conn,
    pid,
    body_cid,
    ["probe_loot_sword", "probe_loot_sword", "probe_loot_spear", "probe_loot_shirt"],
    now_min=1010,
)
looted_blob = json.loads(
    one("MATCH (i:ItemNode {id: 'probe_loot_sword'}) RETURN i.blob")[0]
)
pid_owns = {
    r[0] for r in rows(
        "MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode) "
        "WHERE i.id IN ['probe_loot_sword', 'probe_loot_spear', 'probe_loot_shirt'] "
        "RETURN i.id ORDER BY i.id",
        {"p": pid},
    )
}
check("E4 loot_take deduplicates, skips essential, moves OWNS_ITEM to looter, and sets kept='carried' + carrier=looter",
      bool(take_res.get("ok"))
      and take_res.get("taken") == ["probe_loot_sword", "probe_loot_spear"]
      and pid_owns == {"probe_loot_sword", "probe_loot_spear"}
      and looted_blob.get("kept") == "carried"
      and looted_blob.get("carrier") == pid,
      f"take_res={take_res} pid_owns={pid_owns} blob={looted_blob}")

take_again = arms.loot_take(conn, pid, body_cid, ["probe_loot_sword"], now_min=1015)
check("E5 loot_take refuses items already taken from the body",
      not take_again.get("ok"), str(take_again))

# Buried body is refused
conn.execute(
    "MATCH (c:Character {id: $c})-[r:LIES_IN]->(:LocationNode) SET r.state = 'buried'",
    {"c": body_cid},
)
check("E6 loot_take refuses a buried body",
      not arms.loot_take(conn, pid, body_cid, ["probe_loot_Spear"])["ok"]
      and arms.loot_list(conn, body_cid) == [])

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
