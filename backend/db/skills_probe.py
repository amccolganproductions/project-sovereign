"""Realm statecraft wave 2, phase A -- the five skills (db/skills.py).

A  range 0..20 and determinism (a derived skill never changes between reads)
B  write-back: the second read is the stored column
C  skills_of (batch) equals skill_of (single)
D  martial / stewardship delegate to the existing functions
E  knows_skill: oneself, kin, a sworn council man, a stranger, a learned key
F  dossier_skills: foggy bands, never numbers; learning one tightens one
G  ensure_schema on a world copy where the columns are ABSENT, idempotent
H  temperament.roll_for never wipes a stored skill (keeps unset at -1)
I  a skill_ key never counts toward the confidant tier

Headless (NO_LLM), on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe skills_probe
"""
import io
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

from db import probe_fixtures  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="skills_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "skills_probe"))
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
    from db import skills as sk
    from db import war_engine as we
    from db import finance_engine as fe
    from db import familiarity as fam
    from db import temperament as tp
    from db.outfit_store import has_column
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    # ---- G first: the columns are absent on a world copy, or we drop them
    for col in sk.NEW_SKILLS:
        if has_column(conn, "Character", col):
            conn.execute(f"ALTER TABLE Character DROP {col}")
    check("G the three columns are absent before ensure_schema",
          not any(has_column(conn, "Character", c) for c in sk.NEW_SKILLS))
    we.ensure_schema(conn)
    fe.ensure_schema(conn)
    sk.ensure_schema(conn)
    check("G ensure_schema adds the three columns",
          all(has_column(conn, "Character", c) for c in sk.NEW_SKILLS))
    sk.ensure_schema(conn)
    check("G ensure_schema is idempotent",
          all(has_column(conn, "Character", c) for c in sk.NEW_SKILLS))
    fam.ensure_schema(conn)

    ids = [r[0] for r in rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                              "RETURN c.id ORDER BY c.id")]
    check("the world has people", len(ids) >= 12, str(len(ids)))
    sample = ids[:40]
    pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]

    # ---- A
    first = {c: {n: sk.skill_of(conn, c, n) for n in sk.SKILLS} for c in sample}
    check("A every skill is 0..20",
          all(0 <= v <= 20 for d in first.values() for v in d.values()))
    second = {c: {n: sk.skill_of(conn, c, n) for n in sk.SKILLS} for c in sample}
    check("A a second read gives the same number", first == second)
    spread = {n: {first[c][n] for c in sample} for n in sk.SKILLS}
    check("A each skill varies across souls", all(len(s) >= 4 for s in spread.values()),
          str({n: len(s) for n, s in spread.items()}))
    try:
        sk.skill_of(conn, sample[0], "charisma")
        check("A an unknown skill name raises", False)
    except ValueError:
        check("A an unknown skill name raises", True)
    check("A the nobody has zero", sk.skill_of(conn, "", "learning") == 0
          and sk.skill_of(conn, "no-such-soul", "intrigue") == 0)

    # ---- B
    stored = rows("MATCH (c:Character {id: $c}) RETURN c.diplomacy, c.intrigue, c.learning",
                  {"c": sample[0]})[0]
    check("B the derived value is written back",
          list(stored) == [first[sample[0]][n] for n in ("diplomacy", "intrigue", "learning")],
          str(stored))
    # a different value in the column is READ, not re-derived
    c0 = sample[1]
    conn.execute("MATCH (c:Character {id: $c}) SET c.learning = 17", {"c": c0})
    check("B a stored value is read back as is", sk.skill_of(conn, c0, "learning") == 17)

    # ---- C
    # unset a few so the batch has to derive them
    fresh = sample[2:8]
    for c in fresh:
        conn.execute("MATCH (c:Character {id: $c}) SET c.diplomacy = -1, c.intrigue = -1, "
                     "c.learning = -1", {"c": c})
    batch = sk.skills_of(conn, sample + ["no-such-soul"])
    check("C the batch covers everyone asked", set(batch) == set(sample) | {"no-such-soul"})
    single = {c: {n: sk.skill_of(conn, c, n) for n in sk.SKILLS} for c in sample}
    check("C the batch equals the single reads",
          all(batch[c] == single[c] for c in sample if c != c0))
    check("C the batch honours a stored value", batch[c0]["learning"] == 17)
    check("C the batch derives and writes back the unset",
          all(rows("MATCH (c:Character {id: $c}) RETURN c.diplomacy", {"c": c})[0][0]
              == batch[c]["diplomacy"] >= 0 for c in fresh))

    # (a) base_roll Beta(3,5) curve over 20,000 synthetic cids
    syn_rolls = [sk.base_roll("martial", f"syn_cid_{i}") for i in range(20000)]
    below_10 = sum(1 for v in syn_rolls if v < 10) / 20000.0
    mean_roll = sum(syn_rolls) / 20000.0
    b10_11 = sum(1 for v in syn_rolls if 10 <= v <= 11)
    b12_13 = sum(1 for v in syn_rolls if 12 <= v <= 13)
    b14_15 = sum(1 for v in syn_rolls if 14 <= v <= 15)
    b16_17 = sum(1 for v in syn_rolls if 16 <= v <= 17)
    b18_20 = sum(1 for v in syn_rolls if 18 <= v <= 20)
    max_derived = max(
        sk._derive("martial", f"syn_cid_{i}", ["Brave", "Strong", "Genius"],
                   ["Marshal"], True)
        for i in range(500)
    )
    check("A base_roll in 0..20 and deterministic",
          all(0 <= v <= 20 for v in syn_rolls)
          and sk.base_roll("martial", "syn_cid_0") == syn_rolls[0])
    check("A base_roll ~73% below 10",
          0.70 <= below_10 <= 0.76, f"below_10={below_10:.4f}")
    check("A base_roll mean in 7..8",
          7.0 <= mean_roll <= 8.0, f"mean={mean_roll:.3f}")
    check("A base_roll monotone falling bands above 10",
          b10_11 > b12_13 > b14_15 > b16_17 > b18_20,
          f"{b10_11} > {b12_13} > {b14_15} > {b16_17} > {b18_20}")
    check("A max reachable 20 (base exceeds old 16 cap, _derive reaches 20)",
          max(syn_rolls) >= 17 and max_derived == 20,
          f"max_base={max(syn_rolls)}, max_derived={max_derived}")

    # (b) batch read (skills_of) and single read (skill_of / martial_of /
    # stewardship_of) give the SAME value for every skill regardless of order
    handful = sample[8:16]
    for c in handful:
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.diplomacy = -1, c.martial = -1, "
            "c.stewardship = -1, c.intrigue = -1, c.learning = -1", {"c": c})
    order_batch_first = sk.skills_of(conn, handful)
    single_after_batch = {
        c: {
            "diplomacy": sk.skill_of(conn, c, "diplomacy"),
            "martial": we.martial_of(conn, c),
            "stewardship": fe.stewardship_of(conn, c),
            "intrigue": sk.skill_of(conn, c, "intrigue"),
            "learning": sk.skill_of(conn, c, "learning"),
        }
        for c in handful
    }
    for c in handful:
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.diplomacy = -1, c.martial = -1, "
            "c.stewardship = -1, c.intrigue = -1, c.learning = -1", {"c": c})
    order_single_first = {
        c: {
            "diplomacy": sk.skill_of(conn, c, "diplomacy"),
            "martial": we.martial_of(conn, c),
            "stewardship": fe.stewardship_of(conn, c),
            "intrigue": sk.skill_of(conn, c, "intrigue"),
            "learning": sk.skill_of(conn, c, "learning"),
        }
        for c in handful
    }
    batch_after_single = sk.skills_of(conn, handful)
    check("C batch-first and single-first derive identical values for all 5 skills",
          order_batch_first == order_single_first
          and order_batch_first == single_after_batch
          and order_single_first == batch_after_single,
          f"batch={order_batch_first} vs single={order_single_first}")

    # ---- D
    check("D martial delegates to war_engine.martial_of",
          all(sk.skill_of(conn, c, "martial") == we.martial_of(conn, c) for c in sample))
    check("D stewardship delegates to finance_engine.stewardship_of",
          all(sk.skill_of(conn, c, "stewardship") == fe.stewardship_of(conn, c)
              for c in sample))
    check("D the seats map to the skills",
          sk.SEAT_SKILL == {"chancellor": "diplomacy", "spymaster": "intrigue",
                            "chaplain": "learning", "steward": "stewardship",
                            "marshal": "martial", "captain": "martial"})

    # role and trait mods land where they should
    sc = [c for c in ids if c != pid][0]
    base_d = sk._derive("diplomacy", sc, [], [], False)
    check("D a chancellor out-talks the same soul without the seat",
          sk._derive("diplomacy", sc, [], ["Chancellor"], False) >= base_d
          and sk._derive("diplomacy", sc, [], ["Chancellor"], False)
          == min(20, base_d + 3) or base_d >= 18)
    check("D exact tokens: Unintelligent does not feed Intelligent",
          sk._derive("learning", sc, ["Unintelligent"], [], False)
          == max(0, min(20, sk._derive("learning", sc, [], [], False) - 2)))
    check("D the noble +1", sk._derive("intrigue", sc, [], [], True)
          == min(20, sk._derive("intrigue", sc, [], [], False) + 1))
    check("D role_mod returns the role part alone (a town Watch Sergeant is not castle garrison: 0)",
          sk.role_mod("martial", ["Marshal"]) == 2
          and sk.role_mod("martial", ["Household Knight"]) == 2
          and sk.role_mod("martial", ["Captain of the Guard"]) == 2
          and sk.role_mod("martial", ["Watch Sergeant"]) == 0
          and sk.role_mod("martial", ["Guard"]) == 1
          and sk.role_mod("stewardship", ["Cupbearer"]) == 1
          and sk.role_mod("martial", ["Cook"]) == 0)

    # ---- words & band_slug (K8)
    seen = {sk.skill_word("martial", v) for v in range(0, 21)}
    check("words: five bands per skill",
          all(len({sk.skill_word(n, v) for v in range(21)}) == 5 for n in sk.SKILLS)
          and len(seen) == 5)
    check("K8 BAND_SLUGS and band_slug cover all five words over 0..20",
          sk.BAND_SLUGS == ("hopeless", "green", "seasoned", "veteran", "master")
          and all(sk.band_slug(v) == "hopeless" for v in range(0, 5))
          and all(sk.band_slug(v) == "green" for v in range(5, 9))
          and all(sk.band_slug(v) == "seasoned" for v in range(9, 13))
          and all(sk.band_slug(v) == "veteran" for v in range(13, 17))
          and all(sk.band_slug(v) == "master" for v in range(17, 21))
          and {sk.band_slug(v) for v in range(21)} == set(sk.BAND_SLUGS))

    # ---- E / F / I
    # a stranger: not kin, not sworn, never met
    kin_ids = {r[0] for r in rows(
        # BETROTHED_TO is NOT kin (wave 3, Argon F1): a promise opens no skills
        "MATCH (a:Character {id: $p})-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO|CONCUBINE_OF]"
        "-(k:Character) RETURN k.id", {"p": pid})}
    met = {r[0] for r in rows("MATCH (a:Character {id: $p})-[:HAS_MET]-(k:Character) "
                              "RETURN k.id", {"p": pid})}
    stranger = next((c for c in ids if c != pid and c not in kin_ids and c not in met
                     and not fam.given(conn, pid, c)), None)
    check("E a stranger exists to test with", stranger is not None)
    check("E oneself always knows", all(sk.knows_skill(conn, pid, pid, n) for n in sk.SKILLS))
    if kin_ids:
        k = sorted(kin_ids)[0]
        check("E kin know by station", all(sk.knows_skill(conn, pid, k, n) for n in sk.SKILLS))
        dk = sk.dossier_skills(conn, pid, k)
        check("F kin's dossier shows all five with word",
              all(d["tier"] == "known" and d["band"] and d["word"] for d in dk)
              and [d["name"] for d in dk] == list(sk.SKILLS))
    sworn = next((c for c in ids if c not in kin_ids and c != pid and c != stranger), None)
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p", {"c": sworn, "p": pid})
    # Since a0d63d69 (hired council familiarity/skills) a stranger newly sworn
    # starts at familiarity tier 1: his skills are learned by working beside
    # him, not known on the day he is sworn (day-0 councillors are tier 2).
    check("E a stranger newly sworn to the council is not yet known by station",
          not sk.knows_skill(conn, pid, sworn, "martial"))
    conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": sworn})

    check("E a stranger's skill is unknown",
          not any(sk.knows_skill(conn, pid, stranger, n) for n in sk.SKILLS))
    ds = sk.dossier_skills(conn, pid, stranger)
    check("F a stranger's dossier is a wide band, no word, no number",
          len(ds) == 5 and all(d["tier"] == "stranger" and d["word"] is None
                               and d["band"] and "value" not in d for d in ds), str(ds))
    tier_before = fam.tier(conn, pid, stranger)
    fc_before = fam.fact_count(conn, pid, stranger)
    ok = sk.learn_skill(conn, pid, stranger, "martial", "witnessed", 100)
    check("E learn_skill writes the key", ok)
    key = rows("MATCH (a:Character {id: $a})-[r:KNOWS_FACT]->(b:Character {id: $b}) "
               "WHERE r.key STARTS WITH 'skill_' RETURN r.key, r.claim",
               {"a": pid, "b": stranger})
    check("E the KEY is stored, never the value",
          [tuple(r) for r in key] == [("skill_martial", "")], str(key))
    check("E learn_skill is idempotent",
          sk.learn_skill(conn, pid, stranger, "martial", "witnessed", 200) is False)
    check("E the learned skill is known, the others are not",
          sk.knows_skill(conn, pid, stranger, "martial")
          and not sk.knows_skill(conn, pid, stranger, "learning"))
    ds = {d["name"]: d for d in sk.dossier_skills(conn, pid, stranger)}
    check("F the learned skill shows a tight band and word, the rest stay strangers",
          ds["martial"]["tier"] == "known" and ds["martial"]["word"]
          and ds["martial"]["band"]
          and all(ds[n]["tier"] == "stranger" for n in sk.SKILLS if n != "martial"))
    check("I a learned skill does not count as a fact or move the tier",
          fam.fact_count(conn, pid, stranger) == fc_before
          and fam.tier(conn, pid, stranger) == tier_before)
    check("E a bogus skill name is not learnable",
          sk.learn_skill(conn, pid, stranger, "charisma", "x", 1) is False)
    check("E a claim can not teach a skill",
          fam.ensure_fact(conn, pid, stranger, "skill_learning", via="claimed", minute=1) is False)
    check("F what the player sees does not change between glances",
          sk.dossier_skills(conn, pid, stranger) == sk.dossier_skills(conn, pid, stranger))

    # ---- H
    th = next(c for c in ids if c != pid and c not in kin_ids)
    stored_h = [sk.skill_of(conn, th, n) for n in
                ("martial", "stewardship", "diplomacy", "intrigue", "learning")]
    conn.execute("MATCH (c:Character {id: $c}) SET c.learning = -1, "
                 "c.visible_traits = [], c.hidden_traits = [], "
                 "c.outlook_rolled = 0", {"c": th})
    dealt = tp.roll_for(conn, th, 40)
    after = rows("MATCH (c:Character {id: $c}) RETURN c.martial, c.stewardship, "
                 "c.diplomacy, c.intrigue, c.learning", {"c": th})[0]
    check("H roll_for dealt the soul", bool(dealt))
    check("H roll_for does not wipe a stored skill and keeps unset at -1",
          list(after) == stored_h[:4] + [-1], str(after))

    # roll_for on a world still lacking the columns must not touch them (birth trap)
    for col in sk.NEW_SKILLS:
        conn.execute(f"ALTER TABLE Character DROP {col}")
    sk._cols_ok.clear()   # the probe changed the catalog under the cache
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = [], "
                 "c.hidden_traits = [], c.outlook_rolled = 0", {"c": th})
    conn.execute("BEGIN TRANSACTION")
    ok_roll = tp.roll_for(conn, th, 40)
    conn.execute("COMMIT")
    check("H roll_for inside a transaction survives missing columns", bool(ok_roll))
    check("H skill_of still derives (uncached) with the columns absent",
          0 <= sk.skill_of(conn, th, "diplomacy") <= 20
          and sk.skill_of(conn, th, "diplomacy") == sk.skill_of(conn, th, "diplomacy"))
    sk.ensure_schema(conn)

    # I. The dossier ROUTE is bound to character_dossier (10-14: the skills
    # helper once slid between the decorator and its function and took the
    # route; no probe calls the dossier over HTTP, so read the source).
    import ast
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "player_api.py")
    bound = [n.name for n in ast.walk(ast.parse(io.open(src, encoding="utf-8").read()))
             if isinstance(n, ast.FunctionDef) and any(
                 isinstance(d, ast.Call) and getattr(d.func, "attr", "") == "get"
                 and d.args and isinstance(d.args[0], ast.Constant)
                 and d.args[0].value == "/api/character/{cid}/dossier"
                 for d in n.decorator_list)]
    check("I the dossier route decorates character_dossier",
          bound == ["character_dossier"], str(bound))

    # ---- J. K8: marshal_judgement & learning by seeing at work (battle + journey)
    import datetime as dt
    import json
    from db import journey_runtime as jr
    from db import knights as kn
    from db import placeholder_generator as pg

    top_tid = kn.top_title_of(conn, pid)
    seat_fort = kn.seat_fort_of(conn, top_tid, holder_cid=pid) if top_tid else ""
    keep_id = (kn.keep_of_fort(conn, seat_fort) if seat_fort else "") or seat_fort

    def _mint_k8_char(cid, name, roles, martial):
        if not rows("MATCH (c:Character {id: $c}) RETURN c.id", {"c": cid}):
            pg.insert_placeholder_char(
                conn, cid, name, dt.date(1038, 5, 10), "Male",
                is_noble=True, roles=list(roles),
            )
        if keep_id:
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
            conn.execute(
                "MATCH (c:Character {id: $c}), (k:LocationNode {id: $k}) CREATE (c)-[:LOCATED_IN]->(k)",
                {"c": cid, "k": keep_id},
            )
            conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $k", {"c": cid, "k": keep_id})
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.martial = $m, c.council_of = '', c.is_dead = false",
            {"c": cid, "m": int(martial)},
        )
        return cid

    m_good = _mint_k8_char("ch_k8_marshal_good", "Marshal Leofric", ["Marshal"], 12)
    m_poor = _mint_k8_char("ch_k8_marshal_poor", "Marshal Dunstan", ["Marshal"], 6)
    k_subj = _mint_k8_char("ch_k8_subj_1", "Sir Aldred", ["Resident", "Household", "Household Knight"], 11)

    # 1. Good Marshal (>= 9) is exact; no Marshal + no knowledge is ("untried", "")
    w_good, s_good = sk.marshal_judgement(conn, m_good, k_subj, lord_cid=pid)
    w_none, s_none = sk.marshal_judgement(conn, "", k_subj, lord_cid=pid)
    check("J1 marshal_judgement is exact for a good Marshal (>= 9)",
          (w_good, s_good) == ("a seasoned soldier", "seasoned"),
          f"got={(w_good, s_good)}")
    check("J2 marshal_judgement returns ('untried', '') with no Marshal and no knowledge",
          (w_none, s_none) == ("untried", ""),
          f"got={(w_none, s_none)}")

    # 2. Poor Marshal (< 9) is off by at most 1 band and shifts across candidates
    poor_slugs = set()
    poor_words = set()
    for i in range(36):
        c_tmp = _mint_k8_char(f"ch_k8_poor_{i}", f"Sir Cand {i}", ["Resident", "Household", "Household Knight"], 11)
        wp, sp = sk.marshal_judgement(conn, m_poor, c_tmp, lord_cid=pid)
        poor_slugs.add(sp)
        poor_words.add(wp)
        conn.execute("MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": c_tmp})
    check("J3 marshal_judgement for a poor Marshal (< 9) is off by at most one band (green/seasoned/veteran)",
          poor_slugs <= {"green", "seasoned", "veteran"} and len(poor_slugs) >= 2,
          f"poor_slugs={poor_slugs} poor_words={poor_words}")

    # 3. Exact when the lord knows, even with a poor Marshal or no Marshal
    # Pick a candidate cid where the poor Marshal would misjudge (shift != 0)
    k_mis = None
    for i in range(60):
        cand_id = f"ch_k8_mis_{i}"
        if abs(sk._h01(f"marshal_judge|{m_poor}|{cand_id}") - 0.5) > (1.0 / 6.0):
            k_mis = _mint_k8_char(cand_id, "Sir Misjudged", ["Resident", "Household", "Household Knight"], 11)
            break
    wp_before, sp_before = sk.marshal_judgement(conn, m_poor, k_mis, lord_cid=pid)
    sk.learn_skill(conn, pid, k_mis, "martial", "saw", 300)
    wp_after, sp_after = sk.marshal_judgement(conn, m_poor, k_mis, lord_cid=pid)
    wn_after, sn_after = sk.marshal_judgement(conn, None, k_mis, lord_cid=pid)
    check("J4 marshal_judgement is exact when the lord knows, even with a poor Marshal or no Marshal",
          sp_before != "seasoned"
          and (wp_after, sp_after) == ("a seasoned soldier", "seasoned")
          and (wn_after, sn_after) == ("a seasoned soldier", "seasoned"),
          f"before={(wp_before, sp_before)} after_poor={(wp_after, sp_after)} after_none={(wn_after, sn_after)}")

    # 4. Learning by seeing at work: journey arrival with the player's party
    k_road = _mint_k8_char("ch_k8_road_knight", "Sir Bertram", ["Resident", "Household", "Household Knight"], 15)
    check("J5 before journey arrival, lord does not know road knight's martial",
          not sk.knows_skill(conn, pid, k_road, "martial"))
    jr.arrive_party(
        conn,
        {
            "v": 2,
            "is_player": True,
            "char_id": pid,
            "char_name": "Lord",
            "to": keep_id,
            "minutes_done": 480,
            "minutes_total": 480,
            "party": {
                "leader": pid,
                "companions": [],
                "knights": [k_road],
                "guards": [],
            },
        },
        None,
        [],
    )
    check("J5 after journey arrival with a knight, the lord knows that knight's martial",
          sk.knows_skill(conn, pid, k_road, "martial")
          and sk.marshal_judgement(conn, None, k_road, lord_cid=pid) == ("a veteran captain", "veteran"))

    # 5. Learning by seeing at work: after a battle the player was at, he knows his knights' martial
    k_bat = _mint_k8_char("ch_k8_battle_knight", "Sir Osric", ["Resident", "Household", "Household Knight"], 18)
    check("J6 before battle, lord does not know battle knight's martial",
          not sk.knows_skill(conn, pid, k_bat, "martial"))
    opp_tid = next(
        (r[0] for r in rows("MATCH (t:TitleNode) WHERE t.id <> $t RETURN t.id ORDER BY t.id LIMIT 1", {"t": top_tid})),
        top_tid,
    )
    war_id = "war_k8_probe_1"
    ha_id = "host_k8_probe_a"
    hd_id = "host_k8_probe_d"
    b_day = dt.date(1066, 10, 1).toordinal()
    w_det = json.dumps({
        "atk_name": "Player Host",
        "def_name": "Foe Host",
        "goal_name": "the Ford",
        "present": {"day": b_day},
        "summons": {"answer": "answer_call", "side": "attacker"},
    })
    probe_fixtures.create_cypher(conn,
        "CREATE (:WarNode {id: $id, cb: 'border_raid', attacker_title: $at, defender_title: $dt, "
        "goal_title: $g, score: 0, started_day: $d, status: 'raging', outcome: '', detail: $det})",
        {"id": war_id, "at": top_tid, "dt": opp_tid, "g": keep_id, "d": b_day - 7, "det": w_det},
    )
    ha_dict = {
        "id": ha_id, "war_id": war_id, "side": "attacker", "owner_title": top_tid,
        "banners": 200, "contributions": json.dumps({top_tid: 200}), "state": "marching",
        "detail": "{}", "levy": "[]", "knights": json.dumps([k_bat]),
        "loc_id": keep_id, "journey_trip": "", "target_loc": keep_id,
        "commander_cid": pid, "created_day": b_day - 7,
    }
    hd_dict = {
        "id": hd_id, "war_id": war_id, "side": "defender", "owner_title": opp_tid,
        "banners": 120, "contributions": json.dumps({opp_tid: 120}), "state": "holding",
        "detail": "{}", "levy": "[]", "knights": "[]",
        "loc_id": keep_id, "journey_trip": "", "target_loc": keep_id,
        "commander_cid": "", "created_day": b_day - 7,
    }
    for h in (ha_dict, hd_dict):
        conn.execute(
            "CREATE (:HostNode {id: $id, war_id: $war_id, side: $side, owner_title: $owner_title, "
            "banners: $banners, contributions: $contributions, state: $state, detail: $detail, "
            "levy: $levy, knights: $knights, loc_id: $loc_id, journey_trip: $journey_trip, "
            "target_loc: $target_loc, commander_cid: $commander_cid, created_day: $created_day})",
            h,
        )
    war_dict = {
        "id": war_id, "cb": "border_raid", "attacker_title": top_tid,
        "defender_title": opp_tid, "goal": keep_id, "score": 0,
        "started_day": b_day - 7, "status": "raging", "outcome": "", "detail": w_det,
    }
    rep_dict = {
        "day": b_day,
        "step": 6,
        "winner": "attacker",
        "rout": False,
        "phases": [{"m": 2.0}, {"m": 2.0}, {"m": 2.0}],
    }
    we._commit_battle(conn, war_dict, ha_dict, hd_dict, rep_dict, (0, 0), b_day, [])
    check("J6 after a battle the player was at, he knows his riding knight's martial",
          sk.knows_skill(conn, pid, k_bat, "martial"))
    conn.execute("MATCH (h:HostNode) WHERE h.war_id = $w DETACH DELETE h", {"w": war_id})
    conn.execute("MATCH (w:WarNode {id: $w}) DETACH DELETE w", {"w": war_id})
    for cid_cl in (m_good, m_poor, k_subj, k_mis, k_road, k_bat):
        if cid_cl:
            conn.execute("MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": cid_cl})


if __name__ == "__main__":
    sys.exit(main())
