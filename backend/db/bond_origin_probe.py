"""
bond_origin_probe.py - bf1031: the day a bond began is a deed.

Against an isolated world COPY (any world: nobody is named, every soul it
needs is minted here):
  1. The world doctor (`lover-origins`) gives the lord's lover pair its SECRET
     `lovers_begun` deed - exactly the two as parties and as knowers - and
     applies Against Nature to a same-sex pair (and to nobody for a man-and-
     woman pair), Incestuous to a close-kin one. A lord with TWO lovers gets two
     deeds. A second run changes nothing.
  2. Live: `lovers.bind` writes ONE `lovers_begun` per new tie and never twice
     (a re-bind, an old tie); a same-sex NPC pair is bound like any other; a
     rival who later becomes a lover keeps the one `rivalry_begun` and gains
     the one `lovers_begun`; the door every live friendship and rivalry passes
     (`drama_engine._ensure_flag_edge`, which `familiarity.settle_bonds` calls)
     writes one `friendship_begun` / `rivalry_begun` each, never twice.
  3. The recollection's day (`edge_memory_engine.defining_day`) names the
     deed's year.
"""
import datetime
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import deeds  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import lovers  # noqa: E402
from db import placeholder_generator as pg  # noqa: E402
from db import world_doctors  # noqa: E402
from db import world_paths  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f" -- {detail}" if detail else ""))


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _open_world_copy():
    src = (os.environ.get("SOVEREIGN_PROBE_SRC_DB")
           or os.environ.get("SOVEREIGN_PROBE_WORLD") or world_paths.db_file())
    work_root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="bond_origin_probe_")
    os.makedirs(work_root, exist_ok=True)
    dst_dir = os.path.join(work_root, "world_copy")
    if os.path.exists(dst_dir):
        shutil.rmtree(dst_dir)
    os.makedirs(dst_dir, exist_ok=True)
    if os.path.isdir(src):
        shutil.copytree(src, dst_dir, dirs_exist_ok=True)
        return os.path.join(dst_dir, "world.kuzu")
    db_path = os.path.join(dst_dir, "world.kuzu")
    shutil.copy2(src, db_path)
    if os.path.exists(src + ".wal"):
        shutil.copy2(src + ".wal", db_path + ".wal")
    return db_path


def _mint(conn, cid, name, gender, dob=datetime.date(1030, 3, 3)):
    pg.insert_placeholder_char(conn, cid, name, dob, gender, roles=["Resident"])
    return cid


def _love(conn, a, b):
    for x, y in ((a, b), (b, a)):
        conn.execute("MATCH (p:Character {id: $x}), (q:Character {id: $y}) "
                     "CREATE (p)-[:IS_LOVER]->(q)", {"x": x, "y": y})


def _deeds_of(conn, kind, a, b):
    return [r[0] for r in _rows(
        conn, "MATCH (x:Character {id: $a})-[:INVOLVED_IN]->(d:Deed)"
              "<-[:INVOLVED_IN]-(y:Character {id: $b}) WHERE d.kind = $k "
              "RETURN DISTINCT d.id ORDER BY d.id", {"a": a, "b": b, "k": kind})]


def _knowers(conn, did):
    return {r[0] for r in _rows(
        conn, "MATCH (k:Character)-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN k.id",
        {"d": did})}


def _parties(conn, did):
    return {r[0] for r in _rows(
        conn, "MATCH (k:Character)-[:INVOLVED_IN]->(d:Deed {id: $d}) RETURN k.id",
        {"d": did})}


def _traits(conn, cid):
    r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.hidden_traits", {"c": cid})
    return list(r[0][0] or []) if r else []


def main():
    db_path = _open_world_copy()
    print(f"bond_origin_probe against {db_path}")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    deeds.ensure_schema(conn)

    prow = _rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                       "RETURN p.id, p.gender ORDER BY p.id LIMIT 1")
    pid, pgender = prow[0][0], prow[0][1]
    other_gender = "Male" if str(pgender).lower().startswith("f") else "Female"

    # ---- 1. the doctor ----------------------------------------------------
    same = _mint(conn, "ch_probe_bo_same", "Probe Samesex", pgender)
    opp = _mint(conn, "ch_probe_bo_opp", "Probe Oppsex", other_gender)
    kin = _mint(conn, "ch_probe_bo_kin", "Probe Kinlover", other_gender)
    conn.execute("MATCH (c:Character {id: $c}), (p:Character {id: $p}) "
                 "CREATE (c)-[:IS_CHILD_OF]->(p)", {"c": kin, "p": pid})
    for lv in (same, opp, kin):
        _love(conn, pid, lv)
    opp_before = _traits(conn, opp)

    world_doctors._mig_lover_origins(conn)
    made = {}
    for name, lv in (("same-sex", same), ("opposite-sex", opp), ("kin", kin)):
        ids = _deeds_of(conn, "lovers_begun", pid, lv)
        made[lv] = ids
        check(f"doctor: the lord and his {name} lover share ONE lovers_begun",
              len(ids) == 1, str(ids))
        if ids:
            check(f"doctor: {name} deed has exactly the two as parties",
                  _parties(conn, ids[0]) == {pid, lv}, str(_parties(conn, ids[0])))
            check(f"doctor: {name} deed is known to exactly the two",
                  _knowers(conn, ids[0]) == {pid, lv}, str(_knowers(conn, ids[0])))
            row = _rows(conn, "MATCH (d:Deed {id: $d}) RETURN d.minute, d.origin",
                        {"d": ids[0]})[0]
            check(f"doctor: {name} deed is dated in the past",
                  0 < int(row[0]) < de.now_abs(conn), str(row))
    check("doctor: a same-sex pair both gain Against Nature",
          "Against Nature" in _traits(conn, same) and "Against Nature" in _traits(conn, pid))
    check("doctor: a man-and-woman pair gains no Against Nature",
          "Against Nature" not in _traits(conn, opp)
          or "Against Nature" in opp_before)
    check("doctor: a close-kin lover pair both gain Incestuous",
          "Incestuous" in _traits(conn, kin) and "Incestuous" in _traits(conn, pid),
          str(_traits(conn, kin)))
    n_before = _rows(conn, "MATCH (d:Deed) WHERE d.kind = 'lovers_begun' RETURN count(d)")[0][0]
    world_doctors._mig_lover_origins(conn)
    n_after = _rows(conn, "MATCH (d:Deed) WHERE d.kind = 'lovers_begun' RETURN count(d)")[0][0]
    check("doctor: a second run writes nothing", n_before == n_after, f"{n_before} -> {n_after}")
    check("doctor: and keeps the traits single",
          _traits(conn, same).count("Against Nature") == 1)

    # ---- 2. live ----------------------------------------------------------
    # Live bonds write a deed for the LORD's pairs only (life_deeds.bond_begun:
    # the realm's NPC pairs settle bonds daily and keep their history in the
    # recollection; a deed each would grow the Deed table without end).
    n2 = _mint(conn, "ch_probe_bo_n2", "Probe Nonebe", other_gender)
    check("live: bind writes a tie", lovers.bind(conn, pid, n2) is True)
    ids = _deeds_of(conn, "lovers_begun", pid, n2)
    check("live: the lord's new lover gives ONE lovers_begun", len(ids) == 1, str(ids))
    if ids:
        check("live: known to the two alone", _knowers(conn, ids[0]) == {pid, n2},
              str(_knowers(conn, ids[0])))
    lovers.bind(conn, n2, pid)
    lovers.bind(conn, pid, n2)
    check("live: binding again never writes a second",
          len(_deeds_of(conn, "lovers_begun", pid, n2)) == 1)

    r2 = _mint(conn, "ch_probe_bo_r2", "Probe Rivalb", other_gender)
    de._ensure_flag_edge(conn, pid, r2, "IS_RIVAL")
    de._ensure_flag_edge(conn, r2, pid, "IS_RIVAL")
    check("live: a new rivalry with the lord writes ONE rivalry_begun",
          len(_deeds_of(conn, "rivalry_begun", pid, r2)) == 1)
    lovers.bind(conn, pid, r2)
    check("live: the rival who becomes a lover gains ONE lovers_begun",
          len(_deeds_of(conn, "lovers_begun", pid, r2)) == 1)
    check("live: and keeps its one rivalry_begun",
          len(_deeds_of(conn, "rivalry_begun", pid, r2)) == 1)

    f2 = _mint(conn, "ch_probe_bo_f2", "Probe Friendb", "Male")
    de._ensure_flag_edge(conn, pid, f2, "IS_FRIEND")
    de._ensure_flag_edge(conn, f2, pid, "IS_FRIEND")
    fid = _deeds_of(conn, "friendship_begun", pid, f2)
    check("live: a new friendship with the lord writes ONE friendship_begun",
          len(fid) == 1, str(fid))
    de._delete_flag_edge(conn, pid, f2, "IS_FRIEND")
    de._ensure_flag_edge(conn, pid, f2, "IS_FRIEND")
    check("live: a friendship made, unmade and made again stays one deed",
          len(_deeds_of(conn, "friendship_begun", pid, f2)) == 1)

    a1 = _mint(conn, "ch_probe_bo_a1", "Probe Npca", "Male")
    a2 = _mint(conn, "ch_probe_bo_a2", "Probe Npcb", "Female")
    de._ensure_flag_edge(conn, a1, a2, "IS_FRIEND")
    de._ensure_flag_edge(conn, a1, a2, "IS_RIVAL")
    lovers.bind(conn, a1, a2)
    check("live: a bond between two NPCs writes no deed",
          not any(_deeds_of(conn, k, a1, a2)
                  for k in ("friendship_begun", "rivalry_begun", "lovers_begun")))

    # ---- 3. the recollection names the deed's year ------------------------
    try:
        from db import edge_memory_engine as eme
        year = datetime.date.fromordinal(max(1, int(_rows(
            conn, "MATCH (d:Deed {id: $d}) RETURN d.minute", {"d": made[same][0]})[0][0]) // 1440)).year
        this_year = de.game_clock(conn)[0].year
        a_card = {"id": pid, "name": "Lord", "gender": pgender, "dob": "1030-03-03"}
        b_card = {"id": same, "name": "Same", "gender": pgender, "dob": "1030-03-03"}
        hit = eme.defining_day(conn, a_card, b_card, {"is_lover": True}, this_year)
        check("recollection: defining_day names the lovers_begun year",
              bool(hit) and str(year) in list(hit[1].values())[0], str(hit))
    except Exception as exc:
        check("recollection: defining_day ran", False, repr(exc))

    # ---- 4. Against Nature is judged by the VIEWER (user, 2026-11-04) ------
    try:
        from db import religion as _rel
        from db import familiarity as _fam
        from db import virtues as _V
        _rel.ensure_religions(conn)
        sis = _mint(conn, "ch_probe_bo_sis", "Probe Sister", "Female")
        cat = _mint(conn, "ch_probe_bo_cat", "Probe Catholic", "Female")
        lov = _mint(conn, "ch_probe_bo_lov", "Probe Lover", "Female")
        ksis = _mint(conn, "ch_probe_bo_ksis", "Probe KnowerSister", "Male")
        kcat = _mint(conn, "ch_probe_bo_kcat", "Probe KnowerCatholic", "Male")
        # fresh knowers for the deed: esteem moves once a day per pole
        ksis2 = _mint(conn, "ch_probe_bo_ksis2", "Probe KnowerSisterTwo", "Male")
        kcat2 = _mint(conn, "ch_probe_bo_kcat2", "Probe KnowerCatholicTwo", "Male")
        for cid, rid in ((sis, "rel_matriarchal"), (ksis, "rel_matriarchal"),
                         (ksis2, "rel_matriarchal"), (kcat2, "rel_catholic"),
                         (cat, "rel_catholic"), (kcat, "rel_catholic")):
            conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                         "CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": cid, "r": rid})
        for k in (ksis, kcat, ksis2, kcat2):
            conn.execute("MATCH (c:Character {id: $c}) SET c.values = ['Chaste', 'Zealous']",
                         {"c": k})
        check("viewer: the Sister is exempt, the Catholic is not",
              deeds.against_nature_exempt_soul(conn, sis)
              and not deeds.against_nature_exempt_soul(conn, cat))
        # the trait is a FACT and the pairing marker: a Sister keeps it too
        deeds.intimacy_traits(conn, sis, lov)
        check("viewer: a Sister's same-sex intimacy still stamps Against Nature",
              "Against Nature" in _traits(conn, sis) and "Against Nature" in _traits(conn, lov),
              str((_traits(conn, sis), _traits(conn, lov))))
        # P7 (bugs-1124): the pair table is per soul, and the card (seen from ONE side)
        # shows Against Nature on the lover that deed covers
        _pt = deeds.pair_traits(conn, sis, lov, wed={sis: False, lov: True})
        check("pair table: same-sex gives both Against Nature, Adulterer only the wed one",
              "Against Nature" in _pt[sis] and "Against Nature" in _pt[lov]
              and "Adulterer" in _pt[lov] and "Adulterer" not in _pt[sis], str(_pt))
        try:
            import player_api as _pa
            _pa.configure(conn)
            _lord = _mint(conn, "ch_probe_bo_lordp", "Probe Lord", "Female")
            _kin = _mint(conn, "ch_probe_bo_p7kin", "Probe Kinswoman", "Female")
            conn.execute("MATCH (c:Character) WHERE c.id IN [$a, $b] SET c.hidden_traits = ['Against Nature']",
                         {"a": _lord, "b": _kin})
            _lb = deeds.record(conn, "lovers_begun", _lord, partner_ids=[_kin], minute=50)
            check("card: the lord sees Against Nature on his same-sex lover (lovers_begun, via 'did')",
                  _pa._deed_known_hidden(_lord, _kin, ["Against Nature"]) == ["Against Nature"])
            _obs = _mint(conn, "ch_probe_bo_p7obs", "Probe Observer", "Female")
            deeds.learn(conn, _obs, _lb, "told", minute=60, queue=False)
            check("card: a told lovers_begun deed does NOT reveal Against Nature",
                  _pa._deed_known_hidden(_obs, _kin, ["Against Nature"]) == [])
            conn.execute("MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed {id: $d}) DELETE r",
                         {"p": _obs, "d": _lb})
            deeds.learn(conn, _obs, _lb, "saw", minute=61, queue=False)
            check("card: the same lovers_begun deed learned by 'saw' DOES reveal Against Nature",
                  _pa._deed_known_hidden(_obs, _kin, ["Against Nature"]) == ["Against Nature"])
        except Exception as _exc:
            check("card: P7 case ran", False, repr(_exc))
        check("viewer: no strip / exemption doctor remains",
              not hasattr(deeds, "strip_exempt_against_nature")
              and "against-nature-exempt" not in [d.name for d in world_doctors.REGISTRY])
        # (a) the learned trait: judged by the knower's faith
        for k in (ksis, kcat):
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:ESTEEM_OF {score: 0, reproach: false, admires: false, rolled: ''}]->(b)",
                         {"a": k, "b": sis})
        try:
            _fam.ensure_fact(conn, ksis, sis, "hidden_trait", via="told", minute=1,
                            claim="she is against nature")
            _fam.ensure_fact(conn, kcat, sis, "hidden_trait", via="told", minute=1,
                            claim="she is against nature")
        except Exception as exc:
            print("   (ensure_fact:", exc, ")")
        e_sis = _V.esteem_row(conn, ksis, sis)["score"]
        e_cat = _V.esteem_row(conn, kcat, sis)["score"]
        check("viewer: a Sister knower's esteem of an Against Nature soul does not fall",
              e_sis >= 0, f"sis={e_sis} cat={e_cat}")
        check("viewer: a Catholic knower's esteem of her falls",
              e_cat < 0, f"sis={e_sis} cat={e_cat}")
        # (b) the deed the pair was dealt as: the Sister knower is unmoved
        did = deeds.record(conn, "intimacy", sis, partner_ids=[lov],
                           origin="worldgen", ref_id="Against Nature", minute=100)
        base = {k: _V.esteem_row(conn, k, sis)["score"] for k in (ksis2, kcat2)}
        for k in (ksis2, kcat2):
            deeds._esteem_judge(conn, k, deeds.get(conn, did), "saw")
        d_sis = _V.esteem_row(conn, ksis2, sis)["score"] - base[ksis2]
        d_cat = _V.esteem_row(conn, kcat2, sis)["score"] - base[kcat2]
        check("viewer: the Against Nature bed moves a Sister knower not at all",
              d_sis == 0, f"sis={d_sis} cat={d_cat}")
        check("viewer: ... and still moves a Catholic knower down",
              d_cat < 0, f"sis={d_sis} cat={d_cat}")
        # (c) the knower's line of the secret
        sec = deeds.record(conn, "concealment", sis, origin="worldgen",
                           ref_id="Against Nature", minute=100)
        line_s = deeds.render_known(conn, ksis, deeds.get(conn, sec), "told", 200)
        line_c = deeds.render_known(conn, kcat, deeds.get(conn, sec), "told", 200)
        check("viewer: the Catholic is told the lover the faith forbids",
              "the faith forbids" in line_c, line_c)
        check("viewer: the Sister is not told of a sin",
              "forbids" not in line_s and "lover of their own sex" in line_s, line_s)
        # (d) a LIVE same-sex intimacy (no ref_id) is judged by the viewer too,
        # in esteem, in opinion/trust, and in the stance written on learning
        # (bf1104c review W5). Adultery still judges for everyone.
        def _stance(k, d):
            r = _rows(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                            "RETURN r.stance", {"c": k, "d": d})
            return (r[0][0] if r else None) or ""
        live = deeds.record(conn, "intimacy", sis, partner_ids=[lov], minute=300)
        check("viewer: a live same-sex deed carries no ref_id", not (deeds.get(conn, live).get("ref_id") or ""))
        ks3 = _mint(conn, "ch_probe_bo_ks3", "Probe KnowerSisterThree", "Male")
        kc3 = _mint(conn, "ch_probe_bo_kc3", "Probe KnowerCatholicThree", "Male")
        for cid, rid in ((ks3, "rel_matriarchal"), (kc3, "rel_catholic")):
            conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                         "CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": cid, "r": rid})
            conn.execute("MATCH (c:Character {id: $c}) SET c.values = ['Chaste', 'Zealous']",
                         {"c": cid})
        for k in (ks3, kc3):      # a friend of the doer: a stake that would sway a Catholic
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                         "CREATE (a)-[:IS_FRIEND]->(b)", {"a": k, "b": sis})
        ld = deeds.get(conn, live)
        check("viewer: live same-sex helper: Sister exempt, Catholic not",
              deeds._exempt_same_sex_deed(conn, ks3, ld) and not deeds._exempt_same_sex_deed(conn, kc3, ld))
        b3 = {k: _V.esteem_row(conn, k, sis)["score"] for k in (ks3, kc3)}
        for k in (ks3, kc3):
            deeds.learn(conn, k, live, "told", minute=310)
        e3s = _V.esteem_row(conn, ks3, sis)["score"] - b3[ks3]
        e3c = _V.esteem_row(conn, kc3, sis)["score"] - b3[kc3]
        check("viewer: a live same-sex deed costs a Sister knower no esteem", e3s == 0, f"sis={e3s} cat={e3c}")
        check("viewer: ... and costs a Catholic knower esteem", e3c < 0, f"sis={e3s} cat={e3c}")
        o3s = deeds._score(conn, ks3, sis, "OPINION_OF") or 0
        o3c = deeds._score(conn, kc3, sis, "OPINION_OF") or 0
        t3s = deeds._score(conn, ks3, sis, "TRUST_OF") or 0
        check("viewer: a live same-sex deed moves a Sister knower's opinion/trust not at all",
              o3s == 0 and t3s == 0, f"op={o3s} trust={t3s}")
        check("viewer: the Sister's stance is neutral, the Catholic's is not",
              _stance(ks3, live) == "neutral" and _stance(kc3, live) != "neutral",
              f"sis={_stance(ks3, live)!r} cat={_stance(kc3, live)!r}")
        # a same-sex ADULTERY (married_other) is still judged by the Sister
        adu = deeds.record(conn, "intimacy", sis, partner_ids=[lov], minute=400,
                           facts=["married_other"])
        ks4 = _mint(conn, "ch_probe_bo_ks4", "Probe KnowerSisterFour", "Male")
        conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) "
                     "CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"c": ks4, "r": "rel_matriarchal"})
        conn.execute("MATCH (c:Character {id: $c}) SET c.values = ['Chaste', 'Zealous']", {"c": ks4})
        check("viewer: same-sex adultery is never exempt",
              not deeds._exempt_same_sex_deed(conn, ks4, deeds.get(conn, adu)))
        b4 = _V.esteem_row(conn, ks4, sis)["score"]
        deeds.learn(conn, ks4, adu, "told", minute=410)
        e4 = _V.esteem_row(conn, ks4, sis)["score"] - b4
        check("viewer: a Sister knower still judges a same-sex adultery", e4 < 0, f"esteem={e4}")
        # a Traitor secret says what it is, and how the lord knows (W7)
        tsec = deeds.record(conn, "concealment", lov, origin="worldgen", ref_id="Traitor", minute=100)
        line_t = deeds.render_known(conn, kcat, deeds.get(conn, tsec), "told", 200)
        check("viewer: a Traitor secret renders with what it is and how it is known",
              "treason" in line_t and line_t.startswith("You were told that"), line_t)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("viewer: section ran", False, repr(exc))

    conn.close()
    db.close()
    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
