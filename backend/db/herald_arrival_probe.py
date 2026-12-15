"""
herald_arrival_probe.py - Arrivals Part H verification probe (offline, on a COPY
of the world; no live LLM required):

    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe herald_arrival_probe

Covers:
  1. Player herald auto-topup stopped at boot/daily_pass; NPC parity & player
     appointed herald retention preserved; seeker office hook in candidates/seat.
  2. Castle-wide cry_arrival reach across rooms, batched KNOWS_NAME (via='herald',
     never HAS_MET), idle_engine._note_sighting on a Room node, away/far-fort
     exclusion, and V9 name_knowledge._MASKS preservation.
  3. Full stand-in cascade (seated herald -> steward -> chamberlain/seneschal ->
     page/usher -> on-duty senior adult servant ahead of off-duty/younger low
     servants, never a lodged visitor/seeker, and empty/all-away fort graceful
     no-op) with full castle-wide powers.
  4. All 5 arrival kinds ('player', 'noble', 'envoy', 'guest', 'seeker'), No
     Canned Voice when model returns None/errors, Fog-of-War speaker label
     ("the herald") for an unknown foreign herald, silent skip when player is
     away, pop_heard_cries room/fort filtering, and FIFO _CRY_QUEUE draining.
"""
import json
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


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


class _Msg:
    def __init__(self, text):
        self.content = text


class _Choice:
    def __init__(self, text):
        self.message = _Msg(text)


class _Resp:
    def __init__(self, text):
        self.choices = [_Choice(text)]


class StubClient:
    """Completions client: answers with `reply` (or pops from a list), or raises when None."""

    def __init__(self, reply):
        self.reply = reply
        self.calls = []
        outer = self

        class _C:
            def create(self, **kw):
                outer.calls.append(kw)
                rep = outer.reply
                if isinstance(rep, list):
                    item = rep.pop(0) if rep else None
                else:
                    item = rep
                if item is None:
                    raise RuntimeError("model down")
                return _Resp(item)

        class _Chat:
            completions = _C()

        self.chat = _Chat()


def talk_lines():
    from db import npc_scene
    return list(npc_scene._talk["lines"])


def clear_talk():
    from db import npc_scene
    del npc_scene._talk["lines"][:]


def _place_char(conn, cid, loc_id):
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
        {"c": cid},
    )
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
        "CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": cid, "l": loc_id},
    )


def _loc_of(conn, cid):
    r = rows(
        conn,
        "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id ORDER BY l.id LIMIT 1",
        {"c": cid},
    )
    return r[0][0] if r else None


def _mint_char(conn, cid, name, age, today, loc_id, *, gender="Male",
               is_noble=False, roles=None, dynasty="", council_of="",
               serves_cid=""):
    from db.placeholder_generator import generate_dob, insert_placeholder_char
    dob = generate_dob(age, today)
    insert_placeholder_char(
        conn,
        cid,
        name,
        dob,
        gender,
        is_noble=is_noble,
        roles=list(roles or ["Resident"]),
        dynasty=dynasty or "",
    )
    if council_of:
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.council_of = $r",
            {"c": cid, "r": council_of},
        )
    if serves_cid:
        conn.execute(
            "MATCH (c:Character {id: $c}) SET c.serves_cid = $s",
            {"c": cid, "s": serves_cid},
        )
    _place_char(conn, cid, loc_id)
    return cid


def _knows_name_edge(conn, knower, about):
    r = rows(
        conn,
        "MATCH (a:Character {id: $a})-[k:KNOWS_NAME]->(b:Character {id: $b}) "
        "RETURN coalesce(k.via, ''), coalesce(k.learned_minute, 0)",
        {"a": knower, "b": about},
    )
    return (str(r[0][0]), int(r[0][1])) if r else None


def run(conn):
    import types
    import mainref
    import tick_engine
    from db import (
        ages,
        deeds,
        diplomacy as dp,
        door_locks,
        dungeon,
        fresh_fixtures,
        herald,
        household_roles as hr,
        idle_engine as ie,
        name_knowledge as nk,
        seekers,
    )
    from db.household_generator import ROLE_CATALOG, role_key_of

    dp.ensure_schema(conn)
    nk.ensure_schema(conn)

    pid = dp.player_id(conn)
    check("fixture: player exists", bool(pid))
    pfort = hr.fort_of(conn, pid)
    check("fixture: player stands in a fort", bool(pfort))
    if not pid or not pfort:
        return

    fresh_fixtures.materialize_fort(conn, pfort)
    room_rows = rows(
        conn,
        "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(rm:LocationNode) "
        "WHERE b.type = 'Structure' AND rm.type = 'Room' "
        "RETURN rm.id, coalesce(rm.blob, '') ORDER BY rm.id",
        {"fid": pfort},
    )
    fort_rooms = []
    gaol_rooms = []
    for rm_id, blob_raw in room_rows:
        try:
            rblob = json.loads(blob_raw) if blob_raw else {}
        except Exception:
            rblob = {}
        rrole = rblob.get("room_role") if isinstance(rblob, dict) else None
        if rrole in door_locks.GAOL_ROLES:
            gaol_rooms.append(rm_id)
        else:
            fort_rooms.append((rm_id, blob_raw))
    check("fixture: player fort has >= 2 non-gaol Room nodes",
          len(fort_rooms) >= 2, str(len(fort_rooms)))
    if len(fort_rooms) < 2:
        return
    room_a, room_b = fort_rooms[0][0], fort_rooms[1][0]
    today = hr._game_date(conn)
    now_min = today.toordinal() * 1440 + 14 * 60  # 14:00 daytime

    herald.REQUESTS[:] = []
    herald._CRY_QUEUE.clear()
    herald._sync_pending()
    herald.pop_heard_cries()
    herald.SYNC_LINES = True

    # Ensure player fort has two dedicated cross-room listeners plus a separate
    # adult courtier candidate for herald appointment (so sending the seated
    # herald abroad in step 3.2 never removes res_a or res_b from the keep).
    res_a = _mint_char(
        conn, "ch_hap_courtier_a", "Osric of the Hall", 31, today, room_a,
        roles=["Resident", "Household", "Courtier"],
    )
    res_b = _mint_char(
        conn, "ch_hap_courtier_b", "Eadgyth of the Solar", 29, today, room_b,
        gender="Female", roles=["Resident", "Household", "Courtier"],
    )
    _mint_char(
        conn, "ch_hap_herald_cand", "Wulfric of the Tabard", 32, today, room_a,
        roles=["Resident", "Household", "Courtier"],
    )
    # Place player inside room_b (e.g. solar/upper room) so cross-room hearing is tested
    orig_pid_loc = _loc_of(conn, pid)
    _place_char(conn, pid, room_b)

    # ------------------------------------------------------------------ 1
    print("1. Player herald auto-topup stopped; NPC parity & seeker office hook")
    old_hp = herald.herald_of(conn, pid)
    if old_hp:
        herald.unseat(conn, pid, old_hp)
    herald._edit(conn, lambda b: b["skip"].pop(pid, None))
    check("precondition: player herald unseated", herald.herald_of(conn, pid) is None)

    # Fresh/lightly-visited worlds only materialize NPC castle households on
    # demand, leaving unvisited NPC forts without Courtier/Household Knight
    # candidates and marked in b["skip"] at boot. Mint adult Courtiers at
    # unseated disjoint NPC forts when < 3 NPC courts are seated so auto-topup
    # (both ensure_heralds and daily_pass) is exercised on any world.
    npc_rulers = [r for r in herald._living_rulers(conn) if r != pid]
    pnodes_init = herald.place_nodes(conn, pfort)
    seeded_npcs = []
    seen_npc_forts = set()
    need_npcs = max(1, 3 - sum(1 for r in npc_rulers if herald.herald_of(conn, r)))
    for r in npc_rulers:
        if len(seeded_npcs) >= need_npcs:
            break
        if herald.herald_of(conn, r):
            continue
        rf = hr.fort_of(conn, r)
        if (not rf or rf == pfort or rf in seen_npc_forts
                or hr.lord_of_keep(conn, rf) != r
                or (herald.place_nodes(conn, rf) & pnodes_init)):
            continue
        seen_npc_forts.add(rf)
        idx = len(seeded_npcs)
        _mint_char(
            conn, f"ch_hap_npc_ct_{idx}", f"Aldwin of Court {idx}",
            30 + idx, today, rf,
            roles=["Resident", "Household", "Courtier"],
        )
        seeded_npcs.append(r)
    if seeded_npcs:
        def _clear_npc_skips(b):
            for r in seeded_npcs:
                b["skip"].pop(r, None)
        herald._edit(conn, _clear_npc_skips)

    herald.ensure_heralds(conn)
    if seeded_npcs:
        r_daily = seeded_npcs[0]
        h_daily = herald.herald_of(conn, r_daily)
        if h_daily:
            herald.unseat(conn, r_daily, h_daily)
    herald.daily_pass(conn, dp._today(conn) + 1)
    check(
        "ensure_heralds + daily_pass never auto-seat a herald for the player",
        herald.herald_of(conn, pid) is None,
        str(herald.herald_of(conn, pid)),
    )
    npc_seated = [r for r in npc_rulers if herald.herald_of(conn, r)]
    check(
        "NPC rulers still get heralds via auto-topup (>= 3)",
        len(npc_seated) >= 3 and all(herald.herald_of(conn, r) for r in seeded_npcs),
        f"{len(npc_seated)} of {len(npc_rulers)} (seeded={len(seeded_npcs)})",
    )

    # Seeker office hook in candidates() and seat()
    orig_visits = list(seekers._load_visits(conn))
    seeker_cand = _mint_char(
        conn, "ch_hap_seek_herald", "Gervase de Brionne", 28, today, room_a,
        is_noble=True, roles=["Household", "Courtier"], dynasty="de Brionne",
    )
    try:
        seekers._save_visits(
            conn,
            orig_visits + [{
                "id": "nv_hap_seek_herald",
                "reason": seekers.SEEK_REASON,
                "dest": pfort,
                "host_cid": pid,
                "leader": seeker_cand,
                "companions": [],
                "guards": [],
            }],
        )
        strict_ids = {c["cid"] for c in herald.candidates(conn, pid, strict=True)}
        picker_map = {c["cid"]: c for c in herald.candidates(conn, pid, strict=False)}
        check(
            "candidates(strict=True) skips lodged seekers",
            seeker_cand not in strict_ids,
        )
        check(
            "candidates(strict=False) flags lodged seeker with seeking_service=True",
            seeker_cand in picker_map and picker_map[seeker_cand].get("seeking_service") is True,
            str(picker_map.get(seeker_cand)),
        )
        ap_seek = herald.appoint(conn, pid, seeker_cand)
        check(
            "appointing a lodged seeker seats them as herald",
            bool(ap_seek.get("ok")) and herald.herald_of(conn, pid) == seeker_cand,
            str(ap_seek),
        )
        check(
            "seat() invokes seekers.taken_on and clears the seek_service visit row",
            seekers.seek_row(conn, seeker_cand) is None,
        )
        herald.unseat(conn, pid, seeker_cand)
    finally:
        seekers._save_visits(conn, orig_visits)

    cands = [
        c for c in herald.candidates(conn, pid)
        if c["cid"] not in (seeker_cand, res_a, res_b)
    ]
    check("player has household candidates for manual appointment", bool(cands))
    if not cands:
        return
    cand_cid = cands[0]["cid"]
    ap = herald.appoint(conn, pid, cand_cid)
    check("manual herald.appoint seats player's pick", bool(ap.get("ok")), str(ap))
    herald.ensure_heralds(conn)
    herald.daily_pass(conn, dp._today(conn) + 2)
    check(
        "_prune_map / ensure_heralds retains player-appointed herald",
        herald.herald_of(conn, pid) == cand_cid,
        f"{herald.herald_of(conn, pid)} vs {cand_cid}",
    )

    # ------------------------------------------------------------------ 2
    print("2. Castle-wide cry_arrival reach, batched KNOWS_NAME, sightings, Fog of War")
    pnodes = herald.place_nodes(conn, pfort)
    far_info = None
    for r in npc_rulers:
        fh = herald.herald_of(conn, r)
        if not fh or herald.riding(conn, fh) or not herald._free(conn, fh)[0]:
            continue
        ff = hr.fort_of(conn, fh)
        if (ff and ff != pfort and hr.lord_of_keep(conn, ff) == r
                and not (herald.place_nodes(conn, ff) & pnodes)):
            fnodes = herald.place_nodes(conn, ff)
            fsouls = herald.souls_in(conn, fnodes)
            other_far = next((s for s in fsouls if s not in (pid, r, fh)), None)
            if other_far is None:
                other_far = _mint_char(
                    conn, "ch_hap_far_soul", "Wystan of Farhall", 33, today, ff,
                    roles=["Resident", "Household", "Courtier"],
                )
            far_info = (r, fh, ff, other_far)
            break
    check("fixture: disjoint NPC fort with seated herald", far_info is not None)
    if not far_info:
        return
    far_ruler, far_herald, far_fort, far_soul = far_info

    away_res = _mint_char(
        conn, "ch_hap_away_res", "Cuthbert on the Road", 35, today, room_a,
        roles=["Resident", "Household", "Courtier"],
    )
    masked_res = _mint_char(
        conn, "ch_hap_masked_res", "Aldhelm the Blinded", 36, today, room_b,
        roles=["Resident", "Household", "Courtier"],
    )
    stranger_cid = _mint_char(
        conn, "ch_hap_stranger_noble", "Baldwin de Valerius", 38, today, room_a,
        is_noble=True, roles=["Noble"], dynasty="de Valerius",
    )

    check(
        "precondition: stranger has zero KNOWS_NAME or HAS_MET edges",
        not rows(conn, "MATCH (:Character)-[k:KNOWS_NAME]-(:Character {id: $s}) RETURN k",
                 {"s": stranger_cid})
        and not rows(conn, "MATCH (:Character)-[m:HAS_MET]-(:Character {id: $s}) RETURN m",
                     {"s": stranger_cid}),
    )

    herald.CLIENT_OVERRIDE = StubClient(
        json.dumps({"line": "Hear all within these walls: Baldwin de Valerius comes to the hall!"})
    )
    clear_talk()
    herald.pop_heard_cries()
    real_away = herald.away_set
    herald.away_set = lambda c, at_fort=None: real_away(c, at_fort=at_fort) | {away_res}
    nk.mask_identity(masked_res, stranger_cid, tag="herald_arrival_probe")
    try:
        res = herald.cry_arrival(conn, pfort, stranger_cid, now_min, kind="noble")
        check("cry_arrival picks seated herald (stand_in=False)",
              res["crier_cid"] == cand_cid and res["stand_in"] is False, str(res))
        check("player pinned at index 0 of heard; subject excluded",
              bool(res["heard"]) and res["heard"][0] == pid
              and stranger_cid not in res["heard"], str(res["heard"][:5]))
        check("residents across distinct Room nodes both heard the cry",
              res_a in res["heard"] and res_b in res["heard"])
        check("away resident and far-fort soul excluded from heard",
              away_res not in res["heard"] and far_soul not in res["heard"])

        unmasked_heard = [c for c in res["heard"] if c != masked_res]
        bad_edges = [
            (c, _knows_name_edge(conn, c, stranger_cid))
            for c in unmasked_heard
            if _knows_name_edge(conn, c, stranger_cid) != ("herald", now_min)
        ]
        check(
            "every unmasked soul in heard gained KNOWS_NAME (via='herald', learned_minute=now_min)",
            bool(unmasked_heard) and not bad_edges,
            str(bad_edges[:5]),
        )
        has_met_cnt = rows(
            conn,
            "MATCH (:Character)-[m:HAS_MET]-(:Character {id: $s}) RETURN count(m)",
            {"s": stranger_cid},
        )[0][0]
        check("zero HAS_MET edges created by herald cry", has_met_cnt == 0, str(has_met_cnt))
        check(
            "away soul and far-fort soul did NOT gain KNOWS_NAME",
            _knows_name_edge(conn, away_res, stranger_cid) is None
            and _knows_name_edge(conn, far_soul, stranger_cid) is None,
        )
        check(
            "pair in name_knowledge._MASKS stays masked (no KNOWS_NAME written)",
            _knows_name_edge(conn, masked_res, stranger_cid) is None
            and not nk.knows_name(conn, masked_res, stranger_cid),
        )

        sight_a = ie._recall_sighting(res_a, stranger_cid)
        sight_p = ie._recall_sighting(pid, stranger_cid)
        sight_room = sight_a[0] if sight_a else None
        room_type_rows = rows(
            conn,
            "MATCH (l:LocationNode {id: $l}) RETURN l.type",
            {"l": sight_room or ""},
        )
        check(
            "idle_engine._recall_sighting recorded on a Room LocationNode at now_min",
            sight_a == (room_a, now_min)
            and sight_p == (room_a, now_min)
            and bool(room_type_rows)
            and room_type_rows[0][0] == "Room",
            f"sight_a={sight_a} type={room_type_rows}",
        )
        tlines = talk_lines()
        hcries = herald.pop_heard_cries(pid, {pid: room_b})
        check(
            "spoken line emitted to npc_scene and _HEARD_CRIES while player in another room",
            len(tlines) == 1 and len(hcries) == 1
            and "Baldwin de Valerius" in hcries[0]["text"]
            and hcries[0]["stand_in"] is False,
            f"talk={tlines} heard_cries={hcries}",
        )
    finally:
        herald.away_set = real_away
        nk.unmask("herald_arrival_probe")

    # ------------------------------------------------------------------ 3
    print("3. Full stand-in cascade with full castle-wide powers")
    # Mint explicit stand-in representatives across all 4 rungs + lodged guest Steward
    mint_steward = _mint_char(
        conn, "ch_hap_steward", "Leofric the Steward", 45, today, room_a,
        roles=["Resident", "Household", "Steward"], council_of=pid,
    )
    mint_chamb = _mint_char(
        conn, "ch_hap_chamb", "Godric the Chamberlain", 42, today, room_a,
        roles=["Resident", "Household", "Chamberlain"],
    )
    mint_page = _mint_char(
        conn, "ch_hap_page", "Oswin the Page", 14, today, room_b,
        roles=["Resident", "Household", "Page"], serves_cid=pid,
    )
    # Rung 4 controlled servants at 14:00:
    # - cook (6..20 -> ON DUTY at 14:00, skilled, age 34)
    # - baker (4..14 -> OFF DUTY at 14:00, skilled, age 52 - older than cook!)
    # - groom (6..18 -> ON DUTY at 14:00, low rank, age 19 - younger low servant)
    mint_cook = _mint_char(
        conn, "ch_hap_cook", "Dunstan the Cook", 34, today, room_a,
        roles=["Resident", "Household", "Cook"],
    )
    mint_baker = _mint_char(
        conn, "ch_hap_baker", "Aelfric the Baker", 52, today, room_a,
        roles=["Resident", "Household", "Baker"],
    )
    mint_groom = _mint_char(
        conn, "ch_hap_groom", "Sebbi the Groom", 19, today, room_a,
        roles=["Resident", "Household", "Groom"],
    )
    guest_steward = _mint_char(
        conn, "ch_hap_guest_steward", "Rainald the Visiting Steward", 48, today, room_a,
        roles=["Resident", "Household", "Steward"],
    )

    # Classify all fort residents by stand-in rung so existing staff are disabled step-by-step
    all_res = hr._fort_resident_ids(conn, pfort)
    cmap_all = hr._char_map(conn, all_res)
    rung1_ids, rung2_ids, rung3_ids, pre_rung4_ids = set(), set(), set(), set()
    for cid_r, ch_r in cmap_all.items():
        if cid_r in (pid, guest_steward) or ch_r["dead"]:
            continue
        raw_r = [x for x in ch_r["roles"] if x != herald.HERALD_ROLE]
        rk = role_key_of(raw_r)
        is_ush = any("usher" in str(x).lower() for x in raw_r)
        age_r = hr._age_on(ch_r["dob"], today)
        if rk == "steward":
            rung1_ids.add(cid_r)
        elif rk in ("chamberlain", "seneschal"):
            rung2_ids.add(cid_r)
        elif is_ush or rk in ("page", "handmaid"):
            rung3_ids.add(cid_r)
        elif (not ages.is_minor(age_r)
              and rk in ROLE_CATALOG
              and ROLE_CATALOG[rk]["rank"] in ("skilled", "low")
              and rk not in ("page", "handmaid", "companion", "squire")
              and cid_r not in (mint_cook, mint_baker, mint_groom)):
            pre_rung4_ids.add(cid_r)

    check("fixture: all 4 stand-in rungs populated",
          bool(rung1_ids) and bool(rung2_ids) and bool(rung3_ids) and bool(mint_cook))

    visits_before_s3 = list(seekers._load_visits(conn))
    seekers._save_visits(
        conn,
        visits_before_s3 + [{
            "id": "nv_hap_guest_steward",
            "reason": "visit",
            "dest": pfort,
            "host_cid": pid,
            "leader": guest_steward,
            "companions": [],
            "guards": [],
        }],
    )
    try:
        # 3.1 Seated herald active -> stand_in is False
        c0, s0, lbl0 = herald.resolve_crier(conn, pfort, now_min)
        check("step 3.1: seated herald active -> stand_in is False",
              c0 == cand_cid and s0 is False and lbl0 == "herald",
              f"{c0}, {s0}, {lbl0}")

        # 3.2 Send seated herald on a far proclamation ride -> picks steward (stand_in=True)
        did_ride = deeds.record(
            conn, "declared_war", far_ruler, victim_id=pid, minute=deeds._now(conn),
            deed_id="deed_declared_war_hap_ride", crime_key="", origin="play",
            text="a war cried afar",
        )
        deeds.learn(conn, pid, did_ride, "told", deeds._now(conn), feel=False, queue=False)
        pr = herald.proclaim(conn, cand_cid, did_ride, far_fort, now_min=now_min)
        check("step 3.2 precondition: seated herald is out riding a far cry",
              bool(pr.get("ok")) and not pr.get("immediate") and bool(herald.riding(conn, cand_cid)),
              str(pr))

        vis_s2 = _mint_char(
            conn, "ch_hap_vis_s2", "Fulk de Lacy", 37, today, room_a,
            is_noble=True, roles=["Noble"], dynasty="de Lacy",
        )
        res_s2 = herald.cry_arrival(conn, pfort, vis_s2, now_min, kind="noble")
        check(
            "step 3.2: herald riding abroad -> steward stands in with castle-wide heard",
            res_s2["crier_cid"] in rung1_ids
            and res_s2["crier_cid"] != guest_steward
            and res_s2["stand_in"] is True
            and cand_cid not in res_s2["heard"]
            and res_a in res_s2["heard"] and res_b in res_s2["heard"]
            and _knows_name_edge(conn, res_a, vis_s2) == ("herald", now_min)
            and _knows_name_edge(conn, res_b, vis_s2) == ("herald", now_min),
            f"res={res_s2} cand={cand_cid} rung1={sorted(rung1_ids)}",
        )

        # Clear riding instrument and unseat herald for steps 3.3..3.6
        st_clean = dp.load_state(conn)
        if pr.get("inst_id") in st_clean.get("instruments", {}):
            st_clean["instruments"][pr["inst_id"]]["state"] = "void"
            dp.save_state(conn, st_clean)
        herald.unseat(conn, pid, cand_cid)

        # 3.3 Stewards away -> chamberlain / seneschal
        herald.away_set = lambda c, at_fort=None: real_away(c, at_fort=at_fort) | rung1_ids
        c3, s3, lbl3 = herald.resolve_crier(conn, pfort, now_min)
        check(
            "step 3.3: herald unseated + steward away -> chamberlain/seneschal (never guest steward)",
            c3 in rung2_ids and c3 != guest_steward and s3 is True
            and lbl3 in ("chamberlain", "seneschal"),
            f"{c3}, {s3}, {lbl3}",
        )

        # 3.4 Stewards + chamberlain/seneschal away -> page / usher
        herald.away_set = lambda c, at_fort=None: (
            real_away(c, at_fort=at_fort) | rung1_ids | rung2_ids
        )
        c4, s4, lbl4 = herald.resolve_crier(conn, pfort, now_min)
        check(
            "step 3.4: chamberlain/seneschal away -> page/handmaid/usher",
            c4 in rung3_ids and s4 is True and lbl4 in ("page", "handmaid", "usher"),
            f"{c4}, {s4}, {lbl4}",
        )

        # 3.5 Pages/ushers + pre-existing servants away -> on-duty senior servant (mint_cook)
        # ahead of older off-duty baker (mint_baker) and younger low-rank groom (mint_groom)
        herald.away_set = lambda c, at_fort=None: (
            real_away(c, at_fort=at_fort)
            | rung1_ids | rung2_ids | rung3_ids | pre_rung4_ids
        )
        vis_s5 = _mint_char(
            conn, "ch_hap_vis_s5", "Amaury de Montfort", 33, today, room_a,
            is_noble=True, roles=["Noble"], dynasty="de Montfort",
        )
        res_s5 = herald.cry_arrival(conn, pfort, vis_s5, now_min, kind="noble")
        check(
            "step 3.5: picks on-duty senior servant (cook) ahead of older off-duty baker & younger groom, never lodged guest, with full castle-wide powers",
            res_s5["crier_cid"] == mint_cook
            and res_s5["stand_in"] is True
            and res_a in res_s5["heard"] and res_b in res_s5["heard"]
            and _knows_name_edge(conn, res_a, vis_s5) == ("herald", now_min)
            and _knows_name_edge(conn, res_b, vis_s5) == ("herald", now_min),
            str(res_s5),
        )

        # 3.6 Empty / all-away fort -> graceful empty result
        all_at_pfort = set(herald.souls_in(conn, pnodes, away=set()))
        herald.away_set = lambda c, at_fort=None: all_at_pfort - {vis_s5}
        res_s6 = herald.cry_arrival(conn, pfort, vis_s5, now_min, kind="noble")
        check(
            "step 3.6: all-away fort returns {crier_cid: None, stand_in: False, heard: []}",
            res_s6 == {"crier_cid": None, "stand_in": False, "heard": []},
            str(res_s6),
        )
    finally:
        herald.away_set = real_away
        seekers._save_visits(conn, visits_before_s3)

    # Reseat player's herald for Section 4
    herald.seat(conn, pid, cand_cid)

    # ------------------------------------------------------------------ 4
    print("4. All 5 kinds, No Canned Voice, Fog-of-War speaker label, and FIFO _CRY_QUEUE")
    herald.CLIENT_OVERRIDE = StubClient(json.dumps({"line": "Hear the coming at the gate!"}))

    # 4a. kind='noble' with retinue
    noble_vis = _mint_char(
        conn, "ch_hap_k_noble", "Warin de Clare", 40, today, room_a,
        is_noble=True, roles=["Noble"], dynasty="de Clare",
    )
    visits_s4 = list(seekers._load_visits(conn))
    try:
        seekers._save_visits(
            conn,
            visits_s4 + [{
                "id": "nv_hap_k_noble",
                "reason": "visit",
                "dest": pfort,
                "host_cid": pid,
                "leader": noble_vis,
                "companions": [res_a],
                "guards": [mint_groom],
            }],
        )
        n_req = len(herald.REQUESTS)
        herald.cry_arrival(conn, pfort, noble_vis, now_min, kind="noble")
        f_noble = herald.REQUESTS[-1]["facts"] if len(herald.REQUESTS) > n_req else ""
        check(
            "kind='noble' facts include name, house, retinue count, visit purpose, and no 'None'",
            "Warin de Clare" in f_noble
            and "House: de Clare." in f_noble
            and "Retinue: 2 in their company." in f_noble
            and "comes on a visit" in f_noble
            and "None" not in f_noble,
            f_noble,
        )
    finally:
        seekers._save_visits(conn, visits_s4)

    # 4b. kind='envoy'
    envoy_vis = _mint_char(
        conn, "ch_hap_k_envoy", "Drogo the Envoy", 39, today, room_a,
        is_noble=True, roles=["Household", "Chancellor"], dynasty="de Warenne",
        council_of=far_ruler,
    )
    st_env = dp.load_state(conn)
    orig_envoys = dict(st_env.get("envoys") or {})
    try:
        envoys_edit = dict(orig_envoys)
        envoys_edit["env_hap_probe"] = {
            "id": "env_hap_probe",
            "cid": envoy_vis,
            "by": far_ruler,
            "at": pid,
            "state": "posted",
        }
        st_env["envoys"] = envoys_edit
        dp.save_state(conn, st_env)
        far_ruler_name = herald._name_of(conn, far_ruler)
        herald.cry_arrival(conn, pfort, envoy_vis, now_min, kind="envoy")
        f_envoy = herald.REQUESTS[-1]["facts"]
        check(
            "kind='envoy' facts name the sender lord and contain no 'None'",
            "Drogo the Envoy" in f_envoy
            and f"comes as envoy of {far_ruler_name}" in f_envoy
            and "None" not in f_envoy,
            f_envoy,
        )
    finally:
        st_env2 = dp.load_state(conn)
        st_env2["envoys"] = orig_envoys
        dp.save_state(conn, st_env2)

    # 4c. kind='guest'
    guest_vis = _mint_char(
        conn, "ch_hap_k_guest", "Sybil de Mandeville", 30, today, room_a,
        gender="Female", is_noble=True, roles=["Noble"], dynasty="de Mandeville",
    )
    herald.cry_arrival(conn, pfort, guest_vis, now_min, kind="guest")
    f_guest = herald.REQUESTS[-1]["facts"]
    check(
        "kind='guest' facts record invited guest purpose and no 'None'",
        "Sybil de Mandeville" in f_guest
        and "comes as an invited guest" in f_guest
        and "None" not in f_guest,
        f_guest,
    )

    # 4d. kind='seeker' (Knight and skilled craft)
    seeker_kn = _mint_char(
        conn, "ch_hap_k_seeker", "Sir Turold of Bosham", 29, today, room_a,
        is_noble=True, roles=["Household Knight"],
    )
    herald.cry_arrival(conn, pfort, seeker_kn, now_min, kind="seeker")
    f_seeker = herald.REQUESTS[-1]["facts"]
    check(
        "kind='seeker' facts record seeking service (Knight) and no 'None'",
        "Sir Turold of Bosham" in f_seeker
        and "comes seeking service (Knight)" in f_seeker
        and "None" not in f_seeker,
        f_seeker,
    )

    # 4e. kind='player' at an NPC fort with an unlearned foreign herald -> shown == "the herald"
    conn.execute(
        "MATCH (a:Character {id: $p})-[k:KNOWS_NAME]->(b:Character {id: $h}) DELETE k",
        {"p": pid, "h": far_herald},
    )
    # Kuzu refuses an undirected DELETE: one directed delete each way.
    conn.execute(
        "MATCH (a:Character {id: $p})-[m:HAS_MET]->(b:Character {id: $h}) DELETE m",
        {"p": pid, "h": far_herald},
    )
    conn.execute(
        "MATCH (a:Character {id: $h})-[m:HAS_MET]->(b:Character {id: $p}) DELETE m",
        {"p": pid, "h": far_herald},
    )
    far_herald_personal = herald._name_of(conn, far_herald)
    clear_talk()
    herald.pop_heard_cries()
    _place_char(conn, pid, far_fort)
    try:
        res_pl = herald.cry_arrival(conn, far_fort, pid, now_min, kind="player")
        req_pl = herald.REQUESTS[-1]
        tl_pl = talk_lines()
        hc_left = herald.pop_heard_cries(pid, {pid: far_fort})
        check(
            "kind='player' at foreign fort labels unknown herald 'the herald' (no name leak, not 'a name unknown to you')",
            res_pl["crier_cid"] == far_herald
            and req_pl["shown"] == "the herald"
            and bool(tl_pl) and tl_pl[-1]["name"] == "the herald"
            and bool(hc_left) and hc_left[-1]["crier_name"] == "the herald"
            and hc_left[-1]["crier_name"] != far_herald_personal
            and "unknown to you" not in hc_left[-1]["crier_name"]
            and "comes on a visit" in req_pl["facts"],
            f"shown={req_pl.get('shown')} talk={tl_pl} hc={hc_left}",
        )
        # Verify pop_heard_cries drops cries from a fort the player already left
        herald.cry_arrival(conn, far_fort, pid, now_min + 1, kind="player")
        dropped = herald.pop_heard_cries(pid, {pid: room_b})
        check(
            "pop_heard_cries filters out cries from a fort the player has already left",
            dropped == [],
            str(dropped),
        )
        # While player is away at far_fort, an arrival back at pfort makes zero LLM requests
        n_before_away = len(herald.REQUESTS)
        away_vis = _mint_char(
            conn, "ch_hap_while_away", "Ivo de Taillebois", 35, today, room_a,
            is_noble=True, roles=["Noble"], dynasty="de Taillebois",
        )
        herald.cry_arrival(conn, pfort, away_vis, now_min + 2, kind="noble")
        check(
            "when player is away from fort, cry_arrival makes zero model requests",
            len(herald.REQUESTS) == n_before_away,
            f"{len(herald.REQUESTS)} vs {n_before_away}",
        )
    finally:
        _place_char(conn, pid, room_b)

    # 4f. No Canned Voice when model returns None / fails
    herald.CLIENT_OVERRIDE = StubClient(None)
    clear_talk()
    herald.pop_heard_cries()
    silent_vis = _mint_char(
        conn, "ch_hap_silent_vis", "Bohemond of Taranto", 32, today, room_a,
        is_noble=True, roles=["Noble"], dynasty="of Taranto",
    )
    res_fail = herald.cry_arrival(conn, pfort, silent_vis, now_min + 3, kind="noble")
    check(
        "model failure still writes castle-wide KNOWS_NAME while emitting zero lines (No Canned Voice)",
        res_fail["crier_cid"] == cand_cid
        and _knows_name_edge(conn, pid, silent_vis) == ("herald", now_min + 3)
        and talk_lines() == []
        and herald.pop_heard_cries() == [],
        f"talk={talk_lines()} cries={herald.pop_heard_cries()}",
    )

    # 4g. FIFO _CRY_QUEUE when background slot is busy on simultaneous arrivals
    herald._CRY_QUEUE.clear()
    herald._sync_pending()
    clear_talk()
    herald.pop_heard_cries()
    herald.CLIENT_OVERRIDE = StubClient([
        json.dumps({"line": "First guest at the gate!"}),
        json.dumps({"line": "Second guest at the gate!"}),
    ])
    q_vis_1 = _mint_char(
        conn, "ch_hap_q1", "Waleran the First", 31, today, room_a,
        is_noble=True, roles=["Noble"], dynasty="de Beaumont",
    )
    q_vis_2 = _mint_char(
        conn, "ch_hap_q2", "Engelram the Second", 33, today, room_a,
        is_noble=True, roles=["Noble"], dynasty="de Ponthieu",
    )
    orig_qb = getattr(tick_engine, "queue_background", None)
    herald.SYNC_LINES = False
    try:
        tick_engine.queue_background = lambda fn: False
        herald.cry_arrival(conn, pfort, q_vis_1, now_min + 4, kind="guest")
        herald.cry_arrival(conn, pfort, q_vis_2, now_min + 5, kind="guest")
        check(
            "two busy-slot arrivals queue 2 items in _CRY_QUEUE without dropping the first",
            len(herald._CRY_QUEUE) == 2 and talk_lines() == [],
            f"queue_len={len(herald._CRY_QUEUE)}",
        )

        def _run_bg(fn):
            fn()
            return True

        tick_engine.queue_background = _run_bg
        r_first = herald.retry_pending()
        c_first = herald.pop_heard_cries(pid, {pid: room_b})
        r_second = herald.retry_pending()
        c_second = herald.pop_heard_cries(pid, {pid: room_b})
        r_third = herald.retry_pending()
        check(
            "retry_pending drains _CRY_QUEUE in strict FIFO order",
            r_first is True
            and len(c_first) == 1 and c_first[0]["text"] == "First guest at the gate!"
            and c_first[0]["subject_cid"] == q_vis_1
            and r_second is True
            and len(c_second) == 1 and c_second[0]["text"] == "Second guest at the gate!"
            and c_second[0]["subject_cid"] == q_vis_2
            and r_third is False
            and len(herald._CRY_QUEUE) == 0,
            f"first={c_first} second={c_second} third={r_third}",
        )
    finally:
        herald.SYNC_LINES = True
        if orig_qb is not None:
            tick_engine.queue_background = orig_qb

    # ------------------------------------------------------------------ 5
    print("5. Dungeon prisoners excluded from heard / captive player silent; SOVEREIGN_NO_LLM honoured")
    try:
        t_rows = rows(conn, "MATCH (t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1")
        check("fixture: TitleNode exists for PRISONER_OF check", bool(t_rows))
        if t_rows:
            any_tid = t_rows[0][0]
            borrowed_cell = None
            borrowed_blob = ""
            if gaol_rooms:
                cell_rm = gaol_rooms[0]
            elif len(fort_rooms) >= 3:
                cand_loc = _loc_of(conn, cand_cid)
                spare = [r for r in fort_rooms[2:] if r[0] != cand_loc] or fort_rooms[2:]
                borrowed_cell, borrowed_blob = spare[-1]
                conn.execute(
                    "MATCH (l:LocationNode {id: $l}) SET l.blob = $b",
                    {"l": borrowed_cell, "b": json.dumps({"room_role": "cell"})},
                )
                cell_rm = borrowed_cell
            else:
                cell_rm = None

            pris_edge = _mint_char(
                conn, "ch_hap_pris_edge", "Ranulf in Chains", 34, today, room_a,
                is_noble=True, roles=["Noble"], dynasty="de Briouze",
            )
            pris_cell = (
                _mint_char(
                    conn, "ch_hap_pris_cell", "Cerdic in the Cell", 27, today, cell_rm,
                    roles=["Resident"],
                )
                if cell_rm else None
            )
            vis_dng = _mint_char(
                conn, "ch_hap_vis_dng", "Eustace of Boulogne", 39, today, room_a,
                is_noble=True, roles=["Noble"], dynasty="of Boulogne",
            )
            vis_cap = _mint_char(
                conn, "ch_hap_vis_cap", "Hugh d'Avranches", 36, today, far_fort,
                is_noble=True, roles=["Noble"], dynasty="d'Avranches",
            )
            try:
                conn.execute(
                    "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                    "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 0}]->(t)",
                    {"c": pris_edge, "t": any_tid, "d": today.toordinal()},
                )
                _place_char(conn, pid, room_b)
                herald.CLIENT_OVERRIDE = StubClient(
                    json.dumps({"line": "Eustace of Boulogne stands at the gate!"})
                )
                clear_talk()
                herald.pop_heard_cries()
                res_dng = herald.cry_arrival(conn, pfort, vis_dng, now_min + 10, kind="noble")
                check(
                    "PRISONER_OF prisoner and GAOL_ROLES cell occupant excluded from heard, KNOWS_NAME, and sightings",
                    pid in res_dng["heard"]
                    and res_a in res_dng["heard"]
                    and pris_edge not in res_dng["heard"]
                    and _knows_name_edge(conn, pris_edge, vis_dng) is None
                    and ie._recall_sighting(pris_edge, vis_dng) is None
                    and (
                        pris_cell is None
                        or (
                            pris_cell not in res_dng["heard"]
                            and _knows_name_edge(conn, pris_cell, vis_dng) is None
                            and ie._recall_sighting(pris_cell, vis_dng) is None
                        )
                    ),
                    f"heard={res_dng['heard']}",
                )

                # Captive player held in far_fort hears no hall cry and learns no visitor names
                _place_char(conn, pid, far_fort)
                conn.execute(
                    "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                    "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 0}]->(t)",
                    {"c": pid, "t": any_tid, "d": today.toordinal()},
                )
                clear_talk()
                herald.pop_heard_cries()
                n_req_cap = len(herald.REQUESTS)
                res_cap = herald.cry_arrival(conn, far_fort, vis_cap, now_min + 11, kind="noble")
                check(
                    "captive player (PRISONER_OF) excluded from heard and hears no spoken hall cry",
                    res_cap["crier_cid"] == far_herald
                    and far_soul in res_cap["heard"]
                    and _knows_name_edge(conn, far_soul, vis_cap) == ("herald", now_min + 11)
                    and pid not in res_cap["heard"]
                    and _knows_name_edge(conn, pid, vis_cap) is None
                    and ie._recall_sighting(pid, vis_cap) is None
                    and len(herald.REQUESTS) == n_req_cap
                    and talk_lines() == []
                    and herald.pop_heard_cries() == [],
                    f"res_cap={res_cap} talk={talk_lines()}",
                )
            finally:
                dungeon.release_edge(conn, pid)
                dungeon.release_edge(conn, pris_edge)
                if borrowed_cell is not None:
                    conn.execute(
                        "MATCH (l:LocationNode {id: $l}) SET l.blob = $b",
                        {"l": borrowed_cell, "b": borrowed_blob or ""},
                    )
                _place_char(conn, pid, room_b)

        # 5b. herald._client() honours SOVEREIGN_NO_LLM=1 even when live_main().ai_client exists
        live_stub = StubClient(json.dumps({"line": "LIVE LLM SHOULD NOT FIRE"}))
        fake_main = types.SimpleNamespace(ai_client=live_stub)
        orig_live_main = mainref.live_main
        orig_override = herald.CLIENT_OVERRIDE
        orig_no_llm = os.environ.get("SOVEREIGN_NO_LLM")
        vis_nollm = _mint_char(
            conn, "ch_hap_vis_nollm", "Roger of Montgomery", 41, today, room_a,
            is_noble=True, roles=["Noble"], dynasty="of Montgomery",
        )
        try:
            herald.CLIENT_OVERRIDE = None
            mainref.live_main = lambda: fake_main
            os.environ["SOVEREIGN_NO_LLM"] = "1"
            check(
                "herald._client() returns None under SOVEREIGN_NO_LLM=1 despite live main.ai_client",
                herald._client() is None,
            )
            clear_talk()
            herald.pop_heard_cries()
            n_req_nl = len(herald.REQUESTS)
            res_nl = herald.cry_arrival(conn, pfort, vis_nollm, now_min + 12, kind="noble")
            check(
                "under SOVEREIGN_NO_LLM=1, cry_arrival fires zero LLM calls while KNOWS_NAME & sighting still land",
                res_nl["crier_cid"] == cand_cid
                and live_stub.calls == []
                and len(herald.REQUESTS) == n_req_nl
                and talk_lines() == []
                and herald.pop_heard_cries() == []
                and _knows_name_edge(conn, pid, vis_nollm) == ("herald", now_min + 12)
                and ie._recall_sighting(pid, vis_nollm) == (room_a, now_min + 12),
                f"calls={len(live_stub.calls)} talk={talk_lines()}",
            )
            os.environ["SOVEREIGN_NO_LLM"] = "0"
            check(
                "herald._client() reaches live main.ai_client when SOVEREIGN_NO_LLM != '1'",
                herald._client() is live_stub,
            )
        finally:
            if orig_no_llm is None:
                os.environ.pop("SOVEREIGN_NO_LLM", None)
            else:
                os.environ["SOVEREIGN_NO_LLM"] = orig_no_llm
            mainref.live_main = orig_live_main
            herald.CLIENT_OVERRIDE = orig_override
    finally:
        if orig_pid_loc:
            _place_char(conn, pid, orig_pid_loc)


def main():
    print("=== herald arrival probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
