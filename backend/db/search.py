"""SEARCH a chamber or a strongbox (cases epic C6b, plan 10p B1).

Things a search can lay a hand on, per soul who keeps the chamber: what lies ITEM_AT the room (never a
chest, strongbox, key or letter), what the soul OWNS that is not a garment / key / letter (a stolen or a
PLANTED thing is owned exactly like a kept one - the finder cannot tell), the garments kept in the room's
chest (dressing's `kept` blob), the newest LETTER_CAP letters the owners hold, and the owners' strongbox
coin. COIN NEVER MOVES (purse.BOX is read only: coin conservation is a core probe).

    authority(conn, pid, room_id, here)           -> (ok, reason, owners)
    search_room(conn, searcher, room_id, case_id) -> {"owners", "items": [...], "box"}
    lord_search / put_on_case / seize / letter_view : the lord in person (cases_api routes)
    officer_search                                 : the `search` mission's resolve (officer_missions)
"""
import json

from db import keys as K
from db import pass_memo

LETTER_CAP = 6
ITEM_CAP = 12
_NOT_THINGS = ("chest", "strongbox", "key", "tinder", "light", "journal")   # never listed, never seized
_HELD_STATES = ("inquiry", "accused", "bound_over", "tried")                  # = cases_api.KNOWN_STATES
SEIZED = "seized"
WITCH_CRAFT_ITEMS = frozenset({"hex_poppet", "slow_poison", "ward_charm"})
WITCH_SIMPLE_ITEMS = frozenset({"fen_nightshade", "grave_moss"})
WITCH_EVIDENCE_KINDS = WITCH_CRAFT_ITEMS | WITCH_SIMPLE_ITEMS
_WITCH_NAME_TOKENS = (
    ("hex poppet", "hex_poppet"), ("hex_poppet", "hex_poppet"), ("poppet", "hex_poppet"),
    ("slow poison", "slow_poison"), ("slow_poison", "slow_poison"),
    ("ward charm", "ward_charm"), ("ward_charm", "ward_charm"),
    ("fen nightshade", "fen_nightshade"), ("fen_nightshade", "fen_nightshade"), ("nightshade", "fen_nightshade"),
    ("grave moss", "grave_moss"), ("grave_moss", "grave_moss"),
)


def witch_evidence_kind(name="", blob=None, bonus=""):
    """Physical witching-item tag (zero oracle on maker, planted_by, or hidden_traits)."""
    b = blob if isinstance(blob, dict) else _blob(blob)
    kind = str(b.get("kind") or "").strip().lower()
    craft = str(b.get("craft") or "").strip().lower()
    if kind == "witch_item" and craft in WITCH_CRAFT_ITEMS:
        return craft
    for key in (craft, str(b.get("good") or "").strip().lower(),
                str(b.get("good_key") or "").strip().lower(),
                str(b.get("item_key") or "").strip().lower(),
                str(b.get("simple") or "").strip().lower(),
                str(bonus or "").strip().lower()):
        if key in WITCH_EVIDENCE_KINDS:
            return key
    low = str(name or "").strip().lower()
    for tok, canon in _WITCH_NAME_TOKENS:
        if tok in low:
            return canon
    return ""


def _is_witch_case(case):
    if not isinstance(case, dict):
        return False
    det = case.get("detail_obj") or {}
    return bool(case.get("crime") in ("heresy", "poison")
                or det.get("witchcraft") or det.get("maleficia"))


@pass_memo.snapshot("search.witch_hot", r"ItemNode|(?:ItemNode|_UNLABELED_)\.(?:blob|name|bonus)\b|OWNS_ITEM|ITEM_AT|SLEEPS_AT|is_dead|noble_visits|travel_stays|merchant_stays|guests")
def _witch_hot_index(conn):
    """Sound negative-filter index: (hot_rooms, hot_cids) that could possibly hold witch evidence."""
    witch_iids, hot_rooms = [], set()
    for iid, name, bonus, raw in K._rows(
            conn, "MATCH (i:ItemNode) RETURN i.id, i.name, coalesce(i.bonus, ''), i.blob"):
        b = _blob(raw)
        if witch_evidence_kind(name, b, bonus):
            witch_iids.append(iid)
            pl = b.get("placed") if isinstance(b.get("placed"), dict) else None
            if pl and pl.get("room"):
                hot_rooms.add(str(pl["room"]))
            if b.get("kept"):
                hot_rooms.add(str(b["kept"]))
    if not witch_iids:
        return (frozenset(), frozenset())
    hot_owners = set()
    for (r,) in K._rows(conn, "MATCH (i:ItemNode)-[:ITEM_AT]->(r:LocationNode) WHERE i.id IN $ids RETURN r.id",
                        {"ids": witch_iids}):
        if r:
            hot_rooms.add(str(r))
    for (o,) in K._rows(conn, "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode) WHERE i.id IN $ids RETURN c.id",
                        {"ids": witch_iids}):
        if o:
            hot_owners.add(str(o))
    if hot_owners:
        o_list = sorted(hot_owners)
        try:
            for (r,) in K._rows(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) WHERE c.id IN $ids RETURN r.id",
                                {"ids": o_list}):
                if r:
                    hot_rooms.add(str(r))
        except Exception:
            pass
        try:
            from db import dressing as _dr_wh
            for oc, bed in (_dr_wh._visit_beds(conn) or {}).items():
                if oc in hot_owners and bed:
                    hot_rooms.add(str(bed))
        except Exception:
            pass
        for raw, r in K._rows(conn, "MATCH (i:ItemNode)-[:ITEM_AT]->(r:LocationNode) WHERE i.bonus = 'strongbox' RETURN i.blob, r.id"):
            if r and str(_blob(raw).get("owner") or "") in hot_owners:
                hot_rooms.add(str(r))
    hot_cids = set(hot_owners)
    if hot_rooms:
        try:
            for (c,) in K._rows(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) WHERE r.id IN $rs RETURN c.id",
                                {"rs": sorted(hot_rooms)}):
                if c:
                    hot_cids.add(str(c))
        except Exception:
            pass
    return (frozenset(hot_rooms), frozenset(hot_cids))


def find_witch_evidence(conn, *, room_id="", person_cid="", exclude=(), include_chamber=False):
    """Zero-oracle scan for physical witching items (placed in room, in chest, or carried).
    Reports ONLY physical possession/location; NEVER inspects planted_by, maker, or hidden_traits."""
    snap = _witch_hot_index(conn)
    if snap is not None:
        _hot_r, _hot_c = snap
        if (not room_id or str(room_id) not in _hot_r) and (not person_cid or str(person_cid) not in _hot_c):
            return []
    ex, found, seen = {str(x) for x in (exclude or ()) if x}, [], set()

    def _add(iid, name, wk, owner, where, spot, rid):
        if iid in seen or owner in ex:
            return
        seen.add(iid)
        found.append({"id": iid, "name": name or wk.replace("_", " "), "witch_kind": wk,
                      "owner": owner, "where": where, "spot": spot, "room_id": rid})

    rooms = [str(room_id)] if room_id else (
        [str(r[0]) for r in K._rows(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) "
                                          "RETURN r.id ORDER BY r.id", {"c": person_cid}) if r and r[0]]
        if person_cid and include_chamber else [])
    for rid in rooms:
        owners = owners_of(conn, rid)
        first = owners[0] if owners else ""
        q_room = (
            ("MATCH (i:ItemNode) WHERE (coalesce(i.blob, '') CONTAINS '\"placed\"' "
             "OR coalesce(i.blob, '') CONTAINS '\"kept\"') AND coalesce(i.blob, '') CONTAINS $r "
             "OPTIONAL MATCH (w:Character)-[:OWNS_ITEM]->(i) "
             "RETURN i.id, i.name, coalesce(i.bonus, ''), i.blob, w.id ORDER BY i.id", False),
            ("MATCH (i:ItemNode)-[:ITEM_AT]->(r:LocationNode {id: $r}) "
             "OPTIONAL MATCH (w:Character)-[:OWNS_ITEM]->(i) "
             "RETURN i.id, i.name, coalesce(i.bonus, ''), i.blob, w.id ORDER BY i.id", True),
        )
        for q, is_at in q_room:
            for iid, name, bonus, raw, ow in K._rows(conn, q, {"r": rid}):
                b = _blob(raw)
                pl = b.get("placed") if isinstance(b.get("placed"), dict) else None
                in_pl = bool(pl and str(pl.get("room") or "") == rid)
                in_ch = (not in_pl) and str(b.get("kept") or "") == rid
                if not is_at and not (in_pl or in_ch):
                    continue
                wk = witch_evidence_kind(name, b, bonus)
                if wk:
                    wh = "placed" if in_pl else ("chest" if in_ch else "room")
                    _add(iid, name, wk, ow if ow in owners else first, wh,
                         str(pl.get("spot") or "floor") if in_pl else wh, rid)
        for o in owners:
            for iid, name, bonus, raw, at in K._rows(
                    conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
                          "OPTIONAL MATCH (i)-[:ITEM_AT]->(x:LocationNode) "
                          "RETURN i.id, i.name, coalesce(i.bonus, ''), i.blob, x.id ORDER BY i.id", {"c": o}):
                b = _blob(raw)
                pl = b.get("placed") if isinstance(b.get("placed"), dict) else None
                if (at and str(at) != rid) or (pl and str(pl.get("room") or "") not in ("", rid)):
                    continue
                wk = witch_evidence_kind(name, b, bonus)
                if wk:
                    wh = "chest" if str(b.get("kept") or "") == rid else "carried"
                    _add(iid, name, wk, o, wh, wh, rid)
    if person_cid and str(person_cid) not in ex:
        for iid, name, bonus, raw, at in K._rows(
                conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
                      "OPTIONAL MATCH (i)-[:ITEM_AT]->(x:LocationNode) "
                      "RETURN i.id, i.name, coalesce(i.bonus, ''), i.blob, x.id ORDER BY i.id", {"c": person_cid}):
            b = _blob(raw)
            pl = b.get("placed") if isinstance(b.get("placed"), dict) else None
            if pl and pl.get("room"):
                continue
            wk = witch_evidence_kind(name, b, bonus)
            if wk:
                wh = "chest" if str(b.get("kept") or "") not in ("", "carried") else "carried"
                _add(iid, name, wk, str(person_cid), wh, wh, str(at or b.get("kept") or ""))
    found.sort(key=lambda e: (e["id"], e["where"]))
    return found


def _blob(raw):
    b = K._blob(raw)
    return b if isinstance(b, dict) else {}


def _is_garment(b):
    try:
        from db import outfit_store
        return bool(outfit_store.is_garment(b))
    except Exception:
        return b.get("kind") == "garment"


def owners_of(conn, room_id, exclude=""):
    """The living souls who keep this room: its sleepers, the dressing chest's owners, and the owners
    of a strongbox that sits in it. Sorted. Read-only."""
    own = set()
    for (c,) in K._rows(conn, "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode {id: $r}) "
                              "WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
                        {"r": room_id}):
        own.add(c)
    try:
        from db import dressing
        own.update(dressing.chest_owners(conn, room_id, exclude=exclude))
    except Exception as exc:
        print(f"[search] chest owners skipped: {exc}")
    for _i, raw in K._rows(conn, "MATCH (i:ItemNode)-[:ITEM_AT]->(r:LocationNode {id: $r}) "
                                 "WHERE i.bonus = 'strongbox' RETURN i.id, i.blob ORDER BY i.id",
                           {"r": room_id}):
        if _blob(raw).get("owner"):
            own.add(_blob(raw)["owner"])
    own.discard(exclude)
    return sorted(o for o in own if o)


def authority(conn, pid, room_id, here):
    """The lord's right to search: he stands in the room, it is the chamber of a soul of his keep (or
    holds a strongbox of one), and it is not his own. -> (ok, plain reason, owners)."""
    if not pid or not room_id:
        return False, "There is no chamber here to search.", []
    if here != room_id:
        return False, "You must stand in the chamber to search it.", []
    own_bed = K._one(conn, "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode {id: $r}) RETURN r.id",
                     {"c": pid, "r": room_id})
    own = bool(own_bed)
    try:
        from db import dressing
        own = own or dressing.is_own_chamber(conn, pid, room_id)
    except Exception:
        pass
    if own:
        return False, "That is your own chamber.", []
    owners = owners_of(conn, room_id, exclude=pid)
    if not owners:
        # a store, cellar or stable of his OWN keep (cases C7a: where a culprit hides a thing) may be searched
        # though no one sleeps there; no one's chamber is wronged by it
        if _in_own_fort(conn, pid, room_id):
            return True, "", []
        return False, "No one keeps his things here.", []
    if not keep_authority(conn, pid, room_id, owners):
        return False, "That chamber is not in your keep to search.", owners
    return True, "", owners


def _ancestors_4(conn, room_id, tree=None):
    """`room_id` plus its CONTAINS ancestors up to 4 hops (replaces CONTAINS*1..4)."""
    out, cur = {room_id}, [room_id]
    for _ in range(4):
        if not cur:
            break
        if tree is not None:
            nxt = [p for n in cur for p in tree[0].get(n, ()) if p not in out]
        else:
            nxt = [r[0] for r in K._rows(conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode) "
                                               "WHERE c.id IN $ids RETURN DISTINCT p.id", {"ids": cur})
                   if r[0] and r[0] not in out]
        out.update(nxt)
        cur = nxt
    return out


def _fort_tree_fast(conn, fort, tree, memo):
    """Fortification + children + grandchildren (mirrors captain._fort_tree_nodes), or None."""
    key = ("tree", fort)
    if key in memo:
        return memo[key]
    if tree is not None:
        if tree[2].get(fort) != "Fortification":
            memo[key] = None; return None
        ch = tree[1]
        nodes = {fort} | {n for s in ch.get(fort, ()) for n in ((s,) + ch.get(s, ()))}
    else:
        row = K._one(conn, "MATCH (f:LocationNode {id: $f}) RETURN f.type", {"f": fort})
        if not row or row[0] != "Fortification":
            memo[key] = None; return None
        c1 = [r[0] for r in K._rows(conn, "MATCH (:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) RETURN s.id", {"f": fort}) if r[0]]
        nodes = {fort} | set(c1)
        if c1:
            nodes.update(r[0] for r in K._rows(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                                                     "WHERE s.id IN $ids RETURN r.id", {"ids": c1}) if r[0])
    memo[key] = nodes
    return nodes


def _owners_in_fort_fast(conn, pid, uniq_owners, nodes, allow_council=False):
    """Indexed owner check equivalent to captain._seat_residents + council_of filter."""
    rows = K._rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                         "AND coalesce(c.council_of, '') IN ['', $p] "
                         "RETURN c.id, coalesce(c.home_id, ''), coalesce(c.council_of, '')",
                   {"ids": uniq_owners, "p": pid})
    if len(rows) < len(uniq_owners):
        return False
    need_cap = [cid for cid, hid, _cof in rows if hid not in nodes]
    need_edge = [cid for cid, hid, cof in rows if hid not in nodes and not (allow_council and cof == pid)]
    if need_edge:
        found = {r[0] for r in K._rows(conn, "MATCH (c:Character)-[:SLEEPS_AT|LOCATED_IN]->(n:LocationNode) "
                                             "WHERE c.id IN $ids AND n.id IN $nodes RETURN DISTINCT c.id",
                                       {"ids": need_edge, "nodes": sorted(nodes)})}
        if len(found) < len(need_edge):
            return False
    if need_cap and K._one(conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) WHERE c.id IN $ids "
                                 "RETURN c.id ORDER BY c.id LIMIT 1", {"ids": need_cap}):
        return False
    return True


def _in_own_fort(conn, pid, room_id):
    """Is the room inside one of the lord's own forts (0..4 CONTAINS hops)? Fail-closed."""
    try:
        from db import strongbox, word
        forts = sorted(strongbox._player_forts(conn))
        if not forts:
            return False
        anc = _ancestors_4(conn, room_id, word.loc_tree(conn))
        return any(f in anc for f in forts)
    except Exception as exc:
        print(f"[search] own fort unread: {exc}")
    return False


def keep_authority(conn, pid, room_id, owners, memo=None):
    """THE search authority (also start_search's): room inside one of the lord's own forts
    (0..4 CONTAINS hops) and every owner is of his household. Fail-closed."""
    memo = {} if memo is None else memo
    if not pid or not room_id or not owners or pid in owners:
        return False
    try:
        from db import strongbox, captain, knights, word
        if "forts" not in memo:
            memo["forts"] = sorted(strongbox._player_forts(conn))
        forts = memo["forts"]
        if not forts:
            return False
        tree = word.loc_tree(conn)
        anc, fast_ok, uniq_owners = _ancestors_4(conn, room_id, tree), getattr(captain._seat_residents, "__module__", "") == "db.captain", sorted(set(owners))
        for fort in forts:
            if fort not in anc:
                continue
            nodes = _fort_tree_fast(conn, fort, tree, memo) if fast_ok else None
            if nodes is not None:
                pfort = memo.get(("pfort", fort))
                if pfort is None:
                    pfort = memo[("pfort", fort)] = bool(knights.is_player_fort(conn, fort))
                if _owners_in_fort_fast(conn, pid, uniq_owners, nodes, allow_council=pfort):
                    return True
                continue
            res = memo.get(("res", fort))
            if res is None:
                res = memo[("res", fort)] = {r[0] for r in captain._seat_residents(conn, fort)}
            if all(o in res and (K._one(conn, "MATCH (c:Character {id: $c}) WHERE coalesce(c.council_of, '') "
                                              "IN ['', $p] RETURN c.id", {"c": o, "p": pid}))
                   for o in uniq_owners):
                return True
    except Exception as exc:
        print(f"[search] keep authority unread: {exc}")
    return False


def held_case(conn, pid, case_id):
    """The case row when the lord holds it (open, and he opened it, was told, accuses or is accused),
    else None: only such a case may mark a thing `tied`."""
    if not case_id:
        return None
    try:
        from db import justice_engine as je
        case = je.case_of(conn, case_id)
        if not case or case["state"] not in _HELD_STATES:
            return None
        det = case.get("detail_obj") or {}
        if (det.get("inquiry") or {}).get("by") == pid or det.get("lord_told") \
                or pid in (case.get("accused_id"), case.get("accuser_id")):
            return case
    except Exception as exc:
        print(f"[search] case unread: {exc}")
    return None


def _letter_gist(b):
    g = str(b.get("gist") or "").strip()
    if g:
        return g
    try:
        from db import letter_form
        return letter_form.first_sentence_gist(b.get("body") or "") or ""
    except Exception:
        return ""


def _room_is_lit(conn, room_id, viewer_cid=None):
    try:
        from db import dressing, light_state
        lv = light_state.room_light(
            conn, room_id, carried=dressing._viewer_candle(conn, viewer_cid)).get("level")
        return str(lv or "lit").lower() not in ("dark", "pitch")
    except Exception:
        return True


def search_room(conn, searcher, room_id, case_id="", lord="", lit=None):
    """{"owners", "items": [{id, name, owner, kind: item|garment|letter, tied, gist?}], "box"}.
    `tied` is computed ONLY against a case the lord holds (`lord`, default the searcher), from that
    deed's trail read once and the item's own `stolen_deed`: the list never betrays what is stolen
    otherwise. Things sort by name then id; the lord's own things and system things are never listed."""
    from db import case_trail
    owners = owners_of(conn, room_id, exclude=searcher)
    case = held_case(conn, lord or searcher, case_id)
    deed = (case or {}).get("deed_id") or ""
    witch_case = _is_witch_case(case)
    taken = set(str(x) for x in (case_trail.trail_of(conn, deed).get("items") or ())) if deed else set()

    def entry(iid, name, owner, kind, blob=None, bonus="", **x):
        wk = witch_evidence_kind(name, blob, bonus) if kind == "item" else ""
        bt = str((blob or {}).get("book_type") or "") if (blob or {}).get("kind") == "statecraft_book" else ""
        tally_tied = bool(bt == "hidden_tally" and case and case.get("crime") == "embezzlement"
                          and (not case.get("accused_id") or case.get("accused_id") == (blob or {}).get("steward_cid")))
        tied = bool((deed and (iid in taken or str((blob or {}).get("stolen_deed") or "") == deed))
                    or (witch_case and wk) or tally_tied)
        if wk:
            x.setdefault("witch_kind", wk)
        if bt:
            x.setdefault("book_type", bt)
        return {"id": iid, "name": name, "owner": owner, "kind": kind, "tied": tied, **x}
    things, seen = [], set()
    first = owners[0] if owners else ""
    skip = {searcher, lord} - {""}

    def system(b):
        if b.get("kind") == "statecraft_book":
            return False
        return bool(b.get("unsellable")) or b.get("kind") in _NOT_THINGS

    def _uncover_if_tally(iid, b):
        if b.get("kind") == "statecraft_book" and b.get("book_type") == "hidden_tally" and b.get("hidden_by"):
            try:
                from db import cooked_books
                cooked_books.uncover_tally(conn, iid, lord or searcher, _day(conn))
            except Exception as exc:
                print(f"[search] tally uncover skipped ({iid}): {exc}")

    q_free = ("WHERE NOT coalesce(i.bonus, '') IN $nt AND NOT i.id STARTS WITH 'ltr_' ")
    for iid, name, bonus, raw, ow in K._rows(conn, "MATCH (i:ItemNode)-[:ITEM_AT]->(r:LocationNode {id: $r}) " + q_free
                                             + "OPTIONAL MATCH (w:Character)-[:OWNS_ITEM]->(i) "
                                             + "RETURN i.id, i.name, coalesce(i.bonus, ''), i.blob, w.id ORDER BY i.id",
                                             {"r": room_id, "nt": list(_NOT_THINGS)}):
        b = _blob(raw)
        if iid in seen or ow in skip or system(b) or _is_garment(b):
            continue
        seen.add(iid)
        _uncover_if_tally(iid, b)
        wk = witch_evidence_kind(name, b, bonus)
        extra = {"where": "chest" if str(b.get("kept") or "") == str(room_id) else "room"} if wk else {}
        things.append(entry(iid, name or "a thing", (ow or first) if (not wk or ow in owners) else first,
                            "item", b, bonus=bonus, **extra))
    for o in owners:
        for iid, name, bonus, raw, at in K._rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) " + q_free
                                                 + "OPTIONAL MATCH (i)-[:ITEM_AT]->(x:LocationNode) "
                                                 + "RETURN i.id, i.name, coalesce(i.bonus, ''), i.blob, x.id ORDER BY i.id",
                                                 {"c": o, "nt": list(_NOT_THINGS)}):
            b = _blob(raw)
            pl = b.get("placed") if isinstance(b.get("placed"), dict) else None
            if iid in seen or system(b) or _is_garment(b) or (at and at != room_id):
                continue
            if pl and str(pl.get("room") or "") not in ("", str(room_id)):
                continue
            seen.add(iid)
            _uncover_if_tally(iid, b)
            wk = witch_evidence_kind(name, b, bonus)
            extra = {"where": "chest" if str(b.get("kept") or "") == str(room_id) else "carried"} if wk else {}
            things.append(entry(iid, name or "a thing", o, "item", b, bonus=bonus, **extra))
    for iid, name, bonus, raw, ow in K._rows(
            conn, "MATCH (i:ItemNode) WHERE (coalesce(i.blob, '') CONTAINS '\"placed\"' "
                  "OR coalesce(i.blob, '') CONTAINS '\"kept\"') AND coalesce(i.blob, '') CONTAINS $r "
                  "OPTIONAL MATCH (w:Character)-[:OWNS_ITEM]->(i) "
                  "RETURN i.id, i.name, coalesce(i.bonus, ''), i.blob, w.id ORDER BY i.id", {"r": str(room_id)}):
        if iid in seen or ow in skip:
            continue
        b = _blob(raw)
        if system(b) or _is_garment(b):
            continue
        pl = b.get("placed") if isinstance(b.get("placed"), dict) else None
        in_placed = bool(pl and str(pl.get("room") or "") == str(room_id))
        in_chest = (not in_placed) and str(b.get("kept") or "") == str(room_id)
        if not (in_placed or in_chest):
            continue
        wk = witch_evidence_kind(name, b, bonus)
        if not wk and b.get("kind") != "statecraft_book":
            continue
        seen.add(iid)
        _uncover_if_tally(iid, b)
        # Zero-oracle: report physical location/room keeper only, never hidden maker or planted_by.
        things.append(entry(iid, name or (wk.replace("_", " ") if wk else "a book"), ow if ow in owners else first,
                            "item", b, bonus=bonus,
                            where="placed" if in_placed else "chest",
                            spot=str(pl.get("spot") or "floor") if in_placed else "chest"))
    things.sort(key=lambda e: (e["name"], e["id"]))
    things = things[:ITEM_CAP]
    try:
        from db import dressing, outfit_store, outfit_values as OV
        for o in owners:
            for iid, inst in dressing._chest_items(conn, o, room_id):
                seen.add(iid)
                things.append(entry(iid, dressing.card(inst).get("name") or "a garment", o, "garment", {}))
        if lit if lit is not None else _room_is_lit(conn, room_id, searcher):
            from db import room_items as RI
            for iid, iname, raw, ow in K._rows(
                    conn, "MATCH (i:ItemNode) WHERE coalesce(i.blob, '') STARTS WITH $p "
                          "AND (coalesce(i.blob, '') CONTAINS '\"in_station\"' OR coalesce(i.blob, '') CONTAINS '\"placed\"') "
                          "AND coalesce(i.blob, '') CONTAINS $r OPTIONAL MATCH (w:Character)-[:OWNS_ITEM]->(i) "
                          "RETURN i.id, i.name, i.blob, w.id ORDER BY i.id",
                    {"p": outfit_store.GARMENT_PREFIX, "r": str(room_id)}):
                b = _blob(raw)
                if iid in seen or ow in skip or not _is_garment(b):
                    continue
                in_st = isinstance(b.get("in_station"), dict) and b["in_station"].get("room") == room_id
                pl = isinstance(b.get("placed"), dict) and b["placed"].get("room") == room_id
                sk, vals = RI._stain_of(b), b.get("values") or {}
                if not ((in_st and sk) or (pl and (sk or OV.is_distinctive(vals)))):
                    continue
                gname = dressing.card(vals).get("name") or iname or "a garment"
                gname += " (bloodstained)" if sk == "blood" else (" (soiled)" if sk == "intimacy" else "")
                seen.add(iid)
                things.append(entry(iid, gname, ow or first, "garment", b, stain=sk,
                                    spot="laundry_basket" if in_st else (b["placed"].get("spot") or "floor")))
    except Exception as exc:
        print(f"[search] garments skipped: {exc}")
    letters = []
    for o in owners:
        for iid, raw in K._rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
                                      "WHERE i.id STARTS WITH 'ltr_' RETURN i.id, i.blob ORDER BY i.id", {"c": o}):
            b = _blob(raw)
            if b.get("kind") == "letter":
                letters.append((-int(b.get("sent_minute") or 0), iid, o, b))
    letters.sort(key=lambda t: (t[0], t[1]))
    for _m, iid, o, b in letters[:LETTER_CAP]:
        things.append(entry(iid, "A letter", o, "letter", b, gist=_letter_gist(b)))
    box = None
    try:
        from db import strongbox
        for o in owners:
            bb = strongbox.read_box(conn, o)
            if bb is not None:
                box = {"owner": o, "coin": max(0, int(bb.get("coin") or 0))}
                break
    except Exception as exc:
        print(f"[search] strongbox skipped: {exc}")
    return {"owners": owners, "items": things, "box": box}


def _day(conn):
    from db import officer_missions as om
    return om._today(conn)


def _record(conn, case_id, items):
    from db import justice_engine as je
    if case_id and items:
        je.add_findings(conn, case_id, items)


def lord_search(conn, pid, room_id, here, case_id=""):
    """The lord searches the chamber he stands in. -> {"ok", "reason"} or the listing, with the findings
    it recorded (an item tied to the case's deed, the strongbox's coin) shown at once."""
    ok, why, _o = authority(conn, pid, room_id, here)
    if not ok:
        return {"ok": False, "reason": why}
    cid_ = case_id if held_case(conn, pid, case_id) else ""     # only a case he holds takes findings
    res = search_room(conn, pid, room_id, cid_)
    day, found = _day(conn), []
    for e in res["items"]:
        if e["kind"] != "letter" and e["tied"]:
            found.append({"k": "item", "c": [e["owner"]] if e["owner"] else [], "r": e["id"], "by": pid, "d": day})
    if res["box"]:
        found.append({"k": "box", "c": [res["box"]["owner"]], "r": str(res["box"]["coin"]), "by": pid, "d": day})
    _record(conn, cid_, found)
    from db import summons      # cases C6c: a search with no cause is a wrong (deed + regard, once)
    summons.on_search(conn, pid, res["owners"], cid_,
                      any(e["tied"] or e.get("book_type") == "hidden_tally" for e in res["items"]), room_id)
    return {"ok": True, "reason": "", "room_id": room_id, "case_id": cid_, **res, "found": found}


def _listed(conn, pid, room_id, here, item_id, case_id=""):
    ok, why, _o = authority(conn, pid, room_id, here)
    if not ok:
        return None, why
    e = next((x for x in search_room(conn, pid, room_id, case_id)["items"] if x["id"] == item_id), None)
    return (e, "") if e else (None, "That is not among the things found here.")


def put_on_case(conn, pid, case_id, item_id, room_id, here):
    """A found thing goes on the case: an `item` (a thing or garment) or a `letter` finding by the lord."""
    from db import justice_engine as je
    import justice_api
    # crime-flow C2.3: only a case the lord KNOWS (his case gate), never a raw read - a covert
    # NPC inquiry must not answer to a guessed id
    if not case_id or not justice_api.case_view(conn, pid, je.case_of(conn, case_id))[0]:
        return {"ok": False, "reason": "There is no such case."}
    e, why = _listed(conn, pid, room_id, here, item_id, case_id)
    if not e:
        return {"ok": False, "reason": why}
    it = {"k": "letter" if e["kind"] == "letter" else "item", "c": [e["owner"]] if e["owner"] else [], "r": e["id"],
          "by": pid, "d": _day(conn)}
    _record(conn, case_id, [it])
    return {"ok": True, "reason": "", "finding": it}


def seize(conn, pid, case_id, item_id, room_id, here):
    """Take a found thing: OWNS_ITEM -> the lord, ITEM_AT removed, blob `seized` = the case id (a
    string, never NULL). Auto-commit statements, no transaction around the blob write."""
    e, why = _listed(conn, pid, room_id, here, item_id, case_id)
    if not e:
        return {"ok": False, "reason": why}
    row = K._one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": item_id})
    b = _blob(row[0]) if row else {}
    conn.execute("MATCH (c:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r", {"i": item_id})
    conn.execute("MATCH (i:ItemNode {id: $i})-[r:ITEM_AT]->(l:LocationNode) DELETE r", {"i": item_id})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) CREATE (c)-[:OWNS_ITEM]->(i)",
                 {"c": pid, "i": item_id})
    b[SEIZED] = str(case_id or "seized")
    b.pop("hidden_by", None)
    from db import room_items
    room_items._cancel_station_job(conn, b, item_id)
    b.pop("in_station", None); b.pop("placed", None)
    if e["kind"] == "garment":
        try:
            from db import outfit_store
            b["kept"], b["carrier"] = outfit_store.CARRIED, pid
        except Exception:
            pass
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": item_id, "b": room_items._dump_blob(b)})
    out = {"ok": True, "reason": "", "item_id": item_id, "name": e["name"]}
    if b.get("kind") == "statecraft_book" and b.get("book_type") == "hidden_tally":
        try:
            from db import cooked_books
            diff = cooked_books.uncover_tally(conn, item_id, pid, _day(conn))
            if diff:
                out["tally"] = diff
        except Exception as exc:
            print(f"[search] tally seize uncover skipped ({item_id}): {exc}")
    return out


def letter_view(conn, pid, letter_id, room_id, here):
    """A found letter as its reader would see it, WITHOUT touching its state (no read mark, nothing
    learned): {id, body, sender, recipient, signed, date, greeting, closing, written_at, form}."""
    from db import post_engine as pe, deeds, letter_form
    try:
        import post_api
        if post_api._too_dark(pid):
            return {"ok": True, "id": letter_id, "refused": True, "narration": "It is too dark to read."}
    except Exception:
        pass
    own = K._one(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.id",
                 {"c": pid, "i": letter_id})
    if not own:
        e, why = _listed(conn, pid, room_id, here, letter_id)
        if not e or e["kind"] != "letter":
            return {"ok": False, "reason": why or "That is not among the things found here."}
    letter = pe.load_letter(conn, letter_id)
    if letter is None:
        return {"ok": False, "reason": "There is no such letter."}
    if pe.unwritten(conn, letter):
        return {"ok": True, "id": letter_id, "refused": True, "narration": "The page is still blank."}
    namer = deeds.viewer_namer(conn, pid)

    def who(c):
        return (namer(c) if c and namer.knows(c) else "") or "a name unknown to you"
    try:
        import post_api
        date = post_api._date_of_minute(letter.get("sent_minute", 0))
    except Exception:
        date = ""
    return {"ok": True, "id": letter_id, "body": letter.get("body", ""), "sender": (who(letter.get("sender_cid")) if letter.get("signed") or letter.get("sender_cid") == pid
                                             else "an unsigned hand"),
            "recipient": who(letter.get("recipient_cid")), "signed": bool(letter.get("signed")),
            "date": date, **letter_form.parts_payload(conn, letter)}


def officer_search(conn, officer, room_id, case_id="", lord=""):
    """What an officer's search turns up (no authority check: the lord sent him): the findings to record
    ({k item|box|letter|witchcraft}, by the officer) plus the raw listing. Items: tied to the held case's deed;
    the box; the newest two letters."""
    res = search_room(conn, officer, room_id, case_id, lord)
    witch_case = _is_witch_case(held_case(conn, lord or officer, case_id))
    day, found = _day(conn), []
    for e in res["items"]:
        if e["kind"] == "letter":
            continue
        if e.get("witch_kind") and witch_case:
            found.append({"k": "witchcraft", "c": [e["owner"]] if e["owner"] else [], "r": e["id"],
                          "by": officer, "d": day, "t": e["name"]})
        elif e["tied"]:         # no case: what he found is boxes and letters, never a deed nobody knows
            found.append({"k": "item", "c": [e["owner"]] if e["owner"] else [], "r": e["id"], "by": officer, "d": day})
    if res["box"]:
        found.append({"k": "box", "c": [res["box"]["owner"]], "r": str(res["box"]["coin"]), "by": officer, "d": day})
    for e in [x for x in res["items"] if x["kind"] == "letter"][:2]:
        found.append({"k": "letter", "c": [e["owner"]], "r": e["id"], "by": officer, "d": day})
    return found, res
