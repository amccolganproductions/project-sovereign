"""Winter coat — seasonal outerwear in every wardrobe, optional auto-dress on
stepping outside into cold weather, and a compact cold-air dialogue note.

No gameplay penalties (needs, health, stress, illness untouched).
- Every living non-infant character owns a deterministic `winter_coat` garment
  (`slot="outer"`, `g="winter_coat"`), minted inside `wardrobe.ensure` (as a
  `_spare_` item) or lazily via `ensure_winter_coat` on older saves.
- When crossing indoor <-> outdoor (`vampire_sun.open_sky`), characters put on
  their winter coat if outdoor county temperature <= `COLD_TEMP_C` and they
  are not already wearing an `outer` garment, and slip it off into
  `kept="carried"` when coming back inside (only if auto-dress put it on).
- Players can turn auto-dressing off via Settings (`POST /api/wardrobe/auto_coat`,
  process-wide switch like `line_editor.ENABLED`).
- In cold weather outdoors without an `outer` garment, `cold_prompt_note()`
  adds one short factual sentence on the volatile `user_prompt` side (never
  touching the cached `system_prompt`).
"""
from __future__ import annotations

import json
import random

from db import outfit_catalogue as OC
from db import outfit_store
from db import outfit_values as OV

WINTER_COAT_GID = "winter_coat"
WINTER_COAT_SUFFIX = "_spare_outer_winter"
COLD_TEMP_C = 8.0

# Process-wide settings switch for the player (default ON; client pushes its
# saved setting on first pulse and on toggle, mirroring line_editor.ENABLED).
AUTO_DRESS_ENABLED = True


def auto_dress_enabled() -> bool:
    return bool(AUTO_DRESS_ENABLED)


def set_auto_dress(on) -> bool:
    global AUTO_DRESS_ENABLED
    AUTO_DRESS_ENABLED = bool(on)
    print(f"[winter_coat] auto-dress {'on' if AUTO_DRESS_ENABLED else 'off'} (settings)")
    return AUTO_DRESS_ENABLED


def roll_winter_coat_spare(soul, existing_items, tag):
    """Guarantee every living non-homeless child/youth/adult owns at least one
    `winter_coat`. Deterministic on its own RNG stream (`wardrobe:winter_coat:{cid}`)
    so no other wardrobe roll shifts. `item_id` carries `_spare_` for probe parity."""
    if not soul or soul.get("homeless") or OV.age_band(soul.get("age")) == "infant":
        return []
    if any((i or {}).get("g") == WINTER_COAT_GID for i in (existing_items or ())):
        return []
    ctx = OV._context(soul)
    cid = ctx["cid"]
    rng = random.Random(f"wardrobe:winter_coat:{cid}")
    ctx["cut_rng"] = random.Random(f"wardrobe:winter_coat:cut:{cid}")
    ctx["fit_rng"] = random.Random(f"wardrobe:winter_coat:fit:{cid}")
    allow_trim = ctx["primary"] != "clergy"
    inst = OV.roll_instance(rng, WINTER_COAT_GID, ctx, allow_trim=allow_trim)
    if inst is None:
        inst = OV.roll_instance(rng, WINTER_COAT_GID, ctx, allow_trim=False)
    if inst is None:
        return []
    inst["item_id"] = f"gar_{cid}_{tag}{WINTER_COAT_SUFFIX}"
    return [inst]


def _owned_winter_coats(conn, cid):
    """Return owned `winter_coat` ItemNodes as dicts `{item_id, inst, blob}`."""
    res = conn.execute(
        "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
        "WHERE i.blob STARTS WITH $pref "
        "RETURN i.id, i.blob ORDER BY i.id",
        {"c": cid, "pref": outfit_store.GARMENT_PREFIX},
    )
    out = []
    while res.has_next():
        iid, raw = res.get_next()
        try:
            b = json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            continue
        vals = b.get("values") if isinstance(b, dict) else None
        if isinstance(vals, dict) and vals.get("g") == WINTER_COAT_GID:
            inst = dict(vals)
            inst["item_id"] = iid
            if isinstance(b.get("stain"), dict):
                inst["stain"] = b["stain"]
            if b.get("hood_up") is not None:
                inst["hood_up"] = bool(b["hood_up"])
            out.append({"item_id": iid, "inst": inst, "blob": b})
    return out


def _is_dead(conn, cid) -> bool:
    if not outfit_store.has_column(conn, "Character", "is_dead"):
        return False
    res = conn.execute(
        "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false)",
        {"id": cid},
    )
    return bool(res.has_next() and res.get_next()[0])


def ensure_winter_coat(conn, cid, *, kept_default=None):
    """Idempotently ensure a living non-infant soul owns a `winter_coat` item.
    Returns `(entry_dict, minted_now)` or `(None, False)`."""
    from db import wardrobe
    if not conn or not cid or not wardrobe._ready(conn):
        return None, False
    if _is_dead(conn, cid):
        return None, False
    existing = _owned_winter_coats(conn, cid)
    if existing:
        return _pick_best_coat(existing, cid), False
    rec = outfit_store.load_outfit(conn, cid)
    if not rec or not isinstance(rec.get("worn"), dict):
        outfit_store.ensure_dressed(conn, cid)
        rec = outfit_store.load_outfit(conn, cid)
        if not rec:
            return None, False
    if not rec.get("minted"):
        wardrobe.ensure(conn, cid)
        existing = _owned_winter_coats(conn, cid)
        return (_pick_best_coat(existing, cid), bool(existing))
    soul = outfit_store.soul_of(conn, cid)
    if not soul or OV.age_band(soul.get("age")) == "infant":
        return None, False
    tag = rec.get("tag") or OV._tag_of(rec.get("worn") or {}) or OV.age_band(soul.get("age"))
    spares = roll_winter_coat_spare(soul, [], tag)
    if not spares:
        return None, False
    inst = spares[0]
    iid = inst["item_id"]
    if iid not in wardrobe._existing(conn, [iid]):
        kept = kept_default or outfit_store.wardrobe_home(conn, cid) or outfit_store.CARRIED
        carrier = cid if kept == outfit_store.CARRIED else None
        wardrobe._create(conn, cid, inst, kept, carrier)
    existing = _owned_winter_coats(conn, cid)
    return (_pick_best_coat(existing, cid), True) if existing else (None, False)


def _coat_usable(entry, cid) -> bool:
    b = entry.get("blob") or {}
    if b.get("in_wash") or isinstance(b.get("placed"), dict):
        return False
    kept = b.get("kept")
    carrier = b.get("carrier")
    if kept == outfit_store.WORN and carrier not in (None, cid):
        return False
    return True


def _pick_best_coat(entries, cid):
    def _rank(e):
        b = e.get("blob") or {}
        usable = 0 if _coat_usable(e, cid) else 1
        kept = b.get("kept")
        pref = 0 if kept == outfit_store.CARRIED else (1 if kept == outfit_store.WORN else 2)
        return (usable, pref, e["item_id"])
    return min(entries, key=_rank)


def temp_at_node(conn, node_id, now_min=None):
    """County temperature (deg C) at `node_id`, or None if unavailable."""
    if not conn or not node_id:
        return None
    try:
        from db import weather
        w = weather.weather_at(conn, node_id=node_id, minute=now_min)
        t = (w or {}).get("temp")
        return float(t) if t is not None else None
    except Exception:
        return None


def has_outer_garment(conn, cid, *, rec=None) -> bool:
    r = rec if isinstance(rec, dict) else (outfit_store.load_outfit(conn, cid) or {})
    worn = r.get("worn") if isinstance(r.get("worn"), dict) else {}
    return bool(worn.get("outer"))


def on_move(conn, cid, old_node, new_node, *, is_player=False, now_min=None):
    """Handle indoor <-> outdoor winter coat auto-dressing on a room crossing.
    Returns `{changed: True, action: 'put_on'|'took_off', item_id}` or None."""
    if not conn or not cid or not old_node or not new_node or old_node == new_node:
        return None
    try:
        from db import vampire_sun
        was_out = bool(vampire_sun.open_sky(conn, old_node))
        now_out = bool(vampire_sun.open_sky(conn, new_node))
        if was_out == now_out:
            return None
        if is_player and not auto_dress_enabled():
            return None
        if not outfit_store.outfit_ready(conn) or _is_dead(conn, cid):
            return None
        from db import dressing
        if dressing._in_hold(cid):
            return None
        rec = outfit_store.load_outfit(conn, cid)
        if not rec or not isinstance(rec.get("worn"), dict):
            return None
        worn = {s: dict(i) for s, i in rec["worn"].items() if i}
        if not worn:
            # Never auto-dress a naked/stripped character.
            return None

        if not was_out and now_out:
            if worn.get("outer"):
                return None
            temp = temp_at_node(conn, new_node, now_min=now_min)
            if temp is None or temp > COLD_TEMP_C:
                return None
            entry, _ = ensure_winter_coat(conn, cid, kept_default=outfit_store.CARRIED)
            if not entry or not _coat_usable(entry, cid):
                return None
            inst = dict(entry["inst"])
            iid = inst["item_id"]
            worn["outer"] = inst
            outfit_store.wear(
                conn, cid, worn,
                station=rec.get("station"),
                tag=rec.get("tag"),
                band=rec.get("band"),
                off_kept=outfit_store.CARRIED,
                auto_coat=iid,
            )
            return {"changed": True, "action": "put_on", "item_id": iid, "temp": temp}

        # Coming back indoors: slip off ONLY the coat auto-dress put on,
        # keeping it carried on the person (never flying it to a far chest).
        auto_id = rec.get("auto_coat")
        cur_outer = worn.get("outer")
        if auto_id and cur_outer and cur_outer.get("item_id") == auto_id:
            worn.pop("outer", None)
            outfit_store.wear(
                conn, cid, worn,
                station=rec.get("station"),
                tag=rec.get("tag"),
                band=rec.get("band"),
                off_kept=outfit_store.CARRIED,
                auto_coat=None,
            )
            return {"changed": True, "action": "took_off", "item_id": auto_id}
    except Exception as exc:
        print(f"[winter_coat] move hook skipped for {cid}: {exc}")
    return None


def cold_prompt_note(conn, speaker_cid, room_id, now_min=None, *,
                     player_cid=None, player_label=None, dark=False,
                     speaker_rec=None) -> str:
    """One short factual volatile prompt sentence when outdoors in cold weather
    without a winter coat or cloak. Empty string indoors, in warm weather, or
    when everyone relevant wears an outer garment."""
    if not conn or not speaker_cid or not room_id:
        return ""
    try:
        from db import vampire_sun
        if not vampire_sun.open_sky(conn, room_id):
            return ""
        temp = temp_at_node(conn, room_id, now_min=now_min)
        if temp is None or temp > COLD_TEMP_C:
            return ""
        spk_cold = not has_outer_garment(conn, speaker_cid, rec=speaker_rec)
        pl_cold = bool(
            player_cid and player_cid != speaker_cid and not dark
            and not has_outer_garment(conn, player_cid)
        )
        if not spk_cold and not pl_cold:
            return ""
        t_int = int(round(temp))
        pl_lab = (player_label or "the one before you").strip()
        if spk_cold and pl_cold:
            return (f"It is cold outdoors ({t_int}°C); neither you nor "
                    f"{pl_lab} has a winter coat or cloak on.\n")
        if spk_cold:
            return f"It is cold outdoors ({t_int}°C), and you have no winter coat or cloak on.\n"
        return f"It is cold outdoors ({t_int}°C), and {pl_lab} has no winter coat or cloak on.\n"
    except Exception as exc:
        print(f"[winter_coat] cold prompt note skipped: {exc}")
        return ""
