"""KEY DEEDS PROBE (inn-arrival W2c): what a key can become (db/key_deeds.py).

KD1 STOLEN: a market crowd's cutpurse takes the lord's whole ring (cutpurse.step -> ring_cut, its
    own die); the thief holds every key and opens the door, the lord does not; the lord is NOT
    told at the theft; the gates (no retinue, he stands in the street, a crowd) hold
KD2 he NOTICES: a locked door the ring would have opened (move_engine._ring_gone) or his satchel
    (inventory_api) - once; a door the ring never opened says nothing; he learns the deed
KD3 GIVEN: give_key moves a key to a soul in his room and she passes the door; a gift deed to a
    non-servant, none to his servant; refused across rooms / for a key he does not carry
KD4 CUT: the key_copy commission at the smith's (6d common price, an hour), collected: a working
    copy, issuer 'cut', same door and lock_epoch; refused early, at a tailor, for a key not his
KD5 CHANGED: change_lock on a door of his keep kills every older key (a copy too), hands him a
    new one, pays the fee; refused for a door not of his keep, a purse too light
KD6 DEMANDED: his servant hands a key back at once; anyone else -> the offer (reach demand_key),
    settled by handshake.settle on her answer: accept moves it, a refusal is a slight; a key to
    none of his doors cannot be demanded
KD7 CARRIED: the muster lists an inn key he still carries; Return works in its town only;
    riding off (ride_off) is the theft deed (facts inn_key) the keeper knows, the lock changed,
    the key dead, idempotent; riding to its own town is not; a halt's keys go back on riding on
FX-A (the diff reviews' fixes; each negative-tested):
KD5+ change_lock only AT his keep; offered with no key on him (change_lock_view, try_door); the
    epoch of the lock's own room moves; one live office key on his ring, no 'lock' twin or dead copy;
    the thief's keys stay in his pocket, dead
KD8 what he may ask back (GET /api/keys/held, demand_key): what he gave, or a theft he knows the
    hand of - never an officer's office key, a companion's own chamber key, an unknown theft
KD9 the muster names a companion as he knows her, lists only those standing there; riding off at
    his order the LORD is the thief; one left behind gives her inn key back in its town
KD10 a stolen key turned at a locked door is a housebreak deed (stolen_key_entry; the move lane)
KD11 the door facts carry ring_gone (a peek); POST /api/keys/try_door is the noticing
KD12 the noon lease gate; noon never deletes a stolen key; sync_keys with no booking revokes; the
    cutpurse ring latch only once he is in the street; reset_town_memos clears the key/door memos;
    parley_turn forwards key_id/key_label

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe key_deeds_probe
"""
import datetime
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

from db import cutpurse as cp  # noqa: E402
from db import deeds  # noqa: E402
from db import door_locks as dl  # noqa: E402
from db import key_deeds as KD  # noqa: E402
from db import keys as K  # noqa: E402
from db import lodging as L  # noqa: E402
from db import probe_fixtures as pf  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


ph.assert_single_identity()
conn = main.conn
locations = main.character_locations

prow = ph.rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id, p.name ORDER BY p.id")
if not prow:
    print("SKIP: no player in this world.")
    sys.exit(0)
pid, pname = prow[0]
county = ph.rows(conn, "MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id ORDER BY c.id")[0][0]
far = ph.rows(conn, "MATCH (c:LocationNode) WHERE c.type = 'County' AND c.id <> $c "
                    "RETURN c.id ORDER BY c.id LIMIT 1", {"c": county})
far = far[0][0] if far else county

main.fire_reckoning = lambda *a, **k: None
main.generate_single_character_memory = lambda *a, **k: None

from db.placeholder_generator import insert_placeholder_char  # noqa: E402

DOB = datetime.date(1030, 5, 1)


def soul(cid, name, roles, noble=False):
    insert_placeholder_char(conn, cid, name, DOB, "Male", is_noble=noble, roles=list(roles), dynasty="")
    return cid


STRANGER = soul("probe_kd_stranger", "Wat Stranger", ["Resident", "Peddler"])
MATE = soul("probe_kd_mate", "Lady Maud", ["Resident"], noble=True)
SERV = soul("probe_kd_serv", "Hob Page", ["Resident", "Page"])
KEEPER = soul("probe_kd_keeper", "Tom Innkeeper", ["Innkeeper"])
SMITH = soul("probe_kd_smith", "Will Smith", ["Resident", "Blacksmith"])
TAILOR = soul("probe_kd_tailor", "Ned Tailor", ["Resident", "Tailor"])
CROWD = [soul(f"probe_kd_crowd{i}", f"Crowd {i}", ["Resident", "Farmer"]) for i in range(10)]
conn.execute("MATCH (c:Character {id: $s}) SET c.serves_cid = $p", {"s": SERV, "p": pid})
conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 5000", {"p": pid})


def gold(cid):
    return int(ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})[0][0])


def place(cid, node):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": cid, "l": node})
    locations[cid] = node
    dl.forget_keys()


def clear_keys(cid):
    for k in K.keys_of(conn, cid):
        K.take(conn, k["id"])


def plant_inn(tag, kind, w, l):
    from db import generate_on_demand as gd
    from db import poi_generator as pg
    from db import venues
    poi_id, sid = f"probe_kd_poi_{tag}", f"probe_kd_inn_{tag}"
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


poi, inn = plant_inn("a", "coaching_inn", 15.0, 20.0)
R = rooms_of(inn)
chambers = sorted(n for n, (_i, b) in R.items() if b.get("room_role") == "guest_chamber")
A = chambers[0]
room_a, land = K.chamber_door(conn, inn, A)
tap = R["Taproom"][0]
NOW = L.now_abs(conn)
T0, T1 = NOW - 30, L.lease_end(NOW)
place(KEEPER, inn)


def mint(holder, label="Key to the Probe Room", **extra):
    return K.mint_key(conn, holder, room_a, land, room_id=room_a, label=label, issuer="cut", **extra)


try:
    # =======================================================================
    print("\n--- KD1. the ring cut in the crowd ---")
    # =======================================================================
    from db import recognition
    from db import town_fair
    street = poi                                   # the crowd's node
    for c in CROWD:
        locations[c] = street
    locations[STRANGER] = street
    locations[pid] = street
    town_fair.VISITING[STRANGER] = {"sid": street, "ord": NOW // 1440, "node": street}
    real_p, real_wet, real_ret, real_day = KD.P_RING_SLOT, cp._wet, recognition.retinue, cp.day_ok
    KD.P_RING_SLOT = 1.0                           # the die always falls (the gates are what is tested)
    cp._wet = lambda *a, **k: 0
    recognition.retinue = lambda *a, **k: []
    clear_keys(pid)
    k1 = mint(pid)
    k2 = K.mint_key(conn, pid, tap, land, room_id=tap, label="Key to the cellar", issuer="cut")
    ORD, SLOT = NOW // 1440, 21
    # the gates first (each must refuse)
    locations[pid] = tap
    g_away = KD.ring_cut(conn, street, locations, pid, NOW, ORD, SLOT)
    locations[pid] = street
    recognition.retinue = lambda *a, **k: [SERV]
    g_ret = KD.ring_cut(conn, street, locations, pid, NOW, ORD, SLOT)
    recognition.retinue = lambda *a, **k: []
    thin = {c: r for c, r in locations.items() if c not in CROWD}
    g_thin = KD.ring_cut(conn, street, thin, pid, NOW, ORD, SLOT)
    KD.P_RING_SLOT = 0.0
    g_die = KD.ring_cut(conn, street, locations, pid, NOW, ORD, SLOT)
    KD.P_RING_SLOT = 1.0
    check("KD1 no ring is cut: he is not in the street / his retinue walks with him / the crowd is "
          "thin / the die does not fall",
          g_away is None and g_ret is None and g_thin is None and g_die is None
          and K.holder_of(conn, k1) == pid, f"{g_away} {g_ret} {g_thin} {g_die}")
    # through cutpurse.step (the one call site), on a market day in the busy hours
    cp.day_ok = lambda *a, **k: True
    cp.reset_memo()
    at = (NOW // 1440) * 1440 + SLOT * cp.SLOT_MIN + 5
    ev = []
    cp.step(conn, street, locations, pid, at, events_out=ev,
            g_date=datetime.date.fromordinal(max(1, at // 1440)))
    did = KD.ring_deed_id(street, at // 1440, SLOT)
    d = deeds.get(conn, did)
    check("KD1 cutpurse.step cuts the lord's ring: the theft deed (victim the lord, facts key_ring)",
          bool(d) and d.get("kind") == "theft" and d.get("victim_id") == pid
          and "key_ring" in (d.get("facts") or ""), str(d))
    check("KD1 the thief holds EVERY key of the ring", K.holder_of(conn, k1) == STRANGER
          and K.holder_of(conn, k2) == STRANGER and K.keys_of(conn, pid) == [])
    check("KD1 ...and opens the door with it; the lord no longer does (inn chamber unrented: ask the key)",
          K.holders_of_door(conn, room_a, land) >= {STRANGER}
          and pid not in K.holders_of_door(conn, room_a, land))
    check("KD1 the lord is NOT told at the theft: no knowledge of the deed, no line",
          deeds.via_of(conn, pid, did) == "" and not any("ring" in str(e).lower() for e in ev), str(ev))
    check("KD1 idempotent: the same slot again cuts nothing", KD.ring_cut(
        conn, street, locations, pid, at, at // 1440, SLOT) is None)

    # =======================================================================
    print("\n--- KD2. he notices ---")
    # =======================================================================
    import move_engine
    check("KD2 a locked door the ring never opened says nothing",
          move_engine._ring_gone(pid, tap, "probe_kd_no_room", NOW) is None
          and deeds.via_of(conn, pid, did) == "")
    line = move_engine._ring_gone(pid, land, room_a, NOW)
    check("KD2 at the locked door his key would have opened he finds the ring gone (narration)",
          line == KD.RING_GONE_LINE, str(line))
    check("KD2 ...he learns the deed (saw_unknown: not the hand); and only once",
          deeds.via_of(conn, pid, did) == "saw_unknown"
          and move_engine._ring_gone(pid, land, room_a, NOW) is None)
    # the satchel: a second theft, noticed by opening it
    k3 = mint(pid)
    did2 = "deed_ring_probe_two"
    KD.take_ring(conn, pid, STRANGER, street, NOW, did2)
    import inventory_api
    inv1 = inventory_api.get_inventory(pid)
    inv2 = inventory_api.get_inventory(pid)
    check("KD2 opening the satchel: the ring is gone, said once",
          inv1.get("notice") == KD.RING_GONE_LINE and "notice" not in inv2
          and deeds.via_of(conn, pid, did2) == "saw_unknown", str(inv1.get("notice")))
    for k in (k1, k2, k3):
        K.take(conn, k)
    KD.P_RING_SLOT, cp._wet, recognition.retinue, cp.day_ok = real_p, real_wet, real_ret, real_day
    town_fair.VISITING.pop(STRANGER, None)

    # =======================================================================
    print("\n--- KD3. given ---")
    # =======================================================================
    place(pid, tap)
    place(MATE, tap)
    place(SERV, tap)
    place(STRANGER, land)
    kg = mint(pid)
    r_away = KD.give_key(conn, pid, kg, STRANGER, locations=locations)
    r_not = KD.give_key(conn, pid, "probe_no_key", MATE, locations=locations)
    check("KD3 refused: to a soul not in his room / a key he does not carry",
          not r_away["ok"] and not r_not["ok"] and K.holder_of(conn, kg) == pid)
    rg = KD.give_key(conn, pid, kg, MATE, locations=locations, now_min=NOW)
    check("KD3 the key moves to her and she passes its door",
          rg["ok"] and K.holder_of(conn, kg) == MATE and MATE in K.holders_of_door(conn, room_a, land)
          and pid not in K.holders_of_door(conn, room_a, land), str(rg))
    gd_ = deeds.get(conn, rg.get("gift") or "")
    check("KD3 to a soul not his servant it is a GIFT deed (the item lane)",
          bool(gd_) and gd_.get("kind") == "gift", str(rg.get("gift")))
    kg2 = mint(pid)
    rs = KD.give_key(conn, pid, kg2, SERV, locations=locations, now_min=NOW)
    check("KD3 to his servant: it moves, no gift deed", rs["ok"] and rs.get("gift") is None
          and K.holder_of(conn, kg2) == SERV, str(rs))

    # =======================================================================
    print("\n--- KD4. a new key cut ---")
    # =======================================================================
    from db import commissions as cm
    from db import recognition as _rec
    from db import trade_engine as te
    _rec_sees = _rec.sees_lord
    _rec.sees_lord = lambda *a, **k: False        # the COMMON price here
    host = poi

    def make_shop(sid, subcat, master):
        pf.create_full(conn, "LocationNode", {
            "id": sid, "name": f"Probe {subcat}", "type": "Structure",
            "blob": json.dumps({"charter_subcategory": subcat, "parent_settlement_id": host})})
        conn.execute("MATCH (s:LocationNode {id: $s}), (n:LocationNode {id: $n}) "
                     "CREATE (s)-[:CONTAINS]->(n)", {"s": host, "n": sid})
        place(master, sid)

    smith, tailor = "loc_probe_kd_smith", "loc_probe_kd_tailor"
    make_shop(smith, "Blacksmith", SMITH)
    make_shop(tailor, "Tailor", TAILOR)
    real_shut = te._holy_shut
    te._holy_shut = lambda *a, **k: None
    clear_keys(pid)
    ko = mint(pid)
    spec = {"kind": "key_copy", "key_id": ko}
    r_t = cm.commission(conn, pid, tailor, spec)
    r_x = cm.commission(conn, pid, smith, {"kind": "key_copy", "key_id": kg})   # MATE holds kg
    check("KD4 refused: at a tailor / for a key he does not carry", not r_t["ok"] and not r_x["ok"],
          f"{r_t} {r_x}")
    ctxt = te.shop_of(conn, smith, lord_cid=pid)
    menu = cm.menu(conn, pid, ctxt)
    check("KD4 the smith's menu offers the copy: the fee, the hour, his keys",
          (menu or {}).get("key_copy", {}).get("minutes") == 60
          and any(k["key_id"] == ko for k in menu["key_copy"]["keys"]), str((menu or {}).get("key_copy")))
    g0 = gold(pid)
    r = cm.commission(conn, pid, smith, spec)
    expect = max(2, int(round(6 * float(ctxt.get("haggle_buy", 1.0)))))
    check("KD4 ordered: the common fee (6d with the day's haggle), half paid, due in 60 minutes",
          r["ok"] and r["price"] == expect and gold(pid) == g0 - r["paid"]
          and r["due_min"] - L.now_abs(conn) in (59, 60, 61), str(r))
    early = cm.collect(conn, pid, smith, r["order_id"])
    view = cm.orders_view(conn, pid, te.shop_of(conn, smith, lord_cid=pid))
    check("KD4 not ready before the hour (collect refused; the counter shows minutes left)",
          not early["ok"] and any(o["id"] == r["order_id"] and not o["ready"] and o.get("minutes_left", 0) > 0
                                  for o in view), f"{early} {view}")
    # 2026-12-07 (Phase C Working Hands commit bb59a8ce): key_copy advances via station_jobs
    # shift-hours worked by the living smith rather than EventNode.detail["due_min"] backdating.
    # Pass a future working-hours timestamp so the smith honestly works the 60-minute job.
    _collect_min = max(int(r["due_min"]) + 5, ((L.now_abs(conn) // 1440) + 1) * 1440 + 12 * 60)
    got = cm.collect(conn, pid, smith, r["order_id"], now_min=_collect_min)
    copy = got.get("item_id")
    cb = (KD._key(conn, copy) or (None, None, {}))[2] if copy else {}
    check("KD4 collected: a COPY (issuer cut, same door, same lock_epoch) in his hand, the rest paid",
          got.get("ok") and K.holder_of(conn, copy) == pid and cb.get("issuer") == "cut"
          and cb.get("door") == sorted([room_a, land]) and cb.get("lock_epoch") == K.lock_epoch(conn, room_a)
          and gold(pid) == g0 - r["price"], f"{got} {cb}")
    K.give(conn, ko, STRANGER)
    check("KD4 the copy opens the door on its own (the original handed away)",
          pid in K.holders_of_door(conn, room_a, land))
    check("KD4 collected once only", not cm.collect(conn, pid, smith, r["order_id"])["ok"])
    te._holy_shut = real_shut
    _rec.sees_lord = _rec_sees

    # =======================================================================
    print("\n--- KD5. the lock changed ---")
    # =======================================================================
    fort = ph.rows(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(:TitleNode)-[:CAPITAL_LOCATION]->"
                         "(cap:LocationNode)-[:CONTAINS]->(f:LocationNode) WHERE f.type = 'Fortification' "
                         "RETURN f.id ORDER BY f.id LIMIT 1", {"p": pid})
    keep_room = keep_other = None
    if fort and KD.keep_lord_of_room(conn, fort[0][0]) == pid:
        rooms = [x[0] for x in ph.rows(
            conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS*1..2]->(r:LocationNode) WHERE r.type = 'Room' "
                  "RETURN DISTINCT r.id ORDER BY r.id", {"f": fort[0][0]})]
        for rid in rooms:
            nb = ph.rows(conn, "MATCH (r:LocationNode {id: $r})-[e:CONNECTS_TO]-(o:LocationNode) "
                               "WHERE o.type = 'Room' RETURN o.id, e.locked ORDER BY o.id", {"r": rid})
            if nb:
                keep_room, keep_other = rid, nb[0][0]
                if not any(x[1] for x in nb):
                    conn.execute("MATCH (a:LocationNode {id: $a})-[e:CONNECTS_TO]->(b:LocationNode {id: $b}) "
                                 "SET e.locked = true, e.lock_dc = 14", {"a": keep_other, "b": keep_room})
                    conn.execute("MATCH (a:LocationNode {id: $a})-[e:CONNECTS_TO]->(b:LocationNode {id: $b}) "
                                 "SET e.locked = true, e.lock_dc = 14", {"a": keep_room, "b": keep_other})
                else:
                    keep_other = next(x[0] for x in nb if x[1])
                break
    if not keep_room:
        print("NOTE: the lord holds no keep with a room door in this world; KD5 keep cases skipped")
    else:
        old = K.mint_key(conn, STRANGER, keep_room, keep_other, room_id=keep_room, label="Key to the solar",
                         issuer="cut")
        cpy = KD.cut_copy(conn, MATE, KD.copy_spec(conn, STRANGER, old)[0])
        check("KD5 (setup) his steward's old key and a copy both open it",
              {STRANGER, MATE} <= K.holders_of_door(conn, keep_room, keep_other))
        from db import castle_keys as CK
        loc_before = locations.get(pid)
        # FX-A: he must stand AT his keep - from the inn's taproom the smith is not his to send for
        place(pid, tap)
        afar = KD.change_lock(conn, keep_room, pid, now_min=NOW, locations=locations)
        check("KD5 (FX-A) refused from away from his keep (no lock changed by letter)",
              not afar["ok"] and "keep" in (afar.get("reason") or "")
              and {STRANGER, MATE} <= K.holders_of_door(conn, keep_room, keep_other), str(afar))
        place(pid, keep_room)
        conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 5", {"p": pid})
        poor = KD.change_lock(conn, keep_room, pid, now_min=NOW, locations=locations)
        conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 5000", {"p": pid})
        notmine = KD.change_lock(conn, room_a, pid, now_min=NOW, locations=locations)
        check("KD5 refused: a purse too light / a door not of his keep (the inn's chamber)",
              not poor["ok"] and not notmine["ok"] and {STRANGER, MATE} <= K.holders_of_door(
                  conn, keep_room, keep_other), f"{poor} {notmine}")
        # his ring is gone (cut, given away): the lock can still be offered at the door
        fort_id = KD._fort_of_room(conn, keep_room)
        CK.reconcile(conn, fort_id, force=True)
        theirs = [k["id"] for k in K.keys_of(conn, pid)
                  if k["blob"].get("door") == sorted([keep_room, keep_other])]
        for kid in theirs:
            K.give(conn, kid, STRANGER)
        view = KD.change_lock_view(conn, pid, keep_room, locations=locations)
        td = KD.try_door(conn, pid, keep_other, keep_room, NOW, locations=locations)
        check("KD5 (FX-A) with NO key to it on him he is still offered the lock change "
              "(GET /api/keys/locks, POST /api/keys/try_door can_change_lock)",
              view["can_change"] and any(d["door"] == sorted([keep_room, keep_other]) for d in view["doors"])
              and td["can_change_lock"] and td["lock_room_id"] in (keep_room, keep_other), f"{view} {td}")
        rooms_k, _dk = CK._keep(conn, fort_id)
        lr = (CK._lock_room(rooms_k, *sorted([keep_room, keep_other]))
              if keep_room in rooms_k and keep_other in rooms_k else keep_room)
        ep_lr = K.lock_epoch(conn, lr)
        # a copy he had cut for himself earlier: dead after the change, and the smith takes it
        K.mint_key(conn, pid, keep_room, keep_other, room_id=lr, label="Key to the solar (copy)",
                   issuer="cut")
        g0 = gold(pid)
        ch = KD.change_lock(conn, keep_room, pid, now_min=NOW, locations=locations)
        holders = K.holders_of_door(conn, keep_room, keep_other)
        check("KD5 changed: every older key dead (the copy too), a new key in HIS hand, the fee paid",
              ch["ok"] and STRANGER not in holders and MATE not in holders and pid in holders
              and gold(pid) == g0 - KD.LOCK_FEE and len(ch.get("keys") or []) >= 1, f"{ch} {holders}")
        check("KD5 (FX-A) the epoch moved on the room the LOCK belongs to (castle_keys._lock_room)",
              K.lock_epoch(conn, lr) == ep_lr + 1 and lr in (ch.get("lock_rooms") or []),
              f"{lr} {ch.get('lock_rooms')}")
        door_ks = [k for k in K.keys_of(conn, pid) if k["blob"].get("door") == sorted([keep_room, keep_other])]
        check("KD5 (FX-A) his ring holds ONE live key to the door, issued by the office (no 'lock' "
              "twin, no dead one beside it)",
              len(door_ks) == 1 and door_ks[0]["blob"].get("issuer") == "office"
              and KD.is_live(conn, door_ks[0]["blob"]), str([k["blob"] for k in door_ks]))
        check("KD5 (FX-A) the keys in the thief's pocket stay there, dead (never deleted by the re-cut)",
              all(K.holder_of(conn, kid) == STRANGER for kid in theirs)
              and STRANGER not in holders, str(theirs))
        again = CK.reconcile(conn, fort_id, force=True)
        door_ks2 = [k for k in K.keys_of(conn, pid) if k["blob"].get("door") == sorted([keep_room, keep_other])]
        check("KD5 (FX-A) a later reconcile cuts him no second key", len(door_ks2) == 1, f"{again}")
        K.take(conn, old)
        K.take(conn, cpy)
        for kid in theirs:
            K.take(conn, kid)
        if loc_before:
            place(pid, loc_before)

    # =======================================================================
    print("\n--- KD6. demanded back ---")
    # =======================================================================
    from db import handshake as hs
    # MATE holds kg (his gift); SERV holds kg2
    rsv = KD.demand_key(conn, pid, SERV, kg2, locations=locations)
    check("KD6 his servant hands it back at once", rsv.get("handed") and K.holder_of(conn, kg2) == pid,
          str(rsv))
    ro = KD.demand_key(conn, pid, MATE, kg, locations=locations)
    check("KD6 anyone else: the offer (reach demand_key) - nothing moves yet",
          ro.get("offer") and ro["reach"]["verb"] == "demand_key" and ro["reach"]["key_id"] == kg
          and K.holder_of(conn, kg) == MATE, str(ro))
    # the parley's chip channel: the token arms the reach (nothing moves); a servant's hands it over
    _player = {"id": pid, "name": pname, "roles": ["Player"]}
    _npcs = [{"id": MATE, "name": "Lady Maud", "roles": []}, {"id": SERV, "name": "Hob Page", "roles": []}]
    tr = main._execute_player_tokens(conn, _player, _npcs, [{"verb": "demand_key", "target_cid": MATE,
                                                             "key_id": kg}], NOW, out={})
    check("KD6 the parley token arms the reach demand_key (pending), nothing moves",
          (tr[3] or {}).get("verb") == "demand_key" and (tr[3] or {}).get("key_id") == kg
          and any(v["verb"] == "demand_key" and v["outcome"] == "pending" for v in tr[5])
          and K.holder_of(conn, kg) == MATE, f"{tr[3]} {tr[5]}")
    KD.give_key(conn, pid, kg2, SERV, locations=locations, now_min=NOW)   # given again (given_by)
    ts = main._execute_player_tokens(conn, _player, _npcs, [{"verb": "demand_key", "target_cid": SERV,
                                                             "key_id": kg2}], NOW, out={})
    check("KD6 ...to his servant the token hands it over at once (done, no reach)",
          ts[3] is None and any(v["verb"] == "demand_key" and v["outcome"] == "done" for v in ts[5])
          and K.holder_of(conn, kg2) == pid, f"{ts[3]} {ts[5]}")
    st = hs.settle(conn, "demand_key", {"id": pid, "name": pname}, {"id": MATE, "name": "Lady Maud"},
                   False, NOW + 3, locations=locations, player_id=pid, stake=ro["reach"])
    sl = [r_[0] for r_ in ph.rows(conn, "MATCH (d:Deed) WHERE d.id STARTS WITH $p RETURN d.id",
                                  {"p": f"deed_keykept_{kg}_"})]
    check("KD6 her refusal (handshake.settle, decline): she keeps it, a SLIGHT is recorded, a line",
          not st["done"] and K.holder_of(conn, kg) == MATE and sl and deeds.get(conn, sl[0])["kind"] == "slight"
          and st.get("line"), f"{st} {sl}")
    st2 = hs.settle(conn, "demand_key", {"id": pid, "name": pname}, {"id": MATE, "name": "Lady Maud"},
                    True, NOW + 4, locations=locations, player_id=pid, stake=ro["reach"])
    check("KD6 her acceptance moves it to him", st2["done"] and K.holder_of(conn, kg) == pid, str(st2))
    check("KD6 (FX-A) a key had back carries no 'given' mark any more (asked of no one afresh)",
          "given_by" not in (KD._key(conn, kg) or (None, None, {}))[2])
    alien = mint(MATE)                                     # a key to none of his doors
    ra = KD.demand_key(conn, pid, MATE, alien, locations=locations)
    place(STRANGER, land)
    K.give(conn, kg, STRANGER)
    _bk = dict(KD._key(conn, kg)[2])
    _bk["given_by"] = pid                                  # his to ask back - but she is not here
    KD._set_blob(conn, kg, _bk)
    rf = KD.demand_key(conn, pid, STRANGER, kg, locations=locations)
    check("KD6 refused: a key to none of his doors / a holder not in his room",
          not ra["ok"] and not rf["ok"] and "not here" in (rf.get("reason") or ""), f"{ra} {rf}")
    K.take(conn, alien)

    # =======================================================================
    print("\n--- KD8 (FX-A). what he may ask back: only what he gave, or a theft he knows ---")
    # =======================================================================
    import keys_api
    keys_api.configure(conn)
    place(pid, tap)
    place(MATE, tap)
    place(SERV, tap)
    place(STRANGER, tap)
    # an officer's own office key; a companion's own inn chamber key; a stolen key, theft unknown
    # (the office key on a door of HIS keep where there is one, the companion's chamber booked by him
    # tonight: exactly what the old rule - "a door of his" - handed him a chip for)
    _oa, _ob = (keep_room, keep_other) if keep_room else (room_a, land)
    off = K.mint_key(conn, SERV, _oa, _ob, room_id=_oa, label="Key to the solar", issuer="office",
                     office="castle", office_holder=SERV)
    rec8 = L.book(inn, A, pid, [MATE], T0, T1, 3, conn=conn)
    ownk = K.mint_key(conn, MATE, room_a, land, room_id=room_a, label="Key to her chamber",
                      issuer="inn", structure_id=inn, room_name=A, booking_id=(rec8 or {}).get("id") or "")
    check("KD8 (setup) the old rule would have named both: a door of his keep, a room he rents",
          (not keep_room or KD.is_his_door(conn, pid, KD._key(conn, off)[2]))
          and KD.is_his_door(conn, pid, KD._key(conn, ownk)[2]))
    stk = mint(pid)
    did8 = "deed_ring_probe_kd8"
    KD.take_ring(conn, pid, STRANGER, tap, NOW, did8)
    held_serv = [x["key_id"] for x in keys_api.get_held(SERV)["keys"]]
    held_mate = [x["key_id"] for x in keys_api.get_held(MATE)["keys"]]
    held_str = [x["key_id"] for x in keys_api.get_held(STRANGER)["keys"]]
    check("KD8 GET /api/keys/held names NO officer's office key, NO companion's own chamber key, "
          "NO stolen key before he knows whose hand took it",
          off not in held_serv and ownk not in held_mate and stk not in held_str,
          f"{held_serv} {held_mate} {held_str}")
    check("KD8 ...and demand_key refuses each of them",
          not KD.demand_key(conn, pid, SERV, off, locations=locations)["ok"]
          and not KD.demand_key(conn, pid, MATE, ownk, locations=locations)["ok"]
          and not KD.demand_key(conn, pid, STRANGER, stk, locations=locations)["ok"]
          and K.holder_of(conn, off) == SERV)
    deeds.learn(conn, pid, did8, "saw_unknown", NOW, queue=False)
    check("KD8 knowing only THAT the ring went (saw_unknown) is not knowing whose hand",
          stk not in [x["key_id"] for x in keys_api.get_held(STRANGER)["keys"]])
    deeds.set_via(conn, pid, did8, "told")
    check("KD8 once he knows the thief (told), the stolen key may be asked of THAT soul",
          stk in [x["key_id"] for x in keys_api.get_held(STRANGER)["keys"]]
          and KD.demand_key(conn, pid, STRANGER, stk, locations=locations)["ok"])
    K.give(conn, stk, MATE)                                # passed on to another: not the thief
    check("KD8 ...but not of another soul it was passed to",
          stk not in [x["key_id"] for x in keys_api.get_held(MATE)["keys"]])
    kgv = mint(pid)
    KD.give_key(conn, pid, kgv, MATE, locations=locations, now_min=NOW)
    check("KD8 a key he GAVE her is his to ask back",
          kgv in [x["key_id"] for x in keys_api.get_held(MATE)["keys"]])
    for kid in (off, ownk, stk, kgv):
        K.take(conn, kid)
    if rec8:
        L.cancel([rec8["id"]], conn=conn)
    for c in (pid, MATE, SERV, STRANGER):
        clear_keys(c)

    # =======================================================================
    print("\n--- KD7. leaving with an inn key ---")
    # =======================================================================
    place(pid, tap)
    rec = L.book(inn, A, pid, [pid], T0, T1, 3, conn=conn)
    K.issue_for_bookings(conn, inn, [rec], NOW)
    ik = [k["id"] for k in K.keys_of(conn, pid) if k["blob"].get("issuer") == "inn"]
    lst = KD.carried_inn_keys(conn, pid, [MATE], locations=locations)
    check("KD7 the muster lists the inn key he still carries, returnable in its town",
          len(ik) == 1 and [x["key_id"] for x in lst] == ik and lst[0]["can_return"]
          and lst[0]["holder_is_lord"], str(lst))
    # the muster panel: travel_api's pending view carries the key while he stands at the muster
    import travel_api as ta
    _saved_trip = ta._load_pending()
    ta._save_pending({"trip_id": "probe_kd_trip", "to_name": "Far", "depart_at": NOW + 600,
                      "muster": {"node": poi, "name": "the yard", "kind": "node"},
                      "row": {"to": far, "from": poi,
                              "party": {"companions": [MATE], "knights": [], "guards": []}}})
    place(pid, poi)
    tp = ta.travel_pending()
    ta._save_pending(_saved_trip)
    place(pid, tap)
    check("KD7 /api/travel/pending lists it (inn_keys) while he stands at the muster",
          tp.get("at_muster") and [x["key_id"] for x in tp.get("inn_keys") or []] == ik,
          str({k: tp.get(k) for k in ("at_muster", "inn_keys")}))
    locations[pid] = far
    away = KD.return_inn_key(conn, pid, ik[0], locations=locations)
    locations[pid] = tap
    check("KD7 Return refused outside the inn's town", not away["ok"] and K.holder_of(conn, ik[0]) == pid,
          str(away))
    back = KD.return_inn_key(conn, pid, ik[0], locations=locations)
    check("KD7 Return in its town: the key goes back to the house", back["ok"]
          and not KD.carried_inn_keys(conn, pid, locations=locations))
    K.issue_for_bookings(conn, inn, [rec], NOW)
    ik2 = [k["id"] for k in K.keys_of(conn, pid) if k["blob"].get("issuer") == "inn"][0]
    home = KD.ride_off(conn, pid, [], poi, NOW)
    check("KD7 riding to the inn's own place is no theft", home == [] and pid in K.holders_of_door(
        conn, room_a, land))
    ep0 = K.lock_epoch(conn, room_a)
    gone = KD.ride_off(conn, pid, [], far, NOW)
    did3 = f"deed_innkey_{ik2}"
    d3 = deeds.get(conn, did3)
    check("KD7 riding off with it: the THEFT deed (facts inn_key), the keeper its victim",
          len(gone) == 1 and bool(d3) and d3.get("kind") == "theft" and "inn_key" in (d3.get("facts") or "")
          and d3.get("victim_id") == KEEPER and deeds.via_of(conn, pid, did3) == "did", str(d3))
    check("KD7 ...known to the keeper", deeds.via_of(conn, KEEPER, did3) == "saw")
    check("KD7 ...the keeper changed the lock: the key is DEAD in his hand",
          K.lock_epoch(conn, room_a) == ep0 + 1 and K.holder_of(conn, ik2) == pid
          and pid not in K.holders_of_door(conn, room_a, land))
    check("KD7 ...and noon never 'returns' the key ridden off with (no lease left on it), even "
          "while the column's live location still reads the inn's place",
          not any(r_["key_id"] == ik2 for r_ in K.expire_due(conn, T1 + 5, locations={pid: tap}))
          and K.holder_of(conn, ik2) == pid)
    check("KD7 ...idempotent: riding on again records nothing more, lists nothing",
          KD.ride_off(conn, pid, [], far, NOW) == [] and KD.carried_inn_keys(conn, pid, locations=locations) == [])
    clear_keys(pid)
    # a halt: the house takes its keys as the party rides on
    K.issue_for_bookings(conn, inn, [rec], NOW)
    hr = KD.halt_ride_on(conn, inn, [pid])
    check("KD7 a halt's keys go back on riding on (no theft)",
          len(hr) == 1 and not [k for k in K.keys_of(conn, pid) if k["blob"].get("issuer") == "inn"]
          and not deeds.get(conn, f"deed_innkey_{hr[0]['key_id']}"))
    L.cancel([b["id"] for b in L.bookings_for(inn, NOW, conn=conn)], conn=conn)

    # =======================================================================
    print("\n--- KD9 (FX-A). a companion's inn key at the muster ---")
    # =======================================================================
    B = chambers[1]
    clear_keys(pid)
    clear_keys(MATE)
    place(pid, tap)
    place(MATE, tap)
    rec_m = L.book(inn, B, pid, [MATE], T0, T1, 3, conn=conn)
    K.issue_for_bookings(conn, inn, [rec_m], NOW)
    mk = [k["id"] for k in K.keys_of(conn, MATE) if k["blob"].get("issuer") == "inn"]
    lm = KD.carried_inn_keys(conn, pid, [MATE], locations=locations)
    check("KD9 the muster names her as he knows her - never her raw id",
          len(mk) == 1 and len(lm) == 1 and lm[0]["holder"] != MATE and lm[0]["holder_name"]
          and MATE not in str(lm[0]["holder"]) and lm[0]["holder_id"] == MATE, str(lm))
    pend = {"trip_id": "probe_kd_trip9", "to_name": "Far", "depart_at": NOW - 5,
            "muster": {"node": poi, "name": "the yard", "kind": "node"}, "answers": {MATE: "yes"},
            "row": {"to": far, "from": poi, "party": {"companions": [MATE], "knights": [], "guards": []}}}
    _saved_trip = ta._load_pending()
    ta._save_pending(pend)
    place(pid, poi)
    tp_far = ta.travel_pending()            # she is still in the taproom: not at the muster yet
    place(MATE, poi)
    tp_here = ta.travel_pending()           # she has come to the yard
    pend_no = dict(pend, answers={MATE: "no"}, declined={MATE: NOW - 30},
                   row=dict(pend["row"], party={"companions": [], "knights": [], "guards": []}))
    ta._save_pending(pend_no)
    tp_no = ta.travel_pending()             # she begged off: she does not ride
    ta._save_pending(_saved_trip)
    # (live smoke 11-12) every soul who will RIDE has her keys named at the muster - set-out
    # holds each to account, so the warning must come first (one listed, two stolen otherwise)
    check("KD9 /api/travel/pending lists the key of a companion who will ride, arrived or not",
          [x["key_id"] for x in tp_far.get("inn_keys") or [] if x["key_id"] in mk] == mk
          and [x["key_id"] for x in tp_here.get("inn_keys") or []] == mk,
          f"{tp_far.get('inn_keys')} | {tp_here.get('inn_keys')}")
    check("KD9 ...but not of one who begged off (she does not ride)",
          not [x for x in tp_no.get("inn_keys") or [] if x["key_id"] in mk], str(tp_no.get("inn_keys")))
    gone9 = KD.ride_off(conn, pid, [MATE], far, NOW)
    d9 = deeds.get(conn, f"deed_innkey_{mk[0]}") if mk else None
    actors9 = [c for c, r_ in deeds.cast_of(conn, d9)] if d9 else []
    check("KD9 she rides off at HIS order: the theft's actor is the LORD, never her",
          len(gone9) == 1 and d9 and pid in actors9 and MATE not in actors9
          and gone9[0]["holder"] == MATE, f"{gone9} {actors9}")
    # left behind in the town: her key goes back to the house there
    clear_keys(MATE)
    place(MATE, tap)
    K.issue_for_bookings(conn, inn, [rec_m], NOW)
    lb = KD.return_left_behind(conn, [MATE], locations=locations)
    check("KD9 a companion left behind (or sent home) gives her inn key back in its town",
          len(lb) == 1 and not [k for k in K.keys_of(conn, MATE) if k["blob"].get("issuer") == "inn"],
          str(lb))
    K.issue_for_bookings(conn, inn, [rec_m], NOW)
    _lb_lo = locations.get(MATE)
    locations[MATE] = far
    lb2 = KD.return_left_behind(conn, [MATE], locations=locations)
    locations[MATE] = _lb_lo
    check("KD9 (control) one already out of the inn's town is not reached by it",
          lb2 == [] and [k for k in K.keys_of(conn, MATE) if k["blob"].get("issuer") == "inn"])
    clear_keys(MATE)
    L.cancel([b["id"] for b in L.bookings_for(inn, NOW, conn=conn)], conn=conn)

    # =======================================================================
    print("\n--- KD10 (FX-A). a stolen key turned at a locked door is housebreaking ---")
    # =======================================================================
    clear_keys(pid)
    place(pid, tap)
    rec10 = L.book(inn, A, pid, [pid], T0, T1, 3, conn=conn)
    K.issue_for_bookings(conn, inn, [rec10], NOW)
    did10 = "deed_ring_probe_kd10"
    KD.take_ring(conn, pid, STRANGER, tap, NOW, did10)
    check("KD10 (setup) the lord's chamber is locked and the thief carries its live key",
          dl.lock_engaged(conn, land, room_a, at_min=NOW) and STRANGER in K.holders_of_door(conn, land, room_a))
    hb = KD.stolen_key_entry(conn, STRANGER, land, room_a, NOW, locations=locations)
    hd = deeds.get(conn, hb or "")
    check("KD10 the thief walks in on the stolen key: a HOUSEBREAK deed (facts stolen_key), the lord "
          "its victim", bool(hd) and hd["kind"] == "housebreak" and "stolen_key" in (hd.get("facts") or [])
          and hd.get("victim_id") == pid, str(hd))
    hb2 = KD.stolen_key_entry(conn, STRANGER, land, room_a, NOW + 20, locations=locations)
    check("KD10 ...once per door a day (the same deed)", hb2 == hb)
    lawful = KD.stolen_key_entry(conn, pid, land, room_a, NOW, locations=locations)
    check("KD10 (control) the booked guest himself records nothing", lawful is None)
    # the move lane: the PLAYER crossing on a stolen key (a key stolen from another soul)
    for k in K.keys_of(conn, STRANGER):
        K.give(conn, k["id"], pid)
        b10 = dict(KD._key(conn, k["id"])[2])
        b10["stolen_from"] = KEEPER
        KD._set_blob(conn, k["id"], b10)
    L.cancel([rec10["id"]], conn=conn)
    rec10b = L.book(inn, A, MATE, [MATE], T0, T1, 3, conn=conn)  # her room now; his key is a thief's
    place(pid, land)
    try:
        move_engine.move_player(room_a, charge_minutes=False, run_schedule=False, run_parley=False)
        moved = True
    except Exception as exc:
        moved = str(exc)
    _hbp = ph.rows(conn, "MATCH (d:Deed) WHERE d.id STARTS WITH $p RETURN d.id ORDER BY d.id",
                   {"p": f"deed_keyhb_{pid}_{sorted([land, room_a])[0]}_{sorted([land, room_a])[1]}_"})
    hbp = deeds.get(conn, _hbp[0][0]) if _hbp else None
    check("KD10 the move lane: walking in on a stolen key records the housebreak",
          moved is True and bool(hbp) and hbp["kind"] == "housebreak", f"{moved} {hbp}")
    place(pid, tap)
    clear_keys(pid)
    L.cancel([rec10b["id"]], conn=conn)

    # =======================================================================
    print("\n--- KD11 (FX-A). the ring found gone at a door the client refuses itself ---")
    # =======================================================================
    clear_keys(pid)
    place(pid, tap)
    rec11 = L.book(inn, A, pid, [pid], T0, T1, 3, conn=conn)
    K.issue_for_bookings(conn, inn, [rec11], NOW)
    did11 = "deed_ring_probe_kd11"
    KD.take_ring(conn, pid, STRANGER, tap, NOW, did11)
    place(pid, land)
    f11 = dl.door_facts(conn, land, room_a, NOW, locations, pid, land)
    f11b = dl.door_facts(conn, land, room_a, NOW, locations, pid, land)
    check("KD11 the locked door's facts carry the ring_gone line (a peek: asked twice, still there, "
          "nothing learned)", f11.get("ring_gone") == KD.RING_GONE_LINE and f11b.get("ring_gone")
          and deeds.via_of(conn, pid, did11) == "", str(f11))
    check("KD11 (control) a stranger's view of the same door carries none",
          dl.door_facts(conn, land, room_a, NOW, locations, MATE, land).get("ring_gone") is None)
    td11 = KD.try_door(conn, pid, land, room_a, NOW, locations=locations)
    check("KD11 trying the door (POST /api/keys/try_door) is the noticing: the line, the deed learned "
          "(saw_unknown)", td11["ring_gone"] == KD.RING_GONE_LINE and not td11["holds_key"]
          and deeds.via_of(conn, pid, did11) == "saw_unknown", str(td11))
    check("KD11 ...and the facts drop it once noticed",
          dl.door_facts(conn, land, room_a, NOW, locations, pid, land).get("ring_gone") is None
          and KD.try_door(conn, pid, land, room_a, NOW, locations=locations)["ring_gone"] is None)
    place(pid, tap)
    clear_keys(STRANGER)
    L.cancel([rec11["id"]], conn=conn)

    # =======================================================================
    print("\n--- KD12 (FX-A). the noon lease gate, the stolen key at noon, the ring latch, memos ---")
    # =======================================================================
    clear_keys(pid)
    place(pid, tap)
    rec12 = L.book(inn, A, pid, [pid], T0, T1, 3, conn=conn)
    K.issue_for_bookings(conn, inn, [rec12], NOW)
    check("KD12 after a key change the gate asks (memo dropped)", K.lease_due(NOW))
    K.expire_due(conn, NOW, locations=locations)
    check("KD12 before the lease end no scan is needed; at it, one is",
          not K.lease_due(NOW + 1) and K.lease_due(T1), f"{K._LEASE_MEMO}")
    KD.take_ring(conn, pid, STRANGER, tap, NOW, "deed_ring_probe_kd12")
    stolen12 = [k["id"] for k in K.keys_of(conn, STRANGER)]
    L.cancel([rec12["id"]], conn=conn)
    ret12 = K.expire_due(conn, T1 + 5, locations={STRANGER: tap})
    check("KD12 noon never deletes a STOLEN inn key (it stays in the thief's pocket, unnoticed)",
          stolen12 and all(K.holder_of(conn, kid) == STRANGER for kid in stolen12)
          and not any(r_["key_id"] in stolen12 for r_ in ret12)
          and KD.ring_gone_at(conn, pid, land, room_a), str(ret12))
    clear_keys(STRANGER)
    # a stale inn key from a room given up: revoked with no booking left
    rec12b = L.book(inn, A, pid, [pid], T0, T1, 3, conn=conn)
    K.issue_for_bookings(conn, inn, [rec12b], NOW)
    L.cancel([rec12b["id"]], conn=conn)
    L.sync_keys(conn, inn, NOW, locations=locations)
    check("KD12 the last booking cancelled: sync_keys takes the vacated chamber's key back",
          not [k for k in K.keys_of(conn, pid) if k["blob"].get("issuer") == "inn"])
    # the cutpurse ring latch: indoors at the slot's first tick, in the street a minute later
    KD.P_RING_SLOT, cp._wet, recognition.retinue, cp.day_ok = 1.0, (lambda *a, **k: 0), \
        (lambda *a, **k: []), (lambda *a, **k: True)
    town_fair.VISITING[STRANGER] = {"sid": street, "ord": NOW // 1440, "node": street}
    try:
        cp.reset_memo()
        k12 = mint(pid)
        for c in CROWD + [STRANGER]:
            locations[c] = street
        SLOT12 = 23
        at12 = (NOW // 1440) * 1440 + SLOT12 * cp.SLOT_MIN + 1
        locations[pid] = tap                      # indoors at the slot's first tick
        cp.step(conn, street, locations, pid, at12, events_out=[],
                g_date=datetime.date.fromordinal(max(1, at12 // 1440)))
        indoors_safe = K.holder_of(conn, k12) == pid
        locations[pid] = street                   # out into the market a minute later
        cp.step(conn, street, locations, pid, at12 + 1, events_out=[],
                g_date=datetime.date.fromordinal(max(1, at12 // 1440)))
        check("KD12 the ring slot is latched only once he stands in the street (indoors at 10:00, in "
              "the market at 10:01: still at risk)",
              indoors_safe and K.holder_of(conn, k12) == STRANGER, str(K.holder_of(conn, k12)))
    finally:
        KD.P_RING_SLOT, cp._wet, recognition.retinue, cp.day_ok = real_p, real_wet, real_ret, real_day
        town_fair.VISITING.pop(STRANGER, None)
    clear_keys(STRANGER)
    # a new world / a restore: every door and key memo goes
    dl._KEYS_MEMO[("x", "y")] = (0.0, frozenset())
    dl._LOCK_MEMO[("x", "y")] = True
    dl._FORT_OF_MEMO["x"] = ""
    dl._HEAL_AT[("f", "c")] = 0.0
    K._LEASE_MEMO["next"] = 10 ** 12
    from db import idle_engine as _ie12
    from db import town_purpose as _tp12
    _tp12._MEMO["day"] = 1
    _ie12.reset_town_memos()
    check("KD12 a world switch / restore (idle_engine.reset_town_memos) clears the door law's memos, "
          "the lease gate and the town purpose memo",
          not dl._KEYS_MEMO and not dl._LOCK_MEMO and not dl._FORT_OF_MEMO and not dl._HEAL_AT
          and K._LEASE_MEMO["next"] is None and _tp12._MEMO["day"] is None)
    # the parley forwards the demanded key's name to the prompt (reach_ask)
    import inspect
    import parley_turn
    _src = inspect.getsource(parley_turn)
    check("KD12 parley_turn's reach_ask forwards key_id and key_label (the prompt names the key)",
          '"key_label": reach.get("key_label")' in _src and '"key_id": reach.get("key_id")' in _src)

    # KD14 A RIDE PLANNED FROM AN INN (live smoke 11-12): the muster is the inn
    # itself and he stands in its taproom - that IS the muster; a room of
    # another building is not.
    import travel_api as _ta14
    _rooms14 = rooms_of(inn)
    _tap14 = (_rooms14.get("Taproom") or next(iter(_rooms14.values())))[0]
    place(pid, _tap14)
    check("KD14 standing in the inn's taproom counts as at the inn's muster",
          _ta14._player_at_muster(pid, {"node": inn, "kind": "node"}) is True)
    _other14 = conn.execute("MATCH (s:LocationNode) WHERE s.type = 'Structure' AND s.id <> $i "
                            "RETURN s.id LIMIT 1", {"i": inn}).get_all()
    if _other14:
        check("KD14 ...but not at another building's muster",
              _ta14._player_at_muster(pid, {"node": _other14[0][0], "kind": "node"}) is False)

    # KD13 THE STREET (diff review 11-12): the lord on a town's street and a
    # townsman whose live place is his house in that town are within reach;
    # a soul in another town is not.
    _towns = [r[0] for r in conn.execute(
        "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode) WHERE s.type = 'Settlement' "
        "AND b.type = 'Structure' RETURN DISTINCT s.id ORDER BY s.id LIMIT 2").get_all()]
    if len(_towns) == 2:
        _house = conn.execute("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
                              "WHERE b.type = 'Structure' RETURN b.id LIMIT 1",
                              {"s": _towns[0]}).get_all()[0][0]
        _locs = {pid: _towns[0], STRANGER: _house}
        check("KD13 in a street talk, a townsman at his house in that town is within reach",
              KD._same_room(conn, pid, STRANGER, _locs) is True)
        _locs2 = {pid: _towns[1], STRANGER: _house}
        check("KD13 ...but not from another town's street",
              KD._same_room(conn, pid, STRANGER, _locs2) is False)
    else:
        print("NOTE: KD13 skipped (fewer than two towns with structures)")
finally:
    for c in (pid, MATE, SERV, STRANGER):
        try:
            clear_keys(c)
        except Exception:
            pass

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f_ in FAILED:
    print("  FAILED: " + f_)
sys.exit(1 if FAILED else 0)
