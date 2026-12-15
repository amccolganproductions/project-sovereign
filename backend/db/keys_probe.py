"""KEYS PROBE (inn-arrival W2a): a key is an ItemNode the holder owns
(db/keys.py), and the door law reads it beside the role rule (door_locks).

K1  the store: mint / give / take round-trip — every STRING column written
    non-null, is_key, keys_of, holder_of; take is a DETACH DELETE
K2  the inn's chamber door carries a lock; unrented it stands open; rented it
    is LOCKED to a stranger, the carried key opens it, the house's staff pass,
    a guest merely standing in the taproom does not (_town_keys)
K3  a lock_epoch bump kills the old key; a new issue cuts one that opens
K4  a follower passes behind the key-holding lord: main._move_parley_hook and
    idle_engine._advance_follows
K5  a roommate (no key of her own) is never shut in a guest chamber
K6  the starter kit is still granted when a key is already in the satchel
K7  the memos are cleared: holds_key changes the moment a key changes hands,
    and main's floor-doors memo is dropped on a mint
K8  the inn hooks: issue_for_bookings is idempotent and skips the loft;
    expire_due returns a key held in the inn's place and leaves one carried
    off; return_keys takes the house's keys back
K9  the boot migration stamps an older inn's chamber doors and is idempotent
K10 a key is unsellable (trade_engine._offer_for hides it)
K11 (FX-A) a room given up gives its key back (switched, moved to the Loft, a companion moved
    out); a key the lord gave, and a stolen one, the house never takes

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe keys_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  - boots the world copy exactly as uvicorn would

from db import door_locks as dl  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import keys as K  # noqa: E402
from db import lodging as L  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


ph.assert_single_identity()
conn = main.conn
locations = main.character_locations

prow = ph.rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id")
if not prow:
    print("SKIP: no player in this world.")
    sys.exit(0)
pid = prow[0][0]
county = ph.rows(conn, "MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id ORDER BY c.id")[0][0]
souls = [r[0] for r in ph.rows(
    conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
          "AND coalesce(c.is_placeholder, false) = false RETURN c.id ORDER BY c.id LIMIT 60")]
bonded = {r[0] for r in ph.rows(
    conn, "MATCH (a:Character {id: $p})-[:IS_LOVER|CONCUBINE_OF|MARRIED_TO]-(b:Character) RETURN b.id",
    {"p": pid})}
souls = [c for c in souls if c not in bonded]
if len(souls) < 4:
    print("SKIP: fewer than four unbonded souls.")
    sys.exit(0)
STRANGER, KEEPER, DRINKER, MATE = souls[:4]

main.fire_reckoning = lambda *a, **k: None
main.generate_single_character_memory = lambda *a, **k: None


def plant_inn(tag, kind, w, l):
    from db import generate_on_demand as gd
    from db import poi_generator as pg
    from db import venues
    poi_id, sid = f"probe_keys_poi_{tag}", f"probe_keys_inn_{tag}"
    gd._insert_nodes_edges(conn, [{
        "id": poi_id, "name": f"Probe {tag} Inn", "type": "Traveler's Inn", "x": 5.0, "y": 5.0,
        "elevation": 0.0, "local_x": 50.0, "local_y": 50.0, "width": 15.0, "height": 15.0,
        "z_level": 0}], [{"type": "CONTAINS", "from": county, "to": poi_id}])
    blob = {"charter_category": "Function", "charter_subcategory": "Inn",
            "parent_settlement_id": poi_id, "local_x": 50.0, "local_y": 50.0, "angle": 0.0,
            "venue_kind": kind, "venue_grade": kind, "sign_name": venues.sign_name(sid)}
    nodes = [{"id": sid, "name": f"Probe {tag} Inn — Inn", "type": "Structure", "x": 5.0, "y": 5.0,
              "elevation": 0.0, "local_x": 50.0, "local_y": 50.0, "width": float(w),
              "height": float(l), "z_level": 0, "blob": blob}]
    edges = [{"type": "CONTAINS", "from": poi_id, "to": sid}]
    pg.generate_house_interior(nodes, edges, sid, "Inn", 50.0, 50.0, w, l, 0.0, 0.0, poi_id,
                               venue_kind=kind)
    gd._insert_nodes_edges(conn, nodes, edges)
    return poi_id, sid


def rooms_of(sid):
    return {r[1]: (r[0], json.loads(r[2]) if r[2] else {}) for r in ph.rows(
        conn, "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
              "WHERE r.type = 'Room' RETURN r.id, r.name, r.blob ORDER BY r.id", {"s": sid})}


def anchor(cid, node, roles=None):
    """Re-anchor a soul of this COPY at `node` (and give it `roles`)."""
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": cid, "l": node})
    if roles is not None:
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": cid, "r": list(roles)})
    dl.forget_keys()


def clear_keys(cid):
    for k in K.keys_of(conn, cid):
        K.take(conn, k["id"])


poi_a, inn = plant_inn("a", "coaching_inn", 15.0, 20.0)
R = rooms_of(inn)
chambers = sorted(n for n, (_i, b) in R.items() if b.get("room_role") == "guest_chamber")
NOW = L.now_abs(conn)
T0, T1 = NOW - 30, L.lease_end(NOW)
tap = R["Taproom"][0]
# castle-keys W2b: the lord carries his keep's office keys now; this probe is
# about the INN's key, so his satchel starts with none of them.
clear_keys(pid)

try:
    # =======================================================================
    print("\n--- K1. the store ---")
    # =======================================================================
    A = chambers[0]
    room_a, land = K.chamber_door(conn, inn, A)
    kid = K.mint_key(conn, pid, room_a, land, room_id=room_a, label="Key to the Probe Room",
                     issuer="cut", note=None)
    row = ph.rows(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id, i.name, i.value, i.bonus, i.blob",
                  {"i": kid})
    check("K1 mint_key writes a key ItemNode with every STRING column non-null",
          bool(row) and all(v is not None for v in row[0]) and row[0][3] == "key"
          and row[0][2] == 0, str(row))
    kb = json.loads(row[0][4]) if row else {}
    check("K1 ...its blob: kind key, unsellable, the sorted door, room, epoch, label, issuer; a None extra left out",
          kb.get("kind") == "key" and kb.get("unsellable") is True and kb.get("door") == sorted([room_a, land])
          and kb.get("room_id") == room_a and kb.get("lock_epoch") == 0 and kb.get("issuer") == "cut"
          and "note" not in kb, str(kb))
    check("K1 is_key knows it (item row, blob dict, blob string); a plain item is not a key",
          K.is_key({"bonus": "key", "blob": ""}) and K.is_key({"bonus": "", "blob": row[0][4]})
          and K.is_key(kb) and K.is_key(row[0][4]) and not K.is_key({"bonus": "utility", "blob": ""}))
    check("K1 keys_of / holder_of read it", [k["id"] for k in K.keys_of(conn, pid)] == [kid]
          and K.holder_of(conn, kid) == pid)
    check("K1 a key for nobody is never made (no orphan item)",
          K.mint_key(conn, "probe_nobody", room_a, land, room_id=room_a, label="x", issuer="cut") is None)
    check("K1 give moves it (one owner, the new one)",
          K.give(conn, kid, STRANGER) and K.holder_of(conn, kid) == STRANGER
          and len(ph.rows(conn, "MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN c.id",
                          {"i": kid})) == 1 and K.keys_of(conn, pid) == [])
    check("K1 take is a DETACH DELETE: the item and its edge are gone",
          K.take(conn, kid) and not ph.rows(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": kid})
          and K.keys_of(conn, STRANGER) == [])
    check("K1 give / take of a non-key refuse",
          not K.give(conn, "probe_no_item", pid) and not K.take(conn, "probe_no_item"))

    # =======================================================================
    print("\n--- K2. the door law ---")
    # =======================================================================
    check("K2 a planted inn's chamber door carries an iron lock (lock_dc 12)",
          dl.has_lock(conn, room_a, land) and int(ph.rows(
              conn, "MATCH (a:LocationNode {id: $a})-[e:CONNECTS_TO]-(b:LocationNode {id: $b}) "
                    "WHERE e.locked = true RETURN max(e.lock_dc)", {"a": room_a, "b": land})[0][0] or 0) == 12)
    check("K2 ...and the loft / landing / taproom doors do not",
          not dl.has_lock(conn, tap, R["Upper Landing"][0]) if "Upper Landing" in R else True)

    def verdict(who, at=None, locs=None, frm=None):
        return dl.door_verdict(conn, {"id": who}, room_a, NOW if at is None else at,
                               locations=locs or {}, from_room=frm or land)

    check("K2 unrented: the lock is not turned, a stranger walks in",
          not dl.lock_engaged(conn, land, room_a, at_min=NOW) and verdict(STRANGER)[0] is True)
    rec = L.book(inn, A, pid, [pid], T0, T1, 3, conn=conn)
    check("K2 rented: the lock is turned", dl.lock_engaged(conn, land, room_a, at_min=NOW))
    v = verdict(STRANGER)
    check("K2 rented: a stranger is refused by the LOCK (can knock)",
          v[0] is False and v[3] == dl.LOCK and v[2] is True, str(v))
    check("K2 before any key is cut the house lets its BOOKED guest in (an uncut booking never "
          "locks him out); the stranger is still refused",
          verdict(pid)[0] is True and verdict(STRANGER)[3] == dl.LOCK)
    iss = K.issue_for_bookings(conn, inn, [rec], NOW)
    check("K2 issue_for_bookings hands the renter one key named for his room",
          len(iss) == 1 and iss[0]["cid"] == pid and iss[0]["minted"]
          and iss[0]["label"] == (f"Key to {A}" if A.lower().startswith("the ") else f"Key to the {A}"),
          str(iss))
    check("K2 his carried key opens it", verdict(pid)[0] is True and dl.holds_key(conn, pid, land, room_a))
    check("K2 ...from the taproom too (the far ask)", verdict(pid, frm=tap)[0] is True
          and verdict(STRANGER, frm=tap)[0] is False)
    anchor(KEEPER, inn, ["Innkeeper"])
    check("K2 the house's staff pass (the keeper's master: role rule)",
          verdict(KEEPER)[0] is True and dl.holds_key(conn, KEEPER, land, room_a))
    anchor(DRINKER, tap)
    check("K2 a soul merely standing in the inn holds no key to its chambers (_town_keys: staff only)",
          not dl.holds_key(conn, DRINKER, land, room_a) and verdict(DRINKER)[3] == dl.LOCK)
    check("K2 the door reads 'locked' while rented", dl.door_status(conn, land, room_a, NOW) == "locked")
    night = (T0 // 1440) * 1440 + 23 * 60
    if night < T0:
        night += 1440
    if night < T1:
        vn = verdict(STRANGER, at=night, locs={pid: room_a})
        check("K2 ...and the night-bar never governs it: the renter asleep inside, LOCK not night_bar",
              vn[3] == dl.LOCK and verdict(pid, at=night, locs={pid: room_a})[0] is True, str(vn))
    else:
        print("NOTE: the lease holds no 23:00 from this clock; the night case is lodging_probe L10's")

    # =======================================================================
    print("\n--- K3. the lock's epoch ---")
    # =======================================================================
    old = K.keys_of(conn, pid)[0]["id"]
    K.give(conn, old, STRANGER)
    check("K3 (setup) the key opens for whoever carries it; the renter without it is refused (a key is out)",
          verdict(STRANGER)[0] is True and verdict(pid)[3] == dl.LOCK)
    ep = K.bump_lock_epoch(conn, room_a)
    check("K3 a changed lock (epoch bump) kills the old key: refused, though he still carries it",
          ep == 1 and K.lock_epoch(conn, room_a) == 1 and K.holder_of(conn, old) == STRANGER
          and verdict(STRANGER)[3] == dl.LOCK and not dl.holds_key(conn, STRANGER, land, room_a))
    iss2 = K.issue_for_bookings(conn, inn, [rec], NOW)
    check("K3 a new issue cuts the renter a key for the new lock, and it opens; the old still does not",
          len(iss2) == 1 and iss2[0]["minted"] and iss2[0]["key_id"] != old and verdict(pid)[0] is True
          and verdict(STRANGER)[3] == dl.LOCK)
    K.take(conn, old)

    # =======================================================================
    print("\n--- K4. a follower passes behind the key-holding lord ---")
    # =======================================================================
    def tail_note(cid):
        ie._notes.clear()
        ie._note(cid)["follow"] = {
            "t_cid": pid, "t_name": "the lord", "is_player": True, "seeker_name": "her",
            "reason": None, "on_lost": "end", "stalls": 0, "started_min": NOW,
            "last_step_min": NOW - 1, "last_step_tick": -1, "started_tick": ie._pulse_tick["n"],
            "abreast": False, "max_min": 240}

    main.active_parley_members.clear()
    tail_note(MATE)
    locations[MATE] = land
    locations[pid] = room_a
    main._move_parley_hook(land, room_a, "Room", [])
    check("K4 _move_parley_hook: his tail is carried into the locked room his key opened",
          locations.get(MATE) == room_a, str(locations.get(MATE)))
    # and out again: she has no key of her own, he walks out with his
    tail_note(MATE)
    locations[pid] = land
    main._move_parley_hook(room_a, land, "Room", [])
    check("K4 ...and out again behind him in the morning (never shut in)",
          locations.get(MATE) == land, str(locations.get(MATE)))
    # negative: with no key on him she is left at the door
    mine = [k["id"] for k in K.keys_of(conn, pid)]
    K.give(conn, mine[0], STRANGER)
    tail_note(MATE)
    locations[MATE] = land
    locations[pid] = room_a       # (he got in some other way — a knock)
    main._move_parley_hook(land, room_a, "Room", [])
    check("K4 (control) a lord who holds no key does not pass her: she stays at the door",
          locations.get(MATE) == land, str(locations.get(MATE)))
    K.give(conn, mine[0], pid)
    # the idle lane
    tail_note(MATE)
    locations[MATE] = land
    locations[pid] = room_a
    ie._pulse_tick["n"] += 1
    ie._advance_follows(conn, None, locations, [], pid, [], NOW + 1)
    check("K4 idle_engine._advance_follows: she steps in where the one she follows holds the key",
          locations.get(MATE) == room_a, str(locations.get(MATE)))
    K.give(conn, mine[0], STRANGER)
    tail_note(MATE)
    locations[MATE] = land
    ie._pulse_tick["n"] += 1
    ie._advance_follows(conn, None, locations, [], pid, [], NOW + 2)
    check("K4 (control) ...and does not when he holds none",
          locations.get(MATE) == land, str(locations.get(MATE)))
    K.give(conn, mine[0], pid)
    ie._notes.clear()

    # =======================================================================
    print("\n--- K5. nobody is shut in a guest chamber ---")
    # =======================================================================
    check("K5 a keyless roommate inside a rented, locked chamber is not shut in",
          dl.lock_engaged(conn, room_a, land, at_min=NOW)
          and dl.shut_in(conn, MATE, room_a, NOW, {MATE: room_a}) is False)
    check("K5 ...and her step out of it is allowed",
          dl.door_verdict(conn, {"id": MATE}, land, NOW, locations={MATE: room_a},
                          from_room=room_a)[0] is True)

    # =======================================================================
    print("\n--- K6. the starter kit ---")
    # =======================================================================
    import inventory_api as inv
    for it in inv._items_of(pid):
        conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": it["id"]})
    K.issue_for_bookings(conn, inn, [rec], NOW)          # a key is in the satchel first
    check("K6 (setup) the satchel holds only the key", [i for i in inv._items_of(pid)]
          and all(K.is_key(i) for i in inv._items_of(pid)))
    inv._ensure_starter_kit(pid)
    names = [i["name"] for i in inv._items_of(pid)]
    check("K6 the starter kit is still granted with a key already carried (the signet among it)",
          any(n.startswith("Signet Ring") for n in names), str(names))

    # =======================================================================
    print("\n--- K7. the memos ---")
    # =======================================================================
    kk = K.keys_of(conn, pid)[0]["id"]
    check("K7 (setup) he holds it", dl.holds_key(conn, pid, land, room_a))
    K.give(conn, kk, STRANGER)
    check("K7 holds_key changes at once when the key changes hands (no 30 s staleness)",
          not dl.holds_key(conn, pid, land, room_a) and dl.holds_key(conn, STRANGER, land, room_a))
    K.give(conn, kk, pid)
    check("K7 ...and back", dl.holds_key(conn, pid, land, room_a))
    main._FLOOR_DOORS_MEMO[("probe", 0, 0, "")] = [("x", "y", "open")]
    k2 = K.mint_key(conn, MATE, room_a, land, room_id=room_a, label="Key to the copy", issuer="cut")
    check("K7 a mint drops main's floor-doors memo", ("probe", 0, 0, "") not in main._FLOOR_DOORS_MEMO)
    K.take(conn, k2)

    # =======================================================================
    print("\n--- K8. the inn hooks ---")
    # =======================================================================
    before = len(K.keys_of(conn, pid))
    again = K.issue_for_bookings(conn, inn, [rec], NOW)
    check("K8 issue_for_bookings is idempotent (re-dates, mints none)",
          len(again) == 1 and not again[0]["minted"] and len(K.keys_of(conn, pid)) == before)
    loft = L.book(inn, L.LOFT_NAME, pid, [MATE], T0, T1, 1, conn=conn)
    check("K8 the Common Loft gets no key", K.issue_for_bookings(conn, inn, [loft], NOW) == []
          and K.keys_of(conn, MATE) == [])
    B = chambers[1]
    rec_b = L.book(inn, B, pid, [MATE], T0, T1, 3, conn=conn)
    ib = K.issue_for_bookings(conn, inn, [rec_b], NOW)
    check("K8 a companion in her OWN chamber (the lord not in its party) is handed its key",
          len(ib) == 1 and ib[0]["cid"] == MATE, str(ib))
    # the night-bar never governs a key-locked inn chamber (Argon R1): the lord holding a key to his
    # sister's solo chamber is not "barred from within" at night while she sleeps in it
    room_b, land_b = K.chamber_door(conn, inn, B)
    fday = (NOW // 1440 + 30) * 1440
    f_night = fday + 23 * 60
    rec_f = L.book(inn, B, pid, [MATE], fday + 20 * 60, fday + 1440 + 12 * 60, 3, conn=conn)
    kf = K.mint_key(conn, pid, room_b, land_b, room_id=room_b, label="Key to her chamber", issuer="cut")
    vf = dl.door_verdict(conn, {"id": pid}, room_b, f_night, locations={MATE: room_b}, from_room=land_b)
    vs = dl.door_verdict(conn, {"id": STRANGER}, room_b, f_night, locations={MATE: room_b},
                         from_room=land_b)
    check("K8 at night, she asleep inside, a key-holder NOT of her party passes (the lock governs, "
          "not the night-bar); a stranger is LOCKED out",
          vf[0] is True and vs[3] == dl.LOCK, f"{vf} {vs}")
    K.take(conn, kf)
    L.cancel([rec_f["id"]] if rec_f else [], conn=conn)
    # an earlier guest's key, still out, when the room is let again: returned in place, re-locked if gone
    noon = T1 + 1
    inside = {pid: room_a, MATE: land}
    far = ph.rows(conn, "MATCH (c:LocationNode) WHERE c.type = 'County' AND c.id <> $c "
                        "RETURN c.id ORDER BY c.id LIMIT 1", {"c": county})
    far = far[0][0] if far else None
    out_ = K.expire_due(conn, noon, locations={pid: room_a, MATE: far} if far else inside)
    check("K8 noon: a key still held in the inn is returned quietly (listed for the caller)",
          any(r["cid"] == pid for r in out_) and not [k for k in K.keys_of(conn, pid)
                                                      if k["blob"].get("issuer") == "inn"], str(out_))
    if far:
        check("K8 ...one carried OUT of the inn's place is left for the theft lane, not deleted",
              not any(r["cid"] == MATE for r in out_) and len(K.keys_of(conn, MATE)) == 1)
    rb = K.return_keys(conn, inn)
    check("K8 return_keys takes the house's keys back", any(r["cid"] == MATE for r in rb)
          and K.keys_of(conn, MATE) == [])
    # re-let with a key still out: the keeper changes the lock
    L.cancel([b["id"] for b in L.bookings_for(inn, NOW, conn=conn)], conn=conn)
    rec1 = L.book(inn, A, pid, [pid], T0, T1, 3, conn=conn)
    K.issue_for_bookings(conn, inn, [rec1], NOW)
    gone = K.keys_of(conn, pid)[0]["id"]
    K.give(conn, gone, STRANGER)
    if far:
        locations[STRANGER] = far
    L.cancel([rec1["id"]], conn=conn)
    rec2 = L.book(inn, A, MATE, [MATE], T0, T1, 3, conn=conn)
    ep_before = K.lock_epoch(conn, room_a)
    K.issue_for_bookings(conn, inn, [rec2], NOW, locations=locations)
    if far:
        check("K8 re-let while an earlier guest rode off with the key: the lock is changed, his key opens nothing",
              K.lock_epoch(conn, room_a) == ep_before + 1 and not dl.holds_key(conn, STRANGER, land, room_a)
              and dl.holds_key(conn, MATE, land, room_a))
    K.return_keys(conn, inn)
    for c in (STRANGER, MATE, pid):
        clear_keys(c)
    L.cancel([b["id"] for b in L.bookings_for(inn, NOW, conn=conn)], conn=conn)

    # =======================================================================
    print("\n--- K11 (FX-A). a room given up gives its key back ---")
    # =======================================================================
    locations[pid] = tap
    locations[MATE] = tap
    B = chambers[1]
    r_a = L.book(inn, A, pid, [pid], T0, T1, 3, conn=conn)
    L.sync_keys(conn, inn, NOW, locations=locations)
    ka = [k["id"] for k in K.keys_of(conn, pid) if k["blob"].get("room_name") == A]
    # he switches to the other chamber (the counter rewrites the ledger: the old booking goes)
    L.cancel([r_a["id"]], conn=conn)
    r_b = L.book(inn, B, pid, [pid], T0, T1, 3, conn=conn)
    L.sync_keys(conn, inn, NOW, locations=locations)
    names = sorted(k["blob"].get("room_name") for k in K.keys_of(conn, pid))
    check("K11 a room switched: the vacated chamber's key goes back, the new one is cut",
          len(ka) == 1 and K.holder_of(conn, ka[0]) is None and names == [B], str(names))
    # down to the Common Loft: no chamber booked at all
    L.cancel([r_b["id"]], conn=conn)
    L.book(inn, L.LOFT_NAME, pid, [pid], T0, T1, 1, conn=conn)
    L.sync_keys(conn, inn, NOW, locations=locations)
    check("K11 moved to the Common Loft: no chamber key left on him", K.keys_of(conn, pid) == [])
    L.cancel([b["id"] for b in L.bookings_for(inn, NOW, conn=conn)], conn=conn)
    # a companion moved out of a chamber that stays booked: hers goes back
    r_ab = L.book(inn, A, pid, [pid, MATE], T0, T1, 3, conn=conn)
    kmate = K.mint_key(conn, MATE, room_a, land, room_id=room_a, label="Key to her copy", issuer="inn",
                       structure_id=inn, room_name=A)
    L.cancel([r_ab["id"]], conn=conn)
    L.book(inn, A, pid, [pid], T0, T1, 3, conn=conn)
    L.sync_keys(conn, inn, NOW, locations=locations)
    check("K11 a companion no longer in the room's party gives its key back",
          K.holder_of(conn, kmate) is None and len(K.keys_of(conn, pid)) == 1)
    # what the house never takes: a key HE gave her (his party's), a STOLEN one
    kg = K.keys_of(conn, pid)[0]["id"]
    K.give(conn, kg, MATE)
    bg = dict(K.keys_of(conn, MATE)[0]["blob"])
    bg["given_by"] = pid
    K._set_blob(conn, kg, bg)
    L.sync_keys(conn, inn, NOW, locations=locations)
    check("K11 a key the lord GAVE a soul is not taken from her while his room stands booked",
          K.holder_of(conn, kg) == MATE)
    bs = dict(K.keys_of(conn, MATE)[0]["blob"])
    bs.pop("given_by", None)
    bs.update({"stolen_from": pid, "stolen_deed": "deed_probe_k11", "noticed": False})
    K._set_blob(conn, kg, bs)
    L.cancel([b["id"] for b in L.bookings_for(inn, NOW, conn=conn)], conn=conn)
    L.sync_keys(conn, inn, NOW, locations=locations)
    check("K11 a STOLEN key stays in the thief's pocket when the room is given up (the house never "
          "knew it went)", K.holder_of(conn, kg) == MATE,
          f"{K.holder_of(conn, kg)} {[k['blob'] for k in K.keys_of(conn, MATE)]}")
    for c in (STRANGER, MATE, pid):
        clear_keys(c)
    L.cancel([b["id"] for b in L.bookings_for(inn, NOW, conn=conn)], conn=conn)

    # =======================================================================
    print("\n--- K9. the boot migration ---")
    # =======================================================================
    poi_b, inn_b = plant_inn("b", "alehouse", 11.0, 15.0)
    Rb = rooms_of(inn_b)
    gids = [i for _n, (i, b) in Rb.items() if b.get("room_role") == "guest_chamber"]
    for g in gids:
        # two DIRECTED sets: an undirected SET on CONNECTS_TO trips a Kuzu assertion
        conn.execute("MATCH (a:LocationNode)-[e:CONNECTS_TO]->(b:LocationNode {id: $g}) "
                     "SET e.locked = false, e.lock_dc = 0", {"g": g})
        conn.execute("MATCH (b:LocationNode {id: $g})-[e:CONNECTS_TO]->(a:LocationNode) "
                     "SET e.locked = false, e.lock_dc = 0", {"g": g})
    dl._LOCK_MEMO.clear()
    dl._GEO.clear()
    check("K9 (setup) an 'older' inn: its chamber doors carry no lock",
          gids and not any(dl.has_lock(conn, g, K.chamber_door(conn, inn_b, n)[1])
                           for n, (g, b) in Rb.items() if b.get("room_role") == "guest_chamber"))
    n1 = K.ensure_inn_chamber_locks(conn)
    check("K9 the migration stamps exactly that inn's chamber doors (nothing else in the world)",
          n1 == len(gids) and all(dl.has_lock(conn, g, K.chamber_door(conn, inn_b, n)[1])
                                  for n, (g, b) in Rb.items() if b.get("room_role") == "guest_chamber"),
          f"{n1} vs {len(gids)}")
    check("K9 ...and is idempotent", K.ensure_inn_chamber_locks(conn) == 0)
    from db import world_doctors as wd
    check("K9 it is a registered MIGRATION doctor at the current world revision",
          any(d.name == "inn-chamber-locks" and d.phase == wd.MIGRATION
              and d.revision <= wd.WORLD_REVISION for d in wd.REGISTRY))

    # =======================================================================
    print("\n--- K10. unsellable ---")
    # =======================================================================
    from db import trade_engine as te
    kb10 = {"kind": "key", "unsellable": True, "door": ["a", "b"], "room_id": "a"}
    check("K10 a key is never offered for (trade_engine._offer_for)",
          te._offer_for(conn, {}, "key_x", "Key", 0, json.dumps(kb10)) == (None, None))
finally:
    try:
        ie._notes.clear()
        main.active_parley_members.clear()
    except Exception:
        pass

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f_ in FAILED:
    print("  FAILED: " + f_)
sys.exit(1 if FAILED else 0)
