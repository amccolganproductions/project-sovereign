"""
Headless swearing & coronation harness (Epic A, The Heir — Phase H3 / A9).

Asserts the swearing and coronation invariants on any world copy:
  1. PLAYER SUCCESSION & DAILY — a player succession leaves a pending ceremony
     EventNode ('swearing', or 'coronation' when the heir's top tier is
     King/Emperor); swearing.daily(conn, d) schedules it in the seat's great
     hall at 10:00 once the heir stands at his seat, and never while he is
     away or held captive.
  2. ROSTER PRECEDENCE & COUNCIL — swearing.roster(conn, ev) is ordered by
     precedence (vassals first by tier, then council/household officers by
     council precedence, then household knights), capped at SWEAR_CAP, and
     includes the council officers of the seat.
  3. VERDICT DETERMINISM & WEIGHTS — swearing.verdict(conn, ev, cid) is
     deterministic (returns the same answer twice and stores it on the event)
     and returns one of sworn/grudging/delay/refused with reason tags; a soul
     with CLAIM_ON one of the lord's titles and IS_RIVAL is far likelier to
     refuse than a Loyal soul, and a Loyal soul never refuses.
  4. APPLY_OATH — sworn and grudging oaths mint life_deeds' oath_of_fealty
     once (calling apply_oath twice mints one deed); a refused oath mints a
     refused_fealty deed and an IS_RIVAL edge from the refuser to the lord;
     idempotent.
  5. ANSWER — 'seize' on a refuser puts him in the dungeon (dungeon.edge_of
     is set); 'raise' on a refuser is refused; idempotent.
  6. CLOSE — swearing.close resolves the rest of the roster headless, records
     homage to the lord's own liege when he has one, records a 'crowned' deed
     for a coronation, and closes a lapsed ceremony when mechanical=True.
  7. NPC SUCCESSION — killing an NPC ruler with an heir resolves
     swearing.on_succession headless (mints deeds for his notables) without
     creating any ceremony EventNode for the player.
  8. SWEARING PROMPTS — swearing_prompts.oath_directive returns a non-empty
     string naming the verdict for each of the four verdicts and contains no
     double-quoted speech.

Run through the probe runner (which hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe swearing_probe
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

import move_engine  # noqa: E402
import swearing_prompts  # noqa: E402
import tick_engine  # noqa: E402
from db import council_engine  # noqa: E402
from db import death_engine as dth  # noqa: E402
from db import deeds  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import dungeon  # noqa: E402
from db import heir  # noqa: E402
from db import heir_travel  # noqa: E402
from db import knights  # noqa: E402
from db import lieges  # noqa: E402
from db import swearing  # noqa: E402
from db import valet_engine  # noqa: E402
from db import war_engine  # noqa: E402
from db import world_paths  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

DB_PATH = world_paths.db_file()

PASS, FAIL = 0, 0

P = "probe_swear_"


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok   {label}")
    else:
        FAIL += 1
        print(f"  FAIL {label} {detail}")


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def fx(conn, cid, name, age, gender, *, dynasty="", roles=None, dead=False):
    full = cid if str(cid).startswith(P) else (P + cid)
    conn.execute("MATCH (c:Character {id: $id}) DETACH DELETE c", {"id": full})
    dob = datetime.date(1066 - age, 6, 15)
    insert_placeholder_char(
        conn, full, name, dob, gender, is_noble=True,
        roles=list(roles) if roles is not None else ["Resident"],
    )
    if dynasty:
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.dynasty = $d",
            {"id": full, "d": dynasty},
        )
    if dead:
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.is_dead = true, "
            "c.death_cause = 'illness'",
            {"id": full},
        )
    return full


def parent(conn, p, k):
    if not one(
        conn,
        "MATCH (a:Character {id: $p})-[r:IS_PARENT_OF]->(b:Character {id: $k}) "
        "RETURN r ORDER BY a.id LIMIT 1",
        {"p": p, "k": k},
    ):
        conn.execute(
            "MATCH (a:Character {id: $p}), (b:Character {id: $k}) "
            "CREATE (a)-[:IS_PARENT_OF]->(b), (b)-[:IS_CHILD_OF]->(a)",
            {"p": p, "k": k},
        )


def title(conn, tid, name, tier, law):
    conn.execute("MATCH (t:TitleNode {id: $id}) DETACH DELETE t", {"id": tid})
    conn.execute(
        "CREATE (t:TitleNode {id: $id, name: $name, tier: $tier, gold: 0, "
        "military_strength: 0, succession_law: $law, polygon: ''})",
        {"id": tid, "name": name, "tier": tier, "law": law},
    )
    return tid


def hold(conn, cid, tid):
    conn.execute(
        "MATCH (c:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r",
        {"t": tid},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
        "CREATE (c)-[:HOLDS_TITLE]->(t)",
        {"c": cid, "t": tid},
    )


def set_vassal_title(conn, sub_tid, liege_tid):
    conn.execute(
        "MATCH (sub:TitleNode {id: $s})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r",
        {"s": sub_tid},
    )
    conn.execute(
        "MATCH (sub:TitleNode {id: $s}), (l:TitleNode {id: $l}) "
        "CREATE (sub)-[:DE_FACTO_VASSAL_OF]->(l)",
        {"s": sub_tid, "l": liege_tid},
    )


def set_capital(conn, tid, fort_id):
    if not fort_id:
        return
    conn.execute(
        "MATCH (t:TitleNode {id: $t})-[r:CAPITAL_LOCATION]->(:LocationNode) DELETE r",
        {"t": tid},
    )
    conn.execute(
        "MATCH (t:TitleNode {id: $t}), (f:LocationNode {id: $f}) "
        "CREATE (t)-[:CAPITAL_LOCATION]->(f)",
        {"t": tid, "f": fort_id},
    )


def place_at(conn, cid, loc_id, locs=None):
    conn.execute(
        "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
        {"id": cid},
    )
    if loc_id:
        conn.execute(
            "MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
            "CREATE (c)-[:LOCATED_IN]->(l)",
            {"id": cid, "l": loc_id},
        )
    if isinstance(locs, dict):
        if loc_id:
            locs[cid] = loc_id
        else:
            locs.pop(cid, None)


def set_sole_player(conn, cid):
    for (other_id, other_roles) in rows(
        conn,
        "MATCH (c:Character) WHERE 'Player' IN c.roles "
        "RETURN c.id, c.roles ORDER BY c.id",
    ):
        if other_id != cid:
            cleaned = [r for r in (other_roles or []) if r != "Player"]
            conn.execute(
                "MATCH (c:Character {id: $id}) SET c.roles = $r",
                {"id": other_id, "r": cleaned},
            )
    row = one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
    cur = list((row[0] if row else None) or [])
    if "Player" not in cur:
        cur.append("Player")
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.roles = $r, c.is_dead = false",
        {"id": cid, "r": cur},
    )


def any_fort_and_hall(conn):
    frow = one(
        conn,
        "MATCH (f:LocationNode {type: 'Fortification'})-[:CONTAINS]->"
        "(s:LocationNode {type: 'Structure'})-[:CONTAINS]->"
        "(r:LocationNode {type: 'Room'}) "
        "RETURN f.id ORDER BY f.id LIMIT 1",
    )
    if frow and frow[0]:
        fid = frow[0]
        hid, _ = swearing._find_great_hall(conn, fid)
        if hid:
            return fid, hid
    f = one(
        conn,
        "MATCH (f:LocationNode {type: 'Fortification'}) "
        "RETURN f.id ORDER BY f.id LIMIT 1",
    )
    r = one(
        conn,
        "MATCH (r:LocationNode {type: 'Room'}) "
        "RETURN r.id ORDER BY r.id LIMIT 1",
    )
    return (f[0] if f else ""), (r[0] if r else "")


def other_location(conn, exclude_fort_id):
    tree = set(knights._fort_node_tree(conn, exclude_fort_id)) if exclude_fort_id else set()
    for (lid,) in rows(
        conn,
        "MATCH (l:LocationNode) "
        "WHERE l.type IN ['Fortification', 'Village', 'Settlement', 'County'] "
        "RETURN l.id ORDER BY l.id",
    ):
        if lid and lid not in tree and lid != exclude_fort_id:
            return lid
    return ""


def set_opinion(conn, a, b, score):
    conn.execute(
        "MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) DELETE r",
        {"a": a, "b": b},
    )
    conn.execute(
        "MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
        "CREATE (x)-[:OPINION_OF {score: $s}]->(y)",
        {"a": a, "b": b, "s": int(score)},
    )


def pick_cid_for_h01(ev_id, prefix, low, high):
    for idx in range(1, 500):
        cand = f"{P}{prefix}_{idx:03d}"
        u = swearing.h01(f"swear|{ev_id}|{cand}")
        if low <= u < high:
            return cand
    return f"{P}{prefix}_fallback"


# ---------------------------------------------------------------------------
# 1. PLAYER SUCCESSION & DAILY SCHEDULING (swearing + coronation, seat, captive)
# ---------------------------------------------------------------------------

def s1_player_succession_and_daily(conn, fort_id, hall_id, at_min, locs):
    print("[1] player succession -> pending ceremony; daily() schedules at seat (not while captive); King -> coronation")
    conn.execute(
        "MATCH (e:EventNode) WHERE e.type IN ['swearing', 'coronation'] DETACH DELETE e"
    )
    heir_travel._save_journeys(conn, [])
    d_ord = max(1, int(at_min) // 1440)

    # Clear pre-existing non-probe residents from fort_id so our seat's roster is exact.
    tree = list(knights._fort_node_tree(conn, fort_id)) if fort_id else []
    homes = list(knights.seat_homes(conn, fort_id)) if fort_id else []
    if tree:
        conn.execute(
            "MATCH (c:Character)-[r:LOCATED_IN]->(l:LocationNode) "
            "WHERE l.id IN $locs AND NOT c.id STARTS WITH $p DELETE r",
            {"locs": tree, "p": P},
        )
    if homes:
        conn.execute(
            "MATCH (c:Character) WHERE c.home_id IN $homes "
            "AND NOT c.id STARTS WITH $p SET c.home_id = ''",
            {"homes": homes, "p": P},
        )

    # 1a. King succession -> 'coronation' pending -> daily() schedules in great hall at 10:00
    king_house = "House_Crown_H3_Probe"
    king_old = fx(
        conn, "s1_king_old", "King Eadgar of Crownrealm", 58, "Male",
        dynasty=king_house, roles=["Player", "Ruler", "King"],
    )
    king_heir = fx(
        conn, "s1_king_heir", "Aethelstan of Crownrealm", 26, "Male",
        dynasty=king_house, roles=["Resident", "Heir"],
    )
    t_kingdom = title(conn, P + "t_s1_kingdom", "Kingdom of Crownrealm", "King", "Primogeniture")
    set_capital(conn, t_kingdom, fort_id)
    hold(conn, king_old, t_kingdom)
    parent(conn, king_old, king_heir)
    dth.refresh_heirs(conn, t_kingdom)
    place_at(conn, king_old, hall_id, locs)
    place_at(conn, king_heir, hall_id, locs)
    set_sole_player(conn, king_old)
    conn.execute(
        "MATCH (g:GameState) SET g.game_over = false, "
        "g.game_over_payload = '', g.succession = ''"
    )

    dth.kill(conn, king_old, "old_age", at_minute=at_min, locations=locs)
    heir.ack(conn)
    cor_ev_id = swearing.active_ceremony_for(conn, king_heir)
    cor_row_pend = one(
        conn,
        "MATCH (e:EventNode {id: $id}) RETURN e.type, e.state, e.room_id",
        {"id": cor_ev_id or ""},
    )
    check(
        "King succession leaves a pending 'coronation' EventNode",
        bool(cor_ev_id)
        and bool(cor_row_pend)
        and cor_row_pend[0] == "coronation"
        and cor_row_pend[1] == "pending",
        f"ev_id={cor_ev_id} row={cor_row_pend}",
    )

    cor_daily = swearing.daily(conn, d_ord)
    cor_row_sched = one(
        conn,
        "MATCH (e:EventNode {id: $id}) RETURN e.type, e.state, e.room_id, e.abs_minute",
        {"id": cor_ev_id or ""},
    )
    from db import liege_homage as _lh_p
    exp_venue = _lh_p.coronation_venue(conn, king_heir, seat_fort=fort_id)
    check(
        "daily() schedules King's 'coronation' at resolved Cathedral-or-Great-Hall venue at 10:00",
        bool(cor_daily and cor_daily.get("scheduled") == 1)
        and bool(cor_row_sched)
        and cor_row_sched[0] == "coronation"
        and cor_row_sched[1] == "scheduled"
        and cor_row_sched[2] == exp_venue["room_id"]
        and exp_venue["kind"] in ("cathedral", "great_hall")
        and (int(cor_row_sched[3] or 0) % 1440) == swearing.CEREMONY_HOUR * 60,
        f"daily={cor_daily} row={cor_row_sched} venue={exp_venue}",
    )

    # 1b. Duke player succession -> 'swearing' pending; held off while away or captive;
    #     scheduled once free and standing at his seat.
    duke_house = "House_Swear_H3_Probe"
    liege_cid = fx(
        conn, "s1_liege", "King Harold of Highrealm", 46, "Male",
        dynasty="House_HighLiege_H3_Probe", roles=["Ruler", "King"],
    )
    t_liege = title(conn, P + "t_s1_high_liege", "Kingdom of Highrealm", "King", "Primogeniture")
    hold(conn, liege_cid, t_liege)

    captor_cid = fx(
        conn, "s1_captor", "Duke Morcar of Foekeep", 41, "Male",
        dynasty="House_Foe_H3_Probe", roles=["Ruler", "Duke"],
    )
    t_captor = title(conn, P + "t_s1_captor", "Duchy of Foekeep", "Duke", "Primogeniture")
    hold(conn, captor_cid, t_captor)

    lord_old = fx(
        conn, "s1_lord_old", "Duke Leofric of Swearshire", 54, "Male",
        dynasty=duke_house, roles=["Player", "Ruler", "Duke"],
    )
    heir_cid = fx(
        conn, "s1_heir", "Godwin of Swearshire", 24, "Male",
        dynasty=duke_house, roles=["Resident", "Heir"],
    )
    t_seat = title(conn, P + "t_s1_seat", "Duchy of Swearshire", "Duke", "Primogeniture")
    set_capital(conn, t_seat, fort_id)
    set_vassal_title(conn, t_seat, t_liege)
    hold(conn, lord_old, t_seat)
    parent(conn, lord_old, heir_cid)
    dth.refresh_heirs(conn, t_seat)

    away_loc = other_location(conn, fort_id)
    place_at(conn, lord_old, hall_id, locs)
    place_at(conn, heir_cid, away_loc or hall_id, locs)
    set_sole_player(conn, lord_old)
    conn.execute(
        "MATCH (g:GameState) SET g.game_over = false, "
        "g.game_over_payload = '', g.succession = ''"
    )

    kres = dth.kill(conn, lord_old, "old_age", at_minute=at_min, locations=locs)
    heir.ack(conn)
    ev_id = swearing.active_ceremony_for(conn, heir_cid)
    ev_row_pend = one(
        conn,
        "MATCH (e:EventNode {id: $id}) RETURN e.type, e.state, e.room_id, e.subject_id",
        {"id": ev_id or ""},
    )
    check(
        "player succession leaves a pending 'swearing' EventNode for the heir",
        bool(kres and kres.get("new_player_cid") == heir_cid)
        and bool(ev_id)
        and bool(ev_row_pend)
        and ev_row_pend[0] == "swearing"
        and ev_row_pend[1] == "pending"
        and ev_row_pend[3] == heir_cid,
        f"ev_id={ev_id} row={ev_row_pend}",
    )

    # While away from the seat (or travelling), daily() does not schedule the ceremony.
    if away_loc:
        heir_travel._save_journeys(conn, [])
        place_at(conn, heir_cid, away_loc, locs)
        daily_away = swearing.daily(conn, d_ord)
        st_away = one(
            conn, "MATCH (e:EventNode {id: $id}) RETURN e.state", {"id": ev_id}
        )
        check(
            "daily() does not schedule ceremony while heir is away from his seat",
            bool(daily_away is not None and daily_away.get("scheduled") == 0)
            and bool(st_away and st_away[0] == "pending"),
            f"daily={daily_away} state={st_away}",
        )

    # Put the heir at his seat, but make him a captive -> daily() must not schedule.
    heir_travel._save_journeys(conn, [])
    place_at(conn, heir_cid, hall_id, locs)
    dungeon.capture(conn, heir_cid, t_captor, d_ord, "war")
    place_at(conn, heir_cid, hall_id, locs)
    daily_captive = swearing.daily(conn, d_ord)
    st_captive = one(
        conn, "MATCH (e:EventNode {id: $id}) RETURN e.state", {"id": ev_id}
    )
    check(
        "daily() does not schedule ceremony while heir is a captive",
        dungeon.edge_of(conn, heir_cid) is not None
        and bool(daily_captive is not None and daily_captive.get("scheduled") == 0)
        and bool(st_captive and st_captive[0] == "pending"),
        f"edge={dungeon.edge_of(conn, heir_cid)} daily={daily_captive} state={st_captive}",
    )

    # Release the heir from captivity and build his seat's vassals, council officers & knights
    # before daily() transitions the ceremony to 'scheduled'.
    dungeon.release(conn, heir_cid, "freed", d_ord, send_home=False, evict=False)
    place_at(conn, heir_cid, hall_id, locs)

    cast = _build_seat_cast(conn, ev_id, heir_cid, t_seat, fort_id, hall_id, d_ord, locs)

    daily_sched = swearing.daily(conn, d_ord)
    ev_row_sched = one(
        conn,
        "MATCH (e:EventNode {id: $id}) RETURN e.type, e.state, e.room_id, e.abs_minute",
        {"id": ev_id},
    )
    check(
        "daily() schedules 'swearing' EventNode in great hall at 10:00 once heir stands free at seat",
        dungeon.edge_of(conn, heir_cid) is None
        and bool(daily_sched and daily_sched.get("scheduled") == 1)
        and bool(ev_row_sched)
        and ev_row_sched[0] == "swearing"
        and ev_row_sched[1] == "scheduled"
        and ev_row_sched[2] == hall_id
        and (int(ev_row_sched[3] or 0) % 1440) == swearing.CEREMONY_HOUR * 60,
        f"daily={daily_sched} row={ev_row_sched} hall={hall_id}",
    )

    return {
        "ev_id": ev_id,
        "cor_ev_id": cor_ev_id,
        "king_heir": king_heir,
        "heir_cid": heir_cid,
        "liege_cid": liege_cid,
        "t_seat": t_seat,
        "d_ord": d_ord,
        **cast,
    }


def _build_seat_cast(conn, ev_id, heir_cid, t_seat, fort_id, hall_id, d_ord, locs):
    """Build 3 vassals, 4 council officers of the seat, and 7 household knights
    (14 total > SWEAR_CAP = 12) with deterministic keyed rolls on `ev_id`."""
    # Vassal 1 (Count tier): claimant + rival (rolls 'refused')
    claim_rival_cid = pick_cid_for_h01(ev_id, "v_claim_rival", 0.65, 0.99)
    fx(
        conn, claim_rival_cid, "Count Sweyn of Rivalvale", 38, "Male",
        dynasty="House_Rival_H3_Probe", roles=["Ruler", "Count"],
    )
    t_v_count = title(conn, P + "t_v_count", "County of Rivalvale", "Count", "Primogeniture")
    set_vassal_title(conn, t_v_count, t_seat)
    hold(conn, claim_rival_cid, t_v_count)
    conn.execute(
        "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
        "CREATE (c)-[:CLAIM_ON {kind: 'succession', since_day: $d, expires_day: $e}]->(t)",
        {"c": claim_rival_cid, "t": t_seat, "d": d_ord, "e": d_ord + 3650},
    )
    conn.execute(
        "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
        "CREATE (a)-[:IS_RIVAL]->(b), (b)-[:IS_RIVAL]->(a)",
        {"a": claim_rival_cid, "b": heir_cid},
    )
    set_opinion(conn, claim_rival_cid, heir_cid, -50)

    # Vassal 2 (Baron tier): claimant + hates, NO pre-existing IS_RIVAL (rolls 'refused')
    refuser_cid = pick_cid_for_h01(ev_id, "v_refuser", 0.65, 0.99)
    fx(
        conn, refuser_cid, "Baron Thurstan of Grimhold", 42, "Male",
        dynasty="House_Grim_H3_Probe", roles=["Ruler", "Baron"],
    )
    t_v_baron1 = title(conn, P + "t_v_baron1", "Barony of Grimhold", "Baron", "Primogeniture")
    set_vassal_title(conn, t_v_baron1, t_seat)
    hold(conn, refuser_cid, t_v_baron1)
    conn.execute(
        "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
        "CREATE (c)-[:CLAIM_ON {kind: 'succession', since_day: $d, expires_day: $e}]->(t)",
        {"c": refuser_cid, "t": t_seat, "d": d_ord, "e": d_ord + 3650},
    )
    set_opinion(conn, refuser_cid, heir_cid, -50)
    place_at(conn, refuser_cid, hall_id, locs)

    # Vassal 3 (Baron tier): cold opinion (rolls 'grudging')
    grudging_cid = pick_cid_for_h01(ev_id, "v_grudging", 0.50, 0.72)
    fx(
        conn, grudging_cid, "Baron Osbert of Coldmere", 35, "Male",
        dynasty="House_Cold_H3_Probe", roles=["Ruler", "Baron"],
    )
    t_v_baron2 = title(conn, P + "t_v_baron2", "Barony of Coldmere", "Baron", "Primogeniture")
    set_vassal_title(conn, t_v_baron2, t_seat)
    hold(conn, grudging_cid, t_v_baron2)
    set_opinion(conn, grudging_cid, heir_cid, -20)
    place_at(conn, grudging_cid, hall_id, locs)

    # 4 council officers of the seat (Chancellor, Marshal, Steward, Spymaster)
    loyal_cid = pick_cid_for_h01(ev_id, "o_chanc", 0.05, 0.55)
    off_marsh = pick_cid_for_h01(ev_id, "o_marsh", 0.05, 0.55)
    off_stew = pick_cid_for_h01(ev_id, "o_stew", 0.05, 0.55)
    off_spy = pick_cid_for_h01(ev_id, "o_spy", 0.05, 0.55)
    officers = [
        (loyal_cid, "Chancellor Aldhelm", ["Chancellor"]),
        (off_marsh, "Marshal Hereward", ["Marshal"]),
        (off_stew, "Steward Wulfgar", ["Steward"]),
        (off_spy, "Spymaster Oswin", ["Spymaster"]),
    ]
    for ocid, oname, oroles in officers:
        fx(
            conn, ocid, oname, 34, "Male",
            dynasty="", roles=oroles,
        )
        conn.execute(
            "MATCH (c:Character {id: $id}) "
            "SET c.council_of = $lord, c.home_id = $fort, c.visible_traits = ['Loyal']",
            {"id": ocid, "lord": heir_cid, "fort": fort_id},
        )
        place_at(conn, ocid, hall_id, locs)

    # 7 household knights (5 fit in SWEAR_CAP = 12, 2 spill to overflow)
    knight_cids = []
    for k_idx in range(1, 8):
        kcid = pick_cid_for_h01(ev_id, f"k_knight{k_idx}", 0.05, 0.55)
        fx(
            conn, kcid, f"Sir Cenric {k_idx}", 28, "Male",
            dynasty="", roles=["Resident", "Household Knight"],
        )
        conn.execute(
            "MATCH (c:Character {id: $id}) "
            "SET c.home_id = $fort, c.visible_traits = ['Loyal']",
            {"id": kcid, "fort": fort_id},
        )
        place_at(conn, kcid, hall_id, locs)
        knight_cids.append(kcid)

    return {
        "claim_rival_cid": claim_rival_cid,
        "refuser_cid": refuser_cid,
        "grudging_cid": grudging_cid,
        "loyal_cid": loyal_cid,
        "officer_cids": [ocid for ocid, _, _ in officers],
        "knight_cids": knight_cids,
    }


# ---------------------------------------------------------------------------
# 2. ROSTER PRECEDENCE, SWEAR_CAP & COUNCIL OFFICERS
# ---------------------------------------------------------------------------

def s2_roster_precedence_and_council(conn, ctx):
    print("[2] roster(conn, ev) precedence order (vassals -> officers -> knights), SWEAR_CAP, council officers")
    ev_id = ctx["ev_id"]

    # Clear cached roster on the event first so roster(conn, ev_id) also exercises
    # _gather_all_swearers directly.
    _node, det = swearing._load_event(conn, ev_id)
    det["roster"] = []
    det["overflow"] = []
    swearing._save_detail(conn, ev_id, det)

    rost = swearing.roster(conn, ev_id)
    kinds = [r.get("kind") for r in rost]
    kind_order = {"vassal": 0, "officer": 1, "knight": 2}
    monotonic = all(
        kind_order.get(kinds[i], 99) <= kind_order.get(kinds[i + 1], 99)
        for i in range(len(kinds) - 1)
    )
    has_all_three = ("vassal" in kinds) and ("officer" in kinds) and ("knight" in kinds)
    check(
        "roster(conn, ev) is in strict precedence order (vassals, then officers, then knights)",
        bool(rost) and monotonic and has_all_three,
        f"kinds={kinds}",
    )

    check(
        "roster(conn, ev) is capped at most SWEAR_CAP (12)",
        len(rost) == swearing.SWEAR_CAP and len(rost) <= swearing.SWEAR_CAP,
        f"len={len(rost)} cap={swearing.SWEAR_CAP}",
    )

    vassal_ranks = [r.get("rank") for r in rost if r.get("kind") == "vassal"]
    officer_Items = [r for r in rost if r.get("kind") == "officer"]
    officer_cids_in_roster = [r.get("cid") for r in officer_Items]
    officer_ranks = [r.get("rank") for r in officer_Items]
    check(
        "roster(conn, ev) includes the council officers of the seat in council precedence order",
        len(officer_Items) >= 1
        and officer_cids_in_roster == ctx["officer_cids"]
        and officer_ranks == ["Chancellor", "Marshal", "Steward", "Spymaster"]
        and vassal_ranks[0] == "Count",
        f"officers={officer_Items} vassal_ranks={vassal_ranks}",
    )


# ---------------------------------------------------------------------------
# 3. VERDICT DETERMINISM, STORED ON EVENT & LOYAL vs CLAIM+RIVAL
# ---------------------------------------------------------------------------

def s3_verdict_determinism_and_weights(conn, ctx):
    print("[3] verdict(conn, ev, cid) deterministic, stored on event, claim+rival vs Loyal")
    ev_id = ctx["ev_id"]
    claim_rival_cid = ctx["claim_rival_cid"]
    loyal_cid = ctx["loyal_cid"]

    v_cr_1 = swearing.verdict(conn, ev_id, claim_rival_cid)
    v_cr_2 = swearing.verdict(conn, ev_id, claim_rival_cid)
    _node, det = swearing._load_event(conn, ev_id)
    stored_cr = (det.get("verdicts") or {}).get(claim_rival_cid)

    # Even if the stored entry is removed and recomputed, keyed dice give the same answer.
    det["verdicts"].pop(claim_rival_cid, None)
    swearing._save_detail(conn, ev_id, det)
    v_cr_3 = swearing.verdict(conn, ev_id, claim_rival_cid)

    check(
        "verdict(conn, ev, cid) is deterministic (same answer twice; stored on event)",
        isinstance(v_cr_1, dict)
        and v_cr_1.get("verdict") in swearing.VERDICTS
        and v_cr_1 == v_cr_2 == v_cr_3
        and stored_cr == v_cr_1,
        f"v1={v_cr_1} v2={v_cr_2} v3={v_cr_3} stored={stored_cr}",
    )

    v_loyal_1 = swearing.verdict(conn, ev_id, loyal_cid)
    v_loyal_2 = swearing.verdict(conn, ev_id, loyal_cid)
    check(
        "verdict returns valid verdict + reason tags ('claim'/'rival' vs 'loyal')",
        "claim" in (v_cr_1.get("why") or [])
        and "rival" in (v_cr_1.get("why") or [])
        and v_cr_1.get("verdict") == "refused"
        and "loyal" in (v_loyal_1.get("why") or [])
        and v_loyal_1.get("verdict") != "refused"
        and v_loyal_1 == v_loyal_2,
        f"claim_rival={v_cr_1} loyal={v_loyal_1}",
    )

    # Across 100 event keys, a claimant+rival refuses often while a Loyal soul NEVER refuses.
    cr_refusals = sum(
        1 for i in range(100)
        if swearing._roll_verdict(f"{ev_id}_trial_{i}", claim_rival_cid, v_cr_1["why"]) == "refused"
    )
    loyal_refusals = sum(
        1 for i in range(100)
        if swearing._roll_verdict(f"{ev_id}_trial_{i}", loyal_cid, v_loyal_1["why"]) == "refused"
    )
    loyal_even_with_claim = sum(
        1 for i in range(100)
        if swearing._roll_verdict(
            f"{ev_id}_trial_{i}", loyal_cid, ["loyal", "claim", "rival"]
        ) == "refused"
    )
    check(
        "claimant+rival is far likelier to refuse than Loyal, and a Loyal soul never refuses",
        cr_refusals >= 30
        and loyal_refusals == 0
        and loyal_even_with_claim == 0,
        f"cr_refusals={cr_refusals}/100 loyal_refusals={loyal_refusals}/100 "
        f"loyal_with_claim={loyal_even_with_claim}/100",
    )


# ---------------------------------------------------------------------------
# 4. APPLY_OATH (sworn/grudging -> oath_of_fealty once; refused -> refused_fealty + IS_RIVAL)
# ---------------------------------------------------------------------------

def s4_apply_oath(conn, ctx):
    print("[4] apply_oath: sworn/grudging mint oath_of_fealty once; refused mints refused_fealty + IS_RIVAL; idempotent")
    ev_id = ctx["ev_id"]
    heir_cid = ctx["heir_cid"]
    loyal_cid = ctx["loyal_cid"]
    grudging_cid = ctx["grudging_cid"]
    refuser_cid = ctx["refuser_cid"]

    # 4a. Sworn swearer: called twice -> one oath_of_fealty deed.
    o1 = swearing.apply_oath(conn, ev_id, loyal_cid)
    o2 = swearing.apply_oath(conn, ev_id, loyal_cid)
    sworn_deeds = rows(
        conn,
        "MATCH (v:Character {id: $v})-[:INVOLVED_IN]->(d:Deed {kind: 'oath_of_fealty'})"
        "<-[:INVOLVED_IN]-(l:Character {id: $l}) "
        "RETURN DISTINCT d.id ORDER BY d.id",
        {"v": loyal_cid, "l": heir_cid},
    )
    check(
        "apply_oath on 'sworn' mints oath_of_fealty once (twice called = one deed)",
        bool(o1.get("ok"))
        and o1.get("verdict") == "sworn"
        and bool(o1.get("deed_id"))
        and bool(o2.get("ok"))
        and o2.get("already") is True
        and len(sworn_deeds) == 1
        and sworn_deeds[0][0] == o1.get("deed_id"),
        f"o1={o1} o2={o2} deeds={sworn_deeds}",
    )

    # 4b. Grudging swearer: called twice -> one oath_of_fealty deed.
    g1 = swearing.apply_oath(conn, ev_id, grudging_cid)
    g2 = swearing.apply_oath(conn, ev_id, grudging_cid)
    grudging_deeds = rows(
        conn,
        "MATCH (v:Character {id: $v})-[:INVOLVED_IN]->(d:Deed {kind: 'oath_of_fealty'})"
        "<-[:INVOLVED_IN]-(l:Character {id: $l}) "
        "RETURN DISTINCT d.id ORDER BY d.id",
        {"v": grudging_cid, "l": heir_cid},
    )
    check(
        "apply_oath on 'grudging' mints oath_of_fealty once (twice called = one deed)",
        bool(g1.get("ok"))
        and g1.get("verdict") == "grudging"
        and bool(g1.get("deed_id"))
        and bool(g2.get("ok"))
        and g2.get("already") is True
        and len(grudging_deeds) == 1
        and grudging_deeds[0][0] == g1.get("deed_id"),
        f"g1={g1} g2={g2} deeds={grudging_deeds}",
    )

    # 4c. Refused swearer: had no IS_RIVAL before; calling apply_oath twice mints
    #     one refused_fealty deed and creates IS_RIVAL from refuser to lord.
    rival_before = one(
        conn,
        "MATCH (a:Character {id: $a})-[r:IS_RIVAL]->(b:Character {id: $b}) "
        "RETURN b.id ORDER BY b.id LIMIT 1",
        {"a": refuser_cid, "b": heir_cid},
    )
    r1 = swearing.apply_oath(conn, ev_id, refuser_cid)
    r2 = swearing.apply_oath(conn, ev_id, refuser_cid)
    ref_deeds = rows(
        conn,
        "MATCH (v:Character {id: $v})-[:INVOLVED_IN]->(d:Deed {kind: 'refused_fealty'})"
        "<-[:INVOLVED_IN]-(l:Character {id: $l}) "
        "RETURN DISTINCT d.id ORDER BY d.id",
        {"v": refuser_cid, "l": heir_cid},
    )
    rival_after = rows(
        conn,
        "MATCH (a:Character {id: $a})-[r:IS_RIVAL]->(b:Character {id: $b}) "
        "RETURN b.id ORDER BY b.id",
        {"a": refuser_cid, "b": heir_cid},
    )
    check(
        "apply_oath on 'refused' mints one refused_fealty deed and an IS_RIVAL from refuser to lord (idempotent)",
        rival_before is None
        and bool(r1.get("ok"))
        and r1.get("verdict") == "refused"
        and bool(r1.get("deed_id"))
        and bool(r2.get("ok"))
        and r2.get("already") is True
        and len(ref_deeds) == 1
        and ref_deeds[0][0] == r1.get("deed_id")
        and len(rival_after) == 1
        and rival_after[0][0] == heir_cid,
        f"rival_before={rival_before} r1={r1} r2={r2} deeds={ref_deeds} rival_after={rival_after}",
    )


# ---------------------------------------------------------------------------
# 5. ANSWER ('seize' -> dungeon.edge_of set; 'raise' on refuser refused; idempotent)
# ---------------------------------------------------------------------------

def s5_answer_seize_and_raise(conn, ctx):
    print("[5] answer: 'seize' on refuser puts him in dungeon; 'raise' on refuser refused; idempotent")
    ev_id = ctx["ev_id"]
    refuser_cid = ctx["refuser_cid"]
    loyal_cid = ctx["loyal_cid"]
    t_seat = ctx["t_seat"]

    # 'raise' on a refuser must be refused.
    bad_raise = swearing.answer(conn, ev_id, refuser_cid, "raise")
    check(
        "answer: 'raise' on a refuser is refused",
        isinstance(bad_raise, dict)
        and bad_raise.get("ok") is False
        and bad_raise.get("error") == "wrong_choice"
        and dungeon.edge_of(conn, refuser_cid) is None,
        str(bad_raise),
    )

    # 'seize' on a sworn swearer must be refused; 'raise' on him succeeds and is idempotent.
    bad_seize = swearing.answer(conn, ev_id, loyal_cid, "seize")
    ok_raise_1 = swearing.answer(conn, ev_id, loyal_cid, "raise")
    ok_raise_2 = swearing.answer(conn, ev_id, loyal_cid, "raise")
    check(
        "answer: 'seize' on sworn swearer refused; 'raise' succeeds and is idempotent",
        bad_seize.get("ok") is False
        and ok_raise_1.get("ok") is True
        and ok_raise_2.get("ok") is True
        and ok_raise_2.get("already") is True,
        f"bad_seize={bad_seize} r1={ok_raise_1} r2={ok_raise_2}",
    )

    # 'seize' on a refuser puts him in the dungeon (dungeon.edge_of is set) and is idempotent.
    seize_1 = swearing.answer(conn, ev_id, refuser_cid, "seize")
    edge_1 = dungeon.edge_of(conn, refuser_cid)
    seize_2 = swearing.answer(conn, ev_id, refuser_cid, "seize")
    edge_2 = dungeon.edge_of(conn, refuser_cid)
    pris_edges = rows(
        conn,
        "MATCH (c:Character {id: $c})-[p:PRISONER_OF]->(t:TitleNode) RETURN t.id",
        {"c": refuser_cid},
    )
    check(
        "answer: 'seize' on a refuser puts him in the dungeon (dungeon.edge_of is set) and is idempotent",
        bool(seize_1.get("ok"))
        and seize_1.get("choice") == "seize"
        and edge_1 is not None
        and edge_1[0] == t_seat
        and bool(seize_2.get("ok"))
        and seize_2.get("already") is True
        and edge_2 == edge_1
        and len(pris_edges) == 1,
        f"seize_1={seize_1} edge_1={edge_1} seize_2={seize_2} pris_edges={pris_edges}",
    )


# ---------------------------------------------------------------------------
# 6. CLOSE (rest of roster headless, liege homage, coronation 'crowned', mechanical=True)
# ---------------------------------------------------------------------------

def s6_close_ceremony(conn, ctx, fort_id, hall_id):
    print("[6] close: rest of roster sworn headless, homage to liege, coronation 'crowned' deed, mechanical=True")
    ev_id = ctx["ev_id"]
    cor_ev_id = ctx["cor_ev_id"]
    king_heir = ctx["king_heir"]
    heir_cid = ctx["heir_cid"]
    liege_cid = ctx["liege_cid"]
    d_ord = ctx["d_ord"]

    # 6a. Close main ceremony -> rest of roster (and overflow) resolved headless + homage to liege.
    close_res = swearing.close(conn, ev_id)
    close_res_2 = swearing.close(conn, ev_id)
    _node, det = swearing._load_event(conn, ev_id)
    done_map = det.get("done") or {}

    remaining_loyal = ctx["officer_cids"][1:] + ctx["knight_cids"]
    all_remaining_done = all(done_map.get(c) in ("sworn", "grudging") for c in remaining_loyal)
    headless_deeds = rows(
        conn,
        "MATCH (v:Character)-[:INVOLVED_IN]->(d:Deed {kind: 'oath_of_fealty'})"
        "<-[:INVOLVED_IN]-(l:Character {id: $l}) "
        "WHERE v.id IN $ids RETURN DISTINCT v.id ORDER BY v.id",
        {"l": heir_cid, "ids": remaining_loyal},
    )
    check(
        "close: the rest of the roster (and overflow) is sworn headless and idempotent",
        bool(close_res.get("ok"))
        and bool(close_res_2.get("ok"))
        and close_res_2.get("already") is True
        and all_remaining_done
        and len(headless_deeds) == len(remaining_loyal),
        f"close_res={close_res} done_count={len(done_map)} deeds={len(headless_deeds)}/{len(remaining_loyal)}",
    )

    from db import liege_homage as _lh_p
    hom_open = _lh_p.active_homage_for(conn, heir_cid, liege_cid)
    hom_settle = _lh_p.settle_homage(conn, heir_cid, liege_cid, "court_ride", d_ord * 1440 + 700, room_id=hall_id)
    _node_after, det_after = swearing._load_event(conn, ev_id)
    homage_deed = one(
        conn,
        "MATCH (v:Character {id: $lord})-[r1:INVOLVED_IN]->(d:Deed {kind: 'oath_of_fealty'})"
        "<-[r2:INVOLVED_IN]-(l:Character {id: $liege}) "
        "WHERE r1.role = 'actor' AND r2.role = 'lord' "
        "RETURN d.id ORDER BY d.id LIMIT 1",
        {"lord": heir_cid, "liege": liege_cid},
    )
    check(
        "close: opens 60-day homage_due for liege, and 3-path settlement records oath_of_fealty",
        lieges.liege_of(conn, heir_cid) == liege_cid
        and hom_open is not None
        and det.get("homage_done") is False
        and bool(hom_settle.get("ok"))
        and det_after.get("homage_done") is True
        and homage_deed is not None,
        f"liege={lieges.liege_of(conn, heir_cid)} open={hom_open} settle={hom_settle} deed={homage_deed}",
    )

    # 6b. Coronation close -> records a 'crowned' deed for the King.
    cor_close = swearing.close(conn, cor_ev_id)
    _cnode, cdet = swearing._load_event(conn, cor_ev_id)
    crowned_deed = one(
        conn,
        "MATCH (c:Character {id: $k})-[:INVOLVED_IN]->(d:Deed {kind: 'crowned'}) "
        "RETURN d.id ORDER BY d.id LIMIT 1",
        {"k": king_heir},
    )
    check(
        "close: a coronation records a 'crowned' deed",
        bool(cor_close.get("ok"))
        and cdet.get("crowned") is True
        and crowned_deed is not None,
        f"cor_close={cor_close} crowned={cdet.get('crowned')} deed={crowned_deed}",
    )

    # 6c. mechanical=True closes a lapsed ceremony (and applies standing penalty).
    lapse_lord = fx(
        conn, "s6_lapse_lord", "Count Wulfric of Lapseshire", 30, "Male",
        dynasty="House_Lapse_H3_Probe", roles=["Player", "Ruler", "Count"],
    )
    t_lapse = title(conn, P + "t_s6_lapse", "County of Lapseshire", "Count", "Primogeniture")
    set_capital(conn, t_lapse, fort_id)
    hold(conn, lapse_lord, t_lapse)
    set_sole_player(conn, lapse_lord)

    lapse_stew = fx(
        conn, "s6_lapse_stew", "Steward Eadmund", 36, "Male",
        dynasty="", roles=["Steward"],
    )
    conn.execute(
        "MATCH (c:Character {id: $id}) "
        "SET c.council_of = $lord, c.home_id = $fort, c.visible_traits = ['Loyal']",
        {"id": lapse_stew, "lord": lapse_lord, "fort": fort_id},
    )
    set_opinion(conn, lapse_stew, lapse_lord, 0)

    lapse_res = swearing.on_succession(
        conn,
        lapse_lord,
        [{"title_id": t_lapse, "successor_id": lapse_lord, "tier": "Count"}],
        d_ord * 1440 + 600,
        is_player=True,
    )
    lapse_ev_id = (lapse_res or {}).get("ev_id") or ""
    mech_close = swearing.close(conn, lapse_ev_id, mechanical=True)
    lnode, ldet = swearing._load_event(conn, lapse_ev_id)
    op_after = one(
        conn,
        "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score",
        {"a": lapse_stew, "b": lapse_lord},
    )
    check(
        "close(mechanical=True) closes a lapsed ceremony, resolves roster headless, and costs standing",
        bool(mech_close.get("ok"))
        and mech_close.get("mechanical") is True
        and bool(lnode) and lnode.get("state") == "lapsed"
        and ldet.get("closed") is True
        and ldet.get("mechanical") is True
        and ldet.get("lapse_penalized") is True
        and lapse_stew in (ldet.get("done") or {})
        and bool(op_after) and int(op_after[0] or 0) <= swearing.LAPSE_OPINION_COST,
        f"mech_close={mech_close} state={lnode.get('state') if lnode else None} op={op_after}",
    )


# ---------------------------------------------------------------------------
# 7. NPC SUCCESSION (headless resolution; deeds for notables; no player EventNode)
# ---------------------------------------------------------------------------

def s7_npc_succession(conn, ctx, fort_id, hall_id, at_min, locs):
    print("[7] NPC succession: resolves headless with deeds for notables and no ceremony EventNode for player")
    player_cid = ctx["heir_cid"]
    set_sole_player(conn, player_cid)
    conn.execute(
        "MATCH (e:EventNode) WHERE e.type IN ['swearing', 'coronation'] "
        "AND e.subject_id = $p DETACH DELETE e",
        {"p": player_cid},
    )

    npc_house = "House_NpcSwear_H3_Probe"
    npc_lord = fx(
        conn, "s7_npc_lord", "Duke Osric of Northmarch", 56, "Male",
        dynasty=npc_house, roles=["Ruler", "Duke"],
    )
    npc_heir = fx(
        conn, "s7_npc_heir", "Aldred of Northmarch", 25, "Male",
        dynasty=npc_house, roles=["Resident", "Heir"],
    )
    t_npc = title(conn, P + "t_s7_npc_duchy", "Duchy of Northmarch", "Duke", "Primogeniture")
    set_capital(conn, t_npc, fort_id)
    hold(conn, npc_lord, t_npc)
    parent(conn, npc_lord, npc_heir)
    dth.refresh_heirs(conn, t_npc)

    # Give the NPC duchy two Loyal vassal rulers as notables
    npc_vas1 = fx(
        conn, "s7_npc_vas1", "Count Beorn of Northvale", 33, "Male",
        dynasty="House_Northvale_H3_Probe", roles=["Ruler", "Count"],
    )
    npc_vas2 = fx(
        conn, "s7_npc_vas2", "Baron Cynric of Northfen", 29, "Male",
        dynasty="House_Northfen_H3_Probe", roles=["Ruler", "Baron"],
    )
    t_nv1 = title(conn, P + "t_s7_nv1", "County of Northvale", "Count", "Primogeniture")
    t_nv2 = title(conn, P + "t_s7_nv2", "Barony of Northfen", "Baron", "Primogeniture")
    set_vassal_title(conn, t_nv1, t_npc)
    set_vassal_title(conn, t_nv2, t_npc)
    hold(conn, npc_vas1, t_nv1)
    hold(conn, npc_vas2, t_nv2)
    for vcid in (npc_vas1, npc_vas2):
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.visible_traits = ['Loyal']",
            {"id": vcid},
        )

    dth.kill(conn, npc_lord, "old_age", at_minute=at_min, locations=locs)

    npc_deeds = rows(
        conn,
        "MATCH (v:Character)-[:INVOLVED_IN]->(d:Deed {kind: 'oath_of_fealty'})"
        "<-[:INVOLVED_IN]-(l:Character {id: $l}) "
        "WHERE v.id IN $vids RETURN DISTINCT v.id, d.id ORDER BY v.id",
        {"l": npc_heir, "vids": [npc_vas1, npc_vas2]},
    )
    player_ev = swearing.active_ceremony_for(conn, player_cid)
    player_ev_rows = rows(
        conn,
        "MATCH (e:EventNode) WHERE e.type IN ['swearing', 'coronation'] "
        "AND e.subject_id = $p RETURN e.id",
        {"p": player_cid},
    )
    npc_open_ev = swearing.active_ceremony_for(conn, npc_heir)
    check(
        "NPC succession resolves headless (deeds for notables) without any ceremony EventNode for player",
        len(npc_deeds) == 2
        and player_ev is None
        and player_ev_rows == []
        and npc_open_ev is None,
        f"npc_deeds={npc_deeds} player_ev={player_ev} player_ev_rows={player_ev_rows} npc_open_ev={npc_open_ev}",
    )


# ---------------------------------------------------------------------------
# 8. SWEARING_PROMPTS.OATH_DIRECTIVE
# ---------------------------------------------------------------------------

def s8_swearing_prompts():
    print("[8] swearing_prompts.oath_directive: non-empty, names each verdict, no double-quoted speech")
    expected_markers = {
        "sworn": ("swear",),
        "grudging": ("grudging",),
        "delay": ("not swear today", "put your oath off"),
        "refused": ("refuse",),
    }
    for v in swearing.VERDICTS:
        txt = swearing_prompts.oath_directive(
            v,
            swearer="Count Sweyn",
            lord="Duke Godwin",
            hall="The Great Hall",
            kind="vassal",
            why=("claim", "rival", "loyal"),
            regent="Dowager Lady Gytha",
            coronation=(v == "sworn"),
        )
        low = (txt or "").lower()
        markers = expected_markers[v]
        names_verdict = any(m in low for m in markers)
        has_no_double_quotes = ('"' not in (txt or ""))
        check(
            f"oath_directive({v!r}) is non-empty, names verdict, and has no double-quoted speech",
            isinstance(txt, str)
            and len(txt.strip()) > 0
            and names_verdict
            and has_no_double_quotes,
            f"txt={txt!r}",
        )


def main():
    print(f"opening world copy at {DB_PATH}")
    db = kuzu.Database(DB_PATH)
    conn = kuzu.Connection(db)
    try:
        dth.ensure_schema(conn)
        war_engine.ensure_schema(conn)
        dungeon.ensure_schema(conn)
        council_engine.ensure_schema(conn)
        deeds.configure(conn)
        knights._ensure_home_col(conn)

        fort_id, hall_id = any_fort_and_hall(conn)
        at_min = de.now_abs(conn) or (datetime.date(1066, 9, 15).toordinal() * 1440 + 9 * 60)
        locs = {}
        move_engine.configure(conn, lambda: locs)
        tick_engine.configure(conn, None, lambda: locs)
        valet_engine.configure(conn)

        ctx = s1_player_succession_and_daily(conn, fort_id, hall_id, at_min, locs)
        s2_roster_precedence_and_council(conn, ctx)
        s3_verdict_determinism_and_weights(conn, ctx)
        s4_apply_oath(conn, ctx)
        s5_answer_seize_and_raise(conn, ctx)
        s6_close_ceremony(conn, ctx, fort_id, hall_id)
        s7_npc_succession(conn, ctx, fort_id, hall_id, at_min, locs)
        s8_swearing_prompts()
    finally:
        conn.close()
        db.close()

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
