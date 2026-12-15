"""Condition cards on the dice, and the drag they put on the lord's feet.

The needs epic gave every soul six bars and a handful of temporary CONDITION
cards (Drunk, Tipsy, Exhausted, and the needs-derived Hungry / Lonely /
Restless / Frustrated / Aimless). This probe pins the two places those cards
now reach out and touch a MECHANIC:

  * challenge.roll_challenge — a second, separate ledger of modifiers
    (`_mod_condition`), itemised on the returned `breakdown`. The cards are
    deliberately NOT folded into `_has()`: _mod_sneak's own 'drunk' needle
    matches the PERMANENT trait Drunkard, and folding would both double-charge
    the actor and invert the drunk-TARGET bonus. Check 2 is that guarantee.
  * move_engine.move_player — a drunk or spent lord walks it half again as
    slow. Player only.

And two things that must NOT have moved:

  * THE CHILD GUARD still aborts a seduction on a soul aged <= 15 before any
    condition query is paid for, with no breakdown on the verdict (check 4).
  * The d100 is still a deterministic hash, not a random draw (check 5).

NO_LLM. Runs on a pristine world copy:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe player_dice_probe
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

from db import challenge as chal
from db import drama_engine as de
from db import needs
from db import probe_harness as ph
from db import soul as _soul
from db import temp_traits_engine as tte

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    if cond:
        PASSED.append(name)
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}" + (f" - {detail}" if detail else ""))


def _part(res, name):
    """The single breakdown entry with this name, or None."""
    hits = [p for p in (res.get("breakdown") or []) if p.get("name") == name]
    return hits[0] if len(hits) == 1 else None


def _sheet(conn, cid):
    """The actor/target dict roll_challenge expects - the same shape the
    idle engine builds at its own roll site."""
    row = ph.rows(conn,
                  "MATCH (c:Character {id: $id}) RETURN c.id, c.name, "
                  "coalesce(c.visible_traits, []), "
                  "coalesce(c.hidden_traits, []), "
                  "coalesce(c.physical_traits, []), coalesce(c.health, 60), "
                  "coalesce(c.stress, 30), coalesce(c.military_strength, 0)",
                  {"id": cid})
    if not row:
        return None
    r = row[0]
    return {"id": r[0], "name": r[1], "visible_traits": list(r[2] or []),
            "hidden_traits": list(r[3] or []),
            "physical_traits": list(r[4] or []),
            "health": r[5], "stress": r[6], "military_strength": r[7],
            "age": 30}


def _clear(conn, cid):
    """No cards, no bars - the clean baseline every delta is measured from."""
    conn.execute("MATCH (c:Character {id: $id}) SET c.temp_traits = '[]', "
                 "c.last_drink_min = 0, c.needs_live = false", {"id": cid})


def run(conn):
    base_t = de.now_abs(conn) or (389100 * 1440 + 8 * 60)

    # Two written adults: the one who tries, and the one who resists.
    adults = []
    for cid, is_ph, s_raw in ph.rows(
            conn, "MATCH (c:Character) RETURN c.id, "
                  "coalesce(c.is_placeholder, false), c.soul ORDER BY c.id"):
        if is_ph or not _soul.has_soul({"soul": s_raw}):
            continue
        sh = needs.sheet_for(conn, cid, base_t)
        if not needs._is_child(sh):
            adults.append(cid)
        if len(adults) >= 2:
            break
    check("found two written adult souls", len(adults) >= 2,
          f"found {len(adults)}")
    if len(adults) < 2:
        return
    a_cid, t_cid = adults[0], adults[1]
    tte.ensure_temp_traits_schema(conn)
    _clear(conn, a_cid)
    _clear(conn, t_cid)

    actor = _sheet(conn, a_cid)
    target = _sheet(conn, t_cid)
    check("actor and target sheets built",
          actor is not None and target is not None)
    if not actor or not target:
        return

    def roll(ctype, salt="probe", tgt=target):
        return chal.roll_challenge(conn, actor, tgt, ctype, "average",
                                   ctx={"now_abs": base_t, "salt": salt,
                                        "apply": False})

    # ---- 1. actor Drunk on a persuasion: -10, itemised ------------------
    clean_p = roll("persuasion", salt="p1")
    check("clean roll carries a breakdown list",
          isinstance(clean_p.get("breakdown"), list),
          f"got {type(clean_p.get('breakdown'))}")
    check("clean roll shows no condition card",
          not any(p["name"] in ("drunk", "tipsy", "exhausted", "hungry",
                                "in good fettle")
                  for p in clean_p.get("breakdown") or []),
          f"got {clean_p.get('breakdown')}")

    tte.add_temp_trait(conn, a_cid, "Drunk", 180, base_t)
    drunk_p = roll("persuasion", salt="p1")
    p = _part(drunk_p, "drunk")
    check("persuasion: one breakdown entry named 'drunk'", p is not None,
          f"got {drunk_p.get('breakdown')}")
    check("persuasion: drunk is -10", p is not None and p["mod"] == -10,
          f"got {p}")
    check("persuasion: total mod is exactly 10 lower than clean",
          drunk_p["mod"] == clean_p["mod"] - 10,
          f"clean={clean_p['mod']} drunk={drunk_p['mod']}")

    # ---- 2. sneak: -14, and the _mod_sneak needle did NOT also fire -----
    _clear(conn, a_cid)
    clean_s = roll("sneak", salt="s1")
    check("actor carries no permanent trait matching the sneak 'drunk' needle",
          "drunk" not in chal._traits(actor),
          f"traits={chal._traits(actor)}")
    tte.add_temp_trait(conn, a_cid, "Drunk", 180, base_t)
    drunk_s = roll("sneak", salt="s1")
    ps = _part(drunk_s, "drunk")
    check("sneak: drunk is -14", ps is not None and ps["mod"] == -14,
          f"got {ps}")
    check("sneak: total delta is exactly -14 (no double-dip through _has)",
          drunk_s["mod"] == clean_s["mod"] - 14,
          f"clean={clean_s['mod']} drunk={drunk_s['mod']}")
    check("sneak: the base '<ctype> traits' entry is unchanged by the card",
          (_part(clean_s, "sneak traits") or {}).get("mod")
          == (_part(drunk_s, "sneak traits") or {}).get("mod"),
          f"clean={_part(clean_s, 'sneak traits')} "
          f"drunk={_part(drunk_s, 'sneak traits')}")

    # ---- 3. TARGET Drunk on a deception: actor +6 -----------------------
    _clear(conn, a_cid)
    _clear(conn, t_cid)
    clean_d = roll("deception", salt="d1")
    tte.add_temp_trait(conn, t_cid, "Drunk", 180, base_t)
    tgt_d = roll("deception", salt="d1")
    pt = _part(tgt_d, "target drunk")
    check("deception: one breakdown entry named 'target drunk' at +6",
          pt is not None and pt["mod"] == 6, f"got {tgt_d.get('breakdown')}")
    check("deception: total mod is exactly 6 higher than clean",
          tgt_d["mod"] == clean_d["mod"] + 6,
          f"clean={clean_d['mod']} tgt_drunk={tgt_d['mod']}")
    _clear(conn, t_cid)

    # ---- 4. THE CHILD GUARD: no dice, no breakdown, no condition mod ----
    # Both bodies are loaded with drink on purpose: if the condition code
    # ever runs above the guard, `mod` stops being 0 and this fails.
    tte.add_temp_trait(conn, a_cid, "Drunk", 180, base_t)
    tte.add_temp_trait(conn, t_cid, "Drunk", 180, base_t)
    child = dict(target)
    child["age"] = 12
    cg = chal.roll_challenge(conn, actor, child, "seduction", "average",
                             ctx={"now_abs": base_t, "salt": "cg",
                                  "apply": False})
    check("child guard: seduction on a 12-year-old never rolls",
          cg.get("child_guard") is True and cg.get("roll") is None
          and cg.get("dc") is None, f"got {cg}")
    check("child guard: verdict pins at nigh_impossible / full_failure",
          cg.get("tier") == "nigh_impossible"
          and cg.get("band") == "full_failure", f"got {cg.get('tier')}")
    check("child guard: no breakdown key on the pinned verdict",
          "breakdown" not in cg, f"got {sorted(cg.keys())}")
    check("child guard: mod stays 0 - the condition read never ran",
          cg.get("mod") == 0, f"got {cg.get('mod')}")
    _clear(conn, a_cid)
    _clear(conn, t_cid)

    # ---- 5. the d100 is a hash, not a draw -------------------------------
    r_a = roll("intimidation", salt="det")
    r_b = roll("intimidation", salt="det")
    check("d100 is identical for identical inputs",
          r_a["roll"] == r_b["roll"] and r_a["mod"] == r_b["mod"]
          and r_a["total"] == r_b["total"],
          f"{r_a['roll']}/{r_a['total']} vs {r_b['roll']}/{r_b['total']}")

    # ---- 6. in good fettle: strong M1 vitals (health>=70, stress<=30, energy>=50) AND no card ----
    # M1 vitals (2026-12-07): retired the 5 Sims bars (hunger/social/ease/love/purpose);
    # challenge._in_good_fettle now checks health >= 70, stress <= 30, energy >= 50.
    _clear(conn, a_cid)
    live = needs.activate(conn, a_cid, base_t)
    check("actor's bars activate", live is True, f"got {live}")
    orig_health, orig_stress = actor["health"], actor["stress"]
    actor["health"], actor["stress"] = 100, 10
    needs.set_level(conn, a_cid, base_t, energy=100)
    lv = needs.read(conn, a_cid, base_t)
    check("energy bar reads in its top band",
          lv is not None and (lv.get("energy") or 0) >= needs.BANDS["energy"][0][1], f"got {lv}")
    fettle = roll("persuasion", salt="f1")
    pf = _part(fettle, "in good fettle")
    check("in good fettle: +3 when vitals are strong and no card is held",
          pf is not None and pf["mod"] == 3,
          f"got {fettle.get('breakdown')}")

    needs.set_level(conn, a_cid, base_t, energy=40)
    sagged = roll("persuasion", salt="f1")
    check("in good fettle: gone the moment energy falls below 50",
          _part(sagged, "in good fettle") is None,
          f"got {sagged.get('breakdown')}")

    needs.set_level(conn, a_cid, base_t, energy=100)
    actor["stress"] = 45
    strained = roll("persuasion", salt="f1")
    check("in good fettle: gone the moment stress rises above 30",
          _part(strained, "in good fettle") is None,
          f"got {strained.get('breakdown')}")

    actor["stress"] = 10
    tte.add_temp_trait(conn, a_cid, "Tipsy", 180, base_t)
    carded = roll("persuasion", salt="f1")
    check("in good fettle: gone the moment a card is held, vitals or no vitals",
          _part(carded, "in good fettle") is None
          and (_part(carded, "tipsy") or {}).get("mod") == 3,
          f"got {carded.get('breakdown')}")
    actor["health"], actor["stress"] = orig_health, orig_stress
    _clear(conn, a_cid)

    run_move(conn, base_t)


# ===========================================================================
# 7. move_engine - the drunk lord's slower feet
# ===========================================================================
def run_move(conn, base_t):
    import move_engine

    locs = {}
    move_engine.configure(conn, lambda: locs)
    pid = move_engine.player_id()
    check("player id resolved", bool(pid), f"got {pid}")
    if not pid:
        return

    chain = []
    for (fid,) in ph.rows(conn, "MATCH (f:LocationNode) "
                                "WHERE f.type = 'Fortification' "
                                "RETURN f.id ORDER BY f.id"):
        chain = ph.fort_room_chain(conn, fid, want=3) or []
        if len(chain) >= 2:
            break
    check("found a room chain to walk", len(chain) >= 2, f"chain={chain}")
    if len(chain) < 2:
        return

    def walk(a, b):
        """One crossing, clean of the schedule and the parley hook, and the
        minutes it charged."""
        locs[pid] = a
        ph.set_clock(conn, base_t % 1440)
        try:
            from db.pose_store import get_pose, set_pose
            _p = get_pose(conn, pid) or {}
            _p["walk_carry_m"] = 0.0
            set_pose(conn, pid, _p)
        except Exception as exc:
            print(f"[probe] carry reset skipped: {exc}")
        res = move_engine.move_player(b, charge_minutes=True,
                                      run_schedule=False, run_parley=False,
                                      lock="ignore", validate_reach=False)
        return int(res.get("minutes") or 0)

    _clear(conn, pid)
    clean_min = walk(chain[0], chain[1])
    check("a clean crossing charges at least a minute", clean_min >= 1,
          f"got {clean_min}")

    tte.add_temp_trait(conn, pid, "Drunk", 180, de.now_abs(conn) or base_t)
    drunk_min = walk(chain[0], chain[1])
    want = int(-(-clean_min * 3 // 2))
    check("Drunk: the same crossing costs x1.5 rounded up",
          drunk_min == want,
          f"clean={clean_min} drunk={drunk_min} want={want}")

    _clear(conn, pid)
    tte.add_temp_trait(conn, pid, "Exhausted", 180, de.now_abs(conn) or base_t)
    spent_min = walk(chain[0], chain[1])
    check("Exhausted: the same crossing costs x1.5 rounded up",
          spent_min == want,
          f"clean={clean_min} spent={spent_min} want={want}")

    _clear(conn, pid)
    again_min = walk(chain[0], chain[1])
    check("sober and rested again: the crossing is back to its clean cost",
          again_min == clean_min, f"clean={clean_min} again={again_min}")


def main():
    work = tempfile.mkdtemp(prefix="player_dice_probe_")
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src,
                                                    "player_dice_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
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
