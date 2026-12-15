"""
paternity.py — legal vs biological parentage and the Secret Child deed.

IS_PARENT_OF / IS_CHILD_OF record LEGAL parentage (what the world believes).
When a child's biological father differs from the legal father (a cuckolded
husband's or patron's presumed child, or an unacknowledged bastard with no
legal father), a SIRED edge points from the biological father to the child
carrying the Secret Child deed id (Deed kind 'intimacy', ref_id 'Secret Child',
actor = sire, partner = mother, child bound via INVOLVED_IN role 'child').
"""
import zlib

from db import pass_memo

_REL_CREATES = [
    "CREATE REL TABLE SIRED (FROM Character TO Character, deed_id STRING DEFAULT '')",
]


def _one(conn, q, params=None):
    res = conn.execute(q, params or {})
    return res.get_next() if res.has_next() else None


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _has_table(conn, name: str) -> bool:
    flag = f"_sov_has_tbl_{name}"
    if conn.__dict__.get(flag):
        return True
    try:
        tables = {
            str(r[0]) for r in _rows(conn, "CALL show_tables() RETURN name, type")
        }
        got = name in tables
    except Exception:
        got = False
    if got:
        conn.__dict__[flag] = True
    return got


def _to_ord(val) -> int | None:
    if val is None:
        return None
    if hasattr(val, "toordinal"):
        return int(val.toordinal())
    try:
        return int(val)
    except Exception:
        return None


def ensure_schema(conn):
    if conn.__dict__.get("_sov_ddl_paternity"):
        return
    for stmt in _REL_CREATES:
        try:
            conn.execute(stmt)
        except Exception:
            pass  # already there
    conn.__dict__["_sov_ddl_paternity"] = True
    conn.__dict__.pop("_sov_has_tbl_SIRED", None)


@pass_memo.snapshot("paternity.legal_all", r"IS_PARENT_OF")
def _legal_parents_all(conn) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for pid, cid in _rows(
        conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) RETURN p.id, c.id"
    ):
        if pid and cid:
            out.setdefault(cid, set()).add(pid)
    return out


@pass_memo.snapshot("paternity.sired_all", r"SIRED")
def _sired_all(conn) -> dict[str, set[str]]:
    if not _has_table(conn, "SIRED"):
        return {}
    out: dict[str, set[str]] = {}
    try:
        for sid, cid in _rows(
            conn, "MATCH (s:Character)-[:SIRED]->(c:Character) RETURN s.id, c.id"
        ):
            if sid and cid:
                out.setdefault(cid, set()).add(sid)
    except Exception:
        pass
    return out


@pass_memo.memo("paternity.legal_parents", r"IS_PARENT_OF")
def legal_parents_of(conn, cid) -> set[str]:
    if not cid:
        return set()
    snap = _legal_parents_all(conn)
    if snap is not None:
        return set(snap.get(cid, ()))
    return {
        r[0]
        for r in _rows(
            conn,
            "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) "
            "RETURN DISTINCT p.id ORDER BY p.id",
            {"c": cid},
        )
        if r and r[0]
    }


@pass_memo.memo("paternity.sired_by", r"SIRED")
def sired_by(conn, cid) -> set[str]:
    if not cid or not _has_table(conn, "SIRED"):
        return set()
    snap = _sired_all(conn)
    if snap is not None:
        return set(snap.get(cid, ()))
    try:
        return {
            r[0]
            for r in _rows(
                conn,
                "MATCH (s:Character)-[:SIRED]->(c:Character {id: $c}) "
                "RETURN DISTINCT s.id ORDER BY s.id",
                {"c": cid},
            )
            if r and r[0]
        }
    except Exception:
        return set()


def sire_of(conn, cid) -> str | None:
    if not cid:
        return None
    sired = sired_by(conn, cid)
    if sired:
        return min(sired)
    row = _one(
        conn,
        "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) "
        "WHERE p.gender = 'Male' RETURN p.id ORDER BY p.id LIMIT 1",
        {"c": cid},
    )
    return row[0] if row and row[0] else None


def bio_parents_of(conn, cid, include_legal: bool = True) -> set[str]:
    if not cid:
        return set()
    sired = sired_by(conn, cid)
    if sired:
        if not include_legal:
            return sired
        females = {
            r[0]
            for r in _rows(
                conn,
                "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) "
                "WHERE p.gender = 'Female' RETURN DISTINCT p.id ORDER BY p.id",
                {"c": cid},
            )
            if r and r[0]
        }
        return females | sired
    return legal_parents_of(conn, cid) if include_legal else set()


def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def secret_child_deed_id(mother, sire, since_ord) -> str:
    s_ord = _to_ord(since_ord)
    if s_ord is None:
        s_ord = 0
    key = f"{mother or ''}|{sire or ''}|{s_ord}"
    return f"deed_sc_{zlib.crc32(key.encode()) & 0xFFFFFFFF:08x}"


def _wed_to(conn, m_id: str, f_id: str, s_ord: int | None, *, allow_null_died: bool = False) -> bool:
    if not m_id or not f_id:
        return False
    if _one(
        conn,
        "MATCH (m:Character {id: $m})-[:MARRIED_TO]-(f:Character {id: $f}) "
        "RETURN f.id ORDER BY f.id LIMIT 1",
        {"m": m_id, "f": f_id},
    ):
        return True
    if s_ord is None:
        return False
    if _has_table(conn, "WIDOW_OF"):
        try:
            for wed, roles, died_on in _rows(
                conn,
                "MATCH (m:Character {id: $m})-[r:WIDOW_OF]->(f:Character {id: $f}) "
                "RETURN r.wed, m.roles, f.died_on",
                {"m": m_id, "f": f_id},
            ):
                if wed is None and "Concubine" in list(roles or []):
                    continue
                d_ord = _to_ord(died_on)
                if (d_ord is None and allow_null_died) or (d_ord is not None and d_ord >= s_ord):
                    return True
        except Exception:
            pass
    if _has_table(conn, "FORMER_SPOUSE_OF"):
        try:
            for (since,) in _rows(
                conn,
                "MATCH (m:Character {id: $m})-[r:FORMER_SPOUSE_OF]-(f:Character {id: $f}) "
                "RETURN r.since",
                {"m": m_id, "f": f_id},
            ):
                r_ord = _to_ord(since)
                if r_ord is None or r_ord >= s_ord:
                    return True
        except Exception:
            pass
    return False


def _concubine_of(conn, m_id: str, f_id: str, s_ord: int | None, *, allow_null_died: bool = False) -> bool:
    if not m_id or not f_id:
        return False
    if _has_table(conn, "CONCUBINE_OF"):
        try:
            if _one(
                conn,
                "MATCH (m:Character {id: $m})-[:CONCUBINE_OF]->(f:Character {id: $f}) "
                "RETURN f.id ORDER BY f.id LIMIT 1",
                {"m": m_id, "f": f_id},
            ):
                return True
        except Exception:
            pass
    if s_ord is None:
        return False
    if _has_table(conn, "FORMER_CONCUBINE_OF"):
        try:
            for (since,) in _rows(
                conn,
                "MATCH (m:Character {id: $m})-[r:FORMER_CONCUBINE_OF]->(f:Character {id: $f}) "
                "RETURN r.since",
                {"m": m_id, "f": f_id},
            ):
                r_ord = _to_ord(since)
                if r_ord is None or r_ord >= s_ord:
                    return True
        except Exception:
            pass
    if _has_table(conn, "WIDOW_OF"):
        try:
            wrow = _one(
                conn,
                "MATCH (m:Character {id: $m})-[r:WIDOW_OF]->(f:Character {id: $f}) "
                "RETURN r.wed, m.roles, f.died_on",
                {"m": m_id, "f": f_id},
            )
            if wrow and wrow[0] is None and "Concubine" in list(wrow[1] or []):
                d_ord = _to_ord(wrow[2])
                if (d_ord is None and allow_null_died) or (d_ord is not None and d_ord >= s_ord):
                    return True
        except Exception:
            pass
    return False


def _husband_of(conn, m_id: str, s_ord: int | None) -> str | None:
    row = _one(
        conn,
        "MATCH (m:Character {id: $m})-[:MARRIED_TO]-(f:Character) "
        "WHERE f.id <> $m RETURN f.id ORDER BY f.id LIMIT 1",
        {"m": m_id},
    )
    if row and row[0]:
        return row[0]
    if s_ord is None:
        return None
    if _has_table(conn, "WIDOW_OF"):
        try:
            for f_id, wed, roles, died_on in _rows(
                conn,
                "MATCH (m:Character {id: $m})-[r:WIDOW_OF]->(f:Character) "
                "RETURN f.id, r.wed, m.roles, f.died_on ORDER BY f.id",
                {"m": m_id},
            ):
                if wed is None and "Concubine" in list(roles or []):
                    continue
                d_ord = _to_ord(died_on)
                if d_ord is not None and d_ord >= s_ord:
                    return f_id
        except Exception:
            pass
    if _has_table(conn, "FORMER_SPOUSE_OF"):
        try:
            for f_id, since in _rows(
                conn,
                "MATCH (m:Character {id: $m})-[r:FORMER_SPOUSE_OF]-(f:Character) "
                "WHERE f.id <> $m RETURN f.id, r.since ORDER BY f.id",
                {"m": m_id},
            ):
                # An undated divorce is NOT presumed recent: an ex-husband
                # never becomes the legal father of a lover's child by default.
                r_ord = _to_ord(since)
                if r_ord is not None and r_ord >= s_ord:
                    return f_id
        except Exception:
            pass
    return None


def _patron_of(conn, m_id: str, s_ord: int | None) -> str | None:
    if _has_table(conn, "CONCUBINE_OF"):
        try:
            row = _one(
                conn,
                "MATCH (m:Character {id: $m})-[:CONCUBINE_OF]->(f:Character) "
                "RETURN f.id ORDER BY f.id LIMIT 1",
                {"m": m_id},
            )
            if row and row[0]:
                return row[0]
        except Exception:
            pass
    if s_ord is None:
        return None
    if _has_table(conn, "FORMER_CONCUBINE_OF"):
        try:
            for f_id, since in _rows(
                conn,
                "MATCH (m:Character {id: $m})-[r:FORMER_CONCUBINE_OF]->(f:Character) "
                "RETURN f.id, r.since ORDER BY f.id",
                {"m": m_id},
            ):
                r_ord = _to_ord(since)
                if r_ord is None or r_ord >= s_ord:
                    return f_id
        except Exception:
            pass
    if _has_table(conn, "WIDOW_OF"):
        try:
            for f_id, wed, roles, died_on in _rows(
                conn,
                "MATCH (m:Character {id: $m})-[r:WIDOW_OF]->(f:Character) "
                "RETURN f.id, r.wed, m.roles, f.died_on ORDER BY f.id",
                {"m": m_id},
            ):
                if wed is None and "Concubine" in list(roles or []):
                    d_ord = _to_ord(died_on)
                    if d_ord is not None and d_ord >= s_ord:
                        return f_id
        except Exception:
            pass
    return None


def presumed_father(conn, mother, sire, since_ord, birth_ord) -> tuple[str | None, str, tuple]:
    s_ord = _to_ord(since_ord)
    if s_ord is not None and s_ord <= 0:
        s_ord = None
    sire = sire or None
    if not mother:
        return (None, "bastard", ("unwed",) if sire else ())
    if sire:
        if _wed_to(conn, mother, sire, s_ord, allow_null_died=True):
            return (sire, "legitimate", ())
        if _concubine_of(conn, mother, sire, s_ord, allow_null_died=True):
            return (sire, "concubine_born", ())
    husband = _husband_of(conn, mother, s_ord)
    if husband:
        return (husband, "legitimate", ("married_other",) if sire else ())
    patron = _patron_of(conn, mother, s_ord)
    if patron:
        return (patron, "concubine_born", ("married_other",) if sire else ())
    return (None, "bastard", ("unwed",) if sire else ())


def on_conception(conn, mother, sire, since_ord, minute) -> str | None:
    if not mother or not sire:
        return None
    legal_father, status, facts = presumed_father(conn, mother, sire, since_ord, since_ord)
    if legal_father == sire:
        return None
    did = secret_child_deed_id(mother, sire, since_ord)
    from db import deeds
    # No ensure_schema here: this runs inside the daily pass's transaction, and
    # a swallowed DDL error there aborts it (the 10-13 birth-doctor lesson).
    # Deed and SIRED are created at boot (main.py beside religion_mechanics).
    if _one(conn, "MATCH (d:Deed {id: $id}) RETURN d.id", {"id": did}):
        return did
    if "married_other" in facts and legal_father and status == "legitimate":
        from db import life_deeds
        m_place = life_deeds.location_of(conn, mother)
        h_place = life_deeds.location_of(conn, legal_father)
        m_fort = life_deeds.home_fort(conn, m_place) if m_place else ""
        h_fort = life_deeds.home_fort(conn, h_place) if h_place else ""
        if m_fort and h_fort and m_fort != h_fort:
            facts = (*facts, "husband_away")
    return deeds.record(
        conn,
        "intimacy",
        sire,
        partner_ids=[mother],
        ref_id="Secret Child",
        deed_id=did,
        minute=minute,
        facts=facts,
        origin="play",
        teach_doers=False,
    )


def settle_birth_edges(
    conn, mother, child, legal_father, sire, birth_status, since_ord, minute
) -> None:
    if not child:
        return
    bs = birth_status or "legitimate"
    try:
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.birth_status = $bs",
            {"c": child, "bs": bs},
        )
    except Exception:
        try:
            from db import religion_mechanics as _rm
            _rm.ensure_schema(conn)
            conn.execute(
                "MATCH (c:Character {id: $c}) SET c.birth_status = $bs",
                {"c": child, "bs": bs},
            )
        except Exception:
            pass
    if sire and sire != legal_father:
        if not _has_table(conn, "SIRED"):
            print(f"[paternity] no SIRED table; {child}'s sire not recorded")
            return
        from db import deeds
        did = on_conception(conn, mother, sire, since_ord, minute)
        if not did:
            did = secret_child_deed_id(mother, sire, since_ord)
            if not _one(conn, "MATCH (d:Deed {id: $id}) RETURN d.id", {"id": did}):
                _, _, facts = presumed_father(conn, mother, sire, since_ord, since_ord)
                deeds.record(
                    conn,
                    "intimacy",
                    sire,
                    partner_ids=[mother] if mother else (),
                    ref_id="Secret Child",
                    deed_id=did,
                    minute=minute,
                    facts=facts,
                    origin="play",
                    teach_doers=False,
                )
        srow = _one(
            conn,
            "MATCH (s:Character {id: $s})-[r:SIRED]->(c:Character {id: $c}) "
            "RETURN r.deed_id ORDER BY s.id LIMIT 1",
            {"s": sire, "c": child},
        )
        if not srow:
            conn.execute(
                "MATCH (s:Character {id: $s}), (c:Character {id: $c}) "
                "CREATE (s)-[:SIRED {deed_id: $d}]->(c)",
                {"s": sire, "c": child, "d": did or ""},
            )
        elif did and not (srow[0] or ""):
            conn.execute(
                "MATCH (s:Character {id: $s})-[r:SIRED]->(c:Character {id: $c}) "
                "SET r.deed_id = $d",
                {"s": sire, "c": child, "d": did},
            )
        if did:
            have = _rows(
                conn,
                "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed {id: $d}) "
                "RETURN r.role",
                {"c": child, "d": did},
            )
            if not any((r[0] or "") == "child" for r in have):
                conn.execute(
                    "MATCH (c:Character {id: $c}), (d:Deed {id: $d}) "
                    "CREATE (c)-[:INVOLVED_IN {role: 'child', text: '', seq: -1}]->(d)",
                    {"c": child, "d": did},
                )
            if mother:
                deeds.learn(conn, mother, did, "did", minute, feel=False)
    elif mother and sire and sire == legal_father:
        from db import deeds
        if (
            _has_table(conn, "Deed")
            and _has_table(conn, "INVOLVED_IN")
            and deeds.has_word_cols(conn)
            and deeds.has_alleged_in(conn)
        ):
            s_ord = _to_ord(since_ord)
            min_min = (s_ord * 1440) if s_ord is not None else 0
            rrows = _rows(
                conn,
                "MATCH (m:Character {id: $m})-[r:ALLEGED_IN]->(d:Deed) "
                "WHERE coalesce(d.rumour, false) = true "
                "AND d.ref_id = 'Secret Child' "
                "AND r.role = 'partner' "
                "AND coalesce(d.minute, 0) >= $min_min "
                "RETURN d.id ORDER BY d.minute ASC, d.id ASC",
                {"m": mother, "min_min": min_min},
            )
            for (rdid,) in rrows:
                if not rdid:
                    continue
                has_child = _one(
                    conn,
                    "MATCH (k:Character)-[ri:INVOLVED_IN]->(d:Deed {id: $d}) "
                    "WHERE ri.role = 'child' RETURN k.id ORDER BY k.id LIMIT 1",
                    {"d": rdid},
                )
                if has_child and has_child[0] == child:
                    break
                if not has_child:
                    conn.execute(
                        "MATCH (c:Character {id: $c}), (d:Deed {id: $d}) "
                        "CREATE (c)-[:INVOLVED_IN {role: 'child', text: '', seq: -1}]->(d)",
                        {"c": child, "d": rdid},
                    )
                    break


def is_secret_child(conn, cid) -> bool:
    if not cid or not _has_table(conn, "SIRED") or not _has_table(conn, "Deed"):
        return False
    try:
        row = _one(
            conn,
            "MATCH (:Character)-[r:SIRED]->(c:Character {id: $c}) "
            "RETURN r.deed_id ORDER BY r.deed_id LIMIT 1",
            {"c": cid},
        )
    except Exception:
        row = None
    if not row:
        return False
    did = (row[0] or "").strip()
    if not did and _has_table(conn, "INVOLVED_IN"):
        try:
            drow = _one(
                conn,
                "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) "
                "WHERE r.role = 'child' AND d.ref_id = 'Secret Child' "
                "RETURN d.id ORDER BY d.id LIMIT 1",
                {"c": cid},
            )
            did = (drow[0] or "").strip() if drow else ""
        except Exception:
            did = ""
    if not did:
        return False
    from db import deeds
    if not _one(conn, "MATCH (d:Deed {id: $id}) RETURN d.id", {"id": did}):
        return False
    inside = {c for c, _r in deeds.involved(conn, did)}
    return bool(deeds.little_known(inside, deeds.knowers_all(conn, did)))


def blood_kin(conn, a, b) -> bool:
    """Parent/child or siblings by BLOOD that the legal edges do not already show.
    ONE query first: when no SIRED edge touches either soul the answer is the
    legal one, which the caller has already tested - so hot pairwise loops
    (household_generator.baseline_relation, virtues._kin) pay one read."""
    if not a or not b or not _has_table(conn, "SIRED"):
        return False
    try:
        if not _one(conn,
                    "MATCH (x:Character)-[:SIRED]-(y:Character) "
                    "WHERE x.id IN [$a, $b] RETURN x.id ORDER BY x.id LIMIT 1",
                    {"a": a, "b": b}):
            return False
    except Exception:
        return False
    pa = legal_parents_of(conn, a) | sired_by(conn, a)
    pb = legal_parents_of(conn, b) | sired_by(conn, b)
    return a in pb or b in pa or bool(pa & pb)


def husband_suspects(conn, mother, husband, sire, since_ord, day_ord, minute) -> str:
    """When the husband first sees her pregnancy, roll whether he suspects the
    child is not his; returns `'pieced'`, `'rumour'` or `''`. Never raises.

    The roll is the user's (11-05): ~15% base, weighted by
    Paranoid/Trusting/Content/Wrathful, jealousy, and above all TRUST, opinion
    and attraction; a false suspicion of an innocent wife is intended drama.
    """
    try:
        if not mother or not husband or husband == mother:
            return ""
        from db import deeds, jealousy, rumours
        if minute is None and day_ord is not None:
            d_ord = _to_ord(day_ord)
            if d_ord is not None:
                minute = d_ord * 1440
        true_did = None
        true_facts = ()
        if sire and sire != husband:
            cand = secret_child_deed_id(mother, sire, since_ord)
            drow = _one(
                conn,
                "MATCH (d:Deed {id: $id}) RETURN d.id, coalesce(d.facts, '')",
                {"id": cand},
            )
            if drow and drow[0]:
                true_did = drow[0]
                true_facts = tuple(f for f in (drow[1] or "").split(",") if f)
        if true_did and "husband_away" in true_facts:
            deeds.learn(conn, husband, true_did, "pieced_unknown", minute, belief="believed")
            deeds.set_belief(conn, husband, true_did, "believed", minute=minute)
            return "pieced"
        trust = deeds._score(conn, husband, mother, "TRUST_OF")
        opinion = deeds._score(conn, husband, mother, "OPINION_OF")
        attraction = deeds._score(conn, husband, mother, "ATTRACTION_TO")
        traits, _, _ = deeds._traits(conn, husband)
        jeal = jealousy.jealousy_of(conn, husband)
        p = (
            0.15
            - trust / 1000.0
            - opinion / 2000.0
            + (0.10 if "Paranoid" in traits else 0.0)
            - (0.05 if "Trusting" in traits else 0.0)
            - (0.05 if "Content" in traits else 0.0)
            + (0.03 if "Wrathful" in traits else 0.0)
            + jeal / 1000.0
            - attraction / 2000.0
        )
        p = max(0.02, min(0.60, p))
        s_ord = _to_ord(since_ord) if since_ord is not None else since_ord
        if h01(f"suspect|{mother}|{s_ord}") >= p:
            return ""
        if true_did:
            deeds.learn(conn, husband, true_did, "pieced_unknown", minute)
            return "pieced"
        rid = rumours.mint(
            conn,
            "intimacy",
            alleged=[(mother, "partner")],
            # 'suspected', not 'invented' (OPEN_ITEMS L1748): a believed guess,
            # in no slander gate, so he is never branded the tale's inventor
            origin="suspected",
            by=husband,
            minute=minute,
            facts=("married_other",),
            ref_id="Secret Child",
        )
        if not rid:
            return ""
        # NOT 'did' (rumours.py's inventor convention, for a slanderer who
        # does not believe his own tale): a suspicious husband BELIEVES it, so
        # he reacts at belief 'heard' against his wife alone (the cast is
        # ALLEGED_IN; deeds.cast_of reads it for a rumour), never gossips it.
        deeds.learn(conn, husband, rid, "pieced_unknown", minute, queue=False)
        return "rumour"
    except Exception as exc:
        print(f"[paternity] husband_suspects({mother}, {husband}) failed: {exc}")
        return ""


# ---------------------------------------------------------------------------
# P4a — THE DECISIONS
# ---------------------------------------------------------------------------

DECISION_WORDS = {
    "tell_husband": ("told", "kept_secret"),
    "name_father": ("named", "kept_secret"),
    "own_or_deny": ("owned", "denied"),
    "acknowledge": ("acknowledged", "unacknowledged"),
}
ALL_DECISION_WORDS = frozenset(
    w for words in DECISION_WORDS.values() for w in words
)
_STYLE_WORDS = (
    "Emperor", "Empress", "King", "Queen", "Duke", "Duchess",
    "Count", "Countess", "Lord", "Lady",
)


def _live_husband_of(conn, m_id: str) -> str:
    if not m_id:
        return ""
    row = _one(
        conn,
        "MATCH (m:Character {id: $m})-[:MARRIED_TO]-(h:Character) "
        "WHERE h.id <> $m AND coalesce(h.is_dead, false) = false "
        "RETURN h.id ORDER BY h.id LIMIT 1",
        {"m": m_id},
    )
    return (row[0] if row and row[0] else "") or ""


def _record_decision(conn, cid: str, deed_id: str, word: str, minute, default_via: str = "did") -> None:
    if not cid or not deed_id or not word:
        return
    from db import deeds
    m = int(minute if minute is not None else deeds._now(conn))
    if not _one(
        conn,
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
        "RETURN r.via ORDER BY r.via LIMIT 1",
        {"c": cid, "d": deed_id},
    ):
        deeds.learn(conn, cid, deed_id, default_via, m, feel=False, queue=False)
    if not deeds.has_stance_cols(conn):
        return
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
        "SET r.stance_day = $sd, r.stance_why = $sw",
        {"c": cid, "d": deed_id, "sd": max(1, m // 1440), "sw": str(word)},
    )


def _hush(conn, knower: str, deed_id: str, by: str, how: str, day: int) -> None:
    from db import deeds
    if not deeds.has_word_cols(conn):
        return
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
        "SET r.hushed_by = $by, r.hush_day = $day, r.hush_how = $how",
        {"c": knower, "d": deed_id, "by": by, "day": int(day), "how": how},
    )


def _house_part(nm: str | None) -> str | None:
    for sep in (" of ", " de "):
        if nm and sep in nm:
            return nm.rsplit(sep, 1)[1].strip()
    return None


def _first_name(nm: str | None) -> str:
    base = (nm or "").strip()
    for w in _STYLE_WORDS:
        if base.startswith(w + " "):
            base = base[len(w) + 1:].strip()
            break
    for sep in (" of ", " de "):
        if sep in base:
            return base.split(sep, 1)[0].strip()
    if " " in base:
        return base.split(" ", 1)[0].strip()
    return base


def _rehouse_from_parent(conn, child: str, parent_id: str) -> None:
    if not child or not parent_id:
        return
    prow = _one(
        conn,
        "MATCH (c:Character {id: $id}) RETURN c.name, coalesce(c.is_noble, false)",
        {"id": parent_id},
    )
    if not prow:
        return
    p_name = prow[0] or ""
    p_noble = bool(prow[1])
    try:
        drow = _one(
            conn,
            "MATCH (c:Character {id: $id}) RETURN coalesce(c.dynasty, '')",
            {"id": parent_id},
        )
        p_dynasty = (drow[0] if drow else "") or ""
    except Exception:
        p_dynasty = ""
    crow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": child})
    c_name = (crow[0] if crow else "") or ""
    first = _first_name(c_name) or c_name or "Child"
    if p_noble:
        place = _house_part(p_name) or (p_dynasty if p_dynasty else None) or "the Hall"
        new_name = f"{first} of {place}"
        new_dynasty = p_dynasty or _house_part(p_name) or ""
    else:
        from db.placeholder_generator import PEASANT_SURNAMES
        surname = None
        for nm in (p_name, c_name):
            if nm and " " in nm and not _house_part(nm):
                surname = nm.rsplit(" ", 1)[1].strip()
                break
        surname = surname or PEASANT_SURNAMES[
            int(h01(f"sur|{child}") * len(PEASANT_SURNAMES)) % len(PEASANT_SURNAMES)
        ]
        new_name = f"{first} {surname}"
        new_dynasty = p_dynasty
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.name = $n, c.is_noble = $nb",
        {"id": child, "n": new_name, "nb": bool(p_noble)},
    )
    try:
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.dynasty = $d",
            {"id": child, "d": new_dynasty or ""},
        )
    except Exception:
        pass


def _strip_heir_role(conn, cid: str) -> None:
    if not cid:
        return
    krow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
    if not krow or "Heir" not in (krow[0] or []):
        return
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.roles = $roles",
        {"id": cid, "roles": [r for r in (krow[0] or []) if r != "Heir"]},
    )


def _deed_of_child(conn, cid: str) -> str:
    if not cid:
        return ""
    if _has_table(conn, "SIRED"):
        try:
            row = _one(
                conn,
                "MATCH (:Character)-[r:SIRED]->(c:Character {id: $c}) "
                "RETURN r.deed_id ORDER BY r.deed_id LIMIT 1",
                {"c": cid},
            )
            if row and (row[0] or "").strip():
                return (row[0] or "").strip()
        except Exception:
            pass
    if _has_table(conn, "INVOLVED_IN"):
        try:
            drow = _one(
                conn,
                "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) "
                "WHERE r.role = 'child' AND d.ref_id = 'Secret Child' "
                "RETURN d.id ORDER BY d.id LIMIT 1",
                {"c": cid},
            )
            if drow and (drow[0] or "").strip():
                return (drow[0] or "").strip()
        except Exception:
            pass
    return ""


def _public_circle(conn, who: str, child: str = "") -> list[str]:
    from db import life_deeds
    place, fort, circle = life_deeds._birth_circle(conn, who, "", child, False)
    drop = {who, child, ""}
    if not fort:
        try:
            from db.household_generator import _fort_around
            afort = _fort_around(conn, who) or ""
            if afort:
                for c in life_deeds.household(conn, afort):
                    if c not in drop and c not in circle:
                        circle.append(c)
        except Exception:
            pass
    if place and len(circle) <= 4:
        for (cid,) in _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $loc}) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.id ORDER BY c.id LIMIT 15",
            {"loc": place},
        ):
            if cid not in drop and cid not in circle:
                circle.append(cid)
    return circle


def _child_of_deed(conn, deed_id: str, inv: list, father: str = "", mother: str = "", is_rumour: bool = False) -> str:
    for c, r in inv or ():
        if r == "child" and c:
            return c
    if is_rumour:
        if deed_id and _has_table(conn, "INVOLVED_IN"):
            try:
                crow = _one(
                    conn,
                    "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed {id: $d}) "
                    "WHERE r.role = 'child' RETURN c.id ORDER BY c.id LIMIT 1",
                    {"d": deed_id},
                )
                if crow and crow[0]:
                    return crow[0]
            except Exception:
                pass
        return ""
    if deed_id and _has_table(conn, "SIRED"):
        try:
            srow = _one(
                conn,
                "MATCH (:Character)-[r:SIRED]->(c:Character) "
                "WHERE r.deed_id = $d RETURN c.id ORDER BY c.id LIMIT 1",
                {"d": deed_id},
            )
            if srow and srow[0]:
                return srow[0]
        except Exception:
            pass
    return ""


def decisions_for(conn, cid, unbelieved=False) -> list[dict]:
    """`unbelieved` (the deed sheet's line only, WP-JUSTICE 11-29): kind 3's test is also run on a
    suspicion he holds as only 'heard', emitted as 'own_or_deny_unbelieved' - never a card."""
    if not cid or not _has_table(conn, "Deed") or not _has_table(conn, "KNOWS_DEED"):
        return []
    from db import deeds
    has_st = deeds.has_stance_cols(conn)
    has_wd = deeds.has_word_cols(conn)
    st_expr = "coalesce(r.stance_why, '')" if has_st else "''"
    bel_expr = "coalesce(r.belief, '')" if has_wd else "''"
    rum_expr = "coalesce(d.rumour, false)" if has_wd else "false"
    kd_rows = _rows(
        conn,
        "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed) "
        "WHERE d.ref_id = 'Secret Child' "
        f"RETURN d.id, coalesce(r.via, ''), {st_expr}, {bel_expr}, "
        f"coalesce(d.facts, ''), {rum_expr} ORDER BY d.minute, d.id",
        {"c": cid},
    )
    if not kd_rows:
        return []
    cand_rows = [r for r in kd_rows if (r[2] or "") not in ALL_DECISION_WORDS]
    if not cand_rows:
        return []
    dids = [r[0] for r in cand_rows if r[0]]
    inv_map = deeds.involved_bulk(conn, dids)
    alg_map = {d: [] for d in dids}
    if has_wd and deeds.has_alleged_in(conn):
        for did, ch_id, role in _rows(
            conn,
            "MATCH (c:Character)-[r:ALLEGED_IN]->(d:Deed) "
            "WHERE d.id IN $d RETURN d.id, c.id, r.role "
            "ORDER BY d.id, r.role, c.id",
            {"d": dids},
        ):
            alg_map.setdefault(did, []).append((ch_id, role or ""))

    out = []
    for did, via, _why, raw_bel, raw_facts, is_rumour in cand_rows:
        is_rum = bool(is_rumour)
        facts = {f for f in (raw_facts or "").split(",") if f}
        inv = inv_map.get(did, [])
        cast = (alg_map.get(did, []) + inv) if is_rum else inv
        sire = next((c for c, r in cast if r == "actor"), "")
        mother = next((c for c, r in cast if r == "partner"), "")
        inv_child = next((c for c, r in inv if r == "child"), "")
        if not inv_child:
            for f in facts:
                if f.startswith("child:") and f[6:]:
                    inv_child = f[6:]
                    break

        # 1. tell_husband: mother wed to another, knows via 'did', husband does not know
        if not is_rum and cid == mother and via == "did":
            husband = _live_husband_of(conn, mother)
            if husband and husband != sire:
                h_knows = _one(
                    conn,
                    "MATCH (h:Character {id: $h})-[:KNOWS_DEED]->(d:Deed {id: $d}) "
                    "RETURN h.id ORDER BY h.id LIMIT 1",
                    {"h": husband, "d": did},
                )
                if not h_knows:
                    out.append({
                        "kind": "tell_husband",
                        "deed_id": did,
                        "child": inv_child or "",
                        "other": husband,
                    })

        # 2. name_father: unwed mother ('unwed' in facts), child born (INVOLVED_IN 'child'), little known
        if not is_rum and cid == mother and "unwed" in facts and inv_child:
            inside = {c for c, _r in inv}
            if deeds.little_known(inside, deeds.knowers_all(conn, did)):
                out.append({
                    "kind": "name_father",
                    "deed_id": did,
                    "child": inv_child,
                    "other": sire or "",
                })

        # 3. own_or_deny: legal father of the child, knows deed (or rumour alleging wife)
        #    with belief 'believed' or 'certain', by any via but 'did'
        _bel3 = deeds.belief_of(via, raw_bel)
        if via != "did" and (_bel3 in ("believed", "certain") or (unbelieved and _bel3 == "heard")):
            child_od = _child_of_deed(conn, did, cast, father=cid, mother=mother, is_rumour=is_rum)
            if child_od and cid != mother:
                is_legal_father = _one(
                    conn,
                    "MATCH (f:Character {id: $f})-[:IS_PARENT_OF]->(c:Character {id: $c}) "
                    "WHERE f.gender = 'Male' RETURN f.id ORDER BY f.id LIMIT 1",
                    {"f": cid, "c": child_od},
                )
                if is_legal_father:
                    out.append({
                        "kind": ("own_or_deny" if _bel3 in ("believed", "certain")
                                 else "own_or_deny_unbelieved"),
                        "deed_id": did,
                        "child": child_od,
                        "other": mother or "",
                    })

        # 4. acknowledge: the sire (actor) who knows it; 'unwed' in facts; child has no male IS_PARENT_OF
        if not is_rum and cid == sire and "unwed" in facts:
            child_ack = inv_child or _child_of_deed(conn, did, inv)
            if child_ack:
                male_parent = _one(
                    conn,
                    "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) "
                    "WHERE p.gender = 'Male' RETURN p.id ORDER BY p.id LIMIT 1",
                    {"c": child_ack},
                )
                if not male_parent:
                    out.append({
                        "kind": "acknowledge",
                        "deed_id": did,
                        "child": child_ack,
                        "other": mother or "",
                    })
    return out


def tell(conn, mother, husband, deed_id, minute) -> None:
    if not mother or not deed_id:
        return
    from db import deeds
    _record_decision(conn, mother, deed_id, "told", minute, default_via="did")
    if husband:
        deeds.learn(conn, husband, deed_id, "confessed", minute, source=mother)
        deeds.set_belief(conn, husband, deed_id, "certain", minute=minute)


def keep_secret(conn, cid, deed_id, minute) -> None:
    if not cid or not deed_id:
        return
    _record_decision(conn, cid, deed_id, "kept_secret", minute, default_via="did")


def name_father(conn, mother, deed_id, minute) -> None:
    if not mother or not deed_id:
        return
    from db import deeds
    _record_decision(conn, mother, deed_id, "named", minute, default_via="did")
    inv = deeds.involved(conn, deed_id)
    child = next((c for c, r in inv if r == "child"), "")
    sire = next((c for c, r in inv if r == "actor"), "")
    circle = _public_circle(conn, mother, child)
    if sire and sire != mother and sire not in circle:
        circle.append(sire)
    sctx = {}
    seen = {mother, child}
    for c in circle:
        if not c or c in seen:
            continue
        seen.add(c)
        deeds.learn(conn, c, deed_id, "told", minute, queue=False, sctx=sctx, source=mother)


def own(conn, father, child, deed_id, minute) -> None:
    if not father:
        return
    from db import deeds
    did = deed_id or _deed_of_child(conn, child)
    if not did:
        return
    _record_decision(conn, father, did, "owned", minute, default_via="told")
    m = int(minute if minute is not None else deeds._now(conn))
    day = max(1, m // 1440)
    cast = deeds.cast_of(conn, did)
    sire = next((c for c, r in cast if r == "actor"), "")
    mother = next((c for c, r in cast if r == "partner"), "")
    if not mother and child:
        mrow = _one(
            conn,
            "MATCH (m:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) "
            "WHERE m.gender = 'Female' RETURN m.id ORDER BY m.id LIMIT 1",
            {"c": child},
        )
        mother = (mrow[0] if mrow else "") or ""
    skip = {c for c in (father, mother, sire) if c}
    for knower, _via, _pressed in deeds.knowers(conn, did):
        if knower and knower not in skip:
            _hush(conn, knower, did, father, "asked", day)


def deny(conn, father, child, deed_id, minute) -> None:
    if not father:
        return
    from db import death_engine, deeds
    did = deed_id or _deed_of_child(conn, child)
    cast = deeds.cast_of(conn, did) if did else []
    mother = next((c for c, r in cast if r == "partner"), "")
    is_rumour = False
    if did and deeds.has_word_cols(conn):
        rrow = _one(
            conn,
            "MATCH (d:Deed {id: $d}) RETURN coalesce(d.rumour, false)",
            {"d": did},
        )
        is_rumour = bool(rrow and rrow[0])
    if not child and did:
        child = _child_of_deed(conn, did, cast, father=father, mother=mother, is_rumour=is_rumour)
    if not child:
        return
    if not mother:
        mrow = _one(
            conn,
            "MATCH (m:Character)-[:IS_PARENT_OF]->(c:Character {id: $c}) "
            "WHERE m.gender = 'Female' RETURN m.id ORDER BY m.id LIMIT 1",
            {"c": child},
        )
        mother = (mrow[0] if mrow else "") or ""

    # 1. Two directed deletes for IS_PARENT_OF / IS_CHILD_OF
    conn.execute(
        "MATCH (f:Character {id: $f})-[r:IS_PARENT_OF]->(c:Character {id: $c}) DELETE r",
        {"f": father, "c": child},
    )
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:IS_CHILD_OF]->(f:Character {id: $f}) DELETE r",
        {"f": father, "c": child},
    )

    # 2. If rumour (the child IS his) and no SIRED edge exists, preserve blood
    if is_rumour and _has_table(conn, "SIRED"):
        has_sired = _one(
            conn,
            "MATCH (:Character)-[r:SIRED]->(c:Character {id: $c}) "
            "RETURN r.deed_id ORDER BY r.deed_id LIMIT 1",
            {"c": child},
        )
        if not has_sired:
            conn.execute(
                "MATCH (f:Character {id: $f}), (c:Character {id: $c}) "
                "CREATE (f)-[:SIRED {deed_id: $d}]->(c)",
                {"f": father, "c": child, "d": did or ""},
            )

    # 3. birth_status -> 'bastard'
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.birth_status = 'bastard'",
        {"c": child},
    )

    # 4. Strip 'Heir', delete HEIR_TO to father's titles, refresh_heirs
    f_tids = [
        r[0]
        for r in _rows(
            conn,
            "MATCH (f:Character {id: $f})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN DISTINCT t.id ORDER BY t.id",
            {"f": father},
        )
        if r and r[0]
    ]
    c_tids = [
        r[0]
        for r in _rows(
            conn,
            "MATCH (c:Character {id: $c})-[:HEIR_TO]->(t:TitleNode) "
            "RETURN DISTINCT t.id ORDER BY t.id",
            {"c": child},
        )
        if r and r[0]
    ]
    all_tids = list(dict.fromkeys(f_tids + c_tids))
    for tid in all_tids:
        conn.execute(
            "MATCH (c:Character {id: $c})-[r:HEIR_TO]->(t:TitleNode {id: $tid}) DELETE r",
            {"c": child, "tid": tid},
        )
    _strip_heir_role(conn, child)
    for tid in all_tids:
        death_engine.refresh_heirs(conn, tid)

    # 5. Recompute dynasty, name and is_noble from the MOTHER
    if mother:
        _rehouse_from_parent(conn, child, mother)

    # 6. Father's household learns the deed via 'told' with source father; record denied
    if did:
        _record_decision(conn, father, did, "denied", minute, default_via="told")
        circle = _public_circle(conn, father, child)
        sctx = {}
        seen = {father, child}
        for c in circle:
            if not c or c in seen:
                continue
            seen.add(c)
            deeds.learn(conn, c, did, "told", minute, queue=False, sctx=sctx, source=father)


def acknowledge(conn, sire, child, deed_id, minute) -> None:
    if not sire:
        return
    from db import death_engine, deeds
    did = deed_id or _deed_of_child(conn, child)
    if not child and did:
        child = _child_of_deed(conn, did, deeds.involved(conn, did))
    if not child:
        return

    # 1. CREATE IS_PARENT_OF and IS_CHILD_OF (check-then-create)
    if not _one(
        conn,
        "MATCH (s:Character {id: $s})-[:IS_PARENT_OF]->(c:Character {id: $c}) "
        "RETURN s.id ORDER BY s.id LIMIT 1",
        {"s": sire, "c": child},
    ):
        conn.execute(
            "MATCH (s:Character {id: $s}), (c:Character {id: $c}) "
            "CREATE (s)-[:IS_PARENT_OF]->(c)",
            {"s": sire, "c": child},
        )
    if not _one(
        conn,
        "MATCH (c:Character {id: $c})-[:IS_CHILD_OF]->(s:Character {id: $s}) "
        "RETURN c.id ORDER BY c.id LIMIT 1",
        {"s": sire, "c": child},
    ):
        conn.execute(
            "MATCH (c:Character {id: $c}), (s:Character {id: $s}) "
            "CREATE (c)-[:IS_CHILD_OF]->(s)",
            {"s": sire, "c": child},
        )

    # 2. Delete SIRED edge (directed)
    if _has_table(conn, "SIRED"):
        conn.execute(
            "MATCH (s:Character {id: $s})-[r:SIRED]->(c:Character {id: $c}) DELETE r",
            {"s": sire, "c": child},
        )

    # 3. Dynasty, name and is_noble from sire; birth_status stays 'bastard'
    _rehouse_from_parent(conn, child, sire)
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.birth_status = 'bastard'",
        {"c": child},
    )

    # 4. Sire's household learns the deed via 'told' with source sire
    if did:
        _record_decision(conn, sire, did, "acknowledged", minute, default_via="did")
        circle = _public_circle(conn, sire, child)
        sctx = {}
        seen = {sire, child}
        for c in circle:
            if not c or c in seen:
                continue
            seen.add(c)
            deeds.learn(conn, c, did, "told", minute, queue=False, sctx=sctx, source=sire)

    # 5. refresh_heirs for the sire's titles
    s_tids = [
        r[0]
        for r in _rows(
            conn,
            "MATCH (s:Character {id: $s})-[:HOLDS_TITLE]->(t:TitleNode) "
            "RETURN DISTINCT t.id ORDER BY t.id",
            {"s": sire},
        )
        if r and r[0]
    ]
    for tid in s_tids:
        death_engine.refresh_heirs(conn, tid)


def decide_mechanical(conn, cid, decision, deed_id: str = "") -> str:
    from db import deeds
    if isinstance(decision, dict):
        kind = str(decision.get("kind") or "").strip()
        did = str(deed_id or decision.get("deed_id") or "").strip()
        other = str(decision.get("other") or "").strip()
    else:
        kind = str(decision or "").strip()
        did = str(deed_id or "").strip()
        other = ""
    if not did or not other:
        for d in decisions_for(conn, cid):
            if d.get("kind") == kind and (not did or d.get("deed_id") == did):
                did = did or str(d.get("deed_id") or "")
                other = other or str(d.get("other") or "")
                break
    if did and not other:
        cast = deeds.cast_of(conn, did)
        if kind == "tell_husband":
            other = _live_husband_of(conn, cid)
        elif kind == "name_father":
            other = next((c for c, r in cast if r == "actor"), "")
        elif kind in ("own_or_deny", "acknowledge"):
            other = next((c for c, r in cast if r == "partner"), "")

    traits, _piety, _is_noble = deeds._traits(conn, cid)

    if kind == "tell_husband":
        if "Honest" in traits:
            return "told"
        if "Deceitful" in traits:
            return "kept_secret"
        trust = deeds._score(conn, cid, other, "TRUST_OF") if other else 0
        return "told" if trust >= 40 else "kept_secret"

    if kind == "name_father":
        if "Honest" in traits:
            return "named"
        if "Ambitious" in traits and other:
            _, _, sire_noble = deeds._traits(conn, other)
            sire_wed = bool(_live_husband_of(conn, other))
            if sire_noble and not sire_wed:
                return "named"
        return "kept_secret"

    if kind == "own_or_deny":
        opinion = deeds._score(conn, cid, other, "OPINION_OF") if other else 0
        if (
            (("Wrathful" in traits or "Vengeful" in traits or "Arrogant" in traits) and opinion < 0)
            or opinion <= -50
        ):
            return "denied"
        if "Forgiving" in traits or "Calm" in traits or opinion >= 30:
            return "owned"
        return "owned" if h01(f"own|{cid}|{did}") < 0.5 else "denied"

    if kind == "acknowledge":
        is_married = bool(_live_husband_of(conn, cid))
        has_legit_son = bool(
            _one(
                conn,
                "MATCH (s:Character {id: $s})-[:IS_PARENT_OF]->(k:Character) "
                "WHERE coalesce(k.is_dead, false) = false AND k.gender = 'Male' "
                "AND coalesce(k.birth_status, 'legitimate') IN ['legitimate', 'legitimized'] "
                "RETURN k.id ORDER BY k.id LIMIT 1",
                {"s": cid},
            )
        )
        if not has_legit_son and not is_married:
            return "acknowledged"
        if is_married:
            return "unacknowledged"
        return "acknowledged" if h01(f"ack|{cid}|{did}") < 0.3 else "unacknowledged"

    return ""


def apply(conn, cid, decision, choice, minute=None, deed_id: str = "") -> dict:
    did = ""
    ch = str(choice or "").strip()
    try:
        if not cid or not decision or not ch:
            return {"ok": False, "did": "", "choice": ch}
        if isinstance(decision, dict):
            kind = str(decision.get("kind") or "").strip()
            did = str(deed_id or decision.get("deed_id") or "").strip()
        else:
            kind = str(decision or "").strip()
            did = str(deed_id or "").strip()
        if kind not in DECISION_WORDS or ch not in DECISION_WORDS[kind]:
            return {"ok": False, "did": did, "choice": ch}
        matched = None
        for d in decisions_for(conn, cid):
            if d.get("kind") != kind:
                continue
            if did and d.get("deed_id") != did:
                continue
            matched = d
            break
        if not matched:
            return {"ok": False, "did": did, "choice": ch}
        did = str(matched.get("deed_id") or did or "")
        child = str(matched.get("child") or "")
        other = str(matched.get("other") or "")
        if kind == "tell_husband":
            if ch == "told":
                tell(conn, cid, other, did, minute)
            else:
                keep_secret(conn, cid, did, minute)
        elif kind == "name_father":
            if ch == "named":
                name_father(conn, cid, did, minute)
            else:
                keep_secret(conn, cid, did, minute)
        elif kind == "own_or_deny":
            if ch == "owned":
                own(conn, cid, child, did, minute)
            else:
                deny(conn, cid, child, did, minute)
        elif kind == "acknowledge":
            if ch == "acknowledged":
                acknowledge(conn, cid, child, did, minute)
            else:
                _record_decision(conn, cid, did, "unacknowledged", minute, default_via="did")
        try:
            from db import idle_engine as _ie
            _ie._PAT_CACHE["day"] = None
        except Exception:
            pass
        return {"ok": True, "did": did, "choice": ch}
    except Exception as exc:
        print(f"[paternity] apply({cid}, {decision}, {choice}) failed: {exc}")
        return {"ok": False, "did": did, "choice": ch}


def daily_pass(conn, day_ord, events_out=None) -> dict:
    """Off-screen souls with an open Secret Child decision decide once via the
    mechanical understudy. Never the player, and never souls inside the
    excluded forts (live bubble / player's keep / seat, C2)."""
    stats = {"decided": 0, "by_choice": {}}
    try:
        from db import deeds
        has_st = deeds.has_stance_cols(conn)
        has_wd = deeds.has_word_cols(conn)
        if not has_st and (
            not _has_table(conn, "Deed") or not _has_table(conn, "KNOWS_DEED")
        ):
            return stats
        st_expr = "coalesce(r.stance_why, '')" if has_st else "''"
        bel_expr = "coalesce(r.belief, '')" if has_wd else "''"
        rum_expr = "coalesce(d.rumour, false)" if has_wd else "false"
        kd_rows = _rows(
            conn,
            "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) "
            "WHERE d.ref_id = 'Secret Child' "
            "AND coalesce(c.is_dead, false) = false "
            f"AND NOT ({st_expr} IN $words) "
            f"RETURN c.id, d.id, {st_expr}, 'Player' IN c.roles, "
            f"coalesce(r.via, ''), {bel_expr}, coalesce(d.facts, ''), {rum_expr} "
            "ORDER BY c.id, d.id",
            {"words": sorted(ALL_DECISION_WORDS)},
        )
    except Exception as exc:
        print(f"[paternity] daily_pass read failed: {exc}")
        return stats
    if not kd_rows:
        return stats
    # ONLY a soul who can actually hold an open decision on THAT deed: the
    # mother (tell_husband / name_father), the unwed sire (acknowledge), or the
    # legal father/husband who believes it (own_or_deny). Avoids re-asking
    # bystanders or married-mother sires every day forever.
    dids = sorted({str(r[1]) for r in kd_rows if r[1]})
    actors_by, partners_by, husbands_by, legal_by = {}, {}, {}, {}
    try:
        inv_map = deeds.involved_bulk(conn, dids)
        alg_map = {}
        if has_wd and deeds.has_alleged_in(conn):
            try:
                for d_id, c_id, role in _rows(
                    conn,
                    "MATCH (c:Character)-[r:ALLEGED_IN]->(d:Deed) "
                    "WHERE d.id IN $d RETURN d.id, c.id, r.role",
                    {"d": dids},
                ):
                    alg_map.setdefault(d_id, []).append((c_id, role))
            except Exception:
                pass
        all_partners = set()
        for did in dids:
            cast = list(inv_map.get(did, [])) + alg_map.get(did, [])
            for c, r in cast:
                if r == "actor":
                    actors_by.setdefault(did, set()).add(c)
                elif r == "partner":
                    partners_by.setdefault(did, set()).add(c)
                    all_partners.add(c)
                elif r == "child":
                    legal_by.setdefault(did, set()).update(legal_parents_of(conn, c))
        if all_partners:
            from db import kin as _kin
            kg = _kin.graph(conn)
            if kg is not None:
                mar_map = {m: kg.mar.get(m, ()) for m in all_partners}
            else:
                mar_map = {}
                for m_id, h_id in _rows(
                    conn,
                    "MATCH (m:Character)-[:MARRIED_TO]-(h:Character) "
                    "WHERE m.id IN $m RETURN m.id, h.id",
                    {"m": sorted(all_partners)},
                ):
                    mar_map.setdefault(m_id, set()).add(h_id)
            for did, ps in partners_by.items():
                hs = husbands_by.setdefault(did, set())
                for m_id in ps:
                    hs.update(mar_map.get(m_id, ()))
    except Exception as exc:
        print(f"[paternity] daily_pass deciders read failed: {exc}")
        return stats
    knowers = []
    seen = set()
    for cid, did, why, is_pl, via, raw_bel, raw_facts, is_rum in kd_rows:
        if not cid or bool(is_pl) or (why or "") in ALL_DECISION_WORDS:
            continue
        s_cid, s_did = str(cid), str(did)
        if s_cid in seen:
            continue
        facts = {f for f in (raw_facts or "").split(",") if f}
        unwed = "unwed" in facts
        rum = bool(is_rum)
        can = (
            (not rum and s_cid in partners_by.get(s_did, ()) and (via == "did" or unwed))
            or (not rum and s_cid in actors_by.get(s_did, ()) and unwed)
            or (
                via != "did"
                and s_cid not in partners_by.get(s_did, ())
                and deeds.belief_of(via or "", raw_bel or "") in ("believed", "certain")
                and (s_cid in husbands_by.get(s_did, ()) or s_cid in legal_by.get(s_did, ()))
            )
        )
        if can:
            seen.add(s_cid)
            knowers.append(s_cid)
    if not knowers:
        return stats
    try:
        from db import court_plots
        player, excluded = court_plots.excluded_forts(conn)
    except Exception:
        player, excluded = "", set()
    if not player:
        try:
            prow = _one(
                conn,
                "MATCH (p:Character) WHERE 'Player' IN p.roles "
                "RETURN p.id ORDER BY p.id ASC LIMIT 1",
            )
            player = str(prow[0] or "") if prow else ""
        except Exception:
            player = ""
    from db import plot_schemes
    d_ord = _to_ord(day_ord)
    minute = (d_ord if d_ord is not None else int(day_ord or 0)) * 1440 + 9 * 60
    for knower in knowers:
        try:
            if knower == player:
                continue
            home = plot_schemes.court_of_soul(conn, knower)
            if home in excluded:
                continue
            for d in decisions_for(conn, knower):
                choice = decide_mechanical(conn, knower, d)
                res = apply(
                    conn,
                    knower,
                    d,
                    choice,
                    minute,
                    deed_id=d["deed_id"],
                )
                if res.get("ok"):
                    stats["decided"] += 1
                    stats["by_choice"][choice] = (
                        stats["by_choice"].get(choice, 0) + 1
                    )
        except Exception as exc:
            print(f"[paternity] daily_pass({knower}) failed: {exc}")
            continue
    return stats


def settle_worldgen(conn) -> dict:
    """Settle worldgen Secret Child bastards into the runtime paternity shape:
    - Married mother -> husband becomes legal father (IS_PARENT_OF/IS_CHILD_OF),
      sire gets SIRED {deed_id}, child birth_status='legitimate', rehoused from
      husband, 'married_other' in deed.facts.
    - Unwed mother -> sire loses IS_PARENT_OF/IS_CHILD_OF and gets SIRED {deed_id},
      birth_status stays 'bastard', rehoused from mother, 'unwed' in deed.facts.
    - Public bastard (no 'Secret Child' deed between mother and sire) -> kept as is.
    """
    ensure_schema(conn)
    out = {"moved_to_husband": 0, "made_sired_unwed": 0, "public_kept": 0}
    if not _has_table(conn, "Character"):
        print(
            f"[paternity] worldgen: moved_to_husband={out['moved_to_husband']}, "
            f"made_sired_unwed={out['made_sired_unwed']}, "
            f"public_kept={out['public_kept']}"
        )
        return out
    cands = _rows(
        conn,
        "MATCH (c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "AND coalesce(c.birth_status, '') = 'bastard' "
        "RETURN c.id ORDER BY c.id",
    )
    for (cid,) in cands:
        if not cid:
            continue
        try:
            prows = _rows(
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
            # THE PLAYER'S OWN forge child (the setup book's lover's child)
            # keeps its old shape: the lord chose it, knows it, and his family
            # map / HAS_MET / tree all read IS_PARENT_OF (lover_child_probe i).
            # Its secrecy is the Secret Child deed, as before.
            _prow = _one(conn, "MATCH (p:Character {id: $p}) RETURN p.roles",
                         {"p": sire})
            if _prow and "Player" in list(_prow[0] or []):
                out["player_kept"] = out.get("player_kept", 0) + 1
                continue

            drow = None
            if _has_table(conn, "Deed") and _has_table(conn, "INVOLVED_IN"):
                crow = _one(
                    conn,
                    "MATCH (c:Character {id: $c})-[rc:INVOLVED_IN]->(d:Deed) "
                    "WHERE rc.role = 'child' AND d.ref_id = 'Secret Child' "
                    "RETURN d.id, coalesce(d.facts, '') ORDER BY d.id LIMIT 1",
                    {"c": cid},
                )
                if crow and crow[0]:
                    cdid = str(crow[0])
                    m_r = _one(
                        conn,
                        "MATCH (m:Character {id: $m})-[rm:INVOLVED_IN]->(d:Deed {id: $d}) "
                        "WHERE rm.role IN ['actor', 'partner'] "
                        "RETURN coalesce(rm.role, '') ORDER BY rm.role LIMIT 1",
                        {"m": mother, "d": cdid},
                    )
                    s_r = _one(
                        conn,
                        "MATCH (s:Character {id: $s})-[rs:INVOLVED_IN]->(d:Deed {id: $d}) "
                        "WHERE rs.role IN ['actor', 'partner'] "
                        "RETURN coalesce(rs.role, '') ORDER BY rs.role LIMIT 1",
                        {"s": sire, "d": cdid},
                    )
                    drow = (
                        cdid,
                        (m_r[0] if m_r else "") or "",
                        (s_r[0] if s_r else "") or "",
                        crow[1] or "",
                    )
                if not drow:
                    mrows = _rows(
                        conn,
                        "MATCH (m:Character {id: $m})-[rm:INVOLVED_IN]->(d:Deed)"
                        "<-[rs:INVOLVED_IN]-(s:Character {id: $s}) "
                        "WHERE d.ref_id = 'Secret Child' "
                        "AND rm.role IN ['actor', 'partner'] "
                        "AND rs.role IN ['actor', 'partner'] "
                        "RETURN d.id, coalesce(rm.role, ''), coalesce(rs.role, ''), "
                        "coalesce(d.facts, '') ORDER BY d.id",
                        {"m": mother, "s": sire},
                    )
                    for mr in mrows:
                        if not mr or not mr[0]:
                            continue
                        other_c = _one(
                            conn,
                            "MATCH (k:Character)-[rk:INVOLVED_IN]->(d:Deed {id: $d}) "
                            "WHERE rk.role = 'child' AND k.id <> $c "
                            "RETURN k.id ORDER BY k.id LIMIT 1",
                            {"d": mr[0], "c": cid},
                        )
                        if not other_c:
                            drow = mr
                            break
                    if not drow and mrows:
                        drow = mrows[0]
            if not drow or not drow[0]:
                out["public_kept"] += 1
                continue

            did = str(drow[0])
            m_role = str(drow[1] or "")
            s_role = str(drow[2] or "")
            raw_facts = str(drow[3] or "")

            if s_role != "actor" or m_role != "partner":
                conn.execute(
                    "MATCH (s:Character {id: $s})-[r:INVOLVED_IN]->(d:Deed {id: $d}) "
                    "WHERE r.role IN ['actor', 'partner'] SET r.role = 'actor'",
                    {"s": sire, "d": did},
                )
                conn.execute(
                    "MATCH (m:Character {id: $m})-[r:INVOLVED_IN]->(d:Deed {id: $d}) "
                    "WHERE r.role IN ['actor', 'partner'] SET r.role = 'partner'",
                    {"m": mother, "d": did},
                )

            hrow = _one(
                conn,
                "MATCH (m:Character {id: $m})-[:MARRIED_TO]-(h:Character) "
                "WHERE h.id <> $m AND h.id <> $s AND h.gender = 'Male' "
                "RETURN h.id ORDER BY coalesce(h.is_dead, false) ASC, h.id ASC LIMIT 1",
                {"m": mother, "s": sire},
            )
            husband = (hrow[0] if hrow and hrow[0] else "") or ""

            conn.execute(
                "MATCH (s:Character {id: $s})-[r:IS_PARENT_OF]->(c:Character {id: $c}) DELETE r",
                {"s": sire, "c": cid},
            )
            conn.execute(
                "MATCH (c:Character {id: $c})-[r:IS_CHILD_OF]->(s:Character {id: $s}) DELETE r",
                {"s": sire, "c": cid},
            )

            srow = _one(
                conn,
                "MATCH (s:Character {id: $s})-[r:SIRED]->(c:Character {id: $c}) "
                "RETURN r.deed_id ORDER BY s.id LIMIT 1",
                {"s": sire, "c": cid},
            )
            if not srow:
                conn.execute(
                    "MATCH (s:Character {id: $s}), (c:Character {id: $c}) "
                    "CREATE (s)-[:SIRED {deed_id: $d}]->(c)",
                    {"s": sire, "c": cid, "d": did},
                )
            elif (srow[0] or "") != did:
                conn.execute(
                    "MATCH (s:Character {id: $s})-[r:SIRED]->(c:Character {id: $c}) "
                    "SET r.deed_id = $d",
                    {"s": sire, "c": cid, "d": did},
                )

            if husband:
                if not _one(
                    conn,
                    "MATCH (h:Character {id: $h})-[:IS_PARENT_OF]->(c:Character {id: $c}) "
                    "RETURN h.id ORDER BY h.id LIMIT 1",
                    {"h": husband, "c": cid},
                ):
                    conn.execute(
                        "MATCH (h:Character {id: $h}), (c:Character {id: $c}) "
                        "CREATE (h)-[:IS_PARENT_OF]->(c)",
                        {"h": husband, "c": cid},
                    )
                if not _one(
                    conn,
                    "MATCH (c:Character {id: $c})-[:IS_CHILD_OF]->(h:Character {id: $h}) "
                    "RETURN c.id ORDER BY c.id LIMIT 1",
                    {"h": husband, "c": cid},
                ):
                    conn.execute(
                        "MATCH (c:Character {id: $c}), (h:Character {id: $h}) "
                        "CREATE (c)-[:IS_CHILD_OF]->(h)",
                        {"h": husband, "c": cid},
                    )
                conn.execute(
                    "MATCH (c:Character {id: $c}) SET c.birth_status = 'legitimate'",
                    {"c": cid},
                )
                facts_list = [f for f in raw_facts.split(",") if f]
                if "married_other" not in facts_list:
                    facts_list.append("married_other")
                    conn.execute(
                        "MATCH (d:Deed {id: $d}) SET d.facts = $f",
                        {"d": did, "f": ",".join(facts_list)},
                    )
                _rehouse_from_parent(conn, cid, husband)
                out["moved_to_husband"] += 1
            else:
                facts_list = [f for f in raw_facts.split(",") if f]
                if "unwed" not in facts_list:
                    facts_list.append("unwed")
                    conn.execute(
                        "MATCH (d:Deed {id: $d}) SET d.facts = $f",
                        {"d": did, "f": ",".join(facts_list)},
                    )
                _rehouse_from_parent(conn, cid, mother)
                out["made_sired_unwed"] += 1

            have = _rows(
                conn,
                "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed {id: $d}) "
                "RETURN r.role",
                {"c": cid, "d": did},
            )
            if not any((r[0] or "") == "child" for r in have):
                conn.execute(
                    "MATCH (c:Character {id: $c}), (d:Deed {id: $d}) "
                    "CREATE (c)-[:INVOLVED_IN {role: 'child', text: '', seq: -1}]->(d)",
                    {"c": cid, "d": did},
                )
        except Exception as exc:
            print(f"[paternity] settle_worldgen({cid}) failed: {exc}")
            continue

    print(
        f"[paternity] worldgen: moved_to_husband={out['moved_to_husband']}, "
        f"made_sired_unwed={out['made_sired_unwed']}, "
        f"public_kept={out['public_kept']}"
    )
    return out

