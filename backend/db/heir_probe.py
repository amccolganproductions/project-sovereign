"""
Headless heir-succession harness (Epic A, The Heir — Phase H1).

Asserts the succession invariants on any world copy:
  1. ADULT HEIR AT THE SEAT — death_engine.kill(player) with a living adult
     blood successor of his top title moves 'Player' to the successor (exactly
     one living Player), marks the dead man is_dead without 'Player', passes
     the titles and 'Ruler'/tier roles, strips 'Heir', sets is_placeholder
     false, keeps the successor's name unrestyled, leaves GameState.game_over
     false, records heir.pending(conn) with state 'pending' and the successor
     as default candidate, mints the dead lord's journal item owned by the
     successor, clears GameState.bed_favourite, and flushes move_engine /
     valet_engine caches of the dead id.
  2. NO CANDIDATE           — a player with no blood successor and no living
     ruler of his house triggers GameState.game_over with no succession
     pending.
  3. THE PICK               — with two candidates, tick_engine.post_tick holds
     the clock while succession is pending; heir.choose(conn, other) moves
     'Player' to other (exactly one Player), demotes the previous default
     heir's player ride to kind 'npc_return' (is_player false), and heir.ack
     clears GameState.succession.
  4. COUSIN & ESCHEAT       — a minted cousin is never a candidate, and an
     escheating liege of another house is not either (heir.candidates).
  5. THE SECRET CHILD       — a secret lover's child
     (death_engine.is_secret_lover_child) is excluded from
     death_engine.line_of_succession and receives a CLAIM_ON {kind:
     'succession'} edge on the parent's titles upon the parent's death.
  6. THE VIA BUG            — after a lord's death his death deed records the
     blood heir (death_narrative._ensure_death_deed matches via == 'blood').
  7. A GRAVE CRIME          — an absent player doomed for a GRAVE-class wrong
     is outlawed, not hanged (justice_engine._doom_guilty); a hang doom on him
     now hangs him (death).

Run through the probe runner (which hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe heir_probe
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

import move_engine  # noqa: E402
import tick_engine  # noqa: E402
from db import death_claims  # noqa: E402
from db import death_engine as dth  # noqa: E402
from db import death_narrative as dn  # noqa: E402
from db import deeds  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import heir  # noqa: E402
from db import heir_travel  # noqa: E402
from db import journal_item  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import secret_store  # noqa: E402
from db import valet_engine  # noqa: E402
from db import world_paths  # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

DB_PATH = world_paths.db_file()

PASS, FAIL = 0, 0

P = "probe_heir_"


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
    full = P + cid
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


def holder_of(conn, tid):
    r = one(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
        "RETURN c.id ORDER BY c.id LIMIT 1",
        {"t": tid},
    )
    return r[0] if r else None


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


def any_fort_and_room(conn):
    frow = one(
        conn,
        "MATCH (f:LocationNode {type: 'Fortification'})-[:CONTAINS*1..3]->"
        "(r:LocationNode {type: 'Room'}) "
        "RETURN f.id, r.id ORDER BY f.id, r.id LIMIT 1",
    )
    if frow:
        return frow[0], frow[1]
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


# ---------------------------------------------------------------------------
# 1. ADULT HEIR AT THE SEAT
# ---------------------------------------------------------------------------

def s1_adult_heir_at_seat(conn, fort_id, room_id, at_min):
    print("[1] adult heir at the seat")
    prow = one(
        conn,
        "MATCH (c:Character) WHERE 'Player' IN c.roles "
        "RETURN c.id, c.name, coalesce(c.dynasty, '') ORDER BY c.id LIMIT 1",
    )
    if prow:
        pid, _pname, pdyn = prow[0], prow[1], prow[2] or "House_Seat_Probe"
    else:
        pdyn = "House_Seat_Probe"
        pid = fx(conn, "h1_player", "Count Aldric of Seatshire", 50, "Male",
                 dynasty=pdyn, roles=["Player", "Ruler", "Count"])

    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.dynasty = $d, c.is_dead = false",
        {"id": pid, "d": pdyn},
    )
    set_sole_player(conn, pid)

    # Detach any pre-existing children of pid so our adult successor is rank 1.
    conn.execute(
        "MATCH (c:Character {id: $id})-[r:IS_PARENT_OF]->(:Character) DELETE r",
        {"id": pid},
    )
    conn.execute(
        "MATCH (:Character)-[r:IS_CHILD_OF]->(c:Character {id: $id}) DELETE r",
        {"id": pid},
    )

    held = rows(
        conn,
        "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
        "RETURN t.id, t.name, t.tier, t.succession_law ORDER BY t.id",
        {"id": pid},
    )
    if not held:
        tid0 = title(conn, P + "t_h1", "County of Seatshire", "Count", "Primogeniture")
        if fort_id:
            conn.execute(
                "MATCH (t:TitleNode {id: $t}), (f:LocationNode {id: $f}) "
                "CREATE (t)-[:CAPITAL_LOCATION]->(f)",
                {"t": tid0, "f": fort_id},
            )
        hold(conn, pid, tid0)
        held = [(tid0, "County of Seatshire", "Count", "Primogeniture")]

    held.sort(key=lambda r: -dth.TIER_ORDER.get(r[2], 0))
    top_tid, _top_tname, top_tier, _top_law = held[0]

    # Unstyled noble name ("Edwin of Seatshire") that _style_name would turn
    # into "<Tier> Edwin of Seatshire" if he were an NPC successor.
    orig_succ_name = "Edwin of Seatshire"
    succ_cid = fx(
        conn, "h1_succ", orig_succ_name, 24, "Male",
        dynasty=pdyn, roles=["Resident", "Heir"],
    )
    parent(conn, pid, succ_cid)
    for tid, _, _, _ in held:
        dth.refresh_heirs(conn, tid)

    place_id = room_id or fort_id
    if place_id:
        conn.execute(
            "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
            {"id": succ_cid},
        )
        conn.execute(
            "MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
            "CREATE (c)-[:LOCATED_IN]->(l)",
            {"id": succ_cid, "l": place_id},
        )

    locs = {pid: place_id, succ_cid: place_id} if place_id else {}
    move_engine.configure(conn, lambda: locs)
    valet_engine.configure(conn)
    move_engine._pid_cache = pid
    valet_engine._PID["cid"] = pid

    conn.execute(
        "MATCH (g:GameState) SET g.bed_favourite = 'bed_old_lord', "
        "g.game_over = false, g.game_over_payload = '', g.succession = ''"
    )

    res = dth.kill(conn, pid, "old_age", at_minute=at_min, locations=locs)
    check(
        "kill(player) with adult heir succeeds and names new_player_cid",
        bool(res) and res.get("player_death") is True
        and res.get("new_player_cid") == succ_cid,
        str(res),
    )

    living_players = rows(
        conn,
        "MATCH (c:Character) WHERE 'Player' IN c.roles "
        "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
    )
    all_players = rows(
        conn,
        "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id",
    )
    check(
        "adult heir at seat: exactly one living 'Player' and it is the successor",
        len(living_players) == 1 and living_players[0][0] == succ_cid
        and len(all_players) == 1,
        f"living={living_players} all={all_players}",
    )

    drow = one(
        conn,
        "MATCH (c:Character {id: $id}) "
        "RETURN coalesce(c.is_dead, false), c.roles",
        {"id": pid},
    )
    check(
        "adult heir at seat: dead man is_dead with no 'Player' role",
        bool(drow) and bool(drow[0]) is True and "Player" not in (drow[1] or []),
        str(drow),
    )

    srow = one(
        conn,
        "MATCH (c:Character {id: $id}) "
        "RETURN c.name, c.roles, coalesce(c.is_placeholder, false)",
        {"id": succ_cid},
    )
    s_name = srow[0] if srow else ""
    s_roles = list((srow[1] if srow else None) or [])
    s_placeholder = bool(srow[2]) if srow else True
    titles_held_ok = all(holder_of(conn, tid) == succ_cid for tid, _, _, _ in held)
    check(
        "adult heir at seat: successor holds titles, has 'Ruler' and tier role, "
        "no 'Heir', is_placeholder false, name unrestyled",
        titles_held_ok
        and "Ruler" in s_roles
        and top_tier in s_roles
        and "Heir" not in s_roles
        and s_placeholder is False
        and s_name == orig_succ_name,
        f"titles_ok={titles_held_ok} roles={s_roles} placeholder={s_placeholder} name={s_name!r}",
    )

    grow = one(
        conn,
        "MATCH (g:GameState) RETURN coalesce(g.game_over, false), "
        "coalesce(g.bed_favourite, '')",
    )
    check(
        "adult heir at seat: GameState.game_over is false",
        bool(grow) and bool(grow[0]) is False and dn.game_over_payload(conn) is None,
        str(grow),
    )

    pend = heir.pending(conn)
    cands = (pend or {}).get("candidates") or []
    check(
        "adult heir at seat: heir.pending(conn) is 'pending' with successor as default",
        isinstance(pend, dict)
        and pend.get("state") == "pending"
        and pend.get("new_pid") == succ_cid
        and bool(cands)
        and cands[0].get("cid") == succ_cid
        and cands[0].get("is_default") is True,
        str(pend),
    )

    jid = journal_item.item_id_for(pid)
    j_owned = one(
        conn,
        "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) "
        "RETURN i.id",
        {"c": succ_cid, "i": jid},
    )
    check(
        "adult heir at seat: journal item (journal_item.item_id_for(dead)) owned by successor",
        j_owned is not None and j_owned[0] == jid,
        f"expected {jid}, got {j_owned}",
    )

    check(
        "adult heir at seat: GameState.bed_favourite is empty",
        bool(grow) and (grow[1] or "") == "",
        str(grow),
    )

    check(
        "adult heir at seat: move_engine / valet_engine caches hold no dead id",
        move_engine._pid_cache != pid
        and valet_engine._PID.get("cid") != pid
        and move_engine.player_id() == succ_cid
        and valet_engine._player_cid(conn) == succ_cid,
        f"move_cache={move_engine._pid_cache} valet_cache={valet_engine._PID}",
    )


# ---------------------------------------------------------------------------
# 2. NO CANDIDATE
# ---------------------------------------------------------------------------

def s2_no_candidate(conn, at_min):
    print("[2] no candidate -> game over and no succession pending")
    conn.execute(
        "MATCH (g:GameState) SET g.game_over = false, "
        "g.game_over_payload = '', g.succession = ''"
    )
    lone_pid = fx(
        conn, "h2_lone", "Count Ulf of Lonekeep", 48, "Male",
        dynasty="House_Extinct_H2_Probe",
        roles=["Player", "Ruler", "Count"],
    )
    t_lone = title(conn, P + "t_h2_lone", "County of Lonekeep", "Count", "Primogeniture")
    hold(conn, lone_pid, t_lone)
    set_sole_player(conn, lone_pid)

    check(
        "no candidate setup: heir.candidates(conn, lone) is empty",
        heir.candidates(conn, lone_pid) == [],
    )
    r = dth.kill(conn, lone_pid, "old_age", at_minute=at_min)
    grow = one(conn, "MATCH (g:GameState) RETURN coalesce(g.game_over, false)")
    go = dn.game_over_payload(conn)
    pend = heir.pending(conn)
    check(
        "no candidate: GameState.game_over is true and no succession pending",
        bool(r) and r.get("player_death") is True
        and not r.get("new_player_cid")
        and bool(grow and grow[0]) is True
        and go is not None
        and pend is None,
        f"r={r} game_over={grow} pend={pend}",
    )
    conn.execute(
        "MATCH (g:GameState) SET g.game_over = false, "
        "g.game_over_payload = '', g.succession = ''"
    )


# ---------------------------------------------------------------------------
# 3. THE PICK
# ---------------------------------------------------------------------------

def s3_the_pick(conn, fort_id, room_id, at_min):
    print("[3] the pick (two candidates, tick held, choose + journey demote, ack)")
    house = "House_Pick_H3_Probe"
    lord = fx(
        conn, "h3_lord", "Count Leofric of Pickshire", 55, "Male",
        dynasty=house, roles=["Player", "Ruler", "Count"],
    )
    cand_default = fx(
        conn, "h3_default", "Aethelred of Pickshire", 25, "Male",
        dynasty=house, roles=["Resident", "Heir"],
    )
    cand_other = fx(
        conn, "h3_other", "Baron Wulfric of Pickmark", 31, "Male",
        dynasty=house, roles=["Ruler", "Baron"],
    )
    t_main = title(conn, P + "t_h3_main", "County of Pickshire", "Count", "Primogeniture")
    t_other = title(conn, P + "t_h3_other", "Barony of Pickmark", "Baron", "Primogeniture")
    if fort_id:
        conn.execute(
            "MATCH (t:TitleNode {id: $t}), (f:LocationNode {id: $f}) "
            "CREATE (t)-[:CAPITAL_LOCATION]->(f)",
            {"t": t_main, "f": fort_id},
        )
        conn.execute(
            "MATCH (t:TitleNode {id: $t}), (f:LocationNode {id: $f}) "
            "CREATE (t)-[:CAPITAL_LOCATION]->(f)",
            {"t": t_other, "f": fort_id},
        )
    hold(conn, lord, t_main)
    hold(conn, cand_other, t_other)
    parent(conn, lord, cand_default)
    dth.refresh_heirs(conn, t_main)

    place_id = room_id or fort_id
    if place_id:
        for cid in (lord, cand_default, cand_other):
            conn.execute(
                "MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                {"id": cid},
            )
            conn.execute(
                "MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) "
                "CREATE (c)-[:LOCATED_IN]->(l)",
                {"id": cid, "l": place_id},
            )

    set_sole_player(conn, lord)
    conn.execute(
        "MATCH (g:GameState) SET g.game_over = false, "
        "g.game_over_payload = '', g.succession = ''"
    )

    locs = {lord: place_id, cand_default: place_id, cand_other: place_id} if place_id else {}
    dth.kill(conn, lord, "old_age", at_minute=at_min, locations=locs)

    pend = heir.pending(conn)
    cand_ids = [c.get("cid") for c in (pend or {}).get("candidates", [])]
    check(
        "the pick: two candidates pending (default blood heir + house ruler)",
        pend is not None
        and pend.get("state") == "pending"
        and pend.get("new_pid") == cand_default
        and cand_ids == [cand_default, cand_other],
        str(pend),
    )

    # Assert tick_engine.post_tick does not advance the clock while succession is pending.
    tick_engine.configure(conn, None, lambda: locs)
    clock_before = one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    tick_res = tick_engine.post_tick(tick_engine.TickRequest(minutes=60))
    clock_after = one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    check(
        "the pick: tick_engine.post_tick holds the clock while succession is pending",
        isinstance(tick_res, dict)
        and tick_res.get("moved") == 0
        and tick_res.get("succession") is not None
        and clock_before == clock_after,
        f"before={clock_before} after={clock_after} res={tick_res}",
    )

    # Put the default heir on an is_player journey to verify choose() demotes it to npc_return.
    orig_journeys = heir_travel._load_journeys(conn)
    heir_travel._save_journeys(conn, [
        {
            "v": 2,
            "id": "j_probe_h3_default",
            "char_id": cand_default,
            "char_name": "Aethelred of Pickshire",
            "is_player": True,
            "kind": "player",
            "state": "riding",
            "from": fort_id or "loc_a",
            "to": fort_id or "loc_b",
            "party": {
                "leader": cand_default,
                "companions": [],
                "knights": [],
                "guards": [],
                "wounded": [],
            },
        }
    ])

    try:
        chosen = heir.choose(conn, cand_other, locations=locs)
        living_players = rows(
            conn,
            "MATCH (c:Character) WHERE 'Player' IN c.roles "
            "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
        )
        def_roles = one(
            conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cand_default}
        )
        other_row = one(
            conn,
            "MATCH (c:Character {id: $id}) "
            "RETURN c.roles, coalesce(c.is_placeholder, false)",
            {"id": cand_other},
        )
        check(
            "the pick: heir.choose(conn, other) moves Player role to other (exactly one Player)",
            chosen.get("new_pid") == cand_other
            and len(living_players) == 1
            and living_players[0][0] == cand_other
            and "Player" not in ((def_roles[0] if def_roles else None) or [])
            and bool(other_row) and other_row[1] is False,
            f"living_players={living_players} def_roles={def_roles} other_row={other_row}",
        )

        j_after = heir_travel._load_journeys(conn)
        def_journeys = [
            j for j in j_after
            if ((j.get("party") or {}).get("leader") or j.get("char_id")) == cand_default
        ]
        check(
            "the pick: previous default heir leads no is_player journey (ride is now 'npc_return')",
            not any(
                j.get("is_player")
                and ((j.get("party") or {}).get("leader") or j.get("char_id")) == cand_default
                for j in j_after
            )
            and len(def_journeys) == 1
            and def_journeys[0].get("is_player") is False
            and def_journeys[0].get("kind") == "npc_return",
            str(j_after),
        )
    finally:
        heir_travel._save_journeys(conn, orig_journeys)

    heir.ack(conn)
    raw_succ = one(conn, "MATCH (g:GameState) RETURN coalesce(g.succession, '')")
    check(
        "the pick: heir.ack(conn) clears GameState.succession",
        heir.pending(conn) is None and (raw_succ[0] if raw_succ else "") == "",
        str(raw_succ),
    )


# ---------------------------------------------------------------------------
# 4. A MINTED COUSIN IS NEVER A CANDIDATE & ESCHEATING LIEGE OF ANOTHER HOUSE
# ---------------------------------------------------------------------------

def s4_cousin_and_escheat_excluded(conn, at_min):
    print("[4] minted cousin and escheating liege of another house excluded from heir.candidates")
    # 4a. Independent title with no blood line -> mints a cousin; never a candidate.
    c_holder = fx(
        conn, "h4_cousin_lord", "Count Eadric of Cousinmark", 60, "Male",
        dynasty="House_CousinOnly_H4_Probe", roles=["Ruler", "Count"],
    )
    t_indep = title(conn, P + "t_h4_indep", "County of Cousinmark", "Count", "Primogeniture")
    hold(conn, c_holder, t_indep)

    cands_before = heir.candidates(conn, c_holder)
    succs = dth.resolve_succession(conn, c_holder, at_min)
    cands_after = heir.candidates(conn, c_holder)
    check(
        "cousin excluded: minted cousin (via 'cousin') is never a candidate",
        cands_before == []
        and len(succs) == 1
        and succs[0].get("via") == "cousin"
        and cands_after == [],
        f"before={cands_before} succs={succs} after={cands_after}",
    )

    # 4b. Vassal title with no blood line whose liege is of another house -> escheat; never a candidate.
    v_holder = fx(
        conn, "h4_vassal", "Count Leofric of Vassalvale", 58, "Male",
        dynasty="House_Vassal_H4_Probe", roles=["Ruler", "Count"],
    )
    l_holder = fx(
        conn, "h4_liege", "Duke Robert of Liegeshire", 45, "Male",
        dynasty="House_Liege_H4_Probe", roles=["Ruler", "Duke"],
    )
    t_vas = title(conn, P + "t_h4_vas", "County of Vassalvale", "Count", "Primogeniture")
    t_liege = title(conn, P + "t_h4_liege", "Duchy of Liegeshire", "Duke", "Primogeniture")
    conn.execute(
        "MATCH (v:TitleNode {id: $v}), (l:TitleNode {id: $l}) "
        "CREATE (v)-[:DE_FACTO_VASSAL_OF]->(l)",
        {"v": t_vas, "l": t_liege},
    )
    hold(conn, v_holder, t_vas)
    hold(conn, l_holder, t_liege)

    escheat_cands_before = heir.candidates(conn, v_holder)
    escheat_succs = dth.resolve_succession(conn, v_holder, at_min)
    escheat_cands_after = heir.candidates(conn, v_holder)
    check(
        "escheat excluded: escheating liege of another house is never a candidate",
        escheat_cands_before == []
        and len(escheat_succs) == 1
        and escheat_succs[0].get("via") == "escheat"
        and escheat_succs[0].get("successor_id") == l_holder
        and escheat_cands_after == [],
        f"before={escheat_cands_before} succs={escheat_succs} after={escheat_cands_after}",
    )


# ---------------------------------------------------------------------------
# 5. THE SECRET CHILD
# ---------------------------------------------------------------------------

def s5_secret_child(conn, at_min):
    print("[5] secret lover's child excluded from line_of_succession and gets CLAIM_ON 'succession'")
    sc_lord = fx(
        conn, "h5_lord", "Count Godric of Secretvale", 50, "Male",
        dynasty="House_Secret_H5_Probe", roles=["Ruler", "Count"],
    )
    sc_lover = fx(
        conn, "h5_lover", "Lady Aveline of Secretvale", 38, "Female",
        dynasty="House_Other_H5_Probe", roles=["Resident"],
    )
    sc_secret = fx(
        conn, "h5_secret_child", "Rowan", 22, "Male",
        dynasty="", roles=["Resident"],
    )
    sc_legit = fx(
        conn, "h5_legit_child", "Osbern of Secretvale", 18, "Male",
        dynasty="House_Secret_H5_Probe", roles=["Resident", "Heir"],
    )
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.birth_status = 'bastard'",
        {"id": sc_secret},
    )
    parent(conn, sc_lord, sc_secret)
    parent(conn, sc_lover, sc_secret)
    parent(conn, sc_lord, sc_legit)

    secret_store.add_and_write(
        conn, sc_lord, "Fathered a secret child with Lady Aveline.",
        kind="Secret Child", with_id=sc_lover, since="1044",
    )

    t_sc = title(conn, P + "t_h5_sc", "County of Secretvale", "Count", "Primogeniture")
    hold(conn, sc_lord, t_sc)

    is_secret = dth.is_secret_lover_child(conn, sc_secret)
    check(
        "secret child: death_engine.is_secret_lover_child(conn, child) is true",
        is_secret is True,
    )

    line_primo = dth.line_of_succession(conn, sc_lord, "Primogeniture")
    line_conc = dth.line_of_succession(
        conn, sc_lord, "Primogeniture (concubine-born inherit)"
    )
    check(
        "secret child: excluded from death_engine.line_of_succession",
        sc_secret not in line_primo and sc_secret not in line_conc
        and sc_legit in line_primo,
        f"primo={line_primo} conc={line_conc}",
    )

    dth.kill(conn, sc_lord, "old_age", at_minute=at_min)
    cl_row = one(
        conn,
        "MATCH (c:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) "
        "WHERE cl.kind = 'succession' RETURN cl.kind, cl.since_day, cl.expires_day",
        {"c": sc_secret, "t": t_sc},
    )
    check(
        "secret child: holds CLAIM_ON {kind: 'succession'} on parent's title after parent's death",
        cl_row is not None and cl_row[0] == "succession",
        str(cl_row),
    )


# ---------------------------------------------------------------------------
# 6. THE VIA BUG
# ---------------------------------------------------------------------------

def s6_via_bug(conn, fort_id, at_min):
    print("[6] the via bug: death deed records the blood heir (via == 'blood')")
    v_lord = fx(
        conn, "h6_lord", "Count Thurstan of Viashire", 54, "Male",
        dynasty="House_Via_H6_Probe", roles=["Ruler", "Count"],
    )
    v_heir = fx(
        conn, "h6_heir", "Wulfstan of Viashire", 23, "Male",
        dynasty="House_Via_H6_Probe", roles=["Resident", "Heir"],
    )
    v_killer = fx(
        conn, "h6_killer", "Rolf the Cutthroat", 30, "Male",
        dynasty="", roles=["Resident"],
    )
    t_via = title(conn, P + "t_h6_via", "County of Viashire", "Count", "Primogeniture")
    hold(conn, v_lord, t_via)
    parent(conn, v_lord, v_heir)
    dth.refresh_heirs(conn, t_via)

    kres = dth.kill(conn, v_lord, "slain", at_minute=at_min, killer_cid=v_killer)

    # Verify both the kill() deed and death_narrative._ensure_death_deed on a
    # fresh deed match `via == 'blood'` and attach the blood heir.
    did = deeds.death_id(v_lord)
    conn.execute("MATCH (d:Deed {id: $d}) DETACH DELETE d", {"d": did})
    ev_row = one(
        conn,
        "MATCH (e:EventNode {id: $id}) "
        "RETURN e.id, e.template_key, e.abs_minute, e.room_id, e.subject_id, "
        "e.target_id, e.detail",
        {"id": f"ev_death_{v_lord}"},
    )
    ev_dict = {
        "id": ev_row[0],
        "template_key": ev_row[1],
        "abs_minute": ev_row[2],
        "room_id": ev_row[3] or "",
        "subject_id": ev_row[4],
        "target_id": ev_row[5] or "",
        "detail": json.loads(ev_row[6] or "{}"),
    }
    dn._ensure_death_deed(conn, v_lord, ev_dict, fort_id, at_min,
                          {"cause": "slain", "killer_id": v_killer,
                           "successions": (kres or {}).get("successions") or []})

    heir_edge = one(
        conn,
        "MATCH (c:Character {id: $h})-[r:INVOLVED_IN]->(d:Deed {id: $d}) "
        "WHERE r.role = 'heir' RETURN c.id",
        {"h": v_heir, "d": did},
    )
    check(
        "via bug: death_narrative._ensure_death_deed records blood heir on death deed",
        heir_edge is not None and heir_edge[0] == v_heir,
        f"deed={did} heir_edge={heir_edge} titles={ev_dict['detail'].get('titles')}",
    )


# ---------------------------------------------------------------------------
# 7. A GRAVE CRIME
# ---------------------------------------------------------------------------

def s7_grave_crime(conn, fort_id, at_min):
    print("[7] grave crime: absent player outlawed on GRAVE doom; hanged on hang doom")
    county_row = one(
        conn,
        "MATCH (c:LocationNode {type: 'County'}) RETURN c.id ORDER BY c.id LIMIT 1",
    )
    county_id = county_row[0] if county_row else ""

    g_player = fx(
        conn, "h7_player", "CountSweyn of Graveshire", 44, "Male",
        dynasty="House_Grave_H7_Probe", roles=["Player", "Ruler", "Count"],
    )
    g_heir = fx(
        conn, "h7_heir", "Harald of Graveshire", 21, "Male",
        dynasty="House_Grave_H7_Probe", roles=["Resident", "Heir"],
    )
    t_grave = title(conn, P + "t_h7_grave", "County of Graveshire", "Count", "Primogeniture")
    hold(conn, g_player, t_grave)
    parent(conn, g_player, g_heir)
    dth.refresh_heirs(conn, t_grave)
    set_sole_player(conn, g_player)
    conn.execute(
        "MATCH (g:GameState) SET g.game_over = false, "
        "g.game_over_payload = '', g.succession = ''"
    )

    d_ord = max(1, int(at_min) // 1440)
    # 7a. GRAVE-class crime ('child_wrong') through justice_engine._doom_guilty -> outlawed, not hanged.
    cid_grave = je.mint_case(
        conn, "ev_probe_h7_grave", "child_wrong",
        accused_id=g_player, fort_id=fort_id, county_id=county_id,
        minted_minute=at_min, detail={"identified": True},
        court="shire", state="bound_over",
    )
    case_grave = je.case_of(conn, cid_grave)
    doom_grave = je._doom_guilty(conn, case_grave, county_id, d_ord, [], court="shire")
    p_dead_after_grave = one(
        conn,
        "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false)",
        {"id": g_player},
    )
    check(
        "grave crime: absent player doomed for GRAVE wrong is outlawed, not hanged",
        isinstance(doom_grave, dict)
        and doom_grave.get("kind") == "outlawed"
        and je.is_outlawed(conn, g_player) is True
        and bool(p_dead_after_grave and p_dead_after_grave[0]) is False,
        f"doom={doom_grave} dead={p_dead_after_grave}",
    )

    # 7b. Hang doom on the player now hangs him (death).
    cid_hang = je.mint_case(
        conn, "ev_probe_h7_hang", "murder",
        accused_id=g_player, fort_id=fort_id, county_id=county_id,
        minted_minute=at_min, detail={"identified": True, "wergild_denied": True},
        court="shire", state="bound_over",
    )
    case_hang = je.case_of(conn, cid_hang)
    doom_hang = je.apply_doom(conn, case_hang, "hang", by="shire", at_abs=at_min)
    p_dead_after_hang = one(
        conn,
        "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false), c.death_cause",
        {"id": g_player},
    )
    new_player_row = one(
        conn,
        "MATCH (c:Character) WHERE 'Player' IN c.roles "
        "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id LIMIT 1",
    )
    check(
        "grave crime: hang doom on the player now hangs him (death) and passes play to heir",
        isinstance(doom_hang, dict)
        and doom_hang.get("kind") == "executed"
        and bool(p_dead_after_hang and p_dead_after_hang[0]) is True
        and (p_dead_after_hang[1] if p_dead_after_hang else "") == "execution"
        and bool(new_player_row) and new_player_row[0] == g_heir,
        f"doom={doom_hang} dead={p_dead_after_hang} new_player={new_player_row}",
    )
    heir.ack(conn)


def main():
    print(f"opening world copy at {DB_PATH}")
    db = kuzu.Database(DB_PATH)
    conn = kuzu.Connection(db)
    try:
        dth.ensure_schema(conn)
        je.configure(conn)
        deeds.configure(conn)
        fort_id, room_id = any_fort_and_room(conn)
        at_min = de.now_abs(conn)

        s1_adult_heir_at_seat(conn, fort_id, room_id, at_min)
        s2_no_candidate(conn, at_min)
        s3_the_pick(conn, fort_id, room_id, at_min)
        s4_cousin_and_escheat_excluded(conn, at_min)
        s5_secret_child(conn, at_min)
        s6_via_bug(conn, fort_id, at_min)
        s7_grave_crime(conn, fort_id, at_min)
    finally:
        conn.close()
        db.close()

    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
