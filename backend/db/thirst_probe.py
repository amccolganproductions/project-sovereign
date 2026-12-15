"""THIRST — the vampire's seventh bar (vampire epic, builder B, R1).

What this probe pins:

  * The migration: need_thirst / need_thirst_at are in
    schema.POST_BIRTH_MIGRATIONS and readable on a migrated world.
  * NEEDS stays the six mortal needs; VAMPIRE_NEEDS is ("thirst",) beside
    it, and THIRST_FORCE is 10.
  * A MORTAL: thirst_level is None, feed() is None, read() still returns
    exactly the six bars, and challenge._in_good_fettle answers exactly as it
    did (it loops over NEEDS alone).
  * A VAMPIRE: thirst decays full -> empty in ~336 h on the lazy law; a
    never-anchored bar reads flat; a dark vampire's bar is FROZEN (banked on
    deactivate, re-anchored on activate); feed / set_thirst clamp 0..100 and
    feed takes a negative delta.
  * daily_pass: a vampire at thirst 0 loses health as a starving soul does
    (3), once per day, through the same cursor; a mortal never does.
  * The player's needs payload carries `thirst` only for a vampire lord, and
    his editor names "Parched" once the thirst is under the force line; the
    HUD's player dict says is_vampire for the player alone.

The vampire test is done by writing the "Vampire" token into hidden_traits
directly (db/vampire.make_vampire is builder C's, and may not exist yet).
NO_LLM; runs on a pristine world copy.
"""
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import drama_engine as de
from db import needs
from db import probe_harness as ph
from db import schema as _schema
from db import soul as _soul

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}" + (f" — {detail}" if detail else ""))


def _hidden(conn, cid):
    r = ph.rows(conn, "MATCH (c:Character {id: $id}) RETURN c.hidden_traits",
                {"id": cid})
    return list((r[0][0] if r else None) or [])


def _set_hidden(conn, cid, traits):
    conn.execute("MATCH (c:Character {id: $id}) SET c.hidden_traits = $h",
                 {"id": cid, "h": list(traits)})


def _make_vampire(conn, cid):
    h = _hidden(conn, cid)
    if "Vampire" not in h:
        _set_hidden(conn, cid, h + ["Vampire"])


def _unmake_vampire(conn, cid):
    _set_hidden(conn, cid, [t for t in _hidden(conn, cid) if t != "Vampire"])


def _health(conn, cid):
    return ph.rows(conn, "MATCH (c:Character {id: $id}) RETURN "
                         "coalesce(c.health, 60)", {"id": cid})[0][0]


# ===========================================================================
# HALF 1: constants and pure maths
# ===========================================================================
def run_half_1():
    print("\n--- HALF 1: constants & pure maths " + "-" * 40)
    check("NEEDS is the active lazy mortal bar ('energy',)",
          needs.NEEDS == ("energy",), f"got {needs.NEEDS}")
    check("VITALS is ('health', 'energy', 'stress', 'piety')",
          needs.VITALS == ("health", "energy", "stress", "piety"),
          f"got {needs.VITALS}")
    check("VAMPIRE_NEEDS is ('thirst',)", needs.VAMPIRE_NEEDS == ("thirst",))
    check("THIRST_FULL_HOURS is 720 (30 days) and THIRST_DANGER_AT is 25",
          needs.THIRST_FULL_HOURS == 720 and needs.THIRST_HOURS == 720
          and needs.THIRST_DANGER_AT == 25,
          f"full={needs.THIRST_FULL_HOURS}, danger={needs.THIRST_DANGER_AT}")
    check("THIRST_FORCE is 10", needs.THIRST_FORCE == 10)
    check("thirst is in none of the mortal tables",
          "thirst" not in needs.BANDS and "thirst" not in needs.NEED_TRAITS
          and "thirst" not in needs.LEAGUE_FORCE
          and "thirst" not in needs.BASE_RATE)
    stmts = " ".join(_schema.POST_BIRTH_MIGRATIONS)
    check("POST_BIRTH_MIGRATIONS declares need_thirst with a DEFAULT",
          "ADD need_thirst INT64 DEFAULT" in stmts)
    check("POST_BIRTH_MIGRATIONS declares need_thirst_at with a DEFAULT",
          "ADD need_thirst_at INT64 DEFAULT" in stmts)

    check("is_vampire_traits: the token answers",
          needs.is_vampire_traits(["Adulterer", "Vampire"]) is True
          and needs.is_vampire_traits(["Adulterer"]) is False
          and needs.is_vampire_traits(None) is False)

    # Pure reads through the row form.
    half_h = needs.THIRST_HOURS // 2
    full_h = needs.THIRST_HOURS
    almost_h = needs.THIRST_HOURS - max(2, needs.THIRST_HOURS // 90)
    row = {"hidden_traits": ["Vampire"], "need_thirst": 100,
           "need_thirst_at": 1000, "needs_live": True}
    t_half = needs.thirst_level(row, "x", 1000 + half_h * 60)
    t_full = needs.thirst_level(row, "x", 1000 + full_h * 60)
    t_almost = needs.thirst_level(row, "x", 1000 + almost_h * 60)
    check(f"thirst: half-empty at {half_h} h", t_half == 50, f"got {t_half}")
    check(f"thirst: empty at {full_h} h", t_full == 0, f"got {t_full}")
    check(f"thirst: not yet empty at {almost_h} h", t_almost is not None and 0 < t_almost <= 2,
          f"got {t_almost}")
    check("thirst: a mortal row reads None",
          needs.thirst_level(dict(row, hidden_traits=["Adulterer"]), "x",
                             5000) is None)
    check("thirst: a never-anchored bar reads flat (no decay since minute 0)",
          needs.thirst_level(dict(row, need_thirst_at=0), "x", 10 ** 8) == 100)
    check("thirst: anchored bar drains honestly even when needs_live=False (decoupled)",
          needs.thirst_level(dict(row, needs_live=False), "x",
                             1000 + full_h * 60) == 0)
    b_sat, b_th, b_par, b_rav = [fl for _, fl in needs.THIRST_BANDS]
    band_edges = (100, b_sat, b_sat - 1, b_th, b_th - 1, b_par, b_par - 1, b_rav)
    check("thirst_band edges",
          [needs.thirst_band(v) for v in band_edges]
          == ["sated", "sated", "thirsting", "thirsting", "parched",
              "parched", "ravenous", "ravenous"],
          f"got {[needs.thirst_band(v) for v in band_edges]}")
    check("thirst_band / thirst_words are None for a mortal",
          needs.thirst_band(None) is None and needs.thirst_words(None) is None)
    check("the sated band says nothing", needs.thirst_words(90) == "")


# ===========================================================================
# HALF 2: database
# ===========================================================================
def run_half_2(conn):
    print("\n--- HALF 2: database " + "-" * 54)
    base_t = int(de.now_abs(conn) or (389100 * 1440 + 8 * 60))

    cols = ph.rows(conn, "MATCH (c:Character) RETURN coalesce(c.need_thirst, -1), "
                         "coalesce(c.need_thirst_at, -1) ORDER BY c.id LIMIT 1")
    check("migrated world: thirst columns read with their defaults",
          bool(cols) and cols[0][0] == 100 and cols[0][1] == 0,
          f"got {cols}")

    pid = ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                        "RETURN c.id ORDER BY c.id")[0][0]
    written = []
    for cid, is_ph, s_raw in ph.rows(
            conn, "MATCH (c:Character) RETURN c.id, "
                  "coalesce(c.is_placeholder, false), c.soul ORDER BY c.id"):
        if cid == pid or is_ph or not _soul.has_soul({"soul": s_raw}):
            continue
        if needs._is_child(needs.sheet_for(conn, cid, base_t)):
            continue
        if "Vampire" in _hidden(conn, cid):
            continue
        written.append(cid)
        if len(written) >= 2:
            break
    check("found two written mortal adults", len(written) >= 2,
          f"found {len(written)}")
    if len(written) < 2:
        return
    mortal, vamp = written

    # --- a mortal
    needs.activate(conn, mortal, base_t)
    lv = needs.read(conn, mortal, base_t)
    check("mortal: read() returns exactly the six bars",
          isinstance(lv, dict) and set(lv) == set(needs.NEEDS), f"got {lv}")
    check("mortal: thirst_level is None",
          needs.thirst_level(conn, mortal, base_t) is None)
    check("mortal: feed() is None and writes nothing",
          needs.feed(conn, mortal, 40, base_t) is None)
    from db import challenge as _ch
    full = {k: 100 for k in needs.NEEDS}
    check("fettle: six full bars are good fettle (thirst never asked)",
          _ch._in_good_fettle(full) is True)
    check("fettle: a thirst key changes nothing",
          _ch._in_good_fettle(dict(full, thirst=0)) is True)

    # --- a vampire
    _make_vampire(conn, vamp)
    needs.activate(conn, vamp, base_t)
    check("vampire: a never-anchored bar is started at activation",
          ph.rows(conn, "MATCH (c:Character {id: $id}) RETURN c.need_thirst_at",
                  {"id": vamp})[0][0] == base_t)
    check("vampire: read() still returns exactly the six bars",
          set(needs.read(conn, vamp, base_t) or {}) == set(needs.NEEDS))
    half_h = needs.THIRST_HOURS // 2
    full_h = needs.THIRST_HOURS
    quarter_h = needs.THIRST_HOURS // 4
    step_h = needs.THIRST_HOURS // 6
    dark_gap_h = step_h * 3

    needs.set_thirst(conn, vamp, 100, base_t)
    t0 = needs.thirst_level(conn, vamp, base_t)
    t_half = needs.thirst_level(conn, vamp, base_t + half_h * 60)
    t_full = needs.thirst_level(conn, vamp, base_t + full_h * 60)
    check("vampire: full at the set", t0 == 100, f"got {t0}")
    check(f"vampire: ~half at {half_h} h", t_half == 50, f"got {t_half}")
    check(f"vampire: empty at {full_h} h", t_full == 0, f"got {t_full}")

    # clamps
    check("set_thirst clamps high", needs.set_thirst(conn, vamp, 150, base_t)
          and needs.thirst_level(conn, vamp, base_t) == 100)
    check("set_thirst clamps low", needs.set_thirst(conn, vamp, -20, base_t)
          and needs.thirst_level(conn, vamp, base_t) == 0)
    needs.set_thirst(conn, vamp, 50, base_t)
    check("feed +30 -> 80", needs.feed(conn, vamp, 30, base_t) == 80)
    check("feed +500 clamps at 100", needs.feed(conn, vamp, 500, base_t) == 100)
    check("feed -40 (a drained vampire) -> 60",
          needs.feed(conn, vamp, -40, base_t) == 60)
    check("feed -500 clamps at 0", needs.feed(conn, vamp, -500, base_t) == 0)
    needs.set_thirst(conn, vamp, 100, base_t)
    fed_later = needs.feed(conn, vamp, 10, base_t + half_h * 60)
    check(f"feed re-anchors: 50 at {half_h} h, +10 -> 60, and runs on from there",
          fed_later == 60
          and needs.thirst_level(conn, vamp, base_t + (half_h + quarter_h) * 60) == 35,
          f"fed={fed_later}, {quarter_h}h later="
          f"{needs.thirst_level(conn, vamp, base_t + (half_h + quarter_h) * 60)}")

    # decoupled from needs_live: deactivate banks value, clock keeps draining honestly
    needs.set_thirst(conn, vamp, 100, base_t)
    needs.deactivate(conn, vamp, base_t + step_h * 60)
    banked = needs.thirst_level(conn, vamp, base_t + step_h * 60)
    drained = needs.thirst_level(conn, vamp, base_t + (step_h + dark_gap_h) * 60)
    check("dark vampire: banked at the deactivation (~83)", banked == 83,
          f"got {banked}")
    check("dark vampire: thirst keeps draining while off-league (decoupled)",
          drained == 33,
          f"banked={banked}, {dark_gap_h}h later={drained}")
    needs.activate(conn, vamp, base_t + (step_h + dark_gap_h) * 60)
    back = needs.thirst_level(conn, vamp, base_t + (step_h + dark_gap_h + step_h) * 60)
    check("re-activated vampire: elapsed thirst is preserved, not erased",
          back == 16, f"got {back}, banked {banked}")

    # --- daily pass: thirst 0 costs health, once per day
    # daily_pass reads the world's own clock (de.now_abs): stamp the bars at
    # that minute, as needs_probe does.
    real_now = base_t
    needs.set_level(conn, vamp, real_now, hunger=100, energy=100)
    needs.set_level(conn, mortal, real_now, hunger=100, energy=100)
    needs.set_thirst(conn, vamp, 0, real_now)
    # the mortal's inert column at 0 too: it must still cost nothing
    conn.execute("MATCH (c:Character {id: $id}) SET c.need_thirst = 0, "
                 "c.need_thirst_at = $t", {"id": mortal, "t": real_now})
    d_ord = int(real_now) // 1440
    conn.execute("MATCH (g:GameState) SET g.needs_pass_day = $d",
                 {"d": d_ord - 1})
    needs._PASS_ORD = None
    hv, hm = _health(conn, vamp), _health(conn, mortal)
    needs.daily_pass(conn, d_ord)
    check("daily_pass: a vampire at thirst 0 loses 3 health",
          _health(conn, vamp) == max(0, hv - 3),
          f"{hv} -> {_health(conn, vamp)}")
    check("daily_pass: a mortal's inert thirst column costs nothing",
          _health(conn, mortal) == hm, f"{hm} -> {_health(conn, mortal)}")
    needs.daily_pass(conn, d_ord)
    check("daily_pass: the thirst is charged once per day",
          _health(conn, vamp) == max(0, hv - 3))

    # --- the player's payload
    import player_needs as pn
    needs.activate_player(conn, pid, real_now)
    _unmake_vampire(conn, pid)
    conn.execute("MATCH (c:Character {id: $id}) SET c.temp_traits = '[]', "
                 "c.stress = 10, c.body_check_flags = ''", {"id": pid})
    needs.set_level(conn, pid, real_now, hunger=90, energy=90, social=70,
                    ease=70, love=70, purpose=70)
    p = pn.payload(conn)
    check("payload: a mortal lord carries the 4 vitals and no thirst",
          isinstance(p, dict) and "thirst" not in p["levels"]
          and "thirst" not in p["bands"]
          and set(p["levels"]) == set(needs.VITALS),
          f"got {p.get('levels') if isinstance(p, dict) else p}")

    _make_vampire(conn, pid)
    needs.set_thirst(conn, pid, 80, real_now)
    p = pn.payload(conn)
    check("payload: a vampire lord carries the 4 vitals plus thirst and its band",
          isinstance(p, dict) and p["levels"].get("thirst") is not None
          and p["bands"].get("thirst") == "sated"
          and set(p["levels"]) == set(needs.VITALS) | {"thirst"},
          f"got {p.get('levels') if isinstance(p, dict) else p}")
    check("payload: a sated vampire's editor is asleep",
          isinstance(p, dict) and "Parched" not in p["editor_cards"])
    needs.set_thirst(conn, pid, 20, real_now)
    p = pn.payload(conn)
    check("payload: a parched vampire lord's editor names Parched",
          isinstance(p, dict) and p["bands"].get("thirst") == "parched"
          and p["editor_active"] is True and "Parched" in p["editor_cards"],
          f"got {p}")

    import line_editor as le
    cond = le.condition_of(conn, {"id": pid, "stress": 10}, real_now)
    check("line_editor: records the thirst band and turns on",
          cond.get("thirst_band") == "parched" and "Parched" in cond["strong"],
          f"got {cond}")
    block = le._user_block("well met", cond, {"id": pid}, "parley", [])
    check("line_editor: the thirst note rides the user message",
          le._THIRST_STATE_NOTE in block and "PARCHED" in block)

    # --- the HUD's player dict: is_vampire, for the player alone
    try:
        import player_api as pa
        pa.configure(conn)
        hud = pa.player_hud()
        check("HUD: a vampire lord's player dict says is_vampire",
              hud["player"].get("is_vampire") is True, f"got {hud['player']}")
        check("HUD: the hud's needs carry thirst for him",
              (hud.get("needs") or {}).get("levels", {}).get("thirst")
              is not None)
        _unmake_vampire(conn, pid)
        hud = pa.player_hud()
        check("HUD: a mortal lord's player dict says is_vampire false",
              hud["player"].get("is_vampire") is False)
        check("HUD: a mortal lord's needs carry no thirst",
              "thirst" not in (hud.get("needs") or {}).get("levels", {}))
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("HUD: player_hud runs offline", False, str(e))

    cond = le.condition_of(conn, {"id": pid, "stress": 10}, real_now)
    check("line_editor: a mortal lord has no thirst band",
          cond.get("thirst_band") is None and "Parched" not in cond["strong"])


# ===========================================================================
# Main
# ===========================================================================
def main():
    run_half_1()

    work = tempfile.mkdtemp(prefix="thirst_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "thirst_probe"))
            ph.assert_single_identity()
            try:
                conn.execute("ALTER TABLE GameState ADD needs_pass_day INT64 "
                             "DEFAULT 0")
            except Exception:
                pass  # a booted world already has it
            run_half_2(conn)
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
