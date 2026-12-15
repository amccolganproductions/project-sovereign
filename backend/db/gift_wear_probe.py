"""
Gift-and-wear probe - "if I buy something to give someone later, can I, and can
they wear it?" (user, 2026-11-12).

The chain, through the REAL accept path (handshake._settle_gift -> dialogue_actions
._give_item -> post_engine._give_item + _rehome_garment):

  a  the receiver OWNS_ITEM the gift and the giver no longer does
  b  a bought garment's blob is hers to wear: kept carried, carrier = her
  c  it is in none of the giver's outfit (worn, last)
  d  dressing.reach lists it for her as reachable (CARRIED)
  e  dressing.dress puts it on her; Character.outfit and .clothing follow
  f  a garment WORN by the giver and given off his back leaves his outfit
     consistent (the slot bare, the worn item no longer his, `last` clean)
  g  a non-garment (a silver ring) moves ownership and is just carried
  h  a refused gift (and a garment of the household's own roll) moves nothing
  i  WARM receiver (opinion past indifference): she wears it at once, it joins
     her kept set and Dress again keeps it; given while she stands bare it
     joins the set she dresses in; a second gift for the same place replaces
     the first; the same piece cannot be given twice
  j  COOL receiver: kept carried, pending; the morning puts it on only into an
     empty place or over a cheaper piece (outfit_values.price); mid-talk waits
  k  a servant given silk (sumptuary) keeps it and never wears it
  l  the picker's endpoint (inventory garments=1) lists his carried and worn
     bought pieces, never one in a chest or the household's own clothes; the
     plain satchel lists no garment
  m  a garment given TO the player is never put on him
  n  a receiver who dies is left as she lies by the morning

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe gift_wear_probe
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

import main                                  # noqa: E402
import dialogue_actions as dax               # noqa: E402
from db import clothes_shop                  # noqa: E402
from db import drama_engine                  # noqa: E402
from db import dressing                      # noqa: E402
from db import familiarity                   # noqa: E402
import inventory_api                         # noqa: E402
from db import handshake                     # noqa: E402
from db import outfit_catalogue as OC        # noqa: E402
from db import outfit_store                  # noqa: E402
from db import outfit_values as OV           # noqa: E402
from db import probe_fixtures                # noqa: E402
from db import wardrobe                      # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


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


def owners(iid):
    return [x[0] for x in rows("MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
                               "RETURN c.id ORDER BY c.id", {"i": iid})]


def outfit(cid):
    return outfit_store.load_outfit(conn, cid) or {}


def worn_ids(cid):
    return {i.get("item_id") for i in (outfit(cid).get("worn") or {}).values() if i}


def last_ids(cid):
    return {i.get("item_id") for i in (outfit(cid).get("last") or {}).values() if i}


def settle(a, b, accept, item_id, item_name):
    out = {"verb": "give_item"}
    return handshake._settle_gift(
        conn, out, {"id": a, "name": "Lord"}, {"id": b, "name": "Soul"}, accept, 600,
        locations=LOC, gift={"item_id": item_id, "item_name": item_name}, tag="probe")


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
hid = rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
           "AND coalesce(c.is_placeholder, false) = false AND NOT 'Player' IN c.roles "
           "AND c.id <> $p RETURN c.id ORDER BY c.id LIMIT 1", {"p": pid})[0][0]
check("setup: the world carries the outfit columns",
      outfit_store.outfit_ready(conn) and outfit_store.has_column(conn, "ItemNode", "blob"))
for c in (pid, hid):
    outfit_store.ensure_dressed(conn, c)
    wardrobe.ensure(conn, c)


def set_op(frm, to, v):
    """frm's stored opinion of `to` set to v (the raw edge receive_gift reads)."""
    cur = familiarity.regard(conn, frm, to)["opinion"]
    drama_engine._bump_edge(conn, frm, to, "OPINION_OF", int(v) - int(cur))


# (a-h) hand the gift to a soul COOL to the lord: she keeps it carried, so the
# chain is seen step by step (the warm wearer is (i) below).
set_op(hid, pid, -60)

# A pattern for a bought garment: any piece the lord's wardrobe holds, cloned.
r0 = dressing.reach(conn, pid, locations=LOC, mint=True)
like = next(e["inst"] for e in r0["items"])


def buy(slot_like=None, **over):
    """A garment bought at a counter: clothes_shop.mint_for, the shop's own mint."""
    inst = {k: v for k, v in dict(slot_like or like).items() if k != "item_id"}
    inst.update(over)
    return clothes_shop.mint_for(conn, pid, inst)


# ---- the bought garment, carried, then given ---------------------------------
g1 = buy()
b = blob(g1)
check("setup: bought garment is the lord's, carried by him",
      owners(g1) == [pid] and b["kept"] == "carried" and b["carrier"] == pid)
nm = rows("MATCH (i:ItemNode {id: $i}) RETURN i.name", {"i": g1})[0][0]
check("g0 a bought garment may be offered (giftable_item)",
      dax.giftable_item(conn, pid, g1) == (nm, ""), str(dax.giftable_item(conn, pid, g1)))
res = settle(pid, hid, True, g1, nm)
check("g0 the accepted gift is done", bool(res.get("done")), str(res.get("line")))
check("a she owns it, he does not", owners(g1) == [hid], str(owners(g1)))
b = blob(g1)
check("b the blob is hers to wear: carried, carrier her",
      b["kept"] == "carried" and b["carrier"] == hid, str(b))
check("c it is in none of his outfit (worn, last)",
      g1 not in worn_ids(pid) and g1 not in last_ids(pid))
r = dressing.reach(conn, hid, locations=LOC, mint=True)
e = next((x for x in r["items"] if x["item_id"] == g1), None)
check("d dressing lists it for her, reachable",
      e is not None and e["reach"] in dressing.SELECTABLE,
      str(e and (e["reach"], e["why"])))
slot = (e or {}).get("slot")
d = dressing.dress(conn, hid, {slot: g1}, name="Soul", locations=LOC)
check("e she can be dressed in it", bool(d.get("ok")), str(d))
check("e ...it is on her (outfit) and in her clothing text",
      g1 in worn_ids(hid) and bool(rows(
          "MATCH (c:Character {id: $i}) RETURN c.clothing", {"i": hid})[0][0]))
check("e ...and the blob says worn by her",
      (blob(g1) or {}).get("kept") == "worn" and blob(g1).get("carrier") == hid)

# ---- (f) a garment on his back, given --------------------------------------
g2 = buy()
slot2 = dressing.reach(conn, pid, locations=LOC, mint=True)
slot2 = next(x["slot"] for x in slot2["items"] if x["item_id"] == g2)
dressing.dress(conn, pid, {slot2: g2}, name="Lord", locations=LOC)
check("f setup: he wears it", g2 in worn_ids(pid), str(worn_ids(pid)))
res = settle(pid, hid, True, g2, "garment")
check("f the gift off his back is done", bool(res.get("done")), str(res.get("line")))
check("f ...no longer in his outfit (worn or last)",
      g2 not in worn_ids(pid) and g2 not in last_ids(pid))
check("f ...his clothing text matches his outfit",
      rows("MATCH (c:Character {id: $i}) RETURN c.clothing", {"i": pid})[0][0]
      == outfit_store._wear_record(outfit(pid)["worn"], outfit(pid))[1])
b = blob(g2)
check("f ...hers, carried by her, owned by her only",
      owners(g2) == [hid] and b["kept"] == "carried" and b["carrier"] == hid, str(b))
r = dressing.reach(conn, hid, locations=LOC, mint=True)
e = next((x for x in r["items"] if x["item_id"] == g2), None)
check("f ...and reachable for her", e is not None and e["reach"] in dressing.SELECTABLE)

# ---- (g) a non-garment ------------------------------------------------------
probe_fixtures.create_full(conn, "ItemNode", {"id": "ring_probe_1", "name": "A silver ring",
                                              "value": 30, "bonus": ""})
conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: 'ring_probe_1'}) "
             "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": pid})
check("g a ring is giftable", dax.giftable_item(conn, pid, "ring_probe_1")[0] == "A silver ring")
res = settle(pid, hid, True, "ring_probe_1", "A silver ring")
check("g the ring moved: hers, not his", bool(res.get("done"))
      and owners("ring_probe_1") == [hid], str(owners("ring_probe_1")))

# ---- (h) refused / not giftable ----------------------------------------------
g3 = buy()
res = settle(pid, hid, False, g3, "garment")
check("h a refused gift changes nothing",
      not res.get("done") and owners(g3) == [pid]
      and blob(g3)["carrier"] == pid and blob(g3)["kept"] == "carried")
roll = [iid for iid, _b in dressing._owned_garments(conn, pid)
        if not iid.startswith("gar_buy_")]
if roll:
    check("h the household's own roll is not a gift",
          dax.giftable_item(conn, pid, roll[0])[0] is None)
check("h a gift he does not own is refused",
      dax.giftable_item(conn, pid, g1)[0] is None)
check("h a cool receiver's gift (g2, off his back) waits carried, marked pending",
      (blob(g2) or {}).get(dressing.GIFT_PENDING) is True, str(blob(g2)))


# ---- the souls for (i)-(n) ---------------------------------------------------
def clothing(cid):
    return rows("MATCH (c:Character {id: $i}) RETURN coalesce(c.clothing, '')", {"i": cid})[0][0]


def worn_piece(cid, exclude_slots=()):
    """(slot, inst) of a piece she has on now, in a slot not excluded."""
    r = dressing.reach(conn, cid, locations=LOC, mint=True)
    for e in r["items"]:
        if e["reach"] == dressing.WORN and e["slot"] not in exclude_slots \
                and e["slot"] in OC.SLOTS:
            return e["slot"], dict(e["inst"])
    return None, None


def fits(cid):
    """A living NPC wearing at least two pieces her own roll gave her."""
    outfit_store.ensure_dressed(conn, cid)
    wardrobe.ensure(conn, cid)
    w = outfit(cid).get("worn") or {}
    return len([i for i in w.values() if i]) >= 2


def station(cid):
    soul = outfit_store.soul_of(conn, cid)
    return OV.stations_of(soul) if soul else (None, set())


cands = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
    "AND coalesce(c.is_placeholder, false) = false AND NOT 'Player' IN c.roles "
    "AND c.id <> $p AND c.id <> $h RETURN c.id ORDER BY c.id LIMIT 400",
    {"p": pid, "h": hid})]
W = C = S = D = None
for c in cands:
    if None not in (W, C, S, D):
        break
    prim, allowed = station(c)
    if S is None and prim in ("commoner", "servant") and allowed <= {"commoner", "servant"}:
        if fits(c):
            S = c
        continue
    if W is None:
        if fits(c):
            W = c
        continue
    if C is None:
        if fits(c):
            C = c
        continue
    if D is None and fits(c):
        D = c
check("setup: a warm, a cool, a low-born and a doomed receiver found",
      None not in (W, C, S, D), str((W, C, S, D)))


def gift_like(cid, inst, **over):
    """A garment the lord buys in her own size and kind (a clone of a piece of
    hers), so only what is tested - regard, the law - stands between."""
    i = dict(inst)
    i.update(over)
    return buy(slot_like=i)


# ---- (i) WARM: she wears it at once, and a redress keeps it --------------------
if W:
    set_op(W, pid, 60)
    s_w, inst_w = worn_piece(W)
    gw = gift_like(W, inst_w)
    before = clothing(W)
    res = settle(pid, W, True, gw, "garment")
    check("i warm: the gift is taken", bool(res.get("done")), str(res.get("line")))
    check("i warm: she has it on at once, in its place",
          (outfit(W).get("worn") or {}).get(s_w, {}).get("item_id") == gw, str(worn_ids(W)))
    check("i ...her clothing text follows the one writer",
          clothing(W) == outfit_store._wear_record(outfit(W)["worn"], outfit(W))[1])
    check("i ...the blob says worn by her, the pending mark spent",
          (blob(gw) or {}).get("kept") == "worn" and blob(gw).get("carrier") == W
          and dressing.GIFT_PENDING not in blob(gw), str(blob(gw)))
    old_piece = inst_w.get("item_id")
    check("i ...what it replaced is still hers, off her back",
          old_piece not in worn_ids(W) and owners(old_piece) == [W])
    dressing.undress(conn, W, locations=LOC)
    check("i undressed: the gift is in her kept set", gw in last_ids(W), str(last_ids(W)))
    ok = dressing.redress_if_bare(conn, W, check_asleep=False, locations=LOC)
    check("i ...and Dress again puts the GIFT back on, not the old piece",
          ok and gw in worn_ids(W) and old_piece not in worn_ids(W), str(worn_ids(W)))

    # (i2) bare when it is given (after an intimate scene): it joins her set.
    s2, inst2 = worn_piece(W, exclude_slots=(s_w,))
    gw2 = gift_like(W, inst2)
    dressing.undress(conn, W, locations=LOC)
    settle(pid, W, True, gw2, "garment")
    check("i2 given while she stands bare: not worn alone, but in her kept set",
          not worn_ids(W) and gw2 in last_ids(W), str((worn_ids(W), last_ids(W))))
    ok = dressing.redress_if_bare(conn, W, check_asleep=False, locations=LOC)
    check("i2 ...she dresses in her set WITH the gift",
          ok and gw2 in worn_ids(W) and gw in worn_ids(W), str(worn_ids(W)))

    # (i3) a second gift for the same place: the newer goes on, the first kept.
    gw3 = gift_like(W, inst_w)
    settle(pid, W, True, gw3, "garment")
    check("i3 a second gift for the same place replaces the first; the first is hers still",
          gw3 in worn_ids(W) and gw not in worn_ids(W) and owners(gw) == [W],
          str(worn_ids(W)))
    check("i3 giving the same piece twice is refused (it is hers now)",
          dax.giftable_item(conn, pid, gw3)[0] is None)

# ---- (j) COOL: kept carried; the morning weighs it -----------------------------
if C:
    set_op(C, pid, -60)
    s_c, inst_c = worn_piece(C)
    gc = gift_like(C, inst_c)
    settle(pid, C, True, gc, "garment")
    check("j cool: she keeps it carried, not worn",
          gc not in worn_ids(C) and (blob(gc) or {}).get("kept") == "carried"
          and blob(gc).get("carrier") == C and blob(gc).get(dressing.GIFT_PENDING) is True,
          str(blob(gc)))
    main.active_parley_members.clear()
    dressing.morning_pass(conn, locations=LOC)
    check("j the morning: no better than what she wears, it stays carried",
          gc not in worn_ids(C) and blob(gc).get(dressing.GIFT_PENDING) is True)
    dressing.dress(conn, C, {s_c: None}, name="Soul", locations=LOC)
    check("j setup: her place is bare now", s_c not in (outfit(C).get("worn") or {}))
    dressing.morning_pass(conn, skip=[C], locations=LOC)
    check("j a soul mid-talk waits", gc not in worn_ids(C))
    dressing.morning_pass(conn, locations=LOC)
    check("j the next morning she puts the gift on in the empty place",
          (outfit(C).get("worn") or {}).get(s_c, {}).get("item_id") == gc
          and dressing.GIFT_PENDING not in (blob(gc) or {}), str(worn_ids(C)))
    # better than what she wears: a dearer clone over her own piece
    # Better than what she wears: she is put in a plain-cloth copy of one of
    # her pieces (her own, minted to her), then given the piece as it was.
    s_c2, inst_c2 = worn_piece(C, exclude_slots=(s_c,))
    low_fab = min(OC.FABRICS, key=lambda f: (OC.FABRICS[f]["tier"], f))
    low_dye = min(OC.DYES, key=lambda d: (OC.DYES[d]["tier"], d))
    plain = {k: v for k, v in (inst_c2 or {}).items()
             if k not in ("item_id", "trim", "pattern", "dye2")}
    plain.update(fabric=low_fab, dye=low_dye)
    check("j2 setup: her own piece is dearer than its plain copy",
          bool(s_c2) and OV.price(inst_c2) > OV.price(plain),
          str((s_c2, inst_c2 and OV.price(inst_c2), OV.price(plain))))
    if s_c2 and OV.price(inst_c2) > OV.price(plain):
        mine = clothes_shop.mint_for(conn, C, plain)
        dressing.dress(conn, C, {s_c2: mine}, name="Soul", locations=LOC)
        check("j2 setup: she wears the plain copy", mine in worn_ids(C))
        gd = gift_like(C, inst_c2)
        settle(pid, C, True, gd, "garment")
        check("j2 cool: the dearer gift is kept carried at first", gd not in worn_ids(C))
        dressing.morning_pass(conn, locations=LOC)
        check("j2 the morning: a gift dearer than what she wears goes on over it",
              gd in worn_ids(C) and mine not in worn_ids(C), str(worn_ids(C)))

# ---- (k) SUMPTUARY: kept, never worn --------------------------------------------
if S:
    set_op(S, pid, 60)
    s_s, inst_s = worn_piece(S)
    silk = dict(inst_s, fabric="silk")
    check("k setup: silk is above her station", dressing.gift_bar(conn, S, silk) == "sumptuary",
          str(station(S)))
    gs = gift_like(S, silk)
    res = settle(pid, S, True, gs, "garment")
    check("k a servant warm to him takes the silk, and keeps it",
          bool(res.get("done")) and owners(gs) == [S] and blob(gs).get("carrier") == S)
    check("k ...but does not wear it", gs not in worn_ids(S), str(worn_ids(S)))
    dressing.dress(conn, S, {s_s: None}, name="Soul", locations=LOC)
    dressing.morning_pass(conn, locations=LOC)
    check("k ...not even into an empty place the next morning",
          gs not in worn_ids(S) and (blob(gs) or {}).get("kept") == "carried")

# ---- (l) THE PICKER's endpoint -----------------------------------------------
gp = buy()
gwn = buy()
s_p = next(x["slot"] for x in dressing.reach(conn, pid, locations=LOC, mint=True)["items"]
           if x["item_id"] == gwn)
dressing.dress(conn, pid, {s_p: gwn}, name="Lord", locations=LOC)
gch = buy()
bb = blob(gch)
bb["kept"], bb["carrier"] = "room_far_chest_probe", None
conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": gch, "b": json.dumps(bb)})
inv = inventory_api.get_inventory(pid, garments=1)
gar = {it["id"]: it for it in inv["items"] if it.get("garment")}
check("l the picker lists his carried and his worn bought pieces",
      gp in gar and gwn in gar and gar[gwn]["worn"] and not gar[gp]["worn"], str(list(gar)))
check("l ...each with a short name and its whole phrase",
      all(it["name"] and it["phrase"] and len(it["name"]) <= len(it["phrase"])
          for it in gar.values()))
check("l ...never one in a chest at home", gch not in gar)
check("l ...never the household's own clothes (roll, plain set, harness)",
      all(i.startswith("gar_buy_") for i in gar), str([i for i in gar if not i.startswith("gar_buy_")]))
own = [iid for iid, _b in dressing._owned_garments(conn, pid) if not iid.startswith("gar_buy_")]
check("l setup: he does own household clothes", bool(own))
check("l without garments=1 the satchel lists no garment at all",
      not any(it.get("garment") or str(it["id"]).startswith("gar_")
              for it in inventory_api.get_inventory(pid)["items"]))
check("l a piece in a chest is not his to hand over",
      dax.giftable_item(conn, pid, gch)[0] is None)

# ---- (m) a garment given TO the player is never put on him ---------------------
res = dax._give_item(conn, hid, pid, g1)
check("m she hands a garment to the lord: his, carried, no pending mark, not worn",
      res.get("ok") and owners(g1) == [pid] and blob(g1).get("carrier") == pid
      and dressing.GIFT_PENDING not in blob(g1) and g1 not in worn_ids(pid), str(blob(g1)))

# ---- (n) a receiver who dies before she wears it ------------------------------
if D:
    set_op(D, pid, -60)
    s_d, inst_d = worn_piece(D)
    gdd = gift_like(D, inst_d)
    settle(pid, D, True, gdd, "garment")
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": D})
    check("n the dead are not on the morning's list",
          all(c != D for c, _i in dressing.pending_gifts(conn)))
    w0 = dict(outfit(D).get("worn") or {})
    dressing.morning_pass(conn, locations=LOC)
    check("n ...and the morning leaves the dead as they lie",
          outfit(D).get("worn") == w0 and gdd not in worn_ids(D))

# ---- (o-s) the review of 2026-11-12 ----------------------------------------------------------
from db import arms                          # noqa: E402
import move_engine                           # noqa: E402


def jewel(good, iid, **over):
    """A Jeweler's good as the counter mints it: an `item_<hex>` garment that keeps its good_key."""
    inst = arms.make_jewellery_instance(good, iid)
    inst.update(over)
    wardrobe._create(conn, pid, inst, outfit_store.CARRIED, pid)
    bb = blob(iid)
    bb["good_key"] = good
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b", {"i": iid, "b": json.dumps(bb)})
    return iid


# (o) the picker lists a counter-bought silver ring and keeps a bespoke ring's stone
stone = next(iter(sorted(OC.STONES)))
jr1 = jewel("silver_ring", "item_probe_jr1")
jr2 = jewel("silver_ring", "item_probe_jr2", trim=stone)
inv = inventory_api.get_inventory(pid, garments=1)
gar = {it["id"]: it for it in inv["items"] if it.get("garment")}
check("o a counter-bought silver ring (item_<hex>, a garment with a good_key) is in the Give picker",
      jr1 in gar and jr2 in gar, str(list(gar)))
check("o ...and a bespoke ring's stone stays in its picker line",
      OC.STONES[stone]["word"].split(" ", 1)[-1] in gar.get(jr2, {}).get("name", "").lower()
      or OC.STONES[stone]["word"] in gar.get(jr2, {}).get("name", ""), str(gar.get(jr2)))
check("o ...while a household garment that merely lacks the prefix stays out",
      all(i.startswith("gar_buy_") or (blob(i) or {}).get("good_key") in arms.JEWELLERY_GOODS
          for i in gar), str([i for i in gar if not i.startswith("gar_buy_")]))

# (p) a warm second ring fills the second hand; the morning's second look does too
if W:
    set_op(W, pid, 60)
    lowest = min(OC.CATALOGUE["plain_ring"]["fabrics"], key=lambda f: (OC.FABRICS.get(f, {}).get("tier", 0)
                                                                          if f in OC.FABRICS else 0, f))
    base_ring = {"g": "plain_ring", "slot": "ring", "fabric": lowest, "pattern": "plain"}
    probe_ok = dressing.gift_bar(conn, W, base_ring) is None
    check("p setup: a plain ring in the plainest metal is hers to wear", probe_ok,
          str(dressing.gift_bar(conn, W, base_ring)))
    if probe_ok:
        # clear her hands first
        cur = dict(outfit(W).get("worn") or {})
        r1 = clothes_shop.mint_for(conn, W, dict(base_ring))
        r2 = clothes_shop.mint_for(conn, W, dict(base_ring))
        g_r1 = clothes_shop.mint_for(conn, pid, dict(base_ring))
        settle(pid, W, True, g_r1, "a ring")
        check("p the first ring goes on the first hand",
              (outfit(W).get("worn") or {}).get("ring", {}).get("item_id") == g_r1, str(worn_ids(W)))
        g_r2 = clothes_shop.mint_for(conn, pid, dict(base_ring, fabric=lowest))
        settle(pid, W, True, g_r2, "a ring")
        wn = outfit(W).get("worn") or {}
        check("p a warm SECOND ring fills ring_2 and does not strip the first",
              wn.get("ring", {}).get("item_id") == g_r1 and wn.get("ring_2", {}).get("item_id") == g_r2,
              str({k: (v or {}).get("item_id") for k, v in wn.items() if k.startswith("ring")}))
        # the morning's second look: a COOL receiver with one ring on takes an equal one into the free hand
        if C:
            set_op(C, pid, -60)
            dressing.dress(conn, C, {"ring": None, "ring_2": None}, name="Soul", locations=LOC)
            c_r1 = clothes_shop.mint_for(conn, C, dict(base_ring))
            dressing.dress(conn, C, {"ring": c_r1}, name="Soul", locations=LOC)
            gc2 = clothes_shop.mint_for(conn, pid, dict(base_ring))
            if dressing.gift_bar(conn, C, base_ring) is None:
                settle(pid, C, True, gc2, "a ring")
                dressing.morning_pass(conn, locations=LOC)
                wc = outfit(C).get("worn") or {}
                check("p the morning puts an EQUAL ring on the free hand (not 'worse', not stuck pending)",
                      wc.get("ring_2", {}).get("item_id") == gc2 and wc.get("ring", {}).get("item_id") == c_r1
                      and dressing.GIFT_PENDING not in (blob(gc2) or {}), str(wc.keys()))

# (q) a circlet and a helm do not sit together (the clash is weighed like plan_dress weighs it)
if W:
    circ_key = next((k for k in sorted(OC.CATALOGUE) if OC.CATALOGUE[k]["slot"] == "circlet"), None)
    head_key = next((k for k in sorted(OC.CATALOGUE) if OC.CATALOGUE[k]["slot"] == "head"
                     and OC.CATALOGUE[k]["sex"] == "any" and OC.CATALOGUE[k]["faiths"] is None), None)
    if circ_key and head_key:
        def plain_inst(key):
            g = OC.CATALOGUE[key]
            return {"g": key, "slot": g["slot"], "fabric": sorted(g["fabrics"])[0], "pattern": "plain"}
        circ, head = plain_inst(circ_key), plain_inst(head_key)
        if dressing.gift_bar(conn, W, circ) is None and dressing.gift_bar(conn, W, head) is None:
            set_op(W, pid, 60)
            hid_w = clothes_shop.mint_for(conn, W, dict(head))
            dressing.dress(conn, W, {"circlet": None, "head": hid_w}, name="Soul", locations=LOC)
            was = OC.CIRCLET_CLASH
            OC.CIRCLET_CLASH = frozenset(set(was) | {head_key})
            try:
                gcirc = clothes_shop.mint_for(conn, pid, dict(circ))
                settle(pid, W, True, gcirc, "a circlet")
                wn = outfit(W).get("worn") or {}
                bad_set = wn.get("circlet") and (wn.get("head") or {}).get("g") in OC.CIRCLET_CLASH
            finally:
                OC.CIRCLET_CLASH = was
            check("q a gifted circlet never sits over a head piece it clashes with",
                  not bad_set and (outfit(W).get("worn") or {}).get("circlet", {}).get("item_id") == gcirc,
                  str({k: (v or {}).get("g") for k, v in (outfit(W).get("worn") or {}).items()}))

# (q2) FX4 B4: the same clash for a soul BARE / abed (worn == {}, her outfit in `last`)
if W:
    circ_key2 = next((k for k in sorted(OC.CATALOGUE) if OC.CATALOGUE[k]["slot"] == "circlet"), None)
    head_key2 = next((k for k in sorted(OC.CATALOGUE) if OC.CATALOGUE[k]["slot"] == "head"
                      and OC.CATALOGUE[k]["sex"] == "any" and OC.CATALOGUE[k]["faiths"] is None), None)
    if circ_key2 and head_key2:
        def plain_inst2(key):
            g = OC.CATALOGUE[key]
            return {"g": key, "slot": g["slot"], "fabric": sorted(g["fabrics"])[0], "pattern": "plain"}
        circ2, head2 = plain_inst2(circ_key2), plain_inst2(head_key2)
        if dressing.gift_bar(conn, W, circ2) is None and dressing.gift_bar(conn, W, head2) is None:
            set_op(W, pid, 60)
            hid2 = clothes_shop.mint_for(conn, W, dict(head2))
            dressing.dress(conn, W, {"circlet": None, "head": hid2}, name="Soul", locations=LOC)
            rr = dressing.reach(conn, W, locations=LOC, mint=True)
            rec2 = rr["record"]
            held2 = {s: dict(i) for s, i in (rec2.get("worn") or {}).items() if i}
            was2 = OC.CIRCLET_CLASH
            OC.CIRCLET_CLASH = frozenset(set(was2) | {head_key2})
            try:
                dressing._write(conn, W, rec2, {}, dressing._off_kept(conn, W, rr["room"]), last=held2)
                gcirc2 = clothes_shop.mint_for(conn, pid, dict(circ2))
                settle(pid, W, True, gcirc2, "a circlet")
                lst = outfit(W).get("last") or {}
                wnb = outfit(W).get("worn") or {}
                both = [(d or {}) for d in list(lst.values()) + list(wnb.values())]
                has_head = any((d.get("g") == head_key2) for d in both)
                has_circ = any(d.get("item_id") == gcirc2 for d in both)
            finally:
                OC.CIRCLET_CLASH = was2
            check("q2 a circlet gifted to a BARE soul displaces the clashing helm in her `last` too",
                  has_circ and not has_head, f"head={has_head} circ={has_circ}")

# (r) a faith's own piece is worn by that faith's folk only
if W:
    soulW = outfit_store.soul_of(conn, W)
    wf = OV.faith_key(soulW.get("religion_id"))
    other_faith = next((k for k in sorted(OC.CATALOGUE)
                        if OC.CATALOGUE[k]["slot"] in OC.ACCESSORY_SLOTS
                        and OC.CATALOGUE[k]["faiths"] is not None
                        and wf not in OC.CATALOGUE[k]["faiths"]), None)
    if other_faith:
        g = OC.CATALOGUE[other_faith]
        fi = {"g": other_faith, "slot": g["slot"], "fabric": sorted(g["fabrics"])[0], "pattern": "plain"}
        why = dressing.gift_bar(conn, W, fi)
        check("r a piece of ANOTHER faith is barred for her (kept, not worn)",
              why in ("faith", "sumptuary"), str(why))
        if why == "sumptuary":
            # the plainest cloth the law allows: ask the bar with every sumptuary reason lifted
            _orig_ref = clothes_shop.refusal
            clothes_shop.refusal = lambda *a, **k: None
            try:
                why2 = dressing.gift_bar(conn, W, fi)
            finally:
                clothes_shop.refusal = _orig_ref
            check("r ...and past the sumptuary law it is the FAITH that bars it", why2 == "faith", str(why2))

# (s) the gift is received from where she STANDS: the live map reaches receive_gift
_seen_loc = []
_orig_rg = dressing.receive_gift
dressing.receive_gift = lambda c, cid, giver, iid, locations=None: _seen_loc.append(locations) or "skip"
try:
    gg = buy()
    dax._give_item(conn, pid, hid, gg)
finally:
    dressing.receive_gift = _orig_rg
check("s the handover passes the LIVE locations to receive_gift (a companion in an inn is not "
      "undressed into her castle chest)",
      len(_seen_loc) == 1 and _seen_loc[0] is not None and _seen_loc[0] is move_engine._get_locations(),
      str(_seen_loc))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
