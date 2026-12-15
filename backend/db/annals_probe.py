"""
annals_probe.py - THE ANNALS (Past as Deeds D4): the record of the past as
Deeds, on the REAL souls of a world copy.

Pins:
  S. SKELETON  - every MARRIED_TO pair wed before the start has exactly ONE
                 wedding; every soul with a dob before the start a birth;
                 every gen-dead soul a death; no birth deed without its
                 Character; stillbirths/miscarriages mint no Character; a
                 rerun writes nothing new.
  T. TIME      - every Annals minute is real (>= one day) and before the
                 start; no party born after the deed; no party but the
                 deceased dead at it; end_minute 0 or after the minute.
  K. KNOWERS   - private deeds known only to parties and their close kin;
                 secret (publicity) deeds to parties alone; a world-gen
                 secret's outside knowers came 'told' (gen's known_to) or
                 'worldgen' (rolled: an intimate, a servant or chaplain of the
                 roof; the player counts as an intimate since 10-22); no KNOWS_DEED minute is 0.
  C. CLASS     - no tournament/knighting on a common soul, no apprenticeship
                 on a noble.
  I. IDEMPOTENT- ensure_colour twice = the same deed set; annals_v stamped.
  D. DETERMINISTIC - the same run on a fresh copy of the world makes the
                 same ids (and minutes and facts).
  L. LATE      - colouring more souls later never makes an already-coloured
                 soul the ACTOR of a new deed.
  R. REGARD    - OPINION_OF / TRUST_OF / FEAR_OF sums identical before and
                 after (explain the roll, never re-roll it).
  N. KUZU 10   - every Deed's part_of is '' and no Deed STRING column is NULL.
  M. MEMORY    - deeds_for_memory ranks; R30: a memory dealt from a deed is
                 dated by the deed's minute and stamped with its id.
Prints the time per 100 souls.

Runs on a COPY of the world (never the live file), through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe annals_probe
"""
import datetime
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import world_paths  # noqa: E402
from db import deeds  # noqa: E402
from db import deed_catalog  # noqa: E402
from db import annals  # noqa: E402
from db import schema  # noqa: E402
from db import drama_engine as de  # noqa: E402

PASSED, FAILED = [], []
SAMPLE_OTHERS = 80
LATE_SOULS = 20


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1 if FAILED else 0)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def regard_sums(conn):
    out = {}
    for t in ("OPINION_OF", "TRUST_OF", "FEAR_OF"):
        r = rows(conn, f"MATCH ()-[r:{t}]->() RETURN count(r), sum(r.score)")
        out[t] = (int(r[0][0] or 0), int(r[0][1] or 0)) if r else (0, 0)
    return out


def annals_deeds(conn):
    """{id: (kind, minute, end_minute, facts)} of every Annals deed."""
    return {r[0]: (r[1], int(r[2]), int(r[3] or 0), r[4] or "") for r in rows(
        conn, "MATCH (d:Deed) WHERE d.origin = 'annals' "
              "RETURN d.id, d.kind, d.minute, d.end_minute, d.facts")}


def pick_sample(conn, w):
    """The lord, his close kin and their close kin, plus a fixed slice of the
    living."""
    lord = sorted(x for x, c in w.ch.items() if "Player" in c["roles"])
    s = set(lord)
    for p in lord:
        for k in w.close_kin(p):
            s.add(k)
            s.update(w.close_kin(k))
    living = sorted(x for x, c in w.ch.items() if not c["dead"] and x not in s)
    others = sorted(living, key=lambda x: annals._crc("sample|" + x))[:SAMPLE_OTHERS]
    return lord, sorted(s), others


def run_annals(conn, start, sample):
    deeds.ensure_schema(conn)
    schema.ensure_migrations(conn)
    t0 = time.perf_counter()
    sk = annals.build_skeleton(conn, start)
    t_sk = time.perf_counter() - t0
    t0 = time.perf_counter()
    col = annals.colour_many(conn, sample, start)
    t_col = time.perf_counter() - t0
    return sk, col, t_sk, t_col


def main():
    print("=== annals probe (Past as Deeds D4) ===")
    src = world_paths.db_file()
    work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(prefix="annals_")
    copy_dir = os.path.join(work, "annals_copy_b")
    os.makedirs(copy_dir, exist_ok=True)
    copy_db = os.path.join(copy_dir, os.path.basename(src))
    shutil.copy2(src, copy_db)
    if os.path.exists(src + ".wal"):
        shutil.copy2(src + ".wal", copy_db + ".wal")
    start = annals.world_start()
    start_abs = de.abs_of(start, 0)

    db = kuzu.Database(src)
    conn = kuzu.Connection(db)
    try:
        deeds.ensure_schema(conn)
        schema.ensure_migrations(conn)
        n_chars0 = rows(conn, "MATCH (c:Character) RETURN count(c)")[0][0]
        reg0 = regard_sums(conn)
        w = annals._World(conn, start)
        lord, circle, others = pick_sample(conn, w)
        check("the lord is in the world", bool(lord))
        sample = sorted(set(circle) | set(others))
        sk, col, t_sk, t_col = run_annals(conn, start, sample)
        n_souls = len(w.ch)
        print(f"  skeleton {sk} in {t_sk:.2f}s over {n_souls} souls "
              f"= {100 * t_sk / max(1, n_souls):.3f}s per 100 souls")
        print(f"  colour {col} in {t_col:.2f}s over {len(sample)} souls "
              f"= {100 * t_col / max(1, len(sample)):.3f}s per 100 souls")
        print(f"TIME per 100 souls: skeleton {100 * t_sk / max(1, n_souls):.3f}s, "
              f"colour {100 * t_col / max(1, len(sample)):.3f}s")
        a_ids = annals_deeds(conn)
        check("the Annals wrote deeds", len(a_ids) > 100, str(len(a_ids)))
        check("the colour touched every sample soul", col.get("souls") == len(
            [x for x in sample if w.ch[x]["annals_v"] < annals.ANNALS_VERSION]),
            str(col))

        # --- S. skeleton -----------------------------------------------------
        w2 = annals._World(conn, start)
        inv = {}
        for c, d, role in rows(conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                                     "WHERE d.origin = 'annals' RETURN c.id, d.id, r.role"):
            inv.setdefault(d, []).append((c, role))
        weddings = {}
        for did, (kind, _m, _e, _f) in a_ids.items():
            if kind == "wedding":
                pair = frozenset(c for c, r in inv.get(did, []) if r in ("groom", "bride"))
                weddings.setdefault(pair, []).append(did)
        bad_w, late_w = [], 0
        for a, b in rows(conn, "MATCH (a:Character)-[:MARRIED_TO]->(b:Character) "
                               "RETURN a.id, b.id"):
            k = frozenset((a, b))
            day = w2.wed_day(a, b)
            if not day or day >= start:
                late_w += 1
                continue
            if len(weddings.get(k, [])) != 1:
                bad_w.append((a, b, len(weddings.get(k, []))))
        check("every MARRIED_TO pair wed before the start has exactly one wedding",
              not bad_w, f"{len(bad_w)} e.g. {bad_w[:3]}")
        if late_w:
            print(f"  ({late_w} MARRIED_TO rows wed at/after the start: no past wedding)")
        births = {}
        for did, (kind, *_r) in a_ids.items():
            if kind == "birth":
                for c, r in inv.get(did, []):
                    if r == "child":
                        births.setdefault(c, []).append(did)
        no_birth = [x for x, c in w2.ch.items() if c["dob"] and c["dob"] < start
                    and len(births.get(x, [])) != 1]
        check("every soul with a dob before the start has exactly one birth",
              not no_birth, f"{len(no_birth)} e.g. {no_birth[:3]}")
        orphan = [d for d, (k, *_r) in a_ids.items()
                  if k == "birth" and not any(r == "child" for _c, r in inv.get(d, []))]
        check("no birth deed lacks its child's Character", not orphan, str(orphan[:3]))
        deaths = {c for d, (k, *_r) in a_ids.items() if k.startswith("death_")
                  for c, r in inv.get(d, []) if r == "deceased"}
        gen_dead = [x for x, c in w2.ch.items() if c["dead"] and c["died_on"]
                    and c["died_on"] < start and c["dob"] and c["died_on"] >= c["dob"]]
        check("every gen-dead soul has a death deed",
              all(x in deaths for x in gen_dead),
              str([x for x in gen_dead if x not in deaths][:3]))
        n_chars1 = rows(conn, "MATCH (c:Character) RETURN count(c)")[0][0]
        losses = [d for d, (k, *_r) in a_ids.items() if k in ("stillbirth", "miscarriage")]
        check("stillbirths/miscarriages mint no Character",
              n_chars1 == n_chars0 and not any(
                  r == "child" for d in losses for _c, r in inv.get(d, [])),
              f"{n_chars0} -> {n_chars1}")
        print(f"  ({len(losses)} stillbirths/miscarriages)")
        again = annals.build_skeleton(conn, start)
        check("a second skeleton writes nothing", again == {"deeds": 0, "involved": 0,
                                                            "knows": 0}, str(again))

        # --- T. time -----------------------------------------------------------
        bad_t, bad_born, bad_alive, bad_end = [], [], [], []
        for did, (kind, m, e, _f) in a_ids.items():
            if m < 1440 or m >= start_abs:
                bad_t.append(did)
            if e and e <= m:
                bad_end.append(did)
            day = de.date_of_abs(m)
            for c, r in inv.get(did, []):
                ch = w2.ch.get(c)
                if not ch or not ch["dob"] or ch["dob"] > day:
                    bad_born.append((did, c))
                elif r != "deceased" and not w2.alive(c, day):
                    bad_alive.append((did, c, r))
        check("every Annals minute is real and before the start", not bad_t, str(bad_t[:3]))
        check("no party born after the deed", not bad_born, str(bad_born[:3]))
        check("no party but the deceased dead at the deed", not bad_alive, str(bad_alive[:3]))
        check("end_minute is 0 or after the minute", not bad_end, str(bad_end[:3]))

        # --- K. knowers -----------------------------------------------------------
        players = set(lord)
        kn = {}
        for c, d, via, m in rows(conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) "
                                       "WHERE d.origin IN ['annals', 'worldgen'] "
                                       "RETURN c.id, d.id, r.via, r.minute"):
            kn.setdefault(d, []).append((c, via, int(m or 0)))
        bad_priv, bad_sec, zero_m, unborn_k = [], [], [], []
        for did, (kind, m, _e, _f) in a_ids.items():
            pub = deed_catalog.CATALOG[kind].publicity
            parties = {c for c, _r in inv.get(did, [])}
            close = set(parties)
            for p in parties:
                close.update(w2.close_kin(p))
            day = de.date_of_abs(m)
            for c, via, km in kn.get(did, []):
                if km < 1440:
                    zero_m.append(did)
                ch = w2.ch.get(c)
                if not ch or not ch["dob"] or ch["dob"] > day:
                    unborn_k.append((did, c))
                if pub == "private" and c not in close:
                    bad_priv.append((did, c))
                if pub == "secret" and c not in parties:
                    bad_sec.append((did, c))
        check("private deeds are known only to parties and their close kin",
              not bad_priv, str(bad_priv[:3]))
        check("secret deeds are known to their parties alone", not bad_sec, str(bad_sec[:3]))
        check("no Annals knower learned it before being born", not unborn_k, str(unborn_k[:3]))
        wg = {r[0] for r in rows(conn, "MATCH (d:Deed) WHERE d.origin = 'worldgen' "
                                       "RETURN d.id")}
        wg_inv = {}
        for c, d in rows(conn, "MATCH (c:Character)-[:INVOLVED_IN]->(d:Deed) "
                               "WHERE d.origin = 'worldgen' RETURN c.id, d.id"):
            wg_inv.setdefault(d, set()).add(c)
        bad_wg, rolled = [], 0
        for did in wg:
            parties = wg_inv.get(did, set())
            for c, via, km in kn.get(did, []):
                if km < 1440:
                    zero_m.append(did)
                if c in parties:
                    continue
                if via not in ("told", "worldgen"):
                    bad_wg.append((did, c, via))
                    continue
                if via == "worldgen":
                    rolled += 1
                    near = set()
                    for p in parties:
                        near.update(w2.close_kin(p))
                        near.update(w2.household(p))
                        near.update(w2.friends.get(p, ()))
                        near.update(x for x, _y in rows(
                            conn, "MATCH (a:Character)-[:IS_FRIEND]-(b:Character {id: $p}) "
                                  "RETURN a.id, b.id", {"p": p}))
                        # inside the per-party loop: dedented, it read only the LAST party's
                        # lovers and rivals (a rival of the other party read as no intimate)
                        for t in ("IS_LOVER", "IS_RIVAL"):
                            near.update(x for x, _y in rows(
                                conn, f"MATCH (a:Character)-[:{t}]-(b:Character {{id: $p}}) "
                                      "RETURN a.id, b.id", {"p": p}))
                    if c not in near:
                        bad_wg.append((did, c, "not an intimate/servant/chaplain"))
        check("a world-gen secret's outside knowers are told or rolled intimates "
              "(the player rolled like any intimate since 10-22)", not bad_wg, str(bad_wg[:3]))
        print(f"  ({rolled} rolled secret knowers)")
        check("no KNOWS_DEED minute is 0 on an Annals or world-gen deed",
              not zero_m, str(zero_m[:3]))

        # --- C. class -------------------------------------------------------------
        bands = annals.station_bands(w2)
        bad_cls = []
        for did, (kind, *_r) in a_ids.items():
            for c, r in inv.get(did, []):
                if kind in ("tournament", "knighting") and r in (
                        "champion", "contender", "knight") and bands.get(c) == "common":
                    bad_cls.append((kind, c))
                if kind == "apprenticeship" and r == "apprentice" and bands.get(c) == "noble":
                    bad_cls.append((kind, c))
        check("no tournament/knighting on a common soul, no apprenticeship on a noble",
              not bad_cls, str(bad_cls[:3]))
        lord_kinds = sorted({a_ids[d][0] for d in a_ids
                             if any(c in players for c, _r in inv.get(d, []))})
        print(f"  the lord's record: {lord_kinds}")

        # --- I. idempotent ---------------------------------------------------------
        for x in sample:
            annals.ensure_colour(conn, x, start)
        check("ensure_colour twice = the same deed set", annals_deeds(conn) == a_ids)
        stamped = rows(conn, "MATCH (c:Character) WHERE c.id IN $ids "
                             "AND coalesce(c.annals_v, 0) < $v RETURN count(c)",
                       {"ids": sample, "v": annals.ANNALS_VERSION})[0][0]
        check("every coloured soul is stamped annals_v", stamped == 0, str(stamped))

        # --- L. late consistency -------------------------------------------------
        coloured = set(sample)
        late = sorted((x for x, c in w2.ch.items() if not c["dead"] and x not in coloured),
                      key=lambda x: annals._crc("late|" + x))[:LATE_SOULS]
        annals.colour_many(conn, late, start)
        after = annals_deeds(conn)
        new = [d for d in after if d not in a_ids]
        bad_late = []
        for c, d, role in rows(conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                                     "WHERE d.id IN $ids RETURN c.id, d.id, r.role",
                               {"ids": new}):
            kroles = deed_catalog.CATALOG[after[d][0]].roles
            actor = kroles[0]
            # a kind with ONE role (the fair: everyone is an 'attendee') has
            # no actor to take: the late soul's kin who stood beside him are
            # fellow attendees, not the doer
            if len(kroles) == 1:
                continue
            if c in coloured and role == actor:
                bad_late.append((d, c, role))
        check("a later colour never makes an already-coloured soul an actor",
              not bad_late, str(bad_late[:3]))
        print(f"  ({len(new)} deeds from {len(late)} late souls)")

        # --- R. regard ----------------------------------------------------------------
        reg1 = regard_sums(conn)
        check("OPINION_OF / TRUST_OF / FEAR_OF untouched", reg0 == reg1, f"{reg0} -> {reg1}")
        explained = sum(1 for d in after.values() if d[0] in (
            "life_saved", "favour", "debt_forgiven", "slight", "betrothal_broken"))
        print(f"  ({explained} deeds explain a strong feeling)")

        # --- N. Kuzu law 10 ------------------------------------------------------------
        cols = [(r[1], str(r[2]).upper()) for r in rows(conn, "CALL table_info('Deed') RETURN *")]
        nulls = []
        for name, typ in cols:
            if typ.startswith("STRING"):
                n = rows(conn, f"MATCH (d:Deed) WHERE d.{name} IS NULL RETURN count(d)")[0][0]
                if n:
                    nulls.append((name, n))
        check("no Deed STRING column is NULL", not nulls, str(nulls))
        bad_po = rows(conn, "MATCH (d:Deed) WHERE d.origin = 'annals' AND d.part_of <> '' "
                            "RETURN count(d)")[0][0]
        check("every Annals deed has part_of ''", bad_po == 0, str(bad_po))
        for rel in ("INVOLVED_IN", "KNOWS_DEED"):
            for name, typ in [(r[1], str(r[2]).upper()) for r in rows(
                    conn, f"CALL table_info('{rel}') RETURN *")]:
                if typ.startswith("STRING"):
                    n = rows(conn, f"MATCH ()-[r:{rel}]->(d:Deed) WHERE d.origin = 'annals' "
                                   f"AND r.{name} IS NULL RETURN count(r)")[0][0]
                    check(f"no NULL {rel}.{name} on an Annals deed", n == 0, str(n))

        # --- M. memory -------------------------------------------------------------------
        top = annals.deeds_for_memory(conn, lord[0], 5, start)
        check("deeds_for_memory ranks the lord's record",
              len(top) == 5 and all(top[i]["score"] >= top[i + 1]["score"]
                                    for i in range(len(top) - 1)), str(top[:2]))
        print("  the lord's top deeds: " + ", ".join(
            f"{d['kind']}/{d['role']} {de.date_of_abs(d['minute']).year}" for d in top))
        from db import memory_gen as mg
        subj = next((x for x in circle if x not in players and not w2.ch[x]["dead"]
                     and w2.age(x, start) >= 16), lord[0])
        mine = annals.deeds_for_memory(conn, subj, 1, start)
        if mine:
            dd = mine[0]
            n0 = rows(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                            "RETURN count(m)", {"c": subj})[0][0]
            wrote = mg.write_parsed(conn, subj, {"long_term_memories": [
                {"age_at": 30, "the_deed": "The day the hall was full of my kin.",
                 "perspective": "", "importance": 7}]},
                {"self": [], "deeds": [{"id": dd["id"], "minute": dd["minute"]}]},
                game_date=start)
            got = rows(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                             "WHERE m.deed_id = $d RETURN m.current_date, m.current_time",
                       {"c": subj, "d": dd["id"]})
            check("R30: a deed-dealt memory takes the deed's date, time and id",
                  wrote == 1 and got and got[0][0] == de.date_of_abs(dd["minute"])
                  and int(got[0][1]) == dd["minute"] % 1440,
                  f"wrote={wrote} got={got} want={de.date_of_abs(dd['minute'])}")
            n1 = rows(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                            "RETURN count(m)", {"c": subj})[0][0]
            check("R30 wrote exactly one memory", n1 == n0 + 1, f"{n0} -> {n1}")
        else:
            check("R30: a soul with a deed to remember", False, subj)

        # --- F. review fixes -------------------------------------------------------
        check("_add_years(None, n) is None (a soul with no dob)",
              annals._add_years(None, 5) is None)
        nodob = next((x for x, c in sorted(w2.ch.items())
                      if not c["dead"] and x not in coloured and x not in set(late)
                      and "Player" not in c["roles"] and c["dob"]), None)
        if nodob:
            conn.execute("MATCH (c:Character {id: $c}) SET c.dob = NULL",
                         {"c": nodob})
            try:
                got = annals.colour_many(conn, [nodob], start)
                ok = isinstance(got, dict)
            except Exception as exc:
                ok, got = False, repr(exc)
            check("a soul with NO dob does not crash the colour", ok, str(got))
        else:
            check("an uncoloured soul to strip of a dob (skipped)", True)
        placed = rows(conn, "MATCH (d:Deed) WHERE d.origin = 'annals' "
                            "AND d.place_id <> '' AND d.facts CONTAINS 'place:' "
                            "RETURN count(d)")[0][0]
        check("annals deeds with a place carry a place: fact", placed > 0,
              str(placed))
        # roll_secret_knowers: idempotent
        secret_souls = [r[0] for r in rows(
            conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                  "WHERE d.origin = 'worldgen' AND r.role IN ['actor', 'partner'] "
                  "AND NOT 'Player' IN c.roles RETURN DISTINCT c.id "
                  "ORDER BY c.id LIMIT 40")]

        def rolled_set():
            return sorted((r[0], r[1]) for r in rows(
                conn, "MATCH (k:Character)-[r:KNOWS_DEED]->(d:Deed) "
                      "WHERE d.origin = 'worldgen' AND r.via = 'worldgen' "
                      "RETURN k.id, d.id"))
        for x in secret_souls:
            annals.roll_secret_knowers(conn, x, start)
        once = rolled_set()
        again = sum(annals.roll_secret_knowers(conn, x, start)
                    for x in secret_souls)
        check("roll_secret_knowers twice yields the same knower set",
              rolled_set() == once and again == 0,
              f"{len(once)} vs {len(rolled_set())}, second pass wrote {again}")
    finally:
        del conn
        db.close()

    # --- D. deterministic: the same run on a fresh copy -------------------------
    db2 = kuzu.Database(copy_db)
    conn2 = kuzu.Connection(db2)
    try:
        w3 = annals._World(conn2, start)
        _l, circle3, others3 = pick_sample(conn2, w3)
        sample3 = sorted(set(circle3) | set(others3))
        check("the copy draws the same sample", sample3 == sample)
        run_annals(conn2, start, sample3)
        b_ids = annals_deeds(conn2)
        check("a fresh run on a copy makes identical deeds (ids, minutes, facts)",
              b_ids == a_ids, f"{len(a_ids)} vs {len(b_ids)}; only in A "
              f"{sorted(set(a_ids) - set(b_ids))[:3]}, only in B "
              f"{sorted(set(b_ids) - set(a_ids))[:3]}")
    finally:
        del conn2
        db2.close()
        try:
            shutil.rmtree(copy_dir, ignore_errors=True)
        except Exception:
            pass
    finish()


if __name__ == "__main__":
    main()
