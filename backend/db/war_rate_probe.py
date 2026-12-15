"""Realm statecraft, wave 1 -- the AI's war frequency.

A   a realm title (Duke/King) resolves a SEAT COUNTY even though its
    CAPITAL_LOCATION is a Duchy/Kingdom node (which holds no people)
B   after week_step a duke's / king's facade strength = knights*10 + 2 % of
    its seat county's people (the household bug: the seat was always None, so
    the people's share was always 0)
C   the AI's never-declare-below-ratio rule is still meaningful: a duchy a
    fifth of its target's size has a zero declaration chance
D   war_appetite: per-ruler threshold 0.55..1.2 and p_mult 0.3..2.5 by temperament

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe war_rate_probe
"""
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


def main():
    work = tempfile.mkdtemp(prefix="war_rate_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "war_rate_probe"))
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


def run(conn):
    from db import manpower as mp
    from db import finance_military as fm
    from db import war_engine as we
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    mp.ensure_schema(conn)
    st = mp.load_state(conn)
    mp.ensure_all(conn, st)

    # ---- A
    realms = rows("MATCH (t:TitleNode) WHERE t.tier IN ['Duke', 'King'] "
                  "RETURN t.id, t.tier ORDER BY t.id")
    check("A the world has dukes", any(r[1] == "Duke" for r in realms))
    seats = {tid: mp.county_of_title(conn, tid) for tid, _ in realms}
    check("A every realm title resolves a seat county",
          all(seats.values()), str([t for t, s in seats.items() if not s][:3]))
    batch = mp.realm_seat_counties(conn, [t for t, _ in realms])
    check("A the batch resolver agrees with the single read",
          all(batch.get(t) == s for t, s in seats.items()))
    ctype = {r[0]: r[1] for r in rows(
        "MATCH (l:LocationNode) WHERE l.type = 'County' RETURN l.id, l.type")}
    check("A the seat is a County location", all(s in ctype for s in seats.values() if s))

    # ---- B
    mp.week_step(conn, st, 700)
    mp.save_state(conn, st)
    p_top, p_kb, p_tids = mp._player_top_knight_banners(conn)
    bad = []
    for tid, tier in realms:
        seat = seats[tid]
        owns_seat = mp._seat_owned_by_holder(conn, tid, seat)
        folk = 0 if owns_seat else mp.adults_of(st["counties"][seat])
        if tid in p_tids:
            k_banners = p_kb if tid == p_top else 0
        else:
            k_banners = fm.base_retinue_cap(tier) * mp.HOUSEHOLD_KNIGHT_BANNERS
        want = k_banners + mp.tier_retinue_banners(conn, tid, tier) + int(folk * mp.HOUSEHOLD_PEOPLE_SHARE)
        got = rows("MATCH (t:TitleNode {id: $t}) RETURN t.military_strength",
                   {"t": tid})[0][0]
        if int(got) != want:
            bad.append((tid, got, want))
    check("B week_step: household = knight_banners + 2 % of seat adults (unless holding seat)",
          not bad, str(bad[:3]))
    no_seat_dukes = [t for t, k in realms if k == "Duke" and t not in p_tids
                     and not mp._seat_owned_by_holder(conn, t, seats[t])]
    tid = no_seat_dukes[0] if no_seat_dukes else next(
        t for t, k in realms if k == "Duke" and t not in p_tids)
    owns_seat = mp._seat_owned_by_holder(conn, tid, seats[tid])
    folk = mp.adults_of(st["counties"][seats[tid]])
    knights_only = (fm.base_retinue_cap("Duke") * mp.HOUSEHOLD_KNIGHT_BANNERS
                    + mp.tier_retinue_banners(conn, tid, "Duke"))
    got = rows("MATCH (t:TitleNode {id: $t}) RETURN t.military_strength", {"t": tid})[0][0]
    if owns_seat:
        check("B duke holding seat county omits the 2 % seat double-count",
              int(got) == knights_only, f"{got} vs {knights_only}")
    else:
        check("B the duke's household carries the people's share",
              folk * mp.HOUSEHOLD_PEOPLE_SHARE >= 1 and int(got) > knights_only,
              f"{got} vs {knights_only} (+{folk} folk)")
    check("B household_strength (the war chest read) agrees with the facade",
          mp.household_strength(conn, st, tid, "Duke") == int(got))
    # K3 lance banner calibration in manpower
    from db import knights as kn
    cands = [r[0] for r in rows(
        "MATCH (c:Character) WHERE NOT 'Player' IN c.roles "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN c.id ORDER BY c.id LIMIT 2")]
    if len(cands) >= 2:
        k0, sq = cands[0], cands[1]
        prev_k0 = rows("MATCH (x:Character {id: $c}) RETURN x.martial, coalesce(x.lance_men, -1)", {"c": k0})[0]
        prev_sq = rows("MATCH (x:Character {id: $c}) RETURN x.roles, coalesce(x.serves_cid, '')", {"c": sq})[0]
        old_sqs = [r[0] for r in rows("MATCH (s:Character) WHERE s.serves_cid = $m RETURN s.id", {"m": k0})]
        try:
            for osq in old_sqs:
                conn.execute("MATCH (s:Character {id: $c}) SET s.serves_cid = ''", {"c": osq})
            conn.execute("MATCH (s:Character {id: $c}) SET s.roles = ['Squire'], s.serves_cid = $m",
                         {"c": sq, "m": k0})
            conn.execute("MATCH (x:Character {id: $c}) SET x.martial = 10", {"c": k0})
            kn.set_lance_men(conn, k0, 3, why="probe_rate_typ")
            b_typ = mp.knight_banners_of(conn, [k0])
            conn.execute("MATCH (s:Character {id: $c}) SET s.serves_cid = ''", {"c": sq})
            conn.execute("MATCH (x:Character {id: $c}) SET x.martial = 6", {"c": k0})
            kn.set_lance_men(conn, k0, 0, why="probe_rate_grn")
            b_grn = mp.knight_banners_of(conn, [k0])
            conn.execute("MATCH (s:Character {id: $c}) SET s.serves_cid = $m", {"c": sq, "m": k0})
            conn.execute("MATCH (x:Character {id: $c}) SET x.martial = 14", {"c": k0})
            kn.set_lance_men(conn, k0, 4, why="probe_rate_vet")
            b_vet = mp.knight_banners_of(conn, [k0])
            check("B K3 knight_banners_of: typical lance=10, green<10, veteran 4-man>10",
                  mp.LANCE_REF == 7.0 and b_typ == mp.HOUSEHOLD_KNIGHT_BANNERS
                  and b_grn < b_typ and b_vet > b_typ,
                  f"typ={b_typ} grn={b_grn} vet={b_vet}")
        finally:
            for osq in old_sqs:
                conn.execute("MATCH (s:Character {id: $c}) SET s.serves_cid = $m", {"c": osq, "m": k0})
            conn.execute("MATCH (s:Character {id: $c}) SET s.roles = $r, s.serves_cid = $sv",
                         {"c": sq, "r": list(prev_sq[0] or []), "sv": prev_sq[1] or ""})
            if prev_k0[0] is not None:
                conn.execute("MATCH (x:Character {id: $c}) SET x.martial = $m",
                             {"c": k0, "m": int(prev_k0[0])})
            conn.execute("MATCH (x:Character {id: $c}) SET x.lance_men = $n",
                         {"c": k0, "n": int(prev_k0[1])})

    # ---- C
    f = we.MIN_STRENGTH_RATIO
    check("C a hopelessly smaller aggressor has no chance", we.strength_factor(0.2) == 0.0)
    check("C an even match is not a near-zero chance", we.strength_factor(1.0) >= 0.15)
    check("C the factor rises with the ratio and is capped",
          we.strength_factor(0.8) <= we.strength_factor(1.0) <= we.strength_factor(2.0)
          == we.strength_factor(5.0))
    check("C the refusal floor sits below an even match", 0.0 < f < 1.0)

    # ---- D  the appetite: temperament and soldiering spread the threshold
    import itertools
    axes = ("boldness", "compassion", "greed", "honour", "rationality",
            "sociability", "vengefulness", "zeal", "ambition")
    sheets = [dict.fromkeys(axes, 0)]
    for ax, sg in itertools.product(axes, (-100, 100)):
        sheets.append({**dict.fromkeys(axes, 0), ax: sg})
    bold = {**dict.fromkeys(axes, 0), "boldness": 100, "ambition": 100,
            "vengefulness": 100, "compassion": -100, "rationality": -100}
    meek = {**dict.fromkeys(axes, 0), "boldness": -100, "ambition": -100,
            "vengefulness": -100, "compassion": 100, "rationality": 100}
    sheets += [bold, meek]
    outs = [we.war_appetite(v, m) for v in sheets for m in (0, 10, 20)]
    check("D the threshold is never below 0.55 nor above 1.2",
          all(0.55 <= r <= 1.2 for r, _ in outs), str(min(outs)))
    check("D p_mult stays within 0.3..2.5",
          all(0.3 - 1e-9 <= m <= 2.5 + 1e-9 for _, m in outs))
    # Knights II K10: the skill mean is ~8, so the neutral soul's martial is 8.
    check("D a neutral soul sits on the base", we.war_appetite({}, 8) == (f, 1.0))
    rb, mb = we.war_appetite(bold, 20)
    rm, mm = we.war_appetite(meek, 0)
    check("D the extremes reach the bounds",
          rb == 0.55 and rm == 1.2 and mb == 2.5 and abs(mm - 0.3) < 1e-9,
          f"{(rb, mb, rm, mm)}")
    check("D bold-martial: lower threshold, higher multiplier than cautious",
          rb < rm and mb > mm)
    check("D martial alone moves a neutral soul the right way",
          we.war_appetite({}, 20)[0] < we.war_appetite({}, 0)[0]
          and we.war_appetite({}, 20)[1] > we.war_appetite({}, 0)[1])
    check("D strength_factor honours the ruler's own threshold",
          we.strength_factor(0.7, 0.55) > 0.0 and we.strength_factor(0.7, 1.2) == 0.0
          and we.strength_factor(1.0) == we.strength_factor(1.0, f))
    check("D a duke (~0.12 of a king) is below even the boldest threshold",
          0.12 < we.APPETITE_FLOOR_RATIO)
    import inspect
    src = inspect.getsource(we._evaluate_realm)
    check("D the declaration dice key is unchanged",
          'h01(f"war_declare|{atk_top}|{def_top}|{cb_id}|{day_ord}")' in src)


if __name__ == "__main__":
    sys.exit(main())
