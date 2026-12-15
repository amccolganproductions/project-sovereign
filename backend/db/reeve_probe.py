"""
reeve_probe.py — probe for the settlement Reeve / Mayor office (db/reeves.py).

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe reeve_probe

Checks:
  V1. after `ensure_reeves`, every Settlement and Village has exactly one
      living HEADS holder;
  V2. a second `ensure_reeves` stamps 0; `reeve_of(create=False)` returns the
      same ids;
  V3. the holder's roles contain "Mayor" exactly where the kind is City, else
      "Reeve"; he is a placeholder, not noble, has a LOCATED_IN edge to a node
      inside (or equal to) his settlement, and `home_id` set to that node;
  V4. no reeve shares a first name with his county's sheriff or church head
      (where those exist);
  V5. kill one: `reeve_of(create=False)` is None and his HEADS edge and role
      string are gone; `reeve_of(create=True)` stamps a NEW soul with a
      different id;
  V6. `set_reeve` to an existing other soul of that settlement: one holder, the
      old one's role string gone, `heads_of(new)` == [settlement];
  V7. every Character created by this module has NO NULL string column
      (`null_insert_probe._null_columns`);
  W1. `world_doctors`' BIRTH registry has "reeves" after "sheriffs" and before
      "dress";
  W2. `resolve_schedule` for a Town reeve, a Village reeve (and a City mayor if
      the world has a City) at 09:00, 14:00 and 18:00 on an ordinary day;
  W3. on that settlement's market day at 10:00 the activity is
      "Overseeing the market";
  W4. three non-reeve souls of the same settlement at 09:00 get existing
      commoner activities and none of the reeve strings.
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import clergy_gen  # noqa: E402
from db import null_insert_probe  # noqa: E402
from db import outfit_store  # noqa: E402
from db import reeves  # noqa: E402
from db import schedule_model as sm  # noqa: E402
from db import schema  # noqa: E402
from db import shire_session as ss  # noqa: E402
from db import world_doctors as wd  # noqa: E402
from db import world_paths  # noqa: E402
from db.household_generator import role_key_of  # noqa: E402
from db.placeholder_generator import generate_dob, insert_placeholder_char  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _first_name(conn, cid):
    if not cid:
        return ""
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
    return str(row[0]).split()[0].lower() if row and row[0] else ""


def _inside_settlement(conn, node_id, settlement_id):
    cur = node_id
    for _ in range(6):
        if not cur:
            return False
        if cur == settlement_id:
            return True
        up = _one(
            conn,
            "MATCH (p:LocationNode)-[:CONTAINS]->(n:LocationNode {id: $id}) "
            "RETURN p.id ORDER BY p.id",
            {"id": cur},
        )
        cur = up[0] if up else None
    return False


def _find_other_soul_in_settlement(conn, places):
    """Find (settlement_id, cid) for an existing living non-head soul in one of
    `places`. If a minimalist world has none, mint one resident in `places[0]`."""
    for sid in places:
        cur_head = reeves.reeve_of(conn, sid, create=False)
        for q in (
            "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
            "WHERE coalesce(c.is_dead, false) = false RETURN c.id, c.roles ORDER BY c.id",
            "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)"
            "<-[:LOCATED_IN]-(c:Character) "
            "WHERE coalesce(c.is_dead, false) = false RETURN c.id, c.roles ORDER BY c.id",
            "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
            "WHERE coalesce(c.is_dead, false) = false RETURN c.id, c.roles ORDER BY c.id",
        ):
            for cid, roles in _rows(conn, q, {"s": sid}):
                roles = roles or []
                if cid == cur_head or "Player" in roles:
                    continue
                if reeves.heads_of(conn, cid):
                    continue
                return sid, cid
    sid0 = places[0]
    cid = "ch_reeve_probe_other"
    today_row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = today_row[0] if today_row and today_row[0] else datetime.date(1066, 1, 1)
    insert_placeholder_char(conn, cid, "Oswin Miller", generate_dob(40, today), "Male")
    clergy_gen._locate(conn, cid, sid0)
    return sid0, cid


def run_probe(conn):
    schema.ensure_migrations(conn)
    places = [
        r[0]
        for r in _rows(
            conn,
            "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
            "RETURN s.id ORDER BY s.id",
        )
    ]
    check("world has Settlements and/or Villages", bool(places), str(len(places)))
    if not places:
        return

    existing_before = {
        r[0]
        for r in _rows(conn, "MATCH (c:Character)-[:HEADS]->(:LocationNode) RETURN c.id")
    }

    # V1. after ensure_reeves, every Settlement and Village has exactly one living HEADS holder
    print("\nV1. ensure_reeves stamps one living HEADS holder per Settlement and Village")
    made1 = reeves.ensure_reeves(conn)
    check(
        "ensure_reeves stamped missing heads",
        made1 == len(places) - len(existing_before),
        f"made={made1} places={len(places)} before={len(existing_before)}",
    )
    first_map = {}
    bad_v1 = []
    for sid in places:
        holders = _rows(
            conn,
            "MATCH (c:Character)-[:HEADS]->(l:LocationNode {id: $id}) "
            "RETURN c.id ORDER BY c.id",
            {"id": sid},
        )
        if len(holders) != 1 or not clergy_gen._alive(conn, holders[0][0]):
            bad_v1.append((sid, holders))
        else:
            first_map[sid] = holders[0][0]
    check(
        "every Settlement and Village has exactly one living HEADS holder",
        not bad_v1 and len(first_map) == len(places),
        str(bad_v1[:3]),
    )

    # V2. a second ensure_reeves stamps 0; reeve_of(create=False) returns the same ids
    print("\nV2. idempotence of ensure_reeves and reeve_of(create=False)")
    made2 = reeves.ensure_reeves(conn)
    check("second ensure_reeves stamps 0", made2 == 0, f"made2={made2}")
    read_map = {sid: reeves.reeve_of(conn, sid, create=False) for sid in places}
    check(
        "reeve_of(create=False) returns the exact same holder ids",
        read_map == first_map,
        f"mismatch count={sum(1 for k in places if read_map.get(k) != first_map.get(k))}",
    )

    # V3. style ("Mayor" iff City else "Reeve"), placeholder, not noble, LOCATED_IN + home_id
    print("\nV3. holder style, placeholder/non-noble flags, LOCATED_IN and home_id")
    bad_style, bad_flags, bad_loc = [], [], []
    for sid in places:
        cid = first_map[sid]
        s_type, s_name, s_blob = _one(
            conn,
            "MATCH (s:LocationNode {id: $id}) RETURN s.type, s.name, s.blob",
            {"id": sid},
        )
        is_city = (
            s_type == "Settlement"
            and clergy_gen._kind(s_name, clergy_gen._blob(s_blob)) == "City"
        )
        expected_style = reeves.MAYOR_ROLE if is_city else reeves.REEVE_ROLE
        got_style = reeves.style_of(conn, sid)
        crow = _one(
            conn,
            "MATCH (c:Character {id: $id}) "
            "RETURN c.roles, coalesce(c.is_placeholder, false), "
            "coalesce(c.is_noble, false), coalesce(c.home_id, '')",
            {"id": cid},
        )
        roles, is_ph, is_noble, home_id = crow if crow else ([], False, True, "")
        roles = roles or []
        if (
            got_style != expected_style
            or (reeves.MAYOR_ROLE in roles) != is_city
            or (reeves.REEVE_ROLE in roles) != (not is_city)
        ):
            bad_style.append((sid, cid, is_city, got_style, roles))
        # ac764bb5 queues the seat county's reeves to be written in play (is_placeholder -> false),
        # so pre-existing holders may already be written; every holder stays non-noble, and every
        # holder freshly minted in V1 must be a placeholder (V5 also verifies _mint_reeve directly).
        if is_noble or (cid not in existing_before and not is_ph):
            bad_flags.append((sid, cid, is_ph, is_noble))
        locs = _rows(
            conn,
            "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id",
            {"id": cid},
        )
        if (
            len(locs) != 1
            or not _inside_settlement(conn, locs[0][0], sid)
            or home_id != locs[0][0]
        ):
            bad_loc.append((sid, cid, locs, home_id))
    check(
        "roles contain 'Mayor' iff kind is City, else 'Reeve'",
        not bad_style,
        str(bad_style[:3]),
    )
    check(
        "every holder is a placeholder and not noble",
        not bad_flags,
        str(bad_flags[:3]),
    )
    check(
        "every holder has LOCATED_IN inside (or equal to) his settlement and home_id set to it",
        not bad_loc,
        str(bad_loc[:3]),
    )

    # V4. no reeve shares a first name with his county's sheriff or church head
    print("\nV4. first-name non-collision with county sheriff and church head")
    clashes = []
    for sid in places:
        cid = first_map[sid]
        county_id = clergy_gen._county_above(conn, sid)
        if not county_id:
            continue
        r_first = _first_name(conn, cid)
        sh_id = ss.sheriff_of(conn, county_id, create=False)
        ch_id = clergy_gen.church_head_of(conn, county_id)
        if sh_id and r_first == _first_name(conn, sh_id):
            clashes.append((sid, cid, "sheriff", sh_id, r_first))
        if ch_id and r_first == _first_name(conn, ch_id):
            clashes.append((sid, cid, "church_head", ch_id, r_first))
    check(
        "no reeve shares a first name with his county's sheriff or church head",
        not clashes,
        str(clashes[:3]),
    )

    # V5. kill one -> reeve_of(create=False) is None, edge & role stripped;
    #     reeve_of(create=True) stamps a NEW soul with a different id
    print("\nV5. death heal-on-read and succession")
    sid0 = places[0]
    dead_cid = first_map[sid0]
    conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true", {"id": dead_cid})
    after_dead = reeves.reeve_of(conn, sid0, create=False)
    dead_edges = _rows(
        conn,
        "MATCH (c:Character {id: $c})-[:HEADS]->(:LocationNode) RETURN c.id",
        {"c": dead_cid},
    )
    dead_roles_row = _one(
        conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": dead_cid}
    )
    dead_roles = (dead_roles_row[0] or []) if dead_roles_row else []
    check(
        "reeve_of(create=False) is None after holder dies",
        after_dead is None,
        str(after_dead),
    )
    check(
        "dead holder's HEADS edge and office role string are gone",
        not dead_edges
        and reeves.REEVE_ROLE not in dead_roles
        and reeves.MAYOR_ROLE not in dead_roles,
        f"edges={dead_edges} roles={dead_roles}",
    )
    successor_cid = reeves.reeve_of(conn, sid0, create=True)
    succ_flags = _one(
        conn,
        "MATCH (c:Character {id: $id}) "
        "RETURN coalesce(c.is_placeholder, false), coalesce(c.is_noble, false)",
        {"id": successor_cid or ""},
    ) if successor_cid else None
    check(
        "reeve_of(create=True) stamps a NEW living placeholder non-noble soul with a different id",
        bool(successor_cid)
        and successor_cid != dead_cid
        and clergy_gen._alive(conn, successor_cid)
        and bool(succ_flags and succ_flags[0] and not succ_flags[1])
        and reeves.reeve_of(conn, sid0, create=False) == successor_cid,
        f"{dead_cid} -> {successor_cid} flags={succ_flags}",
    )

    # V6. set_reeve to an existing other soul of that settlement
    print("\nV6. set_reeve replaces holder and updates roles and heads_of")
    target_sid, other_cid = _find_other_soul_in_settlement(conn, places)
    prev_cid = reeves.reeve_of(conn, target_sid, create=False)
    today_row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today_ord = (
        today_row[0].toordinal()
        if today_row and today_row[0]
        else datetime.date(1066, 1, 1).toordinal()
    )
    reeves.set_reeve(conn, target_sid, other_cid, "reeve", today_ord)
    holders_after = _rows(
        conn,
        "MATCH (c:Character)-[:HEADS]->(l:LocationNode {id: $id}) "
        "RETURN c.id ORDER BY c.id",
        {"id": target_sid},
    )
    prev_roles_row = _one(
        conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": prev_cid}
    )
    prev_roles = (prev_roles_row[0] or []) if prev_roles_row else []
    new_roles_row = _one(
        conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": other_cid}
    )
    new_roles = (new_roles_row[0] or []) if new_roles_row else []
    expected_role = reeves.style_of(conn, target_sid)
    check(
        "set_reeve leaves exactly one holder (the new soul)",
        holders_after == [[other_cid]]
        and reeves.reeve_of(conn, target_sid, create=False) == other_cid,
        str(holders_after),
    )
    check(
        "old holder's office role string is gone and heads_of(old) is empty",
        reeves.REEVE_ROLE not in prev_roles
        and reeves.MAYOR_ROLE not in prev_roles
        and reeves.heads_of(conn, prev_cid) == [],
        f"prev_roles={prev_roles} heads={reeves.heads_of(conn, prev_cid)}",
    )
    check(
        "new holder carries the settlement's style role and heads_of(new) == [settlement]",
        expected_role in new_roles and reeves.heads_of(conn, other_cid) == [target_sid],
        f"new_roles={new_roles} heads={reeves.heads_of(conn, other_cid)}",
    )

    # V7. every Character created by this module has NO NULL string column
    print("\nV7. Kuzu law 10: no NULL STRING / STRING[] column on minted Characters")
    created_ids = sorted(set(first_map.values()) | {successor_cid})
    bad_nulls = null_insert_probe._null_columns(conn, "Character", created_ids)
    check(
        "every Character created by reeves has no NULL string column",
        not bad_nulls,
        str(bad_nulls[:5]),
    )

    # Restore target_sid's minted placeholder reeve after V6 so every settlement
    # has its pure minted reeve and other_cid returns to being a non-reeve.
    reeves.set_reeve(conn, target_sid, prev_cid, "reeve", today_ord)

    # W1. BIRTH registry has "reeves" after "sheriffs" and before "dress"
    print("\nW1. world_doctors BIRTH registry order")
    birth_names = [d.name for d in wd.REGISTRY if d.phase == wd.BIRTH]
    check(
        "doctor 'reeves' exists in BIRTH registry after 'sheriffs' and before 'dress'",
        "reeves" in birth_names
        and "sheriffs" in birth_names
        and "dress" in birth_names
        and birth_names.index("sheriffs")
        < birth_names.index("reeves")
        < birth_names.index("dress"),
        str(birth_names),
    )

    # W2. resolve_schedule at 09:00, 14:00 and 18:00 on an ordinary day
    print("\nW2. resolve_schedule for Town reeve, Village reeve (and City mayor if present)")
    town_cands = []
    village_sid = None
    city_sid = None
    for sid in places:
        s_type, s_name, s_blob = _one(
            conn,
            "MATCH (s:LocationNode {id: $id}) RETURN s.type, s.name, s.blob",
            {"id": sid},
        )
        if s_type == "Village":
            if village_sid is None:
                village_sid = sid
        elif s_type == "Settlement":
            if clergy_gen._kind(s_name, clergy_gen._blob(s_blob)) == "City":
                if city_sid is None:
                    city_sid = sid
            else:
                cnt_row = _one(
                    conn,
                    "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode) "
                    "WHERE b.type = 'Structure' RETURN count(b)",
                    {"id": sid},
                )
                town_cands.append((-(cnt_row[0] if cnt_row else 0), sid))
    town_cands.sort()
    town_sid = town_cands[0][1] if town_cands else None
    targets = []
    if town_sid:
        targets.append(("Town", town_sid))
    if village_sid:
        targets.append(("Village", village_sid))
    if city_sid:
        targets.append(("City", city_sid))

    clock_row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    base_date = (
        clock_row[0] if clock_row and clock_row[0] else datetime.date(1066, 3, 1)
    )
    base_time = (
        clock_row[1] if clock_row and clock_row[1] is not None else 480
    )

    def _set_clock(minute, day=None):
        conn.execute(
            "MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
            {"d": day or base_date, "t": int(minute)},
        )

    for label_kind, sid in targets:
        ordinary_day = None
        for k in range(14):
            d = base_date + datetime.timedelta(days=k)
            if not sm._is_market_day(sid, d):
                ordinary_day = d
                break
        rcid = reeves.reeve_of(conn, sid, create=False)
        _set_clock(9 * 60, ordinary_day)
        s09 = sm.resolve_schedule(conn, rcid)
        _set_clock(14 * 60, ordinary_day)
        s14 = sm.resolve_schedule(conn, rcid)
        _set_clock(18 * 60, ordinary_day)
        s18 = sm.resolve_schedule(conn, rcid)
        expected_hall = sm._reeve_hall(conn, {"id": sid}, sm._home_of(conn, rcid))
        check(
            f"W2 ({label_kind}): at 09:00 activity is 'About the town's business' at settlement",
            bool(s09)
            and s09.get("activity") == "About the town's business"
            and (s09.get("node") or {}).get("id") == sid,
            str(s09),
        )
        check(
            f"W2 ({label_kind}): at 14:00 activity is 'Hearing the town's complaints' at hall/home",
            bool(s14)
            and s14.get("activity") == "Hearing the town's complaints"
            and (s14.get("node") or {}).get("id") == (expected_hall or {}).get("id"),
            f"got={s14} expected_hall={expected_hall}",
        )
        check(
            f"W2 ({label_kind}): at 18:00 activity is 'Walking the bounds' at settlement",
            bool(s18)
            and s18.get("activity") == "Walking the bounds"
            and (s18.get("node") or {}).get("id") == sid,
            str(s18),
        )

    # W3. on that settlement's market day at 10:00 the activity is "Overseeing the market"
    print("\nW3. market day schedule at 10:00")
    for label_kind, sid in targets:
        market_day = None
        for k in range(14):
            d = base_date + datetime.timedelta(days=k)
            if sm._is_market_day(sid, d):
                market_day = d
                break
        rcid = reeves.reeve_of(conn, sid, create=False)
        _set_clock(10 * 60, market_day)
        s10 = sm.resolve_schedule(conn, rcid)
        check(
            f"W3 ({label_kind}): on market day at 10:00 activity is 'Overseeing the market'",
            bool(s10)
            and s10.get("activity") == "Overseeing the market"
            and (s10.get("node") or {}).get("id") == sid,
            str(s10),
        )

    # W4. three non-reeve souls of the same settlement at 09:00 get commoner schedule
    print("\nW4. non-reeve commoner schedule unchanged at 09:00")
    check_sid = town_sid or places[0]
    special_roles = (
        sm.RULER_ROLES
        | sm.COUNCIL_ROLES
        | sm.CLERGY_ROLES
        | {sm.SHERIFF_ROLE_NAME}
        | set(sm.REEVE_ROLE_NAMES)
    )
    non_reeves = []
    for q in (
        "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.roles, coalesce(c.is_noble, false) ORDER BY c.id",
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)"
        "<-[:LOCATED_IN]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.roles, coalesce(c.is_noble, false) ORDER BY c.id",
        "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "RETURN c.id, c.roles, coalesce(c.is_noble, false) ORDER BY c.id",
    ):
        for cid, roles, is_noble in _rows(conn, q, {"s": check_sid}):
            roles = roles or []
            if is_noble or (set(roles) & special_roles):
                continue
            if role_key_of(roles) or outfit_store.is_martial(roles):
                continue
            if cid not in non_reeves:
                non_reeves.append(cid)
            if len(non_reeves) >= 3:
                break
        if len(non_reeves) >= 3:
            break
    while len(non_reeves) < 3:
        idx = len(non_reeves)
        mcid = f"ch_reeve_probe_commoner_{idx}"
        insert_placeholder_char(
            conn,
            mcid,
            f"Commoner Probe {idx}",
            generate_dob(30 + idx, base_date),
            "Male",
        )
        clergy_gen._locate(conn, mcid, check_sid)
        non_reeves.append(mcid)

    ordinary_day = None
    for k in range(14):
        d = base_date + datetime.timedelta(days=k)
        # an ordinary day: no market, and a Tuesday or Wednesday (no faith keeps a weekly day
        # then, db/holy_day.py)
        if not sm._is_market_day(check_sid, d) and d.weekday() in (1, 2):
            ordinary_day = d
            break
    _set_clock(9 * 60, ordinary_day)
    commoner_activities = {"At their labours", "About the streets", "In the fields",
                           # the day of rest's labels (db/holy_day.py), never seen on a Tue/Wed
                           "Gathering for the office", "At the holy office", "After the office",
                           "At prayer", "Keeping the day at the hearth"}
    reeve_activities = {
        "About the town's business",
        "Overseeing the market",
        "Hearing the town's complaints",
        "Walking the bounds",
    }
    bad_w4 = []
    for cid in non_reeves[:3]:
        sch = sm.resolve_schedule(conn, cid)
        act = (sch or {}).get("activity")
        if act not in commoner_activities or act in reeve_activities:
            bad_w4.append((cid, sch))
    check(
        "W4: three non-reeve souls of the settlement at 09:00 get commoner activities, not reeve ones",
        len(non_reeves) >= 3 and not bad_w4,
        str(bad_w4),
    )
    _set_clock(base_time, base_date)

    # ------------------------------------------------------------------
    # Review fixes (2026-11-10): RV1 .. RV5
    # ------------------------------------------------------------------
    import move_engine
    import tick_engine
    import world_clock
    from db import venue_life as vl

    # RV1. for each hour 0..7 on the probe's date, the town reeve's
    #      resolve_schedule activity is either "Asleep" or "Breaking their fast",
    #      and at least one of those hours answers "Breaking their fast".
    #      If every hour 0..5 is night on base_date, also run for midsummer.
    print("\nRV1. town reeve resolve_schedule for hours 0..7")
    rv1_rcid = reeves.reeve_of(conn, check_sid, create=False)
    allowed_early = {"Asleep", "Breaking their fast"}
    # 2026-12-07 (commit 51812e0a): _abed_min applies per-soul rising phase_jitter (-15..+20m),
    # so at exact :00 a soul with positive jitter is still asleep and breaks fast by :30.
    base_early = {}
    for h in range(8):
        _set_clock(h * 60 + 30, base_date)
        sch = sm.resolve_schedule(conn, rv1_rcid)
        base_early[h] = (sch or {}).get("activity")
    check(
        "RV1a: on probe's date, hours 0..7 (:30) are each 'Asleep' or 'Breaking their fast', with at least one 'Breaking their fast'",
        all(act in allowed_early for act in base_early.values())
        and "Breaking their fast" in base_early.values(),
        str(base_early),
    )
    if all(
        world_clock.household_night_hour(base_date, h)
        or base_early.get(h) == "Asleep"
        for h in range(6)
    ):
        midsummer_date = datetime.date(base_date.year, 6, 21)
        summer_early = {}
        for h in range(8):
            _set_clock(h * 60 + 30, midsummer_date)
            sch = sm.resolve_schedule(conn, rv1_rcid)
            summer_early[h] = (sch or {}).get("activity")
        check(
            "RV1b: on midsummer date, hours 0..7 (:30) are each 'Asleep' or 'Breaking their fast' and an awake hour < 6 is 'Breaking their fast'",
            all(act in allowed_early for act in summer_early.values())
            and any(summer_early[h] == "Breaking their fast" for h in range(6)),
            str(summer_early),
        )
    _set_clock(base_time, base_date)

    # RV2. a soul with role "Reeve" whose LOCATED_IN anchor is a Structure
    #      inside a Fortification gets none of the reeve branch's activities at hour 10.
    print("\nRV2. Fortification-anchored 'Reeve' role does not get town reeve schedule at 10:00")
    fort_struct_row = _one(
        conn,
        "MATCH (f:LocationNode)-[:CONTAINS]->(b:LocationNode) "
        "WHERE f.type = 'Fortification' AND b.type = 'Structure' "
        "RETURN f.id, b.id ORDER BY f.id, b.id",
    )
    rv2_cid = non_reeves[0]
    rv2_orig_row = _one(
        conn,
        "MATCH (c:Character {id: $id}) OPTIONAL MATCH (c)-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN c.roles, coalesce(c.is_noble, false), coalesce(c.home_id, ''), l.id "
        "ORDER BY l.id",
        {"id": rv2_cid},
    )
    rv2_orig_roles = list((rv2_orig_row[0] or []) if rv2_orig_row else ["Resident"])
    rv2_orig_noble = bool(rv2_orig_row[1]) if rv2_orig_row else False
    rv2_orig_home = str(rv2_orig_row[2] or "") if rv2_orig_row else check_sid
    rv2_orig_loc = (rv2_orig_row[3] if rv2_orig_row and rv2_orig_row[3] else None) or check_sid
    try:
        if fort_struct_row:
            fort_struct_id = fort_struct_row[1]
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.roles = $r, c.is_noble = false",
                {"id": rv2_cid, "r": ["Resident", reeves.REEVE_ROLE]},
            )
            clergy_gen._locate(conn, rv2_cid, fort_struct_id)
            _set_clock(10 * 60, ordinary_day)
            rv2_sch = sm.resolve_schedule(conn, rv2_cid)
            rv2_act = (rv2_sch or {}).get("activity")
            check(
                "RV2: soul with role 'Reeve' anchored at a Structure inside a Fortification gets no reeve activity at 10:00",
                bool(rv2_sch) and rv2_act not in reeve_activities,
                f"fort_struct={fort_struct_id} sch={rv2_sch}",
            )
        else:
            check(
                "RV2: soul with role 'Reeve' anchored at a Structure inside a Fortification gets no reeve activity at 10:00",
                False,
                "no Structure inside a Fortification found",
            )
    finally:
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.roles = $r, c.is_noble = $n",
            {"id": rv2_cid, "r": rv2_orig_roles, "n": rv2_orig_noble},
        )
        clergy_gen._locate(conn, rv2_cid, rv2_orig_loc)
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.home_id = $h",
            {"id": rv2_cid, "h": rv2_orig_home},
        )
        _set_clock(base_time, base_date)

    # RV3. _schedule_pass at 18:00 in a town with a tavern: a written head who
    #      is a resident (LOCATED_IN a building of the town) ends with his live
    #      location on the settlement node.
    print("\nRV3. _schedule_pass at 18:00 in a town with a tavern places written head on the settlement node")
    vl.reset_caches()
    wv = vl.world_venues(conn)
    rv3_sid = None
    rv3_house = None
    rv3_room = None
    cand_sids = []
    if town_sid and town_sid in wv["by_settlement"]:
        cand_sids.append(town_sid)
    for sid in sorted(wv["by_settlement"]):
        if sid not in cand_sids:
            cand_sids.append(sid)
    for sid in cand_sids:
        venue_sids = [v["sid"] for v in wv["by_settlement"].get(sid, ())]
        hr = _one(
            conn,
            "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) "
            "WHERE b.type = 'Structure' AND r.type = 'Room' AND NOT b.id IN $v "
            "RETURN b.id, r.id ORDER BY b.id, r.id",
            {"s": sid, "v": venue_sids},
        )
        if not hr:
            hr = _one(
                conn,
                "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode)"
                "-[:CONTAINS]->(r:LocationNode) "
                "WHERE b.type = 'Structure' AND r.type = 'Room' "
                "RETURN b.id, r.id ORDER BY b.id, r.id",
                {"s": sid},
            )
        if hr:
            rv3_sid, rv3_house, rv3_room = sid, hr[0], hr[1]
            break

    if rv3_sid:
        rv3_rcid = reeves.reeve_of(conn, rv3_sid, create=True)
        rv3_orig = _one(
            conn,
            "MATCH (c:Character {id: $id}) OPTIONAL MATCH (c)-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN coalesce(c.is_placeholder, false), coalesce(c.home_id, ''), l.id "
            "ORDER BY l.id",
            {"id": rv3_rcid},
        )
        rv3_orig_ph = bool(rv3_orig[0]) if rv3_orig else True
        rv3_orig_home = str(rv3_orig[1] or "") if rv3_orig else rv3_sid
        rv3_orig_loc = (rv3_orig[2] if rv3_orig and rv3_orig[2] else None) or rv3_sid
        prev_te_conn = tick_engine._conn
        prev_te_ai = tick_engine._ai_client
        prev_te_locs = tick_engine._get_locations
        prev_me_conn = move_engine._conn
        prev_me_locs = move_engine._get_locations
        try:
            cur_room = _one(
                conn,
                "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode {id: $b})"
                "-[:CONTAINS]->(r:LocationNode) "
                "WHERE b.type = 'Structure' AND r.type = 'Room' "
                "RETURN b.id, r.id ORDER BY r.id",
                {"s": rv3_sid, "b": rv3_orig_loc},
            )
            if cur_room:
                rv3_house, rv3_room = cur_room[0], cur_room[1]
            else:
                clergy_gen._locate(conn, rv3_rcid, rv3_house)
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.is_placeholder = false",
                {"id": rv3_rcid},
            )
            pid_row = _one(
                conn,
                "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id",
            )
            pid = pid_row[0] if pid_row else non_reeves[0]
            rv3_day = base_date
            for k in range(14):
                d = base_date + datetime.timedelta(days=k)
                if not sm._is_market_day(rv3_sid, d):
                    rv3_day = d
                    break
            _set_clock(18 * 60, rv3_day)
            locations = {pid: rv3_sid, rv3_rcid: rv3_room}
            tick_engine.configure(conn, None, lambda: locations)
            move_engine.configure(conn, lambda: locations)
            tick_engine._STREET_SWEPT.clear()
            tick_engine._schedule_pass(
                1,
                [],
                dispatch_idle=False,
                heavy=False,
                ambience=False,
                lanes_timeout_s=None,
            )
            loc_after_plain = locations.get(rv3_rcid)
            v0 = wv["by_settlement"][rv3_sid][0]
            v_entry = vl.tonight_for_venue(conn, v0["sid"], rv3_day)
            if v_entry is not None:
                v_entry["patrons"][rv3_rcid] = {
                    "arrive": 17 * 60 + 30,
                    "leave": 20 * 60 + 30,
                    "home": rv3_house,
                    "settlement": rv3_sid,
                    "thin": False,
                    "taproom": v0["taproom"],
                    "venue": v0["sid"],
                }
            locations[rv3_rcid] = rv3_room
            tick_engine._STREET_SWEPT.clear()
            tick_engine._schedule_pass(
                1,
                [],
                dispatch_idle=False,
                heavy=False,
                ambience=False,
                lanes_timeout_s=None,
            )
            loc_after_seated = locations.get(rv3_rcid)
            check(
                "RV3: _schedule_pass at 18:00 in a tavern town places written resident head on the settlement node",
                loc_after_plain == rv3_sid and loc_after_seated == rv3_sid,
                f"sid={rv3_sid} plain={loc_after_plain} seated={loc_after_seated}",
            )
        finally:
            vl.reset_caches()
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.is_placeholder = $ph",
                {"id": rv3_rcid, "ph": rv3_orig_ph},
            )
            clergy_gen._locate(conn, rv3_rcid, rv3_orig_loc)
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.home_id = $h",
                {"id": rv3_rcid, "h": rv3_orig_home},
            )
            tick_engine._conn = prev_te_conn
            tick_engine._ai_client = prev_te_ai
            tick_engine._get_locations = prev_te_locs
            move_engine._conn = prev_me_conn
            move_engine._get_locations = prev_me_locs
            _set_clock(base_time, base_date)
    else:
        check(
            "RV3: _schedule_pass at 18:00 in a tavern town places written resident head on the settlement node",
            False,
            "no town with a tavern and a structure room found",
        )

    # RV4. seat_stamped moves a head anchored on the bare settlement node into
    #      _home_target, returns None on a second call or when anchored on
    #      another structure, and never changes how many HEADS edges exist.
    print("\nRV4. reeves.seat_stamped behaviour and invariants")
    rv4_sid = None
    rv4_home = None
    rv4_other_struct = None
    rv4_order = ([town_sid] if town_sid else []) + [s for s in places if s != town_sid]
    for sid in rv4_order:
        ht = reeves._home_target(conn, sid)
        if not ht or ht == sid:
            continue
        other_rows = _rows(
            conn,
            "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(b:LocationNode) "
            "WHERE b.type = 'Structure' AND b.id <> $h "
            "RETURN b.id ORDER BY b.id",
            {"s": sid, "h": ht},
        )
        if other_rows:
            rv4_sid = sid
            rv4_home = ht
            rv4_other_struct = other_rows[0][0]
            break
    if rv4_sid:
        rv4_cid = reeves.reeve_of(conn, rv4_sid, create=False)
        rv4_orig_row = _one(
            conn,
            "MATCH (c:Character {id: $id}) OPTIONAL MATCH (c)-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN coalesce(c.home_id, ''), l.id ORDER BY l.id",
            {"id": rv4_cid},
        )
        rv4_orig_home = str(rv4_orig_row[0] or "") if rv4_orig_row else rv4_home
        rv4_orig_loc = (rv4_orig_row[1] if rv4_orig_row and rv4_orig_row[1] else None) or rv4_home
        heads_before = _one(
            conn, "MATCH (:Character)-[h:HEADS]->(:LocationNode) RETURN count(h)"
        )[0]
        try:
            clergy_gen._locate(conn, rv4_cid, rv4_sid)
            got1 = reeves.seat_stamped(conn, rv4_sid)
            loc1 = _rows(
                conn,
                "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                "RETURN l.id ORDER BY l.id",
                {"id": rv4_cid},
            )
            heads_after_1 = _one(
                conn, "MATCH (:Character)-[h:HEADS]->(:LocationNode) RETURN count(h)"
            )[0]
            check(
                "RV4a: seat_stamped moves head from bare settlement node to _home_target and returns its id",
                got1 == rv4_home and loc1 == [[rv4_home]],
                f"got1={got1} expected={rv4_home} loc1={loc1}",
            )
            got2 = reeves.seat_stamped(conn, rv4_sid)
            loc2 = _rows(
                conn,
                "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                "RETURN l.id ORDER BY l.id",
                {"id": rv4_cid},
            )
            heads_after_2 = _one(
                conn, "MATCH (:Character)-[h:HEADS]->(:LocationNode) RETURN count(h)"
            )[0]
            check(
                "RV4b: second seat_stamped call returns None and changes nothing",
                got2 is None and loc2 == [[rv4_home]],
                f"got2={got2} loc2={loc2}",
            )
            clergy_gen._locate(conn, rv4_cid, rv4_other_struct)
            got3 = reeves.seat_stamped(conn, rv4_sid)
            loc3 = _rows(
                conn,
                "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                "RETURN l.id ORDER BY l.id",
                {"id": rv4_cid},
            )
            heads_after_3 = _one(
                conn, "MATCH (:Character)-[h:HEADS]->(:LocationNode) RETURN count(h)"
            )[0]
            check(
                "RV4c: with head anchored on another structure of the town, seat_stamped returns None and does not move him",
                got3 is None and loc3 == [[rv4_other_struct]],
                f"got3={got3} loc3={loc3} expected={rv4_other_struct}",
            )
            conn.execute(
                "MATCH (:Character)-[h:HEADS]->(l:LocationNode {id: $s}) DELETE h",
                {"s": rv4_sid},
            )
            got_no_head = reeves.seat_stamped(conn, rv4_sid)
            heads_when_removed = _one(
                conn, "MATCH (:Character)-[h:HEADS]->(:LocationNode) RETURN count(h)"
            )[0]
            reeves.set_reeve(conn, rv4_sid, rv4_cid, "reeve", today_ord)
            heads_restored = _one(
                conn, "MATCH (:Character)-[h:HEADS]->(:LocationNode) RETURN count(h)"
            )[0]
            check(
                "RV4d: seat_stamped never changes how many HEADS edges exist (and never stamps when none exists)",
                heads_after_1 == heads_before
                and heads_after_2 == heads_before
                and heads_after_3 == heads_before
                and got_no_head is None
                and heads_when_removed == heads_before - 1
                and heads_restored == heads_before,
                f"before={heads_before} a1={heads_after_1} a2={heads_after_2} a3={heads_after_3} removed={heads_when_removed}",
            )
        finally:
            clergy_gen._locate(conn, rv4_cid, rv4_orig_loc)
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.home_id = $h",
                {"id": rv4_cid, "h": rv4_orig_home},
            )
    else:
        check(
            "RV4a: seat_stamped moves head from bare settlement node to _home_target and returns its id",
            False,
            "no settlement with a Residential structure and another structure found",
        )

    # RV5. outfit_store.station_of answers the same station ('officer', not 'commoner')
    #      for a non-noble soul with roles ["Resident", "Mayor"] as for ["Resident", "Reeve"].
    print("\nRV5. outfit_store.station_of for Mayor and Reeve")
    mayor_station = outfit_store.station_of(
        False, roles=["Resident", "Mayor"], title_tier=None, faith=None
    )
    reeve_station = outfit_store.station_of(
        False, roles=["Resident", "Reeve"], title_tier=None, faith=None
    )
    check(
        "RV5: station_of(False, roles=['Resident', 'Mayor']) equals station_of(False, roles=['Resident', 'Reeve']) == 'officer'",
        mayor_station == reeve_station
        and mayor_station == "officer"
        and mayor_station != "commoner",
        f"mayor={mayor_station!r} reeve={reeve_station!r}",
    )

    # RV6 (11-12 night): a NEWLY minted head gets a household in his house (Carbon build).
    from db import placeholder_generator as _pg6
    _sid6 = None
    for (_cand6,) in _rows6(conn, "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
                                  "RETURN s.id ORDER BY s.id"):
        _h6 = reeves._home_target(conn, _cand6)
        if _h6 and _h6 != _cand6 and _pg6._house_slots_left(conn, _h6) >= 3:
            _sid6 = _cand6
            break
    if not _sid6:
        # Make room on the copy: the first raised town's largest house keeps two of its folk.
        for (_cand6,) in _rows6(conn, "MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id"):
            _h6 = reeves._home_target(conn, _cand6)
            if _h6 and _h6 != _cand6:
                _folk6 = [r[0] for r in _rows6(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $h}) "
                                                     "RETURN c.id ORDER BY c.id", {"h": _h6})]
                for _f6 in _folk6[2:]:
                    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode {id: $h}) DELETE r",
                                 {"c": _f6, "h": _h6})
                    conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) "
                                 "CREATE (c)-[:LOCATED_IN]->(s)", {"c": _f6, "s": _cand6})
                _sid6 = _cand6
                break
    check("RV6: a town whose largest house has room for a family (made on the copy if needed)", bool(_sid6))
    if _sid6:
        old6 = reeves.reeve_of(conn, _sid6, create=False)
        if old6:
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": old6})
        new6 = reeves.ensure_reeve(conn, _sid6)
        kin6 = _rows6(conn, "MATCH (c:Character {id: $c})-[:MARRIED_TO|IS_PARENT_OF]-(k:Character) "
                            "RETURN count(DISTINCT k)", {"c": new6})[0][0] if new6 else 0
        home6 = _rows6(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id",
                       {"c": new6})
        left6 = _pg6._house_slots_left(conn, home6[0][0]) if home6 else 0
        check("RV6: a newly minted head has a household in his house",
              bool(new6) and new6 != old6 and kin6 > 0,
              f"new={new6} kin={kin6} slots_left={left6}")
        again6 = reeves.ensure_reeve(conn, _sid6)
        kin6b = _rows6(conn, "MATCH (c:Character {id: $c})-[:MARRIED_TO|IS_PARENT_OF]-(k:Character) "
                             "RETURN count(DISTINCT k)", {"c": new6})[0][0] if new6 else 0
        check("RV6: asking again mints no second household", again6 == new6 and kin6b == kin6, f"{kin6}->{kin6b}")


def _rows6(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def main():
    print("=== reeve probe ===")
    db_dir = world_paths.db_file()
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        run_probe(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
