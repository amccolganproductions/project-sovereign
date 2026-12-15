"""
paternity_probe.py — offline probe for legal vs biological parentage and Secret Child deeds.

Run through the probe runner (which supplies an isolated world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe paternity_probe
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import world_paths  # noqa: E402
from db import deeds  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import life_deeds  # noqa: E402
from db import lifecycle_engine as lc  # noqa: E402
from db import paternity  # noqa: E402
from db import religion_mechanics as rm  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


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


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def mother_row(conn, cid, due, by):
    r = one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, c.dob, c.gender, "
                  "coalesce(c.is_noble, false), coalesce(c.is_placeholder, false), "
                  "c.roles", {"c": cid})
    return {"cid": cid, "name": r[0], "dob": r[1], "gender": r[2],
            "noble": bool(r[3]), "placeholder": bool(r[4]),
            "roles": list(r[5] or []), "due": due, "by": by}


def deliver(conn, mother, sire, due, since):
    conn.execute("MATCH (c:Character {id: $c}) SET c.pregnant_due = $d, "
                 "c.pregnant_by = $b, c.pregnant_since = $s",
                 {"c": mother, "d": due, "b": sire or "", "s": since})
    before = {r[0] for r in rows(conn, "MATCH (c:Character) RETURN c.id")}
    lc._give_birth(conn, mother_row(conn, mother, due, sire),
                   due.toordinal(), [], {})
    new = sorted({r[0] for r in rows(conn, "MATCH (c:Character) RETURN c.id")} - before)
    return new[0] if new else None


def _ancestors_2gen(conn, cid):
    p1 = paternity.legal_parents_of(conn, cid) | paternity.bio_parents_of(conn, cid)
    p2 = {g for p in p1 for g in (paternity.legal_parents_of(conn, p) | paternity.bio_parents_of(conn, p))}
    return p1, p2


def _are_kin(conn, a_id, b_id):
    if not a_id or not b_id:
        return False
    if a_id == b_id:
        return True
    da = (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.dynasty, '')", {"c": a_id}) or [""])[0]
    db = (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.dynasty, '')", {"c": b_id}) or [""])[0]
    if da and db and da == db:
        return True
    pa, ga = _ancestors_2gen(conn, a_id)
    pb, gb = _ancestors_2gen(conn, b_id)
    if (pa & pb) or (ga & gb) or (a_id in (pb | gb)) or (b_id in (pa | ga)) or (ga & pb) or (gb & pa):
        return True
    return paternity.blood_kin(conn, a_id, b_id)


def _religion_id(conn, cid):
    r = one(conn, "MATCH (c:Character {id: $c})-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                  "RETURN r.id ORDER BY r.id LIMIT 1", {"c": cid})
    return r[0] if r else ""


def _knows(conn, cid, did):
    return bool(one(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->"
                          "(d:Deed {id: $d}) RETURN c.id ORDER BY c.id LIMIT 1",
                    {"c": cid, "d": did}))


def _knows_any_sc(conn, cid):
    return bool(one(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->"
                          "(d:Deed) WHERE d.ref_id = 'Secret Child' "
                          "RETURN d.id ORDER BY d.id LIMIT 1",
                    {"c": cid}))


def _pick_couple(conn, d0, exclude, prefer_titled_h=False, prefer_m_dyn=False):
    titled = {r[0] for r in rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN c.id")} \
        if prefer_titled_h else set()
    couples = []
    for m_id, h_id, m_roles, h_roles, m_dyn, h_dyn in rows(
        conn, "MATCH (h:Character)-[:MARRIED_TO]-(m:Character) "
              "WHERE m.gender = 'Female' AND h.gender = 'Male' "
              "AND coalesce(m.is_dead, false) = false AND coalesce(h.is_dead, false) = false "
              "AND m.pregnant_due IS NULL AND coalesce(m.pregnant_by, '') = '' "
              "RETURN DISTINCT m.id, h.id, m.roles, h.roles, "
              "coalesce(m.dynasty, ''), coalesce(h.dynasty, '') ORDER BY m.id, h.id"):
        if m_id in exclude or h_id in exclude:
            continue
        if _knows_any_sc(conn, m_id) or _knows_any_sc(conn, h_id):
            continue
        age = deeds.age_now(conn, m_id, at_date=d0)
        if age is None or not (18 <= age <= 40):
            continue
        if len(rm.spouses_of(conn, m_id)) != 1 or rm.patron_of(conn, m_id):
            continue
        if rm.marriage_is_matrilineal(conn, h_id, m_id):
            continue
        is_pl = "Player" in (m_roles or []) or "Player" in (h_roles or [])
        couples.append((
            is_pl,
            0 if (prefer_titled_h and h_id in titled) else 1,
            0 if (prefer_m_dyn and m_dyn) else 1,
            0 if h_dyn else 1,
            m_id,
            h_id,
        ))
    couples.sort()
    return (couples[0][4], couples[0][5]) if couples else (None, None)


def _pick_lover(conn, d0, m_id, h_id, exclude, prefer_dyn=False, require_unwed=False):
    widowed = {r[0] for r in rows(conn, "MATCH (a:Character)-[:WIDOW_OF]->(:Character) RETURN a.id")} \
        if paternity._has_table(conn, "WIDOW_OF") else set()
    lovers = []
    for c_id, c_roles, c_dyn in rows(
        conn, "MATCH (c:Character) WHERE c.gender = 'Male' "
              "AND coalesce(c.is_dead, false) = false "
              "RETURN c.id, c.roles, coalesce(c.dynasty, '') ORDER BY c.id"):
        if c_id in exclude or c_id in (m_id, h_id):
            continue
        if _knows_any_sc(conn, c_id):
            continue
        age = deeds.age_now(conn, c_id, at_date=d0)
        if age is None or not (18 <= age <= 50):
            continue
        if _are_kin(conn, m_id, c_id) or _are_kin(conn, h_id, c_id):
            continue
        unwed = not rm.spouses_of(conn, c_id) and not rm.betrothed_of(conn, c_id) and c_id not in widowed
        if require_unwed and not unwed:
            continue
        lovers.append((
            "Player" in (c_roles or []),
            0 if unwed else 1,
            0 if (prefer_dyn and c_dyn) else 1,
            c_id,
        ))
    lovers.sort()
    return lovers[0][3] if lovers else None


def _pick_public_bastard(conn, exclude=()):
    for (cid,) in rows(
        conn,
        "MATCH (c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "AND coalesce(c.birth_status, '') = 'bastard' "
        "RETURN c.id ORDER BY c.id",
    ):
        if not cid or cid in exclude:
            continue
        prows = rows(
            conn,
            "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) "
            "RETURN DISTINCT p.id, coalesce(p.gender, '') ORDER BY p.id",
            {"c": cid},
        )
        if len(prows) != 2:
            continue
        females = [p_id for p_id, g in prows if p_id and g == "Female"]
        males = [p_id for p_id, g in prows if p_id and g == "Male"]
        if len(females) != 1 or len(males) != 1:
            continue
        mother, sire = females[0], males[0]
        if mother in exclude or sire in exclude:
            continue
        if one(
            conn,
            "MATCH (m:Character {id: $m})-[:MARRIED_TO]-(s:Character {id: $s}) "
            "RETURN m.id ORDER BY m.id LIMIT 1",
            {"m": mother, "s": sire},
        ):
            continue
        sc_pair = one(
            conn,
            "MATCH (m:Character {id: $m})-[rm:INVOLVED_IN]->(d:Deed)"
            "<-[rs:INVOLVED_IN]-(s:Character {id: $s}) "
            "WHERE d.ref_id = 'Secret Child' "
            "AND rm.role IN ['actor', 'partner'] "
            "AND rs.role IN ['actor', 'partner'] "
            "RETURN d.id ORDER BY d.id LIMIT 1",
            {"m": mother, "s": sire},
        )
        sc_child = one(
            conn,
            "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed) "
            "WHERE d.ref_id = 'Secret Child' "
            "RETURN d.id ORDER BY d.id LIMIT 1",
            {"c": cid},
        )
        if sc_pair or sc_child:
            continue
        return cid, {mother, sire}
    return None, set()


def _pick_unwed(conn, d0, l_id, exclude):
    widowed = {r[0] for r in rows(conn, "MATCH (a:Character)-[:WIDOW_OF]->(:Character) RETURN a.id")} \
        if paternity._has_table(conn, "WIDOW_OF") else set()
    former_spouses = {r[0] for r in rows(conn, "MATCH (a:Character)-[:FORMER_SPOUSE_OF]-(:Character) RETURN a.id")} \
        if paternity._has_table(conn, "FORMER_SPOUSE_OF") else set()
    former_concs = {r[0] for r in rows(conn, "MATCH (a:Character)-[:FORMER_CONCUBINE_OF]->(:Character) RETURN a.id")} \
        if paternity._has_table(conn, "FORMER_CONCUBINE_OF") else set()
    unwed_women = []
    for c_id, c_roles in rows(
        conn, "MATCH (c:Character) WHERE c.gender = 'Female' "
              "AND coalesce(c.is_dead, false) = false AND c.pregnant_due IS NULL "
              "AND coalesce(c.pregnant_by, '') = '' RETURN c.id, c.roles ORDER BY c.id"):
        if c_id in exclude or c_id == l_id:
            continue
        if _knows_any_sc(conn, c_id):
            continue
        age = deeds.age_now(conn, c_id, at_date=d0)
        if age is None or not (18 <= age <= 40):
            continue
        if (rm.spouses_of(conn, c_id) or rm.patron_of(conn, c_id) or rm.betrothed_of(conn, c_id)
                or c_id in widowed or c_id in former_spouses or c_id in former_concs):
            continue
        if _are_kin(conn, l_id, c_id):
            continue
        unwed_women.append(("Player" in (c_roles or []), c_id))
    unwed_women.sort()
    return unwed_women[0][1] if unwed_women else None


def _pick_cast(conn, d0, exclude=()):
    couples = []
    for m_id, h_id, m_roles, h_roles, h_dyn in rows(
        conn, "MATCH (h:Character)-[:MARRIED_TO]-(m:Character) "
              "WHERE m.gender = 'Female' AND h.gender = 'Male' "
              "AND coalesce(m.is_dead, false) = false AND coalesce(h.is_dead, false) = false "
              "AND m.pregnant_due IS NULL AND coalesce(m.pregnant_by, '') = '' "
              "RETURN DISTINCT m.id, h.id, m.roles, h.roles, coalesce(h.dynasty, '') ORDER BY m.id, h.id"):
        if m_id in exclude or h_id in exclude:
            continue
        age = deeds.age_now(conn, m_id, at_date=d0)
        if age is None or not (18 <= age <= 40):
            continue
        if len(rm.spouses_of(conn, m_id)) != 1 or rm.patron_of(conn, m_id):
            continue
        if rm.marriage_is_matrilineal(conn, h_id, m_id):
            continue
        is_pl = "Player" in (m_roles or []) or "Player" in (h_roles or [])
        couples.append((is_pl, 0 if h_dyn else 1, m_id, h_id))
    couples.sort()
    M, H = (couples[0][2], couples[0][3]) if couples else (None, None)

    target_rel = _religion_id(conn, H) or _religion_id(conn, M)
    widowed = {r[0] for r in rows(conn, "MATCH (a:Character)-[:WIDOW_OF]->(:Character) RETURN a.id")} \
        if paternity._has_table(conn, "WIDOW_OF") else set()
    former_spouses = {r[0] for r in rows(conn, "MATCH (a:Character)-[:FORMER_SPOUSE_OF]-(:Character) RETURN a.id")} \
        if paternity._has_table(conn, "FORMER_SPOUSE_OF") else set()
    former_concs = {r[0] for r in rows(conn, "MATCH (a:Character)-[:FORMER_CONCUBINE_OF]->(:Character) RETURN a.id")} \
        if paternity._has_table(conn, "FORMER_CONCUBINE_OF") else set()

    m_fort = life_deeds.home_fort(conn, life_deeds.location_of(conn, M)) if M else ""
    m_household = set(life_deeds.household(conn, m_fort)) if m_fort else set()
    lovers = []
    for c_id, c_roles in rows(conn, "MATCH (c:Character) WHERE c.gender = 'Male' "
                                    "AND coalesce(c.is_dead, false) = false RETURN c.id, c.roles ORDER BY c.id"):
        age = deeds.age_now(conn, c_id, at_date=d0)
        if c_id in exclude or c_id in (M, H) or age is None or not (18 <= age <= 50):
            continue
        if _are_kin(conn, M, c_id) or _are_kin(conn, H, c_id):
            continue
        unwed = not rm.spouses_of(conn, c_id) and not rm.betrothed_of(conn, c_id) and c_id not in widowed
        same_rel = (_religion_id(conn, c_id) == target_rel) if target_rel else True
        lovers.append(("Player" in (c_roles or []), 1 if c_id in m_household else 0,
                       0 if (unwed and same_rel) else 1, c_id))
    lovers.sort()
    L = lovers[0][3] if lovers else None

    unwed_women = []
    for c_id, c_roles in rows(conn, "MATCH (c:Character) WHERE c.gender = 'Female' "
                                    "AND coalesce(c.is_dead, false) = false AND c.pregnant_due IS NULL "
                                    "AND coalesce(c.pregnant_by, '') = '' RETURN c.id, c.roles ORDER BY c.id"):
        age = deeds.age_now(conn, c_id, at_date=d0)
        if c_id in exclude or c_id == M or age is None or not (18 <= age <= 40):
            continue
        if (rm.spouses_of(conn, c_id) or rm.patron_of(conn, c_id) or rm.betrothed_of(conn, c_id)
                or c_id in widowed or c_id in former_spouses or c_id in former_concs):
            continue
        if _are_kin(conn, L, c_id) or _are_kin(conn, M, c_id) or _are_kin(conn, H, c_id):
            continue
        unwed_women.append(("Player" in (c_roles or []), c_id))
    unwed_women.sort()
    U = unwed_women[0][1] if unwed_women else None
    return M, H, L, U


def main():
    print("=== paternity probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    saved_probs = (lc.STILLBIRTH_P, lc.TWINS_P, lc.MATERNAL_DEATH_P)
    lc.STILLBIRTH_P = lc.TWINS_P = lc.MATERNAL_DEATH_P = 0.0
    try:
        de.ensure_schema(conn)
        deeds.configure(conn)
        lc.configure(conn)
        rm.ensure_schema(conn)
        paternity.ensure_schema(conn)

        # Snapshot a worldgen public bastard before settle_worldgen (for P23)
        pub_cid, pub_parents_before = _pick_public_bastard(conn)
        pub_bs_before = (
            (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.birth_status, '')", {"c": pub_cid}) or [""])[0]
            if pub_cid else ""
        )
        pub_exclude = ({pub_cid} | set(pub_parents_before)) if pub_cid else set()

        # P20: settle_worldgen on the probe's world copy (first thing in main, before every other check)
        wg1 = paternity.settle_worldgen(conn)
        print(f"P20 settle_worldgen counts: {wg1}")
        unsettled_by_child = rows(
            conn,
            "MATCH (s:Character)-[:IS_PARENT_OF]->(c:Character)-[rc:INVOLVED_IN]->(d:Deed)"
            "<-[rs:INVOLVED_IN]-(s) "
            "WHERE coalesce(c.is_dead, false) = false "
            "AND coalesce(c.birth_status, '') = 'bastard' "
            "AND s.gender = 'Male' AND d.ref_id = 'Secret Child' "
            "AND rs.role = 'actor' AND rc.role = 'child' "
            "RETURN DISTINCT c.id, s.id, d.id ORDER BY c.id, s.id, d.id",
        )
        unsettled_by_mother = rows(
            conn,
            "MATCH (s:Character)-[:IS_PARENT_OF]->(c:Character)<-[:IS_PARENT_OF]-(m:Character)"
            "-[rm:INVOLVED_IN]->(d:Deed)<-[rs:INVOLVED_IN]-(s) "
            "WHERE coalesce(c.is_dead, false) = false "
            "AND coalesce(c.birth_status, '') = 'bastard' "
            "AND s.gender = 'Male' AND m.gender = 'Female' "
            "AND d.ref_id = 'Secret Child' "
            "AND rs.role = 'actor' AND rm.role = 'partner' "
            "RETURN DISTINCT c.id, s.id, d.id ORDER BY c.id, s.id, d.id",
        )
        unsettled_sc = unsettled_by_child + unsettled_by_mother
        wg2 = paternity.settle_worldgen(conn)
        check(
            "P20 settle_worldgen moves all secret bastards and second run changes nothing",
            not unsettled_sc
            and wg2.get("moved_to_husband") == 0
            and wg2.get("made_sired_unwed") == 0,
            f"wg1={wg1} unsettled={unsettled_sc} wg2={wg2}",
        )
        pub_parents_after_wg = paternity.legal_parents_of(conn, pub_cid) if pub_cid else set()
        pub_bs_after_wg = (
            (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.birth_status, '')", {"c": pub_cid}) or [""])[0]
            if pub_cid else ""
        )

        d0, _m0 = de.game_clock(conn)
        d0 = d0 or datetime.date(1066, 1, 1)
        now_min = int(de.now_abs(conn))

        M, H, L, U = _pick_cast(conn, d0, exclude=pub_exclude)
        check("cast found (M, H, L, U)", all((M, H, L, U)), f"M={M} H={H} L={L} U={U}")
        if not all((M, H, L, U)):
            return

        # P1: married mother M, lover L's child
        due1, since1 = d0, d0 - datetime.timedelta(days=280)
        child1 = deliver(conn, M, L, due1, since1)
        p1_parents = {r[0] for r in rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) RETURN p.id",
                                         {"c": child1})} if child1 else set()
        sired1 = rows(conn, "MATCH (s:Character)-[r:SIRED]->(c:Character {id: $c}) RETURN s.id, r.deed_id",
                      {"c": child1}) if child1 else []
        bs1 = (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.birth_status, '')", {"c": child1}) or [""])[0]
        h_dyn = (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.dynasty, '')", {"c": H}) or [""])[0]
        c1_dyn = (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.dynasty, '')", {"c": child1}) or [""])[0]
        did1 = paternity.secret_child_deed_id(M, L, since1)
        drow1 = one(conn, "MATCH (d:Deed {id: $d}) RETURN d.id, d.ref_id", {"d": did1})
        inv1 = rows(conn, "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed {id: $d}) "
                          "WHERE r.role = 'child' RETURN r.role", {"c": child1, "d": did1}) if child1 else []
        check("P1 IS_PARENT_OF from M and H, not L", p1_parents == {M, H} and L not in p1_parents, str(p1_parents))
        check("P1 (L)-[:SIRED]->(child) exists", len(sired1) == 1 and sired1[0][0] == L, str(sired1))
        check("P1 child.birth_status == 'legitimate'", bs1 == "legitimate", bs1)
        check("P1 child.dynasty equals H's dynasty", (not h_dyn) or c1_dyn == h_dyn, f"{c1_dyn!r} vs {h_dyn!r}")
        check("P1 Secret Child deed exists with ref_id 'Secret Child'",
              bool(drow1) and drow1[1] == "Secret Child", str(drow1))
        check("P1 (child)-[:INVOLVED_IN {role:'child'}]->(deed)", len(inv1) == 1, str(inv1))
        check("P1 M KNOWS_DEED it; L and H do not",
              _knows(conn, M, did1) and not _knows(conn, L, did1) and not _knows(conn, H, did1))

        # P2: unwed mother U pregnant by L
        due2, since2 = d0 + datetime.timedelta(days=1), d0 - datetime.timedelta(days=279)
        child2 = deliver(conn, U, L, due2, since2)
        male_p2 = rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) "
                             "WHERE p.gender = 'Male' RETURN p.id", {"c": child2}) if child2 else [("none",)]
        sired2 = rows(conn, "MATCH (s:Character)-[:SIRED]->(c:Character {id: $c}) RETURN s.id",
                      {"c": child2}) if child2 else []
        bs2 = (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.birth_status, '')", {"c": child2}) or [""])[0]
        check("P2 unwed mother: no male IS_PARENT_OF, SIRED from L, bastard",
              bool(child2) and not male_p2 and [r[0] for r in sired2] == [L] and bs2 == "bastard",
              f"male_p={male_p2} sired={sired2} bs={bs2!r}")

        # P3: her own husband's child (clear and re-pregnant M by H)
        conn.execute("MATCH (c:Character {id: $c}) SET c.pregnant_due = NULL, "
                     "c.pregnant_by = '', c.pregnant_since = NULL", {"c": M})
        sc_before = len(rows(conn, "MATCH (d:Deed) WHERE d.ref_id = 'Secret Child' RETURN d.id"))
        due3, since3 = d0 + datetime.timedelta(days=300), d0 + datetime.timedelta(days=20)
        child3 = deliver(conn, M, H, due3, since3)
        sired3 = rows(conn, "MATCH (s:Character)-[:SIRED]->(c:Character {id: $c}) RETURN s.id",
                      {"c": child3}) if child3 else [("none",)]
        sc_after = len(rows(conn, "MATCH (d:Deed) WHERE d.ref_id = 'Secret Child' RETURN d.id"))
        bs3 = (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.birth_status, '')", {"c": child3}) or [""])[0]
        check("P3 husband's child: no SIRED, no new Secret Child deed, legitimate",
              bool(child3) and not sired3 and sc_after == sc_before and bs3 == "legitimate",
              f"sired={sired3} sc={sc_before}->{sc_after} bs={bs3!r}")

        # P4: replay settle_birth_edges with P1's arguments
        paternity.settle_birth_edges(
            conn, M, child1, H, L, "legitimate", since1.toordinal(), due1.toordinal() * 1440 + 4 * 60)
        sired4 = rows(conn, "MATCH (s:Character)-[:SIRED]->(c:Character {id: $c}) RETURN s.id", {"c": child1})
        inv4 = rows(conn, "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed {id: $d}) "
                          "WHERE r.role = 'child' RETURN r.role", {"c": child1, "d": did1})
        check("P4 replay settle_birth_edges is idempotent (one SIRED, one INVOLVED_IN child)",
              len(sired4) == 1 and len(inv4) == 1, f"sired={len(sired4)} inv={len(inv4)}")

        # P5: bio_parents_of, legal_parents_of, sire_of on P1 child
        check("P5 bio_parents_of == {M, L}; legal_parents_of == {M, H}; sire_of == L",
              paternity.bio_parents_of(conn, child1) == {M, L}
              and paternity.legal_parents_of(conn, child1) == {M, H}
              and paternity.sire_of(conn, child1) == L)

        # P6: blood_kin and religion_mechanics.can_marry refusal by blood
        bk_lineal = paternity.blood_kin(conn, child1, L)
        bk_half_sibs = paternity.blood_kin(conn, child1, child2)
        orig = one(conn, "MATCH (c:Character {id: $c}) RETURN c.dob, c.gender", {"c": child1})
        try:
            conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d, c.gender = 'Female'",
                         {"c": child1, "d": d0 - datetime.timedelta(days=365 * 20)})
            ok_marry, why_marry = rm.can_marry(
                conn, child1, L, as_concubine=False, own_promise_ok=False)
        finally:
            if orig:
                conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d, c.gender = $g",
                             {"c": child1, "d": orig[0], "g": orig[1]})
        check("P6 blood_kin(child1, L) and can_marry refuses lineal blood kin when of age",
              bk_lineal and not ok_marry and why_marry == "they share blood too close",
              f"blood_kin={bk_lineal} can_marry=({ok_marry}, {why_marry!r})")
        check("P6 blood_kin(P1 child, P2 child) is True (half-siblings by same sire)", bk_half_sibs)

        # P7: is_secret_child True at first, then False after 12 unrelated souls learn it
        sec_before = paternity.is_secret_child(conn, child1)
        exclude = {M, H, L, U, child1, child2, child3} | {c for c, _r in deeds.involved(conn, did1)}
        unrelated = [r[0] for r in rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                                              "RETURN c.id ORDER BY c.id") if r[0] not in exclude][:12]
        for knower in unrelated:
            deeds.learn(conn, knower, did1, "told", minute=now_min, feel=False, queue=False)
        sec_after = paternity.is_secret_child(conn, child1)
        check("P7 is_secret_child True then False after 12 unrelated souls learn it",
              sec_before is True and len(unrelated) == 12 and sec_after is False,
              f"before={sec_before} learned={len(unrelated)} after={sec_after}")

        # P8: FORMER_SPOUSE_OF with since NULL on U -> presumed_father returns (None, 'bastard')
        if paternity._has_table(conn, "FORMER_SPOUSE_OF"):
            ex_men = [r[0] for r in rows(conn, "MATCH (c:Character) WHERE c.gender = 'Male' "
                                               "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id")
                      if r[0] not in {H, L, child1, child2, child3}]
            X = ex_men[0]
            for a, b in ((U, X), (X, U)):
                conn.execute("MATCH (p:Character {id: $x}), (q:Character {id: $y}) "
                             "CREATE (p)-[:FORMER_SPOUSE_OF {since: $d, reason: 'test'}]->(q)",
                             {"x": a, "y": b, "d": None})
            lf8, bs8, _f8 = paternity.presumed_father(
                conn, U, L, since2.toordinal(), due2.toordinal())
            check("P8 undated FORMER_SPOUSE_OF on U: presumed_father -> (None, 'bastard')",
                  lf8 is None and bs8 == "bastard", f"lf={lf8!r} bs={bs8!r}")
        else:
            print("NOTE: FORMER_SPOUSE_OF table absent; skipping P8")

        # P9: married woman M pregnant by lover L, driven to 5 months (shows)
        day_ord = d0.toordinal()
        since9 = d0 - datetime.timedelta(days=155)
        due9 = since9 + datetime.timedelta(days=280)
        since9_ord = since9.toordinal()
        conn.execute("MATCH (c:Character {id: $c}) SET c.pregnant_due = $d, "
                     "c.pregnant_by = $b, c.pregnant_since = $s",
                     {"c": M, "d": due9, "b": L, "s": since9})
        paternity.on_conception(conn, M, L, since9_ord, since9_ord * 1440)
        preg9 = lc.pregnancy_of(conn, M, day_ord)
        lc._maybe_miscarry(conn, mother_row(conn, M, due9, L), day_ord, [], {})
        did9 = f"deed_preg_{M}_{since9_ord}"
        drow9 = one(conn, "MATCH (d:Deed {id: $d}) RETURN d.kind, coalesce(d.facts, '')", {"d": did9})
        facts9 = [f for f in ((drow9[1] if drow9 else "") or "").split(",") if f]
        h_via9 = (one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN r.via",
                      {"c": H, "d": did9}) or [""])[0]
        knowers9 = {c for c, _v, _p in deeds.knowers(conn, did9)}
        cast9 = {c for c, _r in deeds.cast_of(conn, did9)}
        check("P9 M at 5m by L: deed_preg exists, kind 'pregnancy', facts contain 'wed'",
              bool(preg9 and preg9.get("shows")) and bool(drow9) and drow9[0] == "pregnancy" and "wed" in facts9,
              f"shows={preg9 and preg9.get('shows')} drow={drow9} facts={facts9}")
        check("P9 H knows pregnancy deed (the presumed father, as a party: did); L not among knowers or cast",
              h_via9 in ("did", "saw") and L not in knowers9 and L not in cast9,
              f"h_via={h_via9!r} L_in_knowers={L in knowers9} L_in_cast={L in cast9}")

        # P10: married woman M pregnant by lover L at 3-4 months (known, not shows)
        since10 = d0 - datetime.timedelta(days=105)
        due10 = since10 + datetime.timedelta(days=280)
        since10_ord = since10.toordinal()
        conn.execute("MATCH (c:Character {id: $c}) SET c.pregnant_due = $d, "
                     "c.pregnant_by = $b, c.pregnant_since = $s",
                     {"c": M, "d": due10, "b": L, "s": since10})
        sc10 = (paternity.on_conception(conn, M, L, since10_ord, since10_ord * 1440)
                or paternity.secret_child_deed_id(M, L, since10_ord))
        preg10 = lc.pregnancy_of(conn, M, day_ord)
        lc._maybe_miscarry(conn, mother_row(conn, M, due10, L), day_ord, [], {})
        m_via10 = (one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN r.via",
                       {"c": M, "d": sc10}) or [""])[0]
        check("P10 M at 3-4m by L: M KNOWS_DEED Secret Child via 'did'; H does not",
              bool(preg10 and preg10.get("known") and not preg10.get("shows"))
              and m_via10 == "did" and not _knows(conn, H, sc10),
              f"preg10={preg10} m_via={m_via10!r} h_knows={_knows(conn, H, sc10)}")
        conn.execute("MATCH (c:Character {id: $c}) SET c.pregnant_due = NULL, "
                     "c.pregnant_by = '', c.pregnant_since = NULL", {"c": M})

        # P11: hard evidence (husband_away on Secret Child deed) -> husband_suspects returns 'pieced'
        since11_ord = (d0 - datetime.timedelta(days=160)).toordinal()
        sc11 = paternity.on_conception(conn, M, L, since11_ord, since11_ord * 1440)
        f11_raw = (one(conn, "MATCH (d:Deed {id: $d}) RETURN coalesce(d.facts, '')", {"d": sc11}) or [""])[0]
        f11_list = [f for f in f11_raw.split(",") if f]
        if "husband_away" not in f11_list:
            f11_list.append("husband_away")
        conn.execute("MATCH (d:Deed {id: $d}) SET d.facts = $f",
                     {"d": sc11, "f": ",".join(f11_list)})
        res11 = paternity.husband_suspects(
            conn, M, H, L, since11_ord, day_ord, day_ord * 1440 + 4 * 60)
        h_k11 = one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                          "RETURN r.via, coalesce(r.belief, '')",
                    {"c": H, "d": sc11})
        check("P11 hard evidence (husband_away): husband_suspects -> 'pieced', H via 'pieced_unknown' belief 'believed'",
              res11 == "pieced" and bool(h_k11) and h_k11[0] == "pieced_unknown" and h_k11[1] == "believed",
              f"res={res11!r} h_k11={h_k11}")

        # P12: false suspicion on a pregnancy BY H himself (no Secret Child deed)
        orig_trust = one(conn, "MATCH (a:Character {id: $a})-[r:TRUST_OF]->(b:Character {id: $b}) RETURN r.score",
                         {"a": H, "b": M})
        orig_vis = (one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits", {"c": H}) or [[]])[0]
        orig_vis = list(orig_vis or [])
        try:
            if orig_trust is not None:
                conn.execute("MATCH (a:Character {id: $a})-[r:TRUST_OF]->(b:Character {id: $b}) SET r.score = -100",
                             {"a": H, "b": M})
            else:
                conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                             "CREATE (a)-[:TRUST_OF {score: -100}]->(b)",
                             {"a": H, "b": M})
            vis12 = orig_vis if "Paranoid" in orig_vis else orig_vis + ["Paranoid"]
            conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $v",
                         {"c": H, "v": vis12})
            res12 = ""
            for s_ord12 in range(1, 401):
                res12 = paternity.husband_suspects(
                    conn, M, H, H, s_ord12, day_ord, day_ord * 1440 + 4 * 60)
                if res12 == "rumour":
                    break
        finally:
            conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $v",
                         {"c": H, "v": orig_vis})
            if orig_trust is not None:
                conn.execute("MATCH (a:Character {id: $a})-[r:TRUST_OF]->(b:Character {id: $b}) SET r.score = $s",
                             {"a": H, "b": M, "s": int(orig_trust[0] or 0)})
            else:
                conn.execute("MATCH (a:Character {id: $a})-[r:TRUST_OF]->(b:Character {id: $b}) DELETE r",
                             {"a": H, "b": M})
        rum_rows = rows(
            conn,
            "MATCH (d:Deed) WHERE coalesce(d.rumour, false) = true AND d.ref_id = 'Secret Child' "
            "RETURN d.id ORDER BY d.id")
        rid12 = rum_rows[-1][0] if rum_rows else ""
        alleged12 = rows(
            conn,
            "MATCH (c:Character {id: $c})-[r:ALLEGED_IN]->(d:Deed {id: $d}) RETURN r.role",
            {"c": M, "d": rid12}) if rid12 else []
        h_via12 = (one(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN r.via",
                       {"c": H, "d": rid12}) or [""])[0] if rid12 else ""
        check("P12 false suspicion: rumour Deed (ref_id 'Secret Child'), M ALLEGED_IN 'partner', H KNOWS_DEED 'pieced_unknown'",
              res12 == "rumour" and bool(rid12)
              and any((r[0] or "") == "partner" for r in alleged12)
              and h_via12 == "pieced_unknown",
              f"res={res12!r} rid={rid12!r} alleged={alleged12} h_via={h_via12!r}")

        # P13: unwed woman U's pregnancy deed has facts 'unwed' and no 'father' role
        since13 = d0 - datetime.timedelta(days=165)
        due13 = since13 + datetime.timedelta(days=280)
        since13_ord = since13.toordinal()
        conn.execute("MATCH (c:Character {id: $c}) SET c.pregnant_due = $d, "
                     "c.pregnant_by = $b, c.pregnant_since = $s",
                     {"c": U, "d": due13, "b": L, "s": since13})
        lc._maybe_miscarry(conn, mother_row(conn, U, due13, L), day_ord, [], {})
        did13 = f"deed_preg_{U}_{since13_ord}"
        drow13 = one(conn, "MATCH (d:Deed {id: $d}) RETURN d.kind, coalesce(d.facts, '')", {"d": did13})
        facts13 = [f for f in ((drow13[1] if drow13 else "") or "").split(",") if f]
        roles13 = [r for _c, r in deeds.involved(conn, did13)]
        conn.execute("MATCH (c:Character {id: $c}) SET c.pregnant_due = NULL, "
                     "c.pregnant_by = '', c.pregnant_since = NULL", {"c": U})
        check("P13 unwed woman's pregnancy deed has facts 'unwed' and no 'father' role",
              bool(drow13) and drow13[0] == "pregnancy" and "unwed" in facts13 and "father" not in roles13,
              f"drow={drow13} facts={facts13} roles={roles13}")

        used = {c for c in (M, H, L, U, child1, child2, child3) if c} | pub_exclude

        # P14: tell — married mother M14 tells husband H14 about born child c14 by lover L14
        M14, H14 = _pick_couple(conn, d0, used)
        used.update(c for c in (M14, H14) if c)
        L14 = _pick_lover(conn, d0, M14, H14, used) if M14 and H14 else None
        if L14:
            used.add(L14)
        due14, since14 = d0 + datetime.timedelta(days=2), d0 - datetime.timedelta(days=278)
        c14 = deliver(conn, M14, L14, due14, since14) if all((M14, H14, L14)) else None
        if c14:
            used.add(c14)
        did14 = paternity.secret_child_deed_id(M14, L14, since14) if all((M14, L14)) else ""
        decs_m14 = paternity.decisions_for(conn, M14) if M14 else []
        dec_tell = next(
            (d for d in decs_m14 if d.get("kind") == "tell_husband" and d.get("deed_id") == did14),
            None,
        )
        dm_tell = paternity.decide_mechanical(conn, M14, dec_tell) if (M14 and dec_tell) else ""
        res14 = paternity.apply(conn, M14, "tell_husband", "told", minute=now_min, deed_id=did14) if M14 else {"ok": False}
        h14_kd = one(
            conn,
            "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
            "RETURN r.via, coalesce(r.belief, '')",
            {"c": H14, "d": did14},
        ) if (H14 and did14) else None
        decs_m14_after = paternity.decisions_for(conn, M14) if M14 else []
        decs_h14 = paternity.decisions_for(conn, H14) if H14 else []
        dec_own = next(
            (d for d in decs_h14 if d.get("kind") == "own_or_deny" and d.get("child") == c14),
            None,
        )
        check(
            "P14 tell: decisions_for(M) lists tell_husband (other=H); apply('told') ok; H KNOWS_DEED 'confessed'/'certain'; M cleared; H lists own_or_deny",
            bool(c14)
            and dec_tell is not None
            and dec_tell.get("other") == H14
            and dec_tell.get("child") == c14
            and bool(res14.get("ok"))
            and bool(h14_kd)
            and h14_kd[0] == "confessed"
            and h14_kd[1] == "certain"
            and not any(d.get("kind") == "tell_husband" or d.get("deed_id") == did14 for d in decs_m14_after)
            and dec_own is not None
            and dec_own.get("deed_id") == did14
            and dec_own.get("other") == M14,
            f"dec_tell={dec_tell} res14={res14} h14_kd={h14_kd} m_after={decs_m14_after} dec_own={dec_own}",
        )

        # P15: own — 3 other souls know the deed first; apply(H, 'own_or_deny', 'owned') keeps legal parent & legitimate, hushes all 3
        dm_own = paternity.decide_mechanical(conn, H14, dec_own) if (H14 and dec_own) else ""
        skip15 = used | ({c for c, _r in deeds.involved(conn, did14)} if did14 else set())
        hush_souls = [
            r[0]
            for r in rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id")
            if r[0] not in skip15 and not _knows(conn, r[0], did14)
        ][:3] if did14 else []
        for ks in hush_souls:
            deeds.learn(conn, ks, did14, "told", minute=now_min, feel=False, queue=False)
        res15 = paternity.apply(conn, H14, "own_or_deny", "owned", minute=now_min, deed_id=did14) if H14 else {"ok": False}
        h14_is_parent = H14 in paternity.legal_parents_of(conn, c14) if (H14 and c14) else False
        bs15 = (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.birth_status, '')", {"c": c14}) or [""])[0] if c14 else ""
        hush_rows = [
            one(
                conn,
                "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                "RETURN coalesce(r.hushed_by, ''), coalesce(r.hush_how, '')",
                {"c": ks, "d": did14},
            )
            for ks in hush_souls
        ]
        check(
            "P15 own: apply(H, 'own_or_deny', 'owned') keeps IS_PARENT_OF & 'legitimate', hushes 3 knowers (hushed_by=H, hush_how='asked')",
            bool(res15.get("ok"))
            and h14_is_parent
            and bs15 == "legitimate"
            and len(hush_souls) == 3
            and all(hr and hr[0] == H14 and hr[1] == "asked" for hr in hush_rows),
            f"res15={res15} parent={h14_is_parent} bs={bs15!r} hush_rows={hush_rows}",
        )

        # P16: deny — fresh cuckoo child C2 with husband H2 who knows deed 'confessed' by M2
        M2, H2 = _pick_couple(conn, d0, used, prefer_titled_h=True, prefer_m_dyn=True)
        used.update(c for c in (M2, H2) if c)
        L2 = _pick_lover(conn, d0, M2, H2, used) if M2 and H2 else None
        if L2:
            used.add(L2)
        due16, since16 = d0 + datetime.timedelta(days=3), d0 - datetime.timedelta(days=277)
        C2 = deliver(conn, M2, L2, due16, since16) if all((M2, H2, L2)) else None
        if C2:
            used.add(C2)
            c2_roles_pre = list((one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": C2}) or [[]])[0] or [])
            if "Heir" not in c2_roles_pre:
                conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": C2, "r": c2_roles_pre + ["Heir"]})
        did16 = paternity.secret_child_deed_id(M2, L2, since16) if all((M2, L2)) else ""
        if M2 and H2 and did16:
            paternity.tell(conn, M2, H2, did16, now_min)
        res16 = paternity.apply(conn, H2, "own_or_deny", "denied", minute=now_min, deed_id=did16) if H2 else {"ok": False}
        has_p2c = bool(
            one(
                conn,
                "MATCH (h:Character {id: $h})-[:IS_PARENT_OF]->(c:Character {id: $c}) RETURN c.id ORDER BY c.id LIMIT 1",
                {"h": H2, "c": C2},
            )
        ) if (H2 and C2) else True
        has_c2p = bool(
            one(
                conn,
                "MATCH (c:Character {id: $c})-[:IS_CHILD_OF]->(h:Character {id: $h}) RETURN c.id ORDER BY c.id LIMIT 1",
                {"h": H2, "c": C2},
            )
        ) if (H2 and C2) else True
        bs16 = (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.birth_status, '')", {"c": C2}) or [""])[0] if C2 else ""
        c2_roles = list((one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": C2}) or [[]])[0] or []) if C2 else ["Heir"]
        c2_heir_to_h2 = rows(
            conn,
            "MATCH (c:Character {id: $c})-[:HEIR_TO]->(t:TitleNode)<-[:HOLDS_TITLE]-(h:Character {id: $h}) "
            "RETURN t.id ORDER BY t.id",
            {"c": C2, "h": H2},
        ) if (H2 and C2) else [("bad",)]
        m2_dyn = (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.dynasty, '')", {"c": M2}) or [""])[0] if M2 else ""
        c2_dyn = (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.dynasty, '')", {"c": C2}) or [""])[0] if C2 else ""
        sired16 = rows(
            conn,
            "MATCH (s:Character {id: $l})-[:SIRED]->(c:Character {id: $c}) RETURN s.id",
            {"l": L2, "c": C2},
        ) if (L2 and C2) else []
        check(
            "P16 deny: no IS_PARENT_OF/IS_CHILD_OF with H2, bastard, no Heir role or HEIR_TO H2's titles, M2's dynasty, SIRED from L2 kept",
            bool(C2)
            and bool(res16.get("ok"))
            and not has_p2c
            and not has_c2p
            and bs16 == "bastard"
            and "Heir" not in c2_roles
            and not c2_heir_to_h2
            and ((not m2_dyn) or c2_dyn == m2_dyn)
            and len(sired16) == 1,
            f"res16={res16} p2c={has_p2c} c2p={has_c2p} bs={bs16!r} roles={c2_roles} heir_to={c2_heir_to_h2} dyn=({c2_dyn!r} vs {m2_dyn!r}) sired={sired16}",
        )

        # P17: deny on a FALSE suspicion — husband H3's own child C3 (no Secret Child deed), rumour deed believed
        M3, H3 = _pick_couple(conn, d0, used)
        used.update(c for c in (M3, H3) if c)
        due17, since17 = d0 + datetime.timedelta(days=4), d0 - datetime.timedelta(days=276)
        C3 = deliver(conn, M3, H3, due17, since17) if all((M3, H3)) else None
        if C3:
            used.add(C3)
        no_sc17 = not one(
            conn,
            "MATCH (d:Deed {id: $d}) RETURN d.id",
            {"d": paternity.secret_child_deed_id(M3, H3, since17)},
        ) if all((M3, H3)) else False
        orig_trust17 = one(
            conn,
            "MATCH (a:Character {id: $a})-[r:TRUST_OF]->(b:Character {id: $b}) RETURN r.score",
            {"a": H3, "b": M3},
        ) if all((M3, H3)) else None
        orig_vis17 = list(
            (one(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits", {"c": H3}) or [[]])[0] or []
        ) if H3 else []
        res17_susp = ""
        if all((M3, H3)):
            try:
                if orig_trust17 is not None:
                    conn.execute(
                        "MATCH (a:Character {id: $a})-[r:TRUST_OF]->(b:Character {id: $b}) SET r.score = -100",
                        {"a": H3, "b": M3},
                    )
                else:
                    conn.execute(
                        "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                        "CREATE (a)-[:TRUST_OF {score: -100}]->(b)",
                        {"a": H3, "b": M3},
                    )
                vis17 = orig_vis17 if "Paranoid" in orig_vis17 else orig_vis17 + ["Paranoid"]
                conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $v", {"c": H3, "v": vis17})
                for s_ord17 in range(1, 401):
                    res17_susp = paternity.husband_suspects(
                        conn, M3, H3, H3, s_ord17, day_ord, day_ord * 1440 + 4 * 60
                    )
                    if res17_susp == "rumour":
                        break
            finally:
                conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $v", {"c": H3, "v": orig_vis17})
                if orig_trust17 is not None:
                    conn.execute(
                        "MATCH (a:Character {id: $a})-[r:TRUST_OF]->(b:Character {id: $b}) SET r.score = $s",
                        {"a": H3, "b": M3, "s": int(orig_trust17[0] or 0)},
                    )
                else:
                    conn.execute(
                        "MATCH (a:Character {id: $a})-[r:TRUST_OF]->(b:Character {id: $b}) DELETE r",
                        {"a": H3, "b": M3},
                    )
        rum17_rows = rows(
            conn,
            "MATCH (c:Character {id: $h})-[:KNOWS_DEED]->(d:Deed) "
            "WHERE coalesce(d.rumour, false) = true AND d.ref_id = 'Secret Child' "
            "RETURN d.id ORDER BY d.id",
            {"h": H3},
        ) if H3 else []
        rid17 = rum17_rows[-1][0] if rum17_rows else ""
        if C3 and rid17:
            conn.execute(
                "MATCH (c:Character {id: $c}), (d:Deed {id: $d}) "
                "CREATE (c)-[:INVOLVED_IN {role: 'child', text: '', seq: -1}]->(d)",
                {"c": C3, "d": rid17},
            )
        if H3 and rid17:
            deeds.set_belief(conn, H3, rid17, "believed", minute=now_min)
        decs_h3 = paternity.decisions_for(conn, H3) if H3 else []
        dec_od17 = next(
            (d for d in decs_h3 if d.get("kind") == "own_or_deny" and d.get("child") == C3),
            None,
        )
        res17_apply = paternity.apply(conn, H3, "own_or_deny", "denied", minute=now_min, deed_id=rid17) if H3 else {"ok": False}
        bs17 = (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.birth_status, '')", {"c": C3}) or [""])[0] if C3 else ""
        sired17 = rows(
            conn,
            "MATCH (s:Character {id: $h})-[:SIRED]->(c:Character {id: $c}) RETURN s.id",
            {"h": H3, "c": C3},
        ) if (H3 and C3) else []
        bio17 = paternity.bio_parents_of(conn, C3) if C3 else set()
        check(
            "P17 deny false suspicion: own_or_deny listed for C3; denying gives bastard, SIRED H3->C3, bio_parents_of(C3) contains H3",
            bool(C3)
            and no_sc17
            and res17_susp == "rumour"
            and bool(rid17)
            and dec_od17 is not None
            and bool(res17_apply.get("ok"))
            and bs17 == "bastard"
            and len(sired17) == 1
            and H3 in bio17,
            f"no_sc={no_sc17} susp={res17_susp!r} rid={rid17!r} dec={dec_od17} apply={res17_apply} bs={bs17!r} sired={sired17} bio={bio17}",
        )

        # P18: name and acknowledge — unwed mother U4, child C4 by L4
        L4 = _pick_lover(conn, d0, "", "", used, prefer_dyn=True)
        if L4:
            used.add(L4)
        U4 = _pick_unwed(conn, d0, L4, used) if L4 else None
        if U4:
            used.add(U4)
        due18, since18 = d0 + datetime.timedelta(days=5), d0 - datetime.timedelta(days=275)
        C4 = deliver(conn, U4, L4, due18, since18) if all((U4, L4)) else None
        if C4:
            used.add(C4)
        did18 = paternity.secret_child_deed_id(U4, L4, since18) if all((U4, L4)) else ""
        decs_u4 = paternity.decisions_for(conn, U4) if U4 else []
        dec_name = next(
            (d for d in decs_u4 if d.get("kind") == "name_father" and d.get("child") == C4),
            None,
        )
        dm_name = paternity.decide_mechanical(conn, U4, dec_name) if (U4 and dec_name) else ""
        res18_name = paternity.apply(conn, U4, "name_father", "named", minute=now_min, deed_id=did18) if U4 else {"ok": False}
        l4_knows = _knows(conn, L4, did18) if (L4 and did18) else False
        decs_l4 = paternity.decisions_for(conn, L4) if L4 else []
        dec_ack = next(
            (d for d in decs_l4 if d.get("kind") == "acknowledge" and d.get("child") == C4),
            None,
        )
        dm_ack = paternity.decide_mechanical(conn, L4, dec_ack) if (L4 and dec_ack) else ""
        res18_ack = paternity.apply(conn, L4, "acknowledge", "acknowledged", minute=now_min, deed_id=did18) if L4 else {"ok": False}
        has_l4_parent = bool(
            one(
                conn,
                "MATCH (p:Character {id: $l})-[:IS_PARENT_OF]->(c:Character {id: $c}) RETURN c.id ORDER BY c.id LIMIT 1",
                {"l": L4, "c": C4},
            )
        ) if (L4 and C4) else False
        has_l4_sired = bool(
            one(
                conn,
                "MATCH (s:Character {id: $l})-[:SIRED]->(c:Character {id: $c}) RETURN c.id ORDER BY c.id LIMIT 1",
                {"l": L4, "c": C4},
            )
        ) if (L4 and C4) else True
        bs18 = (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.birth_status, '')", {"c": C4}) or [""])[0] if C4 else ""
        l4_dyn = (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.dynasty, '')", {"c": L4}) or [""])[0] if L4 else ""
        c4_dyn = (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.dynasty, '')", {"c": C4}) or [""])[0] if C4 else ""
        check(
            "P18 name and acknowledge: U lists name_father -> apply('named') teaches L -> L lists acknowledge -> apply('acknowledged') sets IS_PARENT_OF, drops SIRED, keeps bastard, L's dynasty",
            bool(C4)
            and dec_name is not None
            and dec_name.get("deed_id") == did18
            and dec_name.get("other") == L4
            and bool(res18_name.get("ok"))
            and l4_knows
            and dec_ack is not None
            and dec_ack.get("deed_id") == did18
            and dec_ack.get("other") == U4
            and bool(res18_ack.get("ok"))
            and has_l4_parent
            and not has_l4_sired
            and bs18 == "bastard"
            and ((not l4_dyn) or c4_dyn == l4_dyn),
            f"dec_name={dec_name} res_name={res18_name} l4_knows={l4_knows} dec_ack={dec_ack} res_ack={res18_ack} parent={has_l4_parent} sired={has_l4_sired} bs={bs18!r} dyn=({c4_dyn!r} vs {l4_dyn!r})",
        )

        # P19: decide_mechanical returns a word from DECISION_WORDS[kind] for each of the four kinds
        dm_results = {
            "tell_husband": dm_tell,
            "name_father": dm_name,
            "own_or_deny": dm_own,
            "acknowledge": dm_ack,
        }
        check(
            "P19 decide_mechanical returns a word in DECISION_WORDS[kind] for all 4 kinds",
            set(dm_results) == set(paternity.DECISION_WORDS)
            and all(dm_results[k] in paternity.DECISION_WORDS[k] for k in paternity.DECISION_WORDS),
            f"dm_results={dm_results}",
        )

        # P21: legitimation by marriage — unwed woman U2 and unwed man S2 have child c21, then wed
        S2 = _pick_lover(conn, d0, "", "", used, require_unwed=True)
        if S2:
            used.add(S2)
        U2 = _pick_unwed(conn, d0, S2, used) if S2 else None
        if U2:
            used.add(U2)
        due21, since21 = d0 + datetime.timedelta(days=6), d0 - datetime.timedelta(days=274)
        c21 = deliver(conn, U2, S2, due21, since21) if all((U2, S2)) else None
        if c21:
            used.add(c21)
        bs21_pre = (
            (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.birth_status, '')", {"c": c21}) or [""])[0]
            if c21 else ""
        )
        sired21_pre = bool(
            one(
                conn,
                "MATCH (s:Character {id: $s})-[:SIRED]->(c:Character {id: $c}) RETURN c.id ORDER BY c.id LIMIT 1",
                {"s": S2, "c": c21},
            )
        ) if (S2 and c21) else False
        wed_ok21 = rm.wed(conn, S2, U2, d0) if all((S2, U2)) else False
        bs21 = (
            (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.birth_status, '')", {"c": c21}) or [""])[0]
            if c21 else ""
        )
        has_s2_parent = bool(
            one(
                conn,
                "MATCH (s:Character {id: $s})-[:IS_PARENT_OF]->(c:Character {id: $c}) RETURN c.id ORDER BY c.id LIMIT 1",
                {"s": S2, "c": c21},
            )
        ) if (S2 and c21) else False
        has_s2_sired = bool(
            one(
                conn,
                "MATCH (s:Character {id: $s})-[:SIRED]->(c:Character {id: $c}) RETURN c.id ORDER BY c.id LIMIT 1",
                {"s": S2, "c": c21},
            )
        ) if (S2 and c21) else True
        check(
            "P21 legitimation by marriage: wed(S2, U2) sets birth_status 'legitimized', IS_PARENT_OF S2->child, drops SIRED",
            bool(c21)
            and bs21_pre == "bastard"
            and sired21_pre
            and bool(wed_ok21)
            and bs21 == "legitimized"
            and has_s2_parent
            and not has_s2_sired,
            f"c21={c21} pre=({bs21_pre!r}, sired={sired21_pre}) wed={wed_ok21} bs21={bs21!r} parent={has_s2_parent} sired={has_s2_sired}",
        )

        # P22: the adulterine exception — married woman M22's child by lover S3, divorced, then wed(S3, M22)
        M22, H22 = _pick_couple(conn, d0, used)
        used.update(c for c in (M22, H22) if c)
        S3 = _pick_lover(conn, d0, M22, H22, used, require_unwed=True) if M22 and H22 else None
        if S3:
            used.add(S3)
        due22, since22 = d0 + datetime.timedelta(days=7), d0 - datetime.timedelta(days=273)
        c22 = deliver(conn, M22, S3, due22, since22) if all((M22, H22, S3)) else None
        if c22:
            used.add(c22)
        bs22_before = (
            (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.birth_status, '')", {"c": c22}) or [""])[0]
            if c22 else ""
        )
        parents22_before = paternity.legal_parents_of(conn, c22) if c22 else set()
        div_ok22, div_why22 = (
            rm.divorce(conn, H22, M22, at_day=d0, via_annulment=True)
            if all((M22, H22)) else (False, "no couple")
        )
        wed_ok22 = rm.wed(conn, S3, M22, d0) if all((S3, M22)) else False
        bs22_after = (
            (one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.birth_status, '')", {"c": c22}) or [""])[0]
            if c22 else ""
        )
        parents22_after = paternity.legal_parents_of(conn, c22) if c22 else set()
        check(
            "P22 adulterine exception: after divorce and wed(S3, M3), child stays as it was (not 'legitimized')",
            bool(c22)
            and bool(div_ok22)
            and bool(wed_ok22)
            and bs22_after == bs22_before
            and bs22_after != "legitimized"
            and parents22_after == parents22_before,
            f"c22={c22} div=({div_ok22}, {div_why22!r}) wed={wed_ok22} bs={bs22_before!r}->{bs22_after!r} parents={parents22_before}->{parents22_after}",
        )

        # P23: public bastard untouched by settle_worldgen
        if pub_cid:
            pub_parents_now = paternity.legal_parents_of(conn, pub_cid)
            pub_bs_now = (
                one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.birth_status, '')", {"c": pub_cid}) or [""]
            )[0]
            check(
                "P23 public bastard untouched by settle_worldgen (same IS_PARENT_OF parents, same birth_status)",
                pub_parents_after_wg == pub_parents_before
                and pub_bs_after_wg == pub_bs_before == "bastard"
                and pub_parents_now == pub_parents_before
                and pub_bs_now == "bastard",
                f"cid={pub_cid} parents={pub_parents_before}->{pub_parents_after_wg}->{pub_parents_now} bs={pub_bs_before!r}->{pub_bs_after_wg!r}->{pub_bs_now!r}",
            )
        else:
            print("NOTE: no public bastard in world; passing P23")
            check(
                "P23 public bastard untouched by settle_worldgen (same IS_PARENT_OF parents, same birth_status)",
                True,
            )
    finally:
        lc.STILLBIRTH_P, lc.TWINS_P, lc.MATERNAL_DEATH_P = saved_probs
        conn.close()
        db.close()
    finish()


if __name__ == "__main__":
    main()
