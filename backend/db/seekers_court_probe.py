"""Seekers at the player's court, guest-right, and the non-servant auto-refill gate (Arrivals Part S).

Verifies deterministically on a copied world (`SOVEREIGN_NO_LLM=1`):
1. SETUP: Player seat `player_fort` is recognized by `household_generator.is_player_staffed_fort`.
2. NON-SERVANT AUTO-REFILL GATE VS SERVANT AUTO-REFILL:
   - Removing a servant (`cook`) and running household refill passes refills `cook` (`hire_replacement`
     for `"cook"` succeeds).
   - Removing non-servant specialists (`guard_sergeant` / `physician`), unbinding/removing the player's
     `page`, removing a `household_knight`, and vacating a council seat (`chancellor`) do NOT auto-refill
     (`hire_replacement` for `"guard_sergeant"` and `"physician"` returns `None`).
3. ROUTING TO THE PLAYER'S COURT & FOG-OF-WAR WHEN AWAY:
   - With a vacant player council seat and knight slot (and NPC courts retrenched), a released knight `K`
     and a former NPC household commoner `M` (carrying stale `"Household"` + post tags before departure)
     route to `player_fort`.
   - `M`'s stale `"Household"` / post tags and `serves_cid` are stripped on departure so
     `offer_eligibility.one(conn, pid, M, "household_service")` and `eligible_service_roles` succeed.
   - While `pid` stands away at `fortB` with arrival word undelivered, `knights_make.knight_matters`
     exposes NO `knight_offer:{K}` and `_character_dossier_impl(M)` lacks `"seeking_service"`.
   - Delivering word for `K` while `pid` is away latches `lord_knows_seeker_at_court(conn, pid, K)` and
     opens `knight_offer:{K}` at `hedge_knight_fee_for(conn, pid, K)`; moving `pid` home latches `M`,
     exposes `"seeking_service": True` on `appoint_candidates` and `_character_dossier_impl(M)`.
4. REFUSAL -> GUEST-RIGHT GRANT -> TABLE COST CONSERVATION -> CHANGE-OF-MIND HIRE ON SAME FEE:
   - `send_off_hedge_knight` keeps `K` at `player_fort` in `offer_state == "asking_guest_right"`, opens
     `knight_guest_right:{K}`, and produces `plea == ""` under `SOVEREIGN_NO_LLM=1` (no canned voice).
   - Granting guest-right assigns a keep guest bed, sets `guest_right_until_day == today + 2`, and draws
     `0.2` county food units OR transfers `4d` from `top_tid` to `(FOLK, seat_county)` with total realm
     coin conserved to the penny.
   - Next day (`today + 1`), `knight_offer:{K}` reappears `"open"` at the exact same `fee`; calling
     `take_hedge_knight` swears `K` as `"Household Knight"`, transfers `fee` from `top_tid` to `K`
     (total realm coin unchanged), drops his `seek_row`, and marks his seeker record `"resolved": True`.
5. GUEST-RIGHT EXPIRY -> RIDES TO NEXT COURT:
   - Refusing `M` and granting guest-right keeps `M` lodged and hireable at `today + 1`, then sends `M`
     on an `npc_visit` (`seek_service`) journey to paying `fortB` on `today + 2` (not waiting 90 days).
6. REFUSAL -> TURN OUT -> OPINION DROP + HOSPITALITY `"slight"` DEED + THE WORD:
   - Turning out a refused seeker `T` (`answer_guest_right(..., grant=False)`) drops `OPINION_OF(T -> pid)`
     by at least `12`, mints a public `"slight"` deed (`pid` actor, `T` `"offended"`) known to `T`,
     immediately dispatches `T` to `fortB`, and on `noble_travel.on_arrival` at `fortB` teaches the
     `"slight"` deed via `word_spread.carry` to at least one resident of `fortB`.

Run via:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe seekers_court_probe
"""
import datetime
import json
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print(
        "REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
        "(the live world must never be opened by a probe)."
    )
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import tick_engine  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def rows(conn, q, p=None):
    return ph.rows(conn, q, p)


def one(conn, q, p=None):
    r = ph.rows(conn, q, p)
    return r[0] if r else None


def loc_of(conn, cid):
    r = rows(
        conn,
        "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
        {"c": cid},
    )
    return r[0][0] if r else None


def sleeps_at(conn, cid):
    r = rows(
        conn,
        "MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(l:LocationNode) RETURN l.id, l.name ORDER BY l.id LIMIT 1",
        {"c": cid},
    )
    return (r[0][0], r[0][1] or "") if r else ("", "")


def opinion_of(conn, a, b):
    r = rows(
        conn,
        "MATCH (:Character {id: $a})-[r:OPINION_OF]->(:Character {id: $b}) RETURN r.score ORDER BY r.score LIMIT 1",
        {"a": a, "b": b},
    )
    return int(r[0][0]) if r and r[0][0] is not None else 0


def set_world_day(conn, day_ord, minutes=600):
    conn.execute(
        "MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
        {"d": datetime.date.fromordinal(int(day_ord)), "t": int(minutes)},
    )


def move_char(conn, locations, cid, lid):
    conn.execute("MATCH (:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": cid, "l": lid},
    )
    locations[cid] = lid


def journeys_of(cid):
    return [j for j in tick_engine._load_journeys() if j.get("char_id") == cid]


def drop_journeys(cid):
    from db.journey_runtime import party_cids, remove_from_party

    kept = []
    for j in tick_engine._load_journeys():
        if j.get("char_id") == cid or (j.get("party") or {}).get("leader") == cid:
            continue
        if j.get("v") == 2 and cid in party_cids(j):
            remove_from_party(j, cid)
        kept.append(j)
    tick_engine._save_journeys(kept)


def arrive(nt, cid, today):
    js = journeys_of(cid)
    if not js:
        return None
    j = js[0]
    drop_journeys(cid)
    nt.on_arrival(nt._conn, j, [], int(today))
    return j


def total_realm_coin(conn):
    from db import econ

    c_row = one(conn, "MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")
    t_row = one(conn, "MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")
    char_gold = int((c_row[0] or 0) if c_row else 0)
    title_gold = int((t_row[0] or 0) if t_row else 0)

    est = econ.load(conn)
    county_gold = 0
    for cobj in (est.get("counties") or {}).values():
        if isinstance(cobj, dict):
            county_gold += int(cobj.get("folk_d") or 0) + int(cobj.get("church_d") or 0)

    till_gold = 0
    for (raw_blob,) in rows(
        conn,
        "MATCH (l:LocationNode) WHERE l.blob CONTAINS '\"till\"' RETURN l.blob ORDER BY l.id",
    ):
        if not raw_blob:
            continue
        try:
            b = json.loads(raw_blob) if isinstance(raw_blob, str) else raw_blob
            if isinstance(b, dict):
                shop = b.get("shop")
                if isinstance(shop, dict):
                    till_gold += int(shop.get("till") or 0)
        except (TypeError, ValueError):
            pass
    return char_gold + title_gold + county_gold + till_gold


def title_gold_of(conn, tid):
    r = one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": tid})
    return int(r[0] or 0) if r else 0


def char_gold_of(conn, cid):
    r = one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})
    return int(r[0] or 0) if r else 0


def county_folk_d(conn, county_id):
    from db import econ

    est = econ.load(conn)
    cobj = (est.get("counties") or {}).get(county_id) or {}
    return int(cobj.get("folk_d") or 0)


def county_food_units(conn, county_id):
    from db import econ, econ_catalog as ec

    if not county_id:
        return 0.0
    est = econ.load(conn)
    cobj = (est.get("counties") or {}).get(county_id)
    if not isinstance(cobj, dict):
        return 0.0
    stock = cobj.get("stock") or {}
    keys = {"grain_sack"} | set(ec.EAT_ORDER)
    return sum(float(stock.get(g, 0.0) or 0.0) for g in keys)


def main():
    work = tempfile.mkdtemp(
        prefix="seekers_court_probe_",
        dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None,
    )
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "seekers_court_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as exc:
        import traceback

        traceback.print_exc()
        check("probe ran without crashing", False, str(exc))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


def run(conn):
    import player_api
    import travel_api
    from db import (
        castle_tier as ct_mod,
        council_engine as ce,
        deeds,
        econ,
        feasts,
        finance_engine as fe,
        household_generator as hg,
        household_roles as hr,
        knights,
        knights_make as km,
        lieges,
        noble_travel as nt,
        offer_eligibility as oe,
        officer_missions as om,
        ruler_ai as ra,
        seekers as sk,
        soul_spend,
        world_doctors,
    )
    from db.travel_routing import RouteEngine

    soul_spend.OFF = True
    locations = ph.wire(conn)
    engine = RouteEngine(conn)
    nt.configure(conn, engine)
    travel_api.configure(conn, engine, set_room=locations.__setitem__, enrich=lambda cid: None)
    player_api.configure(
        conn,
        engine,
        get_room=locations.get,
        set_room=locations.__setitem__,
    )

    if not (econ.load(conn).get("counties") or {}):
        world_doctors._mig_econ_seed(conn)

    sk.GO_HOME_BASE, sk.GO_HOME_OLD, sk.GO_HOME_HOMESICK = 0, (), (-10 ** 6, 0)
    sk.TAKE_ON_PER_100 = 0

    w_ord, w_date = econ.world_date(conn)
    today = int(w_ord) + 5
    set_world_day(conn, today, 600)

    # =========================================================================
    # 1. Setup: pid, player_fort, top_tid, seat_county, and 2 NPC courts
    # =========================================================================
    pid = lieges.player_id(conn)
    st0 = fe._load_state(conn)
    top_tid = str(sk._top_title_of(conn, st0, pid) or "")
    _ps_tid, _ps_county = player_api.primary_seat(conn, pid) if pid else ("", "")
    _sk_pid, player_fort = sk._player_cid_and_fort(conn)
    if not player_fort and pid:
        player_fort = str(
            (knights.seat_fort_of(conn, top_tid, holder_cid=pid) if top_tid else "")
            or hr.fort_of(conn, pid)
            or ""
        )

    check("1a setup: located player, primary seat, and top title", bool(pid and player_fort and top_tid),
          f"pid={pid} fort={player_fort} tid={top_tid}")
    if not (pid and player_fort and top_tid):
        return

    if not hg.is_player_staffed_fort(conn, player_fort):
        hg.ensure_castle_household(conn, player_fort)
    ce.ensure_council(conn, pid, fill_player=True)

    seat_county = str(deeds.county_of_place(conn, player_fort) or _ps_county or "")
    if not seat_county or seat_county not in (econ.load(conn).get("counties") or {}):
        h_info = feasts.house_of(conn, pid)
        est_tmp = econ.load(conn)
        seat_county = str(feasts.seat_county(h_info, est_tmp) or feasts.pay_county(conn, h_info, "", est_tmp) or seat_county)

    check("1b setup: Turn-0 is_player_staffed_fort(conn, player_fort) is True",
          hg.is_player_staffed_fort(conn, player_fort) is True,
          f"fort={player_fort} county={seat_county}")

    npc_courts = []
    seen_forts = {player_fort}
    for r_cid, _rn, _rt in sorted(nt._rulers(), key=lambda r: r[0]):
        if r_cid == pid:
            continue
        f_id = nt._fort_of(r_cid)
        if f_id and f_id not in seen_forts:
            seen_forts.add(f_id)
            npc_courts.append((r_cid, f_id))

    from db import herald as _herald_mod
    try:
        _heralds = set((_herald_mod._map(conn) or {}).values())
    except Exception:
        _heralds = set()

    def free_souls_at(fort_id):
        out = []
        cm = hr._char_map(conn, sorted(hr._fort_resident_ids(conn, fort_id)))
        rulers_here = lieges.rulers_among(conn, list(cm))
        for c_id in sorted(cm):
            c = cm[c_id]
            if c["dead"] or c_id == pid or c_id in rulers_here or c["council_of"] or c["serves_cid"]:
                continue
            if "Player" in c["roles"] or "Household Knight" in c["roles"] or "Herald" in c["roles"]:
                continue
            if c_id in _heralds:        # a seated herald serves already: not a free soul (offer_eligibility refuses him)
                continue
            age = hr._age_on(c["dob"], w_date)
            if age is None or age < 20:
                continue
            out.append(c_id)
        return out

    # Ensure NPC courts are staffed enough to offer free residents
    best_a = None
    best_pool = []
    for lc, lf in npc_courts:
        p = free_souls_at(lf)
        if len(p) > len(best_pool):
            best_a = (lc, lf)
            best_pool = p
    if len(best_pool) < 3 and npc_courts:
        lc0, lf0 = npc_courts[0]
        hg.ensure_castle_household(conn, lf0)
        best_a = (lc0, lf0)
        best_pool = free_souls_at(lf0)

    other_courts = [cf for cf in npc_courts if cf != best_a]
    check("1c setup: located 2 distinct NPC courts (lordA/fortA, lordB/fortB) with free souls",
          bool(best_a and other_courts and len(best_pool) >= 3),
          f"courts={len(npc_courts)} poolA={len(best_pool)}")
    if not (best_a and other_courts and len(best_pool) >= 3):
        return

    lordA, fortA = best_a
    lordB, fortB = other_courts[0]

    # =========================================================================
    # 2. Non-servant auto-refill gate vs servant auto-refill
    # =========================================================================
    # Clear any pending_hires on player_fort so quota comparison is direct.
    p_blob_row = one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.blob", {"id": player_fort})
    p_blob = json.loads(p_blob_row[0]) if p_blob_row and p_blob_row[0] else {}
    if isinstance(p_blob, dict) and p_blob.get("pending_hires"):
        p_blob["pending_hires"] = {}
        conn.execute("MATCH (l:LocationNode {id: $id}) SET l.blob = $b", {"id": player_fort, "b": json.dumps(p_blob)})

    fort_nodes = sorted(knights._fort_node_tree(conn, player_fort))
    tier = max(1, min(5, int(ct_mod.castle_tier(conn, player_fort))))

    def living_role_cids(role_key):
        out = []
        for cid_r, roles_r in rows(
            conn,
            "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
            "WHERE l.id IN $nodes AND coalesce(c.is_dead, false) = false "
            "RETURN DISTINCT c.id, c.roles ORDER BY c.id",
            {"nodes": fort_nodes},
        ):
            if hg.role_key_of(roles_r or []) == role_key:
                out.append(cid_r)
        return out

    # Pick a present non-servant specialist on player_fort (`guard_sergeant` or `physician` preferred).
    spec_key = ""
    spec_cids = []
    for candidate_rk in ("guard_sergeant", "physician", "master_of_horse", "falconer", "armourer", "scribe"):
        found = living_role_cids(candidate_rk)
        if found:
            spec_key = candidate_rk
            spec_cids = found
            break
    if not spec_key:
        for rk in hg.ROLE_CATALOG:
            if rk in hg.PLAYER_REFILL_SERVANT_ROLES or rk in (
                "household_knight", "page", "handmaid", "courtier", "squire", "lady_in_waiting", "nursemaid"
            ):
                continue
            found = living_role_cids(rk)
            if found:
                spec_key = rk
                spec_cids = found
                break

    if spec_cids:
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true", {"id": spec_cids[0]})
    spec_after_remove = len(living_role_cids(spec_key)) if spec_key else 0

    # Unbind pid's page first to test `page_of` does NOT auto-bind an unbound page at player_fort,
    # then mark unbound pages of pid dead to test `ensure_noble_attendants` & `ensure_page` do NOT mint.
    cur_page = hg.page_of(conn, pid)
    if cur_page:
        conn.execute("MATCH (c:Character {id: $id}) SET c.serves_cid = ''", {"id": cur_page})
    page_rebound = hg.page_of(conn, pid)
    check("2a page_of(conn, pid) does NOT auto-bind an unbound page on staffed player_fort",
          page_rebound is None, f"rebound={page_rebound}")
    if cur_page:
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true", {"id": cur_page})

    # Remove household knight(s) so player is strictly below `_player_knight_quota`.
    k_quota = sk._player_knight_quota(conn, player_fort, top_tid)
    player_knights = [
        r[0]
        for r in rows(
            conn,
            "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
            "AND ('Household Knight' IN c.roles) "
            "AND (coalesce(c.serves_cid, '') = $p OR c.home_id IN $nodes) "
            "RETURN c.id ORDER BY c.id",
            {"p": pid, "nodes": fort_nodes},
        )
        if r[0] != pid
    ]
    removed_knights = 0
    for k_cid in player_knights:
        if knights.count_at_fort(conn, player_fort) >= k_quota or removed_knights == 0:
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.is_dead = true, c.serves_cid = '', c.home_id = ''",
                {"id": k_cid},
            )
            removed_knights += 1
        if knights.count_at_fort(conn, player_fort) < k_quota and removed_knights >= 1:
            break
    knights_after_remove = knights.count_at_fort(conn, player_fort)

    # Vacate 1 player council seat (`chancellor`).
    ch_holder = om.seat_holder(conn, pid, "chancellor")
    if ch_holder:
        ce.dismiss_officer(conn, pid, "chancellor", cid=ch_holder, insult=False, grace=False, day=today)

    # Remove 1 servant (`cook`) so cook count sits strictly below Turn-0 quota.
    cook_quota = int(hg.ROLE_CATALOG["cook"]["counts"][tier - 1])
    cooks_initial = living_role_cids("cook")
    removed_cooks = 0
    for ck_cid in cooks_initial:
        if len(living_role_cids("cook")) >= cook_quota or removed_cooks == 0:
            conn.execute("MATCH (c:Character {id: $id}) SET c.is_dead = true", {"id": ck_cid})
            removed_cooks += 1
        if len(living_role_cids("cook")) < cook_quota and removed_cooks >= 1:
            break
    cooks_after_remove = len(living_role_cids("cook"))

    # Run all household & council refill passes.
    hg.ensure_castle_household(conn, player_fort)
    att_made = hg.ensure_noble_attendants(conn, player_fort)
    page_made = hg.ensure_page(conn, player_fort, pid)
    hr.ensure_fort_household_roles(conn, player_fort)
    ce.ensure_council(conn, pid)
    gs_hire = hg.hire_replacement(conn, player_fort, "guard_sergeant", "probe|gs")
    ph_hire = hg.hire_replacement(conn, player_fort, "physician", "probe|ph")
    cook_hire = hg.hire_replacement(conn, player_fort, "cook", "probe|cook")

    cooks_refilled = len(living_role_cids("cook"))
    check("2b servant ('cook') auto-refills via ensure_castle_household and hire_replacement",
          cooks_refilled > cooks_after_remove and cooks_refilled >= cook_quota and cook_hire is not None,
          f"before={cooks_after_remove} after={cooks_refilled} quota={cook_quota} hire={cook_hire}")
    check("2c hire_replacement blocks non-servant specialists ('guard_sergeant', 'physician') on player_fort",
          gs_hire is None and ph_hire is None, f"gs={gs_hire} ph={ph_hire}")
    if spec_key:
        check(f"2d ensure_castle_household does NOT auto-refill player specialist ({spec_key})",
              len(living_role_cids(spec_key)) == spec_after_remove,
              f"expected={spec_after_remove} got={len(living_role_cids(spec_key))}")
    check("2e ensure_noble_attendants and ensure_page do NOT auto-refill player page",
          att_made == 0 and page_made is None and hg.page_of(conn, pid) is None,
          f"att_made={att_made} page_made={page_made} page_of={hg.page_of(conn, pid)}")
    check("2f player household_knight and council seat ('chancellor') do NOT auto-refill",
          knights.count_at_fort(conn, player_fort) == knights_after_remove
          and knights_after_remove < k_quota
          and not om.seat_holder(conn, pid, "chancellor"),
          f"knights={knights.count_at_fort(conn, player_fort)}/{k_quota} chancellor={om.seat_holder(conn, pid, 'chancellor')}")

    # 2026-12-07 (Babies Epic ab1c6ef6): wet_nurse joined PLAYER_REFILL_SERVANT_ROLES (21 roles;
    # hire_replacement converts wet_nurse -> chambermaid just like nursemaid).
    expected_refill_roles = frozenset({
        "cook", "under_cook", "kitchen_boy", "baker", "brewer", "butler",
        "pantler", "groom", "stablemaster", "laundress", "chambermaid",
        "nursemaid", "wet_nurse", "kennelman", "porter", "hall_servant", "chamberlain",
        "musician", "gaoler", "guard", "courier",
    })
    newly_added_hires = {
        rk: hg.hire_replacement(conn, player_fort, rk, f"probe|refill|{rk}")
        for rk in (
            "chamberlain", "musician", "stablemaster", "gaoler",
            "guard", "courier", "under_cook", "kitchen_boy", "nursemaid", "wet_nurse",
        )
    }
    waits_for_player_hires = {
        rk: hg.hire_replacement(conn, player_fort, rk, f"probe|waits|{rk}")
        for rk in ("tutor", "jester", "huntsman", "falconer", "physician", "guard_sergeant")
    }
    check("2g PLAYER_REFILL_SERVANT_ROLES matches the 21 binding auto-refill roles and blocks tutor/jester/huntsman/falconer",
          hg.PLAYER_REFILL_SERVANT_ROLES == expected_refill_roles
          and hg.ROLE_SYNONYMS.get("cupbearer") == "butler"
          and all(cid_h is not None for cid_h in newly_added_hires.values())
          and all(cid_w is None for cid_w in waits_for_player_hires.values()),
          f"roles={sorted(hg.PLAYER_REFILL_SERVANT_ROLES)} hires={newly_added_hires} waits={waits_for_player_hires}")

    # =========================================================================
    # 3. Routing to the player's court & Fog-of-War when away
    # =========================================================================
    all_hosts = sorted({r[0] for r in nt._rulers()} | {pid})

    def set_pays(pay_hosts):
        s = fe._load_state(conn)
        rulers = s.setdefault("ruler_ai", {}).setdefault("rulers", {})
        s["arrears"] = {}
        s["wage_arrears"] = {}
        s["retrenched"] = {}
        for h in all_hosts:
            tid = sk._top_title_of(conn, s, h)
            if not tid:
                continue
            rm = rulers.setdefault(tid, {})
            rm["holder"] = h
            rm["under_m"] = 0 if h in pay_hosts else 1
        fe._save_state(conn, s)

    # Fund player treasury so player `court_pays` is True and hiring fee is covered.
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g", {"t": top_tid, "g": 5000})
    set_pays({pid})

    K, M, T = best_pool[0], best_pool[1], best_pool[2]

    # Configure K as a knight departing lordA, and M as a former NPC household commoner
    # carrying stale 'Household' + 'Chamberlain' + serves_cid = lordA before departure.
    for cand_cid in (K, M, T):
        drop_journeys(cand_cid)
        # Kuzu refuses an undirected DELETE: one directed delete each way.
        conn.execute(
            "MATCH (:Character {id: $a})-[r:HAS_MET]->(:Character {id: $b}) DELETE r",
            {"a": pid, "b": cand_cid},
        )
        conn.execute(
            "MATCH (:Character {id: $b})-[r:HAS_MET]->(:Character {id: $a}) DELETE r",
            {"a": pid, "b": cand_cid},
        )
        conn.execute(
            "MATCH (:Character {id: $a})-[r:KNOWS_NAME]->(:Character {id: $b}) DELETE r",
            {"a": pid, "b": cand_cid},
        )
        conn.execute(
            "MATCH (:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r",
            {"c": cand_cid},
        )
        for _q in (
            "MATCH (:Character {id: $c})-[r:MARRIED_TO]->(:Character) DELETE r",
            "MATCH (:Character)-[r:MARRIED_TO]->(:Character {id: $c}) DELETE r",
            "MATCH (:Character {id: $c})-[r:CONCUBINE_OF]->(:Character) DELETE r",
            "MATCH (:Character)-[r:CONCUBINE_OF]->(:Character {id: $c}) DELETE r",
        ):
            conn.execute(_q, {"c": cand_cid})

    conn.execute(
        "MATCH (c:Character {id: $c}) "
        "SET c.gender = 'Male', c.dob = $dob, c.is_noble = true, c.is_dead = false, "
        "c.is_placeholder = false, c.roles = $roles, c.serves_cid = $s, c.council_of = ''",
        {
            "c": K,
            "dob": datetime.date(1038, 3, 15),
            "roles": ["Resident", "Household", "Knight", "Household Knight"],
            "s": lordA,
        },
    )
    move_char(conn, locations, K, fortA)

    conn.execute(
        "MATCH (c:Character {id: $c}) "
        "SET c.gender = 'Female', c.dob = $dob, c.is_noble = false, c.is_dead = false, "
        "c.is_placeholder = false, c.roles = $roles, c.serves_cid = $s, c.council_of = ''",
        {
            "c": M,
            "dob": datetime.date(1042, 5, 10),
            "roles": ["Resident", "Household", "Chamberlain"],
            "s": lordA,
        },
    )
    move_char(conn, locations, M, fortA)

    # Ensure player fort has an eligible SERVICE_TITLES opening for M ('Keeper of the linen')
    # as well as the vacant 'chancellor' council seat.
    for (kl_cid,) in rows(
        conn,
        "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
        "WHERE l.id IN $nodes AND 'Keeper of the linen' IN c.roles "
        "RETURN DISTINCT c.id ORDER BY c.id",
        {"nodes": fort_nodes},
    ):
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": kl_cid})

    # Place pid AWAY at fortB before K and M depart/arrive.
    drop_journeys(pid)
    move_char(conn, locations, pid, fortB)

    def rec_of(cid):
        return ((fe._load_state(conn).get(sk.STORE_KEY) or {}).get(cid)) or {}

    depart_day = today + 2
    set_world_day(conn, depart_day, 600)
    s_dep = fe._load_state(conn)
    sk.leave_service(conn, s_dep, K, lordA, "deserted", depart_day - 1)
    sk.leave_service(conn, s_dep, M, lordA, "retrenched", depart_day - 1)
    fe._save_state(conn, s_dep)

    sk.daily(conn, depart_day, nt)
    js_k = journeys_of(K)
    js_m = journeys_of(M)
    check("3a knight seeker K routes to player_fort when player pays and has an open knight slot",
          len(js_k) == 1 and js_k[0].get("to") == player_fort
          and (js_k[0].get("visit") or {}).get("reason") == sk.SEEK_REASON,
          str(js_k))
    check("3b former NPC household commoner M routes to player_fort",
          len(js_m) == 1 and js_m[0].get("to") == player_fort
          and (js_m[0].get("visit") or {}).get("reason") == sk.SEEK_REASON,
          str(js_m))

    m_row_dep = one(
        conn,
        "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.serves_cid, '')",
        {"c": M},
    )
    m_roles_dep = list((m_row_dep[0] or []) if m_row_dep else [])
    m_serves_dep = str((m_row_dep[1] or "") if m_row_dep else "")
    check("3c M's stale 'Household' / post tags and serves_cid are stripped on departure",
          "Household" not in m_roles_dep and "Chamberlain" not in m_roles_dep and m_serves_dep == "",
          f"roles={m_roles_dep} serves={m_serves_dep}")

    arrive_day = depart_day + 2
    set_world_day(conn, arrive_day, 600)
    arrive(nt, K, arrive_day)
    arrive(nt, M, arrive_day)
    sk.daily(conn, arrive_day, nt)

    check("3d K and M are lodged as seek_service visitors at player_fort",
          (sk.seek_row(conn, K) or {}).get("dest") == player_fort
          and (sk.seek_row(conn, M) or {}).get("dest") == player_fort,
          f"K={sk.seek_row(conn, K)} M={sk.seek_row(conn, M)}")

    oe_m_away = oe.one(conn, pid, M, "household_service", today=arrive_day)
    elig_roles_m, elig_why_m = hr.eligible_service_roles(
        conn, player_fort, M, current_date=datetime.date.fromordinal(arrive_day)
    )
    check("3e eligible_service_roles accepts M at player_fort (not rejected as 'already in your household')",
          bool(elig_roles_m) and "already" not in str(oe_m_away.get("reason") or "").lower(),
          f"oe_away={oe_m_away} roles={elig_roles_m} why={elig_why_m}")

    # Fog-of-war check while pid is still away at fortB with word undelivered:
    knows_k_away = sk.lord_knows_seeker_at_court(conn, pid, K, today=arrive_day)
    knows_m_away = sk.lord_knows_seeker_at_court(conn, pid, M, today=arrive_day)
    cards_away = km.knight_matters(conn, pid, arrive_day)
    dossier_m_away = player_api._character_dossier_impl(M)
    check("3f fog-of-war while pid is away and word is undelivered: no knight_offer:{K} and no seeking_service leak",
          not knows_k_away
          and not knows_m_away
          and not any(c.get("id") == f"knight_offer:{K}" for c in cards_away)
          and "seeking_service" not in dossier_m_away,
          f"knowsK={knows_k_away} knowsM={knows_m_away} cards={[c.get('id') for c in cards_away]} "
          f"dossier_ss={dossier_m_away.get('seeking_service')}")

    # Deliver word for K while pid is STILL away at fortB.
    delivered_k = False
    for ev_id, raw_det in rows(
        conn,
        "MATCH (e:EventNode) WHERE e.detail CONTAINS $cid RETURN e.id, e.detail ORDER BY e.id",
        {"cid": K},
    ):
        if not raw_det:
            continue
        try:
            det = json.loads(raw_det)
        except (TypeError, ValueError):
            continue
        w = det.get("word") if isinstance(det, dict) else None
        if isinstance(w, dict) and K in (w.get("subjects") or []):
            w["state"] = "delivered"
            det["news_at"] = max(int(det.get("news_at") or 0), arrive_day * 1440 + 600)
            conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d", {"id": ev_id, "d": json.dumps(det)})
            delivered_k = True
            break
    if not delivered_k:
        from db import word as word_mod

        ev_k = word_mod.send_word(
            conn,
            facts=[f"[[c:{K}]] has arrived seeking service."],
            subjects=[K],
            origin_id=player_fort,
            scope=word_mod.HOUSEHOLD,
            kind="visitor_arrived",
            at_minute=arrive_day * 1440 + 600,
        )
        if ev_k:
            raw_ev = one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev_k})
            det = json.loads(raw_ev[0]) if raw_ev and raw_ev[0] else {}
            if isinstance(det.get("word"), dict):
                det["word"]["state"] = "delivered"
                det["news_at"] = max(int(det.get("news_at") or 0), arrive_day * 1440 + 600)
                conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d", {"id": ev_k, "d": json.dumps(det)})

    expected_fee = km.hedge_knight_fee_for(conn, pid, K)
    knows_k_word = sk.lord_knows_seeker_at_court(conn, pid, K, today=arrive_day)
    cards_after_word = km.knight_matters(conn, pid, arrive_day)
    k_card = next((c for c in cards_after_word if c.get("id") == f"knight_offer:{K}"), None)
    check("3g delivered word latches lord_knows_seeker_at_court(K) and opens knight_offer:{K} at hedge_knight_fee_for",
          knows_k_word and k_card is not None and int(k_card.get("fee") or -1) == expected_fee,
          f"knows={knows_k_word} card={k_card} expected_fee={expected_fee}")

    # Crossing the outer gate on return from away does NOT omnisciently latch M before hall cry / steward word.
    from db import arrivals as arr_mod

    move_char(conn, locations, pid, player_fort)
    knows_m_gate = sk.lord_knows_seeker_at_court(conn, pid, M, today=arrive_day)
    check("3h_gate crossing outer gate on return from away does NOT omnisciently latch waiting seeker M",
          not knows_m_gate,
          f"knowsM_gate={knows_m_gate}")

    # Entering the Great Hall awake sounds the arrival cry and latches M.
    _keep_id, great_hall_id = arr_mod.ensure_host_castle_interior(conn, player_fort)
    move_char(conn, locations, pid, great_hall_id or player_fort)
    if great_hall_id:
        arr_mod.on_hall_entry(conn, pid, great_hall_id, arrive_day * 1440 + 600)
    knows_m_home = sk.lord_knows_seeker_at_court(conn, pid, M, today=arrive_day)
    oe_m_home = oe.one(conn, pid, M, "household_service", today=arrive_day)
    cands_ch = ce.appoint_candidates(conn, pid, "chancellor", day=arrive_day, cap=10 ** 6).get("candidates") or []
    m_cand = next((c for c in cands_ch if c.get("cid") == M), None)
    dossier_m_home = player_api._character_dossier_impl(M)
    check("3h pid entering the Great Hall awake latches M, accepts M in offer_eligibility, and flags seeking_service on appoint_candidates and dossier",
          knows_m_home
          and bool(oe_m_home.get("ok"))
          and m_cand is not None
          and m_cand.get("seeking_service") is True
          and dossier_m_home.get("seeking_service") is True
          and isinstance(dossier_m_home.get("seeker_court"), dict)
          and dossier_m_home["seeker_court"].get("can_hire") is True,
          f"knowsM={knows_m_home} oe={oe_m_home} cand={m_cand} dossier_sc={dossier_m_home.get('seeker_court')}")

    # =========================================================================
    # 4. Refusal -> Guest-Right Grant -> Table Cost Conservation -> Change-of-Mind Hire
    # =========================================================================
    coin_before = total_realm_coin(conn)
    food_before = county_food_units(conn, seat_county)
    t_gold_before_grant = title_gold_of(conn, top_tid)
    folk_before_grant = county_folk_d(conn, seat_county)

    ref_res = km.send_off_hedge_knight(conn, pid, K, arrive_day)
    cards_asking = km.knight_matters(conn, pid, arrive_day)
    gr_card = next((c for c in cards_asking if c.get("id") == f"knight_guest_right:{K}"), None)
    check("4a send_off_hedge_knight keeps K at player_fort in asking_guest_right, opens knight_guest_right:{K}, plea==''",
          bool(ref_res.get("ok"))
          and ref_res.get("asking_guest_right") is True
          and ref_res.get("plea") == ""
          and knights.fort_of_node(conn, loc_of(conn, K)) == player_fort
          and sk.seek_row(conn, K) is not None
          and rec_of(K).get("offer_state") == "asking_guest_right"
          and gr_card is not None,
          f"res={ref_res} loc={loc_of(conn, K)} rec={rec_of(K)} gr_card={gr_card}")

    act_grant = (
        km.act_matter(conn, pid, gr_card, "grant", {}, arrive_day)
        if gr_card is not None
        else {"ok": False, "reason": "no gr_card"}
    )
    bed_id, bed_name = sleeps_at(conn, K)
    coin_after_grant = total_realm_coin(conn)
    food_after = county_food_units(conn, seat_county)
    t_gold_after_grant = title_gold_of(conn, top_tid)
    folk_after_grant = county_folk_d(conn, seat_county)

    food_delta = round(food_before - food_after, 4)
    board_paid = t_gold_before_grant - t_gold_after_grant
    folk_gained = folk_after_grant - folk_before_grant
    cost_ok = (abs(food_delta - sk.GUEST_RIGHT_FOOD_UNITS) < 1e-3 and board_paid == 0) or (
        food_delta < sk.GUEST_RIGHT_FOOD_UNITS
        and board_paid == sk.GUEST_RIGHT_BOARD_D
        and folk_gained == sk.GUEST_RIGHT_BOARD_D
    )

    check("4b granting guest-right assigns keep bed, sets until_day == today + 2, conserves table cost & realm coin",
          bool(act_grant.get("ok"))
          and rec_of(K).get("offer_state") == "guest_right"
          and int(rec_of(K).get("guest_right_until_day") or 0) == arrive_day + sk.GUEST_RIGHT_DAYS
          and bool(bed_id)
          and knights.fort_of_node(conn, bed_id) == player_fort
          and cost_ok
          and coin_after_grant == coin_before,
          f"act={act_grant} bed=({bed_id},{bed_name}) rec={rec_of(K)} food_delta={food_delta} "
          f"board_paid={board_paid} folk_gained={folk_gained} coin={coin_before}->{coin_after_grant}")

    # Change of mind on arrive_day + 1: knight_offer:{K} reappears open at the exact same fee.
    hire_day = arrive_day + 1
    set_world_day(conn, hire_day, 600)
    sk.daily(conn, hire_day, nt)
    cards_gr = km.knight_matters(conn, pid, hire_day)
    reopened_k = next((c for c in cards_gr if c.get("id") == f"knight_offer:{K}"), None)
    check("4c while under guest-right, knight_offer:{K} reappears open on the exact same fee",
          reopened_k is not None and int(reopened_k.get("fee") or -1) == expected_fee,
          f"card={reopened_k} expected_fee={expected_fee}")

    t_gold_pre_hire = title_gold_of(conn, top_tid)
    k_gold_pre_hire = char_gold_of(conn, K)
    hire_res = km.take_hedge_knight(conn, pid, K, hire_day)
    t_gold_post_hire = title_gold_of(conn, top_tid)
    k_gold_post_hire = char_gold_of(conn, K)
    k_roles_after = (one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": K}) or [[]])[0] or []
    coin_after_hire = total_realm_coin(conn)

    check("4d change-of-mind take_hedge_knight swears K, transfers fee top_tid -> K, resolves seeker, conserves coin",
          bool(hire_res.get("ok"))
          and "Household Knight" in k_roles_after
          and (t_gold_pre_hire - t_gold_post_hire) == expected_fee
          and (k_gold_post_hire - k_gold_pre_hire) == expected_fee
          and coin_after_hire == coin_before
          and sk.seek_row(conn, K) is None
          and rec_of(K).get("resolved") is True,
          f"hire={hire_res} roles={k_roles_after} t_delta={t_gold_pre_hire - t_gold_post_hire} "
          f"k_delta={k_gold_post_hire - k_gold_pre_hire} fee={expected_fee} coin={coin_before}->{coin_after_hire} "
          f"seek_row={sk.seek_row(conn, K)} rec={rec_of(K)}")

    # =========================================================================
    # 5. Guest-Right Expiry -> Rides to Next Court
    # =========================================================================
    ce.ensure_council(conn, lordB)
    kin_b = ra._ruler_kin_ids(conn, lordB)
    vacated_b = False
    for seat_b in ra.COUNCIL_LAY_SEATS:
        hb = om.seat_holder(conn, lordB, seat_b)
        if not hb:
            vacated_b = True
            break
        if hb not in kin_b:
            ce.dismiss_officer(conn, lordB, seat_b, cid=hb, insult=False, grace=False, day=hire_day)
            vacated_b = True
            break
    set_pays({pid, lordB})
    check("5a setup: lordB pays and holds an open lay council seat", vacated_b, f"lordB={lordB}")

    d0 = hire_day
    ref_m = sk.refuse_seeker(conn, pid, M, day=d0)
    gr_m = sk.answer_guest_right(conn, pid, M, grant=True, day=d0)
    check("5b M refused and granted guest-right until d0 + 2",
          bool(ref_m.get("ok")) and bool(gr_m.get("ok")) and int(gr_m.get("until_day") or 0) == d0 + 2,
          f"ref={ref_m} gr={gr_m}")

    set_world_day(conn, d0 + 1, 600)
    sk.daily(conn, d0 + 1, nt)
    info_m_d1 = sk.seeking_service_info(conn, M, viewer_cid=pid) or {}
    check("5c on d0 + 1 M still lodges at player_fort and remains hireable (can_hire == True)",
          (sk.seek_row(conn, M) or {}).get("dest") == player_fort and info_m_d1.get("can_hire") is True,
          f"row={sk.seek_row(conn, M)} info={info_m_d1}")

    set_world_day(conn, d0 + 2, 600)
    sk.daily(conn, d0 + 2, nt)
    js_m_next = journeys_of(M)
    row_m_d2 = sk.seek_row(conn, M)
    rode_to_b = (
        len(js_m_next) == 1
        and js_m_next[0].get("kind") == "npc_visit"
        and js_m_next[0].get("to") == fortB
        and (js_m_next[0].get("visit") or {}).get("reason") == sk.SEEK_REASON
        and row_m_d2 is None
    ) or (not js_m_next and (row_m_d2 or {}).get("dest") == fortB)
    check("5d on d0 + 2 guest-right expires and M rides on to fortB (not waiting 90 days)",
          rode_to_b,
          f"js={js_m_next} row={row_m_d2} rec={rec_of(M)}")

    # =========================================================================
    # 6. Refusal -> Turn Out -> Opinion Drop + Hospitality "slight" Deed + The Word
    # =========================================================================
    conn.execute(
        "MATCH (c:Character {id: $c}) "
        "SET c.gender = 'Male', c.dob = $dob, c.is_noble = false, c.is_dead = false, "
        "c.is_placeholder = false, c.roles = $roles, c.serves_cid = '', c.council_of = ''",
        {"c": T, "dob": datetime.date(1040, 7, 20), "roles": ["Resident"]},
    )
    # Clear any old KNOWS_DEED edges on T so CARRIER_DEEDS is not crowded by Turn-0 deeds.
    conn.execute("MATCH (:Character {id: $c})-[r:KNOWS_DEED]->(:Deed) DELETE r", {"c": T})
    move_char(conn, locations, T, fortA)

    # Ensure fortB has at least one living adult non-placeholder resident off the road to hear the Word.
    fortB_nodes = sorted(knights._fort_node_tree(conn, fortB))
    lb_dob = one(conn, "MATCH (c:Character {id: $c}) RETURN c.dob", {"c": lordB})
    lb_age = hr._age_on(lb_dob[0], w_date) if (lb_dob and lb_dob[0]) else None
    conn.execute(
        "MATCH (c:Character {id: $c}) SET c.is_placeholder = false, c.is_dead = false, c.dob = $dob",
        {"c": lordB, "dob": (lb_dob[0] if (lb_age is not None and lb_age >= 20) else datetime.date(1030, 1, 1))},
    )
    conn.execute("MATCH (:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r", {"c": lordB})
    if loc_of(conn, lordB) not in set(fortB_nodes):
        move_char(conn, locations, lordB, fortB)
    drop_journeys(lordB)

    # Route T to player_fort first (with only pid paying).
    set_pays({pid})
    t_dep = d0 + 3
    set_world_day(conn, t_dep, 600)
    s_t = fe._load_state(conn)
    sk.leave_service(conn, s_t, T, lordA, "retrenched", t_dep - 1)
    fe._save_state(conn, s_t)
    sk.daily(conn, t_dep, nt)

    t_arr = t_dep + 2
    set_world_day(conn, t_arr, 600)
    if great_hall_id:
        move_char(conn, locations, pid, great_hall_id)
    arrive(nt, T, t_arr)
    sk.daily(conn, t_arr, nt)
    knows_t = sk.lord_knows_seeker_at_court(conn, pid, T, today=t_arr)
    check("6a third seeker T lodges at player_fort and is known to pid via heard hall cry",
          (sk.seek_row(conn, T) or {}).get("dest") == player_fort and knows_t,
          f"row={sk.seek_row(conn, T)} knows={knows_t}")

    # Open lordB as paying so T has a next court when turned out.
    if not any(not om.seat_holder(conn, lordB, s) for s in ra.COUNCIL_LAY_SEATS):
        for seat_b in ra.COUNCIL_LAY_SEATS:
            hb = om.seat_holder(conn, lordB, seat_b)
            if hb and hb not in kin_b:
                ce.dismiss_officer(conn, lordB, seat_b, cid=hb, insult=False, grace=False, day=t_arr)
                break
    set_pays({pid, lordB})

    op_before = opinion_of(conn, T, pid)
    ref_t = sk.refuse_seeker(conn, pid, T, day=t_arr)
    out_t = sk.answer_guest_right(conn, pid, T, grant=False, day=t_arr)
    op_after = opinion_of(conn, T, pid)
    slight_did = str(out_t.get("deed_id") or "")

    check("6b turning T out drops OPINION_OF(T -> pid) by at least 12",
          bool(ref_t.get("ok")) and bool(out_t.get("ok")) and (op_before - op_after) >= 12,
          f"op={op_before}->{op_after} ref={ref_t} out={out_t}")

    d_row = one(conn, "MATCH (d:Deed {id: $d}) RETURN d.kind, d.facts", {"d": slight_did}) if slight_did else None
    inv_roles = (
        {
            c_id: r_role
            for c_id, r_role in rows(
                conn,
                "MATCH (c:Character)-[r:INVOLVED_IN]->(:Deed {id: $d}) RETURN c.id, r.role ORDER BY c.id",
                {"d": slight_did},
            )
        }
        if slight_did
        else {}
    )
    t_knows = bool(
        slight_did
        and one(
            conn,
            "MATCH (:Character {id: $c})-[:KNOWS_DEED]->(:Deed {id: $d}) RETURN 1 ORDER BY 1 LIMIT 1",
            {"c": T, "d": slight_did},
        )
    )
    check("6c public 'slight' deed minted (pid actor, T 'offended') and known to T",
          bool(d_row and d_row[0] == "slight")
          and inv_roles.get(pid) == "actor"
          and inv_roles.get(T) == "offended"
          and t_knows,
          f"did={slight_did} d_row={d_row} roles={inv_roles} t_knows={t_knows}")

    js_t = journeys_of(T)
    t_departed_to_b = (
        len(js_t) == 1 and js_t[0].get("to") == fortB and sk.seek_row(conn, T) is None
    ) or (not js_t and (sk.seek_row(conn, T) or {}).get("dest") == fortB)
    check("6d turned-out seeker T immediately takes the road to fortB",
          t_departed_to_b,
          f"js={js_t} row={sk.seek_row(conn, T)} rec={rec_of(T)}")

    t_b_arr = t_arr + 2
    set_world_day(conn, t_b_arr, 600)
    if js_t:
        arrive(nt, T, t_b_arr)
    # on_visitor_arrival -> ensure_host_castle_interior lazily materializes fortB's
    # keep Structure + Rooms and assign_castle_rooms re-homes fortB's residents
    # from bare fortB into the new keep, so refresh fortB_nodes after arrival.
    fortB_nodes = sorted(knights._fort_node_tree(conn, fortB))
    if slight_did and fortB_nodes:
        at_b = {
            r[0]
            for r in rows(
                conn,
                "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                "WHERE l.id IN $nodes RETURN c.id ORDER BY c.id",
                {"nodes": fortB_nodes},
            )
            if r[0]
        }
        know_slight = {
            r[0]
            for r in rows(
                conn,
                "MATCH (c:Character)-[:KNOWS_DEED]->(:Deed {id: $d}) "
                "RETURN c.id ORDER BY c.id",
                {"d": slight_did},
            )
            if r[0]
        }
        hearers_at_b = sorted((at_b & know_slight) - {T, pid})
    else:
        hearers_at_b = []
    check("6e on arrival at fortB, word_spread.carry teaches the 'slight' deed to at least one resident of fortB",
          len(hearers_at_b) >= 1,
          f"hearers_at_b={hearers_at_b}")

    # =========================================================================
    # 7. Speed-of-Word Non-Omniscience (Asleep at Night / Cell / Closed Room)
    #    & Immediate Seeker Resolution on herald.seat -> seekers.taken_on
    # =========================================================================
    from db import herald as herald_mod, name_knowledge as nk_mod

    used_cids = {K, M, T, pid, lordA, lordB}
    extra_pool = list(
        dict.fromkeys(
            c
            for c in (best_pool[3:] + free_souls_at(fortA) + free_souls_at(fortB))
            if c not in used_cids
        )
    )
    if len(extra_pool) < 2:
        hg.ensure_castle_household(conn, fortB)
        for _lc, lf_extra in npc_courts:
            for c in free_souls_at(lf_extra):
                if c not in used_cids and c not in extra_pool:
                    extra_pool.append(c)
            if len(extra_pool) >= 2:
                break

    check("7a_setup two additional free souls located for night/cell and herald.seat checks",
          len(extra_pool) >= 2,
          f"extra={len(extra_pool)}")
    if len(extra_pool) >= 2:
        S_night, S_herald = extra_pool[0], extra_pool[1]
        for cand_cid in (S_night, S_herald):
            drop_journeys(cand_cid)
            conn.execute(
                "MATCH (:Character {id: $a})-[r:HAS_MET]->(:Character {id: $b}) DELETE r",
                {"a": pid, "b": cand_cid},
            )
            conn.execute(
                "MATCH (:Character {id: $b})-[r:HAS_MET]->(:Character {id: $a}) DELETE r",
                {"a": pid, "b": cand_cid},
            )
            conn.execute(
                "MATCH (:Character {id: $a})-[r:KNOWS_NAME]->(:Character {id: $b}) DELETE r",
                {"a": pid, "b": cand_cid},
            )
            conn.execute(
                "MATCH (:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r",
                {"c": cand_cid},
            )

        # Ensure player_fort has an open knight slot again after 4d hired K.
        if knights.count_at_fort(conn, player_fort) >= k_quota:
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.is_dead = true, c.serves_cid = '', c.home_id = ''",
                {"id": K},
            )

        # Pre-seed Turn-0 noble KNOWS_NAME and a prior HAS_MET on S_night to verify neither leaks at night / across rooms.
        conn.execute(
            "MATCH (c:Character {id: $c}) "
            "SET c.gender = 'Male', c.dob = $dob, c.is_noble = true, c.is_dead = false, "
            "c.is_placeholder = false, c.roles = $roles, c.serves_cid = $s, c.council_of = ''",
            {
                "c": S_night,
                "dob": datetime.date(1039, 4, 12),
                "roles": ["Resident", "Household", "Knight", "Household Knight"],
                "s": lordA,
            },
        )
        move_char(conn, locations, S_night, fortA)
        nk_mod.ensure_knows_name(conn, pid, S_night, "seeded", 0)
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:HAS_MET]->(b)",
            {"a": pid, "b": S_night},
        )

        # Pick a private room (bedchamber / non-hall room) inside player_fort for pid.
        fort_nodes_now = sorted(knights._fort_node_tree(conn, player_fort))
        pid_bed, _pid_bed_name = sleeps_at(conn, pid)
        private_room = pid_bed if (pid_bed and pid_bed != great_hall_id) else ""
        if not private_room:
            for (rm_id,) in rows(
                conn,
                "MATCH (r:LocationNode) WHERE r.id IN $nodes AND r.type = 'Room' RETURN r.id ORDER BY r.id",
                {"nodes": fort_nodes_now},
            ):
                if rm_id and rm_id != great_hall_id:
                    private_room = rm_id
                    break
        private_room = private_room or player_fort

        set_pays({pid})
        night_dep = t_b_arr + 1
        set_world_day(conn, night_dep, 600)
        s_nd = fe._load_state(conn)
        sk.leave_service(conn, s_nd, S_night, lordA, "deserted", night_dep - 1)
        fe._save_state(conn, s_nd)
        sk.daily(conn, night_dep, nt)

        night_arr = night_dep + 2
        move_char(conn, locations, pid, private_room)
        set_world_day(conn, night_arr, 23 * 60)  # 23:00 night
        arrive(nt, S_night, night_arr)

        knows_asleep = sk.lord_knows_seeker_at_court(conn, pid, S_night)
        cards_asleep = km.knight_matters(conn, pid, night_arr)
        check("7a seeker arriving at 23:00 while lord sleeps in castle stays unknown and leaks no knight_offer card",
              (sk.seek_row(conn, S_night) or {}).get("dest") == player_fort
              and not knows_asleep
              and not rec_of(S_night).get("lord_told")
              and not any(c.get("id") == f"knight_offer:{S_night}" for c in cards_asleep),
              f"row={sk.seek_row(conn, S_night)} knows={knows_asleep} rec={rec_of(S_night)} "
              f"cards={[c.get('id') for c in cards_asleep]}")

        # Morning: captive lord (PRISONER_OF) still cannot hear/latch, then waking hall entry latches S_night.
        morn_day = night_arr + 1
        set_world_day(conn, morn_day, 600)
        conn.execute(
            "MATCH (c:Character {id: $p}), (t:TitleNode {id: $t}) "
            "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 0}]->(t)",
            {"p": pid, "t": top_tid, "d": int(morn_day)},
        )
        try:
            knows_captive = sk.lord_knows_seeker_at_court(conn, pid, S_night)
        finally:
            conn.execute("MATCH (:Character {id: $p})-[r:PRISONER_OF]->(:TitleNode) DELETE r", {"p": pid})

        if great_hall_id:
            move_char(conn, locations, pid, great_hall_id)
            arr_mod.on_hall_entry(conn, pid, great_hall_id, morn_day * 1440 + 600)
        knows_morn = sk.lord_knows_seeker_at_court(conn, pid, S_night)
        cards_morn = km.knight_matters(conn, pid, morn_day)
        check("7b captive/celled lord stays blocked; waking Great Hall entry cries and latches S_night + knight_offer",
              not knows_captive
              and knows_morn
              and any(c.get("id") == f"knight_offer:{S_night}" for c in cards_morn),
              f"captive={knows_captive} morn={knows_morn} cards={[c.get('id') for c in cards_morn]}")

        # Fix 3: herald.seat -> seekers.taken_on resolves finance_state['seekers'][cid] immediately before midnight.
        conn.execute(
            "MATCH (c:Character {id: $c}) "
            "SET c.gender = 'Male', c.dob = $dob, c.is_noble = false, c.is_dead = false, "
            "c.is_placeholder = false, c.roles = $roles, c.serves_cid = $s, c.council_of = ''",
            {
                "c": S_herald,
                "dob": datetime.date(1037, 9, 5),
                "roles": ["Resident", "Household", "Courtier"],
                "s": lordA,
            },
        )
        s_hs = fe._load_state(conn)
        sk.leave_service(conn, s_hs, S_herald, lordA, "retrenched", morn_day - 1)
        fe._save_state(conn, s_hs)
        move_char(conn, locations, S_herald, great_hall_id or player_fort)
        cur_visits = [v for v in sk._load_visits(conn) if not (sk.is_seek_visit(v) and v.get("leader") == S_herald)]
        cur_visits.append(
            {
                "id": f"nv_probe_herald_{S_herald}",
                "reason": sk.SEEK_REASON,
                "dest": player_fort,
                "host": pid,
                "leader": S_herald,
                "arrive_day": int(morn_day),
                "depart_day": int(morn_day + sk.SEASON_DAYS),
            }
        )
        sk._save_visits(conn, cur_visits)
        active_before_seat = sk.is_active_seeker(conn, S_herald)
        seated_herald = herald_mod.seat(conn, pid, S_herald)
        rec_after_seat = rec_of(S_herald)
        check("7c herald.seat -> seekers.taken_on resolves finance_state['seekers'][cid] immediately without waiting for midnight",
              active_before_seat is True
              and bool(seated_herald)
              and sk.seek_row(conn, S_herald) is None
              and rec_after_seat.get("resolved") is True
              and rec_after_seat.get("how") == "taken"
              and sk.is_active_seeker(conn, S_herald) is False,
              f"before={active_before_seat} seated={seated_herald} row={sk.seek_row(conn, S_herald)} "
              f"rec={rec_after_seat} active_after={sk.is_active_seeker(conn, S_herald)}")


if __name__ == "__main__":
    sys.exit(main())
