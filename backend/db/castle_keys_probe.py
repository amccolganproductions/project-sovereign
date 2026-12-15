"""CASTLE KEYS PROBE (inn-arrival W2b): the keep's keys are items (db/castle_keys.py).

C1  after reconcile every role-rule holder of every locked keep door carries a
    key to it (issuer 'office'); a second reconcile mints and takes nothing
C2  a dismissed officer (moved out) and a dead one lose their office keys at
    the next reconcile; a soul newly made steward is handed his
C3  a key whose issuer is NOT 'office' (cut / given), and an office key now
    carried by another (stolen), survive the dismissal reconcile
C4  a soul with no key is refused a castle locked door (holds_key and
    door_verdict); a role-rule soul who lost his keys is healed lazily
C5  the lord's follower passes with him through a castle locked door
    (main._move_parley_hook), and is left at it when he holds no key
C6  the flavour "Ring of Household Keys" is gone from the starter kit and the
    doctor retires an old one; the kit is still granted; GET /api/keys' ring
C7  the doctor is registered at revision 22; a lock-epoch bump re-cuts the keys
C8  (FX-A) a changed lock never deletes an office key from a thief's pocket (dead, its stolen
    mark kept); its office holder is re-cut a live one

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe castle_keys_probe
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

from db import castle_keys as CK  # noqa: E402
from db import door_locks as dl  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import keys as K  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


ph.assert_single_identity()
conn = main.conn
locations = main.character_locations
main.fire_reckoning = lambda *a, **k: None
main.generate_single_character_memory = lambda *a, **k: None

prow = ph.rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id")
if not prow:
    print("SKIP: no player in this world.")
    sys.exit(0)
pid = prow[0][0]


def office_keys(fort):
    return [(h, kid, b) for h, kid, _n, b in K._all_keys(conn, needle='"issuer": "office"')
            if b.get("fort_id") == fort]


# the keep: the fortification with the most locked doors that has a role holder
FORT, ROOMS, DOORS = None, None, []
for fid in CK.forts(conn):
    rooms, doors = CK._keep(conn, fid)
    if len(doors) > len(DOORS) and any(dl.role_holders(conn, a, b) for a, b in doors):
        FORT, ROOMS, DOORS = fid, rooms, doors
if not FORT:
    print("SKIP: no keep with a locked door and a holder in this world.")
    sys.exit(0)
print(f"keep {FORT}: {len(ROOMS)} rooms, {len(DOORS)} locked doors")

souls = [r[0] for r in ph.rows(
    conn, "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
          "AND coalesce(c.is_placeholder, false) = false RETURN c.id ORDER BY c.id LIMIT 200")]
role_all = set()
for a, b in DOORS:
    role_all |= dl.role_holders(conn, a, b)
role_all |= dl._castle_keys(conn, FORT)
free = [c for c in souls if c not in role_all and c != pid]
if len(free) < 4:
    print("SKIP: fewer than four souls outside the keep's role rule.")
    sys.exit(0)
OFFICER, STRANGER, MATE, THIEF = free[:4]
DA, DB = DOORS[0]
# a door whose role rule names somebody (the target of the single-door checks)
for a, b in DOORS:
    if dl.role_holders(conn, a, b):
        DA, DB = a, b
        break
county = ph.rows(conn, "MATCH (c:LocationNode) WHERE c.type = 'County' RETURN c.id ORDER BY c.id")[0][0]


def anchor(cid, node, roles=None):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                 {"c": cid, "l": node})
    if roles is not None:
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": cid, "r": list(roles)})
    dl.forget_keys()


def mine(cid, door=None):
    return [k for k in K.keys_of(conn, cid)
            if door is None or k["blob"].get("door") == sorted(door)]


try:
    # =======================================================================
    print("\n--- C1. reconcile hands every role holder his keys ---")
    # =======================================================================
    CK.reconcile(conn, FORT, force=True)
    missing = []
    for a, b in DOORS:
        for cid in dl.role_holders(conn, a, b):
            alive = ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)",
                            {"c": cid})
            if alive and not alive[0][0] and not mine(cid, (a, b)):
                missing.append((cid, a, b))
    check("C1 every (living) role holder carries a key to each locked door he holds", not missing,
          str(missing[:3]))
    check("C1 ...and the keys are office-issued, labelled, non-null strings",
          all(b.get("issuer") == "office" and b.get("label", "").startswith("Key to")
              and b.get("office") in ("owner", "castle") and b.get("fort_id") == FORT
              for _h, _k, b in office_keys(FORT)) and office_keys(FORT))
    lords = [c for c, in ph.rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode), (t)-[:CAPITAL_LOCATION]->(cap:LocationNode)"
              "-[:CONTAINS]->(f:LocationNode {id: $f}) RETURN DISTINCT c.id", {"f": FORT})]
    check("C1 the lord of the seat carries keys (his ring)",
          not lords or any(mine(c) for c in lords), str(lords))
    n0 = len(office_keys(FORT))
    r2 = CK.reconcile(conn, FORT, force=True)
    check("C1 reconcile twice mints and takes nothing new",
          not r2 and len(office_keys(FORT)) == n0, str(r2))
    check("C1 the unchanged keep is skipped by its signature",
          CK.reconcile(conn, FORT) == {} and CK._stored_sig(conn, FORT))
    holder0 = sorted(dl.role_holders(conn, DA, DB))[0]
    check("C1 the door law reads the items: the holder passes, via holds_key",
          dl.holds_key(conn, holder0, DA, DB))

    # =======================================================================
    print("\n--- C2. an officer made, dismissed, dead ---")
    # =======================================================================
    anchor(OFFICER, FORT, ["Steward"])
    check("C2 (setup) the role rule now names the new steward", OFFICER in dl.role_holders(conn, DA, DB))
    check("C2 before reconcile the keep reads items only: no key yet", not mine(OFFICER, (DA, DB))
          and not dl.key_holders(conn, DA, DB) & {OFFICER})
    res = CK.reconcile(conn, FORT)
    check("C2 reconcile hands the new steward his keys", res.get("minted", 0) >= 1
          and mine(OFFICER, (DA, DB)) and dl.holds_key(conn, OFFICER, DA, DB), str(res))
    n_off = len(mine(OFFICER))
    anchor(OFFICER, county, ["Peasant"])
    res = CK.reconcile(conn, FORT)
    check("C2 a dismissed steward (moved out) returns his office keys at the next reconcile",
          res.get("taken", 0) == n_off and not mine(OFFICER)
          and not dl.holds_key(conn, OFFICER, DA, DB), f"{res} left={len(mine(OFFICER))}")
    anchor(OFFICER, FORT, ["Steward"])
    CK.reconcile(conn, FORT)
    check("C2 (setup) steward again, keys again", len(mine(OFFICER)) == n_off)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": OFFICER})
    res = CK.reconcile(conn, FORT, force=True)
    check("C2 a dead steward's keys are taken back (the keys are handed over)",
          not mine(OFFICER) and res.get("taken", 0) >= n_off, str(res))
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": OFFICER})
    anchor(OFFICER, county, ["Peasant"])

    # =======================================================================
    print("\n--- C3. stolen / given / cut keys are never touched ---")
    # =======================================================================
    anchor(OFFICER, FORT, ["Steward"])
    CK.reconcile(conn, FORT)
    cut = K.mint_key(conn, OFFICER, DA, DB, room_id=DB, label="Key to the copy", issuer="cut")
    given = K.mint_key(conn, MATE, DA, DB, room_id=DB, label="Key given", issuer="given")
    stolen = next(k["id"] for k in mine(OFFICER, (DA, DB)) if k["blob"].get("issuer") == "office")
    K.give(conn, stolen, THIEF)
    anchor(OFFICER, county, ["Peasant"])
    CK.reconcile(conn, FORT)
    check("C3 a cut key survives the dismissal reconcile and still opens",
          K.holder_of(conn, cut) == OFFICER and dl.holds_key(conn, OFFICER, DA, DB))
    check("C3 a given key (another soul) is untouched", K.holder_of(conn, given) == MATE
          and dl.holds_key(conn, MATE, DA, DB))
    check("C3 an office key stolen by another is not taken from the thief",
          K.holder_of(conn, stolen) == THIEF and dl.holds_key(conn, THIEF, DA, DB))
    check("C3 ...and the dismissed man's remaining OFFICE keys are gone",
          not [k for k in mine(OFFICER) if k["blob"].get("issuer") == "office"])
    for kid in (cut, given, stolen):
        K.take(conn, kid)

    # =======================================================================
    print("\n--- C4. no key, no entry; the lazy heal ---")
    # =======================================================================
    v = dl.door_verdict(conn, {"id": STRANGER}, DB, 12 * 60, locations={}, from_room=DA)
    check("C4 a soul with no key is refused the castle locked door (holds_key and verdict)",
          not dl.holds_key(conn, STRANGER, DA, DB) and v[0] is False, str(v))
    healed = sorted(dl.role_holders(conn, DA, DB))[0]
    for k in mine(healed, (DA, DB)):
        K.take(conn, k["id"])
    dl._HEAL_AT.clear()
    check("C4 a role-rule holder who lost his keys is handed them again lazily at the door",
          dl.holds_key(conn, healed, DA, DB) and mine(healed, (DA, DB)))
    for k in mine(healed, (DA, DB)):
        K.take(conn, k["id"])
    check("C4 ...throttled: no second attempt inside 30 s (nothing to heal on a refusal storm)",
          not dl.holds_key(conn, healed, DA, DB))
    dl._HEAL_AT.clear()
    check("C4 (control) a stranger is still refused after a heal pass",
          not dl.holds_key(conn, STRANGER, DA, DB))
    CK.reconcile(conn, FORT, force=True)
    dl._HEAL_AT.clear()

    # =======================================================================
    print("\n--- C5. the lord's follower ---")
    # =======================================================================
    old_loc = locations.get(pid)
    prow_roles = ph.rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": pid})[0][0]
    anchor(pid, FORT, list(prow_roles) + ["Steward"])
    CK.reconcile(conn, FORT)
    check("C5 (setup) the lord carries the door's key", mine(pid, (DA, DB)) and dl.holds_key(conn, pid, DA, DB))

    def tail_note(cid):
        ie._notes.clear()
        ie._note(cid)["follow"] = {
            "t_cid": pid, "t_name": "the lord", "is_player": True, "seeker_name": "her",
            "reason": None, "on_lost": "end", "stalls": 0, "started_min": 0,
            "last_step_min": -1, "last_step_tick": -1, "started_tick": ie._pulse_tick["n"],
            "abreast": False, "max_min": 240}

    main.active_parley_members.clear()
    tail_note(MATE)
    locations[MATE] = DA
    locations[pid] = DB
    main._move_parley_hook(DA, DB, "Room", [])
    check("C5 his tail is carried through the castle locked door behind him",
          locations.get(MATE) == DB, str(locations.get(MATE)))
    ring = [k["id"] for k in mine(pid, (DA, DB))]
    for kid in ring:
        K.give(conn, kid, THIEF)
    tail_note(MATE)
    locations[MATE] = DA
    locations[pid] = DB
    main._move_parley_hook(DA, DB, "Room", [])
    check("C5 (control) the lord with that key gone does not pass her",
          locations.get(MATE) == DA, str(locations.get(MATE)))
    ie._notes.clear()
    for kid in ring:
        K.take(conn, kid)
    anchor(pid, county, list(prow_roles))
    CK.reconcile(conn, FORT)
    if old_loc:
        locations[pid] = old_loc

    # =======================================================================
    print("\n--- C6. the household ring is retired ---")
    # =======================================================================
    import inventory_api as inv
    check("C6 the starter kit no longer lists a Ring of Household Keys",
          not any(n == "Ring of Household Keys" for n, _v, _b in inv._starter_kit("Probe")))
    for it in inv._items_of(pid):
        conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": it["id"]})
    conn.execute("CREATE (i:ItemNode {id: 'probe_old_ring', name: 'Ring of Household Keys', "
                 "value: 25, bonus: 'utility', blob: ''})")
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: 'probe_old_ring'}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": pid})
    from db import world_doctors as wd
    wd._mig_castle_keys(conn)
    check("C6 the doctor retires an existing flavour ring",
          not ph.rows(conn, "MATCH (i:ItemNode {id: 'probe_old_ring'}) RETURN i.id"))
    for it in inv._items_of(pid):
        conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": it["id"]})
    inv._ensure_starter_kit(pid)
    names = [i["name"] for i in inv._items_of(pid)]
    check("C6 the starter kit is still granted (the signet among it), without the ring",
          any(n.startswith("Signet Ring") for n in names)
          and "Ring of Household Keys" not in names, str(names))
    anchor(pid, FORT, list(prow_roles) + ["Steward"])
    CK.reconcile(conn, FORT, force=True)
    api = inv.get_keys()["keys"]
    check("C6 GET /api/keys lists the lord's keys (id, name, label, room, structure, issuer)",
          api and all(set(r) == {"id", "name", "label", "room", "structure", "issuer"} for r in api)
          and all(r["issuer"] == "office" for r in api), str(api[:1]))
    anchor(pid, county, list(prow_roles))
    CK.reconcile(conn, FORT)

    # =======================================================================
    print("\n--- C7. the doctor and the lock's epoch ---")
    # =======================================================================
    check("C7 'castle-keys' is a registered MIGRATION doctor at revision 22 and WORLD_REVISION covers it",
          any(d.name == "castle-keys" and d.phase == wd.MIGRATION and d.revision == 22
              for d in wd.REGISTRY) and wd.WORLD_REVISION >= 22)
    lock_room = CK._lock_room(ROOMS, DA, DB)
    anchor(OFFICER, FORT, ["Steward"])
    CK.reconcile(conn, FORT)
    old = [k["id"] for k in mine(OFFICER, (DA, DB))]
    K.bump_lock_epoch(conn, lock_room)
    check("C7 a changed lock kills the old keys", OFFICER not in K.holders_of_door(conn, DA, DB))
    dl._HEAL_AT.clear()
    CK.reconcile(conn, FORT)
    new = [k["id"] for k in mine(OFFICER, (DA, DB))]
    check("C7 reconcile re-cuts a key for the new lock and the dead one is returned",
          new and not set(old) & set(new) and dl.holds_key(conn, OFFICER, DA, DB), f"{old} {new}")

    # =======================================================================
    print("\n--- C8 (FX-A). a changed lock never deletes a key from a thief's pocket ---")
    # =======================================================================
    stolen8 = new[0]
    K.give(conn, stolen8, THIEF)
    b8 = dict(K._blob(K._one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": stolen8})[0]))
    b8.update({"stolen_from": OFFICER, "stolen_deed": "deed_probe_c8", "noticed": False})
    K._set_blob(conn, stolen8, b8)
    K.bump_lock_epoch(conn, lock_room)
    CK.reconcile(conn, FORT, force=True)
    _row8 = K._one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": stolen8})
    sb = K._blob(_row8[0]) if _row8 else {}
    check("C8 the stolen office key stays in the thief's hand after the lock is changed (dead, its "
          "stolen mark intact) - the reconcile takes back only its own holder's",
          K.holder_of(conn, stolen8) == THIEF and sb.get("stolen_from") == OFFICER
          and not dl.holds_key(conn, THIEF, DA, DB), str(sb))
    check("C8 ...and the office holder is cut a live key for the new lock",
          dl.holds_key(conn, OFFICER, DA, DB)
          and any(k["id"] != stolen8 for k in mine(OFFICER, (DA, DB))))
    K.take(conn, stolen8)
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
