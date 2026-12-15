"""Offline probe for Epic C Phase C1 Part 5 — Poison Is Treatable (`db/conditions.py`).

Run via:
  backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe poison_cure_probe
"""
import datetime
import json
import os
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import bodies  # noqa: E402
from db import conditions  # noqa: E402
from db import death_engine  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import lifecycle_engine as lc  # noqa: E402
from db import schema  # noqa: E402
from db import skills  # noqa: E402
from db import temp_traits_engine as tte  # noqa: E402

PASS = 0
FAIL = 0


def check(label: str, cond: bool, detail: str = "") -> bool:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"PASS {label}" + (f" -- {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"FAIL {label}" + (f" -- {detail}" if detail else ""))
    return bool(cond)


def _one(conn, q: str, p: dict | None = None):
    res = conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


def _ensure_fort_room(conn) -> tuple[str, str]:
    row = _one(
        conn,
        "MATCH (f:LocationNode {type: 'Fortification'})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode {type: 'Room'}) "
        "RETURN f.id, r.id ORDER BY f.id, r.id LIMIT 1",
    )
    if row:
        return str(row[0]), str(row[1])

    for lid, lname, ltype in (
        ("pcp_fort", "Probeshire Keep", "Fortification"),
        ("pcp_struct", "Probeshire Hall", "Structure"),
        ("pcp_room", "Probeshire Chamber", "Room"),
    ):
        conn.execute(
            """
            CREATE (:LocationNode {
                id: $id, name: $name, type: $type,
                x: 0.0, y: 0.0, elevation: 0.0, local_x: 0.0, local_y: 0.0,
                width: 10.0, height: 10.0, z_level: 0,
                polygon: '', footprint: '', blob: '',
                visual_buildings: '', visual_roads: ''
            })
            """,
            {"id": lid, "name": lname, "type": ltype},
        )
    conn.execute(
        "MATCH (f:LocationNode {id: 'pcp_fort'}), (b:LocationNode {id: 'pcp_struct'}) "
        "CREATE (f)-[:CONTAINS]->(b)"
    )
    conn.execute(
        "MATCH (b:LocationNode {id: 'pcp_struct'}), (r:LocationNode {id: 'pcp_room'}) "
        "CREATE (b)-[:CONTAINS]->(r)"
    )
    return "pcp_fort", "pcp_room"


def _mint_soul(
    conn,
    cid: str,
    name: str,
    *,
    health: int = 100,
    roles: list[str] | None = None,
    vis_traits: list[str] | None = None,
    room_id: str = "",
    bed_room_id: str = "",
    learning: int | None = None,
) -> str:
    conn.execute(
        """
        CREATE (:Character {
            id: $id, name: $name, gender: 'Female', sexuality: 'Heterosexual',
            dob: $dob, is_noble: false, is_placeholder: false, is_dead: false,
            death_cause: '', health: $h, piety: 0, stress: 0, gold: 0,
            military_strength: 0, voice_profile: '',
            roles: $roles, goals: [], visible_traits: $vt,
            hidden_traits: [], physical_traits: [],
            physique: '', physical_description: '', personality_description: '',
            clothing: '', outfit: '', secret: '', values: [], soul: '',
            outlook: 0, dynasty: '', council_of: '', serves_cid: '',
            temp_traits: '[]', sick_until_day: 0, sick_fate: '',
            pregnant_by: '', last_drink_min: 0, last_intimacy_min: 0
        })
        """,
        {
            "id": cid,
            "name": name,
            "dob": datetime.date(1038, 6, 15),
            "h": int(health),
            "roles": list(roles or ["Courtier"]),
            "vt": list(vis_traits or []),
        },
    )
    if learning is not None:
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.learning = $lrn",
            {"c": cid, "lrn": int(learning)},
        )
    if room_id:
        conn.execute(
            "MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
            "CREATE (c)-[:LOCATED_IN]->(r)",
            {"c": cid, "r": room_id},
        )
    if bed_room_id:
        conn.execute(
            "MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) "
            "CREATE (c)-[:SLEEPS_AT]->(r)",
            {"c": cid, "r": bed_room_id},
        )
    return cid


def _raw_traits(conn, cid: str) -> list[dict]:
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.temp_traits", {"c": cid})
    return json.loads(row[0] or "[]") if row and row[0] else []


def _health_and_mirror(conn, cid: str) -> tuple[int, int, str]:
    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) "
        "RETURN coalesce(c.health, 100), coalesce(c.sick_until_day, 0), coalesce(c.sick_fate, '')",
        {"c": cid},
    )
    return int(row[0]), int(row[1]), str(row[2] or "")


def _dead_state(conn, cid: str) -> tuple[bool, str]:
    row = _one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false), coalesce(c.death_cause, '')",
        {"c": cid},
    )
    return (bool(row[0]), str(row[1] or "")) if row else (False, "")


def _census_for(conn, cids: list[str]) -> dict[str, dict]:
    out = {}
    for cid in cids:
        row = _one(
            conn,
            "MATCH (c:Character {id: $c}) "
            "RETURN c.id, c.name, c.dob, c.gender, coalesce(c.health, 100), "
            "coalesce(c.is_noble, false), coalesce(c.is_placeholder, false), "
            "c.roles, coalesce(c.sick_until_day, 0), coalesce(c.sick_fate, ''), "
            "coalesce(c.visible_traits, []), coalesce(c.hidden_traits, []), "
            "coalesce(c.temp_traits, '[]'), coalesce(c.is_dead, false)",
            {"c": cid},
        )
        if row and not bool(row[13]):
            out[cid] = {
                "cid": row[0],
                "name": row[1],
                "dob": row[2],
                "gender": row[3] or "Female",
                "health": int(row[4]),
                "noble": bool(row[5]),
                "placeholder": bool(row[6]),
                "roles": list(row[7] or []),
                "sick_until": int(row[8]),
                "sick_fate": row[9] or "",
                "visible_traits": list(row[10] or []),
                "hidden_traits": list(row[11] or []),
                "temp_traits": row[12] or "[]",
                "vampire": False,
            }
    return out


class _ForceRng:
    def __init__(self, float_val: float = 0.5, int_val: int = 50):
        self._f = float(float_val)
        self._i = int(int_val)

    def random(self) -> float:
        return self._f

    def randint(self, a: int, b: int) -> int:
        return self._i


def main() -> int:
    if not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
        print(
            "REFUSING to run: SOVEREIGN_PROBE_SRC_DB unset - use run_probes.py "
            "(the live world must never be opened by a probe)."
        )
        return 2

    db_path = Path(os.environ["SOVEREIGN_PROBE_SRC_DB"])
    db = conn = None
    try:
        db = kuzu.Database(str(db_path))
        conn = kuzu.Connection(db)
        schema.ensure_migrations(conn)
        lc.configure(conn)
        tte.ensure_temp_traits_schema(conn)
        conditions.configure(conn)
        skills.ensure_schema(conn)
        de.ensure_schema(conn)
        bodies.configure(conn)
        death_engine.ensure_schema(conn)

        g_row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        today_ord = (
            g_row[0].toordinal()
            if (g_row and g_row[0] and hasattr(g_row[0], "toordinal"))
            else datetime.date(1066, 1, 1).toordinal()
        )
        now_min = today_ord * 1440 + 18 * 60
        _fort_id, room_id = _ensure_fort_room(conn)

        print("=== 1. poison_cure_prob formula, monotonic scaling & bounds ===")
        p_l5 = conditions.poison_cure_prob(5, 3)
        p_l10 = conditions.poison_cure_prob(10, 3)
        p_l18 = conditions.poison_cure_prob(18, 3)
        check(
            "poison_cure_prob scales monotonically with physician learning (5 < 10 < 18)",
            0.0 < p_l5 < p_l10 < p_l18 <= 0.50,
            f"p(5,3)={p_l5:.3f}, p(10,3)={p_l10:.3f}, p(18,3)={p_l18:.3f}",
        )

        p_d1 = conditions.poison_cure_prob(10, 1)
        p_d3 = conditions.poison_cure_prob(10, 3)
        p_d5 = conditions.poison_cure_prob(10, 5)
        check(
            "poison_cure_prob scales monotonically with days_left (1 < 3 < 5)",
            0.0 < p_d1 < p_d3 < p_d5 <= 0.50,
            f"p(10,1)={p_d1:.3f}, p(10,3)={p_d3:.3f}, p(10,5)={p_d5:.3f}",
        )

        check(
            "poison_cure_prob is 0.0 at days_left <= 0",
            conditions.poison_cure_prob(10, 0) == 0.0
            and conditions.poison_cure_prob(18, -2) == 0.0,
            f"p(10,0)={conditions.poison_cure_prob(10, 0)}, p(18,-2)={conditions.poison_cure_prob(18, -2)}",
        )

        check(
            "poison_cure_prob matches spec table points and clamps [0.05, 0.50] / cap_days=5",
            abs(conditions.poison_cure_prob(5, 5) - 0.245) < 1e-9
            and abs(conditions.poison_cure_prob(10, 5) - 0.305) < 1e-9
            and abs(conditions.poison_cure_prob(18, 5) - 0.401) < 1e-9
            and abs(conditions.poison_cure_prob(0, 1) - 0.05) < 1e-9
            and abs(conditions.poison_cure_prob(50, 5) - 0.50) < 1e-9
            and abs(conditions.poison_cure_prob(10, 8) - conditions.poison_cure_prob(10, 5)) < 1e-9,
        )

        print("\n=== 2. Lethal poison with no physician -> dies on doom_day (death_cause == 'illness') ===")
        unhelped_cid = next(
            f"pcp_unhelped_{i}"
            for i in range(200)
            if all(
                random.Random(f"pcp_unhelped_{i}:{today_ord + k}:worsen:Ill").random() >= 0.20
                for k in range(1, 5)
            )
        )
        _mint_soul(
            conn,
            unhelped_cid,
            "Unhelped Poison Victim",
            health=100,
            room_id=room_id,
            bed_room_id=room_id,
        )
        de.apply_gravely_ill(conn, None, unhelped_cid, now_min, days=5, doomed=True)
        conds_u0 = conditions.conditions_of(conn, unhelped_cid)
        h_u0, _su_u0, sf_u0 = _health_and_mirror(conn, unhelped_cid)
        check(
            "apply_gravely_ill(doomed=True) creates sev-4 poison with doom_day = today + 5 and sick_fate = 'doomed'",
            len(conds_u0) == 1
            and conds_u0[0]["cond"].get("kind") == "poison"
            and conds_u0[0]["cond"].get("sev") == 4
            and int(conds_u0[0]["cond"].get("doom_day") or 0) == today_ord + 5
            and sf_u0 == "doomed"
            and h_u0 == 50,
            f"conds={conds_u0}, h={h_u0}, sf={sf_u0!r}",
        )

        for k in range(1, 5):
            conditions.daily(conn, today_ord + k, _census_for(conn, [unhelped_cid]), [], {})
        dead_pre, _ = _dead_state(conn, unhelped_cid)
        check("unhelped poison victim still alive on doom_day - 1", not dead_pre)

        res_doom = conditions.daily(
            conn, today_ord + 5, _census_for(conn, [unhelped_cid]), [], {}
        )
        is_dead_u, cause_u = _dead_state(conn, unhelped_cid)
        check(
            "unhelped poison victim dies on doom_day with death_cause == 'illness'",
            unhelped_cid in res_doom.get("killed", set())
            and res_doom.get("deaths", {}).get("poison", 0) == 1
            and is_dead_u
            and cause_u == "illness",
            f"res_doom={res_doom}, is_dead={is_dead_u}, cause={cause_u!r}",
        )

        print("\n=== 3. Forced physician cure lifts doom, clears sick_fate, keeps patient Ill sev 4 & survives doom_day + 2 ===")
        phys_cid = _mint_soul(
            conn,
            "pcp_phys",
            "Master Galen",
            health=100,
            roles=["Physician"],
            vis_traits=["Intelligent"],
            room_id=room_id,
            bed_room_id=room_id,
            learning=12,
        )
        saved_cid = next(
            f"pcp_saved_{i}"
            for i in range(200)
            if all(
                random.Random(f"pcp_saved_{i}:{today_ord + k}:worsen:Ill").random() >= 0.20
                for k in range(1, 10)
            )
        )
        _mint_soul(
            conn,
            saved_cid,
            "Saved Poison Victim",
            health=100,
            room_id=room_id,
            bed_room_id=room_id,
        )
        de.apply_gravely_ill(conn, None, saved_cid, now_min, days=5, doomed=True)

        real_rng = conditions.random
        conditions.random = _ForceRng(float_val=0.05, int_val=80)
        try:
            res_cure = conditions.treat(
                conn, phys_cid, saved_cid, (today_ord + 1) * 1440 + 9 * 60
            )
        finally:
            conditions.random = real_rng

        conds_saved = conditions.conditions_of(conn, saved_cid)
        h_saved, _su_saved, sf_saved = _health_and_mirror(conn, saved_cid)
        check(
            "forced cure returns doom_lifted=True, clears doom_day to 0 and Character.sick_fate to ''",
            bool(res_cure.get("success"))
            and bool(res_cure.get("doom_lifted"))
            and not bool(res_cure.get("recovered"))
            and len(conds_saved) == 1
            and int(conds_saved[0]["cond"].get("doom_day") or 0) == 0
            and bool(conds_saved[0]["cond"].get("doom_lifted"))
            and sf_saved == "",
            f"res_cure={res_cure}, conds={conds_saved}, sf={sf_saved!r}",
        )
        check(
            "cured poison victim remains Ill (sev 4) convalescing rather than jumping to full HP",
            conds_saved[0].get("trait") == "Ill"
            and int(conds_saved[0]["cond"].get("sev") or 0) == 4
            and 50 <= h_saved < 100,
            f"trait={conds_saved[0].get('trait')}, sev={conds_saved[0]['cond'].get('sev')}, health={h_saved}",
        )

        # Pass a stale pre-fetched census row (sick_fate='doomed') on today_ord + 2
        # and march through doom_day + 2 (today_ord + 7) to prove doom_lifted prevents re-dooming.
        for k in range(2, 8):
            sub = _census_for(conn, [saved_cid, phys_cid])
            if k == 2 and saved_cid in sub:
                sub[saved_cid]["sick_fate"] = "doomed"
            conditions.daily(conn, today_ord + k, sub, [], {})

        dead_saved, cause_saved = _dead_state(conn, saved_cid)
        conds_after_span = conditions.conditions_of(conn, saved_cid)
        _h_end, _su_end, sf_end = _health_and_mirror(conn, saved_cid)
        check(
            "cured poison victim survives past doom_day + 2 without stale sick_fate re-dooming",
            not dead_saved
            and sf_end == ""
            and all(int(c["cond"].get("doom_day") or 0) == 0 for c in conds_after_span),
            f"dead={dead_saved}, cause={cause_saved!r}, sf={sf_end!r}, conds={conds_after_span}",
        )

        print("\n=== 4. Deterministic keyed roll, same-day tend-spam guard & next-day morning-round retry ===")
        det_phys = _mint_soul(
            conn,
            "pcp_det_phys",
            "Court Physician",
            health=100,
            roles=["Physician"],
            room_id=room_id,
            bed_room_id=room_id,
            learning=12,
        )
        # Pick a deterministic patient id whose Day-0 keyed antidote roll fails (>= 0.50)
        # and whose Day-1 keyed antidote roll succeeds (< 0.20, below p_cure(12, 4) == 0.294),
        # with zero monkeypatching of conditions.random.
        det_pat = next(
            f"pcp_det_pat_{i}"
            for i in range(1000)
            if random.Random(f"poison_cure:pcp_det_pat_{i}:{det_phys}:{now_min}:{today_ord}").random() >= 0.50
            and random.Random(f"poison_cure:pcp_det_pat_{i}:{det_phys}:{now_min}:{today_ord + 1}").random() < 0.20
            and random.Random(f"pcp_det_pat_{i}:{today_ord + 1}:worsen:Ill").random() >= 0.20
        )
        _mint_soul(
            conn,
            det_pat,
            "Deterministic Poison Patient",
            health=100,
            room_id=room_id,
            bed_room_id=room_id,
        )

        seed_0 = f"poison_cure:{det_pat}:{det_phys}:{now_min}:{today_ord}"
        u_a = conditions._roll_01(seed_0)
        u_b = conditions._roll_01(seed_0)
        u_std = random.Random(seed_0).random()
        check(
            "keyed _roll_01 is deterministic for identical (patient, physician, at, day_ord)",
            u_a == u_b == u_std,
            f"u_a={u_a}, u_b={u_b}, u_std={u_std}",
        )

        de.apply_gravely_ill(conn, None, det_pat, now_min, days=5, doomed=True)
        r_first = conditions.treat(conn, det_phys, det_pat, now_min + 15)
        prog_after_first = conditions.conditions_of(conn, det_pat)[0]["cond"]["progress"]
        roll_day_after_first = int(
            conditions.conditions_of(conn, det_pat)[0]["cond"].get("doom_roll_day") or 0
        )
        check(
            "first Day-0 treat() rolls antidote once and stamps doom_roll_day = today_ord",
            not bool(r_first.get("already_tended"))
            and r_first.get("doom_lifted") is False
            and roll_day_after_first == today_ord,
            f"r_first={r_first}, doom_roll_day={roll_day_after_first}",
        )

        repeats = [
            conditions.treat(conn, det_phys, det_pat, now_min + 20 + k)
            for k in range(9)
        ]
        prog_after_spam = conditions.conditions_of(conn, det_pat)[0]["cond"]["progress"]
        check(
            "same-day calls 2..10 all return already_tended=True without re-rolling or stacking progress",
            all(bool(r.get("already_tended")) and not bool(r.get("doom_lifted")) for r in repeats)
            and abs(prog_after_spam - prog_after_first) < 1e-9,
            f"prog_first={prog_after_first}, prog_spam={prog_after_spam}, sample={repeats[0]}",
        )

        # Guarantee treated_until > (today_ord + 1) * 1440 before morning rounds so we
        # prove morning rounds retries the antidote EVEN WHILE treated_until > day_min.
        raw_det = _raw_traits(conn, det_pat)
        raw_det[0]["cond"]["treated_until"] = now_min + 3 * 1440
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.temp_traits = $j",
            {"c": det_pat, "j": json.dumps(raw_det)},
        )
        next_day_min = (today_ord + 1) * 1440
        check(
            "precondition: treated_until > next day_min before morning rounds",
            int(conditions.conditions_of(conn, det_pat)[0]["cond"].get("treated_until") or 0) > next_day_min,
        )

        conditions.daily(
            conn, today_ord + 1, _census_for(conn, [det_pat, det_phys]), [], {}
        )
        cond_after_morning = conditions.conditions_of(conn, det_pat)[0]["cond"]
        _h_m, _su_m, sf_m = _health_and_mirror(conn, det_pat)
        check(
            "next ordinal day morning rounds rolls fresh antidote while treated_until > day_min and lifts doom",
            int(cond_after_morning.get("doom_roll_day") or 0) == today_ord + 1
            and int(cond_after_morning.get("doom_day") or 0) == 0
            and bool(cond_after_morning.get("doom_lifted"))
            and sf_m == "",
            f"cond={cond_after_morning}, sf={sf_m!r}",
        )

        # Edge case: calling treat() directly on doom_day (days_left == 0) cannot lift doom.
        late_pat = _mint_soul(
            conn,
            "pcp_late_pat",
            "Too-Late Poison Patient",
            health=100,
            room_id=room_id,
            bed_room_id=room_id,
        )
        de.apply_gravely_ill(conn, None, late_pat, now_min, days=5, doomed=True)
        r_late = conditions.treat(
            conn, det_phys, late_pat, (today_ord + 5) * 1440 + 5 * 60
        )
        cond_late = conditions.conditions_of(conn, late_pat)[0]["cond"]
        check(
            "treatment on/after doom_day (days_left <= 0) cannot lift doom",
            not bool(r_late.get("doom_lifted"))
            and int(cond_late.get("doom_day") or 0) == today_ord + 5,
            f"r_late={r_late}, doom_day={cond_late.get('doom_day')}",
        )

        print(f"\n=== SUMMARY: {PASS} passed, {FAIL} failed ===")
        return 0 if FAIL == 0 else 1
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        if db is not None:
            try:
                db.close()
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
