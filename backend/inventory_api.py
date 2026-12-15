"""
Inventory endpoints (M4) over the existing ItemNode / OWNS_ITEM schema.

The player receives a small period-appropriate starter kit the first time
their satchel is opened; items move between characters via /transfer (the
substrate for gifting, trading and idle-AI theft later).
"""
import uuid

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from db import journal_item, keys, light_kit, outfit_store

router = APIRouter()

_conn = None

MAP_ITEM_NAME = "A Traveller's Map of the Realm"


def _starter_kit(seat_name):
    """The signet bears the player's own seat — wizard-chosen, not hardcoded."""
    return [
        (f"Signet Ring of {seat_name}", 120, "authority"),
        ("Travel-worn Leather Satchel", 8, ""),
        ("Silver Denier Purse", 40, ""),
        ("Hunting Knife", 15, "utility"),
        # (The lord's keys are real items now - db/castle_keys office keys; the
        # flavour "Ring of Household Keys" is retired, world doctor 22.)
        # Unfolds into the journey planner — the satchel's road home.
        (MAP_ITEM_NAME, 30, "map"),
    ]


def configure(conn):
    global _conn
    _conn = conn


def _rows(query, params=None):
    res = _conn.execute(query, params or {})
    while res.has_next():
        yield res.get_next()


def _items_of(char_id):
    """The satchel: everything this soul owns EXCEPT garments (clothes-values
    review decision 1 — a garment lives in a chest or on a back, never in the
    satchel). The starter-kit test below reads this too, so a minted wardrobe
    can never pass for the lord's starter kit and deny him his signet."""
    from db import stables as _stables, wardrobe as _wardrobe
    return [
        {"id": r[0], "name": r[1], "value": r[2], "bonus": r[3], "blob": r[4] or ""}
        for r in _rows(
            f"""
            MATCH (c:Character {{id: $cid}})-[:OWNS_ITEM]->(i:ItemNode)
            WHERE {outfit_store.not_garment('i')}
              AND NOT coalesce(i.bonus, '') IN ['chest', 'strongbox']
            RETURN i.id, i.name, i.value, i.bonus, coalesce(i.blob, '')
            """,
            {"cid": char_id},
        )
        # a stablemaster's satchel does not list other men's horses in his livery
        if not _stables.in_livery_of_other(r[4], char_id)
        and not isinstance((_wardrobe._parse_blob(r[4]) or {}).get("placed"), dict)
    ]



# The starter kit is GIVEN ONCE, and the giving is recorded (code review C1):
# the mark rides the lord's light kit — unsellable, so it never passes
# through a fence, and never deleted (a spent tinderbox is refilled in place,
# the lantern too). Testing what he still HOLDS instead let a lord sell every
# starter item and reopen the satchel for a fresh kit: a coin loop.
STARTER_MARK = "starter_kit"


def _starter_marked(char_id):
    return any(r["blob"].get(STARTER_MARK)
               for r in light_kit._kit_rows(_conn, char_id))


def _mark_starter_given(char_id):
    """Stamp the grant on every piece of the light kit (minting the kit
    first if the lord has none — it is his from the first day anyway)."""
    with light_kit._LOCK:
        rows = light_kit._kit_rows(_conn, char_id)
        if not rows:
            light_kit.ensure_light_kit(_conn, char_id)
            rows = light_kit._kit_rows(_conn, char_id)
        for r in rows:
            if not r["blob"].get(STARTER_MARK):
                r["blob"][STARTER_MARK] = True
                light_kit._save(_conn, r["id"], r["blob"])


def _ensure_starter_kit(char_id):
    if _starter_marked(char_id):
        return
    # The lord's lights (db/light_kit.py) can be granted before the satchel
    # is ever opened — the HUD's first read, a candle lit from a click — and
    # must not pass for the starter kit, or a new lord never gets his signet.
    # A predecessor's journal (db/journal_item.py, Epic A) is minted into an
    # heir's satchel at succession and likewise must not deny him his kit.
    # A KEY (db/keys.py, inn-arrival W2a) can be handed him before the satchel
    # is first opened — an inn's chamber key at a halt's booking — and must not
    # pass for the starter kit either (Argon R1: it denied the signet).
    import json as _json
    def _is_starter_horse(item):
        b = item.get("blob")
        if not isinstance(b, str) or "starter_horse" not in b:
            return False
        try:
            return bool(_json.loads(b).get("starter_horse"))
        except Exception:
            return False
    if any(i.get("bonus") not in (light_kit.BONUS_TINDER,
                                  light_kit.BONUS_LIGHT,
                                  "statecraft_book")
           and not journal_item.is_journal(i)
           and not keys.is_key(i)
           and not _is_starter_horse(i)
           for i in _items_of(char_id)):
        # A save from before the mark: he was given his kit. Record it now.
        if light_kit._is_player(_conn, char_id):
            _mark_starter_given(char_id)
        return
    is_player = False
    for r in _rows(
        "MATCH (c:Character {id: $cid}) RETURN 'Player' IN c.roles",
        {"cid": char_id},
    ):
        is_player = bool(r[0])
    if not is_player:
        return
    seat = "the Realm"
    for r in _rows(
        "MATCH (c:Character {id: $cid})-[:HOLDS_TITLE]->(t:TitleNode {tier: 'Count'}) RETURN t.name",
        {"cid": char_id},
    ):
        title_name = r[0] or ""
        if " of " in title_name:
            seat = title_name.split(" of ", 1)[1]
    for name, value, bonus in _starter_kit(seat):
        iid = f"item_{uuid.uuid4().hex[:12]}"
        _conn.execute(
            "CREATE (i:ItemNode {id: $id, name: $name, value: $value, bonus: $bonus})",
            {"id": iid, "name": name, "value": value, "bonus": bonus},
        )
        _conn.execute(
            """
            MATCH (c:Character {id: $cid}), (i:ItemNode {id: $iid})
            CREATE (c)-[:OWNS_ITEM]->(i)
            """,
            {"cid": char_id, "iid": iid},
        )
    # The lord's lights ride in the kit from the first day (room lighting):
    # a tinderbox, a horn lantern and three candles. light_kit mints them
    # (they carry blobs the plain kit rows above do not) — once: idempotent.
    try:
        light_kit.ensure_light_kit(_conn, char_id)
    except Exception as exc:
        print(f"[inventory] light kit not granted: {exc}")
    try:
        _mark_starter_given(char_id)
    except Exception as exc:
        print(f"[inventory] starter kit mark not written: {exc}")
    print(f"Granted starter kit to {char_id}.")


def _ensure_map(char_id):
    """Saves that predate the map still get one — the satchel's road home.
    Idempotent by name; player only."""
    for _ in _rows(
        "MATCH (c:Character {id: $cid})-[:OWNS_ITEM]->(i:ItemNode) "
        "WHERE i.name = $n RETURN i.id",
        {"cid": char_id, "n": MAP_ITEM_NAME},
    ):
        return
    is_player = False
    for r in _rows(
        "MATCH (c:Character {id: $cid}) RETURN 'Player' IN c.roles",
        {"cid": char_id},
    ):
        is_player = bool(r[0])
    if not is_player:
        return
    iid = f"item_{uuid.uuid4().hex[:12]}"
    _conn.execute(
        "CREATE (i:ItemNode {id: $id, name: $name, value: 30, bonus: 'map'})",
        {"id": iid, "name": MAP_ITEM_NAME},
    )
    _conn.execute(
        "MATCH (c:Character {id: $cid}), (i:ItemNode {id: $iid}) "
        "CREATE (c)-[:OWNS_ITEM]->(i)",
        {"cid": char_id, "iid": iid},
    )


def carried_gifts(conn, char_id):
    """The garments this soul may hand over by hand (opt-in `garments=1`, the
    Give-a-thing picker): BOUGHT pieces only (`gar_buy_`, clothes_shop.mint_for
    - never the household's own roll, plain set or knight's harness, all
    `gar_<cid>_`), on his back or on his person (not in a chest, not packed
    with a page). Rows like the satchel's, plus `garment: true`, `worn`, the
    short `name` (the counter's line) and the whole `phrase` (for the hover)."""
    import json
    from db import arms as _arms
    from db import outfit_catalogue as OC
    from db import outfit_values as OV
    if not outfit_store.has_column(conn, "ItemNode", "blob"):
        return []
    res = conn.execute(
        "MATCH (c:Character {id: $cid})-[:OWNS_ITEM]->(i:ItemNode) "
        "WHERE coalesce(i.blob, '') STARTS WITH $p "
        "RETURN i.id, i.name, i.value, coalesce(i.bonus, ''), i.blob ORDER BY i.id",
        {"cid": char_id, "p": outfit_store.GARMENT_PREFIX})
    out = []
    while res.has_next():
        iid, name, value, bonus, raw = res.get_next()
        try:
            b = json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            continue
        if not outfit_store.is_garment(b) or b.get("carrier") != char_id \
                or b.get("kept") not in (outfit_store.CARRIED, outfit_store.WORN):
            continue
        # BOUGHT pieces only: a `gar_buy_` garment, or a Jeweler's good (silver_ring, arm_ring
        # are minted as `item_<hex>` garments that keep their `good_key`: the same rule as
        # dialogue_actions.giftable_item, so the picker lists exactly what may be handed over).
        if not (str(iid).startswith("gar_buy_") or b.get("good_key") in _arms.JEWELLERY_GOODS):
            continue
        inst = b.get("values") or {}
        # (a ring keeps its stone in the picker's line: `trim` holds it on the accessory slots)
        short = OV.garment_phrase(inst, detail=False, neck=False,
                                  trim=inst.get("slot") in OC.ACCESSORY_SLOTS) or (name or "")
        out.append({"id": iid, "name": (short[:1].upper() + short[1:]) if short else "A garment",
                    "phrase": OV.garment_phrase(inst, detail=True) or (name or ""),
                    "value": int(value or 0), "bonus": bonus, "blob": "",
                    "garment": True, "worn": b.get("kept") == outfit_store.WORN,
                    "slot": inst.get("slot")})
    return out


@router.get("/api/keys")
def get_keys():
    """The player's keys (his ring): [{id, name, label, room, structure, issuer}]."""
    from db import castle_keys
    pid = _player_id()
    if not pid:
        return {"keys": []}
    return {"keys": castle_keys.ring_of(_conn, pid)}


@router.get("/api/inventory/{char_id}")
def get_inventory(char_id: str, garments: int = 0):
    if char_id == "player":
        for r in _rows(
            "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id"
        ):
            char_id = r[0]
            break
    exists = False
    for _ in _rows("MATCH (c:Character {id: $cid}) RETURN c.id", {"cid": char_id}):
        exists = True
    if not exists:
        raise HTTPException(status_code=404, detail=f"Character {char_id} not found")
    _ensure_starter_kit(char_id)
    _ensure_map(char_id)
    # Saves that predate the lights still get them (idempotent, player
    # only); a burnt-out candle is settled and the stores restock here.
    try:
        light_kit.ensure_light_kit(_conn, char_id)
    except Exception as exc:
        print(f"[inventory] light kit check skipped: {exc}")
    gold = 0
    for r in _rows("MATCH (c:Character {id: $cid}) RETURN c.gold", {"cid": char_id}):
        gold = r[0] or 0
    items = _items_of(char_id)
    _attach_light_state(items)
    _attach_food(items)
    _attach_statecraft_books(items)
    if garments:
        # Opt-in (the Give-a-thing picker): the bought clothes he carries or
        # wears. The satchel itself never lists a garment.
        try:
            items = items + carried_gifts(_conn, char_id)
        except Exception as exc:
            print(f"[inventory] carried garments skipped: {exc}")
    # A RULER's purse reads at the tier the lord holds of his realm
    # (realm_knowledge): the sum at REAL, a word at KNOWN, nothing below.
    # Anyone who rules nothing, and the lord himself, are unchanged.
    from db import realm_knowledge as _rk
    _viewer = _rk.player_id(_conn)
    _ft = _rk.figures_tier(_conn, _viewer, char_id) if _viewer else _rk.REAL
    if _ft < _rk.REAL:
        gold = _rk.figure_words(_ft, gold, None)[0]
        items = []   # his strongbox, as the dossier's ledger: REAL only
    # NO ONE ELSE'S COIN (cases C2b-1): exact gold only on the viewer's own
    # satchel; another soul's purse is not read here (found by a search, C6b).
    if _viewer and char_id != _viewer:
        gold = None
    if _viewer and char_id == _viewer and not garments:
        _attach_letter_meta(items, char_id)
    out = {"character_id": char_id, "gold": gold, "items": items}
    if _viewer and char_id == _viewer:
        from db import post_engine as _pe_inv
        out["letter_cap"] = _pe_inv.CARRIED_LETTER_CAP
    # THE RING CUT IN A CROWD (inn-arrival W2c) & carried statecraft books lifted (Epic 2.5):
    if _viewer and char_id == _viewer:
        notices = []
        try:
            from db import key_deeds
            line = key_deeds.notice_ring_gone(_conn, char_id)
            if line:
                notices.append(line)
        except Exception as exc:
            print(f"[inventory] ring notice skipped: {exc}")
        try:
            from db import book_espionage
            book_notes = book_espionage.pop_stolen_notices(_conn, char_id)
            if book_notes:
                out["stolen_notices"] = book_notes
                notices.extend(book_notes)
        except Exception as exc:
            print(f"[inventory] stolen book notice skipped: {exc}")
        if notices:
            out["notice"] = " ".join(notices)
    return out


def _attach_letter_meta(items, viewer_cid):
    import datetime
    from db import name_knowledge, post_engine as pe
    for it in items:
        if not str(it.get("id") or "").startswith("ltr_"):
            continue
        b = pe._parse_blob(it.get("blob") or "")
        if not b or isinstance(b.get("placed"), dict):
            continue
        scid, rcid = b.get("sender_cid") or "", b.get("recipient_cid") or ""
        s_lbl = pe._sender_label(_conn, b, viewer_cid) if scid else ""
        r_lbl = (pe._name_of(_conn, rcid) if (rcid == viewer_cid or name_knowledge.knows_name(_conn, viewer_cid, rcid))
                 else "a name unknown to you") if rcid else ""
        sm = int(b.get("sent_minute") or 0)
        d_str = datetime.date.fromordinal(max(1, sm // 1440)).strftime("%d %B %Y") if sm else ""
        it["letter_meta"] = {"sender": s_lbl, "recipient": r_lbl, "date": d_str,
                             "sealed": (b.get("state") or "") not in ("read", "replied", "ignored"),
                             "dir": "out" if scid == viewer_cid else "in",
                             "folder": b.get("folder") or "incoming"}


def _attach_food(items):
    """Each item that is FOOD the satchel can eat carries `food` = the hunger it
    fills (db/trade_catalog.FOOD_VALUE through its blob's good_key), else None:
    the satchel row shows an Eat button for exactly these. A bad mushroom looks
    like any other (nothing here says it is not what it seems)."""
    import json
    from db import wild_menu
    for it in items:
        _gk, val, bad = wild_menu.food_of_item(it.get("blob"))
        it["food"] = val or None
        if bad:
            # the mark stays on the node (eat_item reads it there); the wire's copy
            # of the blob is scrubbed, so a bad mushroom looks like any other
            try:
                b = json.loads(it["blob"])
                b.pop("bad", None)
                it["blob"] = json.dumps(b)
            except (TypeError, ValueError):
                pass


def _attach_statecraft_books(items):
    """Enrich carried statecraft_book satchel items for Inspect / Set on desk actions."""
    import json
    from db import statecraft_books as _sb
    for it in items:
        raw = it.get("blob") or ""
        if it.get("bonus") != _sb.BOOK_BONUS and '"statecraft_book"' not in str(raw): continue
        try: b = json.loads(raw) if isinstance(raw, str) and raw else (raw if isinstance(raw, dict) else {})
        except Exception: b = {}
        if b.get("kind") != _sb.BOOK_KIND and it.get("bonus") != _sb.BOOK_BONUS: continue
        bt = str(b.get("book_type") or "")
        it.update({"book_type": bt, "visual_kind": str(b.get("visual_kind") or _sb.VISUAL_KINDS.get(bt, "ledger_book")),
                   "title_id": str(b.get("title_id") or ""), "source_tid": str(b.get("source_tid") or ""),
                   "copy_kind": str(b.get("copy_kind") or "")})


def _attach_light_state(items):
    """Each light-kit item carries its state in WORDS for the satchel
    (`light`: kind / lit / words / can_light / can_snuff) — the burn is
    derived from the clock, so the client could not work it out itself."""
    now = light_kit._now(_conn)
    for it in items:
        if it.get("bonus") not in (light_kit.BONUS_TINDER,
                                   light_kit.BONUS_LIGHT):
            continue
        b = light_kit._parse(it.get("blob"))
        if b.get("kind") in ("tinderbox", "light"):
            it["light"] = light_kit.item_state({"blob": b}, now)


class TransferRequest(BaseModel):
    from_id: str
    to_id: str
    item_id: str


@router.post("/api/inventory/transfer")
def transfer_item(req: TransferRequest):
    owned = False
    for _ in _rows(
        """
        MATCH (c:Character {id: $cid})-[:OWNS_ITEM]->(i:ItemNode {id: $iid})
        RETURN i.id
        """,
        {"cid": req.from_id, "iid": req.item_id},
    ):
        owned = True
    if not owned:
        raise HTTPException(status_code=400, detail="Item is not owned by the giver")
    if req.item_id.startswith("ltr_") and req.to_id != req.from_id and req.to_id == _player_id():
        from db import post_engine as _pe_tr
        ok_cap, _, cap = _pe_tr.can_carry_letter(_conn, req.to_id)
        if not ok_cap:
            raise HTTPException(status_code=400, detail=f"Satchel already holds {cap} letters")
    _conn.execute(
        """
        MATCH (c:Character {id: $cid})-[r:OWNS_ITEM]->(i:ItemNode {id: $iid})
        DELETE r
        """,
        {"cid": req.from_id, "iid": req.item_id},
    )
    _conn.execute(
        """
        MATCH (c:Character {id: $cid}), (i:ItemNode {id: $iid})
        CREATE (c)-[:OWNS_ITEM]->(i)
        """,
        {"cid": req.to_id, "iid": req.item_id},
    )
    # a key that changed hands changes who passes its door at once (the door
    # law's memos would otherwise hold the old holder for up to ten minutes)
    try:
        if req.item_id.startswith("key_"):
            keys.forget_memos()
    except Exception:
        pass
    return {"status": "ok", "item_id": req.item_id, "new_owner": req.to_id}


# ---------------------------------------------------------------------------
# Eat from the satchel (Open Country phase 6)
# ---------------------------------------------------------------------------

class EatRequest(BaseModel):
    item_id: str


@router.post("/api/inventory/eat")
def eat_from_satchel(req: EatRequest):
    """Eat one FOOD item the lord carries: the loaf, the cheese, the salt fish, the
    honey and what he foraged or fished (db/trade_catalog.FOOD_VALUE). Hunger rises
    by the good's own food value through needs.eat and the item is gone.

    The item must be OWNED by the player (OWNS_ITEM, directed) and be food; a
    refusal is in fiction (HTTP 200, ok False, refused True, a line of narration)
    with nothing moved. Returns {ok, refused, narration, hunger, ate: {good_key,
    name} | null, ill}: `hunger` is the bar after the meal (null if his bars are
    dark), `ill` is true when it was a bad mushroom (a day's sickness)."""
    pid = _player_id()
    if not pid:
        raise HTTPException(status_code=404, detail="No player")
    from db import drama_engine
    from db import wild_menu
    return wild_menu.eat_item(_conn, pid, req.item_id, drama_engine.now_abs(_conn))


# ---------------------------------------------------------------------------
# The lord's carried light (room lighting, WP-INV)
# ---------------------------------------------------------------------------

def _player_id():
    for r in _rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                   "RETURN c.id ORDER BY c.id"):
        return r[0]
    return None


class CarryRequest(BaseModel):
    item_id: str
    action: str  # "light" | "snuff"


@router.post("/api/light/carry")
def carry_light(req: CarryRequest):
    """Light or put out one of the lord's carried lights. Refusals are in
    fiction (HTTP 200, ok False). Returns the narration, any further lines
    (a tinderbox spent, a candle guttered), the item's satchel state and the
    HUD chip's state."""
    pid = _player_id()
    if not pid:
        raise HTTPException(status_code=404, detail="No player")
    if req.action not in ("light", "snuff"):
        raise HTTPException(status_code=400, detail="action is light or snuff")
    events = []
    light_kit.ensure_light_kit(_conn, pid, events=events)
    out = light_kit.set_carried(_conn, pid, req.item_id,
                                req.action == "light", events=events)
    out["events"] = list(events)
    return out


@router.get("/api/light/carried")
def carried_light_state():
    """The HUD chip: the light in the lord's hand, or null. Lines this read
    turns up (a candle burnt down, the stores restocking) ride in `events`."""
    pid = _player_id()
    if not pid:
        return {"carried": None, "events": []}
    events = []
    light_kit.ensure_light_kit(_conn, pid, events=events)
    return {"carried": light_kit.carried_state(_conn, pid, events),
            "events": events}


# ---------------------------------------------------------------------------
# My Father's Journal (Epic A — The Heir, phase A6)
# ---------------------------------------------------------------------------

@router.get("/api/player/journal/item/{item_id}")
def get_journal_item(item_id: str):
    """Read a predecessor's journal item carried in the player's satchel."""
    pid = _player_id()
    if not pid:
        raise HTTPException(status_code=404, detail="No player")
    return journal_item.read(_conn, item_id, pid)
