"""
arms.py — Weapons and armour as worn garments, knightly harness at dubbing,
and corpse looting (Epic B — The Fight, Wounds and Sickness, Phase B3).

Weapons and armour are wardrobe garments in `outfit_catalogue.py`, worn in
the existing slots (`blade`, `armour`, `limb_armour`, `head`, `legs`, `feet`,
`body`). What a soul fights in is what he is wearing right now
(`Character.outfit` JSON -> `worn` slot map), plus any carried `spear`,
`shield`, `bow` (used as a club in close quarters) or `axe` trade good in
his satchel.
"""
import json
import random
import zlib

from db import outfit_catalogue as OC
from db import outfit_store
from db import outfit_values as OV
from db import wardrobe

# ---------------------------------------------------------------------------
# Weapons & catalogue mappings
# ---------------------------------------------------------------------------

WEAPONS = {
    "fists": {"dl": 0, "lethal": 0.0, "reach": 0, "label": "fists"},
    "bite":  {"dl": 1, "lethal": 0.25, "reach": 0, "label": "bite"},
    "knife": {"dl": 1, "lethal": 0.30, "reach": 0, "label": "knife"},
    "club":  {"dl": 1, "lethal": 0.10, "reach": 1, "label": "club"},
    "axe":   {"dl": 2, "lethal": 0.35, "reach": 1, "label": "axe"},
    "spear": {"dl": 2, "lethal": 0.30, "reach": 3, "label": "spear"},
    "sword": {"dl": 2, "lethal": 0.35, "reach": 2, "label": "sword"},
    "great": {"dl": 3, "lethal": 0.45, "reach": 2, "label": "great sword"},
}

# Every `slot == "blade"` entry in `outfit_catalogue.CATALOGUE`.
CATALOGUE_TO_WEAPON = {
    "eating_knife": "knife",
    "ballock_dagger": "knife",
    "rondel_dagger": "knife",
    "baselard": "knife",
    "seax": "knife",
    "arming_sword": "sword",
    "scimitar": "sword",
    "longsword": "great",
}

# Carried satchel trade goods that have no wardrobe garment slot.
# A bow is swung as a club in close combat (shooting is outside this epic).
SATCHEL_TO_WEAPON = {
    "spear": "spear",
    "axe": "axe",
    "bow": "club",
}

# ---------------------------------------------------------------------------
# Protection mapping (summed across worn slots, capped at PROTECTION_CAP = 5)
# ---------------------------------------------------------------------------
# Every key in slots `armour` and `limb_armour`, plus the mail/plate pieces
# in `legs`, `feet`, `head` and the quilted/padded armour in `body`.
PROTECTION_CAP = 5

PROTECTION = {
    # slot == "armour" (all 6 catalogue keys)
    "hauberk": 3,               # mail shirt to the knee
    "coat_of_plates": 3,        # riveted iron plates inside cloth
    "breastplate": 3,           # forged steel breastplate
    "haubergeon": 2,            # mid-thigh mail shirt
    "brigandine": 2,            # small steel plates riveted to cloth
    "cuir_bouilli": 1,          # hardened boiled-leather jack
    "jack": 1,                  # quilted linen jack (2026-12-10)
    # slot == "head" (all 3 mail/plate helms)
    "bascinet": 1,              # conical steel skull-cap / visored helm
    "kettle_hat": 1,            # broad-brimmed iron war-hat
    "great_helm": 1,            # flat-topped barrel helm
    # slot == "head_under" (2026-12-10)
    "mail_coif": 1,             # riveted mail hood
    # slot == "limb_armour" (all 7 catalogue keys)
    "poleyns": 1,               # articulated steel knee-cops
    "greaves": 1,               # steel shin-plates
    "vambraces": 1,             # steel forearm canons
    "rerebraces": 1,            # upper-arm plates
    "gauntlets": 1,             # cuffed plate/scale gloves
    "mail_voiders": 1,          # gussets of mail at armpit and elbow
    "full_limb_harness": 1,     # matched rerebraces, vambraces, poleyns, greaves
    # slot == "legs" (mail/plate leg harness)
    "mail_chausses": 1,         # mail stockings laced to the braies-belt
    # slot == "feet" (plate foot harness)
    "sabatons": 1,              # articulated steel foot-armour
    # slot == "body" (quilted/padded defensive jack)
    "arming_gambeson": 1,       # thick quilted linen/canvas defensive jack
}

# ---------------------------------------------------------------------------
# Trade goods that ARE wardrobe garments (single ItemNode, garment blob)
# ---------------------------------------------------------------------------
# Every target key exists in `outfit_catalogue.CATALOGUE`.
GOOD_TO_GARMENT = {
    "knife": "eating_knife",
    "sword": "arming_sword",
    "mail_shirt": "haubergeon",
    "helm": "kettle_hat",
}

# ONE KIND OF CLOTHES (Living Towns, buying clothes): the counters' plain cloth goods are
# wearable garments too, so a tunic bought at the Weaver's is a tunic he can put on, minted
# exactly as a bought sword is. They are rolled in a COMMONER's law (plain cloth, no trim):
# a "good tunic" for eight pence is not silk. A noble may buy them (the sumptuary law is a
# ceiling on the cloth, never a floor on the station).
CLOTHES_GOODS = {
    "tunic": "peasant_tunic",
    "cloak_wool": "travel_cloak",
    "shoes": "turnshoes",
}
GOOD_TO_GARMENT.update(CLOTHES_GOODS)

# THE JEWELLER (Living Towns, 2026-11-12): the Jeweler's old goods are wearable jewellery. They
# are SILVER, always (never a rolled metal: the shelf has always said "silver"), so a bought
# silver_ring is the same ring every time and its sumptuary tier is silver's. {good: (catalogue
# key, metal)}. glass_cup stays a plain good. A bought one keeps its `good_key`, so a counter
# still buys it back (the existing rule for a bought good).
JEWELLERY_GOODS = {
    "silver_ring": ("plain_ring", "silver"),
    "arm_ring": ("arm_ring", "silver"),
}
GOOD_TO_GARMENT.update({k: v[0] for k, v in JEWELLERY_GOODS.items()})


def make_jewellery_instance(good_key: str, item_id: str = "") -> dict:
    """The instance of a Jeweler's old good: its catalogue piece in its fixed metal, no stone, no
    inscription. Deterministic and rolled from no stream."""
    gid, metal = JEWELLERY_GOODS[good_key]
    g = OC.CATALOGUE[gid]
    inst = {"g": gid, "slot": g["slot"], "fabric": metal, "pattern": "plain"}
    if item_id:
        inst["item_id"] = str(item_id)
    return inst


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _weapon_rank(wkey: str) -> tuple:
    spec = WEAPONS.get(wkey) or WEAPONS["fists"]
    return (int(spec["dl"]), int(spec["reach"]), float(spec["lethal"]))


def make_garment_instance(gid: str, item_id: str, seed: str = "") -> dict:
    """Build a valid wardrobe garment instance dict for catalogue key `gid`.
    Uses a noble+martial ceiling context so plate (tier 3) and mail (tier 2)
    pieces always roll cleanly regardless of the buyer's or squire's birth
    station."""
    g = OC.CATALOGUE.get(gid) or {}
    rng_seed = seed or f"arms:{gid}:{item_id}"
    rng = random.Random(rng_seed)
    plain = gid in CLOTHES_GOODS.values()   # a counter's plain wear: a commoner's cloth
    ctx = {
        "cid": rng_seed,
        "sex": "m",
        "band": "adult",
        "stations": ["commoner"] if plain else ["martial", "noble"],
        "primary": "commoner" if plain else "martial",
        "faith": None,
        "roles": set(),
        "homeless": False,
        "dress": None,
        "cut_rng": random.Random(f"cut:{rng_seed}"),
        "fit_rng": random.Random(f"fit:{rng_seed}"),
    }
    inst = None
    if gid in OC.CATALOGUE:
        try:
            inst = OV.roll_instance(rng, gid, ctx, allow_trim=False)
        except Exception:
            inst = None
    if not isinstance(inst, dict):
        fabs = g.get("fabrics") or ("steel",)
        pats = g.get("patterns") or ("plain",)
        inst = {
            "g": gid,
            "slot": g.get("slot") or "blade",
            "fabric": fabs[0],
            "pattern": pats[0],
        }
    inst["item_id"] = str(item_id)
    return inst


def garment_blob_for_good(good_key: str, item_id: str, carrier_cid: str,
                          structure_id: str = None, day_ord: int = None,
                          prov: dict = None) -> str:
    """Serialise a wardrobe garment blob for a `GOOD_TO_GARMENT` trade good.
    `\"kind\": \"garment\"` is placed FIRST so `outfit_store.not_garment()`
    and `outfit_store.is_garment()` recognise it everywhere, while preserving
    `good_key` and `prov` for trade provenance."""
    gid = GOOD_TO_GARMENT[good_key]
    if good_key in JEWELLERY_GOODS:
        inst = make_jewellery_instance(good_key, item_id)
    else:
        inst = make_garment_instance(gid, item_id, seed=f"{carrier_cid}:{item_id}")
    vals = {k: v for k, v in inst.items() if k != "item_id"}
    prov_dict = dict(prov) if isinstance(prov, dict) else {}
    if structure_id is not None and "bought" not in prov_dict:
        prov_dict["bought"] = structure_id
    if day_ord is not None and "day" not in prov_dict:
        prov_dict["day"] = day_ord
    out = {
        "kind": outfit_store.GARMENT_KIND,
        "values": vals,
        "kept": outfit_store.CARRIED,
        "carrier": str(carrier_cid),
        "good_key": good_key,
    }
    if prov_dict:
        out["prov"] = prov_dict
    return json.dumps(out)


def _migrate_satchel_arms(conn, cid: str):
    """One-time conversion for old saves: any non-garment satchel ItemNode
    owned by `cid` whose `good_key` is in `GOOD_TO_GARMENT` is converted in
    place into a carried wardrobe garment."""
    if not cid or not outfit_store.has_column(conn, "ItemNode", "blob"):
        return
    try:
        rows = _rows(
            conn,
            "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
            "WHERE " + outfit_store.not_garment("i") + " "
            "RETURN i.id, coalesce(i.blob, '') ORDER BY i.id",
            {"c": str(cid)},
        )
    except Exception:
        return
    for iid, raw in rows:
        if not raw:
            continue
        try:
            b = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(b, dict):
            continue
        gk = b.get("good_key")
        if gk not in GOOD_TO_GARMENT:
            continue
        new_raw = garment_blob_for_good(
            gk, iid, str(cid), prov=b.get("prov") if isinstance(b.get("prov"), dict) else None
        )
        try:
            conn.execute(
                "MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                {"i": iid, "b": new_raw},
            )
            print(f"[arms] migrated satchel {gk} ({iid}) to carried garment for {cid}")
        except Exception as exc:
            print(f"[arms] migrate satchel {iid} skipped: {exc}")


def _carried_good_keys(conn, cid: str) -> list[str]:
    """Return `good_key`s of non-garment satchel items owned by `cid`."""
    if not cid:
        return []
    has_blob = outfit_store.has_column(conn, "ItemNode", "blob")
    try:
        if has_blob:
            rows = _rows(
                conn,
                "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
                "WHERE " + outfit_store.not_garment("i") + " "
                "RETURN coalesce(i.name, ''), coalesce(i.blob, '') ORDER BY i.id",
                {"c": str(cid)},
            )
        else:
            rows = _rows(
                conn,
                "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
                "RETURN coalesce(i.name, ''), '' ORDER BY i.id",
                {"c": str(cid)},
            )
    except Exception:
        return []
    out = []
    name_map = {
        "spear": "spear",
        "wood-axe": "axe",
        "axe": "axe",
        "hunting bow": "bow",
        "bow": "bow",
        "shield": "shield",
    }
    for name, raw in rows:
        gk = None
        if raw:
            try:
                b = json.loads(raw)
                if isinstance(b, dict):
                    gk = b.get("good_key")
            except (TypeError, ValueError):
                gk = None
        if not gk and name:
            gk = name_map.get(str(name).strip().lower())
        if gk:
            out.append(str(gk))
    return out


def weapon_of(conn, cid: str) -> str:
    """Return the weapon key (`WEAPONS`) `cid` fights with right now:
    reads `Character.outfit` (`worn['blade']`) and carried satchel trade
    goods (`spear`, `axe`, `bow` -> `club`), returning `'fists'` when
    unarmed."""
    if not cid:
        return "fists"
    _migrate_satchel_arms(conn, str(cid))
    best = "fists"
    rec = outfit_store.load_outfit(conn, str(cid)) or {}
    worn = rec.get("worn") if isinstance(rec.get("worn"), dict) else {}
    blade = worn.get("blade") if isinstance(worn, dict) else None
    if isinstance(blade, dict):
        gid = blade.get("g")
        wkey = CATALOGUE_TO_WEAPON.get(gid)
        if wkey in WEAPONS:
            best = wkey
    for gk in _carried_good_keys(conn, str(cid)):
        wkey = SATCHEL_TO_WEAPON.get(gk)
        if wkey in WEAPONS and _weapon_rank(wkey) > _weapon_rank(best):
            best = wkey
    return best


def protection_of(conn, cid: str) -> int:
    """Return `cid`'s total armour protection (0..PROTECTION_CAP) summed
    across currently worn garments in `Character.outfit` (`worn`)."""
    if not cid:
        return 0
    rec = outfit_store.load_outfit(conn, str(cid)) or {}
    worn = rec.get("worn") if isinstance(rec.get("worn"), dict) else {}
    if not isinstance(worn, dict):
        return 0
    total = 0
    for inst in worn.values():
        if not isinstance(inst, dict):
            continue
        gid = inst.get("g")
        if gid in PROTECTION:
            total += int(PROTECTION[gid])
    return min(PROTECTION_CAP, total)


def shield_of(conn, cid: str) -> bool:
    """True when `cid` owns a carried `shield` trade good (`OWNS_ITEM`)."""
    if not cid:
        return False
    return "shield" in _carried_good_keys(conn, str(cid))


# ---------------------------------------------------------------------------
# Knightly harness at dubbing
# ---------------------------------------------------------------------------

def arm_knight(conn, cid: str, now_min: int = 0) -> dict:
    """Dress a newly dubbed knight in knightly harness (armour: hauberk or
    brigandine; head: bascinet or kettle_hat; blade: arming_sword) through
    the one wardrobe/outfit_store door (`outfit_store.wear`), minting his
    garment ItemNodes."""
    if not cid or not outfit_store.outfit_ready(conn):
        return {"ok": False, "reason": "not_ready"}
    cid = str(cid)
    outfit_store.ensure_dressed(conn, cid)
    rec = outfit_store.load_outfit(conn, cid) or {}
    if not isinstance(rec.get("worn"), dict) or not rec.get("worn"):
        outfit_store.dress(conn, cid)
        rec = outfit_store.load_outfit(conn, cid) or {}

    has_blob = outfit_store.has_column(conn, "ItemNode", "blob")
    if has_blob:
        try:
            wardrobe.ensure(conn, cid)
            rec = outfit_store.load_outfit(conn, cid) or rec
        except Exception as exc:
            print(f"[arms] wardrobe.ensure for {cid} skipped: {exc}")

    worn = {s: dict(i) for s, i in (rec.get("worn") or {}).items() if isinstance(i, dict)}

    # 1. Armour slot: hauberk or brigandine (keep existing heavy armour if already worn)
    cur_armour = (worn.get("armour") or {}).get("g")
    if cur_armour not in ("hauberk", "brigandine", "coat_of_plates", "breastplate", "haubergeon"):
        armour_gid = (
            "hauberk"
            if (zlib.crc32(f"knight_armour:{cid}".encode()) & 1) == 0
            else "brigandine"
        )
        worn["armour"] = make_garment_instance(
            armour_gid, f"gar_{cid}_knight_armour", seed=f"knight:{cid}:armour"
        )

    # 2. Head slot: bascinet or kettle_hat (keep existing helm if already worn)
    cur_head = (worn.get("head") or {}).get("g")
    if cur_head not in ("bascinet", "kettle_hat", "great_helm"):
        helm_gid = (
            "bascinet"
            if (zlib.crc32(f"knight_helm:{cid}".encode()) & 1) == 0
            else "kettle_hat"
        )
        worn["head"] = make_garment_instance(
            helm_gid, f"gar_{cid}_knight_helm", seed=f"knight:{cid}:head"
        )

    # 3. Blade slot: arming_sword (keep existing sword if already worn)
    cur_blade = (worn.get("blade") or {}).get("g")
    if cur_blade not in ("arming_sword", "longsword", "scimitar"):
        worn["blade"] = make_garment_instance(
            "arming_sword", f"gar_{cid}_knight_blade", seed=f"knight:{cid}:blade"
        )

    minted = bool(rec.get("minted")) or has_blob
    prev = dict(rec)
    if minted:
        prev["minted"] = True

    new_rec = outfit_store.wear(
        conn,
        cid,
        worn,
        station=rec.get("station"),
        tag=rec.get("tag"),
        band=rec.get("band"),
        minted=minted,
        _prev=prev,
        off_kept=outfit_store.CARRIED,
    )
    print(
        f"[arms] armed knight {cid}: armour={worn['armour']['g']}, "
        f"head={worn['head']['g']}, blade={worn['blade']['g']} at min={int(now_min or 0)}"
    )
    return {
        "ok": new_rec is not None,
        "cid": cid,
        "armour": worn["armour"]["g"],
        "head": worn["head"]["g"],
        "blade": worn["blade"]["g"],
    }


# ---------------------------------------------------------------------------
# Looting the dead
# ---------------------------------------------------------------------------

def _body_lies_in(conn, body_cid: str) -> tuple[bool, str, str]:
    """Check outside any transaction whether `LIES_IN` exists and `body_cid`
    has an unburied `LIES_IN` edge. Returns `(ok, reason, place_id)`."""
    if not body_cid:
        return False, "invalid_body", ""
    if not outfit_store.has_table(conn, "LIES_IN"):
        return False, "no_lies_in", ""
    try:
        row = _one(
            conn,
            "MATCH (c:Character {id: $c})-[r:LIES_IN]->(loc:LocationNode) "
            "RETURN coalesce(r.state, ''), loc.id ORDER BY loc.id LIMIT 1",
            {"c": str(body_cid)},
        )
    except Exception:
        return False, "no_lies_in", ""
    if not row:
        return False, "not_lying_here", ""
    state = str(row[0] or "").strip().lower()
    place_id = str(row[1] or "")
    if state == "buried":
        return False, "buried", place_id
    return True, "", place_id


def _ensure_body_worn_minted(conn, body_cid: str):
    """Ensure any garments in `body_cid`'s `Character.outfit` (`worn` map)
    exist as `OWNS_ITEM` `ItemNode`s so an unminted NPC's worn arms and
    outer clothes are present on the corpse."""
    if not body_cid or not outfit_store.outfit_ready(conn):
        return
    if not outfit_store.has_column(conn, "ItemNode", "blob"):
        return
    rec = outfit_store.load_outfit(conn, str(body_cid))
    if not isinstance(rec, dict):
        return
    worn = rec.get("worn")
    if not isinstance(worn, dict) or not worn:
        return
    ids = [inst.get("item_id") for inst in worn.values()
           if isinstance(inst, dict) and inst.get("item_id")]
    if not ids:
        return
    have = wardrobe._existing(conn, ids)
    for inst in worn.values():
        if not isinstance(inst, dict):
            continue
        iid = inst.get("item_id")
        if not iid or iid in have:
            continue
        try:
            wardrobe._create(conn, str(body_cid), inst, outfit_store.WORN, str(body_cid))
            have.add(iid)
        except Exception as exc:
            print(f"[arms] mint corpse garment {iid} skipped: {exc}")


def _is_essential_garment(blob_dict: dict, worn_inst: dict = None) -> bool:
    """True when `blob_dict` is a garment that is `essential` in
    `outfit_catalogue.CATALOGUE` (shift/smock, braies, hose, everyday tunic/shoes)."""
    if not isinstance(blob_dict, dict) or not outfit_store.is_garment(blob_dict):
        return False
    if blob_dict.get("essential") is True:
        return True
    vals = blob_dict.get("values") if isinstance(blob_dict.get("values"), dict) else {}
    if vals.get("essential") is True:
        return True
    gid = vals.get("g") or ((worn_inst or {}).get("g") if isinstance(worn_inst, dict) else None)
    if gid and gid in OC.CATALOGUE:
        return bool(OC.CATALOGUE[gid].get("essential"))
    slot = vals.get("slot") or ((worn_inst or {}).get("slot") if isinstance(worn_inst, dict) else None)
    if slot == "under":
        return True
    return False


def loot_list(conn, body_cid: str) -> list[dict]:
    """List lootable `ItemNode`s owned (`OWNS_ITEM`) by `body_cid`, excluding
    `essential` garments. Returns `[]` if `body_cid` has no active `LIES_IN`
    edge or is buried."""
    ok, _why, _place = _body_lies_in(conn, body_cid)
    if not ok:
        return []
    _ensure_body_worn_minted(conn, str(body_cid))
    rec = outfit_store.load_outfit(conn, str(body_cid)) or {}
    worn = rec.get("worn") if isinstance(rec.get("worn"), dict) else {}
    worn_by_id = {
        inst.get("item_id"): inst
        for inst in (worn or {}).values()
        if isinstance(inst, dict) and inst.get("item_id")
    }
    has_blob = outfit_store.has_column(conn, "ItemNode", "blob")
    if has_blob:
        rows = _rows(
            conn,
            "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
            "RETURN i.id, coalesce(i.name, ''), coalesce(i.value, 0), coalesce(i.blob, '') "
            "ORDER BY i.id",
            {"c": str(body_cid)},
        )
    else:
        rows = _rows(
            conn,
            "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
            "RETURN i.id, coalesce(i.name, ''), coalesce(i.value, 0), '' "
            "ORDER BY i.id",
            {"c": str(body_cid)},
        )
    out = []
    for iid, name, val, raw in rows:
        blob_dict = {}
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    blob_dict = parsed
            except (TypeError, ValueError):
                blob_dict = {}
        worn_inst = worn_by_id.get(iid)
        if _is_essential_garment(blob_dict, worn_inst):
            continue
        if _livery_of_other(raw, body_cid):
            continue    # another man's stabled horse is not the keeper's to loot
        is_gar = outfit_store.is_garment(blob_dict)
        if is_gar and blob_dict.get("kept") not in (outfit_store.WORN, outfit_store.CARRIED):
            continue
        vals = blob_dict.get("values") if isinstance(blob_dict.get("values"), dict) else {}
        out.append({
            "item_id": iid,
            "id": iid,
            "name": name or (wardrobe._item_name(vals) if is_gar else iid),
            "value": int(val or 0),
            "kind": "garment" if is_gar else (blob_dict.get("kind") or "item"),
            "slot": vals.get("slot") if is_gar else None,
            "g": vals.get("g") if is_gar else None,
            "good_key": blob_dict.get("good_key"),
            "worn": bool(iid in worn_by_id or (is_gar and blob_dict.get("kept") == outfit_store.WORN)),
        })
    return out


def _livery_of_other(raw, keeper_cid) -> bool:
    """A horse in a stablemaster's livery whose owner is another (db/stables.py)."""
    if not raw:
        return False
    try:
        from db import stables as _stables
        return _stables.in_livery_of_other(raw, str(keeper_cid))
    except Exception:
        return False


def loot_take(conn, looter_cid: str, body_cid: str, item_ids: list[str],
              now_min: int = 0) -> dict:
    """Take `item_ids` from `body_cid` to `looter_cid`.
    - Refuses when `LIES_IN` does not exist, `body_cid` has no `LIES_IN` edge,
      or `LIES_IN.state == 'buried'`.
    - Deduplicates `item_ids`, transfers only items still owned (`OWNS_ITEM`)
      by `body_cid`, and never transfers `essential` garments.
    - Moves `OWNS_ITEM` to `looter_cid`; for garments, updates blob
      `kept = 'carried'`, `carrier = looter_cid` and strips them from
      `body_cid`'s worn outfit through `outfit_store.wear`.
    - Records the deed `'looted_dead'` once via `deeds.record` when at least
      one item changes hands."""
    if not looter_cid or not body_cid or str(looter_cid) == str(body_cid):
        return {"ok": False, "reason": "invalid_target", "taken": []}
    looter_cid = str(looter_cid)
    body_cid = str(body_cid)

    ok_lies, why_lies, place_id = _body_lies_in(conn, body_cid)
    if not ok_lies:
        return {"ok": False, "reason": why_lies, "taken": []}

    req_ids = []
    seen = set()
    for x in ([item_ids] if isinstance(item_ids, str) else (item_ids or ())):
        s = str(x or "").strip()
        if s and s not in seen:
            seen.add(s)
            req_ids.append(s)
    if not req_ids:
        return {"ok": False, "reason": "no_items", "taken": []}

    _ensure_body_worn_minted(conn, body_cid)
    rec = outfit_store.load_outfit(conn, body_cid) or {}
    worn = {
        s: dict(i)
        for s, i in (rec.get("worn") or {}).items()
        if isinstance(i, dict)
    }
    worn_by_id = {
        i.get("item_id"): (s, i)
        for s, i in worn.items()
        if i.get("item_id")
    }

    has_blob = outfit_store.has_column(conn, "ItemNode", "blob")
    if has_blob:
        owned_rows = _rows(
            conn,
            "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
            "WHERE i.id IN $ids "
            "RETURN i.id, coalesce(i.name, ''), coalesce(i.value, 0), coalesce(i.blob, '') "
            "ORDER BY i.id",
            {"c": body_cid, "ids": req_ids},
        )
    else:
        owned_rows = _rows(
            conn,
            "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
            "WHERE i.id IN $ids "
            "RETURN i.id, coalesce(i.name, ''), coalesce(i.value, 0), '' "
            "ORDER BY i.id",
            {"c": body_cid, "ids": req_ids},
        )
    owned_by_id = {r[0]: r for r in owned_rows}

    to_take = []
    refused_essential = False
    for iid in req_ids:
        row = owned_by_id.get(iid)
        if not row:
            continue
        _id, name, val, raw = row
        blob_dict = {}
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    blob_dict = parsed
            except (TypeError, ValueError):
                blob_dict = {}
        worn_entry = worn_by_id.get(iid)
        worn_inst = worn_entry[1] if worn_entry else None
        if _livery_of_other(raw, body_cid):
            continue
        if outfit_store.is_garment(blob_dict) and blob_dict.get("kept") not in (
            outfit_store.WORN,
            outfit_store.CARRIED,
        ):
            continue
        if _is_essential_garment(blob_dict, worn_inst):
            refused_essential = True
            continue
        to_take.append((iid, name, int(val or 0), blob_dict))

    if not to_take:
        return {
            "ok": False,
            "reason": "essential" if refused_essential else "not_owned",
            "taken": [],
        }

    # Strip any looted worn garments from the corpse's outfit first via
    # outfit_store.wear so sync_worn runs before we set carrier = looter_cid.
    stripped_slots = [worn_by_id[iid][0] for iid, _n, _v, _b in to_take if iid in worn_by_id]
    if stripped_slots and outfit_store.outfit_ready(conn):
        new_worn = {s: inst for s, inst in worn.items() if s not in stripped_slots}
        try:
            outfit_store.wear(
                conn,
                body_cid,
                new_worn,
                station=rec.get("station"),
                tag=rec.get("tag"),
                band=rec.get("band"),
                off_kept=outfit_store.CARRIED,
            )
        except Exception as exc:
            print(f"[arms] strip corpse outfit for {body_cid} skipped: {exc}")

    taken_ids = []
    taken_items = []
    for iid, name, val, blob_dict in to_take:
        conn.execute(
            "MATCH (c:Character {id: $b})-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r",
            {"b": body_cid, "i": iid},
        )
        conn.execute(
            "MATCH (c:Character {id: $l}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)",
            {"l": looter_cid, "i": iid},
        )
        if has_blob and outfit_store.is_garment(blob_dict):
            vals = dict(blob_dict.get("values") or {})
            vals.pop("item_id", None)
            new_blob = {
                "kind": outfit_store.GARMENT_KIND,
                "values": vals,
                "kept": outfit_store.CARRIED,
                "carrier": looter_cid,
            }
            for k, v in blob_dict.items():
                if k not in new_blob:
                    new_blob[k] = v
            if not new_blob.get("taken_from"):
                new_blob["taken_from"] = body_cid
            conn.execute(
                "MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                {"i": iid, "b": json.dumps(new_blob)},
            )
        taken_ids.append(iid)
        taken_items.append({"item_id": iid, "name": name, "value": val})

    # Record the deed `looted_dead` once when at least one item changed hands.
    deed_id = None
    try:
        from db import deeds, deed_catalog
        if "looted_dead" not in getattr(deed_catalog, "CATALOG", {}):
            print("[arms] note: 'looted_dead' not yet in deed_catalog.CATALOG; recording via deeds.record")
        witnesses = []
        if place_id:
            try:
                wrows = _rows(
                    conn,
                    "MATCH (w:Character)-[:LOCATED_IN]->(:LocationNode {id: $loc}) "
                    "WHERE coalesce(w.is_dead, false) = false "
                    "RETURN w.id ORDER BY w.id",
                    {"loc": place_id},
                )
                witnesses = [
                    r[0] for r in wrows
                    if r and r[0] and r[0] not in (looter_cid, body_cid)
                ]
            except Exception:
                witnesses = []
        deed_id = deeds.record(
            conn,
            "looted_dead",
            looter_cid,
            victim_id=body_cid,
            place_id=place_id,
            minute=int(now_min or 0),
            witnesses=witnesses,
            text="robbed the dead",
        )
        if not deed_id:
            print(f"[arms] deeds.record('looted_dead') returned None for {looter_cid} -> {body_cid}")
    except Exception as exc:
        print(f"[arms] deeds.record('looted_dead') skipped: {exc}")

    print(
        f"[arms] {looter_cid} looted {len(taken_ids)} item(s) ({', '.join(taken_ids)}) "
        f"from {body_cid} at {place_id or 'unknown'} (deed={deed_id})"
    )
    return {
        "ok": True,
        "taken": taken_ids,
        "items": taken_items,
        "deed_id": deed_id,
        "place_id": place_id,
    }
