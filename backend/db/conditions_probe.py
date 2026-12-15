"""Offline probe for `db/conditions.py` (Phase B1a — The Condition Model).

Run via:
  backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe conditions_probe
"""
import datetime
import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
ROOT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

import kuzu  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import conditions  # noqa: E402
from db import lifecycle_engine as lc  # noqa: E402
from db import physician_engine as pe  # noqa: E402
from db import temp_traits_engine as tte  # noqa: E402

WORLD = Path(os.environ.get("SOVEREIGN_WORLD_DIR", str(ROOT / "worlds" / "testbed")))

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
) -> str:
    probe_fixtures.create_cypher(conn,
        """
        CREATE (:Character {
            id: $id, name: $name, gender: 'Male',
            dob: $dob, is_noble: false, is_placeholder: false, is_dead: false,
            death_cause: '', health: $h, stress: 0,
            roles: $roles, visible_traits: $vt, hidden_traits: [],
            temp_traits: '[]', sick_until_day: 0, sick_fate: '',
            pregnant_by: '', last_drink_min: 0, last_intimacy_min: 0
        })
        """,
        {
            "id": cid,
            "name": name,
            "dob": datetime.date(1036, 1, 1),
            "h": int(health),
            "roles": list(roles or ["Courtier"]),
            "vt": list(vis_traits or []),
        },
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
                "gender": row[3] or "Male",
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
        print("REFUSING to run: SOVEREIGN_PROBE_SRC_DB unset - use run_probes.py "
              "(the live world must never be opened by a probe).")
        return 2
    db_path = Path(os.environ["SOVEREIGN_PROBE_SRC_DB"])
    db = conn = None
    try:
        db = kuzu.Database(str(db_path))
        conn = kuzu.Connection(db)
        lc.configure(conn)
        tte.ensure_temp_traits_schema(conn)
        conditions.configure(conn)

        g_row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        today_ord = (
            g_row[0].toordinal()
            if (g_row and g_row[0] and hasattr(g_row[0], "toordinal"))
            else datetime.date(1066, 1, 1).toordinal()
        )
        now_min = today_ord * 1440 + 12 * 60

        # Pick a fort and a bedroom inside it for bed_pins tests.
        fort_row = _one(
            conn,
            "MATCH (f:LocationNode {type: 'Fortification'})-[:CONTAINS]->(b:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode {type: 'Room'}) "
            "RETURN f.id, r.id ORDER BY f.id, r.id LIMIT 1",
        )
        fort_id = fort_row[0] if fort_row else ""
        room_id = fort_row[1] if fort_row else ""

        print("=== 1. add creates cond entry with until_min 10**15 & second wound merges ===")
        c_merge = _mint_soul(conn, "cp_merge", "Wound Merge Test", health=100)
        e1 = conditions.add(
            conn, c_merge, "wound", 2, now_min, source="fight", detail="slash from a sword"
        )
        check(
            "add creates cond entry with until_min 10**15",
            e1.get("until_min") == 10**15
            and isinstance(e1.get("cond"), dict)
            and e1["cond"]["sev"] == 2
            and e1["cond"]["hp_lost"] == 10,
            str(e1),
        )
        h1, su1, _ = _health_and_mirror(conn, c_merge)
        check("sev 2 wound deducts 10 HP (100 -> 90)", h1 == 90, f"health={h1}")
        check("sev 2 wound starts not abed (sick_until_day == 0)", su1 == 0, f"su={su1}")

        # Give it some progress (2.0), then hit with a second sev 2 wound: 2 + 2 -> 3.
        items = _raw_traits(conn, c_merge)
        items[0]["cond"]["progress"] = 2.0
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.temp_traits = $j",
            {"c": c_merge, "j": json.dumps(items)},
        )
        e2 = conditions.add(
            conn, c_merge, "wound", 2, now_min + 30, source="fight", detail="second cut"
        )
        # At progress 2.0/5.0 on hp_lost 10, already_healed = round(10 * 0.4) = 4.
        # Unreturned from first wound = 6; new wound deducts 10 (90 -> 80), so merged hp_lost = 16.
        h2, su2, _ = _health_and_mirror(conn, c_merge)
        conds_m = conditions.conditions_of(conn, c_merge)
        check(
            "second wound merges into same Wounded entry (2+2 -> 3, progress halved)",
            len(conds_m) == 1
            and e2["cond"]["sev"] == 3
            and abs(e2["cond"]["progress"] - 1.0) < 1e-6
            and h2 == 80,
            f"conds={conds_m}, health={h2}",
        )
        check(
            "merged sev 3 NPC wound sets abed=True and sick_until_day = today + 1",
            bool(e2["cond"]["abed"]) and su2 == today_ord + 1,
            f"abed={e2['cond']['abed']}, su={su2}, expected={today_ord + 1}",
        )

        print("\n=== 2. Health floor min(cur, max(10, cur-cost)) & hp_cost=0 ===")
        c_low = _mint_soul(conn, "cp_low8", "Low Health Soul", health=8)
        conditions.add(conn, c_low, "wound", 4, now_min, source="fight", detail="heavy blow")
        h_low, _, _ = _health_and_mirror(conn, c_low)
        c_low_entry = conditions.conditions_of(conn, c_low)[0]
        check(
            "soul at health 8 stays at 8 (never drops below min(cur, 10))",
            h_low == 8 and c_low_entry["cond"]["hp_lost"] == 0,
            f"health={h_low}, hp_lost={c_low_entry['cond']['hp_lost']}",
        )

        c_floor = _mint_soul(conn, "cp_floor15", "Floor 10 Soul", health=15)
        conditions.add(conn, c_floor, "wound", 3, now_min, source="fight", detail="deep cut")
        h_fl, _, _ = _health_and_mirror(conn, c_floor)
        c_fl_entry = conditions.conditions_of(conn, c_floor)[0]
        check(
            "soul at health 15 taking sev 3 (cost 20) clamps to 10 (hp_lost=5)",
            h_fl == 10 and c_fl_entry["cond"]["hp_lost"] == 5,
            f"health={h_fl}, hp_lost={c_fl_entry['cond']['hp_lost']}",
        )

        c_zero = _mint_soul(conn, "cp_zero", "Zero Cost Soul", health=77)
        conditions.add(
            conn, c_zero, "sickness", 1, now_min, source="forage", detail="bad food", hp_cost=0
        )
        h_z, _, _ = _health_and_mirror(conn, c_zero)
        check("hp_cost=0 changes no health", h_z == 77, f"health={h_z}")

        print("\n=== 3. daily progress: abed 1.0, up and about 0.4, exertion 0.1 ===")
        c_abed = _mint_soul(conn, "cp_abed", "Abed Soul", health=100)
        c_up = _mint_soul(conn, "cp_up", "Up Soul", health=100)
        c_exert = _mint_soul(conn, "cp_exert", "Exert Soul", health=100)

        # sev 3 starts abed=True; sev 2 starts abed=False.
        conditions.add(conn, c_abed, "sickness", 3, now_min, source="onset", detail="a fever")
        conditions.add(conn, c_up, "sickness", 2, now_min, source="onset", detail="a flux")
        conditions.add(conn, c_exert, "sickness", 3, now_min, source="onset", detail="a fever")
        conditions.note_exertion(conn, c_exert, today_ord)

        real_rng = conditions.random
        # Force random() to 0.99 so no worsening fires during the progress check.
        conditions.random = _ForceRng(float_val=0.99, int_val=50)
        try:
            sub_census = _census_for(conn, [c_abed, c_up, c_exert])
            conditions.daily(conn, today_ord + 1, sub_census, [], {})
        finally:
            conditions.random = real_rng

        p_abed = conditions.conditions_of(conn, c_abed)[0]["cond"]["progress"]
        p_up = conditions.conditions_of(conn, c_up)[0]["cond"]["progress"]
        p_exert = conditions.conditions_of(conn, c_exert)[0]["cond"]["progress"]
        check("soul abed gains 1.0 progress", abs(p_abed - 1.0) < 1e-6, f"progress={p_abed}")
        check("soul up and about gains 0.4 progress", abs(p_up - 0.4) < 1e-6, f"progress={p_up}")
        check("soul with exertion gains 0.1 progress", abs(p_exert - 0.1) < 1e-6, f"progress={p_exert}")

        print("\n=== 4. Recovery removes entry, returns health, clears sick_until_day ===")
        c_rec = _mint_soul(conn, "cp_rec", "Recovery Soul", health=100)
        conditions.add(conn, c_rec, "sickness", 3, now_min, source="onset", detail="a fever")
        h_before_rec, su_before_rec, _ = _health_and_mirror(conn, c_rec)
        check(
            "sev 3 sickness sets health=80 and sick_until_day > 0 while abed",
            h_before_rec == 80 and su_before_rec == today_ord + 1,
            f"h={h_before_rec}, su={su_before_rec}",
        )
        # Set progress to 9.5 (need is 10.0 for sev 3) with abed=True; one daily pass (+1.0) recovers.
        rec_items = _raw_traits(conn, c_rec)
        rec_items[0]["cond"]["progress"] = 9.5
        rec_items[0]["cond"]["hp_healed"] = 19
        rec_items[0]["cond"]["abed"] = True
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.temp_traits = $j, c.health = 99",
            {"c": c_rec, "j": json.dumps(rec_items)},
        )  # health 99 = 19 of the 20 lost points returned at 95% progress (a state a real run reaches)
        conditions.random = _ForceRng(float_val=0.99, int_val=50)
        try:
            conditions.daily(conn, today_ord + 1, _census_for(conn, [c_rec]), [], {})
        finally:
            conditions.random = real_rng

        h_after_rec, su_after_rec, sf_after_rec = _health_and_mirror(conn, c_rec)
        conds_after_rec = conditions.conditions_of(conn, c_rec)
        check(
            "recovery removes the condition entry and returns health to 100",
            len(conds_after_rec) == 0 and h_after_rec == 100,
            f"conds={conds_after_rec}, health={h_after_rec}",
        )
        check(
            "sick_until_day mirror zeroed after recovery",
            su_after_rec == 0 and sf_after_rec == "",
            f"su={su_after_rec}, sf={sf_after_rec!r}",
        )

        print("\n=== 5. Fists wound never worsens; forced worsening at sev 4 kills ===")
        c_fists = _mint_soul(conn, "cp_fists", "Brawler Soul", health=100)
        conditions.add(
            conn, c_fists, "wound", 3, now_min, source="brawl", detail="bruised ribs", fists=True
        )
        c_fatal = _mint_soul(conn, "cp_fatal", "Fatal Wound Soul", health=100)
        conditions.add(
            conn, c_fatal, "wound", 4, now_min, source="fight", detail="run through", fists=False
        )

        # Force random() to 0.0 so every worsening roll triggers if eligible.
        conditions.random = _ForceRng(float_val=0.0, int_val=50)
        try:
            res_worsen = conditions.daily(
                conn, today_ord + 1, _census_for(conn, [c_fists, c_fatal]), [], {}
            )
        finally:
            conditions.random = real_rng

        fists_cond = conditions.conditions_of(conn, c_fists)
        check(
            "fists wound never worsens even when rng is 0.0",
            len(fists_cond) == 1 and fists_cond[0]["cond"]["sev"] == 3,
            str(fists_cond),
        )
        dead_row = _one(
            conn,
            "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false), c.death_cause",
            {"c": c_fatal},
        )
        check(
            "forced worsening at sev 4 kills via death_engine.kill and returns cid in 'killed'",
            c_fatal in res_worsen.get("killed", set())
            and res_worsen.get("deaths", {}).get("wounds", 0) == 1
            and bool(dead_row and dead_row[0])
            and dead_row[1] == "wounds",
            f"res={res_worsen}, db={dead_row}",
        )

        print("\n=== 6. treat() forced success adds 2.0 and protects from worsening ===")
        c_phys = _mint_soul(
            conn, "cp_phys", "Master Physician", health=100, roles=["Physician"], vis_traits=["Intelligent"]
        )
        c_pat = _mint_soul(conn, "cp_pat", "Tended Patient", health=100)
        conditions.add(conn, c_pat, "wound", 3, now_min, source="fight", detail="arrow wound")

        conditions.random = _ForceRng(float_val=0.0, int_val=95)
        try:
            t_res = pe.treat_patient(conn, c_phys, c_pat, "Wounded", now_min)
            pat_cond_after_treat = conditions.conditions_of(conn, c_pat)[0]["cond"]
            # Run daily on the next day with random() = 0.0: treated_until protects from worsening.
            res_prot = conditions.daily(
                conn, today_ord + 1, _census_for(conn, [c_pat]), [], {}
            )
        finally:
            conditions.random = real_rng

        pat_cond_after_day = conditions.conditions_of(conn, c_pat)[0]["cond"]
        check(
            "treat() with forced success adds 2.0 progress and sets treated_until",
            bool(t_res.get("success"))
            and abs(pat_cond_after_treat["progress"] - 2.0) < 1e-6
            and pat_cond_after_treat["treated_until"] == now_min + 3 * 1440,
            f"t_res={t_res}, cond={pat_cond_after_treat}",
        )
        check(
            "treated condition is protected from worsening on daily pass",
            c_pat not in res_prot.get("killed", set()) and pat_cond_after_day["sev"] == 3,
            f"cond_after_day={pat_cond_after_day}",
        )

        print("\n=== 7. bed_pins returns abed NPC and never the player ===")
        c_bed_npc = _mint_soul(
            conn, "cp_bed_npc", "Bedridden NPC", health=100, room_id=room_id, bed_room_id=room_id
        )
        c_bed_plr = _mint_soul(
            conn,
            "cp_bed_plr",
            "Sick Player",
            health=100,
            roles=["Player", "Lord"],
            room_id=room_id,
            bed_room_id=room_id,
        )
        conditions.add(conn, c_bed_npc, "sickness", 4, now_min, source="onset", detail="a fever")
        conditions.add(conn, c_bed_plr, "sickness", 4, now_min, source="onset", detail="a fever")
        pins = conditions.bed_pins(conn, fort_id)
        check(
            "bed_pins returns abed NPC's SLEEPS_AT room and never pins the player",
            pins.get(c_bed_npc) == room_id and c_bed_plr not in pins,
            f"pins_npc={pins.get(c_bed_npc)}, player_in_pins={c_bed_plr in pins}",
        )

        print("\n=== 8. Raw temp_traits never gains Withdrawal; add_temp_trait preserves cond ===")
        c_drunk = _mint_soul(
            conn, "cp_drunk", "Drunkard Soul", health=100, vis_traits=["Drunkard"]
        )
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.last_drink_min = $ld",
            {"c": c_drunk, "ld": max(1, now_min - 5000)},
        )
        # Confirm get_active_temp_traits synthesises Withdrawal on read.
        active_read = tte.get_active_temp_traits(conn, c_drunk, now_min)
        check(
            "get_active_temp_traits synthesises Withdrawal on read for Drunkard",
            any(t.get("trait") == "Withdrawal" for t in active_read),
            str(active_read),
        )
        # Now add a condition and run daily: raw temp_traits must NEVER contain Withdrawal.
        conditions.add(conn, c_drunk, "wound", 2, now_min, source="fight", detail="cut")
        conditions.daily(conn, today_ord + 1, _census_for(conn, [c_drunk]), [], {})
        raw_after_cond = _raw_traits(conn, c_drunk)
        check(
            "raw temp_traits never gains a Withdrawal entry from conditions",
            not any(t.get("trait") == "Withdrawal" for t in raw_after_cond),
            str(raw_after_cond),
        )

        # Call add_temp_trait for another trait AND for Wounded: cond entry must not be stripped.
        tte.add_temp_trait(conn, c_drunk, "Convalescing", 720, now_min, source="treatment")
        tte.add_temp_trait(conn, c_drunk, "Wounded", 720, now_min, source="event")
        raw_after_tte = _raw_traits(conn, c_drunk)
        conds_after_tte = conditions.conditions_of(conn, c_drunk)
        check(
            "add_temp_trait does not strip a cond entry (nor bake Withdrawal into raw column)",
            len(conds_after_tte) == 1
            and isinstance(conds_after_tte[0].get("cond"), dict)
            and not any(t.get("trait") == "Withdrawal" for t in raw_after_tte),
            str(raw_after_tte),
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
        pass  # the runner owns the per-job world copy


if __name__ == "__main__":
    raise SystemExit(main())
