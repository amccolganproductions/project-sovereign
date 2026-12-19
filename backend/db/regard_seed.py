"""The one writer of a soul's first-impression regard toward the player (moved verbatim out of
main.py so ruler_circle can reach it at boot, before main.py has reached its definition).
main.seed_default_regard stays as a facade of the same name."""
import zlib


def seed_default_regard(conn, cid, pid, traits, age):
    """Deterministic first-impression regard toward the player — station
    deference plus temperament, never flat zeros. Idempotent: a soul who
    already HAS an OPINION_OF edge keeps every feeling they earned."""
    if not pid or cid == pid:
        return False
    # No early return on an existing OPINION_OF alone (a first glance can have written FEAR /
    # ATTRACTION first): each table is guarded on its own below, so a soul keeps every feeling
    # he earned and still gets the missing TRUST / ESTEEM, never a doubled edge.
    def _absent(table):
        return not conn.execute(
            f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) "
            "RETURN r", {"a": cid, "b": pid}).has_next()

    if not any(_absent(t) for t in ("OPINION_OF", "TRUST_OF", "FEAR_OF", "ATTRACTION_TO",
                                    "ESTEEM_OF")):
        return False                  # nothing missing: keeps every feeling they earned
    h = zlib.crc32(f"regard:{cid}".encode())
    tblob = " ".join(str(t).lower() for t in (traits or []))
    opinion = (h % 31) - 10           # -10..+20: most lean deferent
    trust = ((h >> 5) % 25) - 12      # -12..+12
    fear = 8 + ((h >> 10) % 18)       # 8..25: a commoner before their lord
    from db import ages as _ages_rs
    attraction = ((h >> 15) % 11) - 5 if (age or 0) >= _ages_rs.ROMANCE_MIN else 0
    _pin_attraction = False   # API edition: no attraction toward/from a romance minor
    if "craven" in tblob or "timid" in tblob or "paranoi" in tblob:
        fear += 15
    if "brave" in tblob or "bold" in tblob:
        fear -= 8
    if "cynic" in tblob:
        trust -= 12
    if "trusting" in tblob or "kind" in tblob:
        trust += 10
    if "ambiti" in tblob:
        opinion += 8

    # A RULER's view of the lord also carries the political terms (faith, kin, duty, grievance,
    # rivalry; fear of the stronger): ruler_circle.view is None for anyone who is no ruler. This
    # seeder is the ONE writer of the edge, so first_glance never adds them for a player pair.
    try:
        from db import ruler_circle as _rcv
        _pv = _rcv.view(conn, cid, pid)
        if _pv:
            opinion += _pv[0]
            if _pv[1]:
                fear += _pv[1]
    except Exception as _pe:
        print(f"[regard] political view skipped for {cid}: {_pe}")

    # Esteem (soul M3): the first impression carries the moral read too —
    # what this soul ADMIRES against what the player visibly IS. Its verdict
    # (admiration or reproach on a shortfall) is pair-seeded, so meeting the
    # lord twice never re-rolls how a man feels about being outshone.
    # Since the esteem-flags epic envy is HIGH esteem + LOW opinion: the opinion
    # term is the flag's (opinion_delta), not the esteem score, and `rolled`
    # latches the shortfall poles so play never re-rolls this admirer (U4).
    esteem, reproach, admires, rolled_s = 0, False, False, ""
    try:
        from db.generator import esteem_core, rolled_poles
        from db import virtues as _vt
        from db import jealousy as _jl_rs
        _erow = conn.execute(
            "MATCH (c:Character {id: $c}) "
            "RETURN c.values, c.visible_traits, coalesce(c.outlook, 50), "
            "c.gender, c.sexuality",
            {"c": cid})
        _prow = conn.execute(
            "MATCH (p:Character {id: $p}) RETURN p.visible_traits, p.gender, p.dob",
            {"p": pid})
        if _erow.has_next() and _prow.has_next():
            _vals, _vis, _out, _cg, _cs = _erow.get_next()
            _ptraits, _pg, _pdob = _prow.get_next()
            if not _vt.orientation_ok(_cs, _cg, _pg):
                attraction -= 100
            _gd0 = conn.execute("MATCH (g:GameState) RETURN g.current_date")
            _today0 = _gd0.get_next()[0] if _gd0.has_next() else None
            _padult_cal = None
            if _today0 and _pdob:
                _padult_cal = (_today0.year - _pdob.year
                               - ((_today0.month, _today0.day) < (_pdob.month, _pdob.day)))
            if _ages_rs.ROMANCE_MIN > _ages_rs.ADULT_AGE and (
                    age is None or age < _ages_rs.ROMANCE_MIN
                    or (_padult_cal is not None and _padult_cal < _ages_rs.ROMANCE_MIN)):
                _pin_attraction = True
            esteem, reproach, admires, _opd = esteem_core(
                _vals, _vis, _out, _ptraits, pair_key=f"{cid}:{pid}",
                jealousy=_jl_rs.jealousy_of(conn, cid))
            opinion += _opd
            rolled_s = ",".join(rolled_poles(_vals, _vis, _ptraits))
            if admires:
                _padult = False
                _gd = conn.execute("MATCH (g:GameState) RETURN g.current_date")
                _today = _gd.get_next()[0] if _gd.has_next() else None
                if _today and _pdob:
                    _padult = (_today.year - _pdob.year
                               - ((_today.month, _today.day) < (_pdob.month, _pdob.day))
                               ) >= _ages_rs.ROMANCE_MIN
                # kin: virtues._kin reads IS_PARENT_OF (parent/child, siblings);
                # it answers True on any trouble, the safe side.
                attraction += _vt.admire_pull(
                    (age or 0) >= _ages_rs.ROMANCE_MIN and _padult, _vt._kin(conn, cid, pid),
                    _vt.orientation_ok(_cs, _cg, _pg))
    except Exception as _ee:
        print(f"[regard] esteem seed skipped for {cid}: {_ee}")

    if _pin_attraction:
        attraction = -100

    # ONE EDGE PER TABLE, EVER (2026-10-23). The OPINION_OF gate above is not
    # enough on its own: the first glance (household_generator.first_glance,
    # run by ensure_has_met at every meeting) writes FEAR_OF and ATTRACTION_TO
    # with no opinion, so a thin soul the lord met and who was enriched after
    # got BOTH tables twice - and the dossier's point read and the room's bulk
    # read then showed different numbers (bulk_reads_probe). Each table is
    # written only where it is absent; what the glance saw stands.
    for table, score in (("OPINION_OF", opinion), ("TRUST_OF", trust),
                         ("FEAR_OF", fear), ("ATTRACTION_TO", attraction)):
        if not _absent(table):
            continue
        conn.execute(
            f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
            f"CREATE (a)-[:{table} {{score: $s}}]->(b)",
            {"a": cid, "b": pid, "s": max(-100, min(100, int(score)))})
    if _absent("ESTEEM_OF"):
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "CREATE (a)-[:ESTEEM_OF {score: $s, reproach: $r, admires: $m, "
            "rolled: $o}]->(b)",
            {"a": cid, "b": pid, "s": max(-100, min(100, int(esteem))),
             "r": bool(reproach), "m": bool(admires), "o": rolled_s or ""})
    return True
