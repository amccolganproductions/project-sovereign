"""Recognition probe (Living Inn epic, "going plainly", the user 2026-10-04).

db/recognition.py (sees_lord / perceived_rank / causes), the plain riding set
(outfit_values.roll_plain_set, wardrobe.seed_plain_set, the Dress chip path) and
the gentry price in db/lodging.py.

P1  pure: the keyed seat roll is deterministic, per pair, and ~SEAT_SIGHT_P over
    many viewers; name_knowledge.recognises keeps its meaning and name; the
    plain set claims "commoner" for every dice fall, covers a cloak and a head
    covering, is deterministic and never moves the soul's own roll or ids
P2  the new-world seed: ONE plain set minted for the lord, kept CARRIED on his
    person, NOT worn, idempotent; the gen hook is wired after the page mint
P3  the Dress chip path: the wardrobe lists the plain set as selectable, a dress
    deed puts it on in every slot, and the set he stood in goes back on after
P4  each cause flips sees_lord ON ITS OWN: met (either direction, his own
    household), garments (noble finery vs the plain set — read even though the
    garments are his own), retinue (two vs one; the room bound; household staff
    in the room; an arriving party), seat (the lord in his county, a local, the
    roll; no roll outside it); perceived_rank follows
P5  nothing is written: HAS_MET / KNOWS_NAME edge counts before and after a
    battery of calls; a mask or an unseen viewer sees nothing
P6  the gentry price: unit_prices / price_quote x GENTRY_MULT (rounded as
    price_of does); the counter rental and booking on arrival ask the keeper;
    the flag rides the ledger and the lodged record; the dusk change prices on
    the footing the night was booked on

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe recognition_probe
"""
import inspect
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


# ---------------------------------------------------------------------------
# P1 — pure
# ---------------------------------------------------------------------------

def run_pure():
    from db import name_knowledge as nk
    from db import outfit_values as OV
    from db import recognition as R

    check("P1 the numbers are the user's: a retinue of two, a seat roll of 0.3",
          R.RETINUE_MIN == 2 and abs(R.SEAT_SIGHT_P - 0.3) < 1e-9)
    check("P1 only a noble's cloth marks rank (armour and good cloth do not)",
          R.RANK_STATIONS == frozenset({"noble"}))

    a = [R.sight_roll(f"v{i}", "lordX") for i in range(200)]
    b = [R.sight_roll(f"v{i}", "lordX") for i in range(200)]
    check("P1 the seat roll is deterministic: the same pair, the same answer", a == b)
    check("P1 ...and it is per pair: another lord splits the same viewers differently",
          a != [R.sight_roll(f"v{i}", "lordY") for i in range(200)])
    n = 6000
    hit = sum(R.sight_roll(f"viewer-{i}", "lord-z") for i in range(n))
    check("P1 the roll passes about SEAT_SIGHT_P of viewers (0.3 +- 0.03 over 6000)",
          abs(hit / n - R.SEAT_SIGHT_P) < 0.03, f"{hit / n:.4f}")

    params = list(inspect.signature(nk.recognises).parameters)
    check("P1 name_knowledge.recognises keeps its name and shape (voice identity)",
          params == ["conn", "viewer_cid", "cid"] and not hasattr(R, "recognises"), str(params))
    sees = list(inspect.signature(R.sees_lord).parameters)
    check("P1 sees_lord(conn, viewer_cid, lord_cid, room_id=None) is the signature "
          "(extras are keyword-only)",
          sees[:4] == ["conn", "viewer_cid", "lord_cid", "room_id"]
          and all(inspect.signature(R.sees_lord).parameters[k].kind == inspect.Parameter.KEYWORD_ONLY
                  for k in sees[4:]), str(sees))

    # the plain set
    bad, unsorted_ids, missing_slots, collide = [], [], [], []
    for i in range(240):
        soul = {"id": f"plain_probe_{i}", "gender": "Female" if i % 2 else "Male",
                "age": 18 + i % 40, "roles": ["Player"], "is_noble": True,
                "title_tiers": ["Count"]}
        own = OV.roll_worn(soul)
        wardrobe = OV.roll_wardrobe(soul, worn=own)
        plain = OV.roll_plain_set(soul)
        if OV.claimed_station(plain) != "commoner":
            bad.append((i, OV.claimed_station(plain)))
        for need in ("outer", "head"):
            if need not in plain:
                missing_slots.append((i, need))
        if any(not inst["item_id"].startswith(f"gar_{soul['id']}_plain_") for inst in plain.values()):
            unsorted_ids.append(i)
        theirs = {x["item_id"] for x in list(own.values()) + list(wardrobe)}
        if theirs & {x["item_id"] for x in plain.values()}:
            collide.append(i)
        if OV.roll_plain_set(soul) != plain or OV.roll_worn(soul) != own:
            bad.append((i, "not deterministic / moved his own roll"))
    check("P1 the plain set claims 'commoner' for every dice fall, both sexes (240 souls)",
          not bad, str(bad[:3]))
    check("P1 ...and always covers the cloak and the head (the slots finery fills)",
          not missing_slots, str(missing_slots[:3]))
    check("P1 ...its ids are its own: gar_<cid>_plain_<slot>_0, never one of the roll's",
          not unsorted_ids and not collide, f"{unsorted_ids[:3]} {collide[:3]}")


# ---------------------------------------------------------------------------
# helpers on the world copy
# ---------------------------------------------------------------------------

def count_edges(conn):
    return (ph.rows(conn, "MATCH ()-[r:HAS_MET]->() RETURN count(r)")[0][0],
            ph.rows(conn, "MATCH ()-[r:KNOWS_NAME]->() RETURN count(r)")[0][0])


def set_gold(conn, cid, g):
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": cid, "g": int(g)})


def wish_for(rec_worn, target_inst_by_slot):
    """The {slot: item_id | None} a Dress deed needs to land on a target set:
    the target's item in each of its slots, every other worn slot taken off."""
    wish = {slot: inst["item_id"] for slot, inst in target_inst_by_slot.items()}
    for slot in rec_worn:
        wish.setdefault(slot, None)
    return wish


# ---------------------------------------------------------------------------
# P2 / P3 — the seed and the chip path
# ---------------------------------------------------------------------------

def run_plain_set(conn, fx):
    import json
    from db import dressing
    from db import outfit_store
    from db import outfit_values as OV
    from db import recognition as R
    from db import wardrobe

    pid = fx.pid
    rec0 = outfit_store.load_outfit(conn, pid)
    check("P2 the fixture lord is dressed in his own (noble) set, wardrobe unminted",
          rec0 and rec0.get("worn") and not rec0.get("minted"))
    fx.noble_worn = {s: dict(i) for s, i in rec0["worn"].items()}
    check("P2 before the seed, his own garments mark his rank (the station his set claims)",
          R.garment_station(conn, pid) == "noble" and R.marked_by_garments(conn, pid),
          str(R.garment_station(conn, pid)))

    # A world forged since the plain set became part of world generation
    # (population_engine seeds it for the lord) already holds it; the seed is
    # what P2 tests, so strip those garments first and let it mint them.
    conn.execute("MATCH (i:ItemNode) WHERE i.id STARTS WITH $p DETACH DELETE i",
                 {"p": wardrobe.plain_prefix(pid)})
    seed = wardrobe.seed_plain_set(conn, pid)
    soul = outfit_store.soul_of(conn, pid)
    plain = OV.roll_plain_set(soul)
    check("P2 the seed mints ONE plain set: every garment of the roll, nothing else",
          seed["ok"] and seed["minted"] == len(plain) and sorted(seed["ids"])
          == sorted(i["item_id"] for i in plain.values()), str(seed))
    fx.plain = plain
    owned = ph.rows(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
                          "WHERE i.id STARTS WITH $p RETURN i.id, i.blob ORDER BY i.id",
                    {"c": pid, "p": wardrobe.plain_prefix(pid)})
    blobs = {r[0]: json.loads(r[1]) for r in owned}
    check("P2 each is owned by the lord and kept CARRIED on his person (reachable at an inn)",
          set(blobs) == {i["item_id"] for i in plain.values()}
          and all(b["kept"] == outfit_store.CARRIED and b["carrier"] == pid
                  and outfit_store.is_garment(b) for b in blobs.values()))
    rec1 = outfit_store.load_outfit(conn, pid)
    check("P2 NOT worn: his worn set is exactly as it was, and he is still unminted",
          rec1["worn"] == rec0["worn"] and not rec1.get("minted"))
    again = wardrobe.seed_plain_set(conn, pid)
    check("P2 seeding again mints nothing (the ids are fixed)",
          again["ok"] and again["minted"] == 0)
    check("P2 a stranger id is refused, not invented",
          wardrobe.seed_plain_set(conn, "no_such_soul")["ok"] is False)

    src = open(os.path.join(_BACKEND, "db", "population_engine.py"), encoding="utf-8").read()
    i_page = src.index("gen-time page mint skipped")
    i_seed = src.index("seed_plain_set(conn, _pc.id)")
    i_bond = src.index("A BOND IMPLIES ACQUAINTANCE, IN THE GRAPH AS WELL")
    check("P2 the world forge seeds it after the page mint (post-COMMIT), before the bonds",
          i_page < i_seed < i_bond)

    # P3 — the chip path
    room = ph.rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                         "RETURN l.id ORDER BY l.id", {"c": pid})[0][0]
    fx.solar = room
    v = dressing.view(conn, pid, room_id=room)
    cards = {c["item_id"]: c for c in v["items"]}
    check("P3 the wardrobe (minted on opening) lists every plain garment as carried and selectable",
          v["ok"] and all(i["item_id"] in cards and cards[i["item_id"]]["reach"] == "carried"
                          and cards[i["item_id"]]["selectable"] for i in plain.values()))
    away = dressing.view(conn, pid, room_id="no_such_room")
    check("P3 ...and still selectable when he stands in a room that holds no chest of his",
          all(c["selectable"] for c in away["items"] if c["item_id"] in
              {i["item_id"] for i in plain.values()}))
    wish = wardrobe.plain_wish(conn, pid)
    check("P3 plain_wish names the plain garment in each of its places and takes every other "
          "worn place off",
          {s: i for s, i in wish.items() if i} == {s: i["item_id"] for s, i in plain.items()}
          and all(wish.get(s, "x") is None for s in fx.noble_worn if s not in plain))
    res = dressing.enact(conn, pid, "dress", wish, name="Probe Lord", room_id=room)
    rec2 = outfit_store.load_outfit(conn, pid)
    worn_ids = {i["item_id"] for i in rec2["worn"].values()}
    check("P3 a Dress deed with the plain set puts it on and takes the finery off every other place",
          res["ok"] and res["changed"]
          and worn_ids == {i["item_id"] for i in plain.values()}, str(res)[:200])
    check("P3 worn in his own garments, the recorded station is still 'noble' (get_outfit is "
          "untouched) while the worn cloth claims 'commoner' (recognition reads that)",
          (outfit_store.get_outfit(conn, pid) or {}).get("station") == "noble"
          and R.garment_station(conn, pid) == "commoner"
          and not R.marked_by_garments(conn, pid))
    # the finery went to the chest he stands by; the same wish in reverse puts it on again
    back = dressing.enact(conn, pid, "dress", wish_for(rec2["worn"], fx.noble_worn),
                          name="Probe Lord", room_id=room)
    rec3 = outfit_store.load_outfit(conn, pid)
    check("P3 and his own set goes back on the same way (the chest was at his side)",
          back["ok"] and {s: i["item_id"] for s, i in rec3["worn"].items()}
          == {s: i["item_id"] for s, i in fx.noble_worn.items()}
          and R.marked_by_garments(conn, pid), str(back)[:200])
    fx.wish_noble = wish_for(rec2["worn"], fx.noble_worn)

    # "Dress again" is the way back: going plainly remembered what came off
    res_p = dressing.enact(conn, pid, "dress", wardrobe.plain_wish(conn, pid),
                           name="Probe Lord", room_id=room)
    rec_p = outfit_store.load_outfit(conn, pid)
    check("P3b going plainly remembers his own clothes as `last`",
          res_p["ok"] and {s: (i or {}).get("item_id") for s, i in (rec_p.get("last") or {}).items()}
          == {s: i["item_id"] for s, i in fx.noble_worn.items()}, str(rec_p.get("last"))[:200])
    res_r = dressing.enact(conn, pid, "redress", name="Probe Lord", room_id=room)
    rec_r = outfit_store.load_outfit(conn, pid)
    check("P3b and Dress again puts his own clothes back on",
          res_r["ok"] and {s: i["item_id"] for s, i in rec_r["worn"].items()}
          == {s: i["item_id"] for s, i in fx.noble_worn.items()}
          and R.marked_by_garments(conn, pid), str(res_r)[:200])

    def go_plain():
        r = dressing.enact(conn, pid, "dress", wardrobe.plain_wish(conn, pid),
                           name="Probe Lord", room_id=room)
        assert r["ok"], r
        assert not R.marked_by_garments(conn, pid)

    def go_noble():
        r = dressing.enact(conn, pid, "dress", fx.wish_noble, name="Probe Lord", room_id=room)
        assert r["ok"], r
        assert R.marked_by_garments(conn, pid)

    fx.go_plain, fx.go_noble = go_plain, go_noble
    # undress is a naked man: no rank in it either
    dressing.enact(conn, pid, "undress", name="Probe Lord", room_id=room)
    check("P3 undressed, nothing he wears marks his rank", not R.marked_by_garments(conn, pid))
    dressing.enact(conn, pid, "redress", name="Probe Lord", room_id=room)
    check("P3 dressed again, the finery does", R.marked_by_garments(conn, pid))


# ---------------------------------------------------------------------------
# P4 / P5 — the four causes, the purity
# ---------------------------------------------------------------------------

def run_causes(conn, fx, locations):
    from db import idle_engine as ie
    from db import name_knowledge as nk
    from db import recognition as R

    pid = fx.pid
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    chars = [r[0] for r in rows(
        "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
        "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id")]
    fx.seats = R.seat_counties(conn, pid)
    check("P4 the lord has a seat county", bool(fx.seats), str(fx.seats))

    # an inn OUTSIDE his seat county for the lord to stand in: the house the
    # halt sleeps at, with a taproom, a keeper and two free chambers
    from db import lodging as L
    from db import venues
    fx.inn = None
    fx.seat_place = sorted(fx.seats)[0]     # a county node: nobody stands in it
    for (poi,) in rows("MATCH (p:LocationNode) WHERE p.type = \"Traveler's Inn\" "
                       "RETURN p.id ORDER BY p.id"):
        if R._county_of(conn, poi) in fx.seats:
            continue
        cand = L.halt_structure(conn, {"type": "inn", "poi_id": poi}, build=True)
        if not cand or not venues.venue_of(conn, cand) or not L.keeper_of(conn, cand):
            continue
        tap = rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
                   "WHERE r.type = 'Room' AND r.name = 'Taproom' RETURN r.id ORDER BY r.id",
                   {"s": cand})
        facts = L.inn_facts(conn, cand, 0)
        if tap and facts and len(facts["private_free"]) >= 2:
            fx.inn, fx.poi, fx.tap = cand, poi, tap[0][0]
            break
    check("P4 the world has a Traveler's Inn outside the lord's seat county, with a taproom, "
          "a keeper and two free chambers", fx.inn is not None)
    if not fx.inn:
        return
    far = fx.tap

    # viewers: strangers (never met, not household, no name) whose roll FAILS
    stranger = []
    for c in chars:
        if (not R.sight_roll(c, pid) and not R.met(conn, c, pid)
                and not nk.knows_name(conn, c, pid)):
            stranger.append(c)
        if len(stranger) >= 6:
            break
    check("P4 the world has strangers whose seat roll fails", len(stranger) >= 6)
    v0, m1, m2, m3 = stranger[:4]
    fx.stranger = stranger

    # ---- P5 first: nothing is written ------------------------------------
    sample = chars[:60]
    before = count_edges(conn)
    for state in ("noble", "plain"):
        (fx.go_noble if state == "noble" else fx.go_plain)()
        for c in sample:
            R.sees_lord(conn, c, pid, room_id=far)
            R.sees_lord(conn, c, pid, room_id=fx.seat_place)
            R.perceived_rank(conn, c, pid)
            R.causes(conn, c, pid, party=[pid, m1, m2])
    after = count_edges(conn)
    check("P5 nothing is written: HAS_MET and KNOWS_NAME edge counts are unchanged "
          "after a battery of calls", before == after, f"{before} -> {after}")

    # ---- baseline: plain, unmet, no train, far from his county -----------
    fx.go_plain()
    check("P4 baseline: a plain lord, a stranger who does not know him, no train, away "
          "from home: nobody takes him for anyone",
          R.causes(conn, v0, pid, room_id=far) == []
          and not R.sees_lord(conn, v0, pid, room_id=far)
          and R.perceived_rank(conn, v0, pid, room_id=far) == "commoner")

    # ---- met -------------------------------------------------------------
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:HAS_MET]->(b)", {"a": v0, "b": pid})
    check("P4 MET flips it alone (the viewer's edge to him): he is known, whatever he wears",
          R.causes(conn, v0, pid, room_id=far) == ["met"]
          and R.perceived_rank(conn, v0, pid, room_id=far) == "lord")
    conn.execute("MATCH (a:Character {id: $a})-[r:HAS_MET]->(b:Character {id: $b}) DELETE r",
                 {"a": v0, "b": pid})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:HAS_MET]->(b)", {"a": pid, "b": v0})
    check("P4 ...and from his edge to the viewer (HAS_MET is read undirected)",
          R.causes(conn, v0, pid, room_id=far) == ["met"])
    conn.execute("MATCH (a:Character {id: $a})-[r:HAS_MET]->(b:Character {id: $b}) DELETE r",
                 {"a": pid, "b": v0})
    check("P4 the edge gone, he is a stranger again", R.causes(conn, v0, pid, room_id=far) == [])
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:HAS_MET]->(b)", {"a": v0, "b": pid})
    check("P5 recognises() is VOICE identity and answers as before: a met face with no name is "
          "not recognised, while sees_lord says met",
          R.met(conn, v0, pid) and nk.recognises(conn, v0, pid) is False)
    conn.execute("MATCH (a:Character {id: $a})-[r:HAS_MET]->(b:Character {id: $b}) DELETE r",
                 {"a": v0, "b": pid})
    house = None
    for c in chars[:600]:
        if nk._serves_this_lord(conn, c, pid):
            house = c
            break
    if house:
        check("P4 his own household takes him for the lord though no edge says so",
              "met" in R.causes(conn, house, pid, room_id=far))

    # ---- garments --------------------------------------------------------
    fx.go_noble()
    check("P4 GARMENTS flip it alone: the same stranger takes a man in noble finery for "
          "gentry (not for the lord), though the garments are his own",
          R.causes(conn, v0, pid, room_id=far) == ["garments"]
          and R.perceived_rank(conn, v0, pid, room_id=far) == "gentry")
    check("P5 ...while recognises() still says he does not know him by voice",
          nk.recognises(conn, v0, pid) is False)
    fx.go_plain()
    check("P4 and in the plain set the same man is nobody", R.causes(conn, v0, pid, room_id=far) == [])

    # ---- retinue ---------------------------------------------------------
    locations.clear()
    locations[pid], locations[v0] = far, far
    locations[m1] = far
    ie._note(m1)["follow"] = {"t_cid": pid, "is_player": True}
    check("P4 RETINUE: one soul following him is a servant, not a train",
          R.retinue(conn, pid, v0, locations=locations) == [m1]
          and R.causes(conn, v0, pid, locations=locations) == [])
    locations[m2] = far
    ie._note(m2)["follow"] = {"t_cid": pid, "is_player": True}
    check("P4 RETINUE flips it alone at two (followers in the room with him): gentry",
          R.causes(conn, v0, pid, locations=locations) == ["retinue"]
          and R.perceived_rank(conn, v0, pid, locations=locations) == "gentry")
    locations[m2] = fx.solar
    check("P4 ...but only those in his ROOM count: one stands elsewhere, no train",
          R.causes(conn, v0, pid, locations=locations) == [])
    locations[m2] = far
    # someone following another is not his
    ie._note(m2)["follow"] = {"t_cid": m3, "is_player": False}
    check("P4 ...and a soul following someone else is not his",
          R.causes(conn, v0, pid, locations=locations) == [])
    ie._note(m1).pop("follow", None)
    ie._note(m2).pop("follow", None)
    check("P4 a party that is arriving WITH him counts whole, in no room at all (booking on "
          "arrival): two companions flip it, one does not",
          R.causes(conn, v0, pid, party=[pid, m1, m2]) == ["retinue"]
          and R.causes(conn, v0, pid, party=[pid, m1]) == []
          and R.causes(conn, v0, pid, party=[pid, v0, m1]) == [])
    # household staff in the room are a train
    hh = []
    for c in chars[:800]:
        if c not in (v0, m1, m2, m3) and nk._serves_this_lord(conn, c, pid):
            hh.append(c)
        if len(hh) >= 2:
            break
    if len(hh) >= 2:
        locations[hh[0]] = locations[hh[1]] = far
        check("P4 two of his own household staff in the room with him are a retinue",
              R.causes(conn, v0, pid, locations=locations) == ["retinue"], str(hh))
        locations.pop(hh[0]), locations.pop(hh[1])
    locations.clear()

    # ---- seat ------------------------------------------------------------
    fx.go_plain()
    s_in = s_out = s_fail = None
    for c in chars:
        passes = R.sight_roll(c, pid)
        if R.met(conn, c, pid):
            continue
        home = R._county_of(conn, R._home_of(conn, c))
        if passes and home in fx.seats and s_in is None:
            s_in = c
        elif passes and home not in fx.seats and s_out is None:
            s_out = c
        elif not passes and home in fx.seats and s_fail is None:
            s_fail = c
        if s_in and s_out and s_fail:
            break
    check("P4 the world has a local whose roll passes, a non-local whose roll passes, a local "
          "whose roll fails", bool(s_in and s_out and s_fail), f"{s_in} {s_out} {s_fail}")
    if s_in and s_out and s_fail:
        sp = fx.seat_place
        check("P4 SEAT flips it alone: the lord in his county, a local, the roll passes: they "
              "know their lord by sight",
              R.causes(conn, s_in, pid, room_id=sp) == ["seat"]
              and R.perceived_rank(conn, s_in, pid, room_id=sp) == "lord")
        check("P4 ...the same local whose roll FAILS does not",
              R.causes(conn, s_fail, pid, room_id=sp) == [])
        check("P4 ...a roll that passes in a soul who is no local of the county does not",
              R.causes(conn, s_out, pid, room_id=sp) == [])
        check("P4 ...and outside the seat county there is no roll at all, for the local either",
              R.causes(conn, s_in, pid, room_id=far) == [])
    # the townsfolk are placed (LOCATED_IN) rather than bedded (SLEEPS_AT): both
    # make a local, and the sample is what the real function says of them
    locals_ = [r[0] for r in rows(
        "MATCH (cty:LocationNode {id: $c})-[:CONTAINS*1..6]->(r:LocationNode)"
        "<-[:LOCATED_IN]-(ch:Character) WHERE NOT 'Player' IN ch.roles "
        "RETURN DISTINCT ch.id ORDER BY ch.id", {"c": sorted(fx.seats)[0]})][:400]
    locals_ = [c for c in locals_ if not R.met(conn, c, pid)]
    if len(locals_) >= 100:
        rate = sum(R.known_by_sight(conn, c, pid, room_id=fx.seat_place)
                   for c in locals_) / len(locals_)
        check(f"P4 about SEAT_SIGHT_P of the lord's own county knows him by sight "
              f"({len(locals_)} locals sampled)", abs(rate - R.SEAT_SIGHT_P) < 0.08, f"{rate:.3f}")
    else:
        # a thin county of a rerolled world: the pure rate in P1 stands for it
        print(f"NOTE P4 only {len(locals_)} locals in the seat county: real-county rate not measured")

    # ---- masks and the unseen see nothing --------------------------------
    fx.go_noble()
    nk.mask_identity(v0, pid, "probe")
    check("P5 an unseen biter's mask: the victim takes him for no one, whatever he wears",
          R.causes(conn, v0, pid, room_id=far) == [] and not R.sees_lord(conn, v0, pid))
    nk.unmask("probe")
    check("P5 ...lifted, the clothes speak again", R.causes(conn, v0, pid, room_id=far) == ["garments"])
    try:
        from db import unseen
        unseen.mark_unseen(v0)
        blind = R.causes(conn, v0, pid, room_id=far) == []
        unseen.mark_unseen(v0, False)
        unseen.clear()
        check("P5 a soul answering through a shut door has seen neither his clothes nor his train",
              blind)
    except Exception as exc:
        check("P5 unseen guard", False, str(exc))
    fx.go_plain()
    locations.clear()
    check("P5 a soul and himself, or no one, is never a cause",
          R.causes(conn, pid, pid) == [] and R.causes(conn, None, pid) == []
          and R.causes(conn, v0, None) == [])
    check("P5 and no edge crept in over the whole run",
          count_edges(conn) == before, f"{before} -> {count_edges(conn)}")


# ---------------------------------------------------------------------------
# P6 — the gentry price
# ---------------------------------------------------------------------------

def run_lodging(conn, fx, locations):
    from db import lodging as L
    from db import purse
    from db import recognition as R
    from db import trade_catalog as tc

    pid, sid = fx.pid, fx.inn
    L.configure(conn)
    L.release_expired(10 ** 9)
    facts = L.inn_facts(conn, sid, 0)
    check("P6 the inn is a venue with a keeper", facts is not None and L.keeper_of(conn, sid) is not None)
    if not facts or not L.keeper_of(conn, sid):
        return
    keeper = L.keeper_of(conn, sid)
    gm = facts["grade_mult"]
    common = L.unit_prices(conn, sid, gm)
    gentry = L.unit_prices(conn, sid, gm, True)
    county, wealth, qk = L.price_context(conn, sid)
    check("P6 unit_prices(gentry=True) is price_of(.., gentry) for every service: rounded once, "
          "as price_of does",
          all(gentry[k] == tc.price_of(k, county, qk, wealth, gm, True) for k in common), str(gentry))
    check("P6 ...dearer than the common price, about GENTRY_MULT x, never under 1d",
          all(gentry[k] >= common[k] and abs(gentry[k] - tc.GENTRY_MULT * common[k]) <= 1.5
              and gentry[k] >= 1 for k in common), f"{common} {gentry}")
    check("P6 the default is the common price (nothing existing moves)",
          L.unit_prices(conn, sid, gm, False) == common)
    for key in L.LODGINGS:
        qc = L.price_quote(conn, sid, key, 4, at_min=0)
        qg = L.price_quote(conn, sid, key, 4, at_min=0, gentry=True)
        check(f"P6 price_quote({key}, 4 heads, gentry) rides the gentry unit prices",
              qg["unit"] == gentry and qc["unit"] == common and qg["total"] >= qc["total"]
              and (qg["total"] > qc["total"] or qc["total"] == 0
                   # price_of rounds once: in a poor county a cheap unit
                   # (the loft bed) is 1d either way, and a
                   # lodging made only of such units cannot cost more.
                   or all(gentry[u] == common[u]
                          for u in (("bed_loft",) if key == "loft"
                                    else tuple(common)))),
              f"{qc['total']} {qg['total']} {common} {gentry}")
    check("P6 the planner's view quotes the common price (it cannot know who the keeper takes him for)",
          L.stop_view(conn, {"type": "inn", "poi_id": fx.poi}, 3)["supper_each"] == common["supper"])

    # ---- the keeper's eyes -----------------------------------------------
    set_gold(conn, pid, 100000)
    locations.clear()
    locations[pid] = fx.tap
    fx.go_plain()
    check("P6 keeper_of finds the house's keeper (an Innkeeper/Keeper, never a hand)",
          "keeper" in " ".join(str(r).lower() for r in ph.rows(
              conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": keeper})[0][0]))
    check("P6 a plain lord, unmet, alone, away from home: the keeper does not take him for gentry",
          L.gentry_for(conn, sid, pid, locations=locations) is False)
    res = L.rent_at_counter(conn, pid, sid, lodging="loft", locations=locations)
    check("P6 the counter rental asks the keeper and charges the COMMON price",
          res["ok"] and res["gentry"] is False and res["paid"] == common["bed_loft"]
          and not res["booking"].get("gentry"), str(res))
    L.release_expired(10 ** 9)

    fx.go_noble()
    check("P6 in his finery the keeper takes him for gentry", L.gentry_for(conn, sid, pid, locations=locations))
    res = L.rent_at_counter(conn, pid, sid, lodging="loft", locations=locations)
    check("P6 ...and the counter rental charges the GENTRY price, remembered on the booking",
          res["ok"] and res["gentry"] is True and res["paid"] == gentry["bed_loft"]
          and res["paid"] >= common["bed_loft"] and res["booking"].get("gentry") is True, str(res))
    L.release_expired(10 ** 9)
    res = L.rent_at_counter(conn, pid, sid, lodging="loft", locations=locations, gentry=False)
    check("P6 an explicit gentry=False overrides the keeper's eyes",
          res["ok"] and res["paid"] == common["bed_loft"])
    L.release_expired(10 ** 9)
    fx.go_plain()
    res = L.rent_at_counter(conn, pid, sid, room_name=L.LOFT_NAME, locations=locations, gentry=True)
    check("P6 ...and an explicit gentry=True a named room's gentry price",
          res["ok"] and res["paid"] == gentry["bed_loft"] and res["booking"].get("gentry") is True)
    L.release_expired(10 ** 9)

    # a house nobody keeps charges the common price
    fx.go_noble()
    check("P6 a place with no keeper is the common price however he dresses (gentry_for is False)",
          L.gentry_for(conn, fx.seat_place, pid) is False)
    fx.go_plain()

    # ---- a train at the counter ------------------------------------------
    m1, m2 = fx.stranger[1], fx.stranger[2]
    from db import idle_engine as ie
    locations[m1] = locations[m2] = fx.tap
    ie._note(m1)["follow"] = {"t_cid": pid, "is_player": True}
    ie._note(m2)["follow"] = {"t_cid": pid, "is_player": True}
    check("P6 a plain lord with two souls following him into the taproom is taken for gentry",
          L.gentry_for(conn, sid, pid, locations=locations))
    ie._note(m1).pop("follow", None)
    ie._note(m2).pop("follow", None)
    locations.clear()

    # ---- booking on arrival ----------------------------------------------
    now = L.now_abs(conn)
    stop = {"type": "inn", "poi_id": fx.poi, "lodging": "lord_private"}
    party = [pid, m1, m2]
    j = {"char_id": pid, "is_player": True, "v": 2,
         "party": {"leader": pid, "companions": [m1, m2], "guards": []}}
    fx.go_plain()
    L.release_expired(10 ** 9)
    set_gold(conn, pid, 100000)
    rec = L.lodge_party_at_halt(conn, j, stop, now)
    want = gentry["room_private"] + 2 * gentry["bed_loft"]
    check("P6 BOOKING ON ARRIVAL: a plain lord riding in with two companions is a train: the "
          "keeper prices the whole night as gentry, and the record says so",
          rec and rec["slept"] == "beds" and rec["gentry"] is True and rec["paid"] == want,
          f"{rec} want {want}")
    bk = L.stays_of(sid, pid, now, conn=conn)
    check("P6 ...every booking of the night carries the flag", bk and all(b.get("gentry") for b in bk))
    view = L.vignette_view(conn, j, stop, now)
    opt = {o["key"]: o for o in view["options"]}
    check("P6 the dusk card prices each lodging on the footing the night was booked on",
          opt["loft"]["price"] == 3 * gentry["bed_loft"], str(opt["loft"]))
    before_gold = purse.balance(conn, (purse.CHAR, pid))
    ch = L.change_stay(conn, stop, "loft", party, now)
    moved_expect = 3 * gentry["bed_loft"] - want
    check("P6 changing the night is refunded/charged against the gentry coin already paid "
          "(the surcharge is not refunded as if it were a cheaper room)",
          ch["ok"] and ch["diff"] == moved_expect and ch["lodged"]["gentry"] is True
          and purse.balance(conn, (purse.CHAR, pid)) - before_gold == -moved_expect, str(ch)[:240])
    L.release_expired(10 ** 9)

    stop2 = {"type": "inn", "poi_id": fx.poi, "lodging": "lord_private"}
    j2 = {"char_id": pid, "is_player": True, "v": 2,
          "party": {"leader": pid, "companions": [], "guards": []}}
    rec2 = L.lodge_party_at_halt(conn, j2, stop2, now)
    check("P6 alone and plain, the same keeper charges the common price and the record says so",
          rec2 and rec2["gentry"] is False and rec2["paid"] == common["room_private"], str(rec2))
    L.release_expired(10 ** 9)

    # a counter booking taken at gentry is the lodging the arrival finds
    fx.go_noble()
    locations[pid] = fx.tap
    L.rent_at_counter(conn, pid, sid, lodging="lord_private", locations=locations)
    stop3 = {"type": "inn", "poi_id": fx.poi, "lodging": "lord_private"}
    rec3 = L.lodge_party_at_halt(conn, j2, stop3, now)
    check("P6 a night already held at the counter (gentry) is found by the arrival with its flag",
          rec3 and rec3["slept"] == "beds" and rec3["gentry"] is True
          and rec3["paid"] == gentry["room_private"], str(rec3))
    L.release_expired(10 ** 9)
    locations.clear()
    fx.go_plain()


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

class Fx:
    pass


def main():
    work = tempfile.mkdtemp(prefix="recognition_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        run_pure()
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "recognition_probe"))
            ph.assert_single_identity()
            locations = ph.wire(conn)
            fx = Fx()
            fx.pid = ph.world_ids(conn)[0]
            run_plain_set(conn, fx)
            run_causes(conn, fx, locations)
            if getattr(fx, "inn", None):
                run_lodging(conn, fx, locations)
    finally:
        if conn is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        for f in FAILED:
            print("  FAILED:", f)
        sys.exit(1)


if __name__ == "__main__":
    main()
