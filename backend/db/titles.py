"""
titles.py - the ONE door for a title changing hands, plus governors, de jure
claims, the Empire and independence (military options, plans/military-options.md
sections 2, 10, 12, 16, 17).

Conventions
-----------
* Nothing here records a deed or opens/commits a transaction. Callers run
  inside peace and death transactions where deeds.record is forbidden
  (Finances II law); `transfer` and `proclaim_empire` RETURN a deed
  descriptor for the caller to dispatch post-commit through after_commit.
* Kuzu law 10: every node CREATE writes every STRING column. Law: LIMIT 1
  always carries ORDER BY. No correlated EXISTS; deletes are directed.
* Fixed English lines (tidings, refusals) are narration/UI, not a soul's
  voice; the lord's letters are the orchestrator's, model-written.
"""
import datetime
import zlib

DE_JURE_CLAIM_DAYS = 3650
GOVERNOR_BASE_MULT = 0.7              # a second county with no governor
PETITION_OPINION = 60                 # the liege's regard needed for a charter
# One year's ducal render ~ the Duke treasury band's floor / 10 (pence).
# finance_model.DUCAL_CHARTER_GIFT_D = 1440 d (6 pounds), fixed since scarcity v2.4.

# TIER_ORDER-style tables already know 'Emperor' (no new branch is needed):
#   death_engine.TIER_ORDER (death_engine.py:45), finance_model.SEED_REALM /
#   HOUSEHOLD_TIER (finance_model.py:33, :93), castle_tier.TIER_BY_TITLE
#   (castle_tier.py:14), finance_engine._TIER_ORDER (:323),
#   finance_sweep._TIER_ORDER (:27), finance_works._TIER_ORDER (:43).
_TIER_RANK = {"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}


# ---------------------------------------------------------------- plumbing

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def charter_gift():
    """One year's ducal render: the fixed finance_model.DUCAL_CHARTER_GIFT_D (1440d). It was
    SEED_REALM['Duke'][0] // 10, which the cheaper starting chests would have cut (scarcity v2.4, F12)."""
    from db import finance_model as fm
    return int(fm.DUCAL_CHARTER_GIFT_D)


def _opinion(conn, frm, to):
    """The OPINION_OF read (same query as finance_audit._opinion, which is
    the codebase's plain opinion read; war_engine's ctx.opinion reads the same
    edge from a snapshot)."""
    row = _one(conn, "MATCH (a:Character {id: $a})-[o:OPINION_OF]->"
                     "(b:Character {id: $b}) RETURN o.score",
               {"a": frm, "b": to})
    return int(row[0] or 0) if row else 0


def _today(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0] if row and row[0] else datetime.date(1066, 1, 1)


def primary_seat(conn, pid):
    """player_api.primary_seat (re-exported; imported lazily so this module
    stays light): (title_id, county_loc_id) of the player's primary county."""
    import player_api
    return player_api.primary_seat(conn, pid)


def _held(conn, cid):
    """[(tid, tier, name)] titles cid holds, sorted by (tier rank, id)."""
    rows = _rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                       "(t:TitleNode) RETURN t.id, t.tier, t.name", {"c": cid})
    rows.sort(key=lambda r: (_TIER_RANK.get(r[1], 9), r[0]))
    return rows


def _holder(conn, tid):
    row = _one(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                     "RETURN c.id ORDER BY c.id", {"t": tid})
    return row[0] if row else None


def duchy_liege(conn, duchy_tid):
    """The living holder of the duchy's liege title (DE_FACTO else DE_JURE),
    or None. petition_charter and the charter's gift recipient share it."""
    from db import lieges
    return lieges.holder_of(conn, lieges.title_liege(conn, duchy_tid,
                                                     de_jure_fallback=True))


def county_fort(conn, tid):
    """The seat fort of a county title: CAPITAL_LOCATION -> county ->
    CONTAINS -> Fortification (war_engine's levy seat read / generate_rulers
    ._seat_for, with the ORDER BY the law wants). Falls back to the county's
    first settlement, then the county itself, as _seat_for does."""
    cap = _one(conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                     "(l:LocationNode) RETURN l.id ORDER BY l.id", {"t": tid})
    if not cap:
        return None
    return _fort_of_county(conn, cap[0])


def _fort_of_county(conn, county_id):
    if not county_id:
        return None
    fort = _one(conn, "MATCH (c:LocationNode {id: $id})-[:CONTAINS]->"
                      "(f:LocationNode) WHERE f.type = 'Fortification' "
                      "RETURN f.id ORDER BY f.id LIMIT 1", {"id": county_id})
    if fort:
        return fort[0]
    s = _one(conn, "MATCH (c:LocationNode {id: $id})-[:CONTAINS]->"
                   "(s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
                   "RETURN s.id ORDER BY s.id LIMIT 1", {"id": county_id})
    return s[0] if s else county_id


# ---------------------------------------------------------------- the door

def transfer(conn, tid, to_cid, cause, day_ord):
    """A title changes hands. Mirrors death_engine.resolve_succession
    (death_engine.py:430-456): delete the HOLDS_TITLE into `tid` from whoever
    holds it, create it for `to_cid`, and drop the new holder's HEIR_TO for it.

    RECORDS NOTHING (the caller is inside a peace/death transaction); returns
    the deed descriptor to dispatch post-commit. Does not touch a governor's
    GOVERNS edge: the caller decides (a conquest should call recall-style
    cleanup; an inheritance keeps the office)."""
    book_moves = []
    holder = _holder(conn, tid)
    if holder and holder != to_cid:
        old_held = _rows(
            conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                  "RETURN t.id, t.name, t.tier, coalesce(t.gold, 0), 'Player' IN c.roles ORDER BY t.id",
            {"c": holder})
        if len(old_held) > 1:
            from db import finance_engine as _fe_t
            rem = [r[:4] for r in old_held if r[0] != tid]
            ranked_rem = _fe_t._rank_rows_for(conn, holder, rem, bool(old_held[0][4]))
            keep_top = str(ranked_rem[0][0])
            move_subs = {str(r[0]): int(r[3] or 0) for r in old_held if r[0] != keep_top and int(r[3] or 0) > 0}
            move_amt = sum(move_subs.values())
            if move_amt > 0:
                conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = coalesce(t.gold, 0) + $d",
                             {"t": keep_top, "d": move_amt})
                conn.execute("UNWIND $ids AS x MATCH (t:TitleNode {id: x}) SET t.gold = 0",
                             {"ids": sorted(move_subs)})
                book_moves.append((keep_top, move_subs))
    conn.execute(
        "MATCH (c:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $tid}) DELETE r",
        {"tid": tid})
    conn.execute(
        "MATCH (c:Character {id: $id}), (t:TitleNode {id: $tid}) "
        "CREATE (c)-[:HOLDS_TITLE]->(t)", {"id": to_cid, "tid": tid})
    try:
        from db import finance_engine as _fe_to
        _cm = _fe_to.consolidate_for_ruler(conn, to_cid, sync_books=False)
        if _cm.get("from"):
            book_moves.append((_cm["top_id"], _cm["from"]))
    except Exception as exc:
        print(f"[titles] receiver treasury consolidation skipped: {exc}")
    from db import temperament as _temperament
    _temperament.seat(conn, to_cid)       # a placeholder seated bare is dealt a sheet
    # A man raised to a seat with no house of his own founds one "of" it
    # (heraldry plan P1a): the titled always have a house, and arms with it.
    from db import houses as _houses
    trow = conn.execute("MATCH (t:TitleNode {id: $tid}) RETURN t.name",
                        {"tid": tid})
    _houses.found_for_title(conn, to_cid,
                            trow.get_next()[0] if trow.has_next() else "")
    conn.execute(
        "MATCH (c:Character {id: $id})-[r:HEIR_TO]->(t:TitleNode {id: $tid}) "
        "DELETE r", {"id": to_cid, "tid": tid})
    desc = {"kind": "title_transfer", "tid": tid, "from_cid": holder,
            "to_cid": to_cid, "cause": cause, "day_ord": day_ord}
    if book_moves:
        desc["book_moves"] = book_moves
    return desc


def on_transferred(conn, desc, fin_state=None):
    """POST-COMMIT, beside life_deeds.title_transfer: a living lord left
    holding NO title (deposed by a peace, a charter, a ransom cession) keeps
    no council - his officers are released to stand at court as appointable
    souls (council_engine.on_lord_gone with no heir: the new holder keeps his
    own). A lord who keeps any title keeps his council, and so does the
    player (always lord of his household). A dead loser is the
    death path's to hand over (death_engine._hand_over_household). `fin_state`: a caller that holds the
    finance state in memory and saves it after (risings.month_step) passes it so a faith policy's unrest
    shock lands in THAT dict, not in a column the caller then overwrites."""
    try:
        from db import council_engine as _ce_t
        _ce_t.on_new_ruler(conn, (desc or {}).get("to_cid"))
    except Exception as exc:
        print(f"[titles] the new holder's old council seat kept: {exc}")
    try:
        # a ruler newly seated meets the men around his new realm (absent edges only)
        to_cid = (desc or {}).get("to_cid")
        if to_cid:
            from db import ruler_circle
            ruler_circle.meet(conn, cids=[to_cid])
    except Exception as exc:
        print(f"[titles] ruler meetings of the new holder skipped: {exc}")
    try:
        # CONVERSION V1: a county whose official faith is not the new holder's is a question of
        # policy (an NPC by rule, the player through the docket); non-Count titles do nothing
        from db import faith_policy
        faith_policy.on_new_holder(conn, (desc or {}).get("tid"), (desc or {}).get("to_cid"),
                                   (desc or {}).get("day_ord") or 0, fin_state=fin_state)
    except Exception as exc:
        print(f"[titles] faith policy of the new holder skipped: {exc}")
    try:
        from db import finance_engine as _fe_ot, knights as _kn_t, statecraft_books as _sb_t, treasury_chest as _tc_t
        if (desc or {}).get("book_moves"):
            _fe_ot._sync_consolidated_books(conn, desc.get("book_moves"))
        _pid_t = _kn_t.player_id(conn)
        if _pid_t and _pid_t == (desc or {}).get("from_cid") and _pid_t != (desc or {}).get("to_cid"):
            _ltid = str((desc or {}).get("tid") or "")
            if _ltid:
                _sbst = _sb_t.load_state(conn)
                if _ltid in (_sbst.get("book_bal") or {}):
                    _sbst["book_bal"].pop(_ltid, None)
                    _sb_t.save_state(conn, _sbst)
        if _pid_t and _pid_t in ((desc or {}).get("from_cid"), (desc or {}).get("to_cid")):
            _tc_t.reconcile_all(conn)
    except Exception as exc:
        print(f"[titles] treasury chest reconcile skipped: {exc}")
    try:
        loser = (desc or {}).get("from_cid")
        if not loser or loser == desc.get("to_cid"):
            return
        row = _one(conn, "MATCH (c:Character {id: $c}) "
                         "WHERE coalesce(c.is_dead, false) = false "
                         "AND NOT 'Player' IN c.roles RETURN c.id",
                   {"c": loser})
        if not row or _held(conn, loser):
            return
        from db import council_engine
        council_engine.on_lord_gone(conn, loser, None)
    except Exception as exc:
        print(f"[titles] council of the deposed skipped: {exc}")


# ---------------------------------------------------------------- governors

def governor_of(conn, tid):
    row = _one(conn, "MATCH (c:Character)-[:GOVERNS]->(t:TitleNode {id: $t}) "
                     "RETURN c.id ORDER BY c.id", {"t": tid})
    return row[0] if row else None


def governed_by(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c})-[:GOVERNS]->(t:TitleNode) "
                     "RETURN t.id ORDER BY t.id", {"c": cid})
    return row[0] if row else None


def move_residence(conn, cid, fort_id):
    """Move `cid` (and whoever is bound to his service) to `fort_id`.

    CALL THIS POST-COMMIT (it is plain sequential statements, like
    generate_rulers._move_household which it uses: repoints LOCATED_IN, sets
    home_id, moves bound servants) and drops the old SLEEPS_AT as
    matchmaking._relocate does (:240) - the bed is re-allocated by the
    schedule model. A live world must ALSO sync the in-memory location dict
    with move_engine.place_npc(cid, fort_id) - main-side, not imported here."""
    if not fort_id:
        return False
    from db.generate_rulers import _move_household
    moved = _move_household(conn, cid, fort_id, True)
    try:
        conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->"
                     "(:LocationNode) DELETE r", {"id": cid})
    except Exception:
        pass    # SLEEPS_AT is a lazy table
    return moved


def appoint_governor(conn, pid, tid, cid, day_ord, commit_safe=False):
    """Name `cid` governor of the lord's county `tid`. -> {ok, reason, line}.

    Gates: pid holds tid; tid is a Count title and not his primary seat; cid
    is alive, adult (db.ages.ADULT_AGE), not the player, holds no title, is not
    already governing, and is not a NON-KIN holding a live CLAIM_ON tid (kin =
    generate_rulers._player_kin_ids, the codebase's kin closure, the one
    council_engine._appointable_kin uses). Writes GOVERNS {since_day}. The
    residence move runs only when the caller passes commit_safe=True."""
    from db import ages

    def no(reason, line):
        return {"ok": False, "reason": reason, "line": line}

    if not _one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                      "(t:TitleNode {id: $t}) RETURN t.id", {"c": pid, "t": tid}):
        return no("not_held", "That county is not yours to govern through another.")
    trow = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier, t.name", {"t": tid})
    if not trow or trow[0] != "Count":
        return no("not_county", "Only a county is governed.")
    if primary_seat(conn, pid)[0] == tid:
        return no("primary_seat", "You hold your own seat yourself.")
    crow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name, c.dob, c.roles, "
                      "coalesce(c.is_dead, false)", {"c": cid})
    if not crow or crow[3]:
        return no("not_alive", "There is no such living soul.")
    name, dob, roles = crow[0], crow[1], list(crow[2] or [])
    if cid == pid or "Player" in roles:
        return no("is_player", "You cannot name yourself.")
    if dob is None:
        return no("age_unknown", f"{name}'s years are not known.")
    today = _today(conn)
    age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
    if age < ages.ADULT_AGE:
        return no("not_adult", f"{name} is too young to govern.")
    if _one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                  "RETURN t.id ORDER BY t.id", {"c": cid}):
        return no("holds_title", f"{name} holds a title of their own.")
    if governed_by(conn, cid):
        return no("already_governing", f"{name} already governs a county.")
    if governor_of(conn, tid):
        return no("has_governor", "That county already has a governor.")
    claims = [r for r in _rows(
        conn, "MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) "
              "RETURN cl.expires_day", {"c": cid, "t": tid})
              if r[0] is None or int(r[0]) >= day_ord]
    if claims:
        from db.generate_rulers import _player_kin_ids
        if cid not in _player_kin_ids(conn, pid):
            return no("claimant", f"{name} has a claim on that county and is not of your blood.")
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:GOVERNS {since_day: $d}]->(t)",
                 {"c": cid, "t": tid, "d": int(day_ord)})
    if commit_safe:
        move_residence(conn, cid, county_fort(conn, tid))
    return {"ok": True, "reason": "", "line": f"{name} is named governor of {trow[1]}."}


def recall_governor(conn, pid, tid):
    """Recall the governor of `tid`: delete GOVERNS (directed) and move him
    back to the lord's primary seat fort (post-commit, like move_residence)."""
    gov = governor_of(conn, tid)
    if not gov:
        return {"ok": False, "reason": "no_governor", "line": "That county has no governor."}
    conn.execute("MATCH (c:Character {id: $c})-[r:GOVERNS]->(t:TitleNode {id: $t}) "
                 "DELETE r", {"c": gov, "t": tid})
    _tid, county = primary_seat(conn, pid)
    move_residence(conn, gov, _fort_of_county(conn, county))
    return {"ok": True, "reason": "", "line": "The governor is recalled.", "cid": gov}


def governor_mult(conn, pid, tid):
    """Render multiplier for county `tid`: 1.0 for the primary seat; 0.7 when
    the lord holds more than one county and this one has no governor; else
    clamp(0.8 + opinion/250, 0.6, 1.0) of the governor's OPINION_OF the lord."""
    if primary_seat(conn, pid)[0] == tid:
        return 1.0
    gov = governor_of(conn, tid)
    if not gov:
        counties = [h for h in _held(conn, pid) if h[1] == "Count"]
        return GOVERNOR_BASE_MULT if len(counties) > 1 else 1.0
    return max(0.6, min(1.0, 0.8 + _opinion(conn, gov, pid) / 250.0))


def governor_garrison_add(conn, tid):
    """martial/40 of the governor (Character.martial; -1 = unset -> 0)."""
    gov = governor_of(conn, tid)
    if not gov:
        return 0.0
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.martial, -1)",
               {"c": gov})
    m = int(row[0]) if row and row[0] is not None else -1
    return max(0, m) / 40.0


# ------------------------------------------------------------ de jure claims

def de_jure_progress(conn, cid, realm_tid):
    """(held, total): for a Duke title, its de jure counties and how many `cid`
    holds; for a King title, its de jure duchies and how many he holds."""
    row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": realm_tid})
    child = {"Duke": "Count", "King": "Duke"}.get(row[0] if row else "")
    if not child:
        return (0, 0)
    kids = [r[0] for r in _rows(
        conn, "MATCH (k:TitleNode)-[:DE_JURE_VASSAL_OF]->(t:TitleNode {id: $t}) "
              "WHERE k.tier = $tier RETURN k.id", {"t": realm_tid, "tier": child})]
    mine = {r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(k:TitleNode) "
              "RETURN k.id", {"c": cid})}
    return (sum(1 for k in kids if k in mine), len(kids))


def check_de_jure_claims(conn, cid, day_ord):
    """Monthly: for each duchy/kingdom above a title `cid` holds where he holds
    at least half of its de jure parts (held*2 >= total > 0), does not hold it
    and has no live de_jure claim, mint CLAIM_ON {kind:'de_jure'} (the shape at
    war_engine.py:3212-3222). Idempotent. -> [tiding strings]."""
    held = _held(conn, cid)
    mine = {h[0] for h in held}
    realms = {}
    for tid, tier, _n in held:
        if tier not in ("Count", "Duke"):
            continue
        for r in _rows(conn, "MATCH (a:TitleNode {id: $t})-[:DE_JURE_VASSAL_OF]->"
                             "(b:TitleNode) RETURN b.id, b.tier, b.name", {"t": tid}):
            if r[1] in ("Duke", "King"):
                realms[r[0]] = r
    tidings = []
    for rid in sorted(realms):
        if rid in mine:
            continue
        got, total = de_jure_progress(conn, cid, rid)
        if total <= 0 or got * 2 < total:
            continue
        live = [r for r in _rows(
            conn, "MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) "
                  "WHERE cl.kind = 'de_jure' RETURN cl.expires_day",
            {"c": cid, "t": rid}) if r[0] is None or int(r[0]) >= day_ord]
        if live:
            continue
        conn.execute(
            "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
            "CREATE (c)-[:CLAIM_ON {kind: 'de_jure', since_day: $d, "
            "expires_day: $e}]->(t)",
            {"c": cid, "t": rid, "d": int(day_ord),
             "e": int(day_ord) + DE_JURE_CLAIM_DAYS})
        tidings.append(f"You hold {got} of {total} lands that are by right of "
                       f"{realms[rid][2]}; you may press a claim upon it.")
    return tidings


# ------------------------------------------------------------------- Empire

def proclaim_empire(conn, cid, day_ord):
    """A lord of two or more kingdoms proclaims an Empire (the one place a
    title is minted). -> {ok, reason, title_id, deed}."""
    kings = [h for h in _held(conn, cid) if h[1] == "King"]
    if len(kings) < 2:
        return {"ok": False, "reason": "need_two_kingdoms", "title_id": None,
                "deed": None}
    eid = "title_empire_" + format(zlib.crc32(cid.encode("utf-8")) & 0xFFFFFFFF, "08x")
    if _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.id", {"t": eid}):
        return {"ok": False, "reason": "already_proclaimed", "title_id": eid,
                "deed": None}
    seat_tid, seat_loc = primary_seat(conn, cid)
    seat_name = ""
    if seat_loc:
        row = _one(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name", {"l": seat_loc})
        seat_name = row[0] if row and row[0] else ""
    for pre in ("Kingdom of ", "Duchy of ", "County of "):
        while seat_name.startswith(pre):
            seat_name = seat_name[len(pre):]
    law_row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.succession_law",
                   {"t": kings[0][0]})
    law = (law_row[0] if law_row and law_row[0] else "") or ""
    name = f"the Empire of {seat_name}".strip() if seat_name else "the Empire"
    conn.execute(
        "CREATE (t:TitleNode {id: $id, name: $name, tier: 'Emperor', gold: 0, "
        "military_strength: 0, succession_law: $law, polygon: ''})",
        {"id": eid, "name": name, "law": law})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": cid, "t": eid})
    try:
        from db import finance_engine as _fe_emp
        _fe_emp.consolidate_for_ruler(conn, cid, sync_books=False)
    except Exception as exc:
        print(f"[titles] empire treasury consolidation skipped: {exc}")
    for kid, _tier, _n in kings:
        conn.execute("MATCH (k:TitleNode {id: $k})-[r:DE_JURE_VASSAL_OF]->(x:TitleNode) "
                     "DELETE r", {"k": kid})
        conn.execute("MATCH (k:TitleNode {id: $k})-[r:DE_FACTO_VASSAL_OF]->(x:TitleNode) "
                     "DELETE r", {"k": kid})
        conn.execute("MATCH (k:TitleNode {id: $k}), (e:TitleNode {id: $e}) "
                     "CREATE (k)-[:DE_JURE_VASSAL_OF]->(e)", {"k": kid, "e": eid})
        conn.execute("MATCH (k:TitleNode {id: $k}), (e:TitleNode {id: $e}) "
                     "CREATE (k)-[:DE_FACTO_VASSAL_OF]->(e)", {"k": kid, "e": eid})
    if seat_loc:
        conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) "
                     "CREATE (t)-[:CAPITAL_LOCATION]->(l)", {"t": eid, "l": seat_loc})
    deed = {"kind": "empire_proclaimed", "title_id": eid, "cid": cid, "name": name,
            "kingdoms": [k[0] for k in kings], "day_ord": day_ord}
    return {"ok": True, "reason": "", "title_id": eid, "deed": deed}


# ------------------------------------------------------------- independence

def is_independent(conn, tid):
    row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.independent_since, 0)",
               {"t": tid})
    return bool(row and int(row[0] or 0) > 0)


def set_independent(conn, tid, day_ord):
    """A won independence: delete the DE_FACTO liege edge (directed) and STAMP
    independent_since so a reboot's _mirror_vassalage does not re-create it.
    DE_JURE stays (the king keeps his de jure claim). day_ord must be > 0."""
    conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(l:TitleNode) "
                 "DELETE r", {"t": tid})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.independent_since = $d",
                 {"t": tid, "d": max(1, int(day_ord))})


def clear_independent(conn, tid):
    """Clear the stamp (a de jure war re-points the liege edge)."""
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.independent_since = 0", {"t": tid})


# ----------------------------------------------------------------- charters

def petition_charter(conn, pid, duchy_tid, day_ord):
    """Mechanics of a petition for a duchy. -> {ok, reason, gift, deed}.

    The liege (holder of the duchy's liege title, DE_FACTO else DE_JURE) says
    yes if his OPINION_OF the lord >= 60, the lord's de_jure_progress on the
    duchy is >= half, and the lord can pay the gift: one year's ducal render,
    charter_gift() = fm.DUCAL_CHARTER_GIFT_D (1440) pence, from his purse plus
    his primary-seat title's treasury. On yes it calls transfer and returns
    the deed; it PAYS NOTHING - the caller pays `gift` through purse
    post-commit (the letter is the orchestrator's)."""
    gift = charter_gift()

    def no(reason):
        return {"ok": False, "reason": reason, "gift": gift, "deed": None}

    row = _one(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.tier", {"t": duchy_tid})
    if not row or row[0] != "Duke":
        return no("not_duchy")
    if _holder(conn, duchy_tid) == pid:
        return no("already_held")
    liege = duchy_liege(conn, duchy_tid)
    if not liege:
        return no("no_liege")
    if _opinion(conn, liege, pid) < PETITION_OPINION:
        return no("liege_unmoved")
    got, total = de_jure_progress(conn, pid, duchy_tid)
    if total <= 0 or got * 2 < total:
        return no("not_enough_land")
    from db import purse
    seat_tid = primary_seat(conn, pid)[0]
    funds = purse.balance(conn, (purse.CHAR, pid))
    if seat_tid:
        funds += purse.balance(conn, (purse.TITLE, seat_tid))
    if funds < gift:
        return no("cannot_pay")
    deed = transfer(conn, duchy_tid, pid, "charter", day_ord)
    # POST-COMMIT (no transaction is open at the live caller): the record.
    try:
        from db import life_deeds
        life_deeds.title_transfer(conn, deed)
    except Exception as exc:
        print(f"[titles] charter deed skipped: {exc}")
    on_transferred(conn, deed)
    return {"ok": True, "reason": "", "gift": gift, "deed": deed}
