"""Dressing — what a soul can put on NOW, and the three deeds that change it
(clothes-values epic, phase 2; docs/clothes_values_plan.md, "The wardrobe UI").

REACH is decided HERE and nowhere else. Every garment a soul OWNS is tagged:

    worn      on their back (the Character.outfit worn set)
    carried   kept "carried", carrier = them (on their person)
    here      kept in the room they stand in (their chest)
    packed    kept "carried" by a page or valet OF THEIRS (serves_cid) who
              stands in the same room — selectable
    away      anything else: packed with an absent page, at home while they
              are elsewhere, worn by another — listed, never selectable

The three deeds (the player's Dress / Undress / Dress again chips and
endpoints, the NPC's `dress` / `undress` acts) all come through `dress()`,
`undress()` and `redress()` below, and those write ONLY through
outfit_store.wear() (the one writer) — whose sync_worn moves the items.

    dress     {slot: item_id | None}: an item id puts that garment on in its
              slot, None takes that slot off; a slot not named is left as it
              is. Every id must be one of this soul's SELECTABLE garments.
    undress   everything off: the worn items become kept "carried" by the
              wearer, and outfit.last = the set taken off.
    redress   puts `last` back on, for the items still within reach.

What comes off in a dress or a redress goes to the chest when the soul
stands in the chest's room, else it stays carried: a cloak taken off in the
hall does not fly home.

An UNMINTED soul (the lazy wardrobe, db/wardrobe.py) is reached virtually —
`reach(..., mint=False)` rolls the same deterministic wardrobe the mint would
create, and reads its home WITHOUT running the sleep assignment — so building
an NPC's deed menu never mutates the world. The deeds themselves mint first
(wardrobe.ensure) and then validate against the real items.
"""
import json

from db import outfit_catalogue as OC
from db import outfit_store
from db import outfit_values as OV

WORN = "worn"
CARRIED = "carried"
HERE = "here"
PACKED = "packed"
AWAY = "away"
SELECTABLE = frozenset({WORN, CARRIED, HERE, PACKED})

# The picker's PLACES (UI only — slot ids unchanged). Belt and gear groups
# four 1:1 slots; every other place is one slot.
# UI COPY — orchestrator owns wording (labels from the plan; the one-line
# explanations are placeholders).
PLACES = (
    ("shirt", "Shirt or shift", ("shirt",),
     "The linen next to the skin."),
    ("smallclothes", "Underwear", ("smallclothes",),
     "Worn beneath everything else."),
    ("body", "Main garment", ("body",),
     "The gown, tunic or robe the day is spent in."),
    ("armour", "Armour", ("armour",),
     "Mail or plate, worn over padding."),
    ("over", "Over the top", ("over",),
     "A surcoat, tabard or apron over the main garment."),
    ("outer", "Cloak or coat", ("outer",),
     "The outermost layer, against the weather."),
    ("head_under", "Cap or veil", ("head_under",),
     "A coif, cap or veil under anything worn on the head."),
    ("head", "Hat or hood", ("head",),
     "What is worn on top of the head."),
    ("legs", "Legs", ("legs",),
     "Hose or stockings."),
    ("limb_armour", "Leg armour", ("limb_armour",),
     "Harness for the limbs."),
    ("feet", "Shoes", ("feet",),
     "Shoes, boots or slippers."),
    ("gear", "Belt and gear", ("girdle", "blade", "purse", "hanging"),
     "The belt and what hangs from it."),
    # JEWELLERY (the jeweller, 2026-11-12): accessory slots that cover nothing. The two
    # ring slots hold any ring (outfit_catalogue.SLOT_ACCEPTS); the 3D figure draws none.
    ("jewellery", "Jewellery", ("circlet", "neck", "brooch", "wrist", "ring", "ring_2"),
     "Rings, a brooch, a chain, a circlet: worn with the clothes."),
)
# UI COPY — orchestrator owns wording (the sub-slots of Belt and gear).
SLOT_LABEL = {"girdle": "Belt", "blade": "Blade", "purse": "Purse",
              "hanging": "Hanging at the belt",
              "circlet": "Circlet", "neck": "Neck", "brooch": "Brooch",
              "wrist": "Wrist", "ring": "Ring", "ring_2": "Second ring"}
PLACE_OF_SLOT = {s: key for key, _label, slots, _x in PLACES for s in slots}
_PLACE_NAME = {key: label for key, label, _slots, _x in PLACES}


def place_label(slot):
    """The plain name of the place a garment is worn, lower-case, for the
    NPC's clothes line (deed_menu.menu_prompt_lines)."""
    name = SLOT_LABEL.get(slot) or _PLACE_NAME.get(PLACE_OF_SLOT.get(slot, slot)) or slot
    return name.lower()

# The silhouette's fill when a garment takes no dye (leather, mail, straw).
_FABRIC_HEX = {
    "leather": "#6b4a2f", "boiled leather": "#5a3b22", "mail": "#8c8f94",
    "plate": "#a9adb3", "fur": "#7a5f45", "linen": "#e3dac9",
    "canvas": "#b9ad92", "russet": "#7a5b45", "wool": "#8b8984",
    "fustian": "#a89b83", "worsted": "#6f6a60", "fine wool": "#5c5a55",
    "silk": "#b8a98c", "velvet": "#4a3a3a", "damask": "#8c7a5a",
    "samite": "#7a6a50", "cloth-of-gold": "#c9a227",
}
# a jewel's metal fills its silhouette (outfit_catalogue.METALS)
_FABRIC_HEX.update({k: v["hex"] for k, v in OC.METALS.items()})
_DEFAULT_HEX = "#8a7a5c"


# ---------------------------------------------------------------------------
# Words
# PROMPT TEXT — orchestrator owns wording. deed_line() rides the parley
# record (the history beat) and the box's `turn.deeds`; self_line() is the
# out-of-parley narration; refusal_line() the box's impossible verdict;
# soft_notes() and reach_label() are wardrobe UI copy. Neutral placeholders.
# ---------------------------------------------------------------------------

def deed_line(verb, name, clothing=None):
    """The dress / undress / redress deed, third person, a *beat*.
    `clothing` is the derived sentence after the deed (for a rewording that
    wants it; the placeholder does not use it)."""
    who = name or "Someone"
    if verb == "undress":
        return f"*{who} strips naked.*"
    if verb == "redress":
        return f"*{who} dresses again.*"
    return f"*{who} changes clothes.*"


def self_line(verb, clothing=None):
    """The same deed in the second person, for the player's own box outside
    a parley."""
    if verb == "undress":
        return "You strip naked."
    if verb == "redress":
        return "You dress again."
    return "You change your clothes."


def refusal_line(reason):
    """Why a dress deed could not be done (the box's impossible verdict)."""
    return {
        "away": "*That garment is not within reach.*",
        "foreign": "*That garment is not yours to put on.*",
        "place": "*That garment is not worn there.*",
        "clash": "*That does not sit with what is on the head.*",
        "nothing_worn": "*There is nothing to take off.*",
        "no_last": "*There is nothing to put back on.*",
        "not_ready": "*The wardrobe cannot be opened here.*",
    }.get(reason, "*Nothing comes of it.*")


def reach_label(tag, carrier_name=None, why=None):
    """The card's tag in the wardrobe."""
    if why == "in_wash":
        return "in the laundry"
    if tag == WORN:
        return "worn now"
    if tag == CARRIED:
        return "carried"
    if tag == HERE:
        return "on the floor" if why == "floor" else "in the chest"
    if tag == PACKED:
        return f"packed with {carrier_name}" if carrier_name else "packed"
    if why == "packed":
        return f"packed with {carrier_name}" if carrier_name else "packed away"
    if why == "worn_by":
        return "worn by another"
    if why == "floor":
        return "left elsewhere"
    return "at home"


# PROMPT TEXT — orchestrator owns wording. The RECOGNITION line (phase 3,
# review decision 5): one line per wearer in the speaker's body block, right
# after BODIES AROUND YOU. `wearer_label` is the wearer as the SPEAKER knows
# them; `phrases` are garment phrases without an article. The template's own
# "your" covers the first; each further garment gets its own "your":
#     "X is wearing your scarlet cotehardie and your gilt girdle."
def recognition_line(wearer_label, phrases):
    phrases = [p for p in (phrases or []) if p]
    if not phrases:
        return ""
    if len(phrases) == 1:
        phrase_list = phrases[0]
    else:
        phrase_list = ", your ".join(phrases[:-1]) + " and your " + phrases[-1]
    return f"{wearer_label} is wearing your {phrase_list}."


# PROMPT TEXT — orchestrator owns wording: how a player the speaker does not
# know is named in the recognition line — the body lines' own words.
UNKNOWN_PLAYER_LABEL = "the one before you"


# UI COPY — orchestrator owns wording (phase 3: the saddle-roll and someone
# else's chest). The mockup's approved lines where it had them; the rest are
# neutral placeholders. `kw` fills the {slots}.
_PHASE3_COPY = {
    # the saddle-roll (surface B)
    "roll_title": "{page}'s saddle-roll",
    "roll_count": "{n} of {cap}",
    "roll_note": ("What you wear travels with you anyway. The roll goes where "
                  "{page} goes: send {him} home, and it goes home with {him}."),
    "no_page": "No page or valet with you",
    # someone else's chest (surface D)
    "chest_title": "{owner} chest",
    "chest_open": "Open {owner} chest",
    "chest_sub": "{owner} chamber · not yours",
    "chest_warning": ("None of this is yours. Whatever you take is theft, and "
                      "if you are seen, it will be known."),
    "watch_one": "{names} stands here.",
    "watch_many": "{names} stand here.",
    "watch_none": "No one is watching.",
    "known_f": "she would know it anywhere",
    "known_m": "he would know it anywhere",
    "plain": "plain: it could be anyone's",
    "take_quiet": "You take it quietly: {item}.",
    "take_seen": "{seen} You take it anyway: {item}.",
    "shared_owner": "the shared",
    # refusals (pack / unpack / take)
    "no_page_here": "No page or valet stands with you.",
    "worn": "What you wear travels with you already.",
    "not_in_chest": "That garment is not in the chest here.",
    "full": "The saddle-roll will hold no more.",
    "not_packed": "That garment is not in the saddle-roll.",
    "not_at_chest": "Your chest is not here to put it back in.",
    "foreign": "That garment is not yours.",
    "not_a_chest": "There is no one else's chest here.",
    "not_here": "That garment is not in this chest.",
    "not_ready": "The chest cannot be opened here.",
}


def phase3_copy(key, **kw):
    """The phase-3 UI line for `key`, its {slots} filled."""
    text = _PHASE3_COPY.get(key, "")
    try:
        return text.format(**kw)
    except (KeyError, IndexError):
        return text


def _the(label, known):
    """A name as it stands mid-sentence: a known name as it is, a
    stranger's descriptor ('A handmaid') as 'the handmaid'."""
    lab = (label or "").strip() or "someone"
    if known:
        return lab
    low = lab[0].lower() + lab[1:]
    for art in ("an ", "a "):
        if low.startswith(art):
            return "the " + low[len(art):]
    return low


def possessive(label, known):
    """'Isabella's' for a name the lord knows; 'the handmaid's' for a
    stranger's descriptor ('A handmaid')."""
    lab = _the(label, known)
    return lab + ("'" if lab.endswith("s") else "'s")


def owners_possessive(owners):
    """The chest's owner(s) as one possessive: one owner by name, two
    joined, more the shared chest (placeholder)."""
    owners = list(owners or [])
    if len(owners) == 1:
        return possessive(owners[0]["label"], owners[0]["known"])
    if len(owners) == 2:
        return (f"{_the(owners[0]['label'], owners[0]['known'])} and "
                f"{possessive(owners[1]['label'], owners[1]['known'])}")
    return phase3_copy("shared_owner")


def _cap(text):
    return text[:1].upper() + text[1:] if text else text


def soft_notes(worn, gender=None):
    """Notes on an odd choice — NEVER a block. -> [{"kind", "text"}]."""
    worn = {s: v for s, v in (worn or {}).items()
            if v and v.get("g") in OC.CATALOGUE}
    notes = []
    sex = "f" if str(gender or "").strip().lower().startswith("f") else "m"
    for slot in OC.SLOTS:
        inst = worn.get(slot)
        if not inst:
            continue
        g_sex = OC.CATALOGUE[inst["g"]].get("sex")
        if g_sex in ("m", "f") and g_sex != sex:
            notes.append({"kind": "sex",
                          "text": ("Some of this is cut for a woman."
                                   if g_sex == "f" else
                                   "Some of this is cut for a man.")})
            break
    if "armour" in worn and "body" not in worn:
        notes.append({"kind": "armour",
                      "text": "Armour with nothing worn under it."})
    if worn and not any(s in worn for s in ("body", "armour", "over", "outer")):
        notes.append({"kind": "underwear",
                      "text": "Nothing on but underclothes."})
    return notes


# ---------------------------------------------------------------------------
# Reach
# ---------------------------------------------------------------------------

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def room_of(conn, cid, locations=None):
    """Where a soul stands: the LIVE map first (main.character_locations),
    else its LOCATED_IN edge."""
    if locations is None:
        import sys as _sys
        _m = _sys.modules.get("main") or _sys.modules.get("__main__")
        if _m is not None and getattr(_m, "conn", None) is conn:
            locations = getattr(_m, "character_locations", None)
    if locations:
        r = locations.get(cid)
        if r:
            return r
    rows = _rows(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                       "RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid})
    return rows[0][0] if rows else None


def servants_of(conn, cid):
    """{cid: name} of the living pages and valets bound to this soul."""
    if not outfit_store.has_column(conn, "Character", "serves_cid"):
        return {}
    dead = ("AND coalesce(p.is_dead, false) = false "
            if outfit_store.has_column(conn, "Character", "is_dead") else "")
    return {r[0]: r[1] for r in _rows(
        conn, "MATCH (p:Character) WHERE coalesce(p.serves_cid, '') = $id "
              f"{dead}RETURN p.id, p.name ORDER BY p.id", {"id": cid})}


def _home_readonly(conn, cid):
    """wardrobe_home WITHOUT the sleep assignment (a menu must not mutate):
    a guest's true bed, the SLEEPS_AT room, else home_id / LOCATED_IN, else
    CARRIED. None for the dead."""
    if outfit_store.has_column(conn, "Character", "is_dead"):
        dead = _rows(conn, "MATCH (c:Character {id: $id}) "
                           "RETURN coalesce(c.is_dead, false)", {"id": cid})
        if not dead or dead[0][0]:
            return None
    if outfit_store.has_column(conn, "GameState", "noble_visits"):
        raw = _rows(conn, "MATCH (g:GameState) RETURN g.noble_visits")
        try:
            visits = json.loads(raw[0][0]) if raw and raw[0][0] else []
        except (TypeError, ValueError):
            visits = []
        for v in visits if isinstance(visits, list) else []:
            home = ((v or {}).get("beds") or {}).get(cid)
            if home:
                return home
    if outfit_store.has_table(conn, "SLEEPS_AT"):
        bed = outfit_store._bed_of(conn, cid)
        if bed:
            return bed
    if outfit_store.has_column(conn, "Character", "home_id"):
        r = _rows(conn, "MATCH (c:Character {id: $id}) "
                        "RETURN coalesce(c.home_id, '')", {"id": cid})
        if r and r[0][0]:
            return r[0][0]
    loc = room_of(conn, cid)
    return loc or outfit_store.CARRIED


# The virtual wardrobe of an unminted soul, by (cid, tag, homeless): the roll
# is deterministic, and the minted items are the authority at the deed.
_VIRTUAL = {}
_VIRTUAL_MAX = 512


def _virtual_items(conn, cid, rec, home):
    tag = rec.get("tag") or OV._tag_of(rec.get("worn") or {})
    key = (cid, tag, rec.get("band"), home == outfit_store.CARRIED)
    if key in _VIRTUAL:
        return _VIRTUAL[key]
    soul = outfit_store.soul_of(conn, cid)
    if not soul:
        return []
    soul["homeless"] = home == outfit_store.CARRIED
    try:
        items = OV.roll_wardrobe(soul, worn=rec.get("worn") or {}, tag=tag)
    except Exception as exc:
        print(f"[dress] virtual wardrobe skipped for {cid}: {exc}")
        items = []
    if len(_VIRTUAL) >= _VIRTUAL_MAX:
        _VIRTUAL.clear()
    _VIRTUAL[key] = items
    return items


def _owned_garments(conn, cid):
    """[(item_id, blob dict)] of every garment this soul owns."""
    if not outfit_store.has_column(conn, "ItemNode", "blob"):
        return []
    out = []
    for iid, raw in _rows(conn, "MATCH (c:Character {id: $id})-[:OWNS_ITEM]->(i:ItemNode) "
                                "WHERE coalesce(i.blob, '') STARTS WITH $p "
                                "RETURN i.id, i.blob ORDER BY i.id",
                          {"id": cid, "p": outfit_store.GARMENT_PREFIX}):
        try:
            b = json.loads(raw) if raw else None
        except (TypeError, ValueError):
            b = None
        if isinstance(b, dict) and outfit_store.is_garment(b):
            out.append((iid, b))
    return out


def _carrier_at_hand(conn, room, carrier, c_room, locations):
    """Is a carrier (page/valet) at hand for a soul standing in `room`?
    Inside an earshot scope: `earshot.at_hand` (street: earshot + outside;
    room: same node). Outside any scope: same room indoors; outdoors on a
    street scene, also another node of the same outdoor ground (e.g. a drawn
    castle's bailey or an estate's hamlet, via `location_chain.with_each_other`)."""
    if not room or not c_room:
        return False
    from db import earshot
    locs = {**(locations or {}), carrier: c_room}
    if earshot.at_hand(room, carrier, locs):
        return True
    if earshot.street_of(room) is None:      # (w2+3 review M14: a room-mode scope still falls back)
        scene = earshot.scene_of(conn, room)
        if scene and earshot.on_scene(c_room, scene):
            from db import location_chain
            return location_chain.with_each_other(conn, c_room, room)
    return False


def reach(conn, cid, room_id=None, locations=None, mint=False):
    """Everything this soul owns (and wears), tagged by reach.

    -> {"ok", "minted", "room", "home", "worn": {slot: item_id},
        "last": {slot: instance} | None, "record": outfit record,
        "items": [{"item_id", "inst", "slot", "reach", "carrier",
                   "carrier_name", "why"}]}
    `mint` mints the wardrobe first (a deed, the wardrobe opened); without it
    an unminted soul is reached virtually and nothing is written."""
    if not outfit_store.outfit_ready(conn):
        return {"ok": False, "reason": "not_ready", "items": [], "worn": {}}
    if mint:
        try:
            from db import wardrobe
            wardrobe.ensure(conn, cid)
        except Exception as exc:
            print(f"[dress] mint skipped for {cid}: {exc}")
    rec = outfit_store.load_outfit(conn, cid) or {}
    worn = {s: dict(i) for s, i in (rec.get("worn") or {}).items() if i}
    worn_ids = {i.get("item_id"): s for s, i in worn.items() if i.get("item_id")}
    room = room_id or room_of(conn, cid, locations)
    minted = bool(rec.get("minted"))
    home = None
    servants = servants_of(conn, cid)
    items = []
    seen = set()

    def _tag(kept, carrier, blob=None):
        """-> (tag, why)."""
        in_st = (blob or {}).get("in_station") if isinstance(blob, dict) else None
        if isinstance(in_st, dict) and in_st.get("room") and kept == in_st["room"]:
            return (HERE, "in_wash") if (room and in_st["room"] == room) else (AWAY, "in_wash")
        pl = (blob or {}).get("placed") if isinstance(blob, dict) else None
        if isinstance(pl, dict) and pl.get("room") and kept == pl["room"]:
            return (HERE, "floor") if (room and pl["room"] == room) else (AWAY, "floor")
        if kept == outfit_store.WORN:
            if carrier in (None, "", cid):
                return CARRIED, None
            return AWAY, "worn_by"
        if kept == outfit_store.CARRIED:
            if carrier in (None, "", cid):
                return CARRIED, None
            if carrier in servants:
                c_room = room_of(conn, carrier, locations)
                if _carrier_at_hand(conn, room, carrier, c_room, locations):
                    return PACKED, None
                return AWAY, "packed"
            return AWAY, "packed"
        if kept and room and kept == room:
            return HERE, None
        return AWAY, "home"

    if minted:
        for iid, blob in _owned_garments(conn, cid):
            inst = dict(blob.get("values") or {})
            inst["item_id"] = iid
            if iid in worn_ids:
                tag, why = WORN, None
                inst = dict(worn[worn_ids[iid]])
            else:
                tag, why = _tag(blob.get("kept"), blob.get("carrier"), blob)
            if "hood_up" in blob and blob["hood_up"] is not None:
                inst["hood_up"] = bool(blob["hood_up"])
            if isinstance(blob.get("stain"), dict):
                inst["stain"] = dict(blob["stain"])
            else:
                inst.pop("stain", None)
            carrier = blob.get("carrier")
            items.append({"item_id": iid, "inst": inst,
                          "slot": inst.get("slot"), "reach": tag, "why": why,
                          "carrier": carrier,
                          "carrier_name": servants.get(carrier)})
            seen.add(iid)
    else:
        home = _home_readonly(conn, cid)
        if home is not None and worn:
            for inst in _virtual_items(conn, cid, rec, home):
                iid = inst.get("item_id")
                if not iid or iid in seen:
                    continue
                if iid in worn_ids:
                    tag, why = WORN, None
                    inst = dict(worn[worn_ids[iid]])
                else:
                    kept = home
                    carrier = cid if home == outfit_store.CARRIED else None
                    tag, why = _tag(kept, carrier)
                items.append({"item_id": iid, "inst": dict(inst),
                              "slot": inst.get("slot"), "reach": tag,
                              "why": why, "carrier": None,
                              "carrier_name": None})
                seen.add(iid)
    # Whatever is on their back is within reach even when it is not theirs.
    for slot, inst in worn.items():
        iid = inst.get("item_id")
        if iid and iid not in seen:
            items.append({"item_id": iid, "inst": dict(inst), "slot": slot,
                          "reach": WORN, "why": None, "carrier": cid,
                          "carrier_name": None})
            seen.add(iid)
    return {"ok": True, "minted": minted, "room": room, "home": home,
            "worn": {s: i.get("item_id") for s, i in worn.items()},
            "last": rec.get("last") or None, "record": rec, "items": items}


def selectable(r):
    """{item_id: entry} of the garments a soul may put on now."""
    return {e["item_id"]: e for e in (r or {}).get("items") or []
            if e["reach"] in SELECTABLE}


# ---------------------------------------------------------------------------
# The deeds
# ---------------------------------------------------------------------------

def _off_kept(conn, cid, room):
    """Where what comes off goes: the chest when they stand in its room,
    else it stays on their person."""
    home = outfit_store.wardrobe_home(conn, cid)
    if home and home != outfit_store.CARRIED and room and home == room:
        return home
    return outfit_store.CARRIED


def _write(conn, cid, rec, worn, off_kept, last=outfit_store._UNSET):
    return outfit_store.wear(conn, cid, worn, station=rec.get("station"),
                             tag=rec.get("tag"), band=rec.get("band"),
                             last=last, off_kept=off_kept, auto_coat=None)


def _clothing(conn, cid):
    rows = _rows(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.clothing, '')",
                 {"id": cid})
    return rows[0][0] if rows else ""


def _result(ok, verb, name, conn, cid, reason=None, changed=True):
    clothing = _clothing(conn, cid) if ok else None
    return {"ok": ok, "verb": verb, "reason": reason, "changed": changed,
            "clothing": clothing,
            "line": (deed_line(verb, name, clothing) if ok
                     else refusal_line(reason)),
            "self_line": self_line(verb, clothing) if ok else None}


def plan_dress(r, wanted):
    """Validate a {slot: item_id | None} ask against a reach result.
    -> (new worn set, None) or (None, reason)."""
    sel = selectable(r)
    every = {e["item_id"]: e for e in r.get("items") or []}
    # The worn set as the record holds it (a slot's instance).
    worn_now = dict((r.get("record") or {}).get("worn") or {})
    new = {s: dict(i) for s, i in worn_now.items() if i}
    for slot, iid in (wanted or {}).items():
        if slot not in OC.SLOTS:
            return None, "place"
        if iid in (None, ""):
            new.pop(slot, None)
            continue
        e = sel.get(iid)
        if e is None:
            return None, ("away" if iid in every else "foreign")
        own = e["inst"].get("slot") or e["slot"]
        if own != slot and OC.SLOT_ACCEPTS.get(slot) != own:
            return None, "place"
        new[slot] = dict(e["inst"])
    # ONE item is never worn in two places (a ring moved to the second ring slot while
    # the first still names it), and a circlet clashes with a helm, a mitre, a crown.
    ids = [i.get("item_id") for i in new.values() if i and i.get("item_id")]
    if len(ids) != len(set(ids)):
        return None, "place"
    if new.get("circlet") and (new.get("head") or {}).get("g") in OC.CIRCLET_CLASH:
        return None, "clash"
    return new, None


def dress(conn, cid, wanted, name=None, room_id=None, locations=None):
    """Put on {slot: item_id | None} from this soul's reach (mints first)."""
    r = reach(conn, cid, room_id=room_id, locations=locations, mint=True)
    if not r.get("ok"):
        return _result(False, "dress", name, conn, cid, "not_ready")
    new, why = plan_dress(r, wanted)
    if new is None:
        return _result(False, "dress", name, conn, cid, why)
    rec = r["record"]
    old = {s: (i or {}).get("item_id") for s, i in (rec.get("worn") or {}).items()}
    if {s: i.get("item_id") for s, i in new.items()} == old:
        return _result(True, "dress", name, conn, cid, changed=False)
    # GOING PLAINLY (Living Inn): putting on the plain riding set remembers
    # what came off as `last`, so "Dress again" (redress) is the way back to
    # his own clothes. Any other dress leaves `last` exactly as it was.
    _before = {s: dict(i) for s, i in (rec.get("worn") or {}).items() if i}
    try:
        from db import wardrobe as _wd_pl
        _pre = _wd_pl.plain_prefix(cid)
        _is_plain = lambda iid: str(iid or "").startswith(_pre)  # noqa: E731
        _new_ids = [i.get("item_id") for i in new.values() if i]
        if _new_ids and all(_is_plain(x) for x in _new_ids) and _before \
                and not all(_is_plain(i.get("item_id")) for i in _before.values()):
            _write(conn, cid, rec, new, _off_kept(conn, cid, r["room"]), last=_before)
            return _result(True, "dress", name, conn, cid)
    except Exception:
        pass
    # Keep taking off a single stained garment as CARRIED in hand (even in own
    # bedroom) so it can be dropped on a floor, stashed, washed, or burned.
    new_ids = {i.get("item_id") for i in new.values() if i and i.get("item_id")}
    removed = [i for i in _before.values() if i.get("item_id") and i["item_id"] not in new_ids]
    off_k = _off_kept(conn, cid, r["room"])
    if new and len(removed) == 1:
        st = removed[0].get("stain") or (_blob(conn, removed[0]["item_id"]) or {}).get("stain")
        if (isinstance(st, dict) and st.get("kind") in ("blood", "intimacy")) or removed[0].get("g") == "winter_coat":
            off_k = outfit_store.CARRIED
    # ...and EVERY SLOT EMPTIED BY HAND is a full strip (G#38): what came off is
    # `last`, as undress keeps it - "Dress again" reads it, and so does the
    # bare body (body_bake reads an empty worn set as stripped only beside it).
    _write(conn, cid, rec, new, off_k,
           last=(_before if not new and _before else outfit_store._UNSET))
    out = _result(True, "dress", name, conn, cid)
    # every slot emptied by hand (the Wardrobe's "No ..." picks) strips as surely as undress
    _bare_reaction(conn, cid, r.get("room"), locations)
    return out


def _bare_reaction(conn, cid, room, locations):
    """Stripped in plain sight: the room's bystanders react, the rung below a kiss (user 11-17).
    Not inside a TENDER hold (a kiss, an embrace, open intimacy, the act) - that already draws
    the pair's own reaction; a held hand or a dance does not (review S1). react_bare itself
    checks the soul is stark naked. Never raises."""
    try:
        from db import idle_engine as _ie
        e = _ie._held_poses.get(cid) or {}
        if e.get("verb") in ("kiss", "embrace") or e.get("nature") in ("intimate", "coupling"):
            return
        from db import pda_reaction, drama_engine as _de
        _locs = locations
        if _locs is None:
            import mainref
            _locs = getattr(mainref.live_main(), "character_locations", None)
        if room and (_locs is None or cid not in _locs):
            _locs = dict(_locs or {}, **{cid: room})
        pda_reaction.react_bare(conn, cid, _de.now_abs(conn), locations=_locs)
    except Exception as exc:
        print(f"[dress] bare reaction skipped: {exc}")


def undress(conn, cid, name=None, room_id=None, locations=None):
    """Everything off: in a valid room, worn items drop onto the room floor via
    room_items (off_kept=room_id); on road/wild/unknown room they stay carried.
    outfit.last = the set taken off."""
    r = reach(conn, cid, room_id=room_id, locations=locations, mint=True)
    if not r.get("ok"):
        return _result(False, "undress", name, conn, cid, "not_ready")
    rec = r["record"]
    worn = {s: dict(i) for s, i in (rec.get("worn") or {}).items() if i}
    if not worn:
        return _result(False, "undress", name, conn, cid, "nothing_worn")
    room = r.get("room")
    from db import room_items
    floor_ok = bool(room) and room_items.is_floor_room(conn, room)
    _write(conn, cid, rec, {}, (room if floor_ok else outfit_store.CARRIED), last=worn)
    if floor_ok:
        try:
            from db import drama_engine as _de
            now_min = _de.now_abs(conn)
        except Exception:
            now_min = 0
        for inst in worn.values():
            if inst.get("item_id"):
                room_items.place_item(conn, inst["item_id"], room, spot="floor", by_cid=cid, now_min=now_min)
    out = _result(True, "undress", name, conn, cid)
    _bare_reaction(conn, cid, room, locations)
    return out


def redress(conn, cid, name=None, room_id=None, locations=None):
    """Put `last` back on, for the items still within reach; last is spent.
    Picks up any floor-pile garments seamlessly via room_items.unplace_item."""
    r = reach(conn, cid, room_id=room_id, locations=locations, mint=True)
    if not r.get("ok"):
        return _result(False, "redress", name, conn, cid, "not_ready")
    rec = r["record"]
    last = rec.get("last") or {}
    if not isinstance(last, dict) or not last:
        return _result(False, "redress", name, conn, cid, "no_last")
    sel = selectable(r)
    new = {s: dict(i) for s, i in (rec.get("worn") or {}).items() if i}
    back = 0
    for slot, inst in last.items():
        iid = (inst or {}).get("item_id")
        e = sel.get(iid)
        if e is None or slot not in OC.SLOTS:
            continue
        new[slot] = dict(e["inst"])
        back += 1
    if not back:
        return _result(False, "redress", name, conn, cid, "away")
    # Back from going plainly (Living Inn): the plain set's own pieces in
    # places his own clothes leave empty (the travel cloak, the hood) come off
    # too, or he would wear his finery under a peasant's hood.
    try:
        from db import wardrobe as _wd_pl
        _pre = _wd_pl.plain_prefix(cid)
        for slot in [s for s, i in new.items()
                     if s not in last and str((i or {}).get("item_id") or "").startswith(_pre)]:
            new.pop(slot, None)
    except Exception:
        pass
    from db import room_items
    for inst in new.values():
        iid = (inst or {}).get("item_id")
        if iid and isinstance((_blob(conn, iid) or {}).get("placed"), dict):
            room_items.unplace_item(conn, iid, kept=outfit_store.CARRIED, carrier=cid)
    _write(conn, cid, rec, new, _off_kept(conn, cid, r["room"]), last=None)
    return _result(True, "redress", name, conn, cid)


# ---------------------------------------------------------------------------
# Dressing again, quietly (user 11-08: "She never got dressed again and no-one
# really noticed?"). undress() keeps the set in outfit.last; nothing ever put
# an NPC's clothes back on. Three doors, all silent (no toast, no notice):
# a parley scene closing, a pair's holds ending, and the morning pass.
# The PLAYER is never dressed here (he acts by chips only).
# ---------------------------------------------------------------------------

def _in_hold(cid):
    """True while `cid` is in any hold (embrace, lying together, an arm)."""
    try:
        from db import idle_engine as _ie
        if _ie._held_poses.get(cid):
            return True
        return bool(_ie.walking_holds_of(cid))
    except Exception:
        return False


def _is_player(conn, cid):
    try:
        rows = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
        return bool(rows) and "Player" in list(rows[0][0] or [])
    except Exception:
        return True      # cannot tell: leave the soul alone


def redress_if_bare(conn, cid, check_asleep=True, locations=None):
    """Put an NPC's `last` back on when she wears nothing and has one.
    Does nothing for the player, a soul still in a hold, or (check_asleep) a
    soul the rota has asleep. Only what is within reach comes back (redress).
    POST-COMMIT only. Never raises. -> True when she was dressed."""
    try:
        if not cid or _is_player(conn, cid) or _in_hold(cid):
            return False
        rec = outfit_store.load_outfit(conn, cid) or {}
        if any((rec.get("worn") or {}).values()) or not rec.get("last"):
            return False
        if check_asleep:
            from db import verb_law, drama_engine as _de
            if verb_law._asleep(conn, cid, _de.now_abs(conn)):
                return False
        return bool(redress(conn, cid, locations=locations).get("ok"))
    except Exception as exc:
        print(f"[dress] redress_if_bare skipped for {cid}: {exc}")
        return False


def redress_many(conn, cids, check_asleep=True, locations=None):
    """redress_if_bare for each of `cids`. -> how many were dressed."""
    n = 0
    for c in list(dict.fromkeys(cids or [])):
        if redress_if_bare(conn, c, check_asleep=check_asleep, locations=locations):
            n += 1
    return n


def bare_with_last(conn):
    """ONE query: the NPCs whose record shows nothing worn and a set kept.
    (The record is json.dumps text, so `"worn": {}` / `"last": {"` are the
    markers; redress_if_bare re-checks each by parsing.)"""
    try:
        rows = _rows(
            conn,
            "MATCH (c:Character) WHERE c.outfit CONTAINS '\"worn\": {}' "
            "AND c.outfit CONTAINS '\"last\": {\"' "
            "AND NOT 'Player' IN c.roles RETURN c.id")
        return [r[0] for r in rows]
    except Exception as exc:
        print(f"[dress] bare scan skipped: {exc}")
        return []


def morning_pass(conn, skip=None, locations=None):
    """The day turns: every bare NPC with a kept set dresses (asleep or not -
    the night is over; a soul who slept naked wakes dressed). `skip` = souls
    mid-talk (the scene's close dresses them). Then a garment she was GIVEN
    and has not yet put on is weighed again (gift_morning). -> how many were
    dressed (the redress count; the gifts are not counted)."""
    skip = set(skip or ())
    n = redress_many(conn, [c for c in bare_with_last(conn) if c not in skip],
                     check_asleep=False, locations=locations)
    gift_morning(conn, skip=skip, locations=locations)
    return n


def settle_bare_on_load(conn, skip=(), locations=None):
    """A WORLD LOADED (W4.2, R-W4 #2): a named save taken mid-hour-abed holds
    the pair bare, and the hour (memory-only) is gone - so every bare NPC with
    a kept set dresses now, except `skip` (the lord's restored company) and,
    as redress_if_bare always refuses, the player, a soul still in a hold and
    one the rota has asleep. -> how many were dressed."""
    skip = set(skip or ())
    return redress_many(conn, [c for c in bare_with_last(conn) if c not in skip],
                        check_asleep=True, locations=locations)


def is_bare_now(conn, cid):
    """True when `cid` sits in the current world's bare index (set lookup;
    lazy one-query seed of all bare souls on first read after boot/switch)."""
    return bool(cid) and cid in outfit_store.bare_index(conn)


# ---------------------------------------------------------------------------
# A GARMENT GIVEN (user 11-12: "if I buy something to give someone later, can
# they wear it?"). dialogue_actions._rehome_garment marks a garment that
# changed hands GIFT_PENDING on its blob; receive_gift weighs it in the same
# handover, gift_morning on each morning after, until she has it on (or it is
# no longer on her person). Nothing here speaks: her clothing text changes
# through the one writer, and her prompt already reads it.
# ---------------------------------------------------------------------------

GIFT_PENDING = "gift_pending"


def gift_bar(conn, cid, inst):
    """Why this soul would not put this garment on, else None: cloth above
    what her station may wear (the sumptuary ceiling the counter applies,
    clothes_shop.refusal), a piece made for the other sex, or for another age.
    She KEEPS a barred gift; she only does not wear it."""
    soul = outfit_store.soul_of(conn, cid)
    if not soul:
        return "unknown"
    from db import clothes_shop
    _primary, allowed = OV.stations_of(soul)
    if clothes_shop.refusal(inst, OV.caps_for(allowed)):
        return "sumptuary"
    g = OC.CATALOGUE.get(inst.get("g"))
    if g:
        if g["sex"] != "any" and g["sex"] != OV._sex(soul.get("gender")):
            return "sex"
        if OV.age_band(soul.get("age")) not in g["ages"]:
            return "age"
        # A faith's own piece (a Norse hammer, a cross) is worn by that faith's folk only: the
        # wardrobe's eligibility (outfit_values.eligible) tests the same PUBLIC faith.
        if g["faiths"] is not None and OV.faith_key(soul.get("religion_id")) not in g["faiths"]:
            return "faith"
    return None


def _drop_pending(conn, item_id):
    b = _blob(conn, item_id)
    if isinstance(b, dict) and b.pop(GIFT_PENDING, None) is not None:
        _set_blob(conn, item_id, b)


def put_on_gift(conn, cid, item_id, locations=None, only_if_better=False):
    """Put a given garment on `cid` in its slot, through the one writer.
    -> "worn" | "kept" (she stands bare with her set kept: the gift joins
    `last`, so her next dressing puts it on with the rest) | a reason it was
    not (away, place, sumptuary, sex, age, worse, not_ready).

    It joins her `last` too when she has one, so a later Dress again keeps it
    instead of putting the old piece back over it. `only_if_better` (the
    morning's second look): only into an empty place, or over a piece worth
    less (outfit_values.price). The pending mark is spent once it is on her
    (or in her kept set)."""
    r = reach(conn, cid, locations=locations, mint=True)
    if not r.get("ok"):
        return "not_ready"
    e = selectable(r).get(item_id)
    if e is None:
        return "away"
    if e["reach"] == WORN:
        _drop_pending(conn, item_id)
        return "worn"
    inst = dict(e["inst"])
    slot = inst.get("slot") or e["slot"]
    if slot not in OC.SLOTS:
        return "place"
    why = gift_bar(conn, cid, inst)
    if why:
        return why
    rec = r["record"]
    worn = {s: dict(i) for s, i in (rec.get("worn") or {}).items() if i}
    last = rec.get("last") if isinstance(rec.get("last"), dict) and rec.get("last") else None
    # A RING goes on the hand that is bare: every ring's catalogue slot is "ring", and the
    # second hand ("ring_2", outfit_catalogue.SLOT_ACCEPTS) takes any ring - a warm second ring
    # fills it instead of stripping the first, and the morning's second look no longer calls an
    # equal ring "worse" while a hand is free. Both hands full: the cheaper ring is the one to go.
    if slot == "ring":
        held = worn if worn else (last or {})
        for _hand in ("ring", "ring_2"):
            if not held.get(_hand):
                slot = _hand
                break
        else:
            slot = min(("ring", "ring_2"), key=lambda h_: OV.price(held.get(h_) or {}))
    if only_if_better:
        cur = worn.get(slot) or (last or {}).get(slot)
        if cur and OV.price(cur) >= OV.price(inst):
            return "worse"
    # A CIRCLET clashes with a helm, a mitre, a cowl (plan_dress refuses that set; a gift is
    # weighed the same): the new piece displaces the clashing one when she is warm to it, or in
    # the morning's second look only when it is the dearer; else it is "worse" and waits.
    # (A soul abed or bare has worn == {} and her outfit in `last`: the clash is read from what she
    # HOLDS, as the ring hand and only_if_better read it.)
    _held = worn if worn else (last or {})
    _clash = None
    if slot == "circlet" and (_held.get("head") or {}).get("g") in OC.CIRCLET_CLASH:
        _clash = "head"
    elif slot == "head" and inst.get("g") in OC.CIRCLET_CLASH and _held.get("circlet"):
        _clash = "circlet"
    if _clash:
        if only_if_better and OV.price(_held[_clash]) >= OV.price(inst):
            return "worse"
        worn.pop(_clash, None)
    new_last = dict(last) if last else None
    if new_last is not None:
        new_last[slot] = dict(inst)
        if _clash:
            new_last.pop(_clash, None)
    if not worn and new_last:
        _write(conn, cid, rec, worn, _off_kept(conn, cid, r["room"]), last=new_last)
        out = "kept"
    else:
        worn[slot] = dict(inst)
        _write(conn, cid, rec, worn, _off_kept(conn, cid, r["room"]),
               last=new_last if new_last else outfit_store._UNSET)
        out = "worn"
    _drop_pending(conn, item_id)
    return out


def receive_gift(conn, cid, giver, item_id, locations=None):
    """The handover's own look (dialogue_actions._give_item, after the gift
    deed has moved her regard): WARM toward the giver - her opinion in the
    band the dossier reads as warmly disposed or better
    (relationship_text._OPINION_INDIFFERENT is the top of indifference) - and
    she puts it on at once; cooler, she keeps it carried and the mark waits
    for the morning (gift_morning). The player is never dressed here (he acts
    by chips only). -> put_on_gift's answer, or "cool" / "player" / "skip".
    Never raises."""
    try:
        if not cid or _is_player(conn, cid):
            return "player"
        b = _blob(conn, item_id)
        if not (isinstance(b, dict) and b.get(GIFT_PENDING)):
            return "skip"
        from db import familiarity
        import relationship_text as _rt
        op = familiarity.regard(conn, cid, giver).get("opinion", 0) if giver else 0
        if op <= _rt._OPINION_INDIFFERENT:
            return "cool"
        return put_on_gift(conn, cid, item_id, locations=locations)
    except Exception as exc:
        print(f"[dress] gift to {cid} not put on: {exc}")
        return "skip"


def pending_gifts(conn):
    """ONE query: [(owner, item_id)] of the given garments not yet put on,
    owned by a living NPC."""
    if not outfit_store.has_column(conn, "ItemNode", "blob"):
        return []
    dead = ("AND coalesce(c.is_dead, false) = false "
            if outfit_store.has_column(conn, "Character", "is_dead") else "")
    try:
        return [(r[0], r[1]) for r in _rows(
            conn,
            "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode) "
            "WHERE coalesce(i.blob, '') CONTAINS $mark "
            f"{dead}AND NOT 'Player' IN c.roles "
            "RETURN c.id, i.id ORDER BY c.id, i.id",
            {"mark": f'"{GIFT_PENDING}": true'})]
    except Exception as exc:
        print(f"[dress] gift scan skipped: {exc}")
        return []


def gift_morning(conn, skip=None, locations=None):
    """Each morning, a given garment she has not put on: into an empty place,
    or over a piece worth less, she wears it now (put_on_gift,
    only_if_better). One no longer on her own person (packed away, inherited,
    taken) loses the mark. A barred piece keeps it (her station may yet rise).
    Souls mid-talk or in a hold wait. -> how many were put on. Never raises."""
    skip = set(skip or ())
    n = 0
    for cid, iid in pending_gifts(conn):
        try:
            if cid in skip or _in_hold(cid):
                continue
            b = _blob(conn, iid) or {}
            if b.get("carrier") != cid or b.get("kept") not in (
                    outfit_store.CARRIED, outfit_store.WORN):
                _drop_pending(conn, iid)
                continue
            if put_on_gift(conn, cid, iid, locations=locations,
                           only_if_better=True) in ("worn", "kept"):
                n += 1
        except Exception as exc:
            print(f"[dress] morning gift {iid} for {cid} skipped: {exc}")
    return n


def toggle_hood(conn, cid, up=None):
    """Flip (or set) `hood_up` on worn hooded garment(s) in ItemNode.blob and
    Character.outfit. Returns {ok, hood_up, garment} or {ok: False, reason}."""
    if not cid or not outfit_store.outfit_ready(conn):
        return {"ok": False, "reason": "not_ready"}
    rec = outfit_store.load_outfit(conn, cid)
    worn = (rec or {}).get("worn")
    if not isinstance(worn, dict) or not worn:
        return {"ok": False, "reason": "not wearing a hood"}
    hood_slots = [s for s in ("head", "outer", "over", "body")
                  if s in worn and outfit_store.is_hood_garment(worn[s])]
    hood_slots += [s for s, i in worn.items()
                   if s not in hood_slots and outfit_store.is_hood_garment(i)]
    if not hood_slots:
        return {"ok": False, "reason": "not wearing a hood"}
    if not rec.get("minted"):
        try:
            from db import wardrobe
            wardrobe.ensure(conn, cid)
            rec = outfit_store.load_outfit(conn, cid) or rec
            worn = rec.get("worn") or worn
        except Exception:
            pass
    cur_up = outfit_store.hood_state(
        {s: worn[s] for s in hood_slots if s in worn})[1]
    new_up = (not cur_up) if up is None else bool(up)
    new_worn = {s: dict(i) for s, i in worn.items() if i}
    has_blob = outfit_store.has_column(conn, "ItemNode", "blob")
    for s in hood_slots:
        if s not in new_worn:
            continue
        inst = dict(new_worn[s], hood_up=new_up)
        wopts = ((OC.CATALOGUE.get(inst.get("g")) or {}).get("params") or {}).get("wear") or ()
        has_wear = "up" in wopts and "down" in wopts
        if has_wear:
            inst["params"] = {**(inst.get("params") or {}), "wear": "up" if new_up else "down"}
        new_worn[s] = inst
        iid = inst.get("item_id")
        if iid and has_blob:
            b = _blob(conn, iid)
            if isinstance(b, dict) and outfit_store.is_garment(b):
                b["hood_up"] = new_up
                if has_wear and isinstance(b.get("values"), dict):
                    b["values"]["params"] = {**(b["values"].get("params") or {}),
                                             "wear": "up" if new_up else "down"}
                _set_blob(conn, iid, b)
    outfit_store.wear(conn, cid, new_worn, station=rec.get("station"),
                      tag=rec.get("tag"), band=rec.get("band"))
    primary = new_worn[hood_slots[0]]
    gname = (OV.garment_phrase(primary)
             or (OC.CATALOGUE.get(primary.get("g")) or {}).get("noun") or "hood")
    return {"ok": True, "hood_up": new_up, "garment": gname}


def enact(conn, cid, verb, worn=None, name=None, room_id=None, locations=None):
    """One door for a chip or an act: dress | undress | redress."""
    verb = str(verb or "").strip().lower()
    if verb == "undress":
        return undress(conn, cid, name=name, room_id=room_id, locations=locations)
    if verb == "redress":
        return redress(conn, cid, name=name, room_id=room_id, locations=locations)
    return dress(conn, cid, worn or {}, name=name, room_id=room_id,
                 locations=locations)


# ---------------------------------------------------------------------------
# The wardrobe's view (the WardrobePanel) and the deed menu's list
# ---------------------------------------------------------------------------

def _cut_words(inst):
    params = inst.get("params") or {}
    out = []
    for key in sorted(params):
        v = params[key]
        if not v:
            continue
        if key == "len":
            if inst.get("g") in OV._NO_LEN_WORD:
                continue
            out.append(OV._LEN_WORD.get(v, f"{v} length"))
        elif key == "toe":
            out.append(OV._TOE_WORD.get(v, str(v).replace("_", " ")))
        elif key == "visor":
            out.append(OV._VISOR_WORD.get(v, str(v).replace("_", " ")))
        elif key == "wear":
            out.append(OV._WEAR_WORD.get(v, str(v).replace("_", " ")))
        elif key == "sleeve":
            out.append("sleeveless" if v == "sleeveless" else f"{v} sleeves")
        elif key == "engraving":
            if inst.get("slot") in OC.ACCESSORY_SLOTS:
                out.append(f"engraved with {v}")
        elif key in ("engraved_kind", "engraved_cid"):
            continue                # the piece's bookkeeping, not a word
        elif key == "barbette":
            if v == "with":
                out.append("with a barbette")
        elif key == "neckline":
            if v in OV._NECK_WORD:          # round is unsaid (trait-dress)
                out.append(OV._NECK_WORD[v])
        elif key == "fitting":
            if v in OV._FIT_WORD:           # loose (every adult's default) is unsaid
                out.append(OV._FIT_WORD[v])
        else:
            out.append(str(v).replace("_", " "))
    return out


def _hex(inst, key="dye"):
    d = inst.get(key)
    if d and d in OC.DYES:
        return OC.DYES[d].get("hex") or _DEFAULT_HEX
    if key != "dye":
        return None
    return _FABRIC_HEX.get(inst.get("fabric"), _DEFAULT_HEX)


def card(inst):
    """One garment for the wardrobe UI: period name first, the gloss, the
    fabric · trim · cut, the silhouette's shape and colour."""
    gid = inst.get("g")
    g = OC.CATALOGUE.get(gid) or {}
    noun = g.get("noun") or "garment"
    colour = ""
    try:
        if g.get("dyeable") or (inst.get("pattern") or "plain") != "plain":
            colour = OV._colour_words(inst)
        if inst.get("slot") in OV._OBJECT_SLOTS:
            colour = ""
    except Exception:
        colour = ""
    title = OV.colour_noun(colour, noun)
    fabric = inst.get("fabric")
    fword = ""
    if fabric in OC.FABRICS:
        fword = OC.FABRICS[fabric]["word"]
    elif fabric in OC.MATERIALS:
        fword = OC.MATERIALS[fabric]["word"]
    elif fabric in OC.METALS:
        fword = OC.METALS[fabric]["word"]
    trim = inst.get("trim")
    tword = OC.TRIMS[trim]["word"] if trim in OC.TRIMS else (
        OC.STONES[trim]["word"] if trim in OC.STONES else "")
    return {
        "item_id": inst.get("item_id"),
        "slot": inst.get("slot"),
        "place": PLACE_OF_SLOT.get(inst.get("slot"), inst.get("slot")),
        "gid": gid,
        "name": title[:1].upper() + title[1:],
        "noun": noun,
        "phrase": OV.garment_phrase(inst),
        "gloss": g.get("gloss") or "",
        "shape": g.get("shape") or "",
        "hex": _hex(inst),
        "hex2": _hex(inst, "dye2"),
        "fabric": fword,
        "trim": tword,
        "pattern": (OC.PATTERNS.get(inst.get("pattern") or "plain") or {}).get("word")
        if (inst.get("pattern") or "plain") != "plain" else "",
        "cut": _cut_words(inst),
        "sex": g.get("sex") or "any",
        "distinctive": bool(OV.is_distinctive(inst)),
    }


# --- THE HAIR (bugs/triaged/20261120-220110-i-would-like-to-be-able-to-change-my-hai) ---------
# A head of hair is worn in any style its LENGTH allows (the bake adapter's HAIR_LEN_STYLES, by
# the carved module's WHO); a barber cuts the length (town_services.cut_hair) and it grows back
# (physique.hair_regrow_pass). The choice is physique.hair_style; absent = the soul's own way (the
# figure's deterministic pick), so no figure whose owner never chose moves.
HAIR_STYLE_WORDS = {
    "shorn": "Shorn close", "cropped": "Cropped short", "bowl": "A Norman bowl crop",
    "rolled_bob": "A rolled bob", "long_loose": "Worn loose", "braids_coiled": "Braids coiled over the ears",
    "plait": "One plait down the back", "plaits": "Two plaits over the shoulders",
    "crown_braid": "A crown braid",
    # 2026-12-10 (wardrobe variety); the last four are a faith's own (adapter: a module's FAITHS)
    "chignon": "A knot at the nape", "face_plaits": "Plaits looped beside the face",
    "half_up": "Drawn back, the rest falling loose", "collar_loose": "Hanging straight to the collar",
    "fringe_crop": "A crop with a combed fringe", "queue": "Tied back at the nape",
    "norse_knot": "A knotted tail at the back", "kegul": "Shaven crown, braids looped behind the ears",
    "forelock": "Shaven but for a long forelock", "sidelocks": "The corners left long in sidelocks",
}
HAIR_LENGTH_WORDS = {
    "shorn": "shorn close", "cropped": "cropped short", "collar": "to the collar",
    "shoulder": "to the shoulder", "long": "long, past the shoulders", "waist": "to the waist",
}
HAIR_LOCKED_WORDS = {
    "infant": "A babe's hair is not dressed.",
    "tonsure": "A cleric wears the tonsure of his office; it is not his to change.",
    "balding": "Your hair is thinning to a fringe; there is no style to be made of it.",
}


def hair_options(conn, cid, plen=None):
    """{length, styles: [id], locked: reason | None, chosen: id | None} for a soul's hair at
    `plen` (default its own), or None when his figure cannot be read (no sheet, no outfit)."""
    from db import body_bake
    snap = body_bake.snapshot(conn, cid)
    ad = body_bake._adapter()
    if not snap or ad is None:
        return None
    phys = snap.get("physique") or {}
    return {"length": phys.get("hair_length") or "", "locked": ad.hair_locked(snap),
            "styles": ad.hair_styles_for(snap, plen=plen),
            "chosen": ad.chosen_hair(snap) if plen is None else None}


def write_hair(conn, cid, change):
    """Apply `change(p)` to the stored sheet and write it back; the body re-bakes. -> the sheet."""
    from db import body_bake, physique
    row = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.physique", {"id": cid})
    p = physique.get_physique(row[0][0] if row else None)
    if p is None:
        return None
    change(p)
    conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p", {"id": cid, "p": json.dumps(p)})
    body_bake.invalidate(cid)
    # Queue the re-bake here, not on the client's next poll (diff review C18): a cut and an
    # immediate quit still finds the new figure's job waiting. Only a chosen style or a cut gets here.
    body_bake.body_for(conn, cid, priority=1)
    return p


def set_hair_style(conn, cid, style):
    """The wardrobe's hair row: `style` one of hair_options' styles, or None for his own way.
    -> {ok, reason?}."""
    o = hair_options(conn, cid)
    if o is None:
        return {"ok": False, "reason": "Your hair cannot be dressed just now."}
    if o["locked"]:
        return {"ok": False, "reason": HAIR_LOCKED_WORDS.get(o["locked"], "")}
    if style is not None and style not in o["styles"]:
        return {"ok": False, "reason": "You cannot dress your hair that way now."}
    if style == o["chosen"]:
        return {"ok": True, "changed": False}
    write_hair(conn, cid, lambda p: p.update(hair_style=style) if style else p.pop("hair_style", None))
    return {"ok": True, "changed": True}


def hair_view(conn, cid, worn=None):
    """The wardrobe's Hair row: {length, length_words, chosen, locked, options: [{id, label}],
    covered} (covered: a head piece or a coif under it is worn, which may hide some or all of it)."""
    o = hair_options(conn, cid)
    if o is None:
        return None
    return {"length": o["length"], "length_words": HAIR_LENGTH_WORDS.get(o["length"], o["length"]),
            "chosen": o["chosen"], "locked": HAIR_LOCKED_WORDS.get(o["locked"]) if o["locked"] else None,
            "options": [{"id": s, "label": HAIR_STYLE_WORDS.get(s, s)} for s in o["styles"]],
            "covered": bool((worn or {}).get("head") or (worn or {}).get("head_under"))}


def view(conn, cid, room_id=None, locations=None, gender=None, mint=True):
    """The whole wardrobe for the panel (GET /api/wardrobe)."""
    if mint:
        try:
            from db import winter_coat as _wc_v
            _wc_v.ensure_winter_coat(
                conn, cid,
                kept_default=(outfit_store.CARRIED if _is_player(conn, cid) else None),
            )
        except Exception as exc:
            print(f"[dress] winter coat ensure skipped for {cid}: {exc}")
    r = reach(conn, cid, room_id=room_id, locations=locations, mint=mint)
    if not r.get("ok"):
        return {"ok": False, "reason": r.get("reason") or "not_ready"}
    items = []
    for e in r["items"]:
        c = card(e["inst"])
        c["reach"] = e["reach"]
        c["selectable"] = e["reach"] in SELECTABLE
        c["reach_label"] = reach_label(e["reach"], e.get("carrier_name"),
                                       e.get("why"))
        items.append(c)
    order = {s: i for i, s in enumerate(OC.SLOTS)}
    rank = {WORN: 0, CARRIED: 1, PACKED: 2, HERE: 3, AWAY: 4}
    items.sort(key=lambda c: (order.get(c["slot"], 99), rank.get(c["reach"], 9),
                              c["name"], c["item_id"] or ""))
    worn_now = (r.get("record") or {}).get("worn") or {}
    if gender is None:
        g = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.gender", {"id": cid})
        gender = g[0][0] if g else None
    last = r.get("last") or {}
    try:
        pack = pack_state(conn, cid, r, locations=locations)
    except Exception as exc:
        print(f"[dress] pack state skipped for {cid}: {exc}")
        pack = None
    try:
        hair = hair_view(conn, cid, worn=r["worn"])
    except Exception as exc:
        print(f"[dress] hair row skipped for {cid}: {exc}")
        hair = None
    return {
        "ok": True,
        "pack": pack,
        "hair": hair,
        "worn": dict(r["worn"]),
        "places": [{"key": k, "label": lab, "explain": x, "slots": list(sl),
                    "slot_labels": {s: SLOT_LABEL.get(s, lab) for s in sl}}
                   for k, lab, sl, x in PLACES],
        "items": items,
        "sentence": OV.describe_outfit(worn_now),
        "notes": soft_notes(worn_now, gender),
        "has_last": bool(isinstance(last, dict) and last),
        "gender": gender,
    }


def preview(conn, cid, wanted, room_id=None, locations=None):
    """The sentence and soft notes for a proposed set (nothing written; the
    wardrobe is minted if it was not, as opening it would)."""
    r = reach(conn, cid, room_id=room_id, locations=locations, mint=True)
    if not r.get("ok"):
        return {"ok": False, "reason": "not_ready"}
    new, why = plan_dress(r, wanted)
    if new is None:
        return {"ok": False, "reason": why, "line": refusal_line(why)}
    g = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.gender", {"id": cid})
    return {"ok": True, "sentence": OV.describe_outfit(new),
            "notes": soft_notes(new, g[0][0] if g else None)}


def menu_garments(conn, cid, room_id=None, locations=None):
    """The deed menu's list: every garment the speaker can put on now, as
    [{"id", "place": slot, "phrase", "worn", "reach"}] — read-only (an
    unminted soul is reached virtually)."""
    try:
        r = reach(conn, cid, room_id=room_id, locations=locations, mint=False)
    except Exception as exc:
        print(f"[dress] menu garments skipped for {cid}: {exc}")
        return []
    out = []
    for e in r.get("items") or []:
        if e["reach"] not in SELECTABLE or not e.get("slot"):
            continue
        out.append({"id": e["item_id"], "place": e["slot"],
                    "phrase": OV.garment_phrase(e["inst"]),
                    "worn": e["reach"] == WORN, "reach": e["reach"]})
    out.sort(key=lambda g: g["id"])
    return out


# ===========================================================================
# REACH, phase 3 (docs/clothes_values_plan.md, "The wardrobe UI" B and D)
#
#   B  THE SADDLE-ROLL: a page or valet of the soul (serves_cid) standing in
#      the same room packs garments from the chest here: kept "carried",
#      carrier = the page. The roll goes where the page goes (reach() already
#      tags a present page's roll "packed"). What is worn always travels with
#      the wearer and is never in the roll. Unpacking puts a garment back in
#      the soul's chest (their wardrobe home), which must be the room here.
#   D  SOMEONE ELSE'S CHEST: in a chamber that is not the lord's own wardrobe
#      home, the chest holds the garments of the souls whose home it is.
#      Taking one is THEFT through the existing path
#      (sneak_state.theft_witness_check: the caught event, the justice case,
#      the witness memory), then ownership passes to the taker, the garment
#      is carried by him, and the blob keeps its TRUE owner of record
#      (`taken_from`) so the owner still knows it on another's back.
# ===========================================================================

ROLL_CAPACITY = 6


def _blob(conn, iid):
    rows = _rows(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": iid})
    if not rows:
        return None
    try:
        b = json.loads(rows[0][0]) if rows[0][0] else None
    except (TypeError, ValueError):
        return None
    return b if isinstance(b, dict) else None


def _set_blob(conn, iid, blob):
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                 {"i": iid, "b": json.dumps(blob)})


def _gender(conn, cid):
    rows = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.gender", {"id": cid})
    return rows[0][0] if rows else None


def _fem(gender):
    return str(gender or "").strip().lower().startswith("f")


def attendant_here(conn, cid, room, locations=None):
    """(cid, name) of this soul's page or valet (serves_cid) standing at hand
    for `room`, the lowest id first; (None, None) when none is there."""
    if not room:
        return None, None
    for sid, name in sorted(servants_of(conn, cid).items()):
        c_room = room_of(conn, sid, locations)
        if _carrier_at_hand(conn, room, sid, c_room, locations):
            return sid, name
    return None, None


def pack_state(conn, cid, r, locations=None):
    """The Pack tab's block for a reach result `r`: the page here (or
    None), the capacity, the chest here and the roll as item ids, and the
    copy the tab shows."""
    room = r.get("room")
    page, pname = attendant_here(conn, cid, room, locations)
    chest = [e["item_id"] for e in r.get("items") or [] if e["reach"] == HERE]
    roll = [e["item_id"] for e in r.get("items") or []
            if page and e.get("carrier") == page and e["reach"] == PACKED]
    home = _home_readonly(conn, cid)
    out = {"page": None, "capacity": ROLL_CAPACITY, "chest": chest,
           "roll": roll, "at_chest": bool(room) and home == room,
           "no_page": phase3_copy("no_page")}
    if page:
        him = "her" if _fem(_gender(conn, page)) else "him"
        out["page"] = {"id": page, "name": pname}
        out["roll_title"] = phase3_copy("roll_title", page=pname)
        out["roll_count"] = phase3_copy("roll_count", n=len(roll),
                                        cap=ROLL_CAPACITY)
        out["roll_note"] = phase3_copy("roll_note", page=pname, him=him)
    return out


def _refuse(reason):
    return {"ok": False, "reason": reason, "line": phase3_copy(reason)}


def pack(conn, cid, item_id, room_id=None, locations=None):
    """Move one garment from the chest here into the saddle-roll of the
    page or valet standing here. Validated: his own garment, in the chest
    of this room (never worn), the roll not full."""
    r = reach(conn, cid, room_id=room_id, locations=locations, mint=True)
    if not r.get("ok"):
        return _refuse("not_ready")
    page, _pname = attendant_here(conn, cid, r["room"], locations)
    if not page:
        return _refuse("no_page_here")
    owned = {iid for iid, _b in _owned_garments(conn, cid)}
    e = next((x for x in r["items"] if x["item_id"] == item_id), None)
    if e is None or item_id not in owned:
        return _refuse("foreign")
    if e["reach"] == WORN:
        return _refuse("worn")
    if e["reach"] != HERE:
        return _refuse("not_in_chest")
    in_roll = sum(1 for x in r["items"]
                  if x.get("carrier") == page and x["reach"] == PACKED)
    if in_roll >= ROLL_CAPACITY:
        return _refuse("full")
    b = _blob(conn, item_id)
    if b is None or not outfit_store.is_garment(b):
        return _refuse("foreign")
    if b.get("placed") or b.get("in_station"):
        return _refuse("not_in_chest")
    b["kept"], b["carrier"] = outfit_store.CARRIED, page
    _set_blob(conn, item_id, b)
    return {"ok": True, "reason": None, "line": None, "page": page}


def unpack(conn, cid, item_id, room_id=None, locations=None):
    """Put one garment from the saddle-roll back in the soul's chest: the
    page must stand here with it, and the chest (their wardrobe home) must
    be this room."""
    r = reach(conn, cid, room_id=room_id, locations=locations, mint=True)
    if not r.get("ok"):
        return _refuse("not_ready")
    page, _pname = attendant_here(conn, cid, r["room"], locations)
    if not page:
        return _refuse("no_page_here")
    owned = {iid for iid, _b in _owned_garments(conn, cid)}
    e = next((x for x in r["items"] if x["item_id"] == item_id), None)
    if e is None or item_id not in owned:
        return _refuse("foreign")
    if e["reach"] != PACKED or e.get("carrier") != page:
        return _refuse("not_packed")
    home = outfit_store.wardrobe_home(conn, cid)
    if not home or home == outfit_store.CARRIED or home != r["room"]:
        return _refuse("not_at_chest")
    b = _blob(conn, item_id)
    if b is None or not outfit_store.is_garment(b):
        return _refuse("foreign")
    b["kept"], b["carrier"] = home, None
    _set_blob(conn, item_id, b)
    return {"ok": True, "reason": None, "line": None, "page": page}


# ---------------------------------------------------------------------------
# Someone else's chest (surface D)
# ---------------------------------------------------------------------------

def _visit_beds(conn):
    """{cid: true bed room} of the nobles lodged as guests (noble_visits)."""
    if not outfit_store.has_column(conn, "GameState", "noble_visits"):
        return {}
    raw = _rows(conn, "MATCH (g:GameState) RETURN g.noble_visits")
    try:
        visits = json.loads(raw[0][0]) if raw and raw[0][0] else []
    except (TypeError, ValueError):
        visits = []
    out = {}
    for v in visits if isinstance(visits, list) else []:
        for c, bed in ((v or {}).get("beds") or {}).items():
            if bed:
                out[c] = bed
    return out


def chest_owners(conn, room_id, exclude=None):
    """The LIVING souls whose wardrobe home is this room, sorted by id — the
    owners of its chest (a dormitory has several). Read-only: the home is
    read the way the deed menu reads it (no sleep assignment)."""
    if not room_id or not outfit_store.outfit_ready(conn):
        return []
    cands = set()
    if outfit_store.has_table(conn, "SLEEPS_AT"):
        dead = ("WHERE coalesce(c.is_dead, false) = false "
                if outfit_store.has_column(conn, "Character", "is_dead") else "")
        cands.update(r[0] for r in _rows(
            conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode {id: $r}) "
                  f"{dead}RETURN c.id", {"r": room_id}))
    cands.update(c for c, bed in _visit_beds(conn).items() if bed == room_id)
    cands.discard(exclude)
    return [c for c in sorted(cands) if _home_readonly(conn, c) == room_id]


def _person(conn, viewer, cid):
    """{id, label, known, gender}: a soul as the viewer knows them."""
    rows = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.name, c.roles, "
                       "c.gender, coalesce(c.is_noble, false)", {"id": cid})
    if not rows:
        return {"id": cid, "label": "someone", "known": False, "gender": None}
    name, roles, gender, noble = rows[0]
    try:
        from db import name_knowledge as nk
        p = nk.perceived_npc(conn, viewer, cid, name, roles=roles,
                             gender=gender, is_noble=bool(noble))
        return {"id": cid, "label": p["name"], "known": bool(p["known"]),
                "gender": gender}
    except Exception:
        return {"id": cid, "label": name or "someone", "known": True,
                "gender": gender}


def is_own_chamber(conn, cid, room_id):
    return bool(room_id) and _home_readonly(conn, cid) == room_id


def chest_brief(conn, pid, room_id):
    """For the room payload: who owns the chest of the room the lord stands
    in, when it is not his own chamber — {room, owners: [{id, label,
    known}], open_label} — else None. Read-only (nothing is minted)."""
    if not room_id or is_own_chamber(conn, pid, room_id):
        return None
    owners = chest_owners(conn, room_id, exclude=pid)
    if not owners:
        return None
    people = [_person(conn, pid, o) for o in owners]
    return {"room": room_id,
            "owners": [{"id": p["id"], "label": p["label"], "known": p["known"]}
                       for p in people],
            "open_label": phase3_copy("chest_open",
                                      owner=owners_possessive(people))}


def _fort_of_room(conn, room_id):
    """The Fortification above a Room (Room -> Structure -> Fortification), else
    None - the Room-only reading, through the one resolver (db/location_chain,
    strict: the castle grounds node is not a room of the fort here)."""
    from db import location_chain
    return location_chain.fort_of_location(conn, room_id, strict=True)


def watchers(conn, pid, room_id, locations, now_min=None):
    """The souls in this room awake and not hidden by a sneak — the eyes a
    taking has to pass (theft_witness_check rolls every one of them) — as
    the lord knows them: [{id, label, known}]."""
    if not room_id or not locations:
        return []
    from db import sneak_state as sn
    from db import drama_engine as de
    now_min = de.now_abs(conn) if now_min is None else now_min
    hour = (now_min % 1440) // 60
    day_key = de.date_of_abs(now_min).isoformat()
    sneaks = sn.sneaking_now(conn, _fort_of_room(conn, room_id))
    out = []
    for m in sn.roster_for_rooms(conn, locations, {room_id}):
        if m["cid"] == pid or m["cid"] in sneaks:
            continue
        if sn._observer_state(m, hour, day_key).get("asleep"):
            continue
        p = _person(conn, pid, m["cid"])
        out.append({"id": p["id"], "label": p["label"], "known": p["known"]})
    return out


def _watch_line(people):
    if not people:
        return phase3_copy("watch_none")
    names = [_the(p["label"], p["known"]) for p in people]
    joined = names[0] if len(names) == 1 else (
        ", ".join(names[:-1]) + " and " + names[-1])
    return _cap(phase3_copy("watch_one" if len(names) == 1 else "watch_many",
                            names=joined))


def _chest_items(conn, owner, room_id):
    """[(item_id, values)] of this owner's garments kept in the chest of
    this room (never worn, never carried, never on the floor or in wash)."""
    out = []
    for iid, b in _owned_garments(conn, owner):
        if b.get("kept") == room_id and not b.get("placed") and not b.get("in_station"):
            inst = dict(b.get("values") or {})
            inst["item_id"] = iid
            out.append((iid, inst))
    return out


def chest_view(conn, pid, room_id, locations=None, now_min=None):
    """The chest of a chamber that is not the lord's own (GET
    /api/wardrobe/chest). Each owner's wardrobe is minted first (the lazy
    wardrobe: the chest is opened), then their pieces are listed grouped
    by owner, each tagged by whether its owner would know it anywhere."""
    if not room_id or not outfit_store.outfit_ready(conn):
        return _refuse("not_ready")
    if is_own_chamber(conn, pid, room_id):
        return _refuse("not_a_chest")
    owners = chest_owners(conn, room_id, exclude=pid)
    if not owners:
        return _refuse("not_a_chest")
    from db import wardrobe
    groups = []
    people = []
    order = {s: i for i, s in enumerate(OC.SLOTS)}
    for o in owners:
        try:
            wardrobe.ensure(conn, o)
        except Exception as exc:
            print(f"[chest] mint skipped for {o}: {exc}")
        p = _person(conn, pid, o)
        people.append(p)
        cards = []
        for _iid, inst in _chest_items(conn, o, room_id):
            c = card(inst)
            if c["distinctive"]:
                c["known_tag"] = phase3_copy("known_f" if _fem(p["gender"])
                                             else "known_m")
            else:
                c["known_tag"] = phase3_copy("plain")
            cards.append(c)
        cards.sort(key=lambda c: (order.get(c["slot"], 99), c["name"],
                                  c["item_id"] or ""))
        groups.append({"owner": {"id": p["id"], "label": p["label"],
                                 "known": p["known"],
                                 "possessive": _cap(possessive(p["label"],
                                                               p["known"]))},
                       "items": cards})
    eyes = watchers(conn, pid, room_id, locations, now_min)
    whose = owners_possessive(people)
    return {"ok": True, "room": room_id, "groups": groups,
            "title": _cap(phase3_copy("chest_title", owner=whose)),
            "sub": _cap(phase3_copy("chest_sub", owner=whose)),
            "warning": phase3_copy("chest_warning"),
            "watchers": eyes, "watch_line": _watch_line(eyes)}


def take(conn, pid, item_id, room_id, locations, now_min, events_out):
    """Take one garment from someone else's chest — THEFT, through the
    existing path. The witness check runs BEFORE the ownership moves (as
    main.take_item's does), so the justice case names the true owner as the
    victim. Then: ownership passes to the taker, the garment is carried by
    him, `taken_from` keeps its owner of record, and `prov` remembers the
    taking the way main.take_item's provenance does."""
    if not room_id or is_own_chamber(conn, pid, room_id):
        return _refuse("not_a_chest")
    owners = chest_owners(conn, room_id, exclude=pid)
    rows = _rows(conn, "MATCH (o:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
                       "RETURN o.id, i.blob, i.name ORDER BY o.id", {"i": item_id})
    if not rows:
        return _refuse("not_here")
    owner, raw, item_name = rows[0]
    try:
        b = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        b = None
    if (owner not in owners or not isinstance(b, dict)
            or not outfit_store.is_garment(b) or b.get("kept") != room_id
            or b.get("placed") or b.get("in_station")):
        return _refuse("not_here")
    from db import sneak_state as sn
    seen_ev = None
    try:
        seen_ev = sn.theft_witness_check(
            conn, _fort_of_room(conn, room_id), locations or {}, pid, room_id,
            item_id, int(now_min), events_out)
    except Exception as exc:
        print(f"[chest] theft witness check skipped: {exc}")
    conn.execute("MATCH (c:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) "
                 "DELETE r", {"i": item_id})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": pid, "i": item_id})
    b["kept"], b["carrier"] = outfit_store.CARRIED, pid
    # The TRUE owner of record: a garment already stolen once keeps the
    # first owner (it is still theirs to know).
    if not b.get("taken_from"):
        b["taken_from"] = owner
    b["prov"] = {"taken": room_id, "day": int(now_min) // 1440,
                 "public": bool(seen_ev)}
    _set_blob(conn, item_id, b)
    name = (item_name or OV.garment_phrase(b.get("values") or {}) or "").strip()
    name = name[:1].lower() + name[1:] if name else name
    if seen_ev and events_out:
        line = phase3_copy("take_seen", seen=events_out[0], item=name)
    else:
        line = phase3_copy("take_quiet", item=name)
    return {"ok": True, "reason": None, "seen": bool(seen_ev),
            "event_id": seen_ev, "owner": owner, "narration": line}


# ---------------------------------------------------------------------------
# Recognition (the NPC prompt; review decision 5)
# ---------------------------------------------------------------------------

def recognised_phrases(conn, speaker_cid, wearer_cid):
    """The phrases of the DISTINCTIVE garments this wearer has on that the
    speaker owns, or that were taken from the speaker — in slot order."""
    if not speaker_cid or not wearer_cid or speaker_cid == wearer_cid:
        return []
    rec = outfit_store.load_outfit(conn, wearer_cid) or {}
    worn = {s: i for s, i in (rec.get("worn") or {}).items()
            if i and i.get("item_id")}
    if not worn or not outfit_store.has_column(conn, "ItemNode", "blob"):
        return []
    by_id = {i["item_id"]: s for s, i in worn.items()}
    mine = set()
    for iid, raw, owner in _rows(
            conn, "MATCH (i:ItemNode) WHERE i.id IN $ids "
                  "OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) "
                  "RETURN i.id, i.blob, o.id", {"ids": list(by_id)}):
        try:
            b = json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            b = {}
        taken = b.get("taken_from") if isinstance(b, dict) else None
        if owner == speaker_cid or taken == speaker_cid:
            mine.add(by_id[iid])
    out = []
    for slot in OC.SLOTS:
        inst = worn.get(slot)
        if slot in mine and OV.is_distinctive(inst):
            ph = OV.garment_phrase(inst)
            if ph:
                out.append(ph)
    return out


def wearer_label(conn, speaker_cid, ch):
    """The wearer as the SPEAKER knows them: the player through
    name_knowledge.perceived_player (unknown: the body lines' own words),
    anyone else through perceived_npc."""
    from db import name_knowledge as nk
    if "Player" in (ch.get("roles") or []):
        try:
            if nk.perceived_player(conn, speaker_cid, ch)["known"]:
                return ch.get("name") or UNKNOWN_PLAYER_LABEL
        except Exception:
            pass
        return UNKNOWN_PLAYER_LABEL
    # Another NPC is named as the BODIES AROUND YOU lines just above name
    # them (by name), so the two lines never disagree about who stands there.
    return ch.get("name") or "someone"


def _viewer_candle(conn, viewer_cid):
    """One candle's weight for a vampire viewer, who sees in the dark as if
    by a candle only he holds (bugs/triaged/20261120-113843-vampires-should-
    get-night-vision); 0 for anyone else. Fail-soft 0."""
    if not viewer_cid:
        return 0.0
    try:
        from db import vampire as _vamp
        return 1.0 if _vamp.is_vampire_cid(conn, viewer_cid) else 0.0
    except Exception:
        return 0.0


def bare_clauses(conn, cids, room_id=None, viewer_cid=None):
    """{cid: clause} for each soul in `cids` wearing nothing, or only its
    underthings — the clause the BODIES AROUND YOU entry carries after the
    posture (DYN_BODIES_NAKED / DYN_BODIES_UNDER). Read fresh from
    Character.clothing (describe_outfit's 'Naked.' - or an older world's
    'Nothing at all.' - / 'Nothing but
    ...'), so an undressing mid-talk shows on the next turn. {} in pitch dark:
    nothing is seen there."""
    cids = [c for c in (cids or []) if c]
    if not cids:
        return {}
    import dialogue_dynamic_prompts as ddp
    out = {}
    try:
        res = conn.execute("MATCH (c:Character) WHERE c.id IN $ids "
                           "RETURN c.id, c.clothing", {"ids": cids})
        while res.has_next():
            cid, txt = res.get_next()
            txt = (txt or "").strip().rstrip(".")
            if txt in (OV.NAKED_TEXT.rstrip("."), OV.LEGACY_NAKED_TEXT.rstrip(".")):
                out[cid] = ddp.DYN_BODIES_NAKED
            elif txt.startswith("Nothing but "):
                out[cid] = ddp.fill(ddp.DYN_BODIES_UNDER,
                                    items=txt[len("Nothing but "):])
    except Exception as exc:
        print(f"[dress] bare clauses skipped: {exc}")
    # the light is read only when someone IS bare - every arrival asks this (review S2)
    if out and room_id:
        try:
            from db import light_state
            if light_state.room_light(
                    conn, room_id,
                    carried=_viewer_candle(conn, viewer_cid))["level"] == "pitch":
                return {}
        except Exception as exc:
            print(f"[dress] bare clause light read skipped: {exc}")
    return out


def recognition_lines(conn, speaker_cid, others, room_id=None, locations=None):
    """One recognition line per OTHER soul present, visible to the speaker
    (not hidden by a sneak) and not in pitch dark, who wears a distinctive
    garment of the speaker's. [] in pitch dark or when nobody does."""
    if not others:
        return []
    if room_id:
        try:
            from db import light_state
            if light_state.room_light(
                    conn, room_id,
                    carried=_viewer_candle(conn, speaker_cid))["level"] == "pitch":
                return []
        except Exception as exc:
            print(f"[dress] recognition light read skipped: {exc}")
    from db import sneak_state as sn
    fort = _fort_of_room(conn, room_id) if room_id else None
    lines = []
    for ch in others:
        wid = ch.get("id")
        if not wid or wid == speaker_cid:
            continue
        if room_id and locations and locations.get(wid) not in (None, room_id):
            continue
        try:
            if not sn.visible_to(conn, speaker_cid, wid, fort):
                continue
        except Exception:
            pass
        phrases = recognised_phrases(conn, speaker_cid, wid)
        if not phrases:
            continue
        line = recognition_line(_cap(wearer_label(conn, speaker_cid, ch)),
                                phrases)
        if line:
            lines.append(line)
    return lines
