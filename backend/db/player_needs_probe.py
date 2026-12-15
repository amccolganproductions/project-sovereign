"""The lord's persistent vitals offline probe (Milestone 1).

Covers what is true of the PLAYER and nobody else:
  * Private hour arithmetic (deed_engine.release_fill_for)
  * player_cid(conn) resolution & activate_player() idempotence
  * Energy decay on the lord's own sheet rate
  * drink(): rolling 3-hour drink_cups tally, Tipsy at 2, Drunk at 4, 181m reset,
    Drunkard (3, 6) thresholds, Calm-Tide cup comfort
  * player_body_check() retired: returns ([], None), no forced collapse/faint popup
  * sleep_fill() + reanchor_energy() overnight wake arithmetic
  * schedule_pass() excludes the player
  * Road helpers: supper comfort/energy, night wake credit, hard-day toll
  * payload() / snapshot() exact vitals HUD contract (health, energy, stress, piety
    + conditional vampire thirst, cards incl. Excommunicated & Lustful 7-day
    Frustrated, editor_active / editor_cards, forced=None, attach/fold_events)

NO_LLM only; runs on a pristine world copy.
"""
import datetime
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import affect  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import needs  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import temp_traits_engine as tte  # noqa: E402

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}" + (f" — {detail}" if detail else ""))


def _stored(conn, cid):
    row = ph.rows(conn,
                  "MATCH (c:Character {id: $id}) RETURN "
                  "coalesce(c.need_energy, 70), coalesce(c.need_energy_at, 0), "
                  "coalesce(c.last_meal_min, 0)", {"id": cid})
    return tuple(row[0]) if row else None


def _set_abs_clock(conn, abs_min):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": datetime.date.fromordinal(int(abs_min) // 1440),
                  "t": int(abs_min) % 1440})


def _cards(conn, cid, t):
    return {x.get("trait") for x in (tte.get_active_temp_traits(conn, cid, t) or [])}


# ===========================================================================
# HALF 1: the private hour's arithmetic — pure sums, no DB
# ===========================================================================
def run_half_1_private_hour():
    print("\n--- HALF 1: the private hour's arithmetic " + "-" * 33)
    import deed_engine

    check("under half the hour is worth nothing",
          deed_engine.release_fill_for(20) == (0, 0, False))
    check("a knock at minute five leaves him nothing",
          deed_engine.release_fill_for(5) == (0, 0, False))
    check("half an hour is half the fill and clears nothing",
          deed_engine.release_fill_for(30) == (15, -4, False))
    check("the whole hour pays in full and clears Frustrated",
          deed_engine.release_fill_for(60) == (30, -8, True))
    check("the fill is pro-rated, not banded",
          deed_engine.release_fill_for(45) == (22, -6, False))
    check("garbled elapsed costs nothing and raises nothing",
          deed_engine.release_fill_for(None) == (0, 0, False)
          and deed_engine.release_fill_for(-10) == (0, 0, False))


# ===========================================================================
# HALF 2: the player's vitals on a real world
# ===========================================================================
def run_half_2_database(conn):
    print("\n--- HALF 2: the lord's persistent vitals " + "-" * 34)
    import player_needs as pn

    t0 = de.now_abs(conn)
    if not t0:
        t0 = 389100 * 1440 + 8 * 60

    pid = pn.player_cid(conn)
    check("player_cid() resolves", bool(pid), f"got {pid!r}")
    if not pid:
        return

    # --- A1: activation -----------------------------------------------
    conn.execute("MATCH (c:Character {id: $id}) SET c.needs_live = false", {"id": pid})
    check("read() is None before activate_player", needs.read(conn, pid, t0) is None)

    first = needs.activate_player(conn, pid, t0)
    lvls = needs.read(conn, pid, t0)
    check("activate_player() returns True", first is True)
    check("activate_player() deals opening energy=90",
          lvls == {"energy": 90}, f"got {lvls}")
    meal_row = ph.rows(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.last_meal_min, 0)",
                       {"id": pid})
    check("activate_player() stamps last_meal_min",
          int(meal_row[0][0]) == int(t0), f"got {meal_row[0][0]}, want {t0}")

    needs.fill(conn, pid, t0, energy=-30)
    before_idem = needs.read(conn, pid, t0)
    again = needs.activate_player(conn, pid, t0 + 600)
    check("activate_player() is idempotent",
          again is True and needs.read(conn, pid, t0) == before_idem)

    # Energy decays on own sheet's rate over 12h
    needs.set_level(conn, pid, t0, energy=95)
    sheet = needs.sheet_for(conn, pid, t0)
    rate_e = needs.rate("energy", sheet)
    want_e = needs.level(95, t0, t0 + 720, rate_e)
    got_e = needs.read(conn, pid, t0 + 720)["energy"]
    check("energy decays on lord's own sheet rate over 12h",
          got_e == want_e and got_e < 95, f"got {got_e}, want {want_e}")

    # --- A2: the cup (rolling 3h tally + Calm-Tide cup comfort) -------
    affect._comfort_ledger.clear()
    conn.execute("MATCH (c:Character {id: $id}) SET c.drink_cups = 0, "
                 "c.last_drink_min = 0, c.temp_traits = '[]', c.stress = 60", {"id": pid})
    d1 = needs.drink(conn, pid, t0, cups=1)
    s_after_cup = ph.rows(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.stress, 0)",
                          {"id": pid})[0][0]
    check("one cup: tally 1, no card, eases stress via comfort",
          d1["cups"] == 1 and d1["trait"] is None and s_after_cup <= 60,
          f"d1={d1}, stress={s_after_cup}")

    d2 = needs.drink(conn, pid, t0 + 10, cups=1)
    check("two cups inside window mint Tipsy",
          d2["cups"] == 2 and d2["trait"] == "Tipsy" and "Tipsy" in _cards(conn, pid, t0 + 10))

    d4 = needs.drink(conn, pid, t0 + 20, cups=2)
    c4 = _cards(conn, pid, t0 + 20)
    check("four cups mint Drunk and replace Tipsy",
          d4["cups"] == 4 and d4["trait"] == "Drunk" and "Drunk" in c4 and "Tipsy" not in c4,
          f"d4={d4}, cards={c4}")

    d_reset = needs.drink(conn, pid, t0 + 20 + 181, cups=1)
    check("drink tally resets after 181 minutes", d_reset["cups"] == 1, f"got {d_reset}")
    check("Drunkard thresholds remain (3, 6) vs (2, 4)",
          needs.DRINK_STEPS == (2, 4) and needs.DRINK_STEPS_DRUNKARD == (3, 6))

    # --- A3: forced collapse/faint retired ----------------------------
    conn.execute("MATCH (c:Character {id: $id}) SET c.temp_traits = '[]', c.health = 85", {"id": pid})
    needs.set_level(conn, pid, t0, energy=0)
    ev, forced = needs.player_body_check(conn, pid, t0)
    h_now = ph.rows(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.health, 85)", {"id": pid})[0][0]
    check("player_body_check() retired: no forced collapse/faint and no health cost",
          ev == [] and forced is None and h_now == 85, f"ev={ev}, forced={forced}, h={h_now}")

    # --- B2: sleep_fill + reanchor_energy -----------------------------
    needs.set_level(conn, pid, t0, energy=10)
    asked = pn.sleep_fill(conn, 300)
    check("sleep_fill() credits 12 energy/hour",
          asked == 60 and needs.read(conn, pid, t0)["energy"] == 70)
    needs.set_level(conn, pid, t0, energy=95)
    pn.sleep_fill(conn, 600)
    check("sleep_fill() clamps at 100", needs.read(conn, pid, t0)["energy"] == 100)

    wake_at = int(t0) + 480
    needs.set_level(conn, pid, t0, energy=30)
    pn.sleep_fill(conn, 480)
    _set_abs_clock(conn, wake_at)
    carried = pn.reanchor_energy(conn)
    check("8h sleep from 30 + reanchor_energy wakes at 100",
          carried == 100 and needs.read(conn, pid, wake_at)["energy"] == 100)
    _set_abs_clock(conn, int(t0))

    # --- THE LAW: player never enters schedule_pass -------------------
    fort_id = None
    try:
        _pid2, fort_id = ph.world_ids(conn)
    except Exception:
        pass
    if fort_id:
        roster = de._load_roster(conn, fort_id)
        check("schedule roster excludes player", all(m.get("cid") != pid for m in roster))
        needs.set_level(conn, pid, t0, energy=45)
        conn.execute("MATCH (c:Character {id: $id}) SET c.last_meal_min = 0", {"id": pid})
        meal_min = (int(t0) // 1440) * 1440 + needs.MEAL_HOURS[0] * 60 + 30
        before_pass = _stored(conn, pid)
        needs.schedule_pass(conn, fort_id, roster, meal_min, 60)
        check("schedule_pass leaves player untouched",
              before_pass == _stored(conn, pid))

    # --- THE ROAD: supper comfort, night wake energy, hard-day toll ---
    _set_abs_clock(conn, int(t0))
    needs.set_level(conn, pid, t0, energy=50)
    conn.execute("MATCH (c:Character {id: $id}) SET c.last_meal_min = 0", {"id": pid})
    check("road_supper('stores') returns 'stores', bumps energy, stamps meal",
          pn.road_supper(conn, "stores") == "stores"
          and needs.read(conn, pid, t0)["energy"] == 55
          and ph.rows(conn, "MATCH (c:Character {id: $id}) RETURN c.last_meal_min", {"id": pid})[0][0] == int(t0))
    check("road_supper('forage') returns 'forage'", pn.road_supper(conn, "forage") == "forage")

    retire, wake = int(t0), int(t0) + 540
    needs.set_level(conn, pid, retire, energy=30)
    _set_abs_clock(conn, retire)
    jrn = {"provisions": 8, "leg_index": 1}
    pn.road_night(conn, jrn, 540, bed=False)
    check("road_night stamps wake marker",
          isinstance(jrn.get("road_sleep"), dict) and jrn["road_sleep"]["until"] == wake)
    mid = {"state": "riding", "pending": False, "leg_index": 1}
    _set_abs_clock(conn, retire + 60)
    pn.road_pass(conn, jrn, retire, retire + 60, mid)
    check("mid-stride keeps road_sleep marker", isinstance(jrn.get("road_sleep"), dict))
    _set_abs_clock(conn, wake)
    pn.road_pass(conn, jrn, retire + 60, wake, mid)
    check("wake stride credits energy and clears marker",
          needs.read(conn, pid, wake)["energy"] > 30 and "road_sleep" not in jrn)
    _set_abs_clock(conn, int(t0))

    # --- A4: the vitals payload / snapshot contract -------------------
    old_vis = ph.rows(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.visible_traits, [])", {"id": pid})[0][0]
    old_hid = ph.rows(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.hidden_traits, [])", {"id": pid})[0][0]
    conn.execute("MATCH (c:Character {id: $id}) SET c.temp_traits = '[]', "
                 "c.drink_cups = 0, c.last_drink_min = 0, c.health = 90, "
                 "c.stress = 10, c.piety = 65, c.excommunicated = false, "
                 "c.hidden_traits = []", {"id": pid})
    needs.set_level(conn, pid, t0, energy=90)

    p = pn.payload(conn)
    want_keys = {"levels", "bands", "vitals", "cards", "card_meta",
                 "editor_active", "editor_cards", "events", "forced"}
    check("payload() & snapshot() alias share exact 9-key mortal HUD shape",
          pn.snapshot is pn.payload and isinstance(p, dict)
          and set(p.keys()) == want_keys and isinstance(p["card_meta"], dict),
          f"got {sorted(p.keys()) if isinstance(p, dict) else p}")
    check("mortal payload has exact 4 vitals (health, energy, stress, piety) and no thirst",
          set(p["levels"]) == {"health", "energy", "stress", "piety"}
          and set(p["bands"]) == set(p["levels"])
          and set(p["vitals"]) == set(p["levels"])
          and "thirst" not in p["levels"],
          f"levels={p['levels']}")
    check("each vitals[k] has int level, matching band, and qualitative word",
          all(isinstance(p["vitals"][k]["level"], int)
              and p["vitals"][k]["band"] == p["bands"][k]
              and bool(p["vitals"][k]["word"])
              for k in p["vitals"]),
          f"vitals={p['vitals']}")
    check("sound body: forced is None, editor_active is False, piety band is devout",
          p["forced"] is None and p["editor_active"] is False and p["editor_cards"] == []
          and p["bands"]["piety"] == "devout" and p["bands"]["health"] == "hale",
          f"bands={p['bands']}, editor={p['editor_active']}")

    # Drunk + high stress + Excommunicated
    needs.drink(conn, pid, t0, cups=4)
    conn.execute("MATCH (c:Character {id: $id}) SET c.stress = 75, c.excommunicated = true", {"id": pid})
    p2 = pn.payload(conn)
    check("Drunk + stress>=70 turn editor on; Excommunicated surfaces in cards",
          p2["editor_active"] is True
          and "Drunk" in p2["editor_cards"] and "Frayed" in p2["editor_cards"]
          and "Excommunicated" in p2["cards"],
          f"editor={p2['editor_cards']}, cards={p2['cards']}")

    # Vampire lord gets 5th vital `thirst` + Parched editor card
    conn.execute("MATCH (c:Character {id: $id}) SET c.temp_traits = '[]', "
                 "c.stress = 10, c.excommunicated = false, "
                 "c.hidden_traits = ['Vampire']", {"id": pid})
    needs.set_thirst(conn, pid, 20, t0)
    pv = pn.payload(conn)
    check("vampire payload adds 5th vital thirst, Parched editor card, and sky_status",
          set(pv["levels"]) == {"health", "energy", "stress", "piety", "thirst"}
          and pv["bands"]["thirst"] == "parched"
          and "Parched" in pv["editor_cards"] and pv["editor_active"] is True
          and isinstance(pv.get("sky_status"), dict),
          f"bands={pv['bands']}, editor={pv['editor_cards']}, sky={pv.get('sky_status')}")

    # Lustful 7-day Frustrated in player cards
    conn.execute("MATCH (c:Character {id: $id}) SET c.hidden_traits = [], "
                 "c.visible_traits = ['Lustful'], c.last_intimacy_min = 0, "
                 "c.need_love_at = $t", {"id": pid, "t": int(t0)})
    check("Lustful lord not Frustrated on Day 0", "Frustrated" not in _cards(conn, pid, t0))
    check("Lustful lord Frustrated at Day 7+", "Frustrated" in _cards(conn, pid, t0 + 7 * 1440))
    needs.fill(conn, pid, t0 + 7 * 1440, love=30)
    check("Intimacy clears Lustful Frustrated", "Frustrated" not in _cards(conn, pid, t0 + 7 * 1440))

    # Restore traits & test inactive payload / attach / fold_events
    conn.execute("MATCH (c:Character {id: $id}) SET c.visible_traits = $v, "
                 "c.hidden_traits = $h, c.needs_live = false",
                 {"id": pid, "v": list(old_vis or []), "h": list(old_hid or [])})
    check("payload() is None when needs_live is false", pn.payload(conn) is None)
    needs.activate_player(conn, pid, t0)

    resp = pn.attach(conn, {"player_message": "well met"})
    check("attach() attaches vitals dict and leaves absent events untouched when empty",
          isinstance(resp.get("needs"), dict) and resp.get("events") is None)
    pn.fold_events(resp, ["a bell tolls"])
    check("fold_events() creates events list when absent",
          resp.get("events") == ["a bell tolls"])


def main():
    run_half_1_private_hour()

    work = tempfile.mkdtemp(prefix="player_needs_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "player_needs_probe"))
            ph.assert_single_identity()
            from db import schema as _schema
            _schema.ensure_migrations(conn)
            run_half_2_database(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("database execution without crash", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
