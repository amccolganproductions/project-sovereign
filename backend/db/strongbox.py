"""
strongbox.py - a soul's KEPT coin lives in a STRONGBOX where he sleeps (cases C2b-2).

A scoped soul's coin splits into the carried purse (Character.gold) and a box: one ItemNode
(id box_<cid>, bonus 'strongbox', blob kind 'strongbox', owner, coin, lock_epoch, room_id) ITEM_AT
the room he SLEEPS_AT. The box is the purse.BOX endpoint, so every move is a purse.transfer and
conserves coin; the owner is handed a key (keys.mint_key, issuer 'strongbox') so theft, giving and a
changed lock work as for a door key. The coin itself is the blob's integer `coin`.

SCOPE (plan 4f.5: 490 `c.gold` reads exist and stay on c.gold): ONLY residents of the player's keep(s)
and souls accused in an open CaseNode, never the player himself. A soul who already has a box stays
scoped. A soul with no bed (no SLEEPS_AT) keeps his coin on his person: no box.

THE FLOW: `deposit_all` (the daily pass, and just before the month's burglaries) moves a scoped soul's
purse above his carry allowance into his box. `withdraw_all` (the top of the monthly account) empties
every box back into its purse so the month's wage, spend, tax and loan readers, which read c.gold,
see the whole of a man's wealth. Readers that must see the box between (fines, penance, burglary,
moneylenders, the estate of the dead) use purse.total_wealth / draw_from_soul / ensure_in_purse.
"""
import json

from db import keys as K

BOX_KIND = "strongbox"
ISSUER_BOX = "strongbox"
CARRY_MIN_D = 40        # a soul always carries at least this much in hand
CARRY_MONTHS = 2        # ... or this many months of his station's usual income (soul_spend.INCOME_D)
_OPEN_STATES = ("grievance", "accused", "bound_over", "tried")


def box_id(cid):
    return f"box_{cid}"


def read_box(conn, cid):
    """The box's blob dict, or None when the soul has no box."""
    row = K._one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": box_id(cid)})
    return K._blob(row[0]) if row else None


def sleeping_room(conn, cid):
    row = K._one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) "
                       "RETURN r.id ORDER BY r.id LIMIT 1", {"c": cid})
    return row[0] if row else ""


def box_owners(conn):
    """{cid: coin} of every strongbox that holds coin."""
    out = {}
    for _id, raw in K._rows(conn, "MATCH (i:ItemNode) WHERE i.bonus = 'strongbox' "
                                  "RETURN i.id, i.blob ORDER BY i.id"):
        b = K._blob(raw)
        if b.get("owner") and int(b.get("coin") or 0) > 0:
            out[b["owner"]] = int(b["coin"])
    return out


def _player_forts(conn):
    from db import knights, officer_missions as om
    pid = knights.player_id(conn)
    forts = set()
    if not pid:
        return forts
    seat = om._seat_fort(conn, pid)
    if seat:
        forts.add(seat)
    for (tid,) in K._rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                                "RETURN t.id ORDER BY t.id", {"c": pid}):
        try:
            f = knights.seat_fort_of(conn, tid, holder_cid=pid)
        except Exception:
            f = ""
        if f:
            forts.add(f)
    return forts


def _fort_residents_fast(conn, forts, min_gold=None):
    from db import captain, knights, word
    tree = word.loc_tree(conn)
    if (tree is None or getattr(captain._seat_residents, "__module__", "") != "db.captain"
            or any(tree[2].get(f) != "Fortification" for f in forts)):
        return None
    ch = tree[1]
    nodes = {n for f in forts for s in ((f,) + ch.get(f, ())) for n in ((s,) + (ch.get(s, ()) if s != f else ()))}
    if not nodes:
        return set()
    gflt = " AND coalesce(c.gold, 0) > $g" if min_gold is not None else ""
    p2 = {"nodes": sorted(nodes)} | ({} if min_gold is None else {"g": min_gold})
    p1, out, chk = {**p2, "lord": knights.player_id(conn) or ""}, set(), set()
    for cid, hid in K._rows(
            conn, f"MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                  f"AND (c.home_id IN $nodes OR ($lord <> '' AND coalesce(c.council_of, '') = $lord)){gflt} "
                  f"RETURN c.id, coalesce(c.home_id, '')", p1):
        (out if hid in nodes else chk).add(cid)
    for rel in ("SLEEPS_AT", "LOCATED_IN"):
        for cid, hid in K._rows(
                conn, f"MATCH (c:Character)-[:{rel}]->(n:LocationNode) WHERE n.id IN $nodes "
                      f"AND coalesce(c.is_dead, false) = false{gflt} RETURN c.id, coalesce(c.home_id, '')", p2):
            (out if hid in nodes else chk).add(cid)
    chk -= out
    if chk:
        out.update(chk - {r[0] for r in K._rows(
            conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) WHERE c.id IN $ids RETURN DISTINCT c.id",
            {"ids": sorted(chk)})})
    return out


def scoped_souls(conn, min_gold=None):
    """Who may keep a box today: the living non-player residents of the player's keeps, the accused of
    an open case (an inquiry names no suspect yet), and anyone who already has a box. A set of cids."""
    forts = sorted(_player_forts(conn))
    fast = _fort_residents_fast(conn, forts, min_gold=min_gold) if forts else set()
    if fast is not None:
        out = fast
    else:
        out = set()
        from db import captain
        for fort in forts:
            try:
                out.update(r[0] for r in captain._seat_residents(conn, fort))
            except Exception as exc:
                print(f"[strongbox] residents of {fort} unread: {exc}")
    for (a,) in K._rows(conn, "MATCH (k:CaseNode) WHERE k.state IN $st AND k.accused_id <> '' "
                              "RETURN DISTINCT k.accused_id ORDER BY k.accused_id",
                        {"st": list(_OPEN_STATES)}):
        out.add(a)
    return out


def ensure(conn, cid, scoped=None):
    """The soul's box, made on first need (every STRING column non-null, Kuzu law 10) and its key
    handed to him. -> True when a box exists afterwards; False for an unscoped soul, the player, or
    one with no bed. `scoped`: the caller's own scoped_souls() set when it already holds one (deposit_all
    reads it once for the whole loop); None reads it here."""
    if read_box(conn, cid) is not None:
        return True
    if cid not in (scoped if scoped is not None else scoped_souls(conn)):
        return False
    row = K._one(conn, "MATCH (c:Character {id: $c}) WHERE coalesce(c.is_dead, false) = false "
                       "AND NOT 'Player' IN c.roles RETURN c.id", {"c": cid})
    room = sleeping_room(conn, cid) if row else ""
    if not room:
        return False
    bid = box_id(cid)
    # lock_epoch is the BOX'S OWN (not the room's door epoch: the bedroom lock must not kill his box key);
    # unsellable: a box is never a loose floor item (treasury_chest.CONTAINER_BONUSES)
    blob = {"kind": BOX_KIND, "owner": cid, "coin": 0, "lock_epoch": 0, "unsellable": True,
            "room_id": room}
    conn.execute("CREATE (i:ItemNode {id: $id, name: 'A strongbox', value: 0, "
                 "bonus: 'strongbox', blob: $b})", {"id": bid, "b": json.dumps(blob)})
    conn.execute("MATCH (i:ItemNode {id: $i}), (r:LocationNode {id: $r}) "
                 "CREATE (i)-[:ITEM_AT]->(r)", {"i": bid, "r": room})
    K.mint_key(conn, cid, bid, cid, room_id=bid, label="Key to his strongbox", lock_epoch=0,
               issuer=ISSUER_BOX, box_id=bid, owner=cid)
    return True


def carry_allowance(roles, noble, council):
    from db import soul_spend as ss
    inc = ss.INCOME_D.get(ss.station_of([str(r) for r in (roles or [])], bool(noble), bool(council)), 0)
    return max(CARRY_MIN_D, CARRY_MONTHS * int(inc))


def deposit_all(conn):
    """The daily savings: each scoped soul's purse above his carry allowance goes into his box
    (purse.transfer). -> pence moved."""
    from db import purse
    scoped = scoped_souls(conn, min_gold=CARRY_MIN_D)
    ids = sorted(scoped)
    if not ids:
        return 0
    try:
        from db import errand_journey
        escrow = errand_journey.escrowed_coin(conn)
    except Exception:
        escrow = {}
    moved = 0
    for cid, gold, roles, noble, council in K._rows(
            conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                  "AND NOT 'Player' IN c.roles AND coalesce(c.gold, 0) > $f "
                  "RETURN c.id, coalesce(c.gold, 0), c.roles, coalesce(c.is_noble, false), "
                  "coalesce(c.council_of, '') ORDER BY c.id", {"ids": ids, "f": CARRY_MIN_D}):
        keep = carry_allowance(roles, noble, council) + int(escrow.get(cid, 0))
        extra = int(gold) - keep
        if extra > 0 and ensure(conn, cid, scoped):
            moved += purse.transfer(conn, (purse.CHAR, cid), (purse.BOX, cid), extra,
                                    "kept in his strongbox")
    return moved


def withdraw_one(conn, cid):
    """Empty one soul's box into his purse (the estate of the dead; the month). -> pence moved."""
    from db import purse
    n = purse.balance(conn, (purse.BOX, cid))
    if n <= 0:
        return 0
    return purse.transfer(conn, (purse.BOX, cid), (purse.CHAR, cid), n, "his strongbox opened",
                          partial=True)


def withdraw_all(conn):
    """The month's reckoning: every box is emptied into its owner's purse. -> pence moved."""
    return sum(withdraw_one(conn, cid) for cid in sorted(box_owners(conn)))
