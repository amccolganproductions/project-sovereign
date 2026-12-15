"""
Wardrobe REACH probe — clothes-values phase 3 (docs/clothes_values_plan.md,
"The wardrobe UI" surfaces B and D, review decisions 1 and 5).

What this pins:

  R1  PACK FOR THE ROAD: a garment in the chest here goes into the saddle-roll
      of the lord's page standing beside him (kept "carried", carrier = the
      page) and back (kept at his chamber). Validated server-side: his own
      garment, in the chest here, never worn, a page present, capacity 6.
      The roll goes where the page goes: packed beside the page in another
      room, away without him. The view's `pack` block names the page.
  R2  SOMEONE ELSE'S CHEST: a chamber that is not his own offers its owner's
      chest (the room payload's `chest`), masked as he knows the owner; the
      view lists the owner's pieces with the known-anywhere tag. Take is
      THEFT through sneak_state.theft_witness_check: nobody present means no
      witness; an awake witness present sees it (caught event, the justice
      theft case naming the owner as victim, the witness's memory).
      Ownership passes to the lord, the garment is carried by him, and the
      blob carries `taken_from` = the owner of record.
  R3  DISGUISE: a commoner in finery that is not his own claims the station
      of the cloth (get_outfit, which name_knowledge and sneak_state read);
      his own clothes keep his recorded station.
  R4  RECOGNITION: the owner's prompt line for a distinctive stolen garment
      worn in front of them, with the wearer as the owner knows them; none
      for a plain one, none for a hidden (sneaking) wearer, none in pitch
      dark; the exact phrase joining; and the line in the real prompt, right
      after BODIES AROUND YOU.
  R5  INHERITANCE: a dead soul's unworn garments pass to the heir and show
      in the heir's wardrobe (reach); the worn set is buried (gone).

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe wardrobe_reach_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
import player_api      # noqa: E402
from fastapi import HTTPException  # noqa: E402
from db import drama_engine as de    # noqa: E402
from db import dressing              # noqa: E402
from db import name_knowledge as nk  # noqa: E402
from db import outfit_catalogue as OC  # noqa: E402
from db import outfit_store          # noqa: E402
from db import outfit_values as OV   # noqa: E402
from db import sneak_state as sn     # noqa: E402
from db import wardrobe              # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


conn = main.conn
LOC = main.character_locations


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def blob(iid):
    r = rows("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": iid})
    return json.loads(r[0][0]) if r and r[0][0] else None


def owner_of(iid):
    r = rows("MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
             "RETURN c.id ORDER BY c.id", {"i": iid})
    return [x[0] for x in r]


def put(cid, room):
    move_engine._write_both(cid, room)


def refused(call, reason):
    try:
        call()
        return False, None
    except HTTPException as e:
        d = e.detail if isinstance(e.detail, dict) else {}
        return (e.status_code == 409 and d.get("reason") == reason), d.get("reason")


def tags(cid, room):
    r = dressing.reach(conn, cid, room_id=room, locations=LOC, mint=True)
    return {e["item_id"]: e for e in r["items"]}


_EXTRA = [0]


def mint_extra(owner, like, kept, carrier=None, **over):
    """A further garment for `owner`, cloned from instance `like`."""
    _EXTRA[0] += 1
    inst = {k: v for k, v in dict(like).items() if k != "item_id"}
    inst.update(over)
    inst["item_id"] = f"gar_probe_{owner[:8]}_{_EXTRA[0]}"
    wardrobe._create(conn, owner, inst, kept, carrier)
    return inst["item_id"]


def alive_souls(extra=""):
    return rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                "AND coalesce(c.is_placeholder, false) = false "
                f"AND NOT 'Player' IN c.roles {extra}RETURN c.id, c.name, c.gender "
                "ORDER BY c.id")


# ---------------------------------------------------------------------------
# The stage: the lord in his own chamber, his page beside him.
# ---------------------------------------------------------------------------
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
check("setup: the world carries the outfit columns",
      outfit_store.outfit_ready(conn)
      and outfit_store.has_column(conn, "ItemNode", "blob"))
outfit_store.ensure_dressed(conn, pid)
HOME = outfit_store.wardrobe_home(conn, pid)
check("setup: the lord has a chest room", bool(HOME) and HOME != "carried", str(HOME))
put(pid, HOME)
wardrobe.ensure(conn, pid)

from db.household_generator import page_of  # noqa: E402
PAGE = page_of(conn, pid)
if not PAGE:
    PAGE = alive_souls()[0][0]
    conn.execute("MATCH (c:Character {id: $id}) SET c.serves_cid = $p",
                 {"id": PAGE, "p": pid})
page_name = rows("MATCH (c:Character {id: $id}) RETURN c.name", {"id": PAGE})[0][0]
OTHER = rows("MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
             "WHERE r.type = 'Room' AND r.id <> $h AND s.type = 'Structure' "
             "RETURN r.id ORDER BY r.id LIMIT 1", {"h": HOME})[0][0]

# ---------------------------------------------------------------------------
# R1 pack for the road
# ---------------------------------------------------------------------------
put(PAGE, OTHER)
v = player_api.get_wardrobe()
check("R1a no page beside him: the view's pack block has no page (tab off) "
      "and carries the tooltip", v.get("pack") and v["pack"]["page"] is None
      and v["pack"].get("no_page") == "No page or valet with you", str(v.get("pack")))
t = tags(pid, HOME)
chest = sorted(i for i, e in t.items() if e["reach"] == "here")
worn_now = sorted(i for i, e in t.items() if e["reach"] == "worn")
check("setup: garments in the chest and on his back", chest and worn_now,
      f"{len(chest)} in the chest")
ok, why = refused(lambda: player_api.post_wardrobe_pack(
    player_api.WardrobeItemBody(item_id=chest[0])), "no_page_here")
check("R1b pack with no page present is refused (409 no_page_here)", ok, str(why))

put(PAGE, HOME)
v = player_api.get_wardrobe()
check("R1c the page beside him: the pack block names him, 0 of 6",
      (v["pack"].get("page") or {}).get("id") == PAGE
      and page_name in (v["pack"].get("roll_title") or "")
      and v["pack"].get("roll_count") == "0 of 6"
      and set(v["pack"]["chest"]) == set(chest), str(v.get("pack")))
first = chest[0]
v = player_api.post_wardrobe_pack(player_api.WardrobeItemBody(item_id=first))
b = blob(first)
check("R1d pack: kept carried, carrier = the page, in the roll",
      b["kept"] == "carried" and b["carrier"] == PAGE
      and first in v["pack"]["roll"] and first not in v["pack"]["chest"])
check("R1e ...and reach tags it packed (selectable)",
      tags(pid, HOME)[first]["reach"] == "packed")
ok, why = refused(lambda: player_api.post_wardrobe_pack(
    player_api.WardrobeItemBody(item_id=worn_now[0])), "worn")
check("R1f what he wears is never packed (409 worn)", ok, str(why))
stranger = alive_souls()[-1][0]
outfit_store.ensure_dressed(conn, stranger)
wardrobe.ensure(conn, stranger)
foreign = next(iter(wardrobe.worn_item_ids(conn, stranger)), None)
ok, why = refused(lambda: player_api.post_wardrobe_pack(
    player_api.WardrobeItemBody(item_id=foreign)), "foreign")
check("R1g another's garment is refused (409 foreign)", ok, str(why))
ok, why = refused(lambda: player_api.post_wardrobe_pack(
    player_api.WardrobeItemBody(item_id=first)), "not_in_chest")
check("R1h a garment already in the roll is not in the chest (409)", ok, str(why))
# Fill the roll to capacity (minting spares if the chest runs short).
like = blob(chest[0])["values"]
spare = [i for i in chest[1:]]
while len(spare) < dressing.ROLL_CAPACITY:
    spare.append(mint_extra(pid, like, HOME))
for iid in spare[:dressing.ROLL_CAPACITY - 1]:
    player_api.post_wardrobe_pack(player_api.WardrobeItemBody(item_id=iid))
v = player_api.get_wardrobe()
check("R1i six in the roll: 6 of 6", len(v["pack"]["roll"]) == 6
      and v["pack"]["roll_count"] == "6 of 6", str(v["pack"].get("roll_count")))
seventh = spare[dressing.ROLL_CAPACITY - 1]
ok, why = refused(lambda: player_api.post_wardrobe_pack(
    player_api.WardrobeItemBody(item_id=seventh)), "full")
check("R1j a seventh is refused (409 full)", ok, str(why))
v = player_api.post_wardrobe_unpack(player_api.WardrobeItemBody(item_id=first))
b = blob(first)
check("R1k unpack: back in the chest (kept at his chamber, no carrier)",
      b["kept"] == HOME and b["carrier"] is None and first in v["pack"]["chest"])
ok, why = refused(lambda: player_api.post_wardrobe_unpack(
    player_api.WardrobeItemBody(item_id=first)), "not_packed")
check("R1l unpacking what is not in the roll is refused (409 not_packed)", ok, str(why))
# The roll goes where the page goes.
rolled = spare[0]
put(PAGE, OTHER)
put(pid, OTHER)
check("R1m the page and the lord in another room: the roll is packed there",
      tags(pid, OTHER)[rolled]["reach"] == "packed")
ok, why = refused(lambda: player_api.post_wardrobe_unpack(
    player_api.WardrobeItemBody(item_id=rolled)), "not_at_chest")
check("R1n away from his chamber the roll cannot be emptied into the chest "
      "(409 not_at_chest)", ok, str(why))
put(PAGE, HOME)
check("R1o the page gone home without him: the roll is away",
      tags(pid, OTHER)[rolled]["reach"] == "away")
put(pid, HOME)
for iid in list(spare[:dressing.ROLL_CAPACITY - 1]):
    if blob(iid)["carrier"] == PAGE:
        player_api.post_wardrobe_unpack(player_api.WardrobeItemBody(item_id=iid))
check("R1p all unpacked again", not player_api.get_wardrobe()["pack"]["roll"])

# ---------------------------------------------------------------------------
# R2 someone else's chest
# ---------------------------------------------------------------------------
O = R = None
for cid, nm, g in alive_souls("AND coalesce(c.serves_cid, '') = '' "):
    bed = outfit_store._bed_of(conn, cid)
    if not bed or bed in (HOME,) or cid in (PAGE, stranger):
        continue
    if dressing.is_own_chamber(conn, pid, bed):
        continue
    owners = dressing.chest_owners(conn, bed, exclude=pid)
    if cid in owners and len(owners) == 1:
        O, O_name, O_gender, R = cid, nm, g, bed
        break
if O is None:
    # HARNESS (northwatchmoor, 2026-10-27): a newer world sleeps nearly everyone
    # in shared dormitories, so no soul owns a chamber alone. Mint the fixture:
    # give one ordinary soul an EMPTY room of the structure he already sleeps in
    # (his SLEEPS_AT re-pointed), so the chest is his alone.
    _sleepers = {r[0] for r in rows(
        "MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) RETURN DISTINCT r.id")}
    for cid, nm, g in alive_souls("AND coalesce(c.serves_cid, '') = '' "):
        bed = outfit_store._bed_of(conn, cid)
        if not bed or bed == HOME or cid in (PAGE, stranger):
            continue
        free = [r[0] for r in rows(
            "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $b}) "
            "MATCH (s)-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
            "RETURN r.id ORDER BY r.id", {"b": bed})
            if r[0] not in _sleepers and r[0] not in (HOME, OTHER)]
        if not free:
            continue
        # what he already keeps in the old dormitory chest goes with him; a soul
        # with nothing spare there would open an empty chest, so he is passed over
        _moves = []
        for _iid, _raw in rows(
                "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
                "RETURN i.id, i.blob", {"c": cid}):
            try:
                _b = json.loads(_raw) if _raw else None
            except (TypeError, ValueError):
                _b = None
            if isinstance(_b, dict) and _b.get("kept") == bed:
                _b["kept"] = free[0]
                _moves.append((_iid, _b))
        conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) "
                     "DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
                     "CREATE (c)-[:SLEEPS_AT]->(r)", {"c": cid, "r": free[0]})
        for _iid, _b in _moves:
            conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                         {"i": _iid, "b": json.dumps(_b)})
        if dressing.chest_owners(conn, free[0], exclude=pid) == [cid]:
            O, O_name, O_gender, R = cid, nm, g, free[0]
            break
check("setup: a soul with a chamber of their own", O is not None)
if O:
    # Clear the room: nobody but the lord.
    for c, r in list(LOC.items()):
        if r == R and c != pid:
            put(c, OTHER)
    put(pid, R)
    put(O, OTHER)
    brief = main.get_room_details().get("chest")
    lab = dressing._person(conn, pid, O)
    check("R2a the room payload offers the owner's chest, masked as he knows them",
          brief and brief["owners"][0]["id"] == O
          and brief["open_label"] == "Open " + dressing.possessive(lab["label"], lab["known"])
          + " chest", str(brief))
    put(pid, HOME)
    home_room = main.get_room_details()
    check("R2b his own chamber offers no one else's chest", home_room.get("chest") is None)
    put(pid, R)
    # get_room_details() above seeds structure presence on an unplayed world;
    # re-clear R so the unseen chest/take checks below truly have nobody watching.
    for c, r in list(LOC.items()):
        if r == R and c != pid:
            put(c, OTHER)
    put(O, OTHER)
    # HARNESS (northwatchmoor, 2026-10-27): a lesser soul's roll can give nothing
    # spare (only the worn set), which would open an empty chest; the probe
    # lays one spare in it, cloned from what he wears.
    if not any(_r[1] and json.loads(_r[1]).get("kept") == R for _r in rows(
            "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode) "
            "RETURN i.id, i.blob", {"c": O})):
        _like = next(iter(((outfit_store.load_outfit(conn, O) or {})
                           .get("worn") or {}).values()))
        mint_extra(O, _like, R)
    cv = player_api.get_wardrobe_chest()
    grp = cv["groups"][0]
    check("R2c the chest opens: minted, grouped by owner, titled",
          (outfit_store.load_outfit(conn, O) or {}).get("minted")
          and grp["owner"]["id"] == O and grp["items"]
          and cv["title"].lower().endswith("chest"), str(cv.get("title")))
    print(f"   chest: {cv.get('title')} | {cv.get('sub')} | {cv.get('warning')}")
    # One distinctive, one plain piece in the chest (cloned if the roll
    # gave none of a kind).
    base = grp["items"][0]
    base_vals = blob(base["item_id"])["values"]
    dist = next((c["item_id"] for c in grp["items"] if c["distinctive"]), None)
    plain = next((c["item_id"] for c in grp["items"] if not c["distinctive"]), None)
    red = next(k for k, d in OC.DYES.items() if not d.get("natural"))
    if not dist:
        dist = mint_extra(O, base_vals, R, dye=red, trim=None, pattern="plain")
    if not plain:
        g_plain = next(k for k, g in OC.CATALOGUE.items()
                       if g["slot"] == base_vals["slot"] and "wool" in g["fabrics"])
        plain = mint_extra(O, {"g": g_plain, "slot": base_vals["slot"]}, R,
                           fabric="wool", dye=None, dye2=None, trim=None,
                           pattern="plain")
    check("setup: a distinctive and a plain piece in the chest",
          OV.is_distinctive(blob(dist)["values"])
          and not OV.is_distinctive(blob(plain)["values"]))
    cv = player_api.get_wardrobe_chest()
    cards = {c["item_id"]: c for g in cv["groups"] for c in g["items"]}
    want = "she would know it anywhere" if str(O_gender).lower().startswith("f") \
        else "he would know it anywhere"
    check("R2d the tags: known anywhere (owner's gender) / plain",
          cards[dist]["known_tag"] == want
          and cards[plain]["known_tag"] == "plain: it could be anyone's",
          f"{cards[dist].get('known_tag')} / {cards[plain].get('known_tag')}")
    check("R2e nobody watching: an empty watch list",
          cv["watchers"] == [] and cv.get("watch_line"))
    # Take with nobody present: no witness.
    now = de.now_abs(conn)
    ev_before = rows("MATCH (e:EventNode) WHERE e.template_key = 'caught_stealing' "
                     "RETURN count(e)")[0][0]
    tk = player_api.post_wardrobe_take(player_api.WardrobeItemBody(item_id=plain))
    bp = blob(plain)
    check("R2f take unseen: his now, carried by him, taken_from the owner",
          owner_of(plain) == [pid] and bp["kept"] == "carried"
          and bp["carrier"] == pid and bp.get("taken_from") == O
          and tk.get("seen") is False and tk.get("narration"), str(bp))
    ev_after = rows("MATCH (e:EventNode) WHERE e.template_key = 'caught_stealing' "
                    "RETURN count(e)")[0][0]
    check("R2g ...and nobody present means no witness (no caught event)",
          ev_after == ev_before, f"{ev_before} -> {ev_after}")
    check("R2h the taken piece is gone from the chest",
          plain not in {c["item_id"] for g in tk["groups"] for c in g["items"]})
    ok, why = refused(lambda: player_api.post_wardrobe_take(
        player_api.WardrobeItemBody(item_id=plain)), "not_here")
    check("R2i it cannot be taken twice (409 not_here)", ok, str(why))

    # Take with an awake witness: scan for the minute the witness's glance
    # lands (the dice are keyed, so this is deterministic).
    W = next(c for c, _n, _g in alive_souls() if c not in (O, PAGE, stranger))
    put(W, R)
    member = sn.roster_for_rooms(conn, {W: R}, {R})[0]
    t_seen = None
    for k in range(0, 4000):
        m = now + k
        st = sn._observer_state(member, (m % 1440) // 60,
                                de.date_of_abs(m).isoformat())
        if st.get("asleep"):
            continue
        if sn.h01(f"stealsee|{W}|{pid}|{m}|{dist}") < 0.02:
            t_seen = m
            break
    check("setup: a minute the witness is awake and looking", t_seen is not None)
    cv = player_api.get_wardrobe_chest()
    wl = dressing._person(conn, pid, W)
    check("R2j the warning names who is watching, masked",
          any(x["id"] == W for x in cv["watchers"])
          and dressing._the(wl["label"], wl["known"]).lower()
          in cv["watch_line"].lower(), str(cv.get("watch_line")))
    print(f"   watch: {cv.get('watch_line')}")
    events = []
    res = dressing.take(conn, pid, dist, R, LOC, t_seen, events)
    ev = res.get("event_id")
    check("R2k take seen: the theft path fires (a caught_stealing event)",
          res.get("ok") and res.get("seen") and ev and rows(
              "MATCH (e:EventNode {id: $e}) RETURN e.template_key", {"e": ev})
          [0][0] == "caught_stealing", str(res))
    case = rows("MATCH (k:CaseNode {id: $id}) RETURN k.crime, k.victim_id, "
                "k.accuser_id", {"id": f"case_{ev}"}) if ev else []
    check("R2l ...the justice theft case names the owner as the victim",
          case and case[0][0] == "theft" and case[0][1] == O and case[0][2] == W,
          str(case))
    # Crimes & Punishment C3: a seen take is a GRIEVANCE - on record, not
    # before the court until the witness (or the victim) presses it; or
    # 'moot' (on record against nobody) when the witness never knew the face.
    cstate = rows("MATCH (k:CaseNode {id: $id}) RETURN k.state",
                  {"id": f"case_{ev}"}) if ev else []
    check("R2l2 ...and the case is an unpressed 'grievance' (or on record "
          "against nobody), never yet before the moot",
          cstate and cstate[0][0] in ("grievance", "moot"), str(cstate))
    check("R2m ...the witness remembers it",
          bool(ev) and bool(rows("MATCH (c:Character {id: $w})-[:HAS_MEMORY]->"
                                 "(m:MemoryNode {id: $m}) RETURN m.id",
                                 {"w": W, "m": f"mem_{ev}_{W}"})))
    bd = blob(dist)
    check("R2n ...and the garment is his, taken_from the owner, marked public",
          owner_of(dist) == [pid] and bd.get("taken_from") == O
          and (bd.get("prov") or {}).get("public") is True)
    put(W, OTHER)

# ---------------------------------------------------------------------------
# R3 disguise
# ---------------------------------------------------------------------------
fine = None
for gid, g in OC.CATALOGUE.items():
    if g["slot"] not in ("body", "outer"):
        continue
    fab = next((f for f in g.get("fabrics") or []
                if int(OC.FABRICS.get(f, {}).get("tier", 0)) >= 3), None)
    if fab:
        fine = {"g": gid, "slot": g["slot"], "fabric": fab}
        break
check("setup: a garment of noble cloth", fine is not None
      and OV.claimed_station({fine["slot"]: fine}) == "noble")
C = None
for cid, _n, _g in alive_souls("AND coalesce(c.is_noble, false) = false "):
    if cid in (O, PAGE, stranger):
        continue
    outfit_store.ensure_dressed(conn, cid)
    rec = outfit_store.load_outfit(conn, cid) or {}
    if rec.get("station") == "commoner" and rec.get("worn"):
        C = cid
        break
check("setup: a commoner", C is not None)
if C and fine:
    wardrobe.ensure(conn, C)
    rec = outfit_store.load_outfit(conn, C)
    own_worn = {s: dict(i) for s, i in rec["worn"].items()}
    check("R3a his own clothes: the recorded station",
          outfit_store.get_outfit(conn, C)["station"] == "commoner")
    victim = O or stranger
    fid = mint_extra(C, fine, "carried", C)
    b = blob(fid)
    b["taken_from"] = victim
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                 {"i": fid, "b": json.dumps(b)})
    stolen = dict(blob(fid)["values"], item_id=fid)
    outfit_store.wear(conn, C, dict(own_worn, **{fine["slot"]: stolen}),
                      station=rec.get("station"))
    check("R3b in stolen finery he claims the finery's station",
          outfit_store.get_outfit(conn, C)["station"] == "noble",
          str(outfit_store.get_outfit(conn, C).get("station")))
    check("R3c ...the record still keeps his own",
          outfit_store.load_outfit(conn, C)["station"] == "commoner")
    # Owned by another outright (not stolen, not his): the same.
    b = blob(fid)
    b.pop("taken_from", None)
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                 {"i": fid, "b": json.dumps(b)})
    conn.execute("MATCH (c:Character)-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) DELETE r",
                 {"i": fid})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": victim, "i": fid})
    check("R3d a garment owned by another reads the same",
          outfit_store.get_outfit(conn, C)["station"] == "noble")
    outfit_store.wear(conn, C, own_worn, station=rec.get("station"))
    check("R3e back in his own: the recorded station again",
          outfit_store.get_outfit(conn, C)["station"] == "commoner")
    # name_knowledge reads it through get_outfit (a stranger's view of the
    # lord): the lord in stolen rags reads as the rags.
    rags = next((k for k, g in OC.CATALOGUE.items()
                 if g["slot"] == "body" and "wool" in g["fabrics"]
                 and g.get("sex") in ("m", "any", None)), None)
    if rags:
        prec = outfit_store.load_outfit(conn, pid)
        p_own = {s: dict(i) for s, i in prec["worn"].items()}
        rid = mint_extra(pid, {"g": rags, "slot": "body"}, "carried", pid,
                         fabric="wool", dye=None, dye2=None, trim=None,
                         pattern="plain")
        b = blob(rid)
        b["taken_from"] = victim
        conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                     {"i": rid, "b": json.dumps(b)})
        outfit_store.wear(conn, pid, {"body": dict(b["values"], item_id=rid)},
                          station=prec.get("station"))
        player_row, _n = main.fetch_characters(conn)
        stranger_eye = next(
            (c for c, _n2, _g2 in alive_souls()
             if not nk.perceived_player(conn, c, player_row)["known"]), None)
        pp = nk.perceived_player(conn, stranger_eye, player_row) if stranger_eye else {}
        check("R3f name_knowledge: a stranger reads the lord in stolen rags "
              "as a commoner", pp.get("station") == "commoner", str(pp))
        outfit_store.wear(conn, pid, p_own, station=prec.get("station"))
        pp = nk.perceived_player(conn, stranger_eye, player_row) if stranger_eye else {}
        check("R3g ...and in his own clothes as his recorded station",
              pp.get("station") == prec.get("station"), str(pp))

# ---------------------------------------------------------------------------
# R4 recognition
# ---------------------------------------------------------------------------
check("R4a the phrase joins: one",
      dressing.recognition_line("Ketil", ["scarlet cotehardie"])
      == "Ketil is wearing your scarlet cotehardie.")
check("R4b the phrase joins: two",
      dressing.recognition_line("Ketil", ["scarlet cotehardie", "gilt girdle"])
      == "Ketil is wearing your scarlet cotehardie and your gilt girdle.")
check("R4c the phrase joins: three",
      dressing.recognition_line("Ketil", ["a", "b", "c"])
      == "Ketil is wearing your a, your b and your c.")
if O:
    put(pid, R)
    put(O, R)
    dslot = blob(dist)["values"]["slot"]
    res = dressing.dress(conn, pid, {dslot: dist}, room_id=R, locations=LOC)
    check("setup: the lord puts on the stolen distinctive piece", res.get("ok"),
          str(res))
    player_row, _n = main.fetch_characters(conn)
    known = nk.perceived_player(conn, O, player_row)["known"]
    label = pname if known else "The one before you"
    expect = dressing.recognition_line(label, [OV.garment_phrase(blob(dist)["values"])])
    lines = dressing.recognition_lines(conn, O, [player_row], room_id=R, locations=LOC)
    check("R4d the owner sees it: one line, the wearer as they know him",
          lines == [expect], f"{lines} != {[expect]}")
    print(f"   recognition: {lines}")
    # Hidden by a sneak: nothing.
    sn.set_sneaking(conn, pid, de.now_abs(conn), (), room_id=R)
    hidden = sn.is_sneaking(conn, pid)
    lines_h = dressing.recognition_lines(conn, O, [player_row], room_id=R, locations=LOC)
    sn.clear_sneaking(conn, pid)
    check("R4e a hidden (sneaking) wearer draws no line", hidden and lines_h == [],
          f"sneaking={hidden} {lines_h}")
    # Pitch dark: nothing.
    from db import light_state as _ls  # noqa: E402
    _real = _ls.room_light
    _ls.room_light = lambda *a, **k: {"level": "pitch"}
    try:
        lines_d = dressing.recognition_lines(conn, O, [player_row], room_id=R,
                                             locations=LOC)
    finally:
        _ls.room_light = _real
    check("R4f in pitch dark no line", lines_d == [], str(lines_d))
    # The real prompt: right after BODIES AROUND YOU.

    class _Msg:
        def __init__(self, c):
            self.content = c
            self.reasoning_content = ""

    class _Resp:
        def __init__(self, c):
            self.choices = [type("Ch", (), {"message": _Msg(c)})()]

    class _Fake:
        def __init__(self):
            self.calls = []
            outer = self

            class _Comp:
                def create(self, **kw):
                    outer.calls.append(kw)
                    return _Resp('{"thought": "t", "acts": [], "speech": "Aye.", '
                                 '"beat": "", "stated_facts": {}}')
            self.chat = type("C", (), {})()
            self.chat.completions = _Comp()

    player_row, npcs = main.fetch_characters(conn)
    spk = next((n for n in npcs if n["id"] == O), None)
    if spk is not None:
        main.active_parley_members = {pid, O}
        fake = _Fake()
        try:
            main.run_dialogue_generation(fake, spk, [], conn, [player_row] + npcs)
        except Exception as exc:
            print(f"  (dialogue generation raised after the prompt: {exc})")
        userm = ""
        if fake.calls:
            userm = next((m["content"] for m in fake.calls[-1]["messages"]
                          if m["role"] == "user"), "")
        after = userm.split("BODIES AROUND YOU", 1)[-1] if "BODIES AROUND YOU" in userm else ""
        body_end = after.split("\n", 1)[-1] if after else ""
        check("R4g the line rides the real prompt, right after BODIES AROUND YOU",
              bool(after) and body_end.startswith(expect + "\n"),
              repr(body_end[:200]))
    else:
        check("R4g the owner is in the scene for the prompt", False, "not in npcs")
    # A plain stolen piece: no line.
    pslot = blob(plain)["values"]["slot"]
    worn_set = {dslot: None}
    worn_set[pslot] = plain
    res = dressing.dress(conn, pid, worn_set, room_id=R, locations=LOC)
    player_row, _n = main.fetch_characters(conn)
    lines_p = dressing.recognition_lines(conn, O, [player_row], room_id=R, locations=LOC)
    check("R4h a plain stolen piece draws no line", res.get("ok") and lines_p == [],
          f"{res.get('reason')} {lines_p}")

# ---------------------------------------------------------------------------
# R4i-l the bare body is SAID in BODIES AROUND YOU (report 20261117-020743)
# ---------------------------------------------------------------------------
import dialogue_dynamic_prompts as _ddp  # noqa: E402
from db import light_state as _ls2  # noqa: E402
_was = rows("MATCH (c:Character {id: $id}) RETURN c.clothing", {"id": pid})[0][0] or ""


def _set_cloth(txt):
    conn.execute("MATCH (c:Character {id: $id}) SET c.clothing = $t",
                 {"id": pid, "t": txt})


try:
    _set_cloth("Naked.")
    _bc = dressing.bare_clauses(conn, [pid], room_id=HOME)
    check("R4i a naked body gets the naked clause", _bc.get(pid) == _ddp.DYN_BODIES_NAKED, str(_bc))
    _set_cloth("Nothing at all.")       # an older world's text, before 'Naked.' (user 11-17)
    _bc = dressing.bare_clauses(conn, [pid], room_id=HOME)
    check("R4i2 ...and an older world's 'Nothing at all.' still reads as naked",
          _bc.get(pid) == _ddp.DYN_BODIES_NAKED, str(_bc))
    _set_cloth("Nothing but a linen shirt and a pair of braies.")
    _bc = dressing.bare_clauses(conn, [pid], room_id=HOME)
    check("R4j underthings alone are named",
          _bc.get(pid) == ", in nothing but a linen shirt and a pair of braies", str(_bc))
    _set_cloth("A blue wool cotehardie.")
    check("R4k a dressed body gets no clause",
          dressing.bare_clauses(conn, [pid], room_id=HOME) == {})
    _set_cloth("Naked.")
    _real2 = _ls2.room_light
    _ls2.room_light = lambda *a, **k: {"level": "pitch"}
    try:
        _bd = dressing.bare_clauses(conn, [pid], room_id=HOME)
    finally:
        _ls2.room_light = _real2
    check("R4l in pitch dark nothing is seen", _bd == {}, str(_bd))
finally:
    _set_cloth(_was or "Naked.")

# ---------------------------------------------------------------------------
# R5 inheritance
# ---------------------------------------------------------------------------
D = None
for cid, _n, _g in alive_souls():
    if cid in (O, PAGE, stranger, C):
        continue
    sp = rows("MATCH (c:Character {id: $id})-[:MARRIED_TO]-(s:Character) "
              "WHERE coalesce(s.is_dead, false) = false AND NOT 'Player' IN s.roles "
              "RETURN s.id ORDER BY s.id LIMIT 1", {"id": cid})
    if sp and outfit_store._bed_of(conn, cid):
        # the premise needs a soul with garments in the press beyond those on his back: a stocked
        # wardrobe varies by soul (and world), so take the first married, bedded soul who has some
        outfit_store.ensure_dressed(conn, cid)
        wardrobe.ensure(conn, cid)
        _w = set(wardrobe.worn_item_ids(conn, cid))
        if {i for i, _b in dressing._owned_garments(conn, cid)} - _w:
            D = cid
            break
check("setup: a married soul to die", D is not None)
if D:
    from db import death_engine  # noqa: E402
    outfit_store.ensure_dressed(conn, D)
    wardrobe.ensure(conn, D)
    worn_ids = set(wardrobe.worn_item_ids(conn, D))
    owned = {i for i, _b in dressing._owned_garments(conn, D)}
    unworn = sorted(owned - worn_ids)
    check("setup: the dead has worn and unworn garments", worn_ids and unworn)
    death_engine.kill(conn, D, "probe", locations=LOC)
    heirs = {o for i in unworn for o in owner_of(i)}
    heir = next(iter(heirs), None)
    check("R5a every unworn garment passed to one living heir",
          len(heirs) == 1 and heir != D and not rows(
              "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false)",
              {"id": heir})[0][0], str(heirs))
    if heir:
        r = dressing.reach(conn, heir, locations=LOC, mint=True)
        have = {e["item_id"] for e in r["items"]}
        check("R5b ...and they show in the heir's wardrobe (reach)",
              set(unworn) <= have, str(sorted(set(unworn) - have)[:3]))
    check("R5c the worn set is buried with the dead (gone)",
          not rows("MATCH (i:ItemNode) WHERE i.id IN $ids RETURN i.id",
                   {"ids": sorted(worn_ids)}))

# ---------------------------------------------------------------------------
# R6 outdoor reach, scoped wardrobe view/preview/dress agreement, SEEN_M bare
# ---------------------------------------------------------------------------
from db import earshot               # noqa: E402
from db import idle_engine as ie     # noqa: E402
from db import order_engine as oe    # noqa: E402
from db import pda_reaction          # noqa: E402
from db import pose_store            # noqa: E402

r6_slot = like["slot"]
rolled_r6 = mint_extra(pid, like, "carried", PAGE)
put(pid, OTHER)
put(PAGE, OTHER)
r_none = dressing.reach(conn, pid, room_id=OTHER, locations=None, mint=True)
r_none_map = {e["item_id"]: e["reach"] for e in r_none["items"]}
ah_none = dressing.attendant_here(conn, pid, OTHER, locations=None)
check("R6a dressing.reach(..., locations=None) finds page in same room by LOCATED_IN",
      r_none_map.get(rolled_r6) == "packed" and ah_none[0] == PAGE,
      f"{r_none_map.get(rolled_r6)} {ah_none}")
put(PAGE, HOME)
r_none_away = {e["item_id"]: e["reach"]
               for e in dressing.reach(conn, pid, room_id=OTHER, locations=None, mint=True)["items"]}
check("R6a2 ...and tags it away when the page is in another room",
      r_none_away.get(rolled_r6) == "away", str(r_none_away.get(rolled_r6)))

_town_r6_rows = rows(
    "MATCH (l:LocationNode) WHERE l.type = 'Settlement' RETURN l.id ORDER BY l.id LIMIT 1")
TOWN_R6 = _town_r6_rows[0][0] if _town_r6_rows else None
check("R6 setup: a town street exists", bool(TOWN_R6))
if TOWN_R6:
    main.active_parley_members.clear()
    put(pid, TOWN_R6)
    put(PAGE, TOWN_R6)
    now_r6 = int(de.now_abs(conn))
    pose_store.set_pose(conn, pid, {"kind": "stand", "ref": TOWN_R6, "x": 0.0, "z": 0.0})
    try:
        # Page 200 m off: GET /api/wardrobe, preview, and dress all refuse (R-W3 #6).
        earshot.note_spots(TOWN_R6, now_r6, [{"id": PAGE, "x": 200.0, "z": 0.0}])
        v_far = player_api.get_wardrobe()
        far_tags = {c["item_id"]: c["reach"] for c in v_far["items"]}
        prev_far = player_api.post_wardrobe_preview(
            player_api.WardrobeWornBody(worn={r6_slot: rolled_r6}))
        ok_far, why_far = refused(lambda: player_api.post_wardrobe_dress(
            player_api.WardrobeWornBody(worn={r6_slot: rolled_r6})), "away")
        check("R6b street with page 200 m off: view tags away (no page), preview & dress refuse",
              far_tags.get(rolled_r6) == "away" and v_far["pack"]["page"] is None
              and not prev_far.get("ok") and ok_far,
              f"tag={far_tags.get(rolled_r6)} pack={v_far['pack'].get('page')} "
              f"prev={prev_far} why={why_far}")

        # Page at hand (5 m): GET /api/wardrobe, preview, and dress all succeed.
        earshot.note_spots(TOWN_R6, now_r6, [{"id": PAGE, "x": 5.0, "z": 0.0}])
        v_near = player_api.get_wardrobe()
        near_tags = {c["item_id"]: c["reach"] for c in v_near["items"]}
        prev_near = player_api.post_wardrobe_preview(
            player_api.WardrobeWornBody(worn={r6_slot: rolled_r6}))
        d_near = player_api.post_wardrobe_dress(
            player_api.WardrobeWornBody(worn={r6_slot: rolled_r6}))
        check("R6c street with page at hand (5 m): view tags packed, preview & dress succeed",
              near_tags.get(rolled_r6) == "packed"
              and (v_near["pack"].get("page") or {}).get("id") == PAGE
              and prev_near.get("ok") and d_near["worn"].get(r6_slot) == rolled_r6,
              f"tag={near_tags.get(rolled_r6)} prev={prev_near} worn={d_near.get('worn')}")

        # Undress on a street: only bystanders within SEEN_M react.
        oe.ensure_schema(conn)
        conn.execute("MATCH (g:GameState) SET g.current_time = $t", {"t": 12 * 60})
        now_u = int(de.now_abs(conn))
        day_key_u = de.date_of_abs(now_u).isoformat()
        awake_cands = []
        for _cid, _nm, _gn in alive_souls():
            if _cid in (pid, PAGE, D):
                continue
            if ie._is_infant_cid(conn, _cid, now_u):
                continue
            _mem = sn.roster_for_rooms(conn, {_cid: TOWN_R6}, {TOWN_R6})
            if not _mem or sn._observer_state(_mem[0], 12, day_key_u).get("asleep"):
                continue
            awake_cands.append(_cid)
            if len(awake_cands) >= 2:
                break
        check("R6 setup: two awake adult bystanders on the street", len(awake_cands) == 2)
        if len(awake_cands) == 2:
            NEAR_B, FAR_B = awake_cands
            for _c, _r in list(LOC.items()):
                if _r == TOWN_R6 and _c not in (pid, NEAR_B, FAR_B):
                    put(_c, OTHER)
            for _b in (NEAR_B, FAR_B):
                put(_b, TOWN_R6)
                ie._held_poses.pop(_b, None)
                oe.clear(conn, _b)
            ie._held_poses.pop(pid, None)
            pda_reaction._EVENT.clear()
            pda_reaction._REACTED.clear()
            earshot.clear()
            earshot.note_spots(TOWN_R6, now_u, [
                {"id": NEAR_B, "x": 15.0, "z": 0.0},
                {"id": FAR_B, "x": 180.0, "z": 0.0},
            ])
            player_api.post_wardrobe_undress()
            check("R6d undress on a street: only soul within SEEN_M reacts",
                  (NEAR_B, (pid, pid)) in pda_reaction._REACTED
                  and (FAR_B, (pid, pid)) not in pda_reaction._REACTED,
                  f"reacted={[k[0] for k in pda_reaction._REACTED]}")
    finally:
        earshot.clear()
        pose_store.clear_pose(conn, pid)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
