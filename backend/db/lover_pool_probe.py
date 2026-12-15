"""
Headless probe: THE LORD'S LOVER POOL AND HIS ACQUAINTANCES (user, 2026-10-18:
the lord's starting lover was "quite often" a servant).

Asserts:
  A. The pool. The household of the lord's OWN seat (a courtier's wife, a
     council officer's grown daughter) — never met, never foreign, so in
     neither stage before — is a lover candidate judged by the very same bar
     (attraction, opinion, sexuality both ways, his tastes, age 16+), ranked
     with the souls he has met; the one chosen is declared MET (gen_met) and
     recorded in player_bonds, so the forge writes her and forces her eager.
     Nothing is loosened: a household soul below the bar, a minor, one who
     refuses his sex, one who despises him, or one failing a taste he set is
     never picked; friends and rivals still come only from the met; the
     liege's court stays foreign; the servant roll still fires only when
     nobody qualifies.
  B. The sprinkle. A seeded ~15% of the unmet adults of his own keep, at most
     8, never a child, never the liege's court, never someone already met,
     never the lord; the global rng is untouched; deterministic; every one
     is forced eager (a met soul is a written soul).
  C. The kin deed. A lover who is the lord's blood kin gets the incest deed
     through the secret path's own door (kind 'intimacy', fact 'kin', crime
     'incest'); a non-kin lover gets none; a re-run, and a pair already a
     dealt secret, mint nothing more.
  D. The whole forge (a small real world, no enrichment): it succeeds, the
     acquaintances it logs are HAS_MET with the lord, and no more than 8.

Runs on a COPY of the world (the runner's SOVEREIGN_PROBE_SRC_DB):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe lover_pool_probe
"""
import contextlib
import io
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db.ages import ROMANCE_MIN  # noqa: E402

from db import population_engine as pe  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
SRC_DB = os.environ.get("SOVEREIGN_PROBE_SRC_DB") or os.path.join(
    BACKEND, "worlds", "legacy", "world.kuzu")
WORK_DIR = os.path.join(os.environ.get("SOVEREIGN_PROBE_WORK_DIR")
                        or tempfile.gettempdir(), "lover_pool_probe_tmp")

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  {detail}" if detail and not cond else ""))


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


class _C:
    def __init__(self, cid, gender="Female", age=25, attraction=0, opinion=10, **kw):
        self.id, self.name, self.gender, self.age = cid, cid, gender, age
        self.physique = ""
        self.roles = []
        self.religion_id = "rel_catholic"
        self.secret_religion_id = None
        self.hidden_traits = []
        self.visible_traits = []
        self.physical_traits = []
        self.gen_dead = False
        self.sexuality = "Heterosexual"
        self.is_noble = False
        self.secret_partner = None
        self.attractions = {"lord": attraction}
        self.opinions = {"lord": opinion}
        for k, v in kw.items():
            setattr(self, k, v)


def _quiet(fn, *a, **kw):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        out = fn(*a, **kw)
    return out, buf.getvalue()


def _keep(n_house=0, n_kids=0, n_foreign=0, met=(), lord_id="lord"):
    """A synthetic realm: the lord, a courtier of his (whose household hangs
    off him), the household (`n_house` adults), `n_kids` children of it, the
    liege and `n_foreign` souls of the liege's court. Returns
    (realm, lord, chars, households, kids, foreign)."""
    realm = pe.Realm()
    realm.gen_met = set()
    lord = _C(lord_id, "Male", 30)
    realm.add(lord, role="Player")
    courtier = _C("courtier", "Male", 40, is_noble=True)
    realm.add(courtier, role="Marshal", relation="Courtier", relative_to=lord)
    courtier.council_of = lord_id
    realm.gen_met.add(frozenset((lord_id, "courtier")))      # his council
    chars = [lord, courtier]
    house, kids, foreign = [], [], []
    for i in range(n_house):
        c = _C(f"house{i:03d}", "Female" if i % 2 else "Male", 20 + i % 30)
        realm.add(c, relation="Spouse" if i == 0 else "Courtier", relative_to=courtier)
        chars.append(c)
        house.append(c)
    for i in range(n_kids):
        c = _C(f"kid{i:03d}", "Female", 7)
        realm.add(c, relation="Child", relative_to=courtier)
        chars.append(c)
        kids.append(c)
    if n_foreign:
        liege = _C("liege", "Male", 50, is_noble=True)
        realm.add(liege, role="Liege")
        chars.append(liege)
        for i in range(n_foreign):
            c = _C(f"far{i:03d}", "Female", 25, is_noble=True)
            realm.add(c, relation="Courtier", relative_to=liege)
            chars.append(c)
            foreign.append(c)
    for m in met:
        realm.gen_met.add(frozenset((lord_id, m)))
    return realm, lord, chars, house, kids, foreign


# ---------------------------------------------------------------------------
# A. the lover pool
# ---------------------------------------------------------------------------

def check_pool():
    # a courtier's wife who clears the bar, among household souls who do not
    realm, lord, chars, house, kids, foreign = _keep(n_house=0)
    wife = _C("wife", "Female", 27, attraction=92, opinion=15)
    low = _C("low", "Female", 24, attraction=79, opinion=15)             # under the bar
    cold = _C("cold", "Female", 24, attraction=95, opinion=-60)          # despises him
    minor = _C("minor", "Female", 15, attraction=99, opinion=30)         # under 16
    babe = _C("babe", "Female", 1, attraction=99, opinion=30)
    gay = _C("gay", "Female", 24, attraction=99, opinion=30, sexuality="Homosexual")
    dead = _C("dead", "Female", 24, attraction=99, opinion=30, gen_dead=True)
    for c in (wife, low, cold, minor, babe, gay, dead):
        # (an UNWED soul of the courtier's household: since the adultery law,
        # drama arcs round 5, a courtier's WIFE is no forge lover of his
        # unless both hold Adulterer — checked just below)
        realm.add(c, relation="Courtier", relative_to=chars[1])
        chars.append(c)
    out, log = _quiet(pe.assign_player_bonds, realm, lord, chars, {})
    lov = [c for c, k, _n in out if k == "lover"]
    check("A: a courtier's wife who clears the bar IS his lover (was never a candidate)",
          lov == ["wife"], f"{out} {log}")
    check("A: ...and is declared MET (so the forge writes, names and forces her eager)",
          frozenset(("lord", "wife")) in realm.gen_met)
    check("A: ...and the rest of the household who miss the bar stay strangers to him",
          all(frozenset(("lord", c)) not in realm.gen_met
              for c in ("low", "cold", "minor", "babe", "gay", "dead")))
    check("A: ...and she is among the souls the tier pass forces eager",
          "wife" in pe.lord_circle_eager_ids(realm))

    # THE ADULTERY LAW (round 5): the courtier's WIFE, married on the first
    # day, is fate's lover for him only when both hold Adulterer.
    for _both, _want in ((False, []), (True, ["wedwife"])):
        realm, lord, chars, *_ = _keep()
        ww = _C("wedwife", "Female", 27, attraction=92, opinion=15)
        realm.add(ww, relation="Spouse", relative_to=chars[1])
        chars.append(ww)
        ww.hidden_traits = ["Adulterer"] if _both else []
        lord.hidden_traits = ["Adulterer"] if _both else []
        out, _l = _quiet(pe.assign_player_bonds, realm, lord, chars, {})
        check(f"A: a courtier's WED wife is his forge lover only when both hold "
              f"Adulterer (both={_both})",
              [c for c, k, _n in out if k == "lover"] == _want, str(out))

    # nobody in the household qualifies -> the servant roll is the only fallback
    realm, lord, chars, *_ = _keep()
    for c in (low, cold, minor):
        realm.add(c, relation="Courtier", relative_to=chars[1])
        chars.append(c)
    out, _l = _quiet(pe.assign_player_bonds, realm, lord, chars, {})
    check("A: nobody qualifying -> no lover from the pool (the servant roll is untouched)",
          [c for c, k, _n in out if k == "lover"] == [])
    miss, wants, genuine = pe.servant_lover_shortfall(realm, lord)
    check("A: ...and the servant shortfall still reads 1 of 1 missing", (miss, wants, genuine) == (1, 1, 0))

    # a met soul and a household soul compete on attraction alone
    realm, lord, chars, *_ = _keep(met=("sis",))
    sis = _C("sis", "Female", 22, attraction=85, opinion=20)
    wife = _C("wife", "Female", 27, attraction=93, opinion=15)
    for c in (sis, wife):
        realm.add(c, relation="Sibling" if c is sis else "Courtier",
                  relative_to=lord if c is sis else chars[1])
        chars.append(c)
    out, _l = _quiet(pe.assign_player_bonds, realm, lord, chars, {})
    check("A: ranked with the met by attraction (93 beats 85) — and the met one is not met twice",
          [c for c, k, _n in out if k == "lover"] == ["wife"], str(out))
    realm, lord, chars, *_ = _keep(met=("sis",))
    sis = _C("sis", "Female", 22, attraction=96, opinion=20)
    wife = _C("wife", "Female", 27, attraction=93, opinion=15)
    for c in (sis, wife):
        realm.add(c, relation="Sibling" if c is sis else "Courtier",
                  relative_to=lord if c is sis else chars[1])
        chars.append(c)
    out, _l = _quiet(pe.assign_player_bonds, realm, lord, chars, {})
    check("A: ...and the warmer met soul still wins (96 beats 93); the household soul stays unmet",
          [c for c, k, _n in out if k == "lover"] == ["sis"]
          and frozenset(("lord", "wife")) not in realm.gen_met, str(out))

    # his tastes still gate a household candidate
    realm, lord, chars, *_ = _keep()
    wife = _C("wife", "Female", 27, attraction=93, opinion=15)
    realm.add(wife, relation="Courtier", relative_to=chars[1])
    chars.append(wife)
    realm.player_tastes = pe._phys_taste.normalise_tastes({"age_min": 18, "age_max": 22})
    out, _l = _quiet(pe.assign_player_bonds, realm, lord, chars, {})
    check("A: a taste he set (age 18-22) still binds a household candidate (she is 27)",
          [c for c, k, _n in out if k == "lover"] == [], str(out))
    wife.physical_traits = ["Homely"]
    realm.player_tastes = {}
    out, _l = _quiet(pe.assign_player_bonds, realm, lord, chars, {})
    check("A: a Homely household soul is never his lover, tastes or none",
          [c for c, k, _n in out if k == "lover"] == [], str(out))

    # friends and rivals are NOT drawn from the unmet household
    realm, lord, chars, *_ = _keep()
    lord.visible_traits = ["Gregarious", "Wrathful"]
    pal = _C("pal", "Female", 25, attraction=0, opinion=90)
    foe = _C("foe", "Female", 25, attraction=0, opinion=-90)
    for c in (pal, foe):
        realm.add(c, relation="Courtier", relative_to=chars[1])
        chars.append(c)
    out, _l = _quiet(pe.assign_player_bonds, realm, lord, chars, {})
    check("A: a household soul at +-90 opinion is NOT made his friend or rival (lover pool only)",
          [c for c, k, _n in out if k in ("friend", "rival")] == [], str(out))

    # the liege's court stays the foreign stage
    realm, lord, chars, house, kids, foreign = _keep(n_foreign=1)
    far = foreign[0]
    far.attractions["lord"], far.opinions["lord"] = 90, 20
    out, log = _quiet(pe.assign_player_bonds, realm, lord, chars, {})
    check("A: the liege's court is still the 'across courts' stage, declared met there",
          [c for c, k, _n in out if k == "lover"] == ["far000"] and "across courts" in log, log)


# ---------------------------------------------------------------------------
# B. the sprinkle
# ---------------------------------------------------------------------------

def check_sprinkle():
    realm, lord, chars, house, kids, foreign = _keep(n_house=60, n_kids=10, n_foreign=30)
    state = random.getstate()
    got, log = _quiet(pe.sprinkle_lord_acquaintances, realm, lord, chars)
    check("B: the global rng is untouched", random.getstate() == state)
    ids = {c.id for c in got}
    check("B: roughly 15% of 60 adults, within the cap of 8", 0 < len(got) <= 8, f"{len(got)} {log}")
    check("B: every one is an adult of his OWN keep (not a child, not the liege's court, "
          "not the lord, not a council officer already met)",
          ids <= {c.id for c in house}, str(sorted(ids - {c.id for c in house})))
    check("B: each is declared met, and recorded for the writer",
          all(frozenset(("lord", i)) in realm.gen_met for i in ids)
          and {c for c, _n in realm.gen_lord_acquaintances} == ids)
    check("B: ...and each is forced eager (a met soul is a written soul)",
          ids <= pe.lord_circle_eager_ids(realm))
    realm2, lord2, chars2, *_ = _keep(n_house=60, n_kids=10, n_foreign=30)
    got2, _l = _quiet(pe.sprinkle_lord_acquaintances, realm2, lord2, chars2)
    check("B: deterministic for the same lord", {c.id for c in got2} == ids)

    # the cap
    realm, lord, chars, house, *_ = _keep(n_house=400)
    got, _l = _quiet(pe.sprinkle_lord_acquaintances, realm, lord, chars)
    check("B: a huge keep still gives exactly the cap (8)", len(got) == pe.LORD_ACQUAINT_CAP, str(len(got)))
    # the share, over many lords (the lord's id seeds the stream)
    total = 0
    n = 40
    for k in range(n):
        realm, lord, chars, house, *_ = _keep(n_house=40, lord_id=f"lord{k}")
        g, _l = _quiet(pe.sprinkle_lord_acquaintances, realm, lord, chars)
        total += len(g)
    mean = total / n
    check("B: the mean over 40 lords of a 40-adult keep sits near 15% (6)", 4.0 <= mean <= 8.0, str(mean))

    # an already-met soul is never re-drawn; an empty keep draws nobody
    realm, lord, chars, house, *_ = _keep(n_house=20, met=[f"house{i:03d}" for i in range(20)])
    got, _l = _quiet(pe.sprinkle_lord_acquaintances, realm, lord, chars)
    check("B: souls already met are not drawn again (nothing left to meet -> none)", got == [])
    realm, lord, chars, *_ = _keep()
    state = random.getstate()
    got, _l = _quiet(pe.sprinkle_lord_acquaintances, realm, lord, chars)
    check("B: a tiny household (nobody to meet) -> nobody, no error", got == [] and random.getstate() == state)
    # the ADULT line: a 15-year-old is not drawn
    realm, lord, chars, *_ = _keep()
    teens = []
    for i in range(80):
        t = _C(f"teen{i:02d}", "Female", 15)
        realm.add(t, relation="Child", relative_to=chars[1])
        chars.append(t)
    got, _l = _quiet(pe.sprinkle_lord_acquaintances, realm, lord, chars)
    check("B: nobody under 16 is ever drawn", got == [])


# ---------------------------------------------------------------------------
# C. the kin deed
# ---------------------------------------------------------------------------

def check_kin_deed():
    print(f"source world: {SRC_DB}")
    if not os.path.exists(SRC_DB):
        print("SKIP: no source world to copy")
        return
    os.makedirs(WORK_DIR, exist_ok=True)
    dst = os.path.join(WORK_DIR, "kin.kuzu")
    for suffix in ("", ".wal"):
        if os.path.exists(dst + suffix):
            os.remove(dst + suffix)
        if os.path.exists(SRC_DB + suffix):
            shutil.copyfile(SRC_DB + suffix, dst + suffix)
    db = kuzu.Database(dst)
    conn = kuzu.Connection(db)
    try:
        from db import deeds
        deeds.ensure_schema(conn)
        today = rows(conn, "MATCH (g:GameState) RETURN g.current_date")
        # a parent and a grown child of that parent: the lord and his daughter
        pairs = rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) "
                           "WHERE coalesce(c.is_dead, false) = false "
                           "AND coalesce(p.is_dead, false) = false "
                           "RETURN p.id, c.id ORDER BY p.id, c.id")
        pair = next(((p, c) for p, c in pairs
                     if (deeds.age_now(conn, c) or 0) >= ROMANCE_MIN
                     and (deeds.age_now(conn, p) or 0) >= ROMANCE_MIN), None)
        check("C: the world holds a grown parent and child to test with", pair is not None)
        if pair is None:
            return
        lord, daughter = pair
        # a stranger: neither kin nor wed to the lord
        kin = {lord, daughter}
        for (a,) in rows(conn, "MATCH (a:Character)-[:IS_PARENT_OF]-(b:Character {id: $b}) "
                               "RETURN a.id", {"b": lord}):
            kin.add(a)
        for (a,) in rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(a:Character) "
                               "WHERE (p)-[:IS_PARENT_OF]->(:Character {id: $b}) RETURN a.id",
                         {"b": lord}):
            kin.add(a)
        spouse = {r[0] for r in rows(conn, "MATCH (a:Character)-[:MARRIED_TO|CONCUBINE_OF]-"
                                           "(b:Character {id: $b}) RETURN a.id", {"b": lord})}
        stranger = next((c for (c,) in rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                  "RETURN c.id ORDER BY c.id")
            if c not in kin and c not in spouse and (deeds.age_now(conn, c) or 0) >= ROMANCE_MIN), None)
        check("C: ...and a stranger to him", stranger is not None)
        for cid in (daughter, stranger):
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:IS_LOVER]->(b)", {"a": cid, "b": lord})
        n = pe.write_kin_lover_deeds(conn, lord)
        check("C: exactly ONE deed is minted (the daughter's; the stranger's lover gets none)", n == 1, str(n))
        ds = rows(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed) "
                        "RETURN d.id, d.kind, d.facts, d.crime_key, d.ref_id, d.origin "
                        "ORDER BY d.id", {"c": daughter})
        mine = [d for d in ds if d[1] == "intimacy" and d[4] == "Incestuous"]
        check("C: she holds the deed the secret path mints: intimacy, fact 'kin', token Incestuous, worldgen",
              len(mine) == 1 and "kin" in str(mine[0][2]).split(",") and mine[0][5] == "worldgen", str(ds))
        check("C: ...and the law reads that deed as incest (law_of on kind+facts)",
              deeds.law_of(conn, "intimacy", str(mine[0][2]).split(","))[0] == "incest" if mine else False)
        dl = rows(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed) "
                        "WHERE d.ref_id = 'Incestuous' RETURN d.id", {"c": lord})
        check("C: ...the lord is in the same deed", len(dl) == 1 and
              dl[0][0] in [d[0] for d in ds], str(dl))
        st = rows(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed) "
                        "WHERE d.ref_id = 'Incestuous' RETURN d.id", {"c": stranger})
        check("C: a non-kin lover gets NO deed (as before)", not st, str(st))
        sentences = rows(conn, "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) "
                               "WHERE d.ref_id = 'Incestuous' RETURN r.text", {"c": daughter})
        check("C: ...her sentence is fixed narration naming that they are kin",
              sentences and "kin" in sentences[0][0], str(sentences))
        count_q = ("MATCH (d:Deed) WHERE d.ref_id = 'Incestuous' AND d.kind = 'intimacy' "
                   "RETURN count(d)")
        before = rows(conn, count_q)[0][0]
        n2 = pe.write_kin_lover_deeds(conn, lord)
        after = rows(conn, count_q)[0][0]
        check("C: a re-run mints nothing more", n2 == 0 and before == after, f"{n2} {before} {after}")
    finally:
        try:
            conn.close()
        except Exception:
            pass
        try:
            db.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# D. the whole forge
# ---------------------------------------------------------------------------

G_PARAMS = {
    "world_name": "LoverPoolProbe", "seed": 4243,
    "map": {"num_counties": 30, "num_duchies": 4, "num_kingdoms": 2},
    "player": {
        "first_name": "Osric", "gender": "Male", "age": 30,
        "religion_id": "rel_sunni", "realm_religion_id": "rel_sunni",
        "ruler_tier": "Count", "capital_name": "Poolholm",
        "marital_status": "married", "family_preset": "large_family",
        "household": {"extra_wives": 1, "concubines": 1},
    },
    "enrich": False, "portraits": False, "world_faith_mix": "historical",
}


def check_forge():
    world_dir = tempfile.mkdtemp(prefix="loverpool_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR"))
    try:
        os.makedirs(os.path.join(world_dir, "gen"), exist_ok=True)
        params_path = os.path.join(world_dir, "params.json")
        with open(params_path, "w", encoding="utf-8") as f:
            json.dump(G_PARAMS, f)
        env = dict(os.environ)
        env["SOVEREIGN_WORLD_DIR"] = world_dir
        env["SOVEREIGN_NO_LLM"] = "1"
        proc = subprocess.run([sys.executable, "-u", os.path.join(HERE, "population_engine.py"),
                               "--params", params_path],
                              cwd=HERE, env=env, capture_output=True, text=True, timeout=540)
        check("D: the forge succeeds", proc.returncode == 0,
              (proc.stdout[-1500:] + proc.stderr[-1500:]) if proc.returncode else "")
        if proc.returncode:
            return
        out = proc.stdout
        check("D: the lord's acquaintances pass ran (no 'skipped')",
              "known to the lord at the start" in out and "acquaintances skipped" not in out, out[-800:])
        line = next((l for l in out.splitlines() if "known to the lord at the start" in l), "")
        names = [n.strip() for n in line.split(": ", 1)[1].split(";")] if ": " in line else []
        check("D: no more than the cap of 8 were drawn", len(names) <= pe.LORD_ACQUAINT_CAP, line)
        db = kuzu.Database(os.path.join(world_dir, "world.kuzu"))
        conn = kuzu.Connection(db)
        try:
            lord = rows(conn, "MATCH (c:Character) WHERE list_contains(c.roles, 'Player') "
                              "RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
            met = {r[0] for r in rows(
                conn, "MATCH (a:Character {id: $l})-[:HAS_MET]->(b:Character) RETURN b.name", {"l": lord})}
            missing = [n for n in names if n and n not in met]
            check(f"D: each of the {len(names)} drawn acquaintances is HAS_MET with the lord",
                  not missing, str(missing))
            knows = {r[0] for r in rows(
                conn, "MATCH (a:Character {id: $l})-[:KNOWS_NAME]->(b:Character) RETURN b.name", {"l": lord})} \
                if _has_table(conn, "KNOWS_NAME") else None
            if knows is not None:
                check("D: ...and the lord knows each one's name",
                      not [n for n in names if n and n not in knows], str([n for n in names if n not in knows]))
            lovers = rows(conn, "MATCH (a:Character)-[:IS_LOVER]->(l:Character {id: $l}) "
                                "RETURN DISTINCT a.name ORDER BY a.name", {"l": lord})
            print(f"   forged lovers: {[l[0] for l in lovers]}")
        finally:
            try:
                conn.close()
            except Exception:
                pass
            try:
                db.close()
            except Exception:
                pass
    finally:
        shutil.rmtree(world_dir, ignore_errors=True)


def _has_table(conn, name):
    try:
        conn.execute(f"MATCH ()-[r:{name}]->() RETURN count(r)")
        return True
    except Exception:
        return False


def main():
    try:
        check_pool()
        check_sprinkle()
        check_kin_deed()
        check_forge()
    finally:
        shutil.rmtree(WORK_DIR, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:\n  " + "\n  ".join(FAILED))
        sys.exit(1)


if __name__ == "__main__":
    main()
