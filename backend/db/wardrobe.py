"""The lazy wardrobe — garments become ItemNodes the first time they matter
(clothes-values epic; docs/clothes_values_plan.md, "LAZY WARDROBE").

At birth only the WORN values are rolled (outfit_values.roll_worn, stamped
with their item ids). `ensure(conn, cid)` mints the ItemNodes — the worn set
under exactly those ids, and the rest of the wardrobe from the soul's own
seed — the first time a dress, a chest, a pack or a theft needs them (phase 2
and 3), and at a death so the heir inherits a real wardrobe. Deterministic:
the same wardrobe whenever it happens.

A garment ItemNode:
    name  = the garment phrase           value = its price in pence
    blob  = {"kind": "garment", "values": {...},
             "kept": "<room id>" | "carried" | "worn", "carrier": <cid> | null}
owned through OWNS_ITEM, so theft, planting and inheritance already work.

NO DDL anywhere in here (Kuzu law 4: DDL auto-commits a caller's
transaction). The columns are schema.POST_BIRTH_MIGRATIONS'; a world without
them is refused, not repaired.
"""
import json
import random
import zlib

from db import outfit_catalogue as OC
from db import outfit_store
from db import outfit_values as OV


VALID_STAIN_KINDS = frozenset({"blood", "intimacy"})
_CLOTHE_SLOTS = ("outer", "over", "body", "armour", "shirt", "smallclothes")
_INTIMACY_CLOTHE_SLOTS = ("outer", "over", "body", "shirt", "smallclothes")
_NON_GARMENT_SLOTS = (frozenset(OC.ACCESSORY_SLOTS)
                      | frozenset({"girdle", "blade", "purse", "hanging"}))


def garment_blob(values, kept, carrier=None, *, stain=None, hood_up=None):
    """The garment blob, "kind" FIRST — outfit_store.not_garment() tells a
    garment from any other item by that prefix."""
    if stain is None and isinstance(values, dict) and isinstance(values.get("stain"), dict):
        stain = values["stain"]
    if hood_up is None and isinstance(values, dict) and values.get("hood_up") is not None:
        hood_up = bool(values["hood_up"])
    vals = {k: v for k, v in (values or {}).items()
            if k not in ("item_id", "stain", "hood_up")}
    doc = {"kind": outfit_store.GARMENT_KIND, "values": vals,
           "kept": kept, "carrier": carrier}
    if isinstance(stain, dict) and stain.get("kind") in VALID_STAIN_KINDS:
        doc["stain"] = stain
    if hood_up is not None:
        doc["hood_up"] = bool(hood_up)
    return json.dumps(doc)


def _item_name(inst):
    # a jewel is named with its stone and its inscription ("a gold ring set with a garnet,
    # engraved with the name Aelfgifu"): that is what tells two rings apart in a chest
    phrase = OV.garment_phrase(inst, detail=inst.get("slot") in OC.ACCESSORY_SLOTS)
    return (phrase[0].upper() + phrase[1:]) if phrase else "A garment"


def _existing(conn, ids):
    if not ids:
        return set()
    res = conn.execute("MATCH (i:ItemNode) WHERE i.id IN $ids RETURN i.id",
                       {"ids": list(ids)})
    out = set()
    while res.has_next():
        out.add(res.get_next()[0])
    return out


def _create(conn, owner, inst, kept, carrier, value=None):
    """`value`: the base worth to write on the ItemNode when the caller knows it better than
    outfit_values.price (a commissioned piece of arms: db/commissions.arms_price)."""
    conn.execute("CREATE (i:ItemNode {id: $id, name: $n, value: $v, "
                 "bonus: '', blob: $b})",
                 {"id": inst["item_id"], "n": _item_name(inst),
                  "v": int(OV.price(inst) if value is None else value),
                  "b": garment_blob(inst, kept, carrier)})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": owner, "i": inst["item_id"]})


def _ready(conn):
    return (outfit_store.outfit_ready(conn)
            and outfit_store.has_column(conn, "ItemNode", "blob"))


def is_washable(blob_or_vals, slot=None):
    """True for washable cloth (excludes armour, metal, leather, fur, shoes, jewellery, gear)."""
    if not isinstance(blob_or_vals, dict):
        return False
    vals = blob_or_vals.get("values") if isinstance(blob_or_vals.get("values"), dict) else blob_or_vals
    s = str(slot or vals.get("slot") or "").strip().lower()
    return (s in OC.SOIL_CYCLE_DAYS and s not in OC.NON_WASHABLE_SLOTS
            and str(vals.get("fabric") or "").strip().lower() not in OC.NON_WASHABLE_FABRICS)


def is_soiled(blob, cid, slot, now_day):
    """Lazy arithmetic soil from `washed_day` vs `now_day` + deterministic stagger (never writes outfit)."""
    if not is_washable(blob, slot=slot):
        return False
    vals = blob.get("values") if isinstance(blob, dict) and isinstance(blob.get("values"), dict) else (blob or {})
    s = str(slot or vals.get("slot") or "").strip().lower()
    cycle = OC.SOIL_CYCLE_DAYS.get(s)
    if not cycle:
        return False
    now_d, washed = int(now_day or 0), int((blob.get("washed_day") if isinstance(blob, dict) else 0) or 0)
    if washed > 0:
        return (now_d - washed) >= cycle
    return ((now_d + ((zlib.crc32(f"{cid}|{s}".encode("utf-8")) & 0xFFFFFFFF) % cycle)) % cycle) == 0


def _roll_washable_spares(soul, existing_items, tag):
    """Guarantee non-homeless adults >=2 washable `body` and `shirt` garments via `wardrobe:spare:{cid}`."""
    if soul.get("homeless") or OV.age_band(soul.get("age")) != "adult":
        return []
    ctx = OV._context(soul); cid = ctx["cid"]
    rng = random.Random(f"wardrobe:spare:{cid}")
    ctx["cut_rng"], ctx["fit_rng"] = random.Random(f"wardrobe:spare:cut:{cid}"), random.Random(f"wardrobe:spare:fit:{cid}")
    pools, added = OV._pools(ctx), []
    for slot in ("body", "shirt"):
        have = sum(1 for i in existing_items if i.get("slot") == slot and is_washable(i, slot=slot))
        cands = [g for g in pools.get(slot, ()) if OV._daily_ok(g, ctx)] or list(pools.get(slot, ()))
        if not cands:
            cands = (["kirtle", "cote"] if ctx["sex"] == "f" else ["cote", "peasant_tunic"]) if slot == "body" else (["chemise"] if ctx["sex"] == "f" else ["shirt"])
        for idx in range(1, 7):
            if have >= 2:
                break
            inst = OV._pick(rng, cands, ctx, allow_trim=False)
            if inst is not None and is_washable(inst, slot=slot):
                inst["item_id"] = f"gar_{cid}_{tag}_spare_{slot}_{idx}"
                added.append(inst); have += 1
    return added


def ensure(conn, cid):
    """Mint this soul's wardrobe if it has not been minted. Idempotent: an
    item id that already exists is never minted twice, and a minted outfit
    returns at once. The dead are never minted. Returns a dict
    {ok, minted: <items created>, already, kept, reason?}."""
    if not _ready(conn):
        return {"ok": False, "minted": 0, "reason": "no outfit/blob columns"}
    rec = outfit_store.load_outfit(conn, cid)
    if rec and rec.get("minted"):
        return {"ok": True, "minted": 0, "already": True}
    home = outfit_store.wardrobe_home(conn, cid)
    if home is None:
        return {"ok": False, "minted": 0, "reason": "dead or unknown"}
    if not rec or not isinstance(rec.get("worn"), dict):
        outfit_store.ensure_dressed(conn, cid)
        rec = outfit_store.load_outfit(conn, cid)
        if not rec:
            return {"ok": False, "minted": 0, "reason": "could not dress"}
    soul = outfit_store.soul_of(conn, cid)
    if not soul:
        return {"ok": False, "minted": 0, "reason": "no such soul"}
    soul["homeless"] = home == outfit_store.CARRIED
    worn = rec["worn"]
    tag = rec.get("tag") or OV._tag_of(worn) or OV.age_band(soul.get("age"))
    items = OV.roll_wardrobe(soul, worn=worn, tag=tag)
    items.extend(_roll_washable_spares(soul, items, tag))
    from db import winter_coat as _wc_w
    items.extend(_wc_w.roll_winter_coat_spare(soul, items, tag))
    worn_ids = {inst.get("item_id") for inst in worn.values() if inst.get("item_id")}
    have = _existing(conn, [i["item_id"] for i in items if i.get("item_id")])
    made = 0
    for inst in items:
        iid = inst.get("item_id")
        if not iid or iid in have:
            continue
        if iid in worn_ids:
            kept, carrier = outfit_store.WORN, cid
        else:
            kept = home
            carrier = cid if home == outfit_store.CARRIED else None
        _create(conn, cid, inst, kept, carrier)
        made += 1
    # The mark goes through the one writer (the clothing it re-derives is
    # the same sentence: the worn set did not change).
    outfit_store.wear(conn, cid, worn, station=rec.get("station"),
                      descriptor=rec.get("descriptor"), tag=tag,
                      band=rec.get("band"), minted=True)
    return {"ok": True, "minted": made, "already": False, "kept": home}


def plain_prefix(cid):
    """The item-id prefix of a soul's plain riding set (OV.roll_plain_set)."""
    return f"gar_{cid}_{OV.PLAIN_TAG}_"


def seed_plain_set(conn, cid):
    """NEW WORLDS (Living Inn, "going plainly", the user 2026-10-04): give this
    soul ONE plain riding set of common cloth (OV.roll_plain_set), NOT worn.

    It is kept CARRIED on the soul's person, never in a chest: the reach law
    (db/dressing.reach) lets a soul put on only what is on their back, on
    their person, in a present page's roll, or in the chest of the room they
    stand in — a set left in a chest at the keep could not be put on at an
    inn. Carried, the Dress chip reaches it anywhere.

    Idempotent (the ids are fixed; one that exists is not minted twice), and
    independent of the lazy wardrobe: the ids are not the roll's, so the
    ordinary mint (ensure) later makes the rest and leaves these alone. The
    dead and the unknown are never seeded; and it reads no bed (a lord at
    world generation has none yet, and wardrobe_home would run the sleep
    assignment). No DDL. Called once, at world
    generation, for the lord; an old world is not repaired (the reroll
    policy). Returns {ok, minted, ids, reason?}."""
    if not _ready(conn):
        return {"ok": False, "minted": 0, "ids": [], "reason": "no outfit/blob columns"}
    soul = outfit_store.soul_of(conn, cid)
    if not soul:
        return {"ok": False, "minted": 0, "ids": [], "reason": "no such soul"}
    if outfit_store.has_column(conn, "Character", "is_dead"):
        res = conn.execute("MATCH (c:Character {id: $id}) "
                           "RETURN coalesce(c.is_dead, false)", {"id": cid})
        if res.has_next() and res.get_next()[0]:
            return {"ok": False, "minted": 0, "ids": [], "reason": "dead"}
    plain = OV.roll_plain_set(soul)
    ids = [inst["item_id"] for inst in plain.values() if inst.get("item_id")]
    have = _existing(conn, ids)
    made = 0
    for inst in plain.values():
        iid = inst.get("item_id")
        if not iid or iid in have:
            continue
        _create(conn, cid, inst, outfit_store.CARRIED, cid)
        made += 1
    return {"ok": True, "minted": made, "ids": sorted(ids)}


def plain_wish(conn, cid):
    """The {slot: item_id | None} a Dress deed needs to GO PLAINLY: the plain
    set's garment in each place it has one, and every other place the soul has
    something on taken off (a rich piece left in a place the deed does not name
    stays on his back, and claimed_station reads the richest thing worn). Hand
    it to dressing.enact(conn, cid, "dress", wish) — the chip's `worn` map and
    POST /api/wardrobe/dress take the same shape. Empty when the soul has no
    plain set."""
    res = conn.execute("MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
                       "WHERE i.id STARTS WITH $p RETURN i.id, i.blob ORDER BY i.id",
                       {"c": cid, "p": plain_prefix(cid)})
    wish = {}
    while res.has_next():
        iid, raw = res.get_next()
        try:
            slot = (json.loads(raw) if raw else {}).get("values", {}).get("slot")
        except (TypeError, ValueError, AttributeError):
            slot = None
        if slot:
            wish[slot] = iid
    if not wish:
        return {}
    for slot in (outfit_store.load_outfit(conn, cid) or {}).get("worn") or {}:
        wish.setdefault(slot, None)
    return wish


def _blob_of(conn, iid):
    res = conn.execute("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": iid})
    if not res.has_next():
        return None
    raw = res.get_next()[0]
    try:
        b = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        return None
    return b if isinstance(b, dict) else None


def _set_blob(conn, iid, blob):
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                 {"i": iid, "b": json.dumps(blob)})


def sync_worn(conn, cid, old_worn, new_worn, off_kept=None):
    """The items follow the body once a wardrobe is minted (called by
    outfit_store.wear). Newly worn garments are marked worn on this wearer —
    minted and owned by the wearer if no such item exists yet; garments
    taken off go back to the wearer's chest (or stay carried when there is
    none). The hook phase 2's Dress / Undress / Dress again stands on.
    `off_kept` overrides where the taken-off garments go (a room id, or
    CARRIED: kept on the wearer's person — undress, or a change away from
    the chest)."""
    new_ids = {i.get("item_id"): i for i in (new_worn or {}).values()
               if i and i.get("item_id")}
    old_ids = {i.get("item_id") for i in (old_worn or {}).values()
               if i and i.get("item_id")}
    have = _existing(conn, list(new_ids) + list(old_ids))
    for iid, inst in new_ids.items():
        if iid in have:
            b = _blob_of(conn, iid)
            if b is not None and outfit_store.is_garment(b):
                if isinstance(b.get("in_station"), dict):
                    try:
                        from db import room_items as _ri_sw
                        _ri_sw._cancel_station_job(conn, b, iid)
                    except Exception:
                        pass
                b["kept"], b["carrier"] = outfit_store.WORN, cid
                b.pop("placed", None)
                b.pop("in_station", None)
                _set_blob(conn, iid, b)
        else:
            _create(conn, cid, inst, outfit_store.WORN, cid)
    off = [iid for iid in old_ids if iid not in new_ids and iid in have]
    if not off:
        return
    home = (off_kept or outfit_store.wardrobe_home(conn, cid)
            or outfit_store.CARRIED)
    for iid in off:
        b = _blob_of(conn, iid)
        if b is None or not outfit_store.is_garment(b):
            continue
        if b.get("kept") == outfit_store.WORN:
            b["kept"] = home
            b["carrier"] = cid if home == outfit_store.CARRIED else None
            b.pop("in_station", None)
            _set_blob(conn, iid, b)


def worn_item_ids(conn, cid):
    """The item ids of what this soul has on (from Character.outfit)."""
    rec = outfit_store.load_outfit(conn, cid) or {}
    return sorted({i.get("item_id") for i in (rec.get("worn") or {}).values()
                   if i and i.get("item_id")})


# ---------------------------------------------------------------------------
# Persistent garment stains & hearth disposal (Predators & Shadows)
# ---------------------------------------------------------------------------

def _parse_blob(raw):
    try:
        b = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        return None
    return b if isinstance(b, dict) else None


def _owned_blobs(conn, cid):
    """{item_id: blob} for every garment owned by `cid`, sorted by id."""
    out = {}
    res = conn.execute(
        "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
        "WHERE coalesce(i.blob, '') STARTS WITH $p RETURN i.id, i.blob ORDER BY i.id",
        {"c": cid, "p": outfit_store.GARMENT_PREFIX})
    while res.has_next():
        iid, raw = res.get_next()
        b = _parse_blob(raw)
        if b is not None and outfit_store.is_garment(b):
            out[iid] = b
    return out


def _sync_outfit_items(conn, cid, rec, item_ids, *, drop=False):
    """Mirror stain removal (`drop=False`) or item removal (`drop=True`) onto
    Character.outfit's `worn` and `last` through outfit_store.wear."""
    if not rec or not item_ids:
        return
    ids = set(item_ids)

    def _clean(mapping):
        out, chg = {}, False
        for s, i in (mapping or {}).items():
            if not i:
                continue
            inst = dict(i)
            if inst.get("item_id") in ids:
                if drop:
                    chg = True
                    continue
                if "stain" in inst:
                    inst.pop("stain", None)
                    chg = True
            out[s] = inst
        return out, chg

    new_worn, changed = _clean(rec.get("worn") if isinstance(rec.get("worn"), dict) else {})
    new_last = outfit_store._UNSET
    if isinstance(rec.get("last"), dict):
        cl, lchg = _clean(rec["last"])
        if lchg:
            changed, new_last = True, cl or None
    if changed:
        outfit_store.wear(
            conn, cid, new_worn, station=rec.get("station"),
            descriptor=(None if drop else rec.get("descriptor")),
            tag=rec.get("tag"), band=rec.get("band"), last=new_last,
            off_kept=(outfit_store.CARRIED if drop else None))


def stain_worn_garment(conn, cid, kind, now_min, *, slots=("outer", "body"),
                       clothed_only=True):
    """Stamp a persistent stain (`blood` or `intimacy`) onto the first matching
    worn garment of `cid` in ItemNode.blob (mirrored on Character.outfit).
    Mints worn garments if needed; skips if naked (or for `intimacy` without
    body/outer/under). Returns stained `item_id` or None."""
    kind = str(kind or "").strip().lower()
    if not cid or kind not in VALID_STAIN_KINDS or not _ready(conn):
        return None
    rec = outfit_store.load_outfit(conn, cid)
    if rec is None:
        ensure(conn, cid)
        rec = outfit_store.load_outfit(conn, cid)
    if not rec or not isinstance(rec.get("worn"), dict) or not rec["worn"]:
        return None
    if not rec.get("minted"):
        ensure(conn, cid)
        rec = outfit_store.load_outfit(conn, cid) or rec
    worn = rec.get("worn") or {}
    need = _INTIMACY_CLOTHE_SLOTS if kind == "intimacy" else _CLOTHE_SLOTS
    if clothed_only and not any(s in worn for s in need):
        return None
    order = []
    for s in (slots or ()):
        for x in (("shirt", "smallclothes") if s == "under" else (s,)):
            if x and x not in order:
                order.append(x)
    if tuple(slots) == ("outer", "body"):
        order.extend(s for s in need if s not in order)
    target_slot = None
    for s in order:
        inst = worn.get(s)
        if not inst or not inst.get("item_id"):
            continue
        if kind == "intimacy":
            cur = (_blob_of(conn, inst["item_id"]) or {}).get("stain") or inst.get("stain")
            if isinstance(cur, dict) and cur.get("kind") == "blood":
                continue
        target_slot = s
        break
    if not target_slot:
        return None
    inst = dict(worn[target_slot])
    iid = inst["item_id"]
    stain_obj = {"kind": kind, "at_min": int(now_min or 0), "owner_cid": str(cid)}
    b = _blob_of(conn, iid)
    if b is None:
        _create(conn, cid, inst, outfit_store.WORN, cid)
        b = _blob_of(conn, iid)
    if not isinstance(b, dict) or not outfit_store.is_garment(b):
        return None
    b["stain"] = stain_obj
    _set_blob(conn, iid, b)
    new_worn = {s: dict(i) for s, i in worn.items() if i}
    new_worn[target_slot]["stain"] = dict(stain_obj)
    outfit_store.wear(conn, cid, new_worn, station=rec.get("station"),
                      descriptor=rec.get("descriptor"), tag=rec.get("tag"),
                      band=rec.get("band"))
    return iid


def worn_stains(conn, cid):
    """List of {"item_id", "slot", "name", "kind", "at_min"} for currently
    worn stained garments of `cid`, in catalogue slot order."""
    worn = ((outfit_store.load_outfit(conn, cid) or {}).get("worn") or {}
            if cid and outfit_store.outfit_ready(conn) else {})
    if not worn:
        return []
    ids = list(dict.fromkeys(i["item_id"] for i in worn.values()
                             if isinstance(i, dict) and i.get("item_id")))
    meta = {}
    if ids and outfit_store.has_column(conn, "ItemNode", "blob"):
        res = conn.execute(
            "MATCH (i:ItemNode) WHERE i.id IN $ids RETURN i.id, i.name, i.blob",
            {"ids": ids})
        while res.has_next():
            iid, name, raw = res.get_next()
            meta[iid] = (name or "", _parse_blob(raw) or {})
    out = []
    for slot in OC.SLOTS:
        inst = worn.get(slot)
        if not isinstance(inst, dict):
            continue
        iid = inst.get("item_id") or ""
        iname, st = ((meta[iid][0], meta[iid][1].get("stain")) if iid in meta
                     else ("", inst.get("stain")))
        if isinstance(st, dict) and st.get("kind") in VALID_STAIN_KINDS:
            out.append({"item_id": iid, "slot": slot,
                        "name": iname or _item_name(inst),
                        "kind": st["kind"], "at_min": int(st.get("at_min") or 0)})
    return out


def carried_stains(conn, cid):
    """List of {"item_id", "slot", "name", "kind", "at_min"} for stained
    garments carried in pack/hands (not currently worn) by `cid`."""
    if not cid or not _ready(conn):
        return []
    worn = (outfit_store.load_outfit(conn, cid) or {}).get("worn") or {}
    worn_ids = {i.get("item_id") for i in worn.values()
                if isinstance(i, dict) and i.get("item_id")}
    out = []
    res = conn.execute(
        "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
        "RETURN i.id, i.name, i.blob ORDER BY i.id", {"c": cid})
    while res.has_next():
        iid, iname, raw = res.get_next()
        if iid in worn_ids:
            continue
        b = _parse_blob(raw)
        if not b or not outfit_store.is_garment(b):
            continue
        if b.get("kept") != outfit_store.CARRIED or b.get("carrier") not in (None, "", cid):
            continue
        st = b.get("stain")
        if isinstance(st, dict) and st.get("kind") in VALID_STAIN_KINDS:
            vals = b.get("values") or {}
            out.append({"item_id": iid, "slot": str(vals.get("slot") or ""),
                        "name": iname or _item_name(vals),
                        "kind": st["kind"], "at_min": int(st.get("at_min") or 0)})
    return out


def all_stains(conn, cid):
    """Combined worn + carried stained garments of `cid`, deduped by item_id."""
    worn = worn_stains(conn, cid)
    seen = {s["item_id"] for s in worn if s.get("item_id")}
    return worn + [s for s in carried_stains(conn, cid) if s.get("item_id") not in seen]


import re as _re_wd
_WASH_STATION_RE = _re_wd.compile(
    r"wash ?tub|quench ?tub|laundry|well|washbasin|cistern|stream|brook|river|bath|fountain|pond|moat",
    _re_wd.I,
)
_HEARTH_STATION_RE = _re_wd.compile(
    r"hearth|fireplace|fire ?pit|brazier|oven|furnace|forge|stove|kitchen|camp",
    _re_wd.I,
)
_WATER_ROLES = frozenset({"laundry", "bathhouse", "well_chamber", "kitchen",
                          "washhouse", "courtyard", "inner_court", "gardens"})
_HEARTH_ROLES = frozenset({"kitchen", "bakehouse", "smithy", "forge",
                           "brewhouse", "camp", "great_hall", "hall"})


def _room_station_check(conn, room_id, name_re, roles, kinds, *, outdoor_ok=False):
    if conn is None or not room_id:
        return True
    try:
        res = conn.execute(
            "MATCH (l:LocationNode {id: $id}) RETURN l.type, l.name, l.blob",
            {"id": room_id})
        if not res.has_next():
            return False
        ltype, lname, lblob = res.get_next()
    except Exception:
        return False
    ltype = str(ltype or "")
    lname = str(lname or "")
    if ltype != "Room":
        if outdoor_ok:
            return True
        if name_re.search(lname):
            return True
    try:
        b = json.loads(lblob) if isinstance(lblob, str) and lblob else (lblob or {})
    except (TypeError, ValueError):
        b = {}
    role = str((b.get("room_role") if isinstance(b, dict) else "") or "").lower()
    if role in roles or name_re.search(lname):
        return True
    try:
        import act_engine as _ae_wd
        for a in (_ae_wd.affordances_for(conn, room_id) or {}).get("assets") or ():
            if str(a.get("kind") or "").lower() in kinds or name_re.search(str(a.get("name") or "")):
                return True
    except Exception:
        pass
    return False


def room_has_water(conn, room_id):
    """True when `room_id` has a water source (tub/well/bath/laundry/outdoors)."""
    return _room_station_check(conn, room_id, _WASH_STATION_RE, _WATER_ROLES,
                               {"bath"}, outdoor_ok=True)


def room_has_hearth(conn, room_id):
    """True when `room_id` has a hearth, fireplace, oven, brazier, or camp fire."""
    return _room_station_check(conn, room_id, _HEARTH_STATION_RE, _HEARTH_ROLES,
                               {"warm"}, outdoor_ok=False)


def stain_prompt_line(conn, cid, *, observer_level="lit", is_self=False,
                      subject_name=None):
    """One short volatile prompt sentence for worn garment stains, or '' when
    none or when an observer is in 'dark'/'pitch' light."""
    if not is_self and str(observer_level or "").lower() in ("dark", "pitch"):
        return ""
    stains = worn_stains(conn, cid)
    if not stains:
        return ""
    blood = [s for s in stains if s["kind"] == "blood"]
    who = f"{str(subject_name).strip()}'s" if (not is_self and subject_name and str(subject_name).strip()) else "their"
    if blood:
        if not is_self:
            return f"There is fresh blood on {who} cuffs and collar."
        return ("Your outer garment bears fresh bloodstains."
                if any(s["slot"] == "outer" for s in blood)
                else "Your clothes bear fresh bloodstains.")
    if is_self:
        return "Your clothes are rumpled and soiled."
    return (f"{who[0].upper() + who[1:]} clothing is rumpled and soiled."
            if who == "their" else f"{who} clothing is rumpled and soiled.")


def wash_garments(conn, cid, item_ids=None, now_min=0):
    """Clear `stain` from specified or all worn/carried stained garments owned
    (or currently worn) by `cid`. Returns washed `item_ids`."""
    if not cid or not _ready(conn):
        return []
    want = (({item_ids} if isinstance(item_ids, str) else set(item_ids))
            if item_ids is not None else None)
    cands = _owned_blobs(conn, cid)
    rec = outfit_store.load_outfit(conn, cid) or {}
    worn_ids = {i.get("item_id") for i in (rec.get("worn") or {}).values()
                if isinstance(i, dict) and i.get("item_id")}
    for iid in worn_ids - set(cands):
        b = _blob_of(conn, iid)
        if isinstance(b, dict) and outfit_store.is_garment(b):
            cands[iid] = b
    washed = []
    for iid in sorted(cands):
        b = cands[iid]
        if not b.get("stain"):
            continue
        if want is not None and iid not in want:
            continue
        on_person = (iid in worn_ids
                     or (b.get("kept") == outfit_store.WORN and b.get("carrier") in (None, "", cid))
                     or (b.get("kept") == outfit_store.CARRIED and b.get("carrier") in (None, "", cid)))
        if not on_person:
            continue
        b.pop("stain", None)
        if int(now_min or 0) > 0:
            b["washed_day"] = max(1, int(now_min) // 1440)
        _set_blob(conn, iid, b)
        washed.append(iid)
    _sync_outfit_items(conn, cid, rec, washed, drop=False)
    return washed


def burn_garment(conn, cid, item_id, now_min=0):
    """Destroy an owned garment in a hearth: strips from worn/last via
    outfit_store.wear if worn, deletes directed OWNS_ITEM edge + ItemNode, and
    refuses to burn an essential garment when it is the soul's sole piece of
    clothing. Returns {ok, item_id, name} or {ok: False, reason}."""
    if not cid or not item_id or not _ready(conn):
        return {"ok": False, "reason": "not_ready"}
    rec = outfit_store.load_outfit(conn, cid) or {}
    if rec and not rec.get("minted") and item_id in worn_item_ids(conn, cid):
        ensure(conn, cid)
        rec = outfit_store.load_outfit(conn, cid) or rec
    res = conn.execute(
        "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
        "RETURN i.name, i.blob", {"c": cid, "i": item_id})
    if not res.has_next():
        return {"ok": False, "reason": "not_owned"}
    iname, raw = res.get_next()
    b = _parse_blob(raw)
    if b is None or not outfit_store.is_garment(b):
        return {"ok": False, "reason": "not_a_garment"}
    if b.get("kept") == outfit_store.WORN and b.get("carrier") not in (None, "", cid):
        return {"ok": False, "reason": "worn_by_another"}
    worn_ids = set(worn_item_ids(conn, cid))
    on_person = (item_id in worn_ids
                 or (b.get("kept") in (outfit_store.WORN, outfit_store.CARRIED)
                     and b.get("carrier") in (None, "", cid)))
    if not on_person:
        return {"ok": False, "reason": "not_carried"}
    vals = b.get("values") or {}
    if (OC.CATALOGUE.get(vals.get("g")) or {}).get("essential"):
        clothed = sum(1 for ob in _owned_blobs(conn, cid).values()
                      if (ob.get("values") or {}).get("slot") not in _NON_GARMENT_SLOTS)
        if clothed <= 1:
            return {"ok": False, "reason": "sole_garment"}
    if isinstance(b.get("in_station"), dict):
        try:
            from db import room_items as _ri_bn
            _ri_bn._cancel_station_job(conn, b, item_id)
        except Exception:
            pass
    _sync_outfit_items(conn, cid, rec, [item_id], drop=True)
    conn.execute("MATCH (c:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r",
                 {"i": item_id})
    try:
        conn.execute("MATCH (i:ItemNode {id: $i})-[r:ITEM_AT]->(:LocationNode) DELETE r",
                     {"i": item_id})
    except Exception:
        pass
    conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": item_id})
    return {"ok": True, "item_id": item_id,
            "name": (iname or _item_name(vals) or "garment").strip()}
