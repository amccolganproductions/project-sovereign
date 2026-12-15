"""
Venue coin probe — paying for drink and food, the toast, and dice (Living Inn
epic, phase H).

THE LAWS THIS PINS
------------------
  1. In a VENUE the cup and the bite cost the house's price (place, grade, the
     gentry mark) and the coin goes to the keeper's till BEFORE the sheet moves:
     exactly the price leaves the purse and enters the till, the cup is counted
     (a dram is TWO), the bite fills hunger. A purse that cannot meet the price
     refuses with NOTHING moved, nothing filled, no minute billed. A key the
     house does not serve under that verb is refused. A bare `drink` / `eat`
     asks for what the old chips said (wine, pottage).
  2. OUTSIDE a venue (the castle) everything is FREE and the line and payload
     are exactly as they were (no item, no price in `consumed`).
  3. The gentry mark comes from db.recognition.sees_lord(keeper, lord, room):
     a keeper who takes him for gentry charges the dearer price, on the menu
     and at the board; an absent keeper reads as the common price.
  4. /api/room carries `venue_menu` in a venue room ([{key, label, kind, price,
     price_text}]) and null elsewhere.
  5. The TOAST: one cup of ale a head for the lord's talk and party who stand
     in his room (the lord's own included), ONE payment to the till, every
     drinker drinks and takes the social fill; a known minor is left out; a
     short purse, a room that is no venue, and nobody to drink with refuse
     with nothing moved. It is no body move and respects the three-chip cap.
  6. DICE (db/dice): three 2d6 throws each, keyed — the same table at the same
     minute falls the same way; the higher sum takes the stake, a tie is thrown
     once more and then a push; the stake is bounded by BOTH purses, an
     opponent with an empty purse DECLINES, a child or the lord's own household
     is not asked; coin is conserved. The factual outcome enters the room's
     transcript and the witnesses' book; the game bills the clock.
  7. LOADED dice are the COVERT lane: unnoticed they push every die of the
     lord's own up a pip (cap six) and win more; noticed, the stake is forfeit,
     the catch is minted as a THEFT, and the confrontation runs at once.

Offline, deterministic. Runs on a COPY of the world through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe venue_coin_probe
"""
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
import act_engine      # noqa: E402
import trade_api       # noqa: E402
from db import dice                        # noqa: E402
from db import drama_engine as de          # noqa: E402
from db import finance_model as fm         # noqa: E402
from db import justice_model as jm         # noqa: E402
from db import lodging                     # noqa: E402
from db import needs                       # noqa: E402
from db import purse                       # noqa: E402
from db import sneak_state                 # noqa: E402
from db import temp_traits_engine as tte   # noqa: E402
from db import trade_catalog as tc         # noqa: E402
from db import trade_engine                # noqa: E402
from db import venue_facts                 # noqa: E402
from db import venue_menu                  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"  [{detail}]" if (detail and not cond) else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn
tte.ensure_temp_traits_schema(conn)


def gold(cid):
    return int(rows("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)",
                    {"c": cid})[0][0])


def held(cid):
    """Purse + strongbox. A billed minute can run the day pass, whose
    strongbox.deposit_all banks a purse above the soul's carry allowance into
    his own box (conserved): a set_gold(100) on a poor patron is banked there."""
    return gold(cid) + purse.balance(conn, (purse.BOX, cid))


def set_gold(cid, g):
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g",
                 {"c": cid, "g": int(g)})


def cups(cid):
    r = rows("MATCH (c:Character {id: $id}) RETURN coalesce(c.drink_cups, 0)",
             {"id": cid})
    return int(r[0][0]) if r else -1


def cards(cid):
    now = de.now_abs(conn)
    return {t.get("trait") for t in (tte.get_active_temp_traits(conn, cid, now)
                                     or [])} & {"Tipsy", "Drunk"}


def sober(cid):
    conn.execute("MATCH (c:Character {id: $id}) SET c.temp_traits = '[]', "
                 "c.drink_cups = 0, c.last_drink_min = 0", {"id": cid})


def till(sid):
    return purse.balance(conn, ("till", sid))


def pin():
    """The cast back where the test put them — a billed minute ticks the world,
    and a county inn's venue bubble may seat and unseat its patrons."""
    for _c in (K, A, B, C, M_, pid):
        move_engine._write_both(_c, taproom)


# ---------------------------------------------------------------------------
# the fixture: a real inn on the world copy (lodging_probe's own planting)
# ---------------------------------------------------------------------------
from db import generate_on_demand as gd    # noqa: E402
from db import poi_generator as pg         # noqa: E402
from db import venues                      # noqa: E402

county = rows("MATCH (c:LocationNode) WHERE c.type = 'County' "
              "RETURN c.id ORDER BY c.id")[0][0]


def plant_inn(tag, kind, w, l):
    poi_id, sid = f"probe_coin_poi_{tag}", f"probe_coin_inn_{tag}"
    gd._insert_nodes_edges(conn, [{
        "id": poi_id, "name": f"Probe {tag} Inn", "type": "Traveler's Inn",
        "x": 5.0, "y": 5.0, "elevation": 0.0, "local_x": 50.0,
        "local_y": 50.0, "width": 15.0, "height": 15.0, "z_level": 0}],
        [{"type": "CONTAINS", "from": county, "to": poi_id}])
    blob = {"charter_category": "Function", "charter_subcategory": "Inn",
            "parent_settlement_id": poi_id, "local_x": 50.0, "local_y": 50.0,
            "angle": 0.0, "venue_kind": kind, "venue_grade": kind,
            "sign_name": venues.sign_name(sid)}
    nodes = [{"id": sid, "name": f"Probe {tag} Inn — Inn", "type": "Structure",
              "x": 5.0, "y": 5.0, "elevation": 0.0, "local_x": 50.0,
              "local_y": 50.0, "width": float(w), "height": float(l),
              "z_level": 0, "blob": blob}]
    edges = [{"type": "CONTAINS", "from": poi_id, "to": sid}]
    pg.generate_house_interior(nodes, edges, sid, "Inn", 50.0, 50.0, w, l,
                               0.0, 0.0, poi_id, venue_kind=kind)
    gd._insert_nodes_edges(conn, nodes, edges)
    return poi_id, sid


poi, inn = plant_inn("coach", "coaching_inn", 15.0, 20.0)
room_ids = {r[1]: r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' RETURN r.id, r.name ORDER BY r.id", {"s": inn})}
taproom = room_ids["Taproom"]

pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id "
           "ORDER BY c.id")[0][0]

# A room of the keep (no venue), found BEFORE the lord walks into the inn.
from db import noble_travel                    # noqa: E402
from db import fresh_fixtures                  # noqa: E402
fresh_fixtures.materialize_player_fort(conn)   # a fresh world's keep is a shell until first entered
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
_hall_rows = rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' AND (coalesce(r.blob, '') CONTAINS '\"great_hall\"' "
    "OR lower(coalesce(r.name, '')) CONTAINS 'great hall') RETURN r.id ORDER BY r.id LIMIT 1",
    {"s": keep_id})
keep_room = _hall_rows[0][0] if _hall_rows else main.character_locations.get(pid)

# The cast: adults who are no kin of the lord, none a Drunkard.
from db import contact_engine as ce            # noqa: E402
_cand = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.name IS NOT NULL AND NOT 'Drunkard' IN coalesce(c.visible_traits, []) "
    "AND NOT 'Drunkard' IN coalesce(c.hidden_traits, []) "
    "RETURN c.id ORDER BY c.id LIMIT 60")]
_ages = ce.ages_of(conn, _cand)
_kin = dice.own_household(conn, pid)
adults = [c for c in _cand if (_ages.get(c) or 0) >= 16 and c not in _kin]
K, A, B, C, M_ = adults[0], adults[1], adults[2], adults[3], adults[4]
check("the cast: five adults who are no kin of the lord", len(adults) >= 5)

# K keeps the house; the rest drink in it. M_ will be a child.
conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Innkeeper']",
             {"c": K})
conn.execute("MATCH (c:Character {id: $c}) SET c.dob = date('1058-03-01')",
             {"c": M_})
for cid in (K, A, B, C, M_, pid):
    move_engine._write_both(cid, taproom)
main.conn.execute("MATCH (g:GameState) SET g.current_time = 720")   # noon: all awake
main.active_parley_members = set()
check("the player stands in the inn's taproom",
      main.character_locations.get(pid) == taproom)

# The house has a till (shop_of seeds it) and the county cellar holds ale/wine/grain
# so all 7 board items are stocked — then every test reads deltas.
trade_engine.shop_of(conn, inn)
from db import econ as _econ_vc, econ_catalog as _ec_vc  # noqa: E402
_est_vc = _econ_vc.load(conn)
_econ_vc.ensure_seeded(conn, _est_vc)
_c_vc = _econ_vc.county(_est_vc, county)
_c_vc["band"] = _ec_vc.BAND_ENOUGH
_c_vc["stock"]["grain_sack"] = max(400.0, float(_c_vc["stock"].get("grain_sack") or 0.0))
_c_vc["stock"]["ale_cask"] = max(20.0, float(_c_vc["stock"].get("ale_cask") or 0.0))
_c_vc["stock"]["wine_cask"] = max(20.0, float(_c_vc["stock"].get("wine_cask") or 0.0))
_b_vc = _econ_vc.barn(_est_vc, fort_id)
_b_vc["grain_sack"] = max(40.0, float(_b_vc.get("grain_sack") or 0.0))
_b_vc["ale_cask"] = max(5.0, float(_b_vc.get("ale_cask") or 0.0))
_econ_vc.reprice_county(_est_vc, county)
_econ_vc.save(conn, _est_vc)

# Recognition is db.recognition's call; the probe pins it to a known answer.
try:
    from db import recognition as _R
    _created = False
except ImportError:
    _R = types.ModuleType("db.recognition")
    sys.modules["db.recognition"] = _R
    import db as _dbpkg
    _dbpkg.recognition = _R
    _created = True
_orig_sees = getattr(_R, "sees_lord", None)
_RECOG = {"answer": False, "calls": []}


def _sees(conn_, viewer, lord, room_id=None, **kw):
    _RECOG["calls"].append((viewer, lord, room_id))
    return _RECOG["answer"]


_R.sees_lord = _sees

_orig_notice = jm.pickpocket_notice_p
_orig_witness = sneak_state.theft_witness_check

player, npcs = main.fetch_characters(conn)
check("the player dict carries his role (the priced path keys on it)",
      "Player" in (player.get("roles") or []))


def refresh():
    global player, npcs
    player, npcs = main.fetch_characters(conn)


def clock():
    return de.now_abs(conn)


try:
    # ===================================================================
    # 1. A priced cup in an inn
    # ===================================================================
    print("\n--- 1. the priced cup and bite ---")
    sober(pid)
    set_gold(pid, 500)
    refresh()
    p_ale = venue_facts.price(conn, inn, "ale_cup")
    p_wine = venue_facts.price(conn, inn, "wine_cup")
    p_dram = venue_facts.price(conn, inn, "dram")
    p_pot = venue_facts.price(conn, inn, "pottage")
    check("1a the house prices are real (whole pence, never under 1d)",
          all(isinstance(x, int) and x >= 1
              for x in (p_ale, p_wine, p_dram, p_pot)))

    t0, g0, c0 = till(inn), gold(pid), clock()
    r = act_engine.perform_act(conn, player, "drink", item="ale_cup")
    check("1b a priced cup is done", r.get("ok") and not r.get("refused"),
          str(r.get("narration")))
    check("1c exactly the price leaves the purse and enters the till",
          g0 - gold(pid) == p_ale and till(inn) - t0 == p_ale,
          f"purse -{g0 - gold(pid)} till +{till(inn) - t0} price {p_ale}")
    check("1d the cup is counted and the card stays clear at one",
          cups(pid) == 1 and cards(pid) == set())
    cons = r.get("consumed") or {}
    check("1e `consumed` names the item, the unit price, the coin and the sign",
          cons.get("item") == "ale_cup" and cons.get("price") == p_ale
          and cons.get("paid") == p_ale and cons.get("venue")
          == venues.venue_of(conn, inn)["sign_name"]
          and cons.get("price_text") == fm.fmt_lsd(p_ale), str(cons))
    check("1f the narration is the item's and says what the house took",
          "ale" in (r.get("narration") or "")
          and fm.fmt_lsd(p_ale) in (r.get("narration") or ""))
    check("1g the witness beat names the drinker and the ale, no price",
          pid and (player["name"] in (r.get("history_line") or ""))
          and "ale" in (r.get("history_line") or "")
          and fm.fmt_lsd(p_ale) not in (r.get("history_line") or ""))
    check("1h the cup billed its minute", clock() >= c0 + 1)

    # short purse: refused, nothing moved, nothing filled, no minute billed
    sober(pid)
    set_gold(pid, p_wine - 1)
    t0, g0, c0 = till(inn), gold(pid), clock()
    r = act_engine.perform_act(conn, player, "drink", item="wine_cup")
    check("1i a short purse refuses", r.get("refused") and not r.get("ok"))
    check("1j ...with a clear reason naming the price",
          fm.fmt_lsd(p_wine) in (r.get("narration") or ""),
          str(r.get("narration")))
    check("1k ...nothing moved: purse, till, cups, clock",
          gold(pid) == g0 and till(inn) == t0 and cups(pid) == 0
          and clock() == c0)

    # a dram is TWO cups
    sober(pid)
    set_gold(pid, 500)
    t0, g0 = till(inn), gold(pid)
    r = act_engine.perform_act(conn, player, "drink", item="dram")
    check("1l a dram costs the dram's price", g0 - gold(pid) == p_dram
          and till(inn) - t0 == p_dram, f"{g0 - gold(pid)} vs {p_dram}")
    check("1m ...and counts TWO cups (Tipsy at two)",
          cups(pid) == 2 and cards(pid) == {"Tipsy"}, f"{cups(pid)} {cards(pid)}")
    check("1n ...the beat says a dram",
          "dram" in (r.get("history_line") or ""))

    # a meal comforts, bumps energy, stamps last_meal_min, and pays
    sober(pid)
    now = clock()
    needs.activate_player(conn, pid, now)
    needs.set_level(conn, pid, now, energy=50)
    e0 = (needs.read(conn, pid, now) or {}).get("energy")
    t0, g0 = till(inn), gold(pid)
    r = act_engine.perform_act(conn, player, "eat", item="pottage")
    e1 = (needs.read(conn, pid, clock()) or {}).get("energy")
    check("1o a bowl of pottage lifts energy via eat()", r.get("ok") and e0 is not None
          and e1 is not None and e1 > e0, f"{e0} -> {e1}")
    check("1p ...and pays the pottage's price to the till",
          g0 - gold(pid) == p_pot and till(inn) - t0 == p_pot)
    check("1q ...the payload says so", (r.get("consumed") or {}).get("item")
          == "pottage" and (r.get("consumed") or {}).get("paid") == p_pot)

    # defaults for a stale client: no item
    sober(pid)
    g0 = gold(pid)
    r = act_engine.perform_act(conn, player, "drink")
    check("1r a bare `drink` asks for the old chip's wine",
          r.get("ok") and g0 - gold(pid) == p_wine
          and (r.get("consumed") or {}).get("item") == "wine_cup")
    g0 = gold(pid)
    r = act_engine.perform_act(conn, player, "eat")
    check("1s a bare `eat` asks for pottage",
          r.get("ok") and g0 - gold(pid) == p_pot
          and (r.get("consumed") or {}).get("item") == "pottage")

    # the wrong verb for the key, and a key the house never heard of
    g0 = gold(pid)
    r1 = act_engine.perform_act(conn, player, "drink", item="roast")
    r2 = act_engine.perform_act(conn, player, "eat", item="ale_cup")
    r3 = act_engine.perform_act(conn, player, "drink", item="nectar")
    check("1t a key the house does not serve under that verb is refused, free",
          all(x.get("refused") for x in (r1, r2, r3)) and gold(pid) == g0)

    # an NPC's cup is nobody's business of the house: free, as ever
    sober(A)
    set_gold(A, 7)
    got = act_engine.consume(conn, A, "drink", clock(), who="A")
    check("1u an NPC's own consume is unchanged and free",
          got.get("ok") and got.get("cups") == 1 and gold(A) == 7)

    # ===================================================================
    # 2. The castle stays free, exactly as it was
    # ===================================================================
    print("\n--- 2. outside a venue everything is free ---")
    move_engine._write_both(pid, keep_room)
    check("2a the player stands in a room of the keep, no venue",
          bool(keep_room) and venue_menu.venue_here(conn, keep_room)[0] is None)
    refresh()
    sober(pid)
    set_gold(pid, 123)
    r = act_engine.perform_act(conn, player, "drink", item="ale_cup")
    check("2b a cup in the keep is free and ok",
          r.get("ok") and gold(pid) == 123 and cups(pid) == 1)
    check("2c ...the old line and the old payload (no item, no price)",
          r.get("narration") == "You drink a cup of wine."
          and "price" not in (r.get("consumed") or {})
          and "item" not in (r.get("consumed") or {}),
          str(r.get("consumed")))
    r = act_engine.perform_act(conn, player, "eat")
    check("2d a bite in the keep is free too",
          r.get("ok") and gold(pid) == 123
          and r.get("narration") == "You take some bread and eat.")
    check("2e the menu is None in the keep",
          venue_menu.menu_for_room(conn, pid, keep_room) is None)
    set_gold(pid, 0)
    r = act_engine.perform_act(conn, player, "drink")
    check("2f ...even a lord with an empty purse drinks in his own hall",
          r.get("ok"))
    t_r = act_engine.toast(conn, player, [A], locations=main.character_locations)
    check("2g a toast outside a venue is refused cleanly",
          t_r.get("refused") and gold(pid) == 0)

    # back to the inn
    for cid in (K, A, B, C, M_, pid):
        move_engine._write_both(cid, taproom)
    refresh()

    # ===================================================================
    # 3. The menu, and the gentry mark
    # ===================================================================
    print("\n--- 3. the menu ---")
    pin()
    set_gold(pid, 500)
    _RECOG["answer"] = False
    menu = venue_menu.menu_for_room(conn, pid, taproom, main.character_locations)
    check("3a the taproom's menu lists the seven things the house sells, in order",
          menu and [m["key"] for m in menu] == [
              "ale_cup", "wine_cup", "mead_cup", "dram", "pottage", "roast",
              "supper"], str(menu))
    check("3b each row: label, kind, price, price text, available",
          all(set(m) == {"key", "label", "kind", "price", "price_text", "available"}
              and m["label"] == tc.service_name(m["key"])
              and m["kind"] == ("drink" if m["key"] in venue_menu.DRINKS
                                else "eat")
              and m["price"] == venue_facts.price(conn, inn, m["key"])
              and m["price_text"] == fm.fmt_lsd(m["price"])
              and m["available"] is True for m in menu))
    check("3c every room of the house has the menu (a chamber too)",
          venue_menu.menu_for_room(conn, pid, room_ids["Kitchen"]) is not None)
    check("3d keeper_of finds the soul with the profile's staff role",
          venue_menu.keeper_of(conn, inn, locations=main.character_locations)
          == K)
    _RECOG["answer"] = True
    _RECOG["calls"].clear()
    gmenu = venue_menu.menu_for_room(conn, pid, taproom,
                                     main.character_locations)
    check("3e a keeper who takes him for gentry charges the dearer price",
          all(g["price"] >= m["price"] for g, m in zip(gmenu, menu))
          and any(g["price"] > m["price"] for g, m in zip(gmenu, menu)),
          f"{[m['price'] for m in menu]} vs {[g['price'] for g in gmenu]}")
    check("3f ...recognition was asked of the KEEPER about the LORD in the room",
          _RECOG["calls"] and _RECOG["calls"][0] == (K, pid, taproom))
    check("3g ...and the gentry price is venue_facts' own",
          all(g["price"] == venue_facts.price(conn, inn, g["key"], gentry=True)
              for g in gmenu))
    # the real sees_lord takes the live room map: it is handed on when asked for
    _seen_locs = []

    def _sees_locs(conn_, viewer, lord, room_id=None, *, party=None,
                   locations=None):
        _seen_locs.append(locations)
        return True

    _R.sees_lord = _sees_locs
    venue_menu.menu_for_room(conn, pid, taproom, main.character_locations)
    check("3g2 sees_lord is handed the live room map when it takes one",
          _seen_locs and _seen_locs[0] is main.character_locations)
    _R.sees_lord = _sees
    sober(pid)
    g0 = gold(pid)
    r = act_engine.perform_act(conn, player, "drink", item="ale_cup")
    gp = venue_facts.price(conn, inn, "ale_cup", gentry=True)
    check("3h at the board the gentry price is charged",
          r.get("ok") and g0 - gold(pid) == gp
          and (r.get("consumed") or {}).get("gentry") is True,
          f"{g0 - gold(pid)} vs {gp}")
    _RECOG["answer"] = False

    # the room payload of the real endpoint
    try:
        rp = main.get_room_details()
        check("3i /api/room carries `venue_menu` in the inn",
              isinstance(rp.get("venue_menu"), list)
              and [m["key"] for m in rp["venue_menu"]] == [m["key"] for m in menu],
              str(rp.get("venue_menu"))[:200])
    except Exception as exc:
        check("3i /api/room carries `venue_menu` in the inn", False, repr(exc))

    # F1-C: econ_state availability gating, macro stock deduction, house_facts & siege freeze
    _est_g = _econ_vc.load(conn)
    _w0 = float(_est_g["counties"][county]["stock"]["wine_cask"])
    _r_ded = venue_menu.order(conn, pid, taproom, "drink", "wine_cup", locations=main.character_locations)
    _w1 = float(_econ_vc.load(conn)["counties"][county]["stock"]["wine_cask"])
    check("3j paid wine_cup deducts fractional wine_cask from county store",
          _r_ded and _r_ded.get("ok") and abs((_w0 - _w1) - 0.02) < 1e-6, f"{_w0} -> {_w1}")
    _est_g = _econ_vc.load(conn)
    _saved_stock = dict(_est_g["counties"][county]["stock"])
    _saved_band = _est_g["counties"][county]["band"]
    _est_g["counties"][county]["stock"]["wine_cask"] = 0.0
    _est_g["counties"][county]["band"] = _ec_vc.BAND_DEARTH
    _econ_vc.save(conn, _est_g)
    from db import workplace as _wp_vc
    _wp_vc.set_workplace(conn, K, inn, role="Innkeeper")
    _m_dry = {m["key"]: m for m in venue_menu.menu_for_room(conn, pid, taproom, main.character_locations)}
    _r_nw = venue_menu.order(conn, pid, taproom, "drink", "wine_cup", locations=main.character_locations)
    _r_nr = venue_menu.order(conn, pid, taproom, "eat", "roast", locations=main.character_locations)
    _hf_dry = venue_facts.house_facts(conn, K, taproom)
    check("3k dry wine_cask & dearth gate wine_cup/dram/roast and update house_facts",
          not _m_dry["wine_cup"]["available"] and not _m_dry["dram"]["available"]
          and not _m_dry["roast"]["available"] and _m_dry["ale_cup"]["available"]
          and not _r_nw["ok"] and not _r_nr["ok"]
          and any("CELLAR AND LARDER:" in ln and len(ln) <= 140 for ln in _hf_dry),
          str((_m_dry["wine_cup"], _r_nw, _hf_dry)))
    _est_g = _econ_vc.load(conn)
    for _fg in _ec_vc.FOOD_GOODS:
        _est_g["counties"][county]["stock"][_fg] = 0.0
    _econ_vc.save(conn, _est_g)
    _m_empty = {m["key"]: m for m in venue_menu.menu_for_room(conn, pid, taproom, main.character_locations)}
    _r_np = venue_menu.order(conn, pid, taproom, "eat", "pottage", locations=main.character_locations)
    _r_nt = venue_menu.toast(conn, pid, taproom, [A], clock(), locations=main.character_locations)
    check("3l dry ale_cask & empty food_pd gate ale/mead/toast/pottage/supper",
          not _m_empty["ale_cup"]["available"] and not _m_empty["mead_cup"]["available"]
          and not _m_empty["pottage"]["available"] and not _m_empty["supper"]["available"]
          and not _r_np["ok"] and not _r_nt["ok"], str((_r_np, _r_nt)))
    _est_g = _econ_vc.load(conn)
    _est_g["siege_cut"] = [county]
    _econ_vc.save(conn, _est_g)
    _m_sg = venue_menu.menu_for_room(conn, pid, taproom, main.character_locations)
    _r_sg = venue_menu.order(conn, pid, taproom, "drink", "ale_cup", locations=main.character_locations)
    _hf_sg = venue_facts.house_facts(conn, K, taproom)
    check("3m siege_cut freezes venue menu, refuses orders, and informs house_facts",
          all(not m["available"] for m in _m_sg) and not _r_sg["ok"] and "siege" in _r_sg["reason"].lower()
          and any("siege" in ln.lower() and len(ln) <= 140 for ln in _hf_sg),
          str((_r_sg, _hf_sg)))
    _est_g = _econ_vc.load(conn)
    _est_g["siege_cut"] = []
    _est_g["counties"][county]["stock"] = _saved_stock
    _est_g["counties"][county]["band"] = _saved_band
    _econ_vc.reprice_county(_est_g, county)
    _econ_vc.save(conn, _est_g)

    # ===================================================================
    # 4. The chip channel: the token path
    # ===================================================================
    print("\n--- 4. the chip channel ---")
    pin()
    sober(pid)
    set_gold(pid, 500)
    refresh()
    g0, t0 = gold(pid), till(inn)
    beats, _e, act, _r, _pc, verd, _l = main._execute_player_tokens(
        conn, player, npcs, [{"verb": "drink", "item": "mead_cup"}], clock())
    pm = venue_facts.price(conn, inn, "mead_cup")
    check("4a a drink token with an item pays that item",
          g0 - gold(pid) == pm and till(inn) - t0 == pm
          and bool(act) and (act.get("consumed") or {}).get("item") == "mead_cup")
    check("4b the beat rides the record behind the words",
          any("mead" in b for b in (beats or [])))
    set_gold(pid, 0)
    sober(pid)
    beats, _e, act, _r, _pc, verd, _l = main._execute_player_tokens(
        conn, player, npcs, [{"verb": "drink", "item": "mead_cup"}], clock())
    check("4c a refused cup is a plain `impossible` verdict, not the act",
          act is None and verd and verd[-1]["outcome"] == "impossible"
          and verd[-1]["verb"] == "drink" and cups(pid) == 0, str(verd))
    check("4d ...and no beat enters the record", not (beats or []))
    # The client prints an `impossible` verdict only when the turn carried no
    # `deeds` list at all, and every turn carries one: the refusal must ALSO be
    # the box's declined deed (as dress's is) or the house's "no" is never read.
    sober(pid)
    _o = {}
    main._execute_player_tokens(
        conn, player, npcs, [{"verb": "drink", "item": "mead_cup"}], clock(), _o)
    check("4d2 ...and the box reads it as a declined deed",
          any(d.get("style") == "declined" and d.get("text")
              for d in _o.get("deeds") or []), str(_o))
    check("4e a toast is no body move; a posture beside it still passes the cap",
          not main._is_body_move({"verb": "toast"}))
    kept, vv = main._cap_turn_tokens(
        [{"verb": "sit"}, {"verb": "toast"}, {"verb": "drink"}], player)
    check("4f sit + toast + drink are three chips and all ride",
          [t["verb"] for t in kept] == ["sit", "toast", "drink"] and not vv)
    kept, vv = main._cap_turn_tokens(
        [{"verb": "sit"}, {"verb": "toast"}, {"verb": "drink"},
         {"verb": "eat"}], player)
    check("4g a fourth chip is refused by the cap", len(kept) == 3 and len(vv) == 1)

    # ===================================================================
    # 5. The toast
    # ===================================================================
    print("\n--- 5. the toast ---")
    pin()
    for cid in (pid, A, B, C, M_, K):
        sober(cid)
    set_gold(pid, 500)
    main.active_parley_members = {pid, A, B, M_}
    refresh()
    needs.activate_player(conn, pid, clock())
    from db import affect as _aff_vp
    _aff_vp._comfort_ledger.clear()
    conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 60", {"id": pid})
    s0 = int(conn.execute("MATCH (c:Character {id: $id}) RETURN coalesce(c.stress, 0)",
                          {"id": pid}).get_next()[0])
    company = venue_menu.toast_company(conn, pid, taproom, main.active_parley_members,
                                       main.character_locations)
    check("5a the company is the talk's adults in the room: A and B, not the "
          "child, not the lord, not C who is only standing there",
          company == sorted([A, B]), str(company))
    g0, t0 = gold(pid), till(inn)
    beats, _e, act, _r, _pc, verd, _l = main._execute_player_tokens(
        conn, player, npcs, [{"verb": "toast"}], clock())
    unit = venue_facts.price(conn, inn, "ale_cup")
    n = 3                                           # A, B and the lord's own
    check("5b ONE payment: n cups at the ale price, to the till",
          g0 - gold(pid) == unit * n and till(inn) - t0 == unit * n,
          f"purse -{g0 - gold(pid)} till +{till(inn) - t0} want {unit * n}")
    check("5c every drinker drank one cup: A, B and the lord; not C, not the child",
          cups(A) == 1 and cups(B) == 1 and cups(pid) == 1
          and cups(C) == 0 and cups(M_) == 0,
          f"A{cups(A)} B{cups(B)} lord{cups(pid)} C{cups(C)} child{cups(M_)}")
    s1 = int(conn.execute("MATCH (c:Character {id: $id}) RETURN coalesce(c.stress, 0)",
                          {"id": pid}).get_next()[0])
    check("5d the lord took the company comfort (stress eased via affect.comfort)",
          s1 < s0, f"{s0} -> {s1}")
    tv = [v for v in (verd or []) if v["verb"] == "toast"]
    toast_res = (tv[-1].get("toast") if tv else None) or {}
    check("5e the verdict is `done` and carries who drank and what it cost",
          tv and tv[-1]["outcome"] == "done" and toast_res.get("n") == n
          and toast_res.get("paid") == unit * n and toast_res.get("price") == unit
          and toast_res.get("item") == "ale_cup"
          and sorted(d["cid"] for d in toast_res.get("drinkers", []))
          == sorted([pid, A, B])
          and any(d["you"] for d in toast_res["drinkers"]), str(toast_res))
    check("5f the beat is in the record and the deed in the box",
          any("round of ale" in b for b in (beats or [])))
    # a second toast makes the lord Tipsy as two cups do
    g1 = gold(pid)
    main._execute_player_tokens(conn, player, npcs, [{"verb": "toast"}], clock())
    check("5g two rounds -> Tipsy on the lord, as two cups would",
          cups(pid) == 2 and "Tipsy" in cards(pid) and gold(pid) < g1)

    # a short purse refuses; nothing moves
    for cid in (pid, A, B):
        sober(cid)
    set_gold(pid, unit * n - 1)
    g0, t0 = gold(pid), till(inn)
    beats, _e, act, _r, _pc, verd, _l = main._execute_player_tokens(
        conn, player, npcs, [{"verb": "toast"}], clock())
    check("5h a purse too short for the round refuses with nothing moved",
          gold(pid) == g0 and till(inn) == t0 and cups(A) == 0 and cups(B) == 0
          and cups(pid) == 0 and verd and verd[-1]["outcome"] == "impossible"
          and not (beats or []), str(verd))
    _o = {}
    main._execute_player_tokens(conn, player, npcs, [{"verb": "toast"}], clock(), _o)
    check("5h2 ...and the box reads the refusal as a declined deed",
          any(d.get("style") == "declined" and d.get("text")
              for d in _o.get("deeds") or []), str(_o))
    set_gold(pid, 500)
    main.active_parley_members = set()
    beats, _e, act, _r, _pc, verd, _l = main._execute_player_tokens(
        conn, player, npcs, [{"verb": "toast"}], clock())
    check("5i nobody to drink with is a clean refusal, nothing moved",
          gold(pid) == 500 and verd and verd[-1]["outcome"] == "impossible")
    # the lord's travelling party counts, in the room
    main.active_parley_members = set()
    _orig_party = venue_menu.party_of_player
    venue_menu.party_of_player = lambda c: {C}
    try:
        co = venue_menu.toast_company(conn, pid, taproom, (),
                                      main.character_locations)
    finally:
        venue_menu.party_of_player = _orig_party
    check("5j his party in the room is in the round (C)", co == [C], str(co))

    # ===================================================================
    # 6. Dice — pure
    # ===================================================================
    print("\n--- 6. dice: the throws ---")
    g1 = dice.game_id(pid, A, 123456)
    check("6a the same game falls the same way",
          dice.play(g1) == dice.play(g1) and dice.play(g1, True)
          == dice.play(g1, True))
    seen = {str(dice.play(dice.game_id(pid, A, m))["throws_you"])
            for m in range(1000, 1040)}
    check("6b different minutes are different games", len(seen) > 20)
    ok_dice = True
    shape_ok = True
    n_re = n_push = 0
    wins_h = wins_l = loses_h = loses_l = 0
    first_push = first_re_win = None
    for m in range(2000, 2800):
        gid = dice.game_id(pid, A, m)
        h, l = dice.play(gid), dice.play(gid, True)
        for g in (h, l):
            for t in g["throws_you"] + g["throws_them"]:
                ok_dice &= len(t) == 2 and all(1 <= d <= 6 for d in t)
            want = 4 if g["rethrow"] else 3
            shape_ok &= (len(g["throws_you"]) == want
                         and len(g["throws_them"]) == want)
            shape_ok &= (g["total_you"] == sum(map(sum, g["throws_you"]))
                         and g["total_them"] == sum(map(sum, g["throws_them"])))
        # a loaded die is the honest die plus a pip, capped
        for a, b in zip(h["throws_you"][:3], l["throws_you"][:3]):
            ok_dice &= all(y == min(6, x + 1) for x, y in zip(a, b))
        # the other side never changes
        shape_ok &= h["throws_them"][:3] == l["throws_them"][:3]
        n_re += h["rethrow"]
        if h["rethrow"] and h["winner"] == "push":
            n_push += 1
            first_push = first_push or m
        wins_h += h["winner"] == "you"
        wins_l += l["winner"] == "you"
        loses_h += h["winner"] == "them"
        loses_l += l["winner"] == "them"
    check("6c every die is 1-6, every throw two dice", ok_dice)
    check("6d three throws a side (a fourth only after a tie), totals add up",
          shape_ok)
    check("6e a loaded die is the honest die plus a pip, capped at six; "
          "the other side's dice never change", ok_dice and shape_ok)
    check("6f a tie is thrown once more, and can still end a push",
          n_re > 0 and n_push > 0, f"rethrows {n_re} pushes {n_push}")
    check("6g loaded dice win far more often than honest ones",
          wins_l > wins_h + 150 and loses_l < loses_h,
          f"honest {wins_h}/{loses_h}, loaded {wins_l}/{loses_l} of 800")

    # ===================================================================
    # 7. Dice — at the table
    # ===================================================================
    print("\n--- 7. dice: the table ---")
    for cid in (pid, A, B, C, M_, K):
        sober(cid)
    for cid in (K, A, B, C, M_, pid):
        move_engine._write_both(cid, taproom)
    main.active_parley_members = set()
    main.session_history = type(main.session_history)()
    set_gold(pid, 100)
    set_gold(A, 100)
    set_gold(B, 0)
    set_gold(C, 100)
    refresh()
    locs = main.character_locations

    def hz(opp, stake, loaded=False, now=None):
        dice._RECENT.clear()
        return dice.hazard(conn, pid, opp, stake, loaded, locations=locs,
                           now_min=now)

    bad = hz(A, 0, now=5000)
    check("7a a stake under a penny is refused", not bad["ok"]
          and gold(pid) == 100 and gold(A) == 100)
    bad = hz(A, 101, now=5000)
    check("7b a stake over the lord's purse is refused, saying how much he may",
          not bad["ok"] and bad.get("max_stake") == 100 and gold(pid) == 100)
    set_gold(A, 40)
    bad = hz(A, 41, now=5000)
    check("7c a stake over the OTHER's purse is declined, naming the cap",
          not bad["ok"] and bad["declined"] and bad.get("max_stake") == 40
          and gold(pid) == 100 and gold(A) == 40)
    bad = hz(B, 5, now=5000)
    check("7d an opponent with an empty purse DECLINES (no replenishment)",
          not bad["ok"] and bad["declined"] and gold(B) == 0 and gold(pid) == 100)
    bad = hz(M_, 5, now=5000)
    check("7e a child is not asked", not bad["ok"] and not bad["declined"])
    bad = hz("no_such_soul", 5, now=5000)
    check("7f no such soul is refused", not bad["ok"])
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:MARRIED_TO]->(b)", {"a": pid, "b": C})
    bad = hz(C, 5, now=5000)
    check("7g the lord's own household (his spouse) is not asked",
          not bad["ok"] and "own people" in bad["reason"], str(bad["reason"]))
    conn.execute("MATCH (a:Character {id: $a})-[r:MARRIED_TO]->"
                 "(b:Character {id: $b}) DELETE r", {"a": pid, "b": C})
    move_engine._write_both(A, keep_room)
    bad = hz(A, 5, now=5000)
    check("7h an opponent who is not at the table is refused",
          not bad["ok"] and gold(A) == 40)
    move_engine._write_both(A, taproom)
    move_engine._write_both(pid, keep_room)
    bad = hz(A, 5, now=5000)
    check("7i a lord who is not at a table throws nothing",
          not bad["ok"] and gold(pid) == 100)
    move_engine._write_both(pid, taproom)

    # an honest game: coin conserved, the stake moved to the winner
    set_gold(pid, 100)
    set_gold(A, 100)
    tot0 = gold(pid) + gold(A)
    res = hz(A, 10, now=6000)
    exp = dice.play(dice.game_id(pid, A, 6000))
    check("7j an honest game is played to the keyed throws",
          res["ok"] and res["throws_you"] == exp["throws_you"]
          and res["throws_them"] == exp["throws_them"]
          and res["winner"] == exp["winner"] and not res["noticed"]
          and res["loaded"] is False)
    check("7k the stake changed hands to the winner; coin is conserved",
          gold(pid) + gold(A) == tot0 and res["moved"] == (
              0 if exp["winner"] == "push" else 10)
          and gold(pid) == 100 + (10 if exp["winner"] == "you" else
                                  -10 if exp["winner"] == "them" else 0),
          f"{res['winner']} moved {res['moved']} purse {gold(pid)}")
    check("7l `net` is signed from the lord's side",
          res["net"] == (10 if exp["winner"] == "you" else
                         -10 if exp["winner"] == "them" else 0))
    res2 = hz(A, 10, now=6000)
    check("7m the same table at the same minute is the same game (determinism)",
          res2["ok"] and res2["throws_you"] == res["throws_you"]
          and res2["throws_them"] == res["throws_them"])
    dice._RECENT.clear()
    dice.hazard(conn, pid, A, 1, False, locations=locs, now_min=6001)
    again = dice.hazard(conn, pid, A, 1, False, locations=locs, now_min=6001)
    check("7n a second game in the very same minute is refused (two games must "
          "never be the same game)", not again["ok"]
          and "rattling" in again["reason"], str(again.get("reason")))

    # a push moves nothing
    pm_ = first_push
    set_gold(pid, 100)
    set_gold(A, 100)
    res = hz(A, 10, now=pm_)
    check("7o a push moves no coin", res["ok"] and res["winner"] == "push"
          and res["moved"] == 0 and gold(pid) == 100 and gold(A) == 100
          and res["rethrow"] and len(res["throws_you"]) == 4, str(res))

    # a stake of the whole purse: the loser is left with nothing, never below
    set_gold(pid, 7)
    set_gold(A, 50)
    for m in range(7000, 7100):
        # HARNESS (northwatchmoor, 2026-10-27): a table that throws the lord a
        # win or a push first would leave him with more than 7 by the time he
        # loses; every try starts again from the whole purse staked.
        set_gold(pid, 7)
        set_gold(A, 50)
        r_ = hz(A, 7, now=m)
        if r_["winner"] == "them":
            break
    check("7p a lord who stakes his whole purse and loses holds 0, not less",
          r_["winner"] == "them" and gold(pid) == 0 and gold(A) == 57,
          f"{r_['winner']} {gold(pid)} {gold(A)}")

    # ---- the route: record, clock, determinism of the envelope ------------
    pin()
    set_gold(pid, 100)
    set_gold(A, 100)
    dice._RECENT.clear()
    c0 = clock()
    h0 = len(main.session_history)
    tot0 = held(pid) + held(A)
    api = trade_api.post_venue_dice(
        trade_api.DiceBody(opponent_cid=A, stake=10, loaded=False))
    check("7q the route plays a game and returns the envelope",
          api.get("ok") and {"throws_you", "throws_them", "winner", "moved",
                             "caught", "reason"} <= set(api)
          and api["caught"] is None and held(pid) + held(A) == tot0, str(api)[:300])
    check("7r the game bills the clock", clock() - c0 >= dice.DICE_MINUTES,
          f"{clock() - c0}")
    check("7s the factual beat entered the room's transcript",
          api.get("recorded") and len(main.session_history) == h0 + 1
          and ("dice" in str(main.session_history[-1][1])),
          str(list(main.session_history)[-1:]))
    check("7t ...and the bystanders' witness book (eyeshot)",
          any("dice" in str(line[1]) for line in
              (main.witnessed_history.get(C) or [])))
    check("7u the narration is plain and second-person",
          (api.get("narration") or "").startswith("You ")
          and "dice" in api["narration"])
    api = trade_api.post_venue_dice(
        trade_api.DiceBody(opponent_cid=B, stake=5, loaded=False))
    check("7v the route declines an empty purse as a 200 envelope",
          api.get("ok") is False and api.get("declined") is True
          and api.get("reason"))

    # ===================================================================
    # 8. Loaded dice — the covert lane
    # ===================================================================
    print("\n--- 8. loaded dice ---")
    pin()
    # unnoticed: the mark feels nothing, no bystander sees
    jm.pickpocket_notice_p = lambda *a, **k: 0.0
    sneak_state.theft_witness_check = lambda *a, **k: None
    wins_ld = wins_ho = 0
    conserved = True
    for m in range(9000, 9060):
        set_gold(pid, 100)
        set_gold(A, 100)
        r_l = hz(A, 5, loaded=True, now=m)
        conserved &= (gold(pid) + gold(A) == 200)
        ok_l = r_l["ok"] and r_l["loaded"] and not r_l["noticed"]
        exp_l = dice.play(dice.game_id(pid, A, m), True)
        ok_l &= r_l["throws_you"] == exp_l["throws_you"]
        wins_ld += r_l["winner"] == "you"
        wins_ho += dice.play(dice.game_id(pid, A, m))["winner"] == "you"
        if not ok_l:
            break
    check("8a unnoticed loaded dice are thrown loaded (the keyed, pipped throws)",
          ok_l)
    check("8b ...and win more than honest dice would have, coin conserved",
          wins_ld > wins_ho and conserved, f"loaded {wins_ld} honest {wins_ho} / 60")
    check("8c ...no catch is queued", sneak_state.peek_pending_challenge() is None)

    # noticed by the MARK: forfeit, theft, confrontation
    jm.pickpocket_notice_p = lambda *a, **k: 1.0
    sneak_state.theft_witness_check = _orig_witness
    sneak_state.clear_pending_challenges()
    set_gold(pid, 100)
    set_gold(A, 100)
    res = hz(A, 25, loaded=True, now=9500)
    check("8d a mark who feels the loading calls the game off",
          res["ok"] and res["noticed"] and res["winner"] == "them"
          and res.get("forfeit") and res["throws_you"] == []
          and res["throws_them"] == [])
    check("8e the stake is FORFEIT to the opponent, coin conserved",
          res["moved"] == 25 and gold(pid) == 75 and gold(A) == 125
          and res["net"] == -25, f"{gold(pid)} {gold(A)} {res['moved']}")
    rec = sneak_state.peek_pending_challenge()
    # Crimes & Punishment C0: a loaded-dice catch is its own kind now, no
    # longer the pickpocket's 'stealing' (the crime it mints is still theft).
    check("8f the catch is queued for the lord, kind cheating, the mark observing",
          rec and rec.get("sneaker") == pid and rec.get("kind") == "cheating"
          and rec.get("observer") == A, str(rec))
    from db import justice_engine as je
    case = je.case_of(conn, f"case_{rec['event_id']}") if rec else None
    # As for any caught pickpocket: a witness who knows the face accuses the
    # lord; one who does not mints the case MOOT (against nobody, on record).
    check("8g the catch is minted as a THEFT case (justice_model CRIMES `theft`), "
          "the mark accusing — the lord if he knew the face, else moot",
          bool(case) and case["crime"] == dice.CRIME == "theft"
          and case["accuser_id"] == A
          and (case["accused_id"] == pid or case["state"] == "moot"),
          str(case)[:200])
    # Crimes & Punishment C3: the catch is a GRIEVANCE until a witness
    # presses it ('moot' when the face was unknown): never on the docket.
    check("8g2 ...and it is an unpressed grievance (or on record against "
          "nobody), not yet before the court",
          bool(case) and case["state"] in ("grievance", "moot"),
          str(case and case["state"]))
    check("8h the narration says who caught the loading, plainly",
          "loaded dice" in res["narration"] and "forfeit" in res["narration"])

    # the route runs the confrontation pass at once (as /api/crime/pickpocket)
    sneak_state.clear_pending_challenges()
    set_gold(pid, 100)
    set_gold(A, 100)
    dice._RECENT.clear()
    main.active_parley_members = set()
    h8 = len(main.session_history)    # for 8l: what the route writes is AFTER this
    p8, a8 = held(pid), held(A)
    api = trade_api.post_venue_dice(
        trade_api.DiceBody(opponent_cid=A, stake=20, loaded=True))
    caught = api.get("caught")
    check("8i the route confronts AT ONCE: `caught` is the witness's entry event",
          api.get("noticed") and isinstance(caught, dict)
          and caught.get("npc_id") == A, str(caught)[:300])
    check("8j ...the queue is spent (no second confrontation at /api/room)",
          sneak_state.peek_pending_challenge() is None)
    check("8k ...the stake went to the other player and the clock moved",
          held(pid) == p8 - 20 and held(A) == a8 + 20 and api["minutes"]
          == dice.DICE_MINUTES)
    # 2026-10-05: this used to read only the LAST transcript line. dice.finish
    # writes the factual line FIRST (dice.record) and the confrontation runs
    # AFTER it (M._resolve_pending_crime_catch, join_open_talk=True) — with a
    # model up the witness speaks, and his line lands behind the factual one.
    # So look for the factual line (the very text the route recorded, its
    # `history_line`) among everything written since the call, not at the tail.
    _lines8 = list(main.session_history)
    if len(_lines8) >= h8:                # a settle may reset the transcript
        _lines8 = _lines8[h8:]
    _fact8 = [ln for ln in _lines8
              if str(ln[1]) == str(api.get("history_line"))]
    print(f"   (8l: {len(_lines8)} line(s) written by the route; "
          f"{len(_lines8) - 1 - (_lines8.index(_fact8[0]) if _fact8 else 0)} "
          f"of them after the factual line)")
    check("8l ...the factual line names the catch, in the transcript",
          api.get("recorded") and bool(api.get("history_line"))
          and bool(_fact8) and "loaded dice" in str(_fact8[0][1]),
          str(_lines8[-3:]))

    # a loaded game against a mark who feels nothing at the glance of a crowd:
    # honest dice are never rolled for notice at all.
    calls = []
    jm.pickpocket_notice_p = lambda *a, **k: (calls.append(1) or 1.0)
    sneak_state.clear_pending_challenges()
    set_gold(pid, 100)
    set_gold(A, 100)
    res = hz(A, 5, loaded=False, now=9800)
    check("8m honest dice never roll a notice and never mint a catch",
          res["ok"] and not res["noticed"] and not calls
          and sneak_state.peek_pending_challenge() is None)
finally:
    jm.pickpocket_notice_p = _orig_notice
    sneak_state.theft_witness_check = _orig_witness
    if _created:
        sys.modules.pop("db.recognition", None)
    elif _orig_sees is not None:
        _R.sees_lord = _orig_sees

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f in FAILED:
        print(f"  {f}")
sys.exit(1 if FAILED else 0)
