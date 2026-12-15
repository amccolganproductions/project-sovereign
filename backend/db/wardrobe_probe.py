"""
Wardrobe probe — clothes-values phase 2, DRESSING (docs/clothes_values_plan.md,
"The wardrobe UI" surfaces A and C).

What this pins:

  W1  REACH (db/dressing.reach): every garment the player owns is tagged
      worn / carried / here (the chest of the room he stands in) / packed
      (carried by his own page standing in the same room) / away (the page
      gone, or the chest while he stands elsewhere).
  W2  the endpoints: GET /api/wardrobe lists the places, the cards and the
      sentence; POST /api/wardrobe/dress refuses an AWAY item and a FOREIGN
      one (409) and puts on a carried one; /preview writes nothing.
  W3  undress: everything off, the worn items kept "carried" by him,
      outfit.last = the set taken off, clothing = the nothing-at-all
      sentence; redress puts it all back and spends `last`.
  W4  the soft notes: a gown on a man, armour with nothing under it,
      nothing but underclothes — notes, never a block.
  W5  the player's chips in a parley (main._execute_player_tokens): undress
      rides BESIDE a posture (kneel), a done deed line on the wire and in the
      record; redress back; a dress chip naming an away item is impossible.
  W6  the NPC's `dress` / `undress` acts: the grammar offers them (garment
      aliases g<n> per place, change_clothing gone), execute_structured maps
      the aliases back to item ids, and parley_turn.resolve_turn enacts them
      through wear() with a done deed.

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe wardrobe_probe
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
import parley_session  # noqa: E402
import parley_turn     # noqa: E402
import player_api      # noqa: E402
import dialogue_actions as dax  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from db import deed_menu, pose_book  # noqa: E402
from db import drama_engine as de    # noqa: E402
from db import dressing              # noqa: E402
from db import outfit_catalogue as OC  # noqa: E402
from db import outfit_store          # noqa: E402
from db import outfit_values as OV   # noqa: E402
from db import wardrobe              # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn


def blob(iid):
    r = rows("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": iid})
    return json.loads(r[0][0]) if r and r[0][0] else None


def set_blob(iid, kept, carrier):
    b = blob(iid)
    b["kept"], b["carrier"] = kept, carrier
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                 {"i": iid, "b": json.dumps(b)})


def clothing(cid):
    return rows("MATCH (c:Character {id: $id}) RETURN c.clothing", {"id": cid})[0][0]


def tags(cid, room=None):
    r = dressing.reach(conn, cid, room_id=room,
                       locations=main.character_locations, mint=True)
    return {e["item_id"]: e["reach"] for e in r["items"]}, r


# ---------------------------------------------------------------------------
# The stage: the player in his own chamber (his wardrobe home), his page.
# ---------------------------------------------------------------------------
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
check("setup: the world carries the outfit columns",
      outfit_store.outfit_ready(conn)
      and outfit_store.has_column(conn, "ItemNode", "blob"))
outfit_store.ensure_dressed(conn, pid)
HOME = outfit_store.wardrobe_home(conn, pid)
check("setup: the player has a chest room", bool(HOME) and HOME != "carried",
      str(HOME))
move_engine._write_both(pid, HOME)
mint = wardrobe.ensure(conn, pid)
check("setup: the player's wardrobe mints", mint.get("ok"), str(mint))

# A room that is NOT his chamber (for "away").
OTHER = next((r[0] for r in rows(
    "MATCH (r:LocationNode) WHERE r.type = 'Room' AND r.id <> $h "
    "RETURN r.id ORDER BY r.id LIMIT 1", {"h": HOME})), None)

# His page: the bound one, or a soul bound for the probe.
from db.household_generator import page_of  # noqa: E402
PAGE = page_of(conn, pid)
if not PAGE:
    PAGE = rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                "AND NOT 'Player' IN c.roles AND coalesce(c.is_placeholder, false) = false "
                "RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
    conn.execute("MATCH (c:Character {id: $id}) SET c.serves_cid = $p",
                 {"id": PAGE, "p": pid})
page_name = rows("MATCH (c:Character {id: $id}) RETURN c.name", {"id": PAGE})[0][0]

# ---------------------------------------------------------------------------
# W1 reach
# ---------------------------------------------------------------------------
t, r = tags(pid, HOME)
worn_ids = set(r["worn"].values())
# A new world's lord also carries a PLAIN riding set kept CARRIED on his person,
# never in the chest, on purpose (wardrobe.seed_plain_set, dac3e600 "going
# plainly"): it is not "the rest of the wardrobe in the chest", so it is left
# out of the spares and pinned apart (W1b2).
_plain = wardrobe.plain_prefix(pid)
spares = sorted(i for i, tg in t.items()
                if i not in worn_ids and not i.startswith(_plain))
_plain_ids = [i for i in t if i.startswith(_plain)]
check("W1a the worn set is tagged worn",
      worn_ids and all(t.get(i) == "worn" for i in worn_ids))
check("W1b the rest of the wardrobe is in the chest (here) while he stands "
      "in his chamber", len(spares) >= 3 and all(t[i] == "here" for i in spares),
      str({i: t[i] for i in spares if t[i] != "here"}))
check("W1b2 a plain riding set, where the world seeded one, is carried on his "
      "person (reachable anywhere), not left in the chest",
      all(t[i] == "carried" for i in _plain_ids), str({i: t[i] for i in _plain_ids}))
CARRY, PACK, CHEST = spares[0], spares[1], spares[2]
set_blob(CARRY, "carried", pid)
set_blob(PACK, "carried", PAGE)
move_engine._write_both(PAGE, HOME)
t, r = tags(pid, HOME)
check("W1c a garment kept carried by him is carried", t.get(CARRY) == "carried")
check("W1d a garment his page carries, the page beside him, is packed "
      "(selectable)", t.get(PACK) == "packed"
      and PACK in dressing.selectable(r))
if OTHER:
    move_engine._write_both(PAGE, OTHER)
t, r = tags(pid, HOME)
check("W1e the page gone: the packed garment is away, not selectable",
      t.get(PACK) == "away" and PACK not in dressing.selectable(r))
v = dressing.view(conn, pid, room_id=HOME)
pk = next((c for c in v["items"] if c["item_id"] == PACK), {})
check("W1f ...and its tag names the page", page_name in (pk.get("reach_label") or ""),
      str(pk.get("reach_label")))
if OTHER:
    t2, _r2 = tags(pid, OTHER)
    check("W1g standing elsewhere, the chest is away; carried still carried",
          t2.get(CHEST) == "away" and t2.get(CARRY) == "carried")
move_engine._write_both(PAGE, HOME)

# ---------------------------------------------------------------------------
# W2 the endpoints
# ---------------------------------------------------------------------------
move_engine._write_both(pid, HOME)
g = player_api.get_wardrobe()
check("W2a GET /api/wardrobe: places, cards, sentence",
      g.get("ok") and len(g.get("places") or []) == len(dressing.PLACES)
      and any(c["item_id"] == CARRY for c in g["items"])
      and g.get("sentence") == OV.describe_outfit(
          outfit_store.load_outfit(conn, pid)["worn"]))
card = next(c for c in g["items"] if c["item_id"] == CARRY)
check("W2b a card carries name, gloss, shape, hex, fabric, cut and the tag",
      all(k in card for k in ("name", "gloss", "shape", "hex", "fabric", "trim",
                              "cut", "reach", "reach_label", "selectable"))
      and card["hex"].startswith("#"))
if OTHER:
    move_engine._write_both(PAGE, OTHER)
    away_slot = blob(PACK)["values"]["slot"]
    try:
        player_api.post_wardrobe_dress(player_api.WardrobeWornBody(
            worn={away_slot: PACK}))
        refused = False
    except HTTPException as e:
        refused = e.status_code == 409 and (e.detail or {}).get("reason") == "away"
    check("W2c dress refuses an AWAY item (409 away)", refused)
    move_engine._write_both(PAGE, HOME)
    # W2c2 (2026-11-15, bug 20261115-000348): dressing is a PRESENCE act. The
    # client walks the lord to the chest before the wardrobe opens; the server
    # holds the same line by room: out of the chest's room, a chest garment
    # named over HTTP is refused and nothing is worn.
    move_engine._write_both(pid, OTHER)
    worn_before = outfit_store.load_outfit(conn, pid)["worn"]
    chest_slot = blob(CHEST)["values"]["slot"]
    try:
        player_api.post_wardrobe_dress(player_api.WardrobeWornBody(
            worn={chest_slot: CHEST}))
        refused_c = False
    except HTTPException as e:
        refused_c = e.status_code == 409 and (e.detail or {}).get("reason") == "away"
    check("W2c2 out of the chest's room, dress refuses a chest garment (409 away), "
          "nothing worn", refused_c
          and outfit_store.load_outfit(conn, pid)["worn"] == worn_before)
    move_engine._write_both(pid, HOME)
# A foreign garment: another soul's.
other = rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
             "AND NOT 'Player' IN c.roles AND c.id <> $p "
             "AND coalesce(c.is_placeholder, false) = false "
             "RETURN c.id ORDER BY c.id LIMIT 1", {"p": PAGE})[0][0]
outfit_store.ensure_dressed(conn, other)
wardrobe.ensure(conn, other)
foreign = next(iter(wardrobe.worn_item_ids(conn, other)), None)
fslot = blob(foreign)["values"]["slot"] if foreign else "body"
try:
    player_api.post_wardrobe_dress(player_api.WardrobeWornBody(worn={fslot: foreign}))
    refused_f = False
except HTTPException as e:
    refused_f = e.status_code == 409 and (e.detail or {}).get("reason") == "foreign"
check("W2d dress refuses a FOREIGN item (409 foreign)", refused_f)
before = outfit_store.load_outfit(conn, pid)["worn"]
cslot = blob(CARRY)["values"]["slot"]
pv = player_api.post_wardrobe_preview(player_api.WardrobeWornBody(worn={cslot: CARRY}))
check("W2e preview answers a sentence and writes nothing",
      pv.get("ok") and pv.get("sentence")
      and outfit_store.load_outfit(conn, pid)["worn"] == before)
d = player_api.post_wardrobe_dress(player_api.WardrobeWornBody(worn={cslot: CARRY}))
now = outfit_store.load_outfit(conn, pid)
check("W2f dress puts the carried garment on through wear()",
      now["worn"].get(cslot, {}).get("item_id") == CARRY
      and clothing(pid) == OV.describe_outfit(now["worn"])
      and blob(CARRY)["kept"] == "worn" and d.get("narration"))
prev_id = (before.get(cslot) or {}).get("item_id")
if prev_id:
    check("W2g what came off in his chamber went back to the chest",
          blob(prev_id)["kept"] == HOME)

# ---------------------------------------------------------------------------
# W3 undress / redress
# ---------------------------------------------------------------------------
worn_before = {s: i["item_id"] for s, i in outfit_store.load_outfit(conn, pid)["worn"].items()}
u = player_api.post_wardrobe_undress()
rec = outfit_store.load_outfit(conn, pid)
check("W3a undress: nothing worn, the nothing-at-all sentence",
      rec["worn"] == {} and clothing(pid) == OV.describe_outfit({})
      and u.get("sentence") == OV.describe_outfit({}))
check("W3b ...last = the set taken off",
      {s: i["item_id"] for s, i in (rec.get("last") or {}).items()} == worn_before)
check("W3c ...and every piece is placed on the chamber floor (room_items)",
      all(blob(i)["kept"] == HOME and blob(i)["carrier"] is None
          and isinstance(blob(i).get("placed"), dict) and blob(i)["placed"].get("room") == HOME
          for i in worn_before.values()))
check("W3d the view says Dress again is open", u.get("has_last") is True)
rd = player_api.post_wardrobe_redress()
rec = outfit_store.load_outfit(conn, pid)
check("W3e redress puts it all back, clears floor placement, and spends last",
      {s: i["item_id"] for s, i in rec["worn"].items()} == worn_before
      and all("placed" not in blob(i) for i in worn_before.values())
      and not rec.get("last") and rd.get("has_last") is False)
try:
    player_api.post_wardrobe_redress()
    refused_r = False
except HTTPException as e:
    refused_r = (e.detail or {}).get("reason") == "no_last"
check("W3f a second redress has nothing to put back", refused_r)

# ---------------------------------------------------------------------------
# W4 soft notes
# ---------------------------------------------------------------------------
def inst_of(gid):
    g = OC.CATALOGUE[gid]
    return {"g": gid, "slot": g["slot"], "fabric": g["fabrics"][0]}


f_body = next(k for k, g in OC.CATALOGUE.items() if g["slot"] == "body" and g["sex"] == "f")
armour = next(k for k, g in OC.CATALOGUE.items() if g["slot"] == "armour")
shirt = next(k for k, g in OC.CATALOGUE.items() if g["slot"] == "shirt" and g["sex"] == "m")
kinds = lambda notes: {n["kind"] for n in notes}  # noqa: E731
check("W4a a woman's gown on a man is noted",
      "sex" in kinds(dressing.soft_notes({"body": inst_of(f_body)}, "Male")))
check("W4b ...and not on a woman",
      "sex" not in kinds(dressing.soft_notes({"body": inst_of(f_body)}, "Female")))
check("W4c armour with nothing under it is noted",
      "armour" in kinds(dressing.soft_notes({"armour": inst_of(armour)}, "Male")))
check("W4d nothing but underclothes is noted",
      "underwear" in kinds(dressing.soft_notes({"shirt": inst_of(shirt)}, "Male")))
check("W4e an ordinary set draws no note",
      not dressing.soft_notes(outfit_store.load_outfit(conn, pid)["worn"],
                              rows("MATCH (c:Character {id: $id}) RETURN c.gender",
                                   {"id": pid})[0][0]))
pv2 = dressing.preview(conn, pid, {s: None for s in OC.SLOTS if s != "shirt"},
                       room_id=HOME)
check("W4f the preview carries the notes and still answers (never a block)",
      pv2.get("ok") and pv2.get("sentence"))

# ---------------------------------------------------------------------------
# W5 the player's chips in a parley
# ---------------------------------------------------------------------------
player_row, npcs = main.fetch_characters(conn)
pose_book.release(conn, pid)
worn_before = {s: i["item_id"] for s, i in outfit_store.load_outfit(conn, pid)["worn"].items()}
p_out = {"deeds": [], "pose_engaged": None, "pose_broken": None}
beats, _e, act, _r, _pc, verdicts, _l = main._execute_player_tokens(
    conn, player_row, npcs, [{"verb": "kneel"}, {"verb": "undress"}],
    de.now_abs(conn), out=p_out)
check("W5a undress beside a posture: the kneel is still the staged act",
      bool(act) and act.get("act") == "kneel" and act.get("ok"), str(act))
check("W5b ...and he is undressed",
      outfit_store.load_outfit(conn, pid)["worn"] == {})
line = dressing.deed_line("undress", pname)
check("W5c the deed line rides the record and the wire (done)",
      line in beats and any(d["text"] == line.strip("*") and d["style"] == "done"
                             for d in p_out["deeds"])
      and any(v["verb"] == "undress" and v["outcome"] == "done" for v in verdicts))
p_out = {"deeds": [], "pose_engaged": None, "pose_broken": None}
main._execute_player_tokens(conn, player_row, npcs, [{"verb": "redress"}],
                            de.now_abs(conn), out=p_out)
check("W5d a redress chip puts it back",
      {s: i["item_id"] for s, i in outfit_store.load_outfit(conn, pid)["worn"].items()}
      == worn_before and p_out["deeds"])
if OTHER:
    move_engine._write_both(PAGE, OTHER)
    p_out = {"deeds": [], "pose_engaged": None, "pose_broken": None}
    _b, _e, _a, _r, _pc, v5, _l = main._execute_player_tokens(
        conn, player_row, npcs,
        [{"verb": "dress", "worn": {blob(PACK)["values"]["slot"]: PACK}}],
        de.now_abs(conn), out=p_out)
    check("W5e a dress chip naming an away item is impossible, nothing worn",
          any(v["verb"] == "dress" and v["outcome"] == "impossible" for v in v5)
          and {s: i["item_id"] for s, i in outfit_store.load_outfit(conn, pid)["worn"].items()}
          == worn_before)
    move_engine._write_both(PAGE, HOME)
pose_book.release(conn, pid)

# ---------------------------------------------------------------------------
# W6 the NPC's dress / undress acts
# ---------------------------------------------------------------------------
from db.ages import is_infant  # noqa: E402
_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
cands = rows("MATCH (c:Character)-[:SLEEPS_AT]->(r:LocationNode) "
             "WHERE coalesce(c.is_dead, false) = false "
             "AND coalesce(c.is_placeholder, false) = false "
             "AND NOT 'Player' IN c.roles AND coalesce(c.serves_cid, '') = '' "
             "RETURN c.id, c.name, c.dob, r.id "
             "ORDER BY coalesce(c.is_noble, false) DESC, c.id, r.id")
A = None
for cid, nm, dob, bed in cands:
    try:
        if dob and (_today - dob).days < 16 * 365:
            continue
    except Exception:
        pass
    if cid in (other,):
        continue
    rec_a = outfit_store.load_outfit(conn, cid)
    if rec_a and rec_a.get("minted"):
        continue
    outfit_store.ensure_dressed(conn, cid)
    if (outfit_store.load_outfit(conn, cid) or {}).get("minted"):
        continue
    home_bed = dressing._home_readonly(conn, cid) or bed
    if not any(not g["worn"] for g in dressing.menu_garments(
            conn, cid, room_id=home_bed, locations={cid: home_bed})):
        continue
    A, A_name, A_BED = cid, nm, home_bed
    break
check("setup: an unminted grown soul with a bed", A is not None)
if A:
    outfit_store.ensure_dressed(conn, A)
    B = next(r[0] for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false AND NOT 'Player' IN c.roles "
        "AND c.id <> $a AND c.id <> $p RETURN c.id ORDER BY c.id LIMIT 1",
        {"a": A, "p": PAGE}))
    move_engine._write_both(A, A_BED)
    move_engine._write_both(B, A_BED)
    # Their full sheets: a scene the player is not standing in.
    _pr, npcs = main.fetch_characters(conn, scene_ids=[A, B])
    by_id = {n["id"]: n for n in npcs}
    npcA = by_id[A]
    npcB = by_id[B]
    sess = parley_session.NpcParley([A, B])
    menu = deed_menu.build_deed_menu(conn, npcA, [npcA, npcB], sess,
                                     locations=main.character_locations)
    check("W6a the menu is read-only: A's wardrobe is still unminted",
          not (outfit_store.load_outfit(conn, A) or {}).get("minted"))
    gar = menu.get("garments") or []
    unworn = [x for x in gar if not x["worn"]]
    check("W6b menu garments: reachable pieces with aliases g<n>, place and phrase",
          gar and unworn and all(x.get("alias", "").startswith("g") and x["place"]
                                 and x["phrase"] for x in gar), str(gar[:3]))
    schema = deed_menu.turn_schema(menu)
    variants = schema["properties"]["acts"]["items"]["anyOf"]
    vd = next((v for v in variants if v["properties"]["verb"].get("const") == "dress"), None)
    vu = next((v for v in variants if v["properties"]["verb"].get("const") == "undress"), None)
    check("W6c the grammar offers dress (wear: place -> garment aliases | null) "
          "and undress", vd is not None and vu is not None
          and set(vd["properties"]["wear"]["properties"])
          == {x["place"] for x in gar})
    check("W6d change_clothing is gone from the grammar",
          "change_clothing" not in schema["properties"])
    pick = unworn[0]
    wear = {slot: None for slot in vd["properties"]["wear"]["properties"]}
    wear[pick["place"]] = pick["alias"]
    res = dax.execute_structured(conn, npcA, {"acts": [{"verb": "dress", "wear": wear}]},
                                 menu)
    dres = next((x for x in res if x.get("kind") == "dress"), None)
    check("W6e execute_structured maps the alias back to the item id",
          dres and dres["worn"] == {pick["place"]: pick["id"]}, str(res))
    bogus = dax.execute_structured(
        conn, npcA, {"acts": [{"verb": "dress", "wear": {pick["place"]: "g999"}}]}, menu)
    check("W6f an unknown alias is dropped", not any(x.get("kind") == "dress" for x in bogus))

    # End to end through resolve_turn, with a fake model.
    class _Msg:
        def __init__(self, c):
            self.content = c
            self.reasoning_content = ""

    class _Resp:
        def __init__(self, c):
            self.choices = [type("Ch", (), {"message": _Msg(c)})()]

    class _Fake:
        def __init__(self, reply):
            self.reply = reply
            outer = self

            class _Comp:
                def create(self, **kw):
                    return _Resp(json.dumps(outer.reply))
            self.chat = type("C", (), {})()
            self.chat.completions = _Comp()

    def turn_json(acts):
        return {"thought": "t", "acts": acts, "speech": "Aye.", "beat": "",
                "feelings": [], "mood": None, "voice": "normal",
                "leave_room": False, "order": None, "resolve": None,
                "order_response": None, "note_to_self": None,
                "stated_facts": {}}

    def scene_turn(acts):
        s = parley_session.NpcParley([A, B])
        return parley_turn.resolve_turn(
            main, conn, _Fake(turn_json(acts)), None, [npcA, npcB],
            {n["id"]: n for n in (npcA, npcB)}, [npcA, npcB], npcA,
            {"bid": 10, "interrupt": False, "motive": "x"},
            actor=None, source_text=None, trade_side_effects=False,
            full_brackets=False, sess=s, tag="probe")

    turn = scene_turn([{"verb": "dress", "wear": wear}])
    recA = outfit_store.load_outfit(conn, A) or {}
    check("W6g resolve_turn enacts the dress act through wear()",
          (recA.get("worn") or {}).get(pick["place"], {}).get("item_id") == pick["id"]
          and clothing(A) == OV.describe_outfit(recA["worn"]) and recA.get("minted"),
          str((recA.get("worn") or {}).get(pick["place"])))
    dl = dressing.deed_line("dress", npcA["name"]).strip("*")
    check("W6h ...with a done deed on the wire",
          any(d.get("who") == A and d.get("style") == "done" and d.get("text") == dl
              for d in (turn or {}).get("deeds") or []), str((turn or {}).get("deeds")))
    menu2 = deed_menu.build_deed_menu(conn, npcA, [npcA, npcB], sess,
                                      locations=main.character_locations)
    vu2 = next((v for v in deed_menu.act_variants(menu2)
                if v["properties"]["verb"].get("const") == "undress"), None)
    turn2 = scene_turn([{"verb": "undress"}])
    recA = outfit_store.load_outfit(conn, A) or {}
    check("W6i an undress act: nothing worn, last kept, a done deed",
          vu2 is not None and recA.get("worn") == {} and recA.get("last")
          and any(d.get("who") == A and d.get("style") == "done"
                  for d in (turn2 or {}).get("deeds") or []))
    menu3 = deed_menu.build_deed_menu(conn, npcA, [npcA, npcB], sess,
                                      locations=main.character_locations)
    check("W6j undressed, no undress act is offered",
          not any(v["properties"]["verb"].get("const") == "undress"
                  for v in deed_menu.act_variants(menu3)))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
