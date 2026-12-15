"""
matchmaking.py — the parish register (religion epic, M8).

THE population fix: the demography's -80/yr drift exists because nothing
ever creates new MARRIED_TO edges after worldgen. This module pairs the
eligible living — same settlement, same faith, doctrine-gated — and turns
betrothals into weddings.

Runs INSIDE lifecycle_engine._run_day (shares its cursor and 30-day
catch-up — a separate cursor would reintroduce the jump-cursor bug class):
  - weekly  (day_ord % MATCH_INTERVAL_D == 3): the pairing pass
  - daily   : betrothals whose wed_day has come become marriages
  - monthly (day_ord % 30 == 11): noble men of concubinage faiths take a
    concubine from the settlement's unbound women

Deterministic throughout: keyed h01 dice, sorted iteration, idempotent
edge writes (religion_mechanics owns the edge idioms).
"""

from db import kin
from db import pass_memo
from db import religion
from db import religion_catalog as catalog
from db import religion_mechanics as rm

import datetime

_rows = religion._rows
_one = religion._one
h01 = religion.h01

MATCH_ATTEMPTS_PER_SETTLEMENT = 8   # can_marry calls are bounded per pass
CROSS_PLACE_MATCH_P = 0.18          # ~15-20% commoner matches cross neighbouring places
_SEAT_BOUND_ROLES = frozenset({
    "Merchant", "Priest", "Monk", "Nun", "Gaoler", "Market Warden", "Sheriff",
    "Reeve", "Mayor", "Hamlet Elder", "Innkeeper", "Miller", "Shipmaster",
    "Carter", "Bailiff", "Castellan",
})


def daily(conn, day_ord, events, state):
    """Called once per lifecycle day."""
    rm.ensure_schema(conn)
    with pass_memo.request_scope():
        _wedding_scan(conn, day_ord, events, state)
        if day_ord % rm.MATCH_INTERVAL_D == 3:
            _pairing_pass(conn, day_ord, events, state)
        if day_ord % 30 == 11:
            _concubine_pass(conn, day_ord, events, state)


# ---------------------------------------------------------------------------
# census
# ---------------------------------------------------------------------------

@pass_memo.snapshot("matchmaking.faith_of", r"FOLLOWS_RELIGION")
def _faith_map(conn):
    return {r[0]: r[1] for r in _rows(
        conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
              "RETURN c.id, r.id")}


def _census(conn, day_ord):
    """Singles by (settlement, faith): eligible men and women. One sweep."""
    today = datetime.date.fromordinal(day_ord)
    faith_of = _faith_map(conn)
    if faith_of is None:
        faith_of = {r[0]: r[1] for r in _rows(
            conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                  "RETURN c.id, r.id")}
    g_kin = kin.graph(conn) if pass_memo.is_active() else None
    if g_kin is not None:
        wives_count = {c: len(s) for c, s in g_kin.mar.items()}
        living_wives = {c: len(s - g_kin.dead - {c}) for c, s in g_kin.mar.items()}
    else:
        wives_count, _liv = {}, {}
        for a, b, b_dead in _rows(
                conn, "MATCH (a:Character)-[:MARRIED_TO]->(b:Character) "
                      "RETURN a.id, b.id, coalesce(b.is_dead, false)"):
            wives_count[a] = wives_count.get(a, 0) + 1
            if not b_dead:
                _liv.setdefault(a, set()).add(b)
        living_wives = {c: len(s) for c, s in _liv.items()}
    bound_women = {r[0] for r in _rows(
        conn, "MATCH (k:Character)-[:CONCUBINE_OF]->(:Character) RETURN k.id")}
    betrothed = {r[0] for r in _rows(
        conn, "MATCH (a:Character)-[:BETROTHED_TO]->(:Character) RETURN a.id")}
    mourning = set()
    rows = _rows(conn, "MATCH (s:Character)-[:WIDOW_OF]->(d:Character) "
                       "RETURN s.id, d.died_on")
    for cid, died_on in rows:
        rid = faith_of.get(cid) or "rel_catholic"
        term = catalog.doctrine(rid, "mourning_days", rm.MOURNING_DEFAULT_D)
        if died_on and (today - died_on).days < term:
            mourning.add(cid)
    try:
        from db.journey_runtime import travelling_cids
        import json as _json
        jrow = _one(conn, "MATCH (g:GameState) RETURN g.journeys")
        away = travelling_cids(_json.loads(jrow[0]) if jrow and jrow[0] else [])
    except Exception:
        away = set()

    groups = {}
    for r in _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE coalesce(c.is_dead, false) = false AND c.dob IS NOT NULL "
            "AND NOT 'Player' IN c.roles "
            "AND NOT 'Visiting' IN c.roles "
            "AND c.pregnant_due IS NULL "
            "OPTIONAL MATCH (s:LocationNode)-[:CONTAINS]->(l) "
            "OPTIONAL MATCH (s2:LocationNode)-[:CONTAINS]->(s) "
            "RETURN c.id, c.gender, c.dob, coalesce(c.is_noble, false), "
            "l.id, l.type, s.id, s2.id"):
        cid, gender, dob, noble, lid, ltype, sid, s2id = r
        if cid in betrothed or cid in mourning or cid in away:
            continue
        # The settlement is the fort or town, never the building and never
        # the ROOM. A soul in a keep's solar used to be partitioned into a
        # one-room "settlement" of its own and could never be paired — the
        # castle stayed single while the village married (2026-09-02).
        if ltype == "Structure":
            settlement = sid or lid
        elif ltype == "Room":
            settlement = s2id or sid or lid
        else:
            settlement = lid
        rid = faith_of.get(cid)
        if not rid or not settlement:
            continue
        age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
        person = {"cid": cid, "gender": gender, "dob": dob, "age": age,
                  "noble": bool(noble), "faith": rid,
                  "wives_count": living_wives.get(cid, 0)}
        g = groups.setdefault((settlement, catalog.resolve_id(rid)), {"m": [], "w": []})
        if gender == "Male":
            cap = {"monogamy": 1, "polygyny_4": 4, "polygyny_unlimited": 8}.get(
                catalog.doctrine(rid, "marriage_type", "monogamy"), 1)
            if cap > 1 and not noble:
                cap = 1  # commoner polygyny off — prevents runaway households
            if rm.GROOM_AGE[0] <= age <= rm.GROOM_AGE[1] \
                    and wives_count.get(cid, 0) < cap:
                g["m"].append(person)
        elif gender == "Female":
            if rm.BRIDE_AGE[0] <= age <= rm.BRIDE_AGE[1] \
                    and wives_count.get(cid, 0) == 0 and cid not in bound_women:
                g["w"].append(person)
    return groups


# ---------------------------------------------------------------------------
# passes
# ---------------------------------------------------------------------------

def _neighbor_places(conn):
    """County membership and bordering counties for cross-place commoner matching
    (Settlement / Village / Hamlet only — never Fortifications)."""
    county_of, by_county, adj = {}, {}, {}
    for co, sid in _rows(
            conn,
            "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode) "
            "WHERE s.type IN ['Settlement', 'Village', 'Hamlet'] "
            "RETURN c.id, s.id ORDER BY c.id, s.id"):
        county_of[sid] = co
        by_county.setdefault(co, []).append(sid)
    for a, b in _rows(
            conn,
            "MATCH (a:LocationNode {type: 'County'})-[:BORDERS]->"
            "(b:LocationNode {type: 'County'}) RETURN a.id, b.id"):
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    return county_of, by_county, adj


def _seat_bound_cids(conn):
    """Living cids who hold a seat/office/fort post or sole workplace and must not be
    relocated out of their settlement by a cross-place commoner match."""
    bound = set()
    for cid, roles, cof in _rows(
            conn,
            "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.roles, coalesce(c.council_of, '')"):
        if cof or (set(roles or ()) & _SEAT_BOUND_ROLES):
            bound.add(str(cid))
    try:
        for (cid,) in _rows(
                conn,
                "MATCH (c:Character)-[:HEADS]->(:LocationNode) "
                "WHERE coalesce(c.is_dead, false) = false RETURN DISTINCT c.id"):
            bound.add(str(cid))
    except Exception:
        pass
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {type: 'Fortification'}) "
        "WHERE coalesce(c.is_dead, false) = false RETURN DISTINCT c.id",
        "MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode)<-[:CONTAINS]-(f:LocationNode {type: 'Fortification'}) "
        "WHERE coalesce(c.is_dead, false) = false RETURN DISTINCT c.id",
        "MATCH (c:Character)-[:LOCATED_IN]->(r:LocationNode)<-[:CONTAINS]-(b:LocationNode)<-[:CONTAINS]-(f:LocationNode {type: 'Fortification'}) "
        "WHERE coalesce(c.is_dead, false) = false RETURN DISTINCT c.id",
    ):
        for (cid,) in _rows(conn, q):
            bound.add(str(cid))
    try:
        from db import workplace as _wp
        by_wp = {}
        for cid, wid in _wp.bulk_workplaces(conn).items():
            if wid:
                by_wp.setdefault(str(wid), set()).add(str(cid))
        for cid, bid, bname, raw in _rows(
                conn,
                "MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {type: 'Structure'}) "
                "WHERE coalesce(c.is_dead, false) = false "
                "RETURN c.id, b.id, b.name, coalesce(b.blob, '')"):
            bl = _wp._blob(raw)
            sub = str(bl.get("charter_subcategory") or bname or "")
            if bl.get("charter_category") != "Residential" and sub not in _wp.RESIDENTIAL_SUBCATS:
                by_wp.setdefault(str(bid), set()).add(str(cid))
        for staff in by_wp.values():
            if len(staff) == 1:
                bound.update(staff)
    except Exception:
        pass
    return bound


def _is_fort_place(conn, place_id):
    if not place_id:
        return False
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type", {"id": place_id})
    return bool(row and row[0] == "Fortification")


def _place_of(conn, cid):
    """Settlement / Village / Hamlet / Fortification containing `cid`, or None."""
    from db import word as _word, life_deeds as _ld
    tree = _word.loc_tree(conn)
    if tree is not None:
        lid = _ld.location_of(conn, cid)
        if not lid:
            return None
        parents_of, _, type_of = tree
        ltype = type_of.get(lid)
        ps = parents_of.get(lid)
        sid = ps[0] if ps else None
        if ltype == "Structure":
            return sid or lid
        if ltype == "Room":
            ps2 = parents_of.get(sid) if sid else None
            s2id = ps2[0] if ps2 else None
            return s2id or sid or lid
        return lid
    row = _one(
        conn,
        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
        "OPTIONAL MATCH (s:LocationNode)-[:CONTAINS]->(l) "
        "OPTIONAL MATCH (s2:LocationNode)-[:CONTAINS]->(s) "
        "RETURN l.id, l.type, s.id, s2.id ORDER BY l.id LIMIT 1",
        {"id": cid},
    )
    if not row:
        return None
    lid, ltype, sid, s2id = row
    if ltype == "Structure":
        return sid or lid
    if ltype == "Room":
        return s2id or sid or lid
    return lid


def _pairing_pass(conn, day_ord, events, state):
    groups = _census(conn, day_ord)
    # A soul named in a match_offer still riding or awaiting an answer is not
    # the parish register's to pair (Argon F5): the houses are mid-bargain.
    try:
        from db import matches
        abroad = matches.souls_in_flight(conn)
    except Exception:
        abroad = set()
    if abroad:
        for g in groups.values():
            g["m"] = [p for p in g["m"] if p["cid"] not in abroad]
            g["w"] = [p for p in g["w"] if p["cid"] not in abroad]
    county_of, by_county, adj = _neighbor_places(conn) if len(groups) > 1 else ({}, {}, {})
    seat_bound = _seat_bound_cids(conn) if len(groups) > 1 else set()
    women_by_key = {
        k: sorted(g["w"], key=lambda p: (-p["age"], p["cid"]))
        for k, g in groups.items()
    }
    matched = 0
    for (settlement, rid) in sorted(groups):
        g = groups[(settlement, rid)]
        men = sorted(g["m"], key=lambda p: (-p["age"], p["cid"]))
        women = women_by_key[(settlement, rid)]
        co = county_of.get(settlement)
        nbrs = [
            s2 for _, s2 in sorted(
                (0 if c2 == co else 1, s2)
                for c2 in (([co] + sorted(adj.get(co, ()))) if co else ())
                for s2 in by_county.get(c2, ())
                if s2 != settlement and (s2, rid) in women_by_key
            )
        ]
        made = 0
        attempts = 0
        for man in men:
            if made >= rm.MATCH_MAX_PER_SETTLEMENT \
                    or attempts >= MATCH_ATTEMPTS_PER_SETTLEMENT:
                break
            pools = [women]
            if not man["noble"] and nbrs:
                st = int(h01(f"xnbr|{man['cid']}|{day_ord}") * len(nbrs)) % len(nbrs)
                xpools = [women_by_key[(nbrs[(st + k) % len(nbrs)], rid)]
                          for k in range(min(4, len(nbrs)))]
                if h01(f"xmatch|{man['cid']}|{day_ord}") < CROSS_PLACE_MATCH_P:
                    pools = xpools + [women]
                elif h01(f"xmatch_fb|{man['cid']}|{day_ord}") < CROSS_PLACE_MATCH_P:
                    pools = [women] + xpools
            best, best_pool = None, None
            for pool in pools:
                is_cross = pool is not women
                for woman in pool:
                    if abs(woman["age"] - man["age"]) <= rm.AGE_GAP_MAX \
                            and woman["noble"] == man["noble"] \
                            and (not is_cross or (not woman["noble"]
                                 and not (man["cid"] in seat_bound and woman["cid"] in seat_bound))):
                        best, best_pool = woman, pool
                        break
                if best is not None:
                    break
            if not best:
                continue
            attempts += 1
            if h01(f"match|{man['cid']}|{best['cid']}|{day_ord}") >= rm.MATCH_ACCEPT_P:
                continue
            ok, _why = rm.can_marry(
                conn, man["cid"], best["cid"],
                preloaded={man["cid"]: man, best["cid"]: best})
            if not ok:
                best_pool.remove(best)
                continue
            wed_day = datetime.date.fromordinal(
                day_ord + rm.BETROTHAL_D
                + int(h01(f"wed|{man['cid']}|{best['cid']}") * 14))
            if not rm.betroth(conn, man["cid"], best["cid"], wed_day, deed=True):
                best_pool.remove(best)  # the edge guard refused (no known birth)
                continue
            best_pool.remove(best)
            made += 1
            matched += 1
            # No line (2026-09-23): a betrothal in some noble house is not
            # the lord's to know unless word of it reaches him.
    if matched:
        stats = state.setdefault("stats", {})
        stats["betrothals"] = stats.get("betrothals", 0) + matched


def _reset_wed_day(conn, a, b, day):
    for x, y in ((a, b), (b, a)):
        conn.execute("MATCH (x:Character {id: $x})-[r:BETROTHED_TO]->"
                     "(y:Character {id: $y}) SET r.wed_day = $d",
                     {"x": x, "y": y, "d": day})


def _break_promise(conn, a, b):
    for x, y in ((a, b), (b, a)):
        conn.execute("MATCH (x:Character {id: $x})-[r:BETROTHED_TO]->"
                     "(y:Character {id: $y}) DELETE r", {"x": x, "y": y})


def _name(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
    return row[0] if row and row[0] else "someone"


def finish_wedding_move(conn, groom, bride, today, matri, events=None, state=None, *, fixed_rulers=None, seat_bound=None):
    """Post-rm.wed relocation, court exit, household roles, stats & kin visit (shared by live rite)."""
    day_ord = today.toordinal() if hasattr(today, "toordinal") else int(today)
    _after_wedding(conn, groom, bride)
    fixed_rulers = _rulers_and_player(conn) if fixed_rulers is None else fixed_rulers
    arranged = _arranged_mover(conn, groom, bride, matri, fixed=fixed_rulers)
    try:
        from db import household_roles as _hr_wed
    except Exception:
        _hr_wed = None
    if arranged is None:
        rid, _n = religion.religion_of(conn, groom)
        mover, anchor = (groom, bride) if catalog.doctrine(rid or "rel_catholic", "matrilocal", False) else (bride, groom)
        skip_reloc, mp, ap = False, _place_of(conn, mover), _place_of(conn, anchor)
        if mp and ap and mp != ap:
            sb = _seat_bound_cids(conn) if seat_bound is None else seat_bound
            m_fort, a_fort = _is_fort_place(conn, mp), _is_fort_place(conn, ap)
            if (mover in sb) or (a_fort and not m_fort):
                if not ((anchor in sb) or (m_fort and not a_fort)): mover, anchor = anchor, mover
                else: skip_reloc = True
        _old_fort = _hr_wed.fort_of(conn, mover) if _hr_wed else None
        if not skip_reloc: _relocate(conn, mover, anchor)
        if _old_fort and (_hr_wed.fort_of(conn, mover) if _hr_wed else _old_fort) != _old_fort:
            _leave_old_court(conn, mover, today)
    else:
        mover, anchor = arranged
        _old_fort = (_hr_wed.fort_of(conn, mover) if (_hr_wed and mover) else None)
        if mover:
            _leave_old_court(conn, mover, today)
            _seat_with_household(conn, mover, anchor)
            _regard_of_the_match(conn, mover, anchor, today)
            try:
                from db import faith_spread
                faith_spread.on_wedding(conn, groom, bride, mover, anchor, today)
            except Exception as exc:
                print(f"[matchmaking] wedding conversion skipped: {exc}")
        else:
            anchor = groom
    if _hr_wed:
        try: _hr_wed.on_marriage(conn, groom, bride, mover, _old_fort)
        except Exception: pass
    if isinstance(state, dict):
        stats = state.setdefault("stats", {}); stats["weddings"] = stats.get("weddings", 0) + 1
    try:
        from db import visits as _visits
        _disp = getattr(_visits, "maybe_dispatch_kin_visit", None)
        _wp = _place_of(conn, anchor) if _disp else None
        if _disp and _wp and not _disp(conn, "wedding", mover or groom, _wp, day_ord) and anchor and anchor != (mover or groom):
            _disp(conn, "wedding", anchor, _wp, day_ord)
    except (ImportError, AttributeError): pass
    except Exception as exc: print(f"[matchmaking] wedding kin visit skipped: {exc}")
    return anchor


def _wedding_scan(conn, day_ord, events, state):
    today = datetime.date.fromordinal(day_ord)
    try:
        from db import wedding_ceremony as _wc
        _wc.auto_settle_due(conn, int(day_ord) * 1440, events=events, state=state)
    except Exception as exc:
        print(f"[matchmaking] live wedding settle skipped: {exc}")
    pairs = set()
    for a, b, wd in _rows(conn,
                          "MATCH (a:Character)-[r:BETROTHED_TO]->(b:Character) "
                          "WHERE r.wed_day <= $d "
                          "AND coalesce(a.is_dead, false) = false "
                          "AND coalesce(b.is_dead, false) = false "
                          "RETURN a.id, b.id, r.wed_day", {"d": today}):
        pairs.add(tuple(sorted((a, b))))
    circle = None
    seat_bound = None
    fixed_rulers = None
    for a, b in sorted(pairs):
        # the groom is the male half; relocation follows doctrine
        ga = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.gender, c.name",
                  {"id": a})
        gb = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.gender",
                  {"id": b})
        groom, bride = (a, b) if ga and ga[0] == "Male" else (b, a)
        # RE-CHECK on the day (Argon F5/3.1): the world moved since the
        # promise - a faith changed, a wife was taken elsewhere, the years
        # between them. The pair's own promise is not "a promise already
        # stands". "Too young" and mourning wait a year; any other refusal
        # breaks the promise (both edges) and the lord hears of it if it
        # touched his house. (A dead party never reaches here: the query
        # above skips the dead and death_engine.kill severs the edges.)
        ok, why = rm.can_marry(conn, groom, bride, own_promise_ok=True)
        if not ok or not ga or not gb or ga[0] == gb[0]:
            if why in ("too young", "the mourning is not done"):
                _reset_wed_day(conn, groom, bride,
                               today + datetime.timedelta(days=365))
                continue
            _break_promise(conn, groom, bride)
            stats = state.setdefault("stats", {})
            stats["promises_broken"] = stats.get("promises_broken", 0) + 1
            if events is not None:
                try:
                    from db import kin
                    if circle is None:
                        prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                                          "RETURN p.id ORDER BY p.id LIMIT 1")
                        circle = kin.close_kin(conn, prow[0]) if prow else set()
                    if groom in circle or bride in circle:
                        # By the Word (a letter from the house), no banner
                        # (2026-10-27).
                        from db import word as _word
                        _word.send_word(
                            conn,
                            facts=[f"The promise of marriage between {_word.tok(groom)} and "
                                   f"{_word.tok(bride)} is broken: "
                                   f"{why or 'the houses cannot agree'}."],
                            subjects=[groom, bride], origin_id="",
                            scope="far", kind="promise_broken")
                except Exception as exc:
                    print(f"[matchmaking] broken-promise tiding skipped: {exc}")
            continue
        matri = rm.promise_matrilineal(conn, groom, bride)
        try:
            from db import wedding_ceremony as _wc
            if _wc.is_live_wedding(conn, groom, bride, day_ord):
                _wc.stage_wedding(conn, groom, bride, day_ord, matrilineal=matri)
                continue
        except Exception as exc:
            print(f"[matchmaking] live wedding stage skipped: {exc}")
        if not rm.wed(conn, groom, bride, today, matrilineal=matri, deed=True):
            _reset_wed_day(conn, groom, bride,
                           today + datetime.timedelta(days=365))
            continue
        if fixed_rulers is None:
            fixed_rulers = _rulers_and_player(conn)
        anchor = finish_wedding_move(conn, groom, bride, today, matri, events, state,
                                     fixed_rulers=fixed_rulers, seat_bound=seat_bound)
        # scarcity P4 (v2.6/v2.10): the dowry changes houses and the host keeps the
        # wedding feast of his tier (db/feasts.py; a couple of commoners costs no one)
        from db import feasts
        feasts.on_wedding(conn, groom, bride, day_ord, matri, events)
        # the visible rite, where a plan-built roof exists to hold it
        try:
            from db import word as _word_w, life_deeds as _ld_w
            _tree_w = _word_w.loc_tree(conn)
            if _tree_w is not None:
                _lid_a = _ld_w.location_of(conn, anchor)
                _ps_a, _, _ty_a = _tree_w
                _fs_a = [f for f in _ps_a.get(_lid_a, ()) if _ty_a.get(f) == "Fortification"] if _lid_a else []
                fort = [min(_fs_a)] if _fs_a else None
            else:
                fort = _one(conn,
                            "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                            "(s:LocationNode)<-[:CONTAINS]-"
                            "(f:LocationNode {type: 'Fortification'}) "
                            "RETURN f.id ORDER BY f.id LIMIT 1", {"id": anchor})
            if fort:
                from db import religion_ceremonies
                religion_ceremonies.schedule_wedding(conn, fort[0],
                                                     groom, bride, today)
        except Exception:
            pass
        # No line (2026-09-23): a wedding he did not attend is nothing the
        # lord sees — the rite itself is staged where a roof can hold it.


def _after_wedding(conn, groom, bride):
    """Two promised children who met as children carry the masked -100
    ATTRACTION_TO edge (Argon F2: first_glance skips an edge that exists).
    Now they are wed adults: an edge of exactly -100 is deleted and the
    spouses roll their first glance afresh, as strangers who wed would."""
    from db import deeds as _deeds_aw
    _att_snap = _deeds_aw._attr_all(conn)
    for x, y in ((groom, bride), (bride, groom)):
        if _att_snap is not None and _att_snap.get((x, y)) != -100:
            continue
        try:
            conn.execute("MATCH (a:Character {id: $a})-[r:ATTRACTION_TO]->"
                         "(b:Character {id: $b}) WHERE r.score = -100 DELETE r",
                         {"a": x, "b": y})
        except Exception as exc:
            print(f"[matchmaking] -100 attraction cleanup skipped: {exc}")
    try:
        from db.household_generator import first_glance
        first_glance(conn, groom, bride)
    except Exception as exc:
        print(f"[matchmaking] first glance skipped: {exc}")


def _rulers_and_player(conn):
    """{cid} of every living title holder and the player."""
    out = {r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
              "WHERE coalesce(c.is_dead, false) = false RETURN DISTINCT c.id")}
    out |= {r[0] for r in _rows(
        conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")}
    return out


def _of_a_ruling_house(conn, cid, fixed):
    """Is this soul of a ruling house: a ruler or the player, or in the
    close kin (self, parents, children, siblings, grandchildren) or the
    grandchildren-of of one?"""
    from db import kin
    near = kin.close_kin(conn, cid) | rm._grandparents_of(conn, cid)
    return bool(near & fixed)


def _arranged_mover(conn, groom, bride, matrilineal, fixed=None):
    """None for a common wedding (doctrine decides, _relocate as ever).
    For an ARRANGED one (either party of a ruling house): (mover, anchor),
    mover None when neither moves. The matrilineal flag picks who goes (the
    groom joins the bride's house when set, else the bride joins the groom's);
    the player never moves and a ruler never moves - the pair swaps - and two
    rulers wed live apart."""
    if fixed is None:
        fixed = _rulers_and_player(conn)
    if not (_of_a_ruling_house(conn, groom, fixed)
            or _of_a_ruling_house(conn, bride, fixed)):
        return None
    mover, anchor = (groom, bride) if matrilineal else (bride, groom)
    if mover in fixed:
        mover, anchor = anchor, mover
    if mover in fixed:
        return (None, anchor)
    return (mover, anchor)


def _leave_old_court(conn, mover, today):
    """He is wedded away: the council seat he held at his old court and any
    resident-envoy post go with the household he leaves."""
    try:
        from db import council_engine
        council_engine.leave_court(conn, mover)
    except Exception as exc:
        print(f"[matchmaking] council seat not vacated: {exc}")
    try:
        from db import diplomacy
        diplomacy.release_envoy_posts(conn, mover, today.toordinal())
    except Exception as exc:
        print(f"[matchmaking] envoy post not released: {exc}")


def _house_rank(conn, cid, fixed):
    """Tier rank (death_engine.TIER_ORDER) of the highest title the soul or
    the ruler of his house holds; 0 for none."""
    from db import death_engine as de
    from db import kin
    best = 0
    for r in sorted(({cid} | (kin.close_kin(conn, cid) & fixed))):
        for (tier,) in _rows(conn, "MATCH (:Character {id: $c})-[:HOLDS_TITLE]->"
                                   "(t:TitleNode) RETURN t.tier", {"c": r}):
            best = max(best, de.TIER_ORDER.get(tier, 0))
    return best


def _regard_of_the_match(conn, mover, anchor, today):
    """Plan 3.1: on an arranged wedding the mover's opinion of the ruler of
    his house who made the match moves by a KEYED -5..+5 - worse when the age
    gap is wide (> 10 years) or the match is beneath his rank, better when it
    is above."""
    try:
        from db import kin
        fixed = _rulers_and_player(conn)
        heads = sorted((kin.close_kin(conn, mover) & fixed) - {mover, anchor})
        if not heads:
            return 0
        ruler = heads[0]
        delta = int(h01(f"wedregard|{mover}|{anchor}") * 7) - 3     # -3..+3
        cm, ca = rm._char(conn, mover), rm._char(conn, anchor)
        if cm and ca and cm.get("dob") and ca.get("dob"):
            if abs(rm._age(cm, today) - rm._age(ca, today)) > 10:
                delta -= 2
        rk_m, rk_a = _house_rank(conn, mover, fixed), _house_rank(conn, anchor, fixed)
        delta += 2 if rk_a > rk_m else (-2 if rk_a < rk_m else 0)
        delta = max(-5, min(5, delta))
        if delta:
            from db import finance_engine as fe
            fe._bump_opinion(conn, mover, ruler, delta)
        return delta
    except Exception as exc:
        print(f"[matchmaking] match regard skipped: {exc}")
        return 0


def _keep_of(conn, fort_id):
    """The Keep structure of a fort (noble_travel._keep_structure's rule, with
    an ORDER BY): the roof a guest is housed under, which a plan-built castle
    has as well."""
    row = _one(conn,
               "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode) "
               "WHERE s.type = 'Structure' AND s.name CONTAINS 'Keep' "
               "RETURN s.id ORDER BY s.id LIMIT 1", {"fid": fort_id})
    if row:
        return row[0]
    row = _one(conn,
               "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(s:LocationNode) "
               "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1",
               {"fid": fort_id})
    return row[0] if row else None


def _seat_with_household(conn, mover, anchor):
    """The mover joins the anchor's hall as an arriving soul is seated at a
    fort (the door noble_travel.on_arrival uses for a guest stay:
    household_generator._fort_around, then the fort's Keep structure - which
    knows a materialised castle), drops the old bed (SLEEPS_AT), takes the
    anchor's home_id, and brings every soul who serves him (serves_cid)."""
    place = None
    home = ""
    try:
        from db.household_generator import _fort_around
        fort = _fort_around(conn, anchor)
    except Exception:
        fort = None
    hrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.home_id",
                {"id": anchor})
    home = (hrow[0] if hrow and hrow[0] else "") or (fort or "")
    if not fort and home and _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.id",
                                  {"id": home}):
        fort = home
    if fort:
        place = _keep_of(conn, fort) or fort
    if not place:
        row = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                         "(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
                   {"id": anchor})
        place = row[0] if row else None
    if not place:
        return
    souls = [mover]
    try:
        # her MINTED wardrobe's garments say `kept: <the room she leaves>`; wedded away from that keep
        # she takes them with her (kept = carried) rather than leaving them in a chest no longer hers
        # (marriage under strain P1: the same re-home the divorce makes, db/marriage_end._pack_wardrobe)
        from db import household_roles as _hr_w, marriage_end
        if fort and _hr_w.fort_of(conn, mover) != fort:
            marriage_end._pack_wardrobe(conn, mover)
    except Exception as exc:
        print(f"[matchmaking] bride's wardrobe not re-homed: {exc}")
    try:
        for scid, sroles in _rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.serves_cid, '') = $id "
                  "AND coalesce(c.is_dead, false) = false "
                  "RETURN c.id, c.roles ORDER BY c.id", {"id": mover}):
            if not (set(sroles or []) & {"Lady-in-waiting", "Companion", "Squire"}):
                souls.append(scid)
    except Exception:
        pass            # a pre-serves_cid world: the mover goes alone
    for cid in souls:
        conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->"
                     "(:LocationNode) DELETE r", {"id": cid})
        conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "l": place})
        conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->"
                     "(:LocationNode) DELETE r", {"id": cid})
        if home:
            try:
                conn.execute("MATCH (c:Character {id: $id}) SET c.home_id = $h",
                             {"id": cid, "h": home})
            except Exception:
                pass    # home_id migration not applied yet


def _concubine_pass(conn, day_ord, events, state):
    month_key = day_ord // 30
    taken = 0
    groups = _census(conn, day_ord)
    for (settlement, rid) in sorted(groups):
        ccap = catalog.doctrine(rid, "concubine_cap", 0)
        if ccap <= 0:
            continue
        g = groups[(settlement, rid)]
        # Sorted: the keyed pick below indexes into this list, and the census
        # rows come back in no fixed order — unsorted, the same die chose a
        # different woman on every run (found by span_probe b.2, 2026-10-14).
        candidates = sorted((w for w in g["w"] if not w["noble"]),
                            key=lambda p: p["cid"])
        for man in sorted(g["m"], key=lambda p: p["cid"]):
            if not man["noble"] or not candidates:
                continue
            if len(rm.concubines_of(conn, man["cid"])) >= ccap:
                continue
            if h01(f"concubine|{man['cid']}|{month_key}") >= rm.CONCUBINE_MATCH_P:
                continue
            # The AI keeps an age preference (user, 2026-10-19: can_marry's
            # gap cap is gone; the village pass must not pair far-apart ages).
            from db import marriage_end
            near = [w for w in candidates
                    if abs(w["age"] - man["age"]) <= rm.AGE_GAP_MAX
                    # a woman he put aside is never taken back by the village pass (marriage_end.put_aside)
                    and not marriage_end.was_put_aside_by(conn, w["cid"], man["cid"])]
            if not near:
                continue
            woman = near[int(h01(f"concpick|{man['cid']}|{month_key}")
                             * len(near)) % len(near)]
            ok, _why = rm.can_marry(
                conn, man["cid"], woman["cid"], as_concubine=True,
                preloaded={man["cid"]: man, woman["cid"]: woman})
            if not ok:
                continue
            rm.take_concubine(conn, man["cid"], woman["cid"],
                              datetime.date.fromordinal(day_ord))
            _relocate(conn, woman["cid"], man["cid"])
            candidates.remove(woman)
            taken += 1
    if taken:
        stats = state.setdefault("stats", {})
        stats["concubines"] = stats.get("concubines", 0) + taken


def _relocate(conn, mover_cid, anchor_cid):
    """The mover joins the anchor's roof; their old bed claim dissolves,
    while birth-home kin edges remain intact. Refuses to relocate into a
    Visiting anchor's temporary inn/church, and clears stale WORKS_AT on
    cross-settlement commoner moves."""
    arow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": anchor_cid})
    if arow and "Visiting" in (arow[0] or ()):
        return
    home = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                      "(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
                {"id": anchor_cid})
    if not home:
        return
    old_place = _place_of(conn, mover_cid)
    new_place = _place_of(conn, anchor_cid)
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->"
                 "(:LocationNode) DELETE r", {"id": mover_cid})
    conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)",
                 {"id": mover_cid, "l": home[0]})
    conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->"
                 "(:LocationNode) DELETE r", {"id": mover_cid})
    try:
        conn.execute("MATCH (c:Character {id: $id}) SET c.home_id = $l",
                     {"id": mover_cid, "l": str(home[0])})
    except Exception:
        pass
    if old_place and new_place and old_place != new_place:
        try:
            from db import workplace as _wp
            _wp.clear_workplace(conn, mover_cid)
        except Exception:
            pass
