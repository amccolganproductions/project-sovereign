"""
regency.py — The Regent: Who Rules When the Lord is a Minor or a Captive (Epic A, Phase A4a).

A child heir (`ages.is_minor(age)`) or a captive ruler (`dungeon.edge_of(conn, ruler_cid)`)
is played under a regent. `regent_of(conn, ruler_cid)` resolves the regent LIVE on each call
so a dead, captive, away, or barred regent is replaced immediately.

Eligible regent pool at the ruler's seat:
  - Living (`coalesce(c.is_dead, false) = false`)
  - Adult (`c.dob` known and `not ages.is_minor(age)`)
  - Free (`not dungeon.edge_of(conn, cid)` and not gaoled/outlawed/banished)
  - At the seat (`LOCATED_IN` a node of `roster.fort_tree_ids(conn, seat)` and not in
    `council_session._away_cids(conn, seat)`)
  - Not barred (`council_session._barred_cids(conn, cids)`)
  - Never the ruler himself (`cid != ruler_cid`)

Priority order:
  1. The ruler's mother (`kin.parents_of(conn, ruler_cid)` with `gender == 'Female'`)
  2. The eldest adult close kin (`kin.close_kin(conn, ruler_cid, include_self=False)` and
     spouses / `council_session._kin_of_ruler(conn, ruler_cid)`)
  3. The council's chair order (`council_session.CHAIR_ORDER` / `council_session.chair_of`)

Store (written by `on_succession` and synced when read):
  `GameState.finance_state['regency'][ruler_cid] = {"ruler_cid", "regent_cid", "reason", "seat"}`
  read and written through `finance_engine._load_state` / `finance_engine._save_state`.
"""
from datetime import date as _date_cls
import json

from db import ages
from db import dungeon
from db import kin
from db import roster


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _today(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    if row and row[0] is not None:
        return row[0]
    return _date_cls(1066, 1, 1)


def _age_on(dob, today):
    if not (dob and today):
        return None
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def _seat_of_ruler(conn, ruler_cid):
    """Resolve the home seat fortification of `ruler_cid`."""
    if not conn or not ruler_cid:
        return None
    try:
        from db import council_engine
        seat = council_engine._ruler_seat(conn, ruler_cid)
        if seat:
            return seat
    except Exception:
        pass
    try:
        st = dungeon.load_state(conn)
        rec = (st.get("p") or {}).get(ruler_cid)
        if isinstance(rec, dict) and rec.get("home"):
            return str(rec["home"])
    except Exception:
        pass
    try:
        from db import word
        seat = word.seat_of(conn, ruler_cid)
        if seat:
            return seat
    except Exception:
        pass
    try:
        from db import finance_engine as fe
        reg_map = fe._load_state(conn).get("regency") or {}
        if isinstance(reg_map.get(ruler_cid), dict) and reg_map[ruler_cid].get("seat"):
            return str(reg_map[ruler_cid]["seat"])
    except Exception:
        pass
    return None


def _spouses_of(conn, ruler_cid):
    out = set()
    if not ruler_cid:
        return out
    try:
        for (cid,) in _rows(
            conn,
            "MATCH (a:Character {id: $id})-[:MARRIED_TO]-(b:Character) "
            "WHERE coalesce(b.is_dead, false) = false RETURN DISTINCT b.id",
            {"id": ruler_cid},
        ):
            if cid and cid != ruler_cid:
                out.add(cid)
    except Exception:
        pass
    return out


def _eligible_at_seat(conn, ruler_cid, seat, today):
    """Return {cid: {"cid", "name", "roles", "gender", "dob", "age", "council_of"}}
    for all living, adult, free, non-barred characters at `seat` (excluding `ruler_cid`)."""
    from db import council_session as cs

    loc_ids = []
    if seat:
        try:
            loc_ids = sorted(roster.fort_tree_ids(conn, seat))
        except Exception:
            loc_ids = [seat]

    at_seat_ids = set()
    if loc_ids:
        for (cid,) in _rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE l.id IN $ids AND coalesce(c.is_dead, false) = false "
            "RETURN DISTINCT c.id",
            {"ids": loc_ids},
        ):
            if cid:
                at_seat_ids.add(cid)

    if not at_seat_ids:
        # Fallback for synthetic fixtures where characters have home_id / council_of
        # without LOCATED_IN edges, excluding anyone located at a different place.
        elsewhere = set()
        if loc_ids:
            for (cid,) in _rows(
                conn,
                "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                "WHERE NOT (l.id IN $ids) RETURN DISTINCT c.id",
                {"ids": loc_ids},
            ):
                if cid:
                    elsewhere.add(cid)
        for (cid,) in _rows(
            conn,
            "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
            "AND (coalesce(c.council_of, '') = $r "
            "     OR ($s <> '' AND coalesce(c.home_id, '') = $s)) "
            "RETURN DISTINCT c.id",
            {"r": ruler_cid, "s": seat or ""},
        ):
            if cid and cid not in elsewhere:
                at_seat_ids.add(cid)

    at_seat_ids.discard(ruler_cid)
    if not at_seat_ids:
        return {}

    away = cs._away_cids(conn, seat) if seat else set()
    barred = cs._barred_cids(conn, sorted(at_seat_ids))

    rows = _rows(
        conn,
        "MATCH (c:Character) WHERE c.id IN $ids "
        "AND coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.name, c.roles, c.gender, c.dob, coalesce(c.council_of, '') "
        "ORDER BY c.id",
        {"ids": sorted(at_seat_ids)},
    )
    eligible = {}
    for cid, name, roles, gender, dob, council_of in rows:
        if not cid or cid == ruler_cid:
            continue
        if cid in away or cid in barred:
            continue
        role_list = [str(r) for r in (roles or [])]
        if any(r.strip().lower() in ("exile", "exiled", "banished") for r in role_list):
            continue
        if not dob:
            continue
        age = _age_on(dob, today)
        if age is None or ages.is_minor(age):
            continue
        if dungeon.edge_of(conn, cid):
            continue
        eligible[cid] = {
            "cid": cid,
            "name": name or "",
            "roles": role_list,
            "gender": gender or "",
            "dob": dob,
            "age": age,
            "council_of": council_of or "",
        }
    return eligible


def _pick_regent(conn, ruler_cid, seat, eligible):
    """Choose the regent from `eligible` in strict priority order:
    1. Ruler's mother
    2. Eldest adult close kin
    3. Council chair order (council_session.CHAIR_ORDER / chair_of)"""
    if not eligible:
        return None
    from db import council_session as cs

    # 1. The ruler's mother
    parents = kin.parents_of(conn, ruler_cid)
    mothers = [
        eligible[cid]
        for cid in sorted(parents)
        if cid in eligible and eligible[cid]["gender"] == "Female"
    ]
    if mothers:
        mothers.sort(key=lambda m: (-m["age"], m["dob"], m["cid"]))
        return mothers[0]["cid"]

    # 2. The eldest adult close kin
    close_ids = set(kin.close_kin(conn, ruler_cid, include_self=False))
    close_ids |= _spouses_of(conn, ruler_cid)
    try:
        close_ids |= set(cs._kin_of_ruler(conn, ruler_cid).keys())
    except Exception:
        pass
    close_cands = [eligible[cid] for cid in close_ids if cid in eligible]
    if close_cands:
        close_cands.sort(key=lambda m: (-m["age"], m["dob"], m["cid"]))
        return close_cands[0]["cid"]

    # 3. Council's chair order (CHAIR_ORDER / chair_of)
    # First check sworn council officers in CHAIR_ORDER, then any eligible holder of
    # CHAIR_ORDER at the seat, then council_session's seated chair_of order.
    for sworn_only in (True, False):
        by_role = {}
        for cid, m in sorted(eligible.items()):
            if sworn_only and m["council_of"] != ruler_cid:
                continue
            for r in m["roles"]:
                by_role.setdefault(str(r), m)
        for role in cs.CHAIR_ORDER:
            if role in by_role:
                return by_role[role]["cid"]

    if seat:
        try:
            seated, _exc = cs._attendees_base(conn, seat, ruler_cid)
            seated_elig = [m for m in seated if m.get("cid") in eligible]
            ch = cs._order_chair_of(seated_elig)
            if ch and ch.get("cid") in eligible:
                return ch["cid"]
        except Exception:
            pass

    # Fallback among remaining eligible souls at the seat by council precedence / age / cid
    remaining = sorted(
        eligible.values(),
        key=lambda m: (
            0 if m["council_of"] == ruler_cid else 1,
            cs.precedence(m["roles"], ""),
            -m["age"],
            m["dob"],
            m["cid"],
        ),
    )
    return remaining[0]["cid"] if remaining else None


def regent_of(conn, ruler_cid) -> dict | None:
    """Return `{"regent_cid": ..., "reason": "minor"|"captive"}` when `ruler_cid`
    is under regency, else `None`. Chosen LIVE on each call."""
    if not conn or not ruler_cid:
        return None
    row = _one(
        conn,
        "MATCH (c:Character {id: $id}) RETURN c.dob, coalesce(c.is_dead, false)",
        {"id": ruler_cid},
    )
    if not row or bool(row[1]):
        return None

    today = _today(conn)
    age = _age_on(row[0], today)
    if age is not None and ages.is_minor(age):
        reason = "minor"
    elif dungeon.edge_of(conn, ruler_cid):
        reason = "captive"
    else:
        return None

    seat = _seat_of_ruler(conn, ruler_cid)
    eligible = _eligible_at_seat(conn, ruler_cid, seat, today)
    regent_cid = _pick_regent(conn, ruler_cid, seat, eligible)
    if not regent_cid and seat:
        try:
            from db import council_engine
            council_engine.ensure_council(conn, ruler_cid)
            eligible = _eligible_at_seat(conn, ruler_cid, seat, today)
            regent_cid = _pick_regent(conn, ruler_cid, seat, eligible)
        except Exception:
            pass
    if not regent_cid:
        return None
    return {"regent_cid": regent_cid, "reason": reason}


def under_regency(conn, ruler_cid) -> bool:
    """True when `ruler_cid` is under regency (a minor or held captive)."""
    return regent_of(conn, ruler_cid) is not None


def _sync_scheduled_sittings(conn, seat, new_pid, regent_cid):
    """Update any already-seeded scheduled council or moot sittings at `seat`
    so they reflect the regent immediately after succession."""
    if not seat or not regent_cid:
        return
    rrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": regent_cid})
    regent_name = (rrow[0] or "") if rrow else ""
    try:
        for eid, raw in _rows(
            conn,
            "MATCH (e:EventNode) WHERE e.type = 'council_sitting' "
            "AND e.fort_id = $f AND e.state = 'scheduled' "
            "RETURN e.id, e.detail ORDER BY e.id",
            {"f": seat},
        ):
            try:
                det = json.loads(raw or "{}")
            except (TypeError, ValueError):
                det = {}
            if not isinstance(det, dict):
                det = {}
            if not det.get("regent_stamp") and det.get("chair"):
                det["pre_regent_chair"] = det.get("chair")
                det["pre_regent_chair_name"] = det.get("chair_name") or ""
            det["chair"] = regent_cid
            det["chair_name"] = regent_name
            det["regent_stamp"] = True
            cong = list(det.get("congregation") or [])
            if regent_cid not in cong:
                cong.insert(0, regent_cid)
            det["congregation"] = cong
            seats = [
                s for s in (det.get("seats") or [])
                if not (
                    isinstance(s, dict)
                    and (s.get("seat") == "Regent" or s.get("regent_stamp"))
                    and s.get("cid") != regent_cid
                )
            ]
            if not any(isinstance(s, dict) and s.get("cid") == regent_cid for s in seats):
                seats.insert(
                    0,
                    {
                        "cid": regent_cid,
                        "name": regent_name,
                        "seat": "Regent",
                        "regent_stamp": True,
                    },
                )
            det["seats"] = seats
            conn.execute(
                "MATCH (e:EventNode {id: $id}) SET e.detail = $d, e.subject_id = $s",
                {"id": eid, "d": json.dumps(det), "s": regent_cid},
            )
    except Exception as exc:
        print(f"[regency] scheduled council update skipped: {exc}")

    try:
        from db import moot_session as ms
        just = ms.justice_of_ruler(conn, new_pid)
        judge = just or regent_cid
        for eid, raw in _rows(
            conn,
            "MATCH (e:EventNode) WHERE e.type = 'moot_sitting' "
            "AND e.fort_id = $f AND e.state = 'scheduled' "
            "RETURN e.id, e.detail ORDER BY e.id",
            {"f": seat},
        ):
            try:
                det = json.loads(raw or "{}")
            except (TypeError, ValueError):
                det = {}
            if not isinstance(det, dict):
                det = {}
            det["ruler_id"] = new_pid
            det["judge_id"] = judge
            if not just:
                det["regent_stamp"] = True
            else:
                det.pop("regent_stamp", None)
            conn.execute(
                "MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                {"id": eid, "d": json.dumps(det)},
            )
    except Exception as exc:
        print(f"[regency] scheduled moot update skipped: {exc}")


# Is ANY regency stored in finance_state? Keyed by the connection (a loaded
# save or another world is another connection; unknown = read once).
# end_if_over runs from every council/moot reader on every pulse; without this
# it would parse the whole finance_state blob each time to find nothing.
_STORED = {}


def _note_stored(conn, any_left):
    _STORED[id(conn)] = bool(any_left)


def end_if_over(conn, ruler_cid) -> bool:
    """When `regent_of(conn, ruler_cid)` is None, clear any stale
    `finance_state['regency'][ruler_cid]` and matching
    `finance_state['regency_by_seat'][seat]` entries. Cheap and idempotent;
    returns True when stored state was cleared."""
    if not conn or not ruler_cid:
        return False
    if _STORED.get(id(conn)) is False:
        return False            # nothing stored: nothing can be stale
    if regent_of(conn, ruler_cid) is not None:
        return False
    try:
        from db import finance_engine as fe
        from db import outfit_store

        if not outfit_store.has_column(conn, "GameState", "finance_state"):
            return False
        state = fe._load_state(conn)
        dirty = False
        seat = None
        reg_store = state.get("regency")
        if isinstance(reg_store, dict) and ruler_cid in reg_store:
            rec = reg_store.pop(ruler_cid, None)
            if isinstance(rec, dict) and rec.get("seat"):
                seat = str(rec["seat"])
            dirty = True
        by_seat = state.get("regency_by_seat")
        if isinstance(by_seat, dict):
            drop_keys = [
                k for k, v in by_seat.items()
                if (seat and k == seat)
                or (isinstance(v, dict) and v.get("ruler_cid") == ruler_cid)
            ]
            for k in drop_keys:
                by_seat.pop(k, None)
                dirty = True
        if dirty:
            fe._save_state(conn, state)
        _note_stored(conn, state.get("regency") or state.get("regency_by_seat"))
        return dirty
    except Exception as exc:
        print(f"[regency] end_if_over skipped: {exc}")
        return False


def on_succession(conn, new_pid) -> None:
    """If `new_pid` is under regency, record the regent in the seat's state
    (`GameState.finance_state['regency'][new_pid]`) and send household word
    that the regent rules."""
    if not conn or not new_pid:
        return
    from db import finance_engine as fe
    from db import outfit_store

    if not outfit_store.has_column(conn, "GameState", "finance_state"):
        fe.ensure_schema(conn)

    reg = regent_of(conn, new_pid)
    if not reg:
        end_if_over(conn, new_pid)
        return

    state = fe._load_state(conn)
    reg_store = state.get("regency")
    if not isinstance(reg_store, dict):
        reg_store = {}
        state["regency"] = reg_store

    regent_cid = reg["regent_cid"]
    reason = reg["reason"]
    seat = _seat_of_ruler(conn, new_pid) or ""
    entry = {
        "ruler_cid": new_pid,
        "regent_cid": regent_cid,
        "reason": reason,
        "seat": seat,
    }
    reg_store[new_pid] = entry
    if seat:
        by_seat = state.get("regency_by_seat")
        if not isinstance(by_seat, dict):
            by_seat = {}
            state["regency_by_seat"] = by_seat
        by_seat[seat] = dict(entry)
    fe._save_state(conn, state)
    _note_stored(conn, True)

    _sync_scheduled_sittings(conn, seat, new_pid, regent_cid)

    try:
        from db import word
        if reason == "minor":
            fact = (
                f"{word.tok(regent_cid)} rules the seat as regent until "
                f"{word.tok(new_pid)} comes of age."
            )
        else:
            fact = (
                f"{word.tok(regent_cid)} rules the seat as regent while "
                f"{word.tok(new_pid)} is held captive."
            )
        bearer = (word.steward_of(conn, seat) if seat else None) or regent_cid
        word.send_word(
            conn,
            facts=[fact],
            subjects=[regent_cid],
            origin_id=seat,
            scope=word.HOUSEHOLD,
            kind="regency",
            bearer=bearer,
            urgent=True,
        )
    except Exception as exc:
        print(f"[regency] household word skipped: {exc}")


# ---------------------------------------------------------------------------
# THE STAND-IN (visits & letters, D2/R5, 11-05)
# ---------------------------------------------------------------------------
# While the lord is away from his seat a stand-in does ROUTINE work: petitions, the moot
# (big cases wait), and the council's routine motions. A big matter is voted, then written to
# him for his seal. The stand-in is the regent when there is one (a minor or a captive lord),
# else whom arrivals.resolve_hall_receiver names for his seat (governor / adult spouse /
# eldest adult child / steward): ONE order of precedence in the game, not two.

# The council motions a stand-in may carry out: matters.DELEGABLE_KINDS minus everything that
# binds the lord beyond a fortnight. DELEGABLE_KINDS is "what an OFFICER may decide for the
# lord", which includes decrees the user forbade a stand-in (D2: never buildings, important
# hires, treaties, war, marriages; no taxes), so it is filtered here, each exclusion on purpose:
#   start_work, build_walls  - a BUILDING (user: never new buildings)
#   abandon_work             - ends a building the lord began; his call
#   take_loan                - binds his house in debt
#   set_tax, tallage, set_policy - taxes and policy are the lord's own word
#   raise_retinue            - hires the retinue (important roles)
#   sponsor_train, escort_train - risk his coin on a caravan
#   ask_licence              - a request made to ANOTHER lord in his name (diplomacy)
# ARMED_KINDS (prisoner_fate, dismiss_officer, press_case, pardon_case, ...) never pass: the
# allowlist is intersected with DELEGABLE_KINDS and drops anything ARMED, so a kind added to
# either tuple later fails closed.
STAND_IN_ROUTINE = ("repay_loan", "pay_geld", "audit", "set_drill", "patrol_road",
                    "hunt_road")

# The petitions a stand-in may settle at home: the two whose grant is only the household's
# patience or remembrance (opinion and a rest; nothing is given away). Everything else waits
# for him: redress presses a case (justice), officer is a seat, manor_grant sells land, the
# appeal and the marriage kinds are about matches.
STAND_IN_PETITIONS = ("debt", "advancement")

# The state key of what the stand-in decided, told to the lord once when he is home.
_LOG_KEY = "stand_in_log"
_LOG_BOUND = 40
_ENRICH_ASKED = set()


def routine_kind(kind) -> bool:
    """True when a stand-in may carry out a motion of this kind. Fails closed."""
    try:
        from db import matters
        k = str(kind or "")
        return (k in STAND_IN_ROUTINE and k in matters.DELEGABLE_KINDS
                and k not in matters.ARMED_KINDS)
    except Exception:
        return False


def _player(conn):
    try:
        from db import word
        return word._player(conn)
    except Exception:
        return None


def lord_away(conn, pid=None) -> bool:
    """The lord stands somewhere other than his seat, or is on a road journey."""
    pid = pid or _player(conn)
    if not pid:
        return False
    try:
        from db import word
        if word._lord_travelling(conn, pid):
            return True
        here = word.lord_place(conn, pid)
        seat = word.seat_of(conn, pid)
        return bool(here and seat and here != seat)
    except Exception as exc:
        print(f"[regency] lord_away skipped: {exc}")
        return False


def _free_adult(conn, cid) -> bool:
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.dob, "
                     "coalesce(c.is_dead, false)", {"id": cid})
    if not row or bool(row[1]):
        return False
    age = _age_on(row[0], _today(conn))
    if age is None or ages.is_minor(age):
        return False
    return not dungeon.edge_of(conn, cid)


def stand_in(conn, ruler_cid=None) -> dict | None:
    """Who holds the lord's place now: {cid, reason: 'minor'|'captive'|'away'} or None.
    The regent first (a minor or captive lord), else, while he is away from his seat,
    arrivals.resolve_hall_receiver's choice for that seat. Always a living adult free soul;
    a thin (placeholder) soul is queued for enrichment so the stand-in can think."""
    ruler_cid = ruler_cid or _player(conn)
    if not conn or not ruler_cid:
        return None
    cid, reason = None, ""
    reg = regent_of(conn, ruler_cid)
    if reg and reg.get("regent_cid"):
        cid, reason = reg["regent_cid"], reg.get("reason") or "minor"
    elif lord_away(conn, ruler_cid):
        try:
            from db import arrivals, drama_engine as de, word
            seat = word.seat_of(conn, ruler_cid)
            got = arrivals.resolve_hall_receiver(conn, seat, de.now_abs(conn)) if seat else {}
            cid, reason = (got or {}).get("receiver_cid") or None, "away"
        except Exception as exc:
            print(f"[regency] stand_in receiver skipped: {exc}")
            return None
    if not cid or cid == ruler_cid or not _free_adult(conn, cid):
        return None
    if cid not in _ENRICH_ASKED:
        _ENRICH_ASKED.add(cid)
        try:
            from db import idle_engine
            idle_engine.enqueue_enrichment(conn, cid, why="stands in for the lord")
        except Exception as exc:
            print(f"[regency] enrichment skipped: {exc}")
    return {"cid": cid, "reason": reason}


def away_stand_in(conn, ruler_cid=None) -> dict | None:
    """stand_in, but only when the lord is AWAY (a regency keeps its older paths)."""
    s = stand_in(conn, ruler_cid)
    return s if s and s.get("reason") == "away" else None


def big_case(conn, case, ruler_cid) -> bool:
    """A moot case a stand-in must not judge: severe (at or above the severity where the
    chancellor forwards a case to the lord), or against a noble, the lord's kin, a councillor
    or a soul already held prisoner - those end in a prisoner's fate, a death or a maiming.
    Fails closed: an unreadable case is big."""
    try:
        from db import justice_model as jm
        crime = (case or {}).get("crime") or ""
        if int(jm.classify(crime)["severity"]) >= jm.CHANCELLOR_FORWARD_SEVERITY:
            return True
        acc = (case or {}).get("accused_id") or ""
        if not acc:
            return False
        if dungeon.edge_of(conn, acc):
            return True
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_noble, false), "
                         "coalesce(c.council_of, '')", {"id": acc})
        if row and (bool(row[0]) or row[1] == ruler_cid):
            return True
        if _one(conn, "MATCH (c:Character {id: $a})-[:HOLDS_TITLE]->(:TitleNode) "
                      "RETURN 1 LIMIT 1", {"a": acc}):
            return True
        for q in ("MATCH (a:Character {id: $a})-[:MARRIED_TO]-(b:Character {id: $b}) "
                  "RETURN 1 LIMIT 1",
                  "MATCH (a:Character {id: $a})-[:IS_PARENT_OF]->(b:Character {id: $b}) "
                  "RETURN 1 LIMIT 1",
                  "MATCH (b:Character {id: $b})-[:IS_PARENT_OF]->(a:Character {id: $a}) "
                  "RETURN 1 LIMIT 1"):
            if _one(conn, q, {"a": acc, "b": ruler_cid}):
                return True
    except Exception as exc:
        print(f"[regency] big_case read failed, treated as big: {exc}")
        return True
    return False


# ---- what the stand-in decided, told to him once

def record_decision(conn, cid, line) -> None:
    """Keep one decision (who, what) for the lord's return. Fixed data, never prose."""
    try:
        from db import finance_engine as fe
        state = fe._load_state(conn)
        log = state.get(_LOG_KEY)
        log = log if isinstance(log, list) else []
        log.append({"cid": cid, "line": str(line)[:240]})
        state[_LOG_KEY] = log[-_LOG_BOUND:]
        fe._save_state(conn, state)
    except Exception as exc:
        print(f"[regency] decision not kept: {exc}")
    # ...and the stand-in REMEMBERS it (the decision ledger, user 11-05): in dialogue and idle
    # turns he knows what he decided in the lord's name. A soul of the lord's own keep: no filter.
    try:
        from db import ruler_mind
        ruler_mind.remember(conn, cid, "stand_in_decision",
                            {"what": str(line), "in_whose_name": "the lord, away from his hall"},
                            force=True)
    except Exception as exc:
        print(f"[regency] decision not remembered: {exc}")


def pending_decisions(conn) -> list:
    try:
        from db import finance_engine as fe
        log = fe._load_state(conn).get(_LOG_KEY)
        return [dict(x) for x in log] if isinstance(log, list) else []
    except Exception:
        return []


def tell_return(conn) -> str | None:
    """Home again: the stand-in's decisions go to the lord ONCE, as the facts of a letter
    from the stand-in (bearer's officer_digest lane; the model writes it, or it waits).
    -> the letter id, or None (nothing to tell, still away, or the post refused)."""
    pid = _player(conn)
    log = pending_decisions(conn)
    if not pid or not log or lord_away(conn, pid):
        return None
    try:
        from db import bearer, finance_engine as fe
        names = {}
        for cid in {x["cid"] for x in log}:
            row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
            names[cid] = (row[0] if row and row[0] else "") or "one of the household"
        facts = [f"In the lord's absence {names[x['cid']]} decided: {x['line']}" for x in log]
        sender = next((x["cid"] for x in reversed(log) if _free_adult(conn, x["cid"])), None)
        if not sender:
            return None
        lid = bearer._letter_to_lord(conn, sender, pid, "officer_digest", facts,
                                     {"office": "household",
                                      "write_after": bearer._now_min(conn)})
        if lid:
            state = fe._load_state(conn)
            state[_LOG_KEY] = []
            fe._save_state(conn, state)
        return lid
    except Exception as exc:
        print(f"[regency] return digest skipped: {exc}")
        return None
